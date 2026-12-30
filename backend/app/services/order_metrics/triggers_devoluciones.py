"""What a sale given back through a claim reads that nothing watched (claims-in-total-gauss).

`situacion_de_venta` decides with the order's status and ML's coverage and with the shipment being delivered;
`EnvioDevolucionDeduccion` reads ML's billing, which arrives days after the return. A change of any of them recomputes
its sales, and only them. In Flex, status and delivery already recompute the whole shipment
(`triggers_flex_cancelado.py`): here they are the other modes', and the coverage is everyone's.

Coverage is compared as true or not: the first ingestion after `covered_by_marketplace` got a writer turns NULL into
false in every order, and that changes no number.

Migration immutability contract (`triggers.py`): this module is the LIVE definition; the migration
`20270224_claims_in_total_gauss.py` inlines its own FROZEN copy.
"""

from __future__ import annotations

from typing import List

from sqlalchemy.engine import Connection

_CREATE_STATEMENTS: List[str] = [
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

_DROP_STATEMENTS: List[str] = [
    "DROP TRIGGER IF EXISTS trg_order_metrics_return_charge_order ON ml_billing_charge_orders",
    "DROP TRIGGER IF EXISTS trg_order_metrics_return_charge ON ml_billing_charges",
    "DROP TRIGGER IF EXISTS trg_order_metrics_claim_shipment ON ml_shipments_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_claim_order ON ml_orders_ops",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_return_charge_order()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_return_charge()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_claim_shipment()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_claim_order()",
]


def create_claim_triggers(connection: Connection) -> None:
    """After `create_triggers`, whose `order_metrics_enqueue` it calls. Idempotent."""
    for statement in _CREATE_STATEMENTS:
        connection.exec_driver_sql(statement)


def drop_claim_triggers(connection: Connection) -> None:
    """Reverse of `create_claim_triggers`."""
    for statement in _DROP_STATEMENTS:
        connection.exec_driver_sql(statement)
