"""Costo D as a dated pricing constant (owner 11/12): `pricing_constants.costo_d_porcentaje`, in % like varios, one value
per version (fecha_desde / fecha_hasta). Every existing version gets 6.5 (the hardcoded x 1.065), so nothing changes
until the owner loads a new value in the admin panel. A new column only; the downgrade drops it.

Revision ID: 20270126_costo_d_constante
Revises: 20270125_ventas_fuera_doc_identidad (merge after the ventas fuera doc identidad PR)
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270126_costo_d_constante"
down_revision: Union[str, None] = "20270125_ventas_fuera_doc_identidad"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "pricing_constants",
        sa.Column("costo_d_porcentaje", sa.Numeric(5, 2), nullable=False, server_default="6.5"),
    )


def downgrade() -> None:
    op.drop_column("pricing_constants", "costo_d_porcentaje")
