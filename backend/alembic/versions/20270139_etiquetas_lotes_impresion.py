"""Etiquetas ML print batches: the exact shipments of one print, its user and its expiry, so the active preset's
mensajería is assigned only to what was printed (etiquetas-presets-mensajeria S6, verify #2709).

`preparacion_impresion_lotes`: id (uuid), usuario_id (FK usuarios, cascade), shipment_ids (jsonb list), created_at,
expira_at (indexed: expired batches are deleted on every new print). Rows are short-lived and single-use; the
downgrade drops the table and loses nothing durable (the assignments themselves live in the logistics history).

Revision ID: 20270139_etiquetas_lotes_impresion
Revises: 20270138_anura_internos
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270139_etiquetas_lotes_impresion"
down_revision: Union[str, None] = "20270138_anura_internos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "preparacion_impresion_lotes"
INDEX = "ix_preparacion_impresion_lotes_expira_at"


def upgrade() -> None:
    op.create_table(
        TABLA,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False),
        sa.Column("shipment_ids", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expira_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(INDEX, TABLA, ["expira_at"])


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLA)
    op.drop_table(TABLA)
