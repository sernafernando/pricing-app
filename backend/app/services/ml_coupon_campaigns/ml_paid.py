"""The detail of the campaigns table's "Cupón pagado por ML" row (owner 22/12: "cupón pagado por ml está en gauss y está
en tp, cómo hacemos para identificarlo llegado el caso?"): its sales, per store, newest first. Read-only.

The sales are the ones the row counts (`report.ml_paid_sales`). A sale has no store when neither its publications nor,
if they are missing from the mirror, its recorded sale has a known one, or when they are of more than one store: those
are listed apart (`tienda` None), never in a store."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models.ml_orders_ops import MlOrderItemOps
from app.services.ml_coupon_campaigns.report import CouponSale, ml_paid_sales


@dataclass(frozen=True)
class PaidItem:
    item_id: str
    title: Optional[str]


@dataclass(frozen=True)
class PaidSale:
    order_id: int
    sold_at: datetime
    tienda: Optional[str]
    gross: Decimal
    units: int
    items: list[PaidItem]


@dataclass(frozen=True)
class PaidStore:
    tienda: Optional[str]
    orders: int
    gross: Decimal


@dataclass(frozen=True)
class PaidDetail:
    total: int
    stores: list[PaidStore] = field(default_factory=list)
    sales: list[PaidSale] = field(default_factory=list)


def _items(db: Session, order_ids: list[int]) -> dict[int, list[PaidItem]]:
    out: dict[int, list[PaidItem]] = {}
    if not order_ids:
        return out
    rows = (
        db.query(MlOrderItemOps.order_id, MlOrderItemOps.item_id, MlOrderItemOps.title)
        .filter(MlOrderItemOps.order_id.in_(order_ids))
        .order_by(MlOrderItemOps.id)
    )
    for order_id, item_id, title in rows:
        items = out.setdefault(int(order_id), [])
        if all(item.item_id != item_id for item in items):  # one publication sold in two variations is listed once
            items.append(PaidItem(item_id=item_id, title=title))
    return out


def ml_paid_detail(
    db: Session,
    desde: date,
    hasta: date,
    *,
    only: Optional[str] = None,
    tienda: Optional[str] = None,
    sin_tienda: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> PaidDetail:
    """One page of the sales, and every store's count and gross whatever store is asked. `tienda`: that store's sales;
    `sin_tienda`: those with no store. `only`: the single store a TP-Link-only user sees, which wins over both."""
    found, sold_at = ml_paid_sales(db, desde, hasta)
    if only is not None:
        found, tienda, sin_tienda = [s for s in found if s.tienda == only], only, False
    by_store: dict[Optional[str], list[CouponSale]] = {}
    for s in found:
        by_store.setdefault(s.tienda, []).append(s)
    stores = [
        PaidStore(tienda=name, orders=len(own), gross=sum((s.gross for s in own), Decimal("0")))
        for name, own in sorted(by_store.items(), key=lambda pair: (pair[0] is None, pair[0] or ""))
    ]
    if sin_tienda or tienda is not None:
        found = by_store.get(None if sin_tienda else tienda, [])
    found = sorted(found, key=lambda s: (sold_at[s.order_id], s.order_id), reverse=True)
    shown = found[(page - 1) * page_size : page * page_size]
    items = _items(db, [s.order_id for s in shown])
    return PaidDetail(
        total=len(found),
        stores=stores,
        sales=[
            PaidSale(
                order_id=s.order_id,
                sold_at=sold_at[s.order_id],
                tienda=s.tienda,
                gross=s.gross,
                units=s.units,
                items=items.get(s.order_id, []),
            )
            for s in shown
        ],
    )
