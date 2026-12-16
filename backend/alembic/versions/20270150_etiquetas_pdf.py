"""The stored ML PDF of the Flex comercial labels of each print batch (handoffs/etiquetas-flex-comercial-pdf-tarea.md).

`etiquetas_pdf`: one row per Etiquetas ML print or Envíos Flex ZIP upload that printed Flex shipments with a business
address; the worker fetches their ML PDF with retries and stores one file per batch (`app/models/etiqueta_pdf.py`).

New table only; the downgrade drops it (the files under ETIQUETAS_PDF_DIR stay on disk).

Revision ID: 20270150_etiquetas_pdf
Revises: 20270153_clientes_editar_permiso
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270150_etiquetas_pdf"
down_revision: Union[str, None] = "20270153_clientes_editar_permiso"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "etiquetas_pdf"


def upgrade() -> None:
    op.create_table(
        TABLA,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "impresion_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("preparacion_impresiones.id", ondelete="CASCADE"),
            nullable=True,
            unique=True,
        ),
        sa.Column("upload_batch_id", postgresql.UUID(as_uuid=True), nullable=True, unique=True),
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("nombre_archivo", sa.String(255), nullable=True),
        sa.Column("shipment_ids", postgresql.JSONB(), nullable=False),
        sa.Column("estado", sa.String(20), server_default=sa.text("'pendiente'"), nullable=False),
        sa.Column(
            "reusa_id", postgresql.UUID(as_uuid=True), sa.ForeignKey(f"{TABLA}.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("intentos", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("proximo_intento_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("faltantes", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("path_archivo", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("estado IN ('pendiente', 'listo', 'fallo', 'reusa')", name="ck_etiquetas_pdf_estado"),
    )
    op.create_index(
        "ix_etiquetas_pdf_pendientes",
        TABLA,
        ["proximo_intento_at"],
        postgresql_where=sa.text("estado = 'pendiente'"),
    )
    op.create_index("ix_etiquetas_pdf_created_at", TABLA, ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_etiquetas_pdf_created_at", table_name=TABLA)
    op.drop_index("ix_etiquetas_pdf_pendientes", table_name=TABLA)
    op.drop_table(TABLA)
