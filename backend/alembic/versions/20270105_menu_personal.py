"""Personal sidebar menu: usuario_menu_preferencias

Revision ID: 20270105_menu_personal
Revises: 20270104_ventas_fuera_todos_vendedores
Create Date: 2026-12-09

- `usuario_menu_preferencias`: one row per user (removed with the user) with the sidebar entries the user hid
  (`ocultos`, JSONB list of paths, default empty) and the chosen home page (`inicio`, NULL = the first permitted
  page). No permission changes.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270105_menu_personal"
down_revision: Union[str, None] = "20270104_ventas_fuera_todos_vendedores"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "usuario_menu_preferencias",
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("ocultos", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("inicio", sa.String(255), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("usuario_menu_preferencias")
