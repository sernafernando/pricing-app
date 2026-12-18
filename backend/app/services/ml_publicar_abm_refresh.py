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
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.tb_brand import TBBrand
from app.models.tb_item import TBItem
from app.models.tb_item_taxes import TBItemTaxes
from app.models.tb_tax_name import TBTaxName
from app.services.tb_item_row import IMAGE_FIELDS, upsert_tb_item

logger = logging.getLogger(__name__)

# Web ML lists already synced by cron into precios_ml, plus PVP lists returned live-only.
WEB_PRICELIST_IDS: tuple[int, ...] = (4, 17, 14, 13, 23)
PVP_PRICELIST_IDS: tuple[int, ...] = (12, 18, 19, 20, 21)
ALL_PRICELIST_IDS: tuple[int, ...] = WEB_PRICELIST_IDS + PVP_PRICELIST_IDS

GBP_TIMEOUT_SECONDS = 60.0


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
    cotizacion_dolar_by_list: dict[str, Optional[float]]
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


async def _gbp_get(client: httpx.AsyncClient, params: dict[str, Any]) -> Any:
    try:
        response = await client.get(settings.GBP_PARSER_URL, params=params)
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException as exc:
        raise GbpUpstreamError("GBP upstream timeout", timeout=True) from exc
    except httpx.HTTPError as exc:
        raise GbpUpstreamError(f"GBP upstream error: {exc}") from exc


async def _fetch_script_item(
    client: httpx.AsyncClient, *, item_id: Optional[int], item_code: Optional[str]
) -> dict[str, Any]:
    params: dict[str, Any] = {"strScriptLabel": "scriptItem"}
    if item_id is not None:
        params["itemID"] = item_id
    if item_code:
        params["itemCode"] = item_code
    data = await _gbp_get(client, params)
    if not isinstance(data, list) or not data:
        raise AbmNotFoundError()
    row = data[0]
    if not isinstance(row, dict):
        raise AbmNotFoundError()
    return row


async def _fetch_price_final_pesos(
    client: httpx.AsyncClient, pricelist_id: int, item_id: int
) -> tuple[int, Optional[float], Optional[float]]:
    """SOAP PriceListItems_funGetXMLData with pItem=item_id (spike: never used in prod before; was always -1)."""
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
    row = data[0] if isinstance(data[0], dict) else {}
    return (
        pricelist_id,
        _to_float(row.get("prli_price_Final_Pesos")),
        _to_float(row.get("Cotizacion_Dolar")),
    )


async def _fetch_stock(client: httpx.AsyncClient, item_id: int) -> Optional[int]:
    data = await _gbp_get(
        client,
        {"opName": "ItemStorage_funGetXMLData", "intStor_id": 1, "intItem_id": item_id},
    )
    if not isinstance(data, list) or not data:
        return None
    for row in data:
        if not isinstance(row, dict):
            continue
        rid = _to_int(row.get("item_id"))
        if rid == item_id:
            return _to_int(row.get("Stock"))
    first = data[0] if isinstance(data[0], dict) else {}
    return _to_int(first.get("Stock"))


async def _fetch_item_taxes(client: httpx.AsyncClient, item_id: int) -> list[dict[str, Any]]:
    data = await _gbp_get(client, {"strScriptLabel": "scriptItemTaxes", "itemID": item_id})
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def _brand_desc(db: Session, brand_id: Optional[int]) -> Optional[str]:
    if brand_id is None:
        return None
    brand = db.query(TBBrand).filter(TBBrand.brand_id == brand_id).first()
    return brand.brand_desc if brand else None


def _tax_percentage_local(db: Session, item_id: int) -> Optional[float]:
    row = (
        db.query(TBTaxName.tax_percentage)
        .join(
            TBItemTaxes,
            (TBItemTaxes.comp_id == TBTaxName.comp_id) & (TBItemTaxes.tax_id == TBTaxName.tax_id),
        )
        .filter(TBItemTaxes.item_id == item_id)
        .first()
    )
    if not row or row[0] is None:
        return None
    return float(row[0]) if isinstance(row[0], (int, float, Decimal)) else _to_float(row[0])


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


async def refresh_abm_from_gbp(
    db: Session,
    *,
    item_code: Optional[str] = None,
    item_id: Optional[int] = None,
    include_stock: bool = False,
    include_tax: bool = False,
) -> AbmRefreshResult:
    """Pull scriptItem + price lists for one ABM; upsert tb_item; never write precios_ml."""
    if item_id is None and not item_code:
        raise ValueError("item_code or item_id is required")

    async with httpx.AsyncClient(timeout=GBP_TIMEOUT_SECONDS) as client:
        row = await _fetch_script_item(client, item_id=item_id, item_code=item_code)
        resolved_id = _to_int(row.get("item_id"))
        if resolved_id is None:
            raise AbmNotFoundError()
        if item_id is not None and resolved_id != item_id:
            raise AbmNotFoundError()
        code = str(row.get("item_code") or "")
        if item_id is not None and item_code and code and code != item_code:
            raise ValueError("item_id and item_code mismatch")

        upsert_tb_item(db, row)
        db.flush()

        price_tasks = [_fetch_price_final_pesos(client, pl, resolved_id) for pl in ALL_PRICELIST_IDS]
        stock_task = _fetch_stock(client, resolved_id) if include_stock else None
        tax_task = _fetch_item_taxes(client, resolved_id) if include_tax else None

        gather_targets: list[Any] = [asyncio.gather(*price_tasks, return_exceptions=True)]
        if stock_task is not None:
            gather_targets.append(stock_task)
        if tax_task is not None:
            gather_targets.append(tax_task)

        gathered = await asyncio.gather(*gather_targets, return_exceptions=True)
        price_results = gathered[0]
        if isinstance(price_results, BaseException):
            if isinstance(price_results, GbpUpstreamError):
                raise price_results
            raise GbpUpstreamError(str(price_results)) from price_results

        stock: Optional[int] = None
        tax_rows: list[dict[str, Any]] = []
        extra_i = 1
        if include_stock:
            stock_res = gathered[extra_i]
            extra_i += 1
            if isinstance(stock_res, GbpUpstreamError):
                raise stock_res
            if isinstance(stock_res, BaseException):
                raise GbpUpstreamError(str(stock_res)) from stock_res
            stock = stock_res
        if include_tax:
            tax_res = gathered[extra_i]
            if isinstance(tax_res, GbpUpstreamError):
                raise tax_res
            if isinstance(tax_res, BaseException):
                raise GbpUpstreamError(str(tax_res)) from tax_res
            tax_rows = tax_res

    prices: dict[str, Optional[float]] = {}
    cotizaciones: dict[str, Optional[float]] = {}
    lists_ok: list[int] = []
    lists_missing: list[int] = []
    lists_error: list[int] = []

    for result in price_results:
        if isinstance(result, BaseException):
            # One list failed: mark unknown which — treat as upstream if all fail below.
            logger.warning("price list fetch failed: %s", result)
            continue
        pl_id, precio, cotiz = result
        key = str(pl_id)
        prices[key] = precio
        if cotiz is not None:
            cotizaciones[key] = cotiz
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

    item = db.query(TBItem).filter(TBItem.item_id == resolved_id).order_by(TBItem.comp_id).first()
    if item is None:
        raise AbmNotFoundError()

    tax_percentage: Optional[float] = None
    if include_tax:
        # Prefer freshly pulled tax ids joined to local percentages; fall back to local mirror only.
        for tax_row in tax_rows:
            tax_id = _to_int(tax_row.get("tax_id"))
            if tax_id is None:
                continue
            name = db.query(TBTaxName).filter(TBTaxName.tax_id == tax_id).first()
            if name and name.tax_percentage is not None:
                tax_percentage = float(name.tax_percentage)
                break
        if tax_percentage is None:
            tax_percentage = _tax_percentage_local(db, resolved_id)

    db.commit()

    return AbmRefreshResult(
        item_id=resolved_id,
        item_code=item.item_code,
        item_desc=item.item_desc,
        brand_id=item.brand_id,
        brand_desc=_brand_desc(db, item.brand_id),
        dimensions=_dimensions_from_item(item),
        images=_images_from_item(item),
        prices_final_pesos=prices,
        cotizacion_dolar_by_list=cotizaciones,
        tax_percentage=tax_percentage,
        stock=stock,
        raw=dict(item.raw or row),
        meta={
            "gbp_item_refreshed": True,
            "lists_ok": lists_ok,
            "lists_missing": lists_missing,
            "lists_error": lists_error,
            "source": "live_gbp",
            "include_stock": include_stock,
            "include_tax": include_tax,
        },
    )
