"""On-demand ABM refresh for ML-Publicar: live scriptItem + 10 price lists, no precios_ml PVP writes.

Contract: docs/ops/feasibility-gbp-force-sync-listas-pvp.md (MVP v2 + Chicho #gwatea8u).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Optional

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.tb_brand import TBBrand
from app.models.tb_item import TBItem
from app.models.tb_item_taxes import TBItemTaxes
from app.models.tb_tax_name import TBTaxName
from app.services.tb_item_row import (
    DATE_FIELDS,
    DIMENSION_FIELDS,
    IMAGE_FIELDS,
    INT_FIELDS,
    TEXT_FIELDS,
    upsert_tb_item,
)

logger = logging.getLogger(__name__)

# Web ML lists already synced by cron into precios_ml, plus PVP lists returned live-only.
WEB_PRICELIST_IDS: tuple[int, ...] = (4, 17, 14, 13, 23)
PVP_PRICELIST_IDS: tuple[int, ...] = (12, 18, 19, 20, 21)
ALL_PRICELIST_IDS: tuple[int, ...] = WEB_PRICELIST_IDS + PVP_PRICELIST_IDS

GBP_TIMEOUT_SECONDS = 60.0
GBP_TOTAL_BUDGET_SECONDS = 90.0
GBP_PARALLELISM = 4

# Typed scriptItem keys safe to expose externally (no costs / internal-only fields).
RAW_WHITELIST: frozenset[str] = frozenset((*INT_FIELDS, *TEXT_FIELDS, *DIMENSION_FIELDS, *DATE_FIELDS))


class AbmNotFoundError(Exception):
    """scriptItem returned no row for the requested ABM / item_id."""


class GbpUpstreamError(Exception):
    """gbp-parser / SOAP failed (non-timeout)."""

    def __init__(self, message: str, *, timeout: bool = False) -> None:
        super().__init__(message)
        self.timeout = timeout


@dataclass
class AbmRefreshResult:
    item_id: int
    item_code: str
    item_desc: Optional[str]
    brand_id: Optional[int]
    brand_desc: Optional[str]
    dimensions: dict[str, Optional[float]]
    images: dict[str, Optional[str]]
    prices_final_pesos: dict[str, Optional[float]]
    usd_rate_by_list: dict[str, Optional[float]]
    tax_percentage: Optional[float]
    stock: Optional[int]
    raw: dict[str, Any]
    meta: dict[str, Any] = field(default_factory=dict)


def _to_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _whitelist_raw(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in RAW_WHITELIST if key in row}


async def _gbp_get(client: httpx.AsyncClient, params: dict[str, Any]) -> Any:
    try:
        response = await client.get(settings.GBP_PARSER_URL, params=params)
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException as exc:
        raise GbpUpstreamError("GBP upstream timeout", timeout=True) from exc
    except httpx.HTTPError as exc:
        raise GbpUpstreamError(f"GBP upstream error: {exc}") from exc


def _codes_equal(left: Optional[str], right: Optional[str]) -> bool:
    """Case-insensitive item_code compare (ASCII/Unicode fold)."""
    if left is None or right is None:
        return False
    a = str(left).strip()
    b = str(right).strip()
    if not a or not b:
        return False
    return a.casefold() == b.casefold()


def _resolve_item_id_from_mirror(
    db: Session, *, item_id: Optional[int], item_code: Optional[str]
) -> tuple[Optional[int], Optional[str]]:
    """Resolve GBP item_id from local tb_item before any SOAP call.

    Publicar's main key is item_id; item_code is secondary. Prefer an explicit
    item_id, otherwise case-insensitive item_code match in the mirror.
    """
    if item_id is not None:
        if item_code:
            mirrored = db.query(TBItem).filter(TBItem.item_id == item_id).order_by(TBItem.comp_id).first()
            if mirrored is not None and mirrored.item_code and not _codes_equal(mirrored.item_code, item_code):
                raise ValueError("item_id and item_code mismatch")
        return item_id, item_code

    if not item_code:
        return None, None

    mirrored = (
        db.query(TBItem)
        .filter(func.lower(TBItem.item_code) == item_code.strip().casefold())
        .order_by(TBItem.comp_id)
        .first()
    )
    if mirrored is None:
        return None, item_code
    return mirrored.item_id, item_code


async def _fetch_script_item(
    client: httpx.AsyncClient, *, item_id: Optional[int], item_code: Optional[str]
) -> dict[str, Any]:
    """Pull scriptItem. Prefer itemID (stable); scan rows when looking up by code."""
    params: dict[str, Any] = {"strScriptLabel": "scriptItem"}
    # item_id is the primary key for Publicar/GBP; do not mix itemCode when id is known
    # (GBP may ignore filters and return a sibling pack/base row as data[0]).
    if item_id is not None:
        params["itemID"] = item_id
    elif item_code:
        params["itemCode"] = item_code
    else:
        raise AbmNotFoundError()

    data = await _gbp_get(client, params)
    if not isinstance(data, list) or not data:
        raise AbmNotFoundError()

    rows = [row for row in data if isinstance(row, dict)]
    if not rows:
        raise AbmNotFoundError()

    if item_id is not None:
        for row in rows:
            if _to_int(row.get("item_id")) == item_id:
                return row
        raise AbmNotFoundError()

    assert item_code
    for row in rows:
        if _codes_equal(str(row.get("item_code") or ""), item_code):
            return row
    raise AbmNotFoundError()


async def _fetch_price_final_pesos(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    pricelist_id: int,
    item_id: int,
) -> tuple[int, Optional[float], Optional[float]]:
    """SOAP PriceListItems_funGetXMLData with pItem=item_id; keep only matching item_id row."""
    async with semaphore:
        data = await _gbp_get(
            client,
            {
                "opName": "PriceListItems_funGetXMLData",
                "pPriceList": pricelist_id,
                "pItem": item_id,
            },
        )
    if not isinstance(data, list) or not data:
        return pricelist_id, None, None
    for candidate in data:
        if not isinstance(candidate, dict):
            continue
        if _to_int(candidate.get("item_id")) != item_id:
            continue
        return (
            pricelist_id,
            _to_float(candidate.get("prli_price_Final_Pesos")),
            _to_float(candidate.get("Cotizacion_Dolar")),
        )
    # GBP ignored pItem or returned a different item — treat as missing, never trust data[0].
    return pricelist_id, None, None


async def _fetch_stock(client: httpx.AsyncClient, semaphore: asyncio.Semaphore, item_id: int) -> Optional[int]:
    async with semaphore:
        data = await _gbp_get(
            client,
            {"opName": "ItemStorage_funGetXMLData", "intStor_id": 1, "intItem_id": item_id},
        )
    if not isinstance(data, list) or not data:
        return None
    for row in data:
        if not isinstance(row, dict):
            continue
        if _to_int(row.get("item_id")) == item_id:
            return _to_int(row.get("Stock"))
    return None


async def _fetch_item_taxes(
    client: httpx.AsyncClient, semaphore: asyncio.Semaphore, item_id: int
) -> list[dict[str, Any]]:
    async with semaphore:
        data = await _gbp_get(client, {"strScriptLabel": "scriptItemTaxes", "itemID": item_id})
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def _brand_desc(db: Session, brand_id: Optional[int]) -> Optional[str]:
    if brand_id is None:
        return None
    brand = db.query(TBBrand).filter(TBBrand.brand_id == brand_id).first()
    return brand.brand_desc if brand else None


def _tax_percentage_local(db: Session, item_id: int, comp_id: Optional[int]) -> Optional[float]:
    query = (
        db.query(TBTaxName.tax_desc, TBTaxName.tax_percentage)
        .join(
            TBItemTaxes,
            (TBItemTaxes.comp_id == TBTaxName.comp_id) & (TBItemTaxes.tax_id == TBTaxName.tax_id),
        )
        .filter(TBItemTaxes.item_id == item_id)
    )
    if comp_id is not None:
        query = query.filter(TBItemTaxes.comp_id == comp_id, TBTaxName.comp_id == comp_id)
    rows = query.all()
    return _pick_iva_percentage(rows)


def _pick_iva_percentage(rows: list[Any]) -> Optional[float]:
    """Prefer a tax whose description mentions IVA; otherwise first percentage."""
    fallback: Optional[float] = None
    for row in rows:
        desc = (row[0] or "") if not isinstance(row, dict) else (row.get("tax_desc") or "")
        pct_raw = row[1] if not isinstance(row, dict) else row.get("tax_percentage")
        pct = float(pct_raw) if isinstance(pct_raw, (int, float, Decimal)) else _to_float(pct_raw)
        if pct is None:
            continue
        if fallback is None:
            fallback = pct
        if "iva" in str(desc).lower():
            return pct
    return fallback


def _tax_percentage_from_gbp_rows(
    db: Session, tax_rows: list[dict[str, Any]], comp_id: Optional[int]
) -> Optional[float]:
    candidates: list[tuple[str, Optional[float]]] = []
    for tax_row in tax_rows:
        tax_id = _to_int(tax_row.get("tax_id"))
        if tax_id is None:
            continue
        query = db.query(TBTaxName).filter(TBTaxName.tax_id == tax_id)
        if comp_id is not None:
            query = query.filter(TBTaxName.comp_id == comp_id)
        name = query.first()
        if name is None or name.tax_percentage is None:
            continue
        candidates.append((name.tax_desc or "", float(name.tax_percentage)))
    return _pick_iva_percentage(candidates)


def _dimensions_from_item(item: TBItem) -> dict[str, Optional[float]]:
    return {
        "weight": _to_float(item.item_weight),
        "volume": _to_float(item.item_volume),
        "wide": _to_float(item.item_wide),
        "large": _to_float(item.item_large),
        "higth": _to_float(item.item_higth),
    }


def _images_from_item(item: TBItem) -> dict[str, Optional[str]]:
    out: dict[str, Optional[str]] = {}
    for idx, field_name in enumerate(IMAGE_FIELDS, start=1):
        value = getattr(item, field_name, None)
        out[str(idx)] = str(value) if value else None
    return out


def _is_timeout_exc(exc: BaseException) -> bool:
    return isinstance(exc, GbpUpstreamError) and exc.timeout


async def refresh_abm_from_gbp(
    db: Session,
    *,
    item_code: Optional[str] = None,
    item_id: Optional[int] = None,
    include_stock: bool = False,
    include_tax: bool = False,
) -> AbmRefreshResult:
    """Pull scriptItem + price lists for one ABM; upsert tb_item; never write precios_ml.

    GBP I/O runs before any DB write so the connection is not held across SOAP awaits.
    """
    if item_id is None and not item_code:
        raise ValueError("item_code or item_id is required")

    # Resolve item_id from Pricing mirror before any GBP call (Publicar main key).
    resolved_id, requested_code = _resolve_item_id_from_mirror(db, item_id=item_id, item_code=item_code)

    semaphore = asyncio.Semaphore(GBP_PARALLELISM)

    async def _fetch_all_gbp() -> tuple[
        dict[str, Any],
        int,
        list[Any],
        Optional[int],
        list[dict[str, Any]],
        list[str],
    ]:
        async with httpx.AsyncClient(timeout=GBP_TIMEOUT_SECONDS) as client:
            # Prefer mirror-resolved item_id; fall back to code-only for cold ABMs.
            row = await _fetch_script_item(
                client, item_id=resolved_id, item_code=None if resolved_id is not None else requested_code
            )
            live_id = _to_int(row.get("item_id"))
            if live_id is None:
                raise AbmNotFoundError()
            if resolved_id is not None and live_id != resolved_id:
                raise AbmNotFoundError()

            code = str(row.get("item_code") or "")
            if requested_code and not _codes_equal(code, requested_code):
                if item_id is not None or resolved_id is not None:
                    raise ValueError("item_id and item_code mismatch")
                raise AbmNotFoundError()

            soft_errors: list[str] = []
            price_tasks = [_fetch_price_final_pesos(client, semaphore, pl, live_id) for pl in ALL_PRICELIST_IDS]
            extras: list[Any] = []
            if include_stock:
                extras.append(_fetch_stock(client, semaphore, live_id))
            if include_tax:
                extras.append(_fetch_item_taxes(client, semaphore, live_id))

            gathered = await asyncio.gather(*price_tasks, *extras, return_exceptions=True)
            price_results = list(gathered[: len(ALL_PRICELIST_IDS)])
            extra_results = list(gathered[len(ALL_PRICELIST_IDS) :])

            stock: Optional[int] = None
            tax_rows: list[dict[str, Any]] = []
            extra_i = 0
            if include_stock:
                stock_res = extra_results[extra_i]
                extra_i += 1
                if isinstance(stock_res, BaseException):
                    soft_errors.append("stock_unavailable")
                    logger.warning("stock fetch failed for item_id=%s: %s", live_id, stock_res)
                else:
                    stock = stock_res
            if include_tax:
                tax_res = extra_results[extra_i]
                if isinstance(tax_res, BaseException):
                    soft_errors.append("tax_unavailable")
                    logger.warning("tax fetch failed for item_id=%s: %s", live_id, tax_res)
                else:
                    tax_rows = tax_res

            return row, live_id, price_results, stock, tax_rows, soft_errors

    try:
        row, resolved_id, price_results, stock, tax_rows, soft_errors = await asyncio.wait_for(
            _fetch_all_gbp(),
            timeout=GBP_TOTAL_BUDGET_SECONDS,
        )
    except asyncio.TimeoutError as exc:
        raise GbpUpstreamError("GBP upstream timeout", timeout=True) from exc

    prices: dict[str, Optional[float]] = {}
    usd_rates: dict[str, Optional[float]] = {}
    lists_ok: list[int] = []
    lists_missing: list[int] = []
    lists_error: list[int] = []
    any_timeout = False
    hard_failures = 0

    for result in price_results:
        if isinstance(result, BaseException):
            hard_failures += 1
            if _is_timeout_exc(result):
                any_timeout = True
            logger.warning("price list fetch failed: %s", result)
            continue
        pl_id, precio, cotiz = result
        key = str(pl_id)
        prices[key] = precio
        if cotiz is not None:
            usd_rates[key] = cotiz
        if precio is None:
            lists_missing.append(pl_id)
        else:
            lists_ok.append(pl_id)

    for pl_id in ALL_PRICELIST_IDS:
        key = str(pl_id)
        if key not in prices:
            prices[key] = None
            lists_missing.append(pl_id)
            lists_error.append(pl_id)

    if hard_failures == len(ALL_PRICELIST_IDS):
        raise GbpUpstreamError(
            "GBP upstream timeout" if any_timeout else "GBP upstream error",
            timeout=any_timeout,
        )

    # Short DB window: upsert + local enrichment only (no GBP awaits).
    upsert_tb_item(db, row)
    db.flush()

    comp_id = _to_int(row.get("comp_id"))
    item_query = db.query(TBItem).filter(TBItem.item_id == resolved_id)
    if comp_id is not None:
        item_query = item_query.filter(TBItem.comp_id == comp_id)
    else:
        item_query = item_query.order_by(TBItem.comp_id)
    item = item_query.first()
    if item is None:
        db.rollback()
        raise AbmNotFoundError()

    tax_percentage: Optional[float] = None
    if include_tax:
        tax_percentage = _tax_percentage_from_gbp_rows(db, tax_rows, item.comp_id)
        if tax_percentage is None:
            tax_percentage = _tax_percentage_local(db, resolved_id, item.comp_id)

    db.commit()

    meta: dict[str, Any] = {
        "gbp_item_refreshed": True,
        "lists_ok": lists_ok,
        "lists_missing": lists_missing,
        "lists_error": lists_error,
        "source": "live_gbp",
        "include_stock": include_stock,
        "include_tax": include_tax,
    }
    if soft_errors:
        meta["soft_errors"] = soft_errors

    return AbmRefreshResult(
        item_id=resolved_id,
        item_code=item.item_code,
        item_desc=item.item_desc,
        brand_id=item.brand_id,
        brand_desc=_brand_desc(db, item.brand_id),
        dimensions=_dimensions_from_item(item),
        images=_images_from_item(item),
        prices_final_pesos=prices,
        usd_rate_by_list=usd_rates,
        tax_percentage=tax_percentage,
        stock=stock,
        raw=_whitelist_raw(dict(item.raw or row)),
        meta=meta,
    )
