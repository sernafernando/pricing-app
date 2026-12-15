"""Etiquetas ML print batches remember which shipments the print loaded into Envíos Flex, so the "¿Para cuándo?" date
goes only to them once the labels are out (etiquetas-fecha-lote S2-S4); a reprint keeps its first print's date.

`preparacion_impresion_lotes.pendientes_fecha`: jsonb list, NOT NULL, default '[]' (the batches alive at upgrade time
just have nothing pending). The downgrade drops the column; batches are short-lived and the dates already written
stay in `etiquetas_envio` and the audit.

Revision ID: 20270141_etiquetas_lote_pendientes_fecha
Revises: 20270140_compras_sobrantes_permiso
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270141_etiquetas_lote_pendientes_fecha"
down_revision: Union[str, None] = "20270140_compras_sobrantes_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "preparacion_impresion_lotes"
COLUMNA = "pendientes_fecha"


def upgrade() -> None:
    op.add_column(
        TABLA,
        sa.Column(COLUMNA, postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )


def downgrade() -> None:
    op.drop_column(TABLA, COLUMNA)
