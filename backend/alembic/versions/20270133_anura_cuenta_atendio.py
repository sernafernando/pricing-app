"""Anura: who answered an incoming call routed through a group (`anura_llamadas.cuenta_atendio_id`) and when the sync
read it (`anura_llamadas.atendio_leido_at`).

`cuenta_id` of an incoming call is the entity that routed it (a group such as VENTAS, an IVR), not the extension that
answered. The `anura.llamadas` handler fills this new nullable column from the call's extra info
(`CDRX_DIAL_ACCOUNT_NAME`, resolved to an account id) and stamps `atendio_leido_at` once it read it, so a call whose
extra info names nobody is not read again. New nullable columns and an index only: no data is rewritten.

Revision ID: 20270133_anura_cuenta_atendio
Revises: 20270132_crm_conversacion_cierre
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270133_anura_cuenta_atendio"
down_revision: Union[str, None] = "20270132_crm_conversacion_cierre"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("anura_llamadas", sa.Column("cuenta_atendio_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_anura_llamadas_cuenta_atendio_id", "anura_llamadas", ["cuenta_atendio_id"])
    op.add_column("anura_llamadas", sa.Column("atendio_leido_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("anura_llamadas", "atendio_leido_at")
    op.drop_index("ix_anura_llamadas_cuenta_atendio_id", table_name="anura_llamadas")
    op.drop_column("anura_llamadas", "cuenta_atendio_id")
