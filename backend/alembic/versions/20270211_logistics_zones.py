"""logistica_cp_apagado, logistica_zona_cambios, cp_cordones.barrio: which zones each logistics does not do

Revision ID: 20270211_logistics_zones
Revises: 20270209_mp_pending_releases
Create Date: 2026-12-28

Owner 28/12: a matrix logistics x zones, so that no label is printed for a logistics that does not reach that zone.
Only what is turned off is stored: with both tables empty every logistics does everything, as before this migration.
`cp_cordones.barrio` is the barrio's name written by hand; NULL = the one ML gives (`localidad`).

LOCK NOTE: ADD COLUMN without a default is catalog-only but takes an ACCESS EXCLUSIVE lock on `cp_cordones`, and the
foreign keys a SHARE ROW EXCLUSIVE one on `logisticas` and `usuarios`; both ways run with `lock_timeout = '5s'` and fail
fast instead of queueing.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270211_logistics_zones"
down_revision: Union[str, None] = "20270209_mp_pending_releases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('logistics_zones.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('logistics_zones.lock_timeout_previous'), true)")


def _logistica() -> sa.Column:
    return sa.Column("logistica_id", sa.Integer(), sa.ForeignKey("logisticas.id", ondelete="CASCADE"), nullable=False)


def _usuario() -> sa.Column:
    return sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    _set_lock_timeout()
    op.create_table(
        "logistica_cp_apagado",
        _logistica(),
        sa.Column("codigo_postal", sa.String(50), nullable=False),
        _usuario(),
        _created_at(),
        sa.PrimaryKeyConstraint("logistica_id", "codigo_postal"),
    )
    op.create_table(
        "logistica_zona_cambios",
        sa.Column("id", sa.Integer(), primary_key=True),
        _logistica(),
        sa.Column("hace", sa.Boolean(), nullable=False),
        sa.Column("descripcion", sa.String(200), nullable=False),
        sa.Column("codigos_postales", postgresql.JSONB(), nullable=False),
        _usuario(),
        _created_at(),
    )
    op.create_index("ix_logistica_zona_cambios_created_at", "logistica_zona_cambios", ["created_at"])
    op.add_column("cp_cordones", sa.Column("barrio", sa.String(100), nullable=True))
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    op.drop_column("cp_cordones", "barrio")
    op.drop_table("logistica_zona_cambios")
    op.drop_table("logistica_cp_apagado")
    _restore_lock_timeout()
