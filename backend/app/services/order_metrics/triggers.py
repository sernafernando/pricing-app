"""Enqueue functions + per-order row-level triggers (ventas-ml-rediseno PR4,
design D3, D7, D8). Postgres-only DDL, applied EXPLICITLY by the
`create_triggers`/`drop_triggers` calls below -- invoked directly by the
dedicated `pg_order_metrics_triggers_engine` test fixture
(`tests/conftest.py`) for tests, and, as a FROZEN point-in-time copy inlined
at authoring time, by the PR4 Alembic migration
(`alembic/versions/20260923_ml_order_metrics_triggers_orders.py`). Never by
a global SQLAlchemy metadata event.

Deviation from the design's literal "applied ... by an after_create
listener" (D3/D7/D8): `MlOrderMetricsDirty.__table__` is SHARED by several
PRE-EXISTING PR1/PR3 fixtures (`pg_order_metrics_engine`, `pg_worker_engine`)
that create it WITHOUT the six sibling input tables this DDL references --
a global `after_create` listener on that table fired for every one of them
too and broke with `UndefinedTable: ml_shipments_ops` the moment this PR's
fixture and the pre-existing ones coexisted in the same test session.
Explicit `create_triggers`/`drop_triggers` calls from the exact fixture (and
the migration's own frozen copy) that own the six input tables are the only
thing safe to fire unconditionally; SQLite `create_all` never calls either
of these (design D8's own guarantee still holds).

Migration immutability contract: this module is the LIVE definition,
consumed by test fixtures and by any FUTURE migration that has not been
authored yet. Once a migration has inlined a copy of these statements
(frozen at that point in time -- see the PR4 migration above), that copy is
never re-synced when this module changes. A later PR that needs to add or
change trigger DDL adds a NEW list (or a new module) and a NEW migration
that inlines its own frozen copy; it never edits `_CREATE_STATEMENTS` /
`_DROP_STATEMENTS` in a way that changes what an already-shipped migration
would produce on replay. `CREATE TRIGGER` is not idempotent, so a shipped
migration that silently started creating a different trigger set would
either collide with a later migration's own `CREATE TRIGGER` or leave a
fresh database with a different trigger set than production has.

Two enqueue helpers, DIFFERENT conflict semantics (design D3 rev 3):
- `order_metrics_enqueue(ids, reason)` -- the ONLY one called by triggers
  below. Bumps `version`, resets `attempts`/`last_error`/`suspect` (a new
  input write is a new chance -- un-parks a poisoned order), never touches
  the claim columns (an in-flight claim stays owned; the version bump alone
  forces that worker's release to leave the row dirty -- D5 fence).
- `order_metrics_enqueue_system(ids, reason)` -- reconcile/divergence only
  (PR6), `ON CONFLICT DO NOTHING`: never un-parks, never bumps version.

Both fold every `pg_notify('order_metrics_dirty', '')` call inside one
transaction into ONE delivery (Postgres's own NOTIFY semantics -- no extra
code needed) and only deliver on COMMIT, never on ROLLBACK (design D3).

No-op writes never enqueue (design D3 rev 5): every UPDATE trigger below
carries a `WHEN (... IS DISTINCT FROM ...)` guard over exactly the columns
`compute_order_metrics`'s formula chain reads from that table, so a sweep
that re-upserts identical values -- or un-parks nothing -- enqueues nothing.

Postgres trigger restrictions (design D3 rev 7): every trigger here is
ROW-level, so `UPDATE OF <cols>` plus a row-level `WHEN` clause is valid
(the transition-table / no-column-list restriction applies only to the
STATEMENT-level config triggers PR5 ships).
"""

from __future__ import annotations

from typing import List

from sqlalchemy.engine import Connection

# Tables `compute_order_metrics` (PR1.T6/D7) actually reads THAT HAVE AN
# ENQUEUE TRIGGER. PR4.T10/T11's read-set guard fails the moment
# `compute_order_metrics` starts reading a table missing here -- see
# `app/services/order_metrics/read_set_guard.py`. PR4 shipped the first six
# (per-order ROW triggers); PR5 (design D3 statement-level scope, D11) adds
# the five config tables plus `etiquetas_envio`, all via
# `app/services/order_metrics/triggers_config.py`. Table NAMES are the real
# DB table names (`Model.__tablename__`), not the model class names --
# `ml_venta_varios_pct` (model `VariosVentaPct`) and `cp_cordones` (model
# `CodigoPostalCordon`) are the two that differ.
TRIGGERED_TABLES = frozenset(
    {
        "ml_orders_ops",
        "ml_order_items_ops",
        "ml_order_item_costos",
        "ml_payments_ops",
        "ml_payment_charges",
        "ml_shipments_ops",
        "etiquetas_envio",
        "ml_venta_varios_pct",
        # ventas-ml-impuestos-informativos: `triggers_tax_treatment.py`.
        "ml_venta_impuesto_tratamiento",
        "logistica_costo_cordon",
        "cp_cordones",
        "configuracion",
        "transportes",
        # claims-in-total-gauss: `triggers_devoluciones.py`.
        "ml_billing_charges",
        "ml_billing_charge_orders",
    }
)


_ENQUEUE_FUNCTIONS_SQL = """
CREATE OR REPLACE FUNCTION order_metrics_enqueue(ids BIGINT[], reason TEXT)
RETURNS VOID AS $order_metrics_enqueue$
BEGIN
    IF ids IS NULL OR array_length(ids, 1) IS NULL THEN
        RETURN;
    END IF;
    INSERT INTO ml_order_metrics_dirty (order_id, version, reason, enqueued_at, attempts, last_error, suspect)
    SELECT DISTINCT x, 1, reason, now(), 0, NULL, false FROM unnest(ids) AS x ORDER BY x
    ON CONFLICT (order_id) DO UPDATE SET
        version = ml_order_metrics_dirty.version + 1,
        enqueued_at = now(),
        reason = EXCLUDED.reason,
        attempts = 0,
        last_error = NULL,
        suspect = false;
    PERFORM pg_notify('order_metrics_dirty', '');
END;
$order_metrics_enqueue$ LANGUAGE plpgsql;
"""

_ENQUEUE_SYSTEM_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_system(ids BIGINT[], reason TEXT)
RETURNS VOID AS $order_metrics_enqueue_system$
BEGIN
    IF ids IS NULL OR array_length(ids, 1) IS NULL THEN
        RETURN;
    END IF;
    INSERT INTO ml_order_metrics_dirty (order_id, version, reason, enqueued_at, attempts, last_error, suspect)
    SELECT DISTINCT x, 1, reason, now(), 0, NULL, false FROM unnest(ids) AS x
    ON CONFLICT (order_id) DO NOTHING;
    PERFORM pg_notify('order_metrics_dirty', '');
END;
$order_metrics_enqueue_system$ LANGUAGE plpgsql;
"""

_ORDERS_OPS_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_orders_ops() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
    sibling_ids BIGINT[];
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- Flex split divisor: a DELETE changes it for every SURVIVING
        -- sibling sharing OLD.shipping_id (F7 fix -- the divisor is
        -- `COUNT(order_id) GROUP BY shipping_id`, computed at read time).
        IF OLD.shipping_id IS NOT NULL THEN
            SELECT COALESCE(array_agg(order_id), ARRAY[]::BIGINT[]) INTO sibling_ids
            FROM ml_orders_ops
            WHERE shipping_id = OLD.shipping_id AND order_id <> OLD.order_id;
        ELSE
            sibling_ids := ARRAY[]::BIGINT[];
        END IF;
        PERFORM order_metrics_enqueue(ARRAY[OLD.order_id] || sibling_ids, 'ml_orders_ops_delete');
        RETURN OLD;
    END IF;

    ids := ARRAY[NEW.order_id];
    IF TG_OP = 'INSERT' THEN
        -- Flex split divisor: an INSERT changes it for every OTHER order
        -- already sharing NEW.shipping_id (F7 fix, same reasoning as DELETE).
        IF NEW.shipping_id IS NOT NULL THEN
            SELECT COALESCE(array_agg(order_id), ARRAY[]::BIGINT[]) INTO sibling_ids
            FROM ml_orders_ops
            WHERE shipping_id = NEW.shipping_id AND order_id <> NEW.order_id;
            ids := ids || sibling_ids;
        END IF;
    ELSIF TG_OP = 'UPDATE' AND OLD.shipping_id IS DISTINCT FROM NEW.shipping_id THEN
        -- Flex split divisor: a shipping_id change also enqueues every OTHER
        -- order that shares OLD or NEW shipping_id (design D3 scope).
        SELECT COALESCE(array_agg(order_id), ARRAY[]::BIGINT[]) INTO sibling_ids
        FROM ml_orders_ops
        WHERE shipping_id IN (OLD.shipping_id, NEW.shipping_id) AND order_id <> NEW.order_id;
        ids := ids || sibling_ids;
    END IF;

    PERFORM order_metrics_enqueue(
        ids,
        CASE WHEN TG_OP = 'INSERT' THEN 'ml_orders_ops_insert' ELSE 'ml_orders_ops_update' END
    );
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql;

CREATE TRIGGER trg_order_metrics_orders_ops_insert
AFTER INSERT ON ml_orders_ops
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_orders_ops();

CREATE TRIGGER trg_order_metrics_orders_ops_update
AFTER UPDATE OF shipping_id, date_created, has_no_shipping_tag, pack_id ON ml_orders_ops
FOR EACH ROW WHEN (
    OLD.shipping_id IS DISTINCT FROM NEW.shipping_id
    OR OLD.date_created IS DISTINCT FROM NEW.date_created
    OR OLD.has_no_shipping_tag IS DISTINCT FROM NEW.has_no_shipping_tag
    OR OLD.pack_id IS DISTINCT FROM NEW.pack_id
)
EXECUTE FUNCTION order_metrics_enqueue_orders_ops();

CREATE TRIGGER trg_order_metrics_orders_ops_delete
AFTER DELETE ON ml_orders_ops
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_orders_ops();
"""

_ORDER_ITEMS_OPS_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_order_items_ops() RETURNS TRIGGER AS $trg$
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM order_metrics_enqueue(ARRAY[OLD.order_id], 'ml_order_items_ops_delete');
        RETURN OLD;
    END IF;
    PERFORM order_metrics_enqueue(
        ARRAY[NEW.order_id],
        CASE WHEN TG_OP = 'INSERT' THEN 'ml_order_items_ops_insert' ELSE 'ml_order_items_ops_update' END
    );
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql;

CREATE TRIGGER trg_order_metrics_items_ops_insert
AFTER INSERT ON ml_order_items_ops
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_order_items_ops();

-- Read set (design D7 chain): quantity/unit_price/full_unit_price/sale_fee
-- feed the neto and cost calculations; title/listing_type_id/seller_sku/
-- raw_item do not.
CREATE TRIGGER trg_order_metrics_items_ops_update
AFTER UPDATE OF quantity, unit_price, full_unit_price, sale_fee ON ml_order_items_ops
FOR EACH ROW WHEN (
    OLD.quantity IS DISTINCT FROM NEW.quantity
    OR OLD.unit_price IS DISTINCT FROM NEW.unit_price
    OR OLD.full_unit_price IS DISTINCT FROM NEW.full_unit_price
    OR OLD.sale_fee IS DISTINCT FROM NEW.sale_fee
)
EXECUTE FUNCTION order_metrics_enqueue_order_items_ops();

CREATE TRIGGER trg_order_metrics_items_ops_delete
AFTER DELETE ON ml_order_items_ops
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_order_items_ops();
"""

# `order_metrics_enqueue` for an input that is NOT urgent (metricas-ml-tplink-
# mode P3): the TP cost backfill fills `costo_tp_unitario_ars` on tens of
# thousands of rows, and as a live reason it would delay the recompute of new
# sales. A new row is queued in the BULK tier (`reconcile`, see
# `queue.BULK_REASONS`); an already-queued row keeps its reason (a live one
# stays live) and its place, but its version is bumped like any input write,
# so a claim in flight is fenced and the change is never lost.
_ENQUEUE_TP_COST_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_tp_cost(ids BIGINT[])
RETURNS VOID AS $order_metrics_enqueue_tp_cost$
BEGIN
    IF ids IS NULL OR array_length(ids, 1) IS NULL THEN
        RETURN;
    END IF;
    INSERT INTO ml_order_metrics_dirty (order_id, version, reason, enqueued_at, attempts, last_error, suspect)
    SELECT DISTINCT x, 1, 'reconcile', now(), 0, NULL, false FROM unnest(ids) AS x ORDER BY x
    ON CONFLICT (order_id) DO UPDATE SET
        version = ml_order_metrics_dirty.version + 1,
        attempts = 0,
        last_error = NULL,
        suspect = false;
    PERFORM pg_notify('order_metrics_dirty', '');
END;
$order_metrics_enqueue_tp_cost$ LANGUAGE plpgsql;
"""

_ORDER_ITEM_COSTOS_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_order_item_costos() RETURNS TRIGGER AS $trg$
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM order_metrics_enqueue(ARRAY[OLD.order_id], 'ml_order_item_costos_delete');
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE'
        AND OLD.costo_unitario_ars IS NOT DISTINCT FROM NEW.costo_unitario_ars
        AND OLD.iva_pct IS NOT DISTINCT FROM NEW.iva_pct
        AND OLD.precio_unitario IS NOT DISTINCT FROM NEW.precio_unitario
    THEN
        -- Only the TP cost changed (the TP backfill / late-load fill): low
        -- priority, never demoting an order already queued as live.
        PERFORM order_metrics_enqueue_tp_cost(ARRAY[NEW.order_id]);
        RETURN NEW;
    END IF;
    PERFORM order_metrics_enqueue(
        ARRAY[NEW.order_id],
        CASE WHEN TG_OP = 'INSERT' THEN 'ml_order_item_costos_insert' ELSE 'ml_order_item_costos_update' END
    );
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql;

CREATE TRIGGER trg_order_metrics_item_costos_insert
AFTER INSERT ON ml_order_item_costos
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_order_item_costos();

-- The table is INSERT-only by writer convention (`costeo_service.congelar`,
-- ON CONFLICT DO NOTHING) but the trigger still covers UPDATE/DELETE so a
-- future or manual write is not a silent staleness hole. The TP cost IS
-- written by UPDATE: the TP backfill and late-load worker fill a NULL
-- `costo_tp_unitario_ars` once (migration 20261027_tp_metrics_columns).
CREATE TRIGGER trg_order_metrics_item_costos_update
AFTER UPDATE OF costo_unitario_ars, iva_pct, precio_unitario, costo_tp_unitario_ars ON ml_order_item_costos
FOR EACH ROW WHEN (
    OLD.costo_unitario_ars IS DISTINCT FROM NEW.costo_unitario_ars
    OR OLD.iva_pct IS DISTINCT FROM NEW.iva_pct
    OR OLD.precio_unitario IS DISTINCT FROM NEW.precio_unitario
    OR OLD.costo_tp_unitario_ars IS DISTINCT FROM NEW.costo_tp_unitario_ars
)
EXECUTE FUNCTION order_metrics_enqueue_order_item_costos();

CREATE TRIGGER trg_order_metrics_item_costos_delete
AFTER DELETE ON ml_order_item_costos
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_order_item_costos();
"""

_PAYMENTS_OPS_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION order_metrics_enqueue_payments_ops() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM order_metrics_enqueue(ARRAY[OLD.order_id], 'ml_payments_ops_delete');
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.order_id IS DISTINCT FROM NEW.order_id THEN
        ids := ARRAY[OLD.order_id, NEW.order_id];
    ELSE
        ids := ARRAY[NEW.order_id];
    END IF;
    PERFORM order_metrics_enqueue(
        ids,
        CASE WHEN TG_OP = 'INSERT' THEN 'ml_payments_ops_insert' ELSE 'ml_payments_ops_update' END
    );
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql;

CREATE TRIGGER trg_order_metrics_payments_ops_insert
AFTER INSERT ON ml_payments_ops
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_payments_ops();

CREATE TRIGGER trg_order_metrics_payments_ops_update
AFTER UPDATE OF status, net_received_amount, transaction_amount_refunded, shipping_amount, order_id
ON ml_payments_ops
FOR EACH ROW WHEN (
    OLD.status IS DISTINCT FROM NEW.status
    OR OLD.net_received_amount IS DISTINCT FROM NEW.net_received_amount
    OR OLD.transaction_amount_refunded IS DISTINCT FROM NEW.transaction_amount_refunded
    OR OLD.shipping_amount IS DISTINCT FROM NEW.shipping_amount
    OR OLD.order_id IS DISTINCT FROM NEW.order_id
)
EXECUTE FUNCTION order_metrics_enqueue_payments_ops();

CREATE TRIGGER trg_order_metrics_payments_ops_delete
AFTER DELETE ON ml_payments_ops
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_payments_ops();
"""

_PAYMENT_CHARGES_TRIGGER_SQL = """
-- `payment_id` itself is part of the read set: `compute_breakdown` /
-- `compute_neto_by_order_ids` (breakdown_service.py) join a charge to its
-- order THROUGH `payment_id` -- it is not just a foreign key, it decides
-- WHICH order's net this charge counts toward. Moving a charge to a
-- different payment moves it out of one order's read set and into
-- another's, so both the losing (OLD) and gaining (NEW) order must be
-- enqueued -- an UPDATE that only enqueued NEW.payment_id's order would
-- leave the OLD order silently stale.
CREATE OR REPLACE FUNCTION order_metrics_enqueue_payment_charges() RETURNS TRIGGER AS $trg$
DECLARE
    resolved_order_id BIGINT;
    old_order_id BIGINT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT order_id INTO resolved_order_id FROM ml_payments_ops WHERE payment_id = OLD.payment_id;
        IF resolved_order_id IS NOT NULL THEN
            PERFORM order_metrics_enqueue(ARRAY[resolved_order_id], 'ml_payment_charges_delete');
        END IF;
        RETURN OLD;
    END IF;

    SELECT order_id INTO resolved_order_id FROM ml_payments_ops WHERE payment_id = NEW.payment_id;

    IF TG_OP = 'UPDATE' AND OLD.payment_id IS DISTINCT FROM NEW.payment_id THEN
        SELECT order_id INTO old_order_id FROM ml_payments_ops WHERE payment_id = OLD.payment_id;
        IF old_order_id IS NOT NULL AND old_order_id IS DISTINCT FROM resolved_order_id THEN
            PERFORM order_metrics_enqueue(ARRAY[old_order_id], 'ml_payment_charges_update');
        END IF;
    END IF;

    IF resolved_order_id IS NOT NULL THEN
        PERFORM order_metrics_enqueue(
            ARRAY[resolved_order_id],
            CASE WHEN TG_OP = 'INSERT' THEN 'ml_payment_charges_insert' ELSE 'ml_payment_charges_update' END
        );
    END IF;
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql;

CREATE TRIGGER trg_order_metrics_payment_charges_insert
AFTER INSERT ON ml_payment_charges
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_payment_charges();

CREATE TRIGGER trg_order_metrics_payment_charges_update
AFTER UPDATE OF amount, refunded, type, name, payment_id ON ml_payment_charges
FOR EACH ROW WHEN (
    OLD.amount IS DISTINCT FROM NEW.amount
    OR OLD.refunded IS DISTINCT FROM NEW.refunded
    OR OLD.type IS DISTINCT FROM NEW.type
    OR OLD.name IS DISTINCT FROM NEW.name
    OR OLD.payment_id IS DISTINCT FROM NEW.payment_id
)
EXECUTE FUNCTION order_metrics_enqueue_payment_charges();

CREATE TRIGGER trg_order_metrics_payment_charges_delete
AFTER DELETE ON ml_payment_charges
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_payment_charges();
"""

_SHIPMENTS_OPS_TRIGGER_SQL = """
-- `compute_breakdown`/`_resolve_modes` (breakdown_service.py) resolve
-- shipments by `MlShipmentOps.shipment_id IN (<orders' shipping_id>)`,
-- NEVER by `ml_shipments_ops.order_id` -- that column can be NULL or can
-- name only ONE of several orders sharing the shipment (a pack, or a
-- shared Flex label). The real read-set owners are every
-- `ml_orders_ops` row whose `shipping_id` equals this shipment's id, the
-- same shape `order_metrics_enqueue_orders_ops` already uses for its own
-- sibling fanout.
CREATE OR REPLACE FUNCTION order_metrics_enqueue_shipments_ops() RETURNS TRIGGER AS $trg$
DECLARE
    ids BIGINT[];
BEGIN
    SELECT COALESCE(array_agg(order_id), ARRAY[]::BIGINT[]) INTO ids
    FROM ml_orders_ops
    WHERE shipping_id = COALESCE(NEW.shipment_id, OLD.shipment_id);

    IF TG_OP = 'DELETE' THEN
        PERFORM order_metrics_enqueue(ids, 'ml_shipments_ops_delete');
        RETURN OLD;
    END IF;

    PERFORM order_metrics_enqueue(
        ids,
        CASE WHEN TG_OP = 'INSERT' THEN 'ml_shipments_ops_insert' ELSE 'ml_shipments_ops_update' END
    );
    RETURN NEW;
END;
$trg$ LANGUAGE plpgsql;

CREATE TRIGGER trg_order_metrics_shipments_ops_insert
AFTER INSERT ON ml_shipments_ops
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_shipments_ops();

-- Only logistic_type/receiver_address are in the metrics read set;
-- sender_cost/receiver_cost/raw_costs stay trigger-free (`_sync_shipment_costs`
-- is a DIFFERENT writer path -- design D3 negative scenario).
CREATE TRIGGER trg_order_metrics_shipments_ops_update
AFTER UPDATE OF logistic_type, receiver_address ON ml_shipments_ops
FOR EACH ROW WHEN (
    OLD.logistic_type IS DISTINCT FROM NEW.logistic_type
    OR OLD.receiver_address IS DISTINCT FROM NEW.receiver_address
)
EXECUTE FUNCTION order_metrics_enqueue_shipments_ops();

CREATE TRIGGER trg_order_metrics_shipments_ops_delete
AFTER DELETE ON ml_shipments_ops
FOR EACH ROW EXECUTE FUNCTION order_metrics_enqueue_shipments_ops();
"""

# Order matters: functions before the triggers that call them; each table's
# own function before its own triggers.
_CREATE_STATEMENTS: List[str] = [
    _ENQUEUE_FUNCTIONS_SQL,
    _ENQUEUE_SYSTEM_FUNCTION_SQL,
    _ENQUEUE_TP_COST_FUNCTION_SQL,
    _ORDERS_OPS_TRIGGER_SQL,
    _ORDER_ITEMS_OPS_TRIGGER_SQL,
    _ORDER_ITEM_COSTOS_TRIGGER_SQL,
    _PAYMENTS_OPS_TRIGGER_SQL,
    _PAYMENT_CHARGES_TRIGGER_SQL,
    _SHIPMENTS_OPS_TRIGGER_SQL,
]

_DROP_STATEMENTS: List[str] = [
    "DROP TRIGGER IF EXISTS trg_order_metrics_shipments_ops_delete ON ml_shipments_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_shipments_ops_update ON ml_shipments_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_shipments_ops_insert ON ml_shipments_ops",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_shipments_ops()",
    "DROP TRIGGER IF EXISTS trg_order_metrics_payment_charges_delete ON ml_payment_charges",
    "DROP TRIGGER IF EXISTS trg_order_metrics_payment_charges_update ON ml_payment_charges",
    "DROP TRIGGER IF EXISTS trg_order_metrics_payment_charges_insert ON ml_payment_charges",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_payment_charges()",
    "DROP TRIGGER IF EXISTS trg_order_metrics_payments_ops_delete ON ml_payments_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_payments_ops_update ON ml_payments_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_payments_ops_insert ON ml_payments_ops",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_payments_ops()",
    "DROP TRIGGER IF EXISTS trg_order_metrics_item_costos_delete ON ml_order_item_costos",
    "DROP TRIGGER IF EXISTS trg_order_metrics_item_costos_update ON ml_order_item_costos",
    "DROP TRIGGER IF EXISTS trg_order_metrics_item_costos_insert ON ml_order_item_costos",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_order_item_costos()",
    "DROP TRIGGER IF EXISTS trg_order_metrics_items_ops_delete ON ml_order_items_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_items_ops_update ON ml_order_items_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_items_ops_insert ON ml_order_items_ops",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_order_items_ops()",
    "DROP TRIGGER IF EXISTS trg_order_metrics_orders_ops_delete ON ml_orders_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_orders_ops_update ON ml_orders_ops",
    "DROP TRIGGER IF EXISTS trg_order_metrics_orders_ops_insert ON ml_orders_ops",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_orders_ops()",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_tp_cost(BIGINT[])",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue_system(BIGINT[], TEXT)",
    "DROP FUNCTION IF EXISTS order_metrics_enqueue(BIGINT[], TEXT)",
]


def create_triggers(bind: Connection) -> None:
    """Applies every enqueue function + row trigger, in dependency order.
    Postgres-only -- callers (the `pg_order_metrics_triggers_engine` test
    fixture, and any FUTURE migration that has not frozen its own copy of
    this DDL yet) never call this under SQLite."""
    for statement in _CREATE_STATEMENTS:
        bind.exec_driver_sql(statement)


def drop_triggers(bind: Connection) -> None:
    """Reverse of `create_triggers`: triggers before the functions they
    call, so nothing is ever left referencing an already-dropped function."""
    for statement in _DROP_STATEMENTS:
        bind.exec_driver_sql(statement)
