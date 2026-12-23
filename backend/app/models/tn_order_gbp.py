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

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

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


# --- Sending to GBP (tn-pedidos-gbp, migration `20270176_tn_pedidos_gbp`) ---------------------------------------------

CONFIG_ID = 1
SEND_STATES = ("sending", "created", "uncertain", "failed", "gbp_exists")


class TnPedidosGbpConfig(Base):
    """The switch of "Pricing creates each TN order in GBP" (owner 22/12: "ponele un switch al p3"). One row (id 1),
    OFF until a person with `tienda_nube.enviar_pedidos_gbp` turns it on from the "Pedidos" tab.

    - `only_orders`: TN order ids. Empty = every order; otherwise only these (to try a few orders first).
    - `send_from`: orders TN created before it are never sent (the backlog stays where GBP's module left it).
    Every change leaves a row in `tn_pedidos_gbp_config_historial`."""

    __tablename__ = "tn_pedidos_gbp_config"

    id = Column(Integer, primary_key=True, autoincrement=False)
    enabled = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    only_orders = Column(JSONB, nullable=False, default=list, server_default="[]")
    send_from = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    updated_by_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)


class TnPedidosGbpConfigHistorial(Base):
    __tablename__ = "tn_pedidos_gbp_config_historial"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    cambiado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    antes = Column(JSONB, nullable=False)
    despues = Column(JSONB, nullable=False)


class TnOrderGbpEnvio(Base):
    """One row per TN order Pricing sent, or is sending, to GBP: the claim that keeps an order from being created
    twice (`app.services.tn_pedidos_gbp.envio`).

    - `sending`: claimed, the calls are running (a row left here by a dead process is treated as `uncertain`);
    - `created`: GBP gave `soh_id`; `annotation_done` / `ssos_id` say which follow-up calls already went through.
      `created_by_v5`: Pricing's own V5 created it (only then does Pricing move its state); a failed follow-up is
      retried at `follow_up_next_at`, `follow_up_attempts` times at most;
    - `uncertain`: GBP may have created it; only a lookup in GBP settles it, it is never resent;
    - `failed`: GBP created nothing; retried at `next_attempt_at` while `attempts` is under the limit;
    - `gbp_exists`: GBP already had an order for it (its own TN module, or a lookup); nothing was sent.
    `error` keeps the exception class or GBP's code, never the order's data."""

    __tablename__ = "tn_order_gbp_envio"
    __table_args__ = (
        CheckConstraint(
            "state IN ('sending', 'created', 'uncertain', 'failed', 'gbp_exists')", name="ck_tn_order_gbp_envio_state"
        ),
    )

    tn_order_id = Column(BigInteger, primary_key=True, autoincrement=False)
    state = Column(String(16), nullable=False, index=True)
    soh_id = Column(BigInteger, nullable=True)
    ssos_id = Column(Integer, nullable=True)  # the state Pricing last set on GBP's order
    annotation_done = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    claimed_at = Column(DateTime(timezone=True), nullable=False)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True)
    created_by_v5 = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    follow_up_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    follow_up_next_at = Column(DateTime(timezone=True), nullable=True)
    error = Column(Text, nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
