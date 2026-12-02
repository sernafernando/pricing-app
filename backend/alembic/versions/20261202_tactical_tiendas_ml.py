"""tactical_tiendas: an `ml` row, every ML sale with or without an official store

Revision ID: 20261202_tactical_tiendas_ml
Revises: 20261201_web_transf_sigue_clasica
Create Date: 2026-12-02

Owner (2026-12-02): the sell out picker is "ml, web, por fuera, y luego ml tiene el filtro de tienda dentro". The
model could not store "every ML sale but not every channel": `todas_tiendas` reaches every channel, and a narrowed
scope reaches only its listed official stores, never an ML sale without one. An `ml` row (no `store_id`) is that.

Widens `ck_tactical_tiendas_tipo`, `ck_tactical_tiendas_store` and the channel unique index to accept `ml`. No row
is written or changed: every saved tactical keeps exactly its reach.

`tactical_tiendas` is small: the re-added checks scan it under its lock, bounded by `lock_timeout` 5s (the caller's
value restored after). Idempotent. DOWNGRADE refuses (RAISE, nothing changed) while an `ml` row exists: the narrower
check would reject it, and dropping it would narrow that tactical.
"""

from typing import List, Sequence, Union

from alembic import op

revision: str = "20261202_tactical_tiendas_ml"
down_revision: Union[str, None] = "20261201_web_transf_sigue_clasica"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "5s"


def _checks(canales: str) -> List[str]:
    return [
        "ALTER TABLE tactical_tiendas DROP CONSTRAINT IF EXISTS ck_tactical_tiendas_tipo",
        f"ALTER TABLE tactical_tiendas ADD CONSTRAINT ck_tactical_tiendas_tipo CHECK (tipo IN ('oficial', {canales}))",
        "ALTER TABLE tactical_tiendas DROP CONSTRAINT IF EXISTS ck_tactical_tiendas_store",
        "ALTER TABLE tactical_tiendas ADD CONSTRAINT ck_tactical_tiendas_store CHECK ("
        f"(tipo = 'oficial' AND store_id IS NOT NULL) OR (tipo IN ({canales}) AND store_id IS NULL))",
        "DROP INDEX IF EXISTS uq_tactical_tiendas_canal",
        f"CREATE UNIQUE INDEX uq_tactical_tiendas_canal ON tactical_tiendas (tactical_id, tipo) WHERE tipo IN ({canales})",
    ]


UPGRADE = _checks("'ml', 'fuera', 'tienda_nube'")

DOWNGRADE = [
    """DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM tactical_tiendas WHERE tipo = 'ml') THEN
    RAISE EXCEPTION 'downgrade of 20261202_tactical_tiendas_ml refused: tacticals with an ml row exist';
  END IF;
END $$""",
    *_checks("'fuera', 'tienda_nube'"),
]


def _run(statements: List[str]) -> None:
    # Plain SQL (works in offline `--sql` mode); restores the caller's lock_timeout, as `20261107_tacticals_tiendas`.
    op.execute("SELECT set_config('tactical_tiendas_ml.lock_timeout_previo', current_setting('lock_timeout'), true)")
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")
    for statement in statements:
        op.execute(statement)
    op.execute("SELECT set_config('lock_timeout', current_setting('tactical_tiendas_ml.lock_timeout_previo'), true)")


def upgrade() -> None:
    _run(UPGRADE)


def downgrade() -> None:
    _run(DOWNGRADE)
