"""ML-Publicar padrón: read the `tb_item` mirror (never SOAP Item_funGetXMLData).

Sync only (plain `Session`): the endpoint is a sync `def`, so FastAPI runs it in the threadpool
instead of blocking the event loop (the pattern that exhausted the pool on 11/11).

Timestamps: `tb_item` stores the ERP wall-clock (naive, Argentina local time). `updated_since` and the
cursor are compared in that same wall-clock; a tz-aware `updated_since` is converted to ART first.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import and_, null, or_
from sqlalchemy.orm import Session

from app.models.producto import ProductoERP
from app.models.tb_item import TBItem

# Gauss company in the ERP mirror (same convention as ventas_fuera / cost history).
DEFAULT_COMP_ID = 1
ERP_TZ = ZoneInfo("America/Argentina/Buenos_Aires")

DEFAULT_PAGE_SIZE = 500
MAX_PAGE_SIZE = 1000

# Explicit allowlist of `scriptItem` keys that may leave Pricing through the padrón.
# Anything not listed (item_cost, prices, margins, ...) never reaches Publicar.
PADRON_RAW_ALLOWLIST: frozenset[str] = frozenset(
    {
        "item_id",
        "item_code",
        "item_desc",
        "cat_id",
        "subcat_id",
        "brand_id",
        "item_liquidation",
        "item_expser",
        "item_disabled",
        "item_not4Sale",
        "item_not4sale",
        "item_cd",
        "item_LastUpdate",
        "item_lastUpdate_byProcess",
        "item_weight",
        "item_volume",
        "item_wide",
        "item_large",
        "item_higth",
    }
)


class InvalidCursorError(ValueError):
    """The opaque `cursor` is malformed."""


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


def _normalize_since(updated_since: Optional[datetime]) -> Optional[datetime]:
    """ERP wall-clock (naive ART): a tz-aware value is converted to ART, a naive one is taken as ART."""
    if updated_since is None:
        return None
    if updated_since.tzinfo is not None:
        return updated_since.astimezone(ERP_TZ).replace(tzinfo=None)
    return updated_since


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt is not None else None


def encode_cursor(watermark: Optional[datetime], item_id: int) -> str:
    """Opaque keyset cursor `(item_lastUpdate_byProcess, item_id)`; an empty watermark marks a NULL one."""
    raw = f"{_iso(watermark) or ''}|{item_id}".encode()
    return base64.urlsafe_b64encode(raw).decode()


def decode_cursor(cursor: str) -> tuple[Optional[datetime], int]:
    try:
        text = base64.urlsafe_b64decode(cursor.encode()).decode()
        stamp, _, raw_id = text.partition("|")
        return (datetime.fromisoformat(stamp) if stamp else None), int(raw_id)
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise InvalidCursorError("invalid cursor") from exc


@dataclass(frozen=True)
class PadronItem:
    item_id: int
    item_code: str
    item_desc: Optional[str]
    item_disabled: bool
    item_not4sale: bool
    active: bool
    stock: Optional[float]
    item_lastUpdate_byProcess: Optional[str]
    raw: dict[str, Any]


@dataclass(frozen=True)
class PadronPage:
    items: list[PadronItem]
    page_size: int
    has_more: bool
    next_cursor: Optional[str]


def _row_to_item(row: TBItem, stock: Any) -> PadronItem:
    source = row.raw if isinstance(row.raw, dict) else {}
    not4sale = source.get("item_not4Sale")
    if not4sale is None:
        not4sale = source.get("item_not4sale")
    disabled = _parse_gbp_bool(source.get("item_disabled"))
    not_for_sale = _parse_gbp_bool(not4sale)
    return PadronItem(
        item_id=int(row.item_id),
        item_code=str(row.item_code or ""),
        item_desc=row.item_desc,
        item_disabled=disabled,
        item_not4sale=not_for_sale,
        # `active` is added on top of the two flags; owner to confirm add vs replace before merge (PR #2785)
        active=not disabled and not not_for_sale,
        stock=_parse_stock(stock),
        item_lastUpdate_byProcess=_iso(row.item_lastUpdate_byProcess),
        raw={key: value for key, value in source.items() if key in PADRON_RAW_ALLOWLIST},
    )


def list_padron_page(
    db: Session,
    *,
    updated_since: Optional[datetime] = None,
    cursor: Optional[str] = None,
    page_size: int = DEFAULT_PAGE_SIZE,
    include_stock: bool = False,
) -> PadronPage:
    """Keyset page over `tb_item` ordered by `(item_lastUpdate_byProcess ASC NULLS LAST, item_id)`.

    Filtering and ordering use the bare `item_lastUpdate_byProcess` column so the
    `idx_tb_item_lastupdate_byprocess` index applies. A keyset cursor (not OFFSET) means an item
    updated mid-sync can never make the next page skip rows. Mirror only; never calls GBP SOAP.

    `include_stock` adds `productos_erp.stock` (depósito 1, written by the ERP sync) through a LEFT JOIN
    in the same page query, so a page is one statement (no per-item lookup); an item without a
    `productos_erp` row gets `stock = None`.
    """
    if page_size < 1 or page_size > MAX_PAGE_SIZE:
        raise ValueError(f"page_size must be between 1 and {MAX_PAGE_SIZE}")

    mark = TBItem.item_lastUpdate_byProcess
    if include_stock:
        query = db.query(TBItem, ProductoERP.stock).outerjoin(ProductoERP, ProductoERP.item_id == TBItem.item_id)
    else:
        query = db.query(TBItem, null())
    query = query.filter(TBItem.comp_id == DEFAULT_COMP_ID)
    since = _normalize_since(updated_since)
    if since is not None:
        query = query.filter(mark > since)  # NULL watermark never counts as "updated since"
    if cursor:
        last_mark, last_id = decode_cursor(cursor)
        if last_mark is None:
            query = query.filter(and_(mark.is_(None), TBItem.item_id > last_id))
        else:
            query = query.filter(
                or_(
                    mark > last_mark,
                    and_(mark == last_mark, TBItem.item_id > last_id),
                    mark.is_(None),
                )
            )
    rows = query.order_by(mark.asc().nulls_last(), TBItem.item_id.asc()).limit(page_size + 1).all()
    has_more = len(rows) > page_size
    rows = rows[:page_size]
    items = [_row_to_item(row, stock) for row, stock in rows]
    last = rows[-1][0] if rows else None
    next_cursor = encode_cursor(last.item_lastUpdate_byProcess, int(last.item_id)) if has_more else None
    return PadronPage(items=items, page_size=page_size, has_more=has_more, next_cursor=next_cursor)
