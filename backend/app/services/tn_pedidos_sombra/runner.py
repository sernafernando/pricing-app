"""One run of the shadow (tn-pedidos-sombra S5): build the GBP order Pricing would send for every TN order created from
`BACKLOG_START` (01/10, the owner's backlog start) that is new or changed since its row was built (`tn_updated_at` >
`tn_updated_at_seen`), and compare the rows not yet `match` with GBP's own order. Bounded (`limit` orders to build, as many rows to compare), idempotent, and it writes only `tn_order_gbp`: the
TN mirror, the links, the customers and GBP's order tables are only read. It never commits; the caller does.

A failure building one order marks that row `review` / `build_error` (the exception class, never its text, which may
carry the order's data) and the rest of the batch goes on."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, load_only

from app.models.tn_order import TnOrder, TnOrderItem
from app.models.tn_order_gbp import TnOrderGbp
from app.services.tn_pedidos_sombra import actions as actions_module
from app.services.tn_pedidos_sombra.builder import BuildResult, build, is_cancelled
from app.services.tn_pedidos_sombra.comparison import GbpOrder, compare
from app.services.tn_pedidos_sombra.constants import BACKLOG_START, BATCH_SIZE, LOOKUP_MARGIN
from app.services.tn_pedidos_sombra.context import load_context
from app.services.tn_pedidos_sombra.gbp_lookup import find_gbp_orders

logger = logging.getLogger(__name__)

# Only what the builder and the comparison read: never the raw payload nor the buyer's name, email or phone.
_ORDER_COLUMNS = (
    TnOrder.tn_order_id,
    TnOrder.number,
    TnOrder.status,
    TnOrder.payment_status,
    TnOrder.tn_created_at,
    TnOrder.tn_updated_at,
    TnOrder.paid_at,
    TnOrder.total,
    TnOrder.discount_gateway,
    TnOrder.discount_coupon,
    TnOrder.promotional_discount,
    TnOrder.shipping_pickup_type,
    TnOrder.shipping_cost_customer,
    TnOrder.gateway_name,
    TnOrder.payment_method,
    TnOrder.customer_id,
    TnOrder.cliente_id,
    TnOrder.cliente_match_source,
    TnOrder.billing_document_type,
)


@dataclass
class RunSummary:
    built: int = 0
    compared: int = 0
    errors: int = 0

    def detail(self) -> dict[str, int]:
        return {"built": self.built, "compared": self.compared, "errors": self.errors}


def _orders_to_build(db: Session, limit: int) -> list[TnOrder]:
    return (
        db.query(TnOrder)
        .options(load_only(*_ORDER_COLUMNS))
        .outerjoin(TnOrderGbp, TnOrderGbp.tn_order_id == TnOrder.tn_order_id)
        .filter(or_(TnOrderGbp.tn_order_id.is_(None), TnOrder.tn_updated_at > TnOrderGbp.tn_updated_at_seen))
        .filter(func.coalesce(TnOrder.tn_created_at, TnOrder.tn_updated_at) >= BACKLOG_START)
        .order_by(TnOrder.tn_updated_at.desc(), TnOrder.tn_order_id.desc())
        .limit(limit)
        .all()
    )


def _rows_to_compare(db: Session, skip_ids: set[int], limit: int) -> list[TnOrderGbp]:
    """Rows not yet `match`, the ones still waiting for GBP first, then the longest uncompared."""
    waiting_first = case((TnOrderGbp.comparison_status == "pending", 0), else_=1)
    query = db.query(TnOrderGbp).filter(TnOrderGbp.comparison_status != "match")
    if skip_ids:
        query = query.filter(TnOrderGbp.tn_order_id.notin_(skip_ids))
    return (
        query.order_by(waiting_first, TnOrderGbp.compared_at.asc().nullsfirst(), TnOrderGbp.tn_order_id)
        .limit(limit)
        .all()
    )


def _lines_by_order(db: Session, order_ids: set[int]) -> dict[int, list[TnOrderItem]]:
    lines: dict[int, list[TnOrderItem]] = defaultdict(list)
    if order_ids:
        for line in (
            db.query(TnOrderItem)
            .options(
                load_only(
                    TnOrderItem.tn_order_id,
                    TnOrderItem.tn_line_id,
                    TnOrderItem.variant_id,
                    TnOrderItem.price,
                    TnOrderItem.quantity,
                )
            )
            .filter(TnOrderItem.tn_order_id.in_(order_ids))
        ):
            lines[line.tn_order_id].append(line)
    return lines


def _apply_build(row: TnOrderGbp, order: TnOrder, result: BuildResult, now: datetime) -> None:
    row.state = result.state
    row.review_reasons = result.review_reasons
    row.target_ssos_id = result.target_ssos_id
    row.payment_kind = result.payment_kind
    row.payload = result.payload
    row.built_at = now
    row.tn_updated_at_seen = order.tn_updated_at
    row.error = None


def _apply_comparison(
    row: TnOrderGbp, order: TnOrder, gbp: GbpOrder | None, previous_target: int | None, now: datetime
):
    comparison = compare(
        row.payload,
        gbp,
        state=row.state,
        tn_created_at=order.tn_created_at or order.tn_updated_at,
        tn_paid_at=order.paid_at,
        now=now,
    )
    row.comparison_status = comparison.status
    row.comparison = comparison.as_json()
    row.compared_at = now
    row.gbp_soh_id = gbp.soh_id if gbp else None
    row.gbp_bra_id = gbp.bra_id if gbp else None
    row.would_actions = actions_module.would_actions(
        row.would_actions or [],
        previous_target=previous_target,
        target=row.target_ssos_id,
        cancelled=is_cancelled(order),
        gbp_ssos_id=gbp.ssos_id if gbp else None,
    )


def _mark_build_error(row: TnOrderGbp, order: TnOrder, error: Exception, now: datetime) -> None:
    _apply_build(row, order, BuildResult("review", ["build_error"]), now)
    row.error = type(error).__name__
    row.comparison_status = "pending"
    row.comparison = None
    row.compared_at = None


def run_shadow(
    db: Session,
    *,
    now: datetime,
    limit: int = BATCH_SIZE,
    keep_going: Callable[[], bool] = lambda: True,
) -> RunSummary:
    """Build up to `limit` new or changed orders (the newest first) and compare up to `limit` other rows not yet
    `match`. `keep_going` is asked between orders: when it says no, the rest waits for the next run."""
    summary = RunSummary()
    to_build = _orders_to_build(db, limit)
    build_ids = {order.tn_order_id for order in to_build}
    to_compare = _rows_to_compare(db, build_ids, limit)
    compare_orders = {
        order.tn_order_id: order
        for order in db.query(TnOrder)
        .options(load_only(*_ORDER_COLUMNS))
        .filter(TnOrder.tn_order_id.in_({row.tn_order_id for row in to_compare}))
    }
    orders = {order.tn_order_id: order for order in to_build} | compare_orders
    if not orders:
        return summary
    lines = _lines_by_order(db, build_ids)
    context = load_context(db, to_build, lines)
    since = min(order.tn_created_at or order.tn_updated_at for order in orders.values()) - LOOKUP_MARGIN
    gbp_orders = find_gbp_orders(db, set(orders), since)
    rows = {row.tn_order_id: row for row in db.query(TnOrderGbp).filter(TnOrderGbp.tn_order_id.in_(build_ids))}

    for order in to_build:
        if not keep_going():
            break
        row = rows.get(order.tn_order_id)
        previous_target = row.target_ssos_id if row else None
        if row is None:
            row = TnOrderGbp(tn_order_id=order.tn_order_id, would_actions=[])
            db.add(row)
        try:
            _apply_build(row, order, build(order, lines.get(order.tn_order_id, []), context), now)
            _apply_comparison(row, order, gbp_orders.get(order.tn_order_id), previous_target, now)
        except Exception as error:  # noqa: BLE001 - one bad order must not stop the batch
            logger.warning("tienda_nube.orders_shadow: order %s failed: %s", order.tn_order_id, type(error).__name__)
            _mark_build_error(row, order, error, now)
            summary.errors += 1
        else:
            summary.built += 1
            summary.compared += 1
    for row in to_compare:
        if not keep_going():
            break
        order = compare_orders.get(row.tn_order_id)
        if order is None:  # the TN order is gone from the mirror: nothing to compare against
            continue
        _apply_comparison(row, order, gbp_orders.get(row.tn_order_id), row.target_ssos_id, now)
        summary.compared += 1
    db.flush()
    return summary
