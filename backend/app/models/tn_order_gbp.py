"""The shadow of "Pricing creates each Tienda Nube order in GBP" (tn-pedidos-sombra, migration `20270166_tn_order_gbp`).

One row per TN order, written only by the worker job `tienda_nube.orders_shadow`
(`app.services.tn_pedidos_sombra.runner`). It keeps the GBP order Pricing WOULD send (`payload`) and its comparison
with the order GBP's own TN module created (`comparison`). Nothing here is ever sent to GBP or Tienda Nube.

- `state`: `built` (the payload is complete), `review` (something needs a person: `review_reasons`) or `skipped`
  (a cancelled or voided TN order: nothing would be created).
- `comparison_status`: `match`, `diff` (a difference nobody explained), `gbp_missing` (GBP made no order 30 minutes after
  TN created it) or `pending`.
- `would_actions`: what a later phase would do to GBP's order, e.g. `move_ssos_10_to_20`, `cancel`, `cancel_manual`.

No personal data is stored here: no name, email, phone or document number.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB

from app.core.database import Base

STATES = ("built", "review", "skipped")
COMPARISON_STATUSES = ("match", "diff", "gbp_missing", "pending")


class TnOrderGbp(Base):
    __tablename__ = "tn_order_gbp"
    __table_args__ = (
        CheckConstraint("state IN ('built', 'review', 'skipped')", name="ck_tn_order_gbp_state"),
        CheckConstraint(
            "comparison_status IN ('match', 'diff', 'gbp_missing', 'pending')", name="ck_tn_order_gbp_comparison_status"
        ),
    )

    tn_order_id = Column(BigInteger, primary_key=True, autoincrement=False)
    state = Column(String(16), nullable=False, index=True)  # STATES
    review_reasons = Column(JSONB, nullable=False, default=list, server_default="[]")
    target_ssos_id = Column(Integer, nullable=True)  # 20 paid, 10 not paid; NULL when skipped
    payment_kind = Column(String(24), nullable=True)
    payload = Column(JSONB, nullable=True)  # the GBP order we would send
    built_at = Column(DateTime(timezone=True), nullable=False)
    tn_updated_at_seen = Column(
        DateTime(timezone=True), nullable=False, index=True
    )  # `tn_orders.tn_updated_at` built from
    gbp_soh_id = Column(BigInteger, nullable=True)
    gbp_bra_id = Column(Integer, nullable=True)
    comparison_status = Column(
        String(16), nullable=False, default="pending", server_default="pending", index=True
    )  # COMPARISON_STATUSES
    comparison = Column(JSONB, nullable=True)  # {"fields": {name: {ours, gbp, equal, expected}}, "context": {...}}
    compared_at = Column(DateTime(timezone=True), nullable=True)
    would_actions = Column(JSONB, nullable=False, default=list, server_default="[]")
    error = Column(Text, nullable=True)  # the exception class of a failed build, never its text
