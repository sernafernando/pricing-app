"""What a cancelled Flex sale reads that nothing watched (flex-cancelled-shipping-tick).

`flex_cancelado.py` decides with the order's status and coverage, the shipment being delivered, ML's first visit to
the buyer's home and what a person ticked. A change of any of them recomputes the orders of that shipment, and only
them: each trigger looks for a cancelled order in a Flex shipment before it enqueues, so the thousands of status
changes of a live sale enqueue nothing.

New triggers next to the existing ones, which stay untouched. Payments already fan out to the shipment
(`triggers_shipment_costs.py`), and a new shipment or label enqueues on INSERT.

Migration immutability contract (`triggers.py`): this module is the LIVE definition; the migration
`20270221_flex_cancelled_visit.py` inlines its own FROZEN copy.
"""

from __future__ import annotations

from typing import List

from sqlalchemy.engine import Connection

_CREATE_STATEMENTS: List[str] = [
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

_DROP_STATEMENTS: List[str] = [
    "DROP TRIGGER IF EXISTS trg_order_metrics_etiquetas_envio_visita ON etiquetas_envio",
    "DROP TRIGGER IF EXISTS trg_order_metrics_flex_cancelled_shipment ON ml_shipments_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_flex_cancelled_order ON ml_orders_ops",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_flex_cancelled_visit()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_flex_cancelled_shipment()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_flex_cancelled_order()",
]


def create_flex_cancelled_triggers(connection: Connection) -> None:
    """After `create_triggers`, whose `order_metrics_enqueue` it calls. Idempotent."""
    for statement in _CREATE_STATEMENTS:
        connection.exec_driver_sql(statement)


def drop_flex_cancelled_triggers(connection: Connection) -> None:
    """Reverse of `create_flex_cancelled_triggers`."""
    for statement in _DROP_STATEMENTS:
        connection.exec_driver_sql(statement)
