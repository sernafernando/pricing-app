"""costo SI: the GBP sync queues the product of a new purchase invoice or annulment; a lump-sum bonus queues too

Revision ID: 20261126_costo_si_triggers_erp
Revises: 20261126_combo_componentes_cantidad_negativa
Create Date: 2026-11-30

Owner L45: "la actualización de costo si solamente a las 6 am es poco util, tiene que actualizarse el costo de un
producto puntual cuando entra una factura o se modifica el costo manualmente en el ERP, no solo a las 6 am". Design:
handoffs/costo-si-recalculo-por-evento-diseno.md §4 (steps 1, 2, 3, 5).

- `costo_si_erp_item` (AFTER INSERT ON tb_item_transactions): a purchase document's line queues its product from the
  invoice date (`ct_date`).
- `costo_si_erp_ct` (AFTER INSERT ON tb_commercial_transactions): a purchase header queues its lines already synced;
  an annulment queues the products of the documents it annuls (same `supp_id` + `ct_docnumber`).
- Both bodies, and the existing `costo_si_trg_producto` (`productos_erp`, written by the ERP master sync), never make
  the sync fail: every error is a WARNING, every lock wait is capped by a function-level `lock_timeout` of 1 s (a
  statement timeout, 57014, is not catchable and would roll the sync batch back), and the first lock timeout turns
  the enqueue off for the rest of that sync transaction (`costo_si.erp_sin_cola`).
- `costo_si_encolar_bono` also queues a `monto_total` line's products (read by the engine since #2393, L25).

Only functions and triggers change; no table, no data. The downgrade drops the two triggers and their functions and
puts back the bono function of `20261125_costo_si_bono_unidad` and the product function of `20261125_costo_si`.
Frozen copies of `app.services.costo_si.queue`.
"""

from typing import Union

from alembic import op

revision: str = "20261126_costo_si_triggers_erp"
down_revision: Union[str, None] = "20261126_combo_componentes_cantidad_negativa"
branch_labels = None
depends_on = None

# `queue._BONO` now; the previous body is `20261125_costo_si_bono_unidad.BONO_SQL`.
BONO_SQL = "\nCREATE OR REPLACE FUNCTION costo_si_encolar_bono(r sell_in_bonos_marca) RETURNS void AS $f$\nBEGIN\n    IF r.base = 'costo_venta' AND r.tipo IN ('porcentaje', 'por_unidad', 'monto_total') THEN\n        PERFORM costo_si_encolar(p.item_id, r.fecha_desde)\n        FROM productos_erp p\n        WHERE (r.alcance = 'marca' AND p.marca = r.marca AND (r.categoria IS NULL OR p.categoria = r.categoria))\n           OR (r.alcance = 'categoria' AND p.categoria = r.categoria)\n           OR (r.alcance = 'modelos' AND p.item_id IN (SELECT bi.item_id FROM sell_in_bono_items bi WHERE bi.bono_id = r.id));\n    END IF;\nEND\n$f$ LANGUAGE plpgsql;\n\nCREATE OR REPLACE FUNCTION costo_si_trg_bono() RETURNS TRIGGER AS $t$\nBEGIN\n    IF TG_OP <> 'INSERT' THEN\n        PERFORM costo_si_encolar_bono(OLD);\n    END IF;\n    IF TG_OP <> 'DELETE' THEN\n        PERFORM costo_si_encolar_bono(NEW);\n    END IF;\n    RETURN NULL;\nEND\n$t$ LANGUAGE plpgsql\n"

BONO_SQL_ANTERIOR = "\nCREATE OR REPLACE FUNCTION costo_si_encolar_bono(r sell_in_bonos_marca) RETURNS void AS $f$\nBEGIN\n    IF r.base = 'costo_venta' AND r.tipo IN ('porcentaje', 'por_unidad') THEN\n        PERFORM costo_si_encolar(p.item_id, r.fecha_desde)\n        FROM productos_erp p\n        WHERE (r.alcance = 'marca' AND p.marca = r.marca AND (r.categoria IS NULL OR p.categoria = r.categoria))\n           OR (r.alcance = 'categoria' AND p.categoria = r.categoria)\n           OR (r.alcance = 'modelos' AND p.item_id IN (SELECT bi.item_id FROM sell_in_bono_items bi WHERE bi.bono_id = r.id));\n    END IF;\nEND\n$f$ LANGUAGE plpgsql;\n\nCREATE OR REPLACE FUNCTION costo_si_trg_bono() RETURNS TRIGGER AS $t$\nBEGIN\n    IF TG_OP <> 'INSERT' THEN\n        PERFORM costo_si_encolar_bono(OLD);\n    END IF;\n    IF TG_OP <> 'DELETE' THEN\n        PERFORM costo_si_encolar_bono(NEW);\n    END IF;\n    RETURN NULL;\nEND\n$t$ LANGUAGE plpgsql\n"

# `queue._PRODUCTO` now; the previous body is the one `20261125_costo_si` created.
PRODUCTO_SQL = "\nCREATE OR REPLACE FUNCTION costo_si_trg_producto() RETURNS TRIGGER\nSET lock_timeout = '1s'\nAS $t$\nBEGIN\n    IF current_setting('costo_si.erp_sin_cola', true) = 'on' THEN\n        RETURN NULL;\n    END IF;\n    BEGIN\n        PERFORM costo_si_encolar(NEW.item_id, NULL);\n    EXCEPTION WHEN OTHERS THEN\n        IF SQLSTATE = '55P03' THEN\n            PERFORM set_config('costo_si.erp_sin_cola', 'on', true);\n        END IF;\n        RAISE WARNING 'costo_si: product % not queued after its brand/category change: % %', NEW.item_id, SQLSTATE, SQLERRM;\n    END;\n    RETURN NULL;\nEND\n$t$ LANGUAGE plpgsql\n"

PRODUCTO_SQL_ANTERIOR = "\nCREATE OR REPLACE FUNCTION costo_si_trg_producto() RETURNS TRIGGER AS $t$\nBEGIN\n    PERFORM costo_si_encolar(NEW.item_id, NULL);\n    RETURN NULL;\nEND\n$t$ LANGUAGE plpgsql\n"

# `queue.UPGRADE_SQL_ERP` / `queue.DOWNGRADE_SQL_ERP`.
UPGRADE_SQL_ERP = [
    "\nCREATE OR REPLACE FUNCTION costo_si_trg_erp_item() RETURNS TRIGGER\nSET lock_timeout = '1s'\nAS $t$\nBEGIN\n    IF current_setting('costo_si.erp_sin_cola', true) = 'on' THEN\n        RETURN NULL;\n    END IF;\n    BEGIN\n        PERFORM costo_si_encolar(NEW.item_id, ct.ct_date::date)\n        FROM tb_commercial_transactions ct JOIN tb_sale_document sd ON sd.sd_id = ct.sd_id\n        WHERE ct.ct_transaction = NEW.ct_transaction AND sd.sd_ispurchase AND NOT sd.sd_isannulment;\n    EXCEPTION WHEN OTHERS THEN\n        IF SQLSTATE = '55P03' THEN\n            PERFORM set_config('costo_si.erp_sin_cola', 'on', true);\n        END IF;\n        RAISE WARNING 'costo_si: ERP line % (product %) not queued: % %', NEW.it_transaction, NEW.item_id, SQLSTATE, SQLERRM;\n    END;\n    RETURN NULL;\nEND\n$t$ LANGUAGE plpgsql;\n\nCREATE OR REPLACE FUNCTION costo_si_trg_erp_ct() RETURNS TRIGGER\nSET lock_timeout = '1s'\nAS $t$\nDECLARE\n    doc tb_sale_document%ROWTYPE;\nBEGIN\n    IF current_setting('costo_si.erp_sin_cola', true) = 'on' THEN\n        RETURN NULL;\n    END IF;\n    BEGIN\n        SELECT * INTO doc FROM tb_sale_document WHERE sd_id = NEW.sd_id;\n        IF doc.sd_isannulment THEN\n            PERFORM costo_si_encolar_factura(a.ct_transaction)\n            FROM tb_commercial_transactions a\n            WHERE a.supp_id = NEW.supp_id AND a.ct_docnumber = NEW.ct_docnumber\n              AND a.ct_transaction <> NEW.ct_transaction;\n        ELSIF doc.sd_ispurchase THEN\n            PERFORM costo_si_encolar_factura(NEW.ct_transaction);\n        END IF;\n    EXCEPTION WHEN OTHERS THEN\n        IF SQLSTATE = '55P03' THEN\n            PERFORM set_config('costo_si.erp_sin_cola', 'on', true);\n        END IF;\n        RAISE WARNING 'costo_si: ERP document % not queued: % %', NEW.ct_transaction, SQLSTATE, SQLERRM;\n    END;\n    RETURN NULL;\nEND\n$t$ LANGUAGE plpgsql\n",
    "CREATE TRIGGER costo_si_erp_ct AFTER INSERT ON tb_commercial_transactions FOR EACH ROW EXECUTE FUNCTION costo_si_trg_erp_ct()",
    "CREATE TRIGGER costo_si_erp_item AFTER INSERT ON tb_item_transactions FOR EACH ROW EXECUTE FUNCTION costo_si_trg_erp_item()",
]

DOWNGRADE_SQL_ERP = [
    "DROP TRIGGER IF EXISTS costo_si_erp_ct ON tb_commercial_transactions",
    "DROP TRIGGER IF EXISTS costo_si_erp_item ON tb_item_transactions",
    "DROP FUNCTION IF EXISTS costo_si_trg_erp_ct()",
    "DROP FUNCTION IF EXISTS costo_si_trg_erp_item()",
]


def upgrade() -> None:
    op.execute(BONO_SQL)
    op.execute(PRODUCTO_SQL)
    for statement in DOWNGRADE_SQL_ERP[:2] + UPGRADE_SQL_ERP:  # a re-run replaces the triggers instead of failing
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL_ERP:
        op.execute(statement)
    op.execute(BONO_SQL_ANTERIOR)
    op.execute(PRODUCTO_SQL_ANTERIOR)
