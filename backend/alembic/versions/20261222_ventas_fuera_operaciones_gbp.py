"""ventas_fuera_operaciones / _lineas: operations loaded live from GBP (origen 'gbp') next to the PDF ones

Revision ID: 20261222_ventas_fuera_operaciones_gbp
Revises: 20261221_ventas_fuera_editar_costo_permiso (PR #2458; merge order #2448 -> #2450 -> #2456 -> #2458 -> this)
Create Date: 2026-12-03

Live-GBP study §10 slice 3: the por fuera operations are filled from the GBP mirror by the live loader
(`app/services/ventas_fuera_gbp/operaciones.py`, worker handler `ventas_fuera.gbp_vivo`); the PDF only reconciles
(owner L0212-gbp-9 d). An operation keeps where it came from:

- `origen`: 'pdf' (every existing row, the default) or 'gbp';
- `ct_transaction` (GBP header) on the operation and `it_transaction` (GBP line) on the line, unique when set: the
  loader updates the same rows on every run instead of recreating them;
- `carga_id` becomes nullable: a GBP operation comes from no upload.

The tables are small (hundreds of rows): plain ALTERs and index builds inside the migration transaction, with a short
`lock_timeout` so a busy table makes the upgrade fail fast instead of queueing writers.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261222_ventas_fuera_operaciones_gbp"
down_revision: Union[str, None] = "20261221_ventas_fuera_editar_costo_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OPERACIONES = "ventas_fuera_operaciones"
LINEAS = "ventas_fuera_operacion_lineas"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(OPERACIONES, sa.Column("origen", sa.String(10), nullable=False, server_default="pdf"))
    op.add_column(OPERACIONES, sa.Column("ct_transaction", sa.BigInteger(), nullable=True))
    op.alter_column(OPERACIONES, "carga_id", existing_type=sa.Integer(), nullable=True)
    op.create_index(
        "uq_ventas_fuera_operaciones_ct",
        OPERACIONES,
        ["ct_transaction"],
        unique=True,
        postgresql_where=sa.text("ct_transaction IS NOT NULL"),
    )
    op.add_column(LINEAS, sa.Column("it_transaction", sa.BigInteger(), nullable=True))
    op.create_index(
        "uq_ventas_fuera_operacion_lineas_it",
        LINEAS,
        ["it_transaction"],
        unique=True,
        postgresql_where=sa.text("it_transaction IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # A GBP operation has no upload: it cannot survive the NOT NULL carga_id of the previous schema.
    op.execute(f"DELETE FROM {OPERACIONES} WHERE origen = 'gbp'")
    op.drop_index("uq_ventas_fuera_operacion_lineas_it", table_name=LINEAS)
    op.drop_column(LINEAS, "it_transaction")
    op.drop_index("uq_ventas_fuera_operaciones_ct", table_name=OPERACIONES)
    op.alter_column(OPERACIONES, "carga_id", existing_type=sa.Integer(), nullable=False)
    op.drop_column(OPERACIONES, "ct_transaction")
    op.drop_column(OPERACIONES, "origen")
