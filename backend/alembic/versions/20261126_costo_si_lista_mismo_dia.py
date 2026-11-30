"""costo SI: a list-cost row from the GBP sync queues its product the moment it lands

Revision ID: 20261126_costo_si_lista_mismo_dia
Revises: 20261130_catalog_competition_source
Create Date: 2026-11-30

Owner L45: "tiene que actualizarse el costo de un producto puntual cuando entra una factura o se modifica el costo
manualmente en el ERP, no solo a las 6 am". With the engine change of the same PR (a list change counts from its own
timestamp for a product without sell in, L23), `costo_si_lista` (AFTER INSERT) and `costo_si_lista_cambio` (AFTER
UPDATE that changes the price, timestamp, product, list or currency) on `tb_item_cost_list_history` queue the product
from the row's day. Same never-raise rule as `20261126_costo_si_triggers_erp`: every error is a WARNING, the lock wait
is capped at 1 s and the first lock timeout turns the enqueue off for the rest of the sync transaction.

Only a function and two triggers; no table, no data. Frozen copies of `app.services.costo_si.queue`.
"""

from typing import Union

from alembic import op

revision: str = "20261126_costo_si_lista_mismo_dia"
down_revision: Union[str, None] = "20261130_catalog_competition_source"
branch_labels = None
depends_on = None

# `queue.UPGRADE_SQL_LISTA` / `queue.DOWNGRADE_SQL_LISTA`.
UPGRADE_SQL_LISTA = [
    "\nCREATE OR REPLACE FUNCTION costo_si_trg_lista() RETURNS TRIGGER\nSET lock_timeout = '1s'\nAS $t$\nBEGIN\n    IF current_setting('costo_si.erp_sin_cola', true) = 'on' THEN\n        RETURN NULL;\n    END IF;\n    BEGIN\n        IF TG_OP = 'UPDATE' THEN\n            PERFORM costo_si_encolar(NEW.item_id, LEAST(OLD.iclh_cd, NEW.iclh_cd)::date);\n            IF OLD.item_id IS DISTINCT FROM NEW.item_id THEN\n                PERFORM costo_si_encolar(OLD.item_id, OLD.iclh_cd::date);\n            END IF;\n        ELSE\n            PERFORM costo_si_encolar(NEW.item_id, NEW.iclh_cd::date);\n        END IF;\n    EXCEPTION WHEN OTHERS THEN\n        IF SQLSTATE = '55P03' THEN\n            PERFORM set_config('costo_si.erp_sin_cola', 'on', true);\n        END IF;\n        RAISE WARNING 'costo_si: list cost row % (product %) not queued: % %', NEW.iclh_id, NEW.item_id, SQLSTATE, SQLERRM;\n    END;\n    RETURN NULL;\nEND\n$t$ LANGUAGE plpgsql\n",
    "CREATE TRIGGER costo_si_lista AFTER INSERT ON tb_item_cost_list_history FOR EACH ROW WHEN (NEW.coslis_id = 1) EXECUTE FUNCTION costo_si_trg_lista()",
    "CREATE TRIGGER costo_si_lista_cambio AFTER UPDATE ON tb_item_cost_list_history FOR EACH ROW WHEN ((OLD.coslis_id = 1 OR NEW.coslis_id = 1) AND (OLD.iclh_price IS DISTINCT FROM NEW.iclh_price OR OLD.iclh_cd IS DISTINCT FROM NEW.iclh_cd OR OLD.item_id IS DISTINCT FROM NEW.item_id OR OLD.coslis_id IS DISTINCT FROM NEW.coslis_id OR OLD.curr_id IS DISTINCT FROM NEW.curr_id)) EXECUTE FUNCTION costo_si_trg_lista()",
]

DOWNGRADE_SQL_LISTA = [
    "DROP TRIGGER IF EXISTS costo_si_lista ON tb_item_cost_list_history",
    "DROP TRIGGER IF EXISTS costo_si_lista_cambio ON tb_item_cost_list_history",
    "DROP FUNCTION IF EXISTS costo_si_trg_lista()",
]


def upgrade() -> None:
    for statement in DOWNGRADE_SQL_LISTA[:2] + UPGRADE_SQL_LISTA:  # a re-run replaces the triggers instead of failing
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL_LISTA:
        op.execute(statement)
