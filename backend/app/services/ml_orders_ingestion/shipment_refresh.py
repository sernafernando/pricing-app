"""Re-reads ML shipments directly, never only through their order.

`ml_shipments_ops` used to be refreshed only when an ORDER was re-read: the sweep (orders by `date_last_updated`)
or the activity drain (a shipment event translated to its order). ML moves a shipment without touching its order:
a label printed from ML (`printed`), a pack split (`cancelled`/`pack_splitted`), and its shipment notification can
come late or never. Those rows stayed `ready_to_print`/`ready_to_ship` for good (16/12: 36 labels printed from ML and
printed again from Pricing; 17/12: shipment 48860602733 'Listo para enviar' after ML cancelled it).

Three callers re-read the shipment itself: the activity drain for every shipment event, the periodic pass over the
open shipments (`ml_shipments.refresh_open`), and Preparación's print, right before deciding what to print.

Read only: GET /shipments/{id} through the ml-webhook proxy. Never the labels endpoint (downloading a label prints it).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_background_db
from app.models.ml_orders_ops import MlShipmentOps
from app.services.ml_orders_ingestion.ingestion_service import UpsertOutcome, upsert_shipment
from app.services.ml_webhook_client import MLRateLimited, ml_webhook_client

logger = logging.getLogger(__name__)

# What the periodic pass re-reads: a shipment we still handle, not shipped yet (pending or printed label, waiting for
# pickup), of the types we print (Flex/Turbo and Colecta; Full is ML's), created in the last `OPEN_DAYS` days.
OPEN_STATUS = "ready_to_ship"
OPEN_LOGISTICS = ("self_service", "cross_docking")
OPEN_DAYS = 7
# A row read from ML this recently is not read again by the periodic pass.
REFRESH_AFTER = timedelta(minutes=10)
# Shipments re-read per periodic pass (every 2 minutes), oldest read first; the next pass takes the rest. Load: about
# 6 GETs per open shipment per hour (one every 10 minutes), never more than 50 x 30 = 1500 GETs per hour.
MAX_PER_PASS = 50
# After a 429, the periodic pass makes no ML call for this long.
RATE_LIMIT_BACKOFF = timedelta(minutes=10)
# ML calls in flight at once.
CONCURRENCY = 8

# Until when the periodic pass waits after a 429 (per worker process).
_backoff_until: Optional[datetime] = None


@dataclass
class Lectura:
    """What ML answered (`payloads`; a shipment it did not answer is missing) and whether it answered 429, after which
    no further call of this read was made."""

    payloads: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    rate_limited: bool = False


async def fetch_shipments(shipment_ids: Iterable[int], timeout: Optional[float] = None) -> Lectura:
    """The live ML payload of each shipment, at most `CONCURRENCY` calls at a time and, with `timeout`, no longer than
    that in all. A shipment ML does not answer (timeout, 404, proxy error, out of time) is missing from `payloads`; the
    caller decides what that means. On a 429 no further call is made."""
    semaphore = asyncio.Semaphore(CONCURRENCY)
    lectura = Lectura()

    async def one(shipment_id: int) -> tuple[int, Any]:
        async with semaphore:
            if lectura.rate_limited:
                return shipment_id, None
            try:
                payload = ml_webhook_client.get_shipment(shipment_id, raise_on_429=True)
                if inspect.isawaitable(payload):
                    payload = await payload
            except MLRateLimited:
                logger.warning(
                    "shipment_refresh: ML answered 429 for shipment %s; no more calls in this read", shipment_id
                )
                lectura.rate_limited = True
                return shipment_id, None
            except Exception:
                logger.warning("shipment_refresh: GET shipment %s failed", shipment_id, exc_info=True)
                return shipment_id, None
        return shipment_id, payload

    tasks = [asyncio.ensure_future(one(sid)) for sid in dict.fromkeys(int(s) for s in shipment_ids)]
    if not tasks:
        return lectura
    done, pending = await asyncio.wait(tasks, timeout=timeout)
    for task in pending:
        task.cancel()
    if pending:
        logger.warning("shipment_refresh: %s shipments not answered in %ss", len(pending), timeout)
    pairs = [task.result() for task in done]
    lectura.payloads = {sid: payload for sid, payload in pairs if isinstance(payload, dict)}
    return lectura


def store_shipments(db: Session, payloads: Dict[int, Dict[str, Any]]) -> int:
    """Upserts each payload (the newer `last_updated` wins, as in the sweep). One ML did not change since our copy is
    only marked as read now, so the periodic pass moves on to the next ones. Returns how many rows changed."""
    if not settings.ML_ORDERS_OPS_ENABLED:
        return 0
    changed = 0
    for shipment_id, payload in payloads.items():
        outcome = upsert_shipment(db, payload)
        if outcome == UpsertOutcome.OK:
            changed += 1
        elif outcome == UpsertOutcome.SKIPPED_STALE:
            db.query(MlShipmentOps).filter(MlShipmentOps.shipment_id == shipment_id).update(
                {MlShipmentOps.last_synced_at: func.now()}, synchronize_session=False
            )
    db.flush()
    return changed


def refresh_shipments(shipment_ids: Iterable[int], timeout: Optional[float] = None) -> Lectura:
    """Reads the shipments from ML (no longer than `timeout` seconds in all), then stores them in one short session
    (HTTP before write: no connection is held while ML answers). For sync callers outside an event loop."""
    ids = list(shipment_ids)
    if not ids:
        return Lectura()
    lectura = asyncio.run(fetch_shipments(ids, timeout))
    if lectura.payloads:
        with get_background_db() as db:
            store_shipments(db, lectura.payloads)
            db.commit()
    return lectura


def open_shipments_due(db: Session, now: datetime, limit: int = MAX_PER_PASS) -> List[int]:
    """The open shipments we handle (`OPEN_STATUS`, `OPEN_LOGISTICS`, last `OPEN_DAYS` days) not read in
    `REFRESH_AFTER`, oldest read first."""
    rows = (
        db.query(MlShipmentOps.shipment_id)
        .filter(
            MlShipmentOps.status == OPEN_STATUS,
            MlShipmentOps.logistic_type.in_(OPEN_LOGISTICS),
            MlShipmentOps.date_created >= now - timedelta(days=OPEN_DAYS),
            MlShipmentOps.last_synced_at < now - REFRESH_AFTER,
        )
        .order_by(MlShipmentOps.last_synced_at, MlShipmentOps.shipment_id)
        .limit(limit)
        .all()
    )
    return [shipment_id for (shipment_id,) in rows]


def refresh_open_shipments(limit: int = MAX_PER_PASS, deadline: Optional[datetime] = None) -> Dict[str, int]:
    """One periodic pass: re-reads the open shipments that are due, stopping at `deadline` (what ML did not answer by
    then waits for the next pass). After a 429 it stops and makes no ML call for `RATE_LIMIT_BACKOFF`. A no-op while
    `ML_ORDERS_OPS_ENABLED` is off."""
    global _backoff_until
    now = datetime.now(timezone.utc)
    timeout = None if deadline is None else (deadline - now).total_seconds()
    vacio = {"due": 0, "read": 0, "rate_limited": 0}
    if not settings.ML_ORDERS_OPS_ENABLED or (timeout is not None and timeout <= 0):
        return vacio
    if _backoff_until is not None and now < _backoff_until:
        return {**vacio, "backoff": 1}
    with get_background_db() as db:
        due = open_shipments_due(db, now, limit)
    lectura = refresh_shipments(due, timeout)
    if lectura.rate_limited:
        _backoff_until = datetime.now(timezone.utc) + RATE_LIMIT_BACKOFF
    return {"due": len(due), "read": len(lectura.payloads), "rate_limited": int(lectura.rate_limited)}
