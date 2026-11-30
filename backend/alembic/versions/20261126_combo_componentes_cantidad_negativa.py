"""combo_componentes: a component may have a negative quantity (the notebook variants' discount items)

Revision ID: 20261126_combo_componentes_cantidad_negativa
Revises: 20261130_catalog_competition_source
Create Date: 2026-11-26

A notebook variant is an ERP combo: the base notebook x1, the parts it adds (+1) and a "DESCUENTO ..." item (-1) for
the part it removes (4711636592352-1TWH = 4711636592352 + NB1024 - NBDTO512). `combo_componentes` refused any
quantity <= 0, so the sync dropped the discount and the combo costo SI summed only the parts that add cost (prod
2026-11-30: 311 combos, 406 negative rows; 4768 costo SI 1,399.31 USD instead of 1,334.31).

- `ck_combo_componentes_cantidad_positiva` (cantidad > 0) becomes `ck_combo_componentes_cantidad_no_cero`
  (cantidad <> 0). A zero quantity is still not a component.

No data change here: the combos sync (`combos.sync` handler) inserts the negative rows on its next run.

LOCK NOTE: ADD CONSTRAINT CHECK takes ACCESS EXCLUSIVE briefly and scans `combo_componentes` (a few thousand rows).
Run with `lock_timeout = '5s'`, restored with `set_config`. Idempotent. DOWNGRADE deletes the negative rows first
(a derived copy of the ERP: the older code never stores them, so that is the state before this revision), then
restores the positive CHECK.
"""

from typing import List, Sequence, Union

from alembic import op

revision: str = "20261126_combo_componentes_cantidad_negativa"
down_revision: Union[str, None] = "20261130_catalog_competition_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "5s"

# Also declared by `app.models.combo_componente.ComboComponente` (the migration test compares them).
CHECK_NO_CERO = "ck_combo_componentes_cantidad_no_cero"
CHECK_POSITIVA = "ck_combo_componentes_cantidad_positiva"

UPGRADE = [
    f"""ALTER TABLE combo_componentes
  DROP CONSTRAINT IF EXISTS {CHECK_POSITIVA},
  DROP CONSTRAINT IF EXISTS {CHECK_NO_CERO},
  ADD CONSTRAINT {CHECK_NO_CERO} CHECK (cantidad <> 0)""",
]

DOWNGRADE = [
    "DELETE FROM combo_componentes WHERE cantidad < 0",
    f"""ALTER TABLE combo_componentes
  DROP CONSTRAINT IF EXISTS {CHECK_NO_CERO},
  DROP CONSTRAINT IF EXISTS {CHECK_POSITIVA},
  ADD CONSTRAINT {CHECK_POSITIVA} CHECK (cantidad > 0)""",
]


def _run(statements: List[str]) -> None:
    # Plain SQL (works in offline `--sql` mode); restores the caller's lock_timeout, as `20261125_sell_in_bono_usd_anulado`.
    op.execute(
        "SELECT set_config('combo_componentes_cantidad_negativa.lock_timeout_previo', current_setting('lock_timeout'), true)"
    )
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")
    for statement in statements:
        op.execute(statement)
    op.execute(
        "SELECT set_config('lock_timeout', current_setting('combo_componentes_cantidad_negativa.lock_timeout_previo'), true)"
    )


def upgrade() -> None:
    _run(UPGRADE)


def downgrade() -> None:
    _run(DOWNGRADE)
