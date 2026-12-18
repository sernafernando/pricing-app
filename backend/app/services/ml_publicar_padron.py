"""ML-Publicar padrón: read `tb_item` mirror (no SOAP Item_funGetXMLData)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Query, Session

from app.models.tb_item import TBItem

# Gauss company in the ERP mirror (same convention as ventas_fuera / cost history).
DEFAULT_COMP_ID = 1

DEFAULT_PAGE_SIZE = 500
MAX_PAGE_SIZE = 1000


def _parse_gbp_bool(value: Any) -> bool:
    if value is None or value == "":
        return False
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "t", "yes", "y"):
        return True
    if text in ("0", "false", "f", "no", "n"):
        return False
    try:
        return bool(int(text))
    except (TypeError, ValueError):
        return False


def _parse_stock(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _watermark_expr():
    return func.coalesce(TBItem.item_lastUpdate_byProcess, TBItem.item_LastUpdate)


def _normalize_since(updated_since: Optional[datetime]) -> Optional[datetime]:
    """Compare against naive ERP timestamps: drop tz after converting to UTC."""
    if updated_since is None:
        return None
    if updated_since.tzinfo is not None:
        return updated_since.astimezone(timezone.utc).replace(tzinfo=None)
    return updated_since


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.isoformat()


@dataclass(frozen=True)
class PadronItem:
    item_id: int
    item_code: str
    item_desc: Optional[str]
    item_disabled: bool
    item_not4sale: bool
    stock: Optional[float]
    item_LastUpdate: Optional[str]
    item_lastUpdate_byProcess: Optional[str]
    updated_at: Optional[str]
    raw: dict[str, Any]


@dataclass(frozen=True)
class PadronPage:
    items: list[PadronItem]
    page: int
    page_size: int
    total: int
    has_more: bool


def _row_to_item(row: TBItem) -> PadronItem:
    raw = dict(row.raw) if isinstance(row.raw, dict) else {}
    disabled = _parse_gbp_bool(raw.get("item_disabled"))
    not4sale_val = raw.get("item_not4Sale")
    if not4sale_val is None:
        not4sale_val = raw.get("item_not4sale")
    not4sale = _parse_gbp_bool(not4sale_val)
    stock = _parse_stock(raw.get("stock"))
    watermark = row.item_lastUpdate_byProcess or row.item_LastUpdate
    return PadronItem(
        item_id=int(row.item_id),
        item_code=str(row.item_code or ""),
        item_desc=row.item_desc,
        item_disabled=disabled,
        item_not4sale=not4sale,
        stock=stock,
        item_LastUpdate=_iso(row.item_LastUpdate),
        item_lastUpdate_byProcess=_iso(row.item_lastUpdate_byProcess),
        updated_at=_iso(watermark),
        raw=raw,
    )


def _base_query(db: Session, updated_since: Optional[datetime]) -> Query:
    q = db.query(TBItem).filter(TBItem.comp_id == DEFAULT_COMP_ID)
    since = _normalize_since(updated_since)
    if since is not None:
        q = q.filter(_watermark_expr() > since)
    return q


def list_padron_page(
    db: Session,
    *,
    updated_since: Optional[datetime] = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> PadronPage:
    """Paginated delta over `tb_item` (mirror only; never calls GBP SOAP)."""
    if page < 1:
        raise ValueError("page must be >= 1")
    if page_size < 1 or page_size > MAX_PAGE_SIZE:
        raise ValueError(f"page_size must be between 1 and {MAX_PAGE_SIZE}")

    base = _base_query(db, updated_since)
    total = int(base.with_entities(func.count()).scalar() or 0)
    watermark = _watermark_expr()
    rows = (
        base.order_by(watermark.asc().nulls_last(), TBItem.item_id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    items = [_row_to_item(row) for row in rows]
    return PadronPage(
        items=items,
        page=page,
        page_size=page_size,
        total=total,
        has_more=(page * page_size) < total,
    )
