"""Web Transferencia follows Clásica: per-product switch, change log, recompute state

Revision ID: 20261201_web_transf_sigue_clasica
Revises: 20261201_costo_si_dirty_bom_desde
Create Date: 2026-12-01

Owner (web-transf-congruente L1/L2): the Web Transferencia price is the live Clásica markup + n, recomputed when the
Clásica price, its markup (the dollar, costo SI) or n change, with a per-product on/off switch next to n.

- `productos_pricing.web_transf_sigue_clasica`: the switch. NOT NULL DEFAULT true: every existing product follows
  (owner: "claro"); the default only fills the column, no price is written by this migration.
- `web_transferencia_cambios`: one row per web price the recompute changed (old/new price, the inputs, why, which
  batch). It is the backup ("guardá el listado por las dudas") and the answer to "why did this price move".
- `web_transferencia_estado`: the inputs (dollar, rounding, floor, constants) the last full recompute was done with,
  so the worker recomputes everything only when one of them changed.

`lock_timeout` 5s, idempotent. The downgrade drops the three objects (the change log with them).
"""

from typing import List, Sequence, Union

from alembic import op

revision: str = "20261201_web_transf_sigue_clasica"
down_revision: Union[str, None] = "20261201_costo_si_dirty_bom_desde"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "5s"

UPGRADE = [
    "ALTER TABLE productos_pricing ADD COLUMN IF NOT EXISTS web_transf_sigue_clasica BOOLEAN NOT NULL DEFAULT true",
    """
    CREATE TABLE IF NOT EXISTS web_transferencia_cambios (
        id BIGSERIAL PRIMARY KEY,
        item_id INTEGER NOT NULL,
        lote_id VARCHAR(36) NOT NULL,
        motivo VARCHAR(40) NOT NULL,
        precio_anterior NUMERIC(15, 2),
        precio_nuevo NUMERIC(15, 2) NOT NULL,
        markup_web_anterior NUMERIC(10, 2),
        markup_web_nuevo NUMERIC(10, 2),
        markup_clasica NUMERIC(10, 2),
        porcentaje_markup_web NUMERIC(5, 2) NOT NULL,
        piso NUMERIC(6, 2),
        redondeo INTEGER NOT NULL,
        costo_ars NUMERIC(18, 2) NOT NULL,
        tipo_cambio NUMERIC(12, 4),
        usuario_id INTEGER,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_web_transferencia_cambios_item_id ON web_transferencia_cambios (item_id)",
    "CREATE INDEX IF NOT EXISTS ix_web_transferencia_cambios_lote_id ON web_transferencia_cambios (lote_id)",
    "CREATE INDEX IF NOT EXISTS ix_web_transferencia_cambios_created_at ON web_transferencia_cambios (created_at)",
    """
    CREATE TABLE IF NOT EXISTS web_transferencia_estado (
        clave VARCHAR(40) PRIMARY KEY,
        firma VARCHAR(255) NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
]
DOWNGRADE = [
    "DROP TABLE IF EXISTS web_transferencia_estado",
    "DROP TABLE IF EXISTS web_transferencia_cambios",
    "ALTER TABLE productos_pricing DROP COLUMN IF EXISTS web_transf_sigue_clasica",
]


def _run(statements: List[str]) -> None:
    # Plain SQL (works in offline `--sql` mode); restores the caller's lock_timeout, as `20261201_costo_si_dirty_bom_desde`.
    op.execute(
        "SELECT set_config('web_transf_sigue_clasica.lock_timeout_previo', current_setting('lock_timeout'), true)"
    )
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")
    for statement in statements:
        op.execute(statement)
    op.execute(
        "SELECT set_config('lock_timeout', current_setting('web_transf_sigue_clasica.lock_timeout_previo'), true)"
    )


def upgrade() -> None:
    _run(UPGRADE)


def downgrade() -> None:
    _run(DOWNGRADE)
