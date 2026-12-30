"""ml_order_metrics: which sales were given back through a claim, and what recomputes them

Revision ID: 20270224_claims_in_total_gauss
Revises: 20270221_flex_cancelled_visit
Create Date: 2026-12-30

down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced
(`20270222_cancelled_parcel_marks` and the 20270223 of `feat/claims-read-mark` may land first).

claims-in-total-gauss. One column in `ml_order_metrics` (false = not a return: a constant default, so no row is
rewritten) and four triggers that recompute a sale when ML's coverage, a cancellation, the delivery of a cancelled one
or ML's return charge changes. No stored number changes here.

- Frozen copy of `app/services/order_metrics/triggers_devoluciones.py` (migration immutability contract,
  `triggers.py`): that module is the LIVE definition and is never imported here.
- It locks `ml_order_metrics`, `ml_orders_ops`, `ml_shipments_ops` and the two billing tables for a moment; with
  `lock_timeout = '5s'` it fails fast instead of queueing the app behind it.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270224_claims_in_total_gauss"
down_revision: Union[str, None] = "20270221_flex_cancelled_visit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "ml_order_metrics"

_CREATE_STATEMENTS = [
    """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_claim_order() RETURNS TRIGGER AS $trg$
BEGIN
    PERFORM order_metrics_enqueue(ARRAY[NEW.order_id]::BIGINT[], 'claim_order');
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql
""",
    """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_claim_shipment() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
BEGIN
    SELECT array_agg(o.order_id) INTO ids
    FROM ml_orders_ops AS o
    WHERE o.shipping_id = NEW.shipment_id AND o.status = 'cancelled';
    PERFORM order_metrics_enqueue(ids, 'claim_shipment');
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql
""",
    """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_return_charge() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
BEGIN
    SELECT array_agg(l.order_id) INTO ids
    FROM ml_billing_charge_orders AS l
    WHERE l.detail_id = NEW.detail_id;
    PERFORM order_metrics_enqueue(ids, 'return_charge');
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql
""",
    """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_return_charge_order() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
BEGIN
    -- The charge is stored before its links. Every sale of it: they share the amount.
    SELECT array_agg(l.order_id) INTO ids
    FROM ml_billing_charges AS c
    JOIN ml_billing_charge_orders AS l ON l.detail_id = c.detail_id
    WHERE c.detail_id = NEW.detail_id AND c.detail_sub_type IN ('CDSD', 'BDSD');
    PERFORM order_metrics_enqueue(ids, 'return_charge');
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql
""",
    "DROP TRIGGER IF EXISTS trg_order_metrics_claim_order ON ml_orders_ops",
    """
CREATE TRIGGER trg_order_metrics_claim_order
AFTER UPDATE OF status, covered_by_marketplace ON ml_orders_ops
FOR EACH ROW WHEN (
    (OLD.covered_by_marketplace IS TRUE) <> (NEW.covered_by_marketplace IS TRUE)
    OR (OLD.status IS NOT DISTINCT FROM 'cancelled') <> (NEW.status IS NOT DISTINCT FROM 'cancelled')
)
EXECUTE FUNCTION order_metrics_enqueue_claim_order()
""",
    "DROP TRIGGER IF EXISTS trg_order_metrics_claim_shipment ON ml_shipments_ops",
    """
CREATE TRIGGER trg_order_metrics_claim_shipment
AFTER UPDATE OF status ON ml_shipments_ops
FOR EACH ROW WHEN (
    NEW.logistic_type IS DISTINCT FROM 'self_service'
    AND (OLD.status IS NOT DISTINCT FROM 'delivered') <> (NEW.status IS NOT DISTINCT FROM 'delivered')
)
EXECUTE FUNCTION order_metrics_enqueue_claim_shipment()
""",
    "DROP TRIGGER IF EXISTS trg_order_metrics_return_charge ON ml_billing_charges",
    """
CREATE TRIGGER trg_order_metrics_return_charge
AFTER UPDATE OF amount, detail_sub_type ON ml_billing_charges
FOR EACH ROW WHEN (
    (OLD.detail_sub_type IN ('CDSD', 'BDSD') OR NEW.detail_sub_type IN ('CDSD', 'BDSD'))
    AND (
        OLD.amount IS DISTINCT FROM NEW.amount
        OR OLD.detail_sub_type IS DISTINCT FROM NEW.detail_sub_type
    )
)
EXECUTE FUNCTION order_metrics_enqueue_return_charge()
""",
    "DROP TRIGGER IF EXISTS trg_order_metrics_return_charge_order ON ml_billing_charge_orders",
    """
CREATE TRIGGER trg_order_metrics_return_charge_order
AFTER INSERT ON ml_billing_charge_orders
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_return_charge_order()
""",
]

_DROP_STATEMENTS = [
    "DROP TRIGGER IF EXISTS trg_order_metrics_return_charge_order ON ml_billing_charge_orders",
    "DROP TRIGGER IF EXISTS trg_order_metrics_return_charge ON ml_billing_charges",
    "DROP TRIGGER IF EXISTS trg_order_metrics_claim_shipment ON ml_shipments_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_claim_order ON ml_orders_ops",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_return_charge_order()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_return_charge()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_claim_shipment()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_claim_order()",
]


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('claims_gauss.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('claims_gauss.lock_timeout_previous'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    op.add_column(TABLE, sa.Column("devuelta", sa.Boolean(), nullable=False, server_default=sa.false()))
    for statement in _CREATE_STATEMENTS:
        op.execute(statement)
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    for statement in _DROP_STATEMENTS:
        op.execute(statement)
    op.drop_column(TABLE, "devuelta")
    _restore_lock_timeout()
