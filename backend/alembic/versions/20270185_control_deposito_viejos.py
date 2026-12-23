"""Control Depósito: `rma_control_deposito_items.marcado_viejo`, set on every item still pending.

Owner 23/12: "limpiala, o poneles un tilde como que son viejos para no perderlos." No scan of that screen ever worked,
so everything pending is backlog. Only the mark is written: no state, date or RMA data changes and nothing is deleted.
The downgrade drops the column, the marks made by hand included.

Revision ID: 20270185_control_deposito_viejos
Revises: 20270178_partner_tax_status
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270185_control_deposito_viejos"
down_revision: Union[str, None] = "20270178_partner_tax_status"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "rma_control_deposito_items"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("marcado_viejo", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute(f"UPDATE {_TABLE} SET marcado_viejo = true WHERE estado = 'pendiente'")


def downgrade() -> None:
    op.drop_column(_TABLE, "marcado_viejo")
