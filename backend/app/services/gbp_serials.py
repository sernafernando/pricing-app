"""Ask GBP, live and read only, about the units whose serial only GBP has (odoo-roadmap I, section 4).

Our copy (`tb_item_serials`) says which record a serial is, never whether it is free: it marks as free thousands that
already left. So the copy only gives the `is_id`, and GBP says the rest. A serial the copy does not have yet is looked
for among the records newer than it. GBP is asked by `is_id` only, as the sync does.

`GbpSilent`: it did not answer, or answered something that is not a record. Nobody guesses from that.
Nothing here holds a database session while GBP answers: `look_up` reads, `ask` calls.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Collection, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.tb_item_serials import TbItemSerial

logger = logging.getLogger(__name__)

_GBP_COMPANY = 1
_NOTHING = "-9"  # GBP's "there is none"; any other code is a failure
_TIMEOUT = httpx.Timeout(5.0)  # somebody waits with the box in hand
_AT_ONCE = 4
_LONGEST = 15  # seconds for all the questions of one scan: after that none is started
_NEWER = 10_000  # the records of one batch of the sync


class GbpSilent(Exception):
    """GBP did not say how those units are."""


@dataclass(frozen=True)
class Lookup:
    """The records of each serial in our copy, by the serial in capitals, and the last record the copy has."""

    records: Mapping[str, tuple[int, ...]]
    last: int


@dataclass(frozen=True)
class GbpUnit:
    is_id: int
    item_id: int
    serial: str
    stor_id: Optional[int]
    free: bool
    order: Optional[int]  # GBP's order that has it, not invoiced yet


def look_up(db: Session, serials: Collection[str]) -> Lookup:
    keys = {serial.upper() for serial in serials}
    found: dict[str, tuple[int, ...]] = dict.fromkeys(keys, ())
    key = func.upper(TbItemSerial.is_serial)
    for serial, is_id in db.execute(
        select(key, TbItemSerial.is_id)
        .where(key.in_(keys), TbItemSerial.comp_id == _GBP_COMPANY)
        .distinct()
        .order_by(TbItemSerial.is_id)
    ):
        found[serial] += (is_id,)
    last = db.scalar(select(func.max(TbItemSerial.is_id)).where(TbItemSerial.comp_id == _GBP_COMPANY))
    return Lookup(found, last or 0)


def ask(lookup: Lookup) -> dict[str, list[GbpUnit]]:
    """Each serial with its units in GBP, as they are now; an empty list when it has none. Raises `GbpSilent`."""
    until = time.monotonic() + _LONGEST

    def in_time(_: httpx.Request) -> None:
        if time.monotonic() >= until:
            logger.warning("GBP took too long to answer about %s serials", len(lookup.records))
            raise GbpSilent

    known = {is_id for ids in lookup.records.values() for is_id in ids}
    with (
        httpx.Client(timeout=_TIMEOUT, event_hooks={"request": [in_time]}) as client,
        ThreadPoolExecutor(_AT_ONCE) as pool,
    ):
        rows = [row for found in pool.map(lambda is_id: _records(client, is_id, is_id), sorted(known)) for row in found]
        if lookup.last and any(not ids for ids in lookup.records.values()):
            rows += _records(client, lookup.last + 1, lookup.last + _NEWER)
        mine = {}
        for row in rows:
            key = _serial(row).upper()
            if key in lookup.records and _number(row, "comp_id") == _GBP_COMPANY:
                mine[_number(row, "is_id")] = row
        orders = dict(zip(mine, pool.map(lambda is_id: _order(client, is_id), mine)))
    units: dict[str, list[GbpUnit]] = {key: [] for key in lookup.records}
    for is_id, row in mine.items():
        serial = _serial(row)
        units[serial.upper()].append(
            GbpUnit(
                is_id=is_id,
                item_id=_number(row, "item_id"),
                serial=serial,
                stor_id=_number(row, "stor_id") if row.get("stor_id") not in (None, "") else None,
                free=_flag(row, "is_available"),
                order=orders[is_id],
            )
        )
    return units


def _records(client: httpx.Client, first: int, last: int) -> list[dict[str, Any]]:
    return _rows(client, strScriptLabel="scriptItemSerials", isIDfrom=first, isIDto=last)


def _order(client: httpx.Client, is_id: int) -> Optional[int]:
    rows = _rows(client, strScriptLabel="scriptSaleOrderSerials", isID=is_id)
    return _number(rows[0], "soh_id") if rows else None


def _rows(client: httpx.Client, **params: str | int) -> list[dict[str, Any]]:
    try:
        response = client.get(settings.GBP_PARSER_URL, params=params)
        response.raise_for_status()
        rows = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("GBP did not answer about a serial: %s", type(exc).__name__)
        raise GbpSilent from exc
    # An empty list is not "there is none": GBP says that with its code.
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        logger.warning("GBP answered about a serial with something that is not a list of records")
        raise GbpSilent
    if len(rows) == 1 and str(rows[0].get("Column1", "")).strip() == _NOTHING:
        return []
    if any("Column1" in row or "error" in row or "raw" in row for row in rows):
        logger.warning("GBP answered about a serial with something that is not a record")
        raise GbpSilent
    return rows


def _serial(row: dict[str, Any]) -> str:
    return str(row.get("is_serial") or "").strip()


def _number(row: dict[str, Any], name: str) -> int:
    try:
        return int(row[name])
    except (KeyError, TypeError, ValueError) as exc:
        logger.warning("GBP's record of a serial has no number in %s", name)
        raise GbpSilent from exc


def _flag(row: dict[str, Any], name: str) -> bool:
    """The parser gives it as JSON or as the text of the XML."""
    value = str(row.get(name)).strip().lower()
    if value not in {"true", "false", "1", "0"}:
        logger.warning("GBP's record of a serial says neither yes nor no in %s", name)
        raise GbpSilent
    return value in {"true", "1"}
