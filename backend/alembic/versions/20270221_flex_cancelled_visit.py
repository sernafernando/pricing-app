"""etiquetas_envio: whether they went to the buyer's home of a cancelled Flex sale

Revision ID: 20270221_flex_cancelled_visit
Revises: 20270218_serials_of_supplier_orders
Create Date: 2026-12-30

down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.

flex-cancelled-shipping-tick. Three empty columns in `etiquetas_envio` (what a person decided, when and who; NULL =
nobody, and ML's own visit rules) and three triggers that recompute the sales of a Flex shipment with a cancelled
order when what decides changes. No row changes.

- Frozen copy of `app/services/order_metrics/triggers_flex_cancelado.py` (migration immutability contract,
  `triggers.py`): that module is the LIVE definition and is never imported here.
- It locks `etiquetas_envio`, `ml_orders_ops`, `ml_shipments_ops` and `usuarios` for a moment; with
  `lock_timeout = '5s'` it fails fast instead of queueing the app behind it.
- Going back loses what people ticked.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270221_flex_cancelled_visit"
down_revision: Union[str, None] = "20270218_serials_of_supplier_orders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "etiquetas_envio"

_CREATE_STATEMENTS = [
    """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_flex_cancelled_order() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
BEGIN
    -- Every order of the shipment: one of them going live or cancelled changes them all.
    SELECT array_agg(o.order_id) INTO ids
    FROM ml_orders_ops AS o
    JOIN ml_shipments_ops AS s ON s.shipment_id = o.shipping_id AND s.logistic_type = 'self_service'
    WHERE o.shipping_id = NEW.shipping_id;
    PERFORM order_metrics_enqueue(ids, 'flex_cancelled_order');
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql
""",
    """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_flex_cancelled_shipment() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
BEGIN
    SELECT array_agg(o.order_id) INTO ids
    FROM ml_orders_ops AS o
    WHERE o.shipping_id = NEW.shipment_id
    HAVING bool_or(o.status = 'cancelled');
    PERFORM order_metrics_enqueue(ids, 'flex_cancelled_shipment');
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql
""",
    """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_flex_cancelled_visit() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
BEGIN
    -- Cast the label side, never the indexed BIGINT column. Manual labels (`MAN_...`) match no order.
    SELECT array_agg(o.order_id) INTO ids
    FROM ml_orders_ops AS o
    WHERE o.shipping_id = CASE WHEN NEW.shipping_id ~ '^[0-9]+$' THEN NEW.shipping_id::bigint END;
    PERFORM order_metrics_enqueue(ids, 'flex_cancelled_visit');
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql
""",
    "DROP TRIGGER IF EXISTS trg_order_metrics_flex_cancelled_order ON ml_orders_ops",
    """
CREATE TRIGGER trg_order_metrics_flex_cancelled_order
AFTER UPDATE OF status, covered_by_marketplace ON ml_orders_ops
FOR EACH ROW WHEN (
    NEW.shipping_id IS NOT NULL
    AND (OLD.status = 'cancelled' OR NEW.status = 'cancelled')
    AND (
        OLD.status IS DISTINCT FROM NEW.status
        OR OLD.covered_by_marketplace IS DISTINCT FROM NEW.covered_by_marketplace
    )
)
EXECUTE FUNCTION order_metrics_enqueue_flex_cancelled_order()
""",
    "DROP TRIGGER IF EXISTS trg_order_metrics_flex_cancelled_shipment ON ml_shipments_ops",
    """
CREATE TRIGGER trg_order_metrics_flex_cancelled_shipment
AFTER UPDATE OF status, raw_shipment ON ml_shipments_ops
FOR EACH ROW WHEN (
    NEW.logistic_type = 'self_service'
    AND (
        (OLD.status IS NOT DISTINCT FROM 'delivered') <> (NEW.status IS NOT DISTINCT FROM 'delivered')
        OR (OLD.raw_shipment #>> '{status_history,date_first_visit}')
            IS DISTINCT FROM (NEW.raw_shipment #>> '{status_history,date_first_visit}')
    )
)
EXECUTE FUNCTION order_metrics_enqueue_flex_cancelled_shipment()
""",
    "DROP TRIGGER IF EXISTS trg_order_metrics_etiquetas_envio_visita ON etiquetas_envio",
    """
CREATE TRIGGER trg_order_metrics_etiquetas_envio_visita
AFTER UPDATE OF visita_cobrada ON etiquetas_envio
FOR EACH ROW WHEN (OLD.visita_cobrada IS DISTINCT FROM NEW.visita_cobrada)
EXECUTE FUNCTION order_metrics_enqueue_flex_cancelled_visit()
""",
]

_DROP_STATEMENTS = [
    "DROP TRIGGER IF EXISTS trg_order_metrics_etiquetas_envio_visita ON etiquetas_envio",
    "DROP TRIGGER IF EXISTS trg_order_metrics_flex_cancelled_shipment ON ml_shipments_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_flex_cancelled_order ON ml_orders_ops",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_flex_cancelled_visit()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_flex_cancelled_shipment()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_flex_cancelled_order()",
]


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('flex_cancelled.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('flex_cancelled.lock_timeout_previous'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    op.add_column(TABLE, sa.Column("visita_cobrada", sa.Boolean(), nullable=True))
    op.add_column(TABLE, sa.Column("visita_cobrada_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        TABLE, sa.Column("visita_cobrada_usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True)
    )
    for statement in _CREATE_STATEMENTS:
        op.execute(statement)
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    for statement in _DROP_STATEMENTS:
        op.execute(statement)
    for column in ("visita_cobrada_usuario_id", "visita_cobrada_at", "visita_cobrada"):
        op.drop_column(TABLE, column)
    _restore_lock_timeout()
