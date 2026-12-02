"""ventas_fuera_ml_metricas.agregado_no_cuadra_at (post-write guard of the por fuera metrics)

Revision ID: 20261202_metricas_fuera_no_cuadra
Revises: 20261209_sale_order_header_borrado_en_gbp (PR #2442; merge order #2439 -> #2442 -> #2445)
Create Date: 2026-12-02

Live-GBP study §8.3, slice 1: after writing, each document's rows must add up to its GBP lines' own qty x price. A
document that does not gets this timestamp on its rows, and the readers leave those rows out. Nullable, with no
default: existing rows are not flagged and the table is not rewritten (8.4k rows in prod).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261202_metricas_fuera_no_cuadra"
down_revision: Union[str, None] = "20261209_sale_order_header_borrado_en_gbp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ventas_fuera_ml_metricas", sa.Column("agregado_no_cuadra_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("ventas_fuera_ml_metricas", "agregado_no_cuadra_at")
