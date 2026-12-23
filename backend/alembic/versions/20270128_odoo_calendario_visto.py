"""When each person last opened the calendar icon's panel (owner: "un ícono de calendario que anuncie ahí los eventos
nuevos y cuantos eventos tenés para el día"): `odoo_credenciales.calendario_visto_el`. An invitation received after it
counts as new. A new nullable column: no existing data changes (NULL = never opened, so new means since the key was
issued). The downgrade drops the column.

Revision ID: 20270128_odoo_calendario_visto
Revises: 20270127_ml_coupon_campaigns
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270128_odoo_calendario_visto"
down_revision: Union[str, None] = "20270127_ml_coupon_campaigns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "odoo_credenciales"
COLUMN = "calendario_visto_el"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column(TABLE, COLUMN)
