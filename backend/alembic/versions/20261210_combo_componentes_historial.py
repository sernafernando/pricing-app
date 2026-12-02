"""combo_componentes_historial: the dated history of the combo bill of materials

Revision ID: 20261210_combo_componentes_historial
Revises: 20261220_commercial_transactions_borrado_en_gbp
Create Date: 2026-12-02

Owner rule L0212-gbp-18 (handoffs/vpf-pdf-metricas-tarea.md): a stored sale is re-costed only by a cost change in force
on its date. A combo is costed as the sum of its components, and every reader summed it with TODAY's bill of
materials, so a bill of materials edited today re-costed yesterday's combo sales (metrics crons' 7/30-day reruns and
the costo SI follow-ups). This table keeps every version of each (combo, component) pair; the dated costo SI reader
(`costo_si.lote.sql_en_fecha`) sums a combo with the version in force on the sale date.

- the table, with the current bill of materials as versions in force since always (`desde` NULL);
- a row trigger on `combo_componentes` that opens a version dated `CURRENT_DATE` on every insert or change and closes
  the old one that day (frozen copy of `app.services.combos.historial`).

Chained after `20261220_commercial_transactions_borrado_en_gbp` (#2447). Merge order: #2445 -> #2447 -> this PR
(#2452) -> #2448, which re-chains onto this revision.

Data: inserts only (one history row per current pair, ~thousands); `combo_componentes` itself is not changed.

LOCK NOTE: CREATE TRIGGER takes a SHARE ROW EXCLUSIVE lock on `combo_componentes`, which `combos.sync` writes every
interval, so upgrade and downgrade run with `lock_timeout = '5s'` (restored afterwards: `env.py` runs every pending
revision in one transaction).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261210_combo_componentes_historial"
down_revision: Union[str, None] = "20261220_commercial_transactions_borrado_en_gbp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen copy of `app.services.combos.historial.UPGRADE_SQL` (2026-12-02).
_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION combo_componentes_historial_fn() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.combo_item_id = NEW.combo_item_id
       AND OLD.componente_item_id = NEW.componente_item_id AND OLD.cantidad = NEW.cantidad THEN
        RETURN NULL;  -- nothing the cost reads changed (e.g. only `updated_at`)
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        -- a version opened today is replaced, an older one ends today
        DELETE FROM combo_componentes_historial
        WHERE combo_item_id = OLD.combo_item_id AND componente_item_id = OLD.componente_item_id
          AND hasta IS NULL AND desde = CURRENT_DATE;
        UPDATE combo_componentes_historial SET hasta = CURRENT_DATE
        WHERE combo_item_id = OLD.combo_item_id AND componente_item_id = OLD.componente_item_id AND hasta IS NULL;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        DELETE FROM combo_componentes_historial
        WHERE combo_item_id = NEW.combo_item_id AND componente_item_id = NEW.componente_item_id
          AND hasta IS NULL AND desde = CURRENT_DATE;
        UPDATE combo_componentes_historial SET hasta = CURRENT_DATE
        WHERE combo_item_id = NEW.combo_item_id AND componente_item_id = NEW.componente_item_id AND hasta IS NULL;
        INSERT INTO combo_componentes_historial (combo_item_id, componente_item_id, cantidad, desde)
        VALUES (NEW.combo_item_id, NEW.componente_item_id, NEW.cantidad, CURRENT_DATE);
    END IF;
    RETURN NULL;
END
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS combo_componentes_historial_trg ON combo_componentes;
CREATE TRIGGER combo_componentes_historial_trg
AFTER INSERT OR UPDATE OR DELETE ON combo_componentes
FOR EACH ROW EXECUTE FUNCTION combo_componentes_historial_fn();
"""

_BACKFILL_SQL = """
INSERT INTO combo_componentes_historial (combo_item_id, componente_item_id, cantidad, desde)
SELECT combo_item_id, componente_item_id, cantidad, NULL FROM combo_componentes
"""


def _con_lock_timeout(paso) -> None:
    previo = op.get_bind().execute(sa.text("SHOW lock_timeout")).scalar()
    op.execute("SET LOCAL lock_timeout = '5s'")
    paso()
    op.get_bind().execute(sa.text("SELECT set_config('lock_timeout', :t, true)"), {"t": previo})


def upgrade() -> None:
    op.create_table(
        "combo_componentes_historial",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("combo_item_id", sa.Integer(), nullable=False),
        sa.Column("componente_item_id", sa.Integer(), nullable=False),
        sa.Column("cantidad", sa.Numeric(18, 4), nullable=False),
        sa.Column("desde", sa.Date(), nullable=True),
        sa.Column("hasta", sa.Date(), nullable=True),
    )
    op.create_index(
        "ix_combo_componentes_historial_combo", "combo_componentes_historial", ["combo_item_id", "componente_item_id"]
    )

    def paso() -> None:
        op.execute("LOCK TABLE combo_componentes IN SHARE ROW EXCLUSIVE MODE")  # no write between backfill and trigger
        op.execute(_BACKFILL_SQL)
        op.execute(_TRIGGER_SQL)

    _con_lock_timeout(paso)


def downgrade() -> None:
    def paso() -> None:
        op.execute("DROP TRIGGER IF EXISTS combo_componentes_historial_trg ON combo_componentes")
        op.execute("DROP FUNCTION IF EXISTS combo_componentes_historial_fn()")

    _con_lock_timeout(paso)
    op.drop_index("ix_combo_componentes_historial_combo", table_name="combo_componentes_historial")
    op.drop_table("combo_componentes_historial")
