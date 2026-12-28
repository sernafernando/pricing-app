"""preparacion_etiqueta_copias: a copy of each printed ML label, and how many days it is kept

Revision ID: 20270199_etiqueta_copias
Revises: 20270198_ventas_fuera_envios
Create Date: 2026-12-28

A new, empty table (each print fills it) and one new setting, 7 days for the existing row. The downgrade drops both: the
copies are lost, nothing else.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270199_etiqueta_copias"
down_revision: Union[str, None] = "20270198_ventas_fuera_envios"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "preparacion_etiqueta_copias"
CONFIG = "preparacion_etiquetas_config"
CHECK = "ck_preparacion_etiquetas_config_dias_copia"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("shipment_id", sa.String(50), primary_key=True),
        sa.Column("zpl", sa.LargeBinary(), nullable=False),
        sa.Column("guardada_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(f"ix_{TABLE}_guardada_at", TABLE, ["guardada_at"])
    op.add_column(CONFIG, sa.Column("dias_copia", sa.Integer(), nullable=False, server_default="7"))
    op.create_check_constraint(CHECK, CONFIG, "dias_copia >= 1")


def downgrade() -> None:
    op.drop_constraint(CHECK, CONFIG, type_="check")
    op.drop_column(CONFIG, "dias_copia")
    op.drop_table(TABLE)
