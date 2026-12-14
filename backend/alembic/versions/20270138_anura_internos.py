"""Anura internos: a person may hold several (owner 14/12, e.g. "Recepción" and "Ventas2"); one interno still belongs
to at most one person.

- `rrhh_empleado_internos` (empleado_id, anura_cuenta_id UNIQUE) replaces the single
  `rrhh_empleados.anura_cuenta_id` (20270109): every existing mapping is copied, then the column and its unique index
  are dropped.
- `anura_cuentas`: Anura's accounts (`GET /tenants/config/accounts/info`) with their name, extension and type, so an
  interno is shown as "<name> (ext. <extension>)", never by its id. Filled by the `anura.llamadas` sync once a day
  (`anura_sync_estado.cuentas_leidas_at`, set even when Anura answers an empty list).

Downgrade: the column and its unique index come back with ONE interno per person, the lowest `anura_cuenta_id`. It is
lossy: a person with two or more internos keeps only that one, the others are dropped (and `anura_cuentas` with them,
which the next sync rebuilds after an upgrade).

Revision ID: 20270138_anura_internos
Revises: 20270137_odoo_proyectos_permiso
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270138_anura_internos"
down_revision: Union[str, None] = "20270137_odoo_proyectos_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "rrhh_empleado_internos"
INDEX_LEGAJO = "ix_rrhh_empleados_anura_cuenta_id"  # 20270109's unique index on the single column


def upgrade() -> None:
    op.create_table(
        TABLA,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("empleado_id", sa.Integer(), sa.ForeignKey("rrhh_empleados.id", ondelete="CASCADE"), nullable=False),
        sa.Column("anura_cuenta_id", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("anura_cuenta_id", name="uq_rrhh_empleado_internos_cuenta"),
    )
    op.create_index("ix_rrhh_empleado_internos_empleado_id", TABLA, ["empleado_id"])
    op.execute(
        f"INSERT INTO {TABLA} (empleado_id, anura_cuenta_id) "
        "SELECT id, anura_cuenta_id FROM rrhh_empleados WHERE anura_cuenta_id IS NOT NULL ORDER BY id"
    )
    op.drop_index(INDEX_LEGAJO, table_name="rrhh_empleados")
    op.drop_column("rrhh_empleados", "anura_cuenta_id")

    op.create_table(
        "anura_cuentas",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("nombre", sa.String(120), nullable=True),
        sa.Column("extension", sa.String(20), nullable=True),
        sa.Column("tipo", sa.String(40), nullable=True),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    # When the accounts list was last read, even empty: it is read at most once a day.
    op.add_column("anura_sync_estado", sa.Column("cuentas_leidas_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("anura_sync_estado", "cuentas_leidas_at")
    op.drop_table("anura_cuentas")
    op.add_column("rrhh_empleados", sa.Column("anura_cuenta_id", sa.BigInteger(), nullable=True))
    # Lossy (see the module docstring): one interno per person, the lowest.
    op.execute(
        f"UPDATE rrhh_empleados e SET anura_cuenta_id = i.cuenta FROM "
        f"(SELECT empleado_id, min(anura_cuenta_id) AS cuenta FROM {TABLA} GROUP BY empleado_id) i "
        "WHERE i.empleado_id = e.id"
    )
    op.create_index(INDEX_LEGAJO, "rrhh_empleados", ["anura_cuenta_id"], unique=True)
    op.drop_index("ix_rrhh_empleado_internos_empleado_id", table_name=TABLA)
    op.drop_table(TABLA)
