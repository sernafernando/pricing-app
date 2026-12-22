"""Reads of the "Pedidos" tab (tn-pedidos-sombra S6): the shadow rows with their filters and counts, one row's comparison,
and GBP's `st_id` per payment kind. Read-only. A row exposes the TN order's number, dates, statuses and total, never
the buyer's name, email, phone or document."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.sale_order_header import SaleOrderHeader
from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import COMPARISON_STATUSES, TnOrderGbp
from app.services.tn_pedidos_sombra import constants as c

FILTERS = ("diff", "match", "review", "gbp_missing", "pending")
AREAS = (c.SSOS_AREA_COMERCIAL, c.SSOS_PAID)


def unexplained_fields(comparison: dict[str, Any] | None) -> list[str]:
    """The fields that differ with no explanation: not equal, not expected, not informational."""
    fields = (comparison or {}).get("fields") or {}
    return [
        name
        for name, entry in fields.items()
        if entry.get("equal") is False and not entry.get("expected") and not entry.get("informational")
    ]


_ROW_COLUMNS = (
    TnOrderGbp.tn_order_id,
    TnOrder.number,
    TnOrder.tn_created_at,
    TnOrder.status,
    TnOrder.payment_status,
    TnOrder.total,
    TnOrderGbp.state,
    TnOrderGbp.review_reasons,
    TnOrderGbp.payment_kind,
    TnOrderGbp.target_ssos_id,
    TnOrderGbp.comparison_status,
    TnOrderGbp.comparison,
    TnOrderGbp.gbp_soh_id,
    TnOrderGbp.gbp_bra_id,
    TnOrderGbp.would_actions,
    TnOrderGbp.built_at,
    TnOrderGbp.compared_at,
)


def _row(values: Any, *, with_comparison: bool = False) -> dict[str, Any]:
    data = dict(values._mapping)
    comparison = data["comparison"] if with_comparison else data.pop("comparison")
    data["unexplained"] = unexplained_fields(comparison)
    data["review_reasons"] = data["review_reasons"] or []
    data["would_actions"] = data["would_actions"] or []
    return data


def _base_query(db: Session, *columns: Any):
    return db.query(*columns).select_from(TnOrderGbp).outerjoin(TnOrder, TnOrder.tn_order_id == TnOrderGbp.tn_order_id)


def list_orders(
    db: Session, status: str | None, area: int | None, page: int, page_size: int
) -> tuple[list[dict[str, Any]], int]:
    """One page, newest TN order first. `status` is a comparison status, or `review` for the orders needing a person."""
    query = _base_query(db, *_ROW_COLUMNS)
    if status == "review":
        query = query.filter(TnOrderGbp.state == "review")
    elif status:
        query = query.filter(TnOrderGbp.comparison_status == status)
    if area is not None:
        query = query.filter(TnOrderGbp.target_ssos_id == area)
    total = query.with_entities(func.count()).order_by(None).scalar() or 0
    rows = (
        query.order_by(TnOrder.tn_created_at.desc(), TnOrderGbp.tn_order_id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return [_row(row) for row in rows], total


def get_order(db: Session, tn_order_id: int) -> dict[str, Any] | None:
    """One row with the payload, the whole comparison and the build error, or None."""
    row = (
        _base_query(db, *_ROW_COLUMNS, TnOrderGbp.payload, TnOrderGbp.error)
        .filter(TnOrderGbp.tn_order_id == tn_order_id)
        .first()
    )
    if row is None:
        return None
    return _row(row, with_comparison=True)


def summary(db: Session) -> dict[str, Any]:
    """Rows per filter and per area, and GBP's `st_id` per payment kind (over the orders GBP did create)."""
    by_status = dict(db.query(TnOrderGbp.comparison_status, func.count()).group_by(TnOrderGbp.comparison_status).all())
    counts = {name: by_status.get(name, 0) for name in COMPARISON_STATUSES}
    counts["review"] = db.query(func.count()).select_from(TnOrderGbp).filter(TnOrderGbp.state == "review").scalar() or 0
    by_target = dict(
        db.query(TnOrderGbp.target_ssos_id, func.count())
        .filter(TnOrderGbp.target_ssos_id.in_(AREAS))
        .group_by(TnOrderGbp.target_ssos_id)
        .all()
    )
    st_rows = (
        db.query(TnOrderGbp.payment_kind, SaleOrderHeader.st_id, func.count())
        .join(
            SaleOrderHeader,
            (SaleOrderHeader.comp_id == c.COMP_ID)
            & (SaleOrderHeader.bra_id == TnOrderGbp.gbp_bra_id)
            & (SaleOrderHeader.soh_id == TnOrderGbp.gbp_soh_id),
        )
        .filter(TnOrderGbp.payment_kind.isnot(None))
        .group_by(TnOrderGbp.payment_kind, SaleOrderHeader.st_id)
        .order_by(TnOrderGbp.payment_kind, SaleOrderHeader.st_id)
        .all()
    )
    return {
        "counts": {name: counts.get(name, 0) for name in FILTERS},
        "by_area": {str(area): by_target.get(area, 0) for area in AREAS},
        "st_id_by_payment_kind": [
            {"payment_kind": kind, "gbp_st_id": st_id, "orders": orders} for kind, st_id, orders in st_rows
        ],
    }
