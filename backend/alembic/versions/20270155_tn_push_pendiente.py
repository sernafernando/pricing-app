"""tn vinculaciones: the TN push outbox (one row per item to evaluate again) and the token last evaluated per variant

Revision ID: 20270155_tn_push_pendiente
Revises: 20270154_tactical_cobranza_verificada
Create Date: 2026-12-16

Replaces the pilot push's full scan every 15 minutes: every change that moves a TN value (the card percentage, the
Web Transferencia switch or price, the stock sync) enqueues its items with a NEW token, and a minute drain evaluates
only those. A NEW, empty table and a NEW nullable column; no existing data changes:
- `tn_push_pendiente`: one row per item; `intentos` / `proximo_intento_at` are the backoff of a failed push and
  `ultimo_error` its reason (no secrets).
- `tn_vinculos_variante.token_empujado`: the token whose values the drain last evaluated for the variant.
The downgrade drops both.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270155_tn_push_pendiente"
down_revision: Union[str, None] = "20270154_tactical_cobranza_verificada"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table("tn_push_pendiente"):
        op.create_table(
            "tn_push_pendiente",
            sa.Column("item_id", sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column("token", sa.String(36), nullable=False),
            sa.Column("motivo", sa.String(40), nullable=False),
            sa.Column("encolado_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("intentos", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("proximo_intento_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("ultimo_error", sa.Text(), nullable=True),
            sa.Column("estado", sa.String(16), nullable=False, server_default="pendiente"),
        )
        op.create_index("ix_tn_push_pendiente_proximo_intento_at", "tn_push_pendiente", ["proximo_intento_at"])
    columnas = {columna["name"] for columna in inspector.get_columns("tn_vinculos_variante")}
    if "token_empujado" not in columnas:
        op.add_column("tn_vinculos_variante", sa.Column("token_empujado", sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column("tn_vinculos_variante", "token_empujado")
    op.drop_index("ix_tn_push_pendiente_proximo_intento_at", table_name="tn_push_pendiente")
    op.drop_table("tn_push_pendiente")
