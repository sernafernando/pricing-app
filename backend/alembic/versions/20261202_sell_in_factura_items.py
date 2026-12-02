"""Sell in por factura per invoice item or group: bonus groups, item list of an invoice bonus, per-item % of a purchase

Revision ID: 20261202_sell_in_factura_items
Revises: 20261201_web_transf_sigue_clasica
Create Date: 2026-12-02

Owner L1 (handoffs/sell-in-factura-items-tarea.md): "poder ponerle el descuento por grupo de items o individualmente,
porque ahora hay facturas que aplican distintos descuentos dentro de la misma factura". Design
`handoffs/sell-in-factura-items-diseno.md` §3. Additive: existing rows keep their meaning and their amounts.

- `sell_in_bono_grupos` (new): a named group of an invoice bonus with its own value, `porcentaje`, `por_unidad` or
  `monto_total` (exactly the column of its `tipo`, the header's ranges) and, for a total, its split criterion.
- `sell_in_bono_items` is also an invoice bonus's item list: `grupo_id` (a group of the SAME bonus: composite FK on
  `(grupo_id, bono_id)`, deleted with it) and `sin_descuento` (NOT NULL DEFAULT false, no rewrite); the one-value
  CHECK widens to "at most one of `monto_unit`, `porcentaje`, `grupo_id`, `sin_descuento`"; `cuota` (a group
  member's fixed share of an `iguales` / `costo` group total, written at save).
- `sell_in_compra_items.porcentaje` (new, nullable): the item's effective % of its invoiced net, written by the
  `sell_in.bono` worker; costo SI reads it first. NULL (every existing row) keeps today's reading.
- `trg_sell_in_bono_grupos_change`: a group's change queues its bonus like an item change does
  (`bono_queue.GRUPOS_SQL`, the live copy).

LOCK NOTE: the ALTERs take an ACCESS EXCLUSIVE lock on `sell_in_bono_items` and `sell_in_compra_items` (both small,
no rewrite: nullable columns, a constant default, CHECKs over few rows). Upgrade and downgrade run with
`lock_timeout = '5s'` and restore the caller's value (`env.py` runs every pending revision in one transaction).

Downgrade: an invoice bonus's item rows are deleted first (the previous code would read a row's own % as the
bonus's on its whole invoice), then the trigger, the columns, the CHECK and the table go. Both steps are idempotent.
"""

from typing import List, Sequence, Union

from alembic import op

revision: str = "20261202_sell_in_factura_items"
down_revision: Union[str, None] = "20261201_web_transf_sigue_clasica"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "5s"

CREATE_GRUPOS = """
CREATE TABLE IF NOT EXISTS sell_in_bono_grupos (
    id BIGSERIAL PRIMARY KEY,
    bono_id BIGINT NOT NULL REFERENCES sell_in_bonos_marca (id) ON DELETE CASCADE,
    nombre VARCHAR(60) NOT NULL,
    tipo VARCHAR(16) NOT NULL,
    porcentaje NUMERIC(7, 4),
    monto_unit NUMERIC(18, 2),
    monto_total NUMERIC(18, 2),
    reparto_criterio VARCHAR(16),
    CONSTRAINT uq_sell_in_bono_grupos_bono_nombre UNIQUE (bono_id, nombre),
    CONSTRAINT uq_sell_in_bono_grupos_id_bono UNIQUE (id, bono_id),
    CONSTRAINT ck_sell_in_bono_grupos_tipo CHECK (tipo IN ('porcentaje', 'por_unidad', 'monto_total')),
    CONSTRAINT ck_sell_in_bono_grupos_valor_segun_tipo CHECK (
        (tipo = 'porcentaje' AND porcentaje IS NOT NULL AND porcentaje > 0 AND porcentaje <= 100
            AND monto_unit IS NULL AND monto_total IS NULL)
        OR (tipo = 'por_unidad' AND monto_unit IS NOT NULL AND monto_unit > 0
            AND porcentaje IS NULL AND monto_total IS NULL)
        OR (tipo = 'monto_total' AND monto_total IS NOT NULL AND monto_total > 0
            AND porcentaje IS NULL AND monto_unit IS NULL)
    ),
    CONSTRAINT ck_sell_in_bono_grupos_reparto CHECK (
        (tipo = 'monto_total' AND reparto_criterio IS NOT NULL AND reparto_criterio IN ('iguales', 'unidades', 'costo'))
        OR (tipo <> 'monto_total' AND reparto_criterio IS NULL)
    )
)
"""

UN_VALOR = (
    "(CASE WHEN monto_unit IS NULL THEN 0 ELSE 1 END) + (CASE WHEN porcentaje IS NULL THEN 0 ELSE 1 END) "
    "+ (CASE WHEN grupo_id IS NULL THEN 0 ELSE 1 END) + (CASE WHEN sin_descuento THEN 1 ELSE 0 END) <= 1"
)

# A member's fixed share of an `iguales` / `costo` group total, written when the list is saved (today's rule for a
# total over several products, `bonos_crud._asignar`): never recomputed with later costs by the reconcile.
CUOTA = "cuota IS NULL OR (grupo_id IS NOT NULL AND cuota >= 0)"

ALTER_ITEMS = f"""
ALTER TABLE sell_in_bono_items
  ADD COLUMN IF NOT EXISTS grupo_id BIGINT,
  ADD COLUMN IF NOT EXISTS sin_descuento BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS cuota NUMERIC(18, 2),
  DROP CONSTRAINT IF EXISTS fk_sell_in_bono_items_grupo,
  ADD CONSTRAINT fk_sell_in_bono_items_grupo FOREIGN KEY (grupo_id, bono_id)
    REFERENCES sell_in_bono_grupos (id, bono_id) ON DELETE CASCADE,
  DROP CONSTRAINT IF EXISTS ck_sell_in_bono_items_un_valor,
  ADD CONSTRAINT ck_sell_in_bono_items_un_valor CHECK ({UN_VALOR}),
  DROP CONSTRAINT IF EXISTS ck_sell_in_bono_items_cuota,
  ADD CONSTRAINT ck_sell_in_bono_items_cuota CHECK ({CUOTA})
"""

INDEX_ITEMS = "CREATE INDEX IF NOT EXISTS ix_sell_in_bono_items_grupo_id ON sell_in_bono_items (grupo_id)"

ALTER_COMPRA_ITEMS = """
ALTER TABLE sell_in_compra_items
  ADD COLUMN IF NOT EXISTS porcentaje NUMERIC(7, 4),
  DROP CONSTRAINT IF EXISTS ck_sell_in_compra_items_porcentaje,
  ADD CONSTRAINT ck_sell_in_compra_items_porcentaje CHECK (porcentaje IS NULL OR porcentaje >= 0)
"""

# Frozen copy of `app.services.sell_in.bono_queue.GRUPOS_SQL` (the function is the item trigger's: it reads `bono_id`).
TRIGGER_GRUPOS = [
    "DROP TRIGGER IF EXISTS trg_sell_in_bono_grupos_change ON sell_in_bono_grupos",
    """
CREATE TRIGGER trg_sell_in_bono_grupos_change
AFTER INSERT OR UPDATE OR DELETE ON sell_in_bono_grupos
FOR EACH ROW EXECUTE FUNCTION sell_in_bono_enqueue_bono_item()
""",
]

DOWNGRADE = [
    # The previous code reads an item row's own % on every line of an invoice bonus: an invoice bonus goes back to its
    # whole invoice with its own value.
    "DO $$ BEGIN IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name = 'sell_in_bono_items' AND column_name = 'grupo_id') THEN "
    "DELETE FROM sell_in_bono_items AS i USING sell_in_bonos_marca AS b WHERE b.id = i.bono_id AND b.alcance = 'factura'; "
    "END IF; END $$",
    "DO $$ BEGIN IF to_regclass('sell_in_bono_grupos') IS NOT NULL THEN "
    "DROP TRIGGER IF EXISTS trg_sell_in_bono_grupos_change ON sell_in_bono_grupos; END IF; END $$",
    "DROP INDEX IF EXISTS ix_sell_in_bono_items_grupo_id",
    """
ALTER TABLE sell_in_bono_items
  DROP CONSTRAINT IF EXISTS ck_sell_in_bono_items_un_valor,
  DROP CONSTRAINT IF EXISTS fk_sell_in_bono_items_grupo,
  DROP CONSTRAINT IF EXISTS ck_sell_in_bono_items_cuota,
  DROP COLUMN IF EXISTS cuota,
  DROP COLUMN IF EXISTS sin_descuento,
  DROP COLUMN IF EXISTS grupo_id,
  ADD CONSTRAINT ck_sell_in_bono_items_un_valor CHECK (monto_unit IS NULL OR porcentaje IS NULL)
""",
    "DROP TABLE IF EXISTS sell_in_bono_grupos",
    """
ALTER TABLE sell_in_compra_items
  DROP CONSTRAINT IF EXISTS ck_sell_in_compra_items_porcentaje,
  DROP COLUMN IF EXISTS porcentaje
""",
]


def _run(statements: List[str]) -> None:
    # Plain SQL (works in offline `--sql` mode); restores the caller's lock_timeout.
    op.execute("SELECT set_config('sell_in_factura_items.lock_timeout_previo', current_setting('lock_timeout'), true)")
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")
    for statement in statements:
        op.execute(statement)
    op.execute("SELECT set_config('lock_timeout', current_setting('sell_in_factura_items.lock_timeout_previo'), true)")


def upgrade() -> None:
    _run([CREATE_GRUPOS, ALTER_ITEMS, INDEX_ITEMS, ALTER_COMPRA_ITEMS, *TRIGGER_GRUPOS])


def downgrade() -> None:
    _run(DOWNGRADE)
