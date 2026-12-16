"""Hide from sale the products GBP moved to an excluded category (#2738).

Revision ID: 20270151_productos_oculto_categoria
Revises: 20270147_gbp_ws_vendedores
Create Date: 2026-12-16

`productos_erp.oculto_por_categoria`: true while the product's GBP category is one the ERP product query excludes
(1, 67, 72 PRODUCCIÓN), with a partial index on the true rows. Only the ERP sync sets and clears it; `activo` keeps its own meaning. The sale lists, exports,
Tienda, MCP and the ML panel's Sin MLA view skip those products (`producto_banlist_filtro.en_venta`). Every existing
row starts false: the first sync after deploy flags the ones already in PRODUCCIÓN.

Chains on main's head at PR time; it moves on top of any migration that lands first.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270151_productos_oculto_categoria"
down_revision: Union[str, None] = "20270147_gbp_ws_vendedores"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "productos_erp"
COLUMNA = "oculto_por_categoria"
INDICE = "ix_productos_erp_oculto_por_categoria"


def upgrade() -> None:
    op.add_column(TABLA, sa.Column(COLUMNA, sa.Boolean(), nullable=False, server_default=sa.false()))
    # Partial: only the few hidden rows (PRODUCCIÓN) are indexed.
    op.create_index(INDICE, TABLA, [COLUMNA], postgresql_where=sa.text(COLUMNA))


def downgrade() -> None:
    op.drop_index(INDICE, table_name=TABLA)
    op.drop_column(TABLA, COLUMNA)
