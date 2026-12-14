"""odoo_avisos_*: state of the Odoo bell notices (Odoo P8)

Revision ID: 20270131_odoo_avisos
Revises: 20270130_crm_oportunidades
Create Date: 2026-12-09

Study §9: a 5-minute job reads Odoo with each user's own key and creates `agenda.*` notices. It needs three small
tables of its own:
- `odoo_avisos_usuarios`: each user's last complete check (no row = his first run: snapshot only, no notices).
- `odoo_avisos_registros`: the per-user snapshot of the tasks he is assigned to (with their stage) and the events he
  attends (with their end).
- `odoo_avisos_enviados`: the notices already sent, unique per (user, code); the job prunes rows older than 30 days.

New tables only: no existing data changes (`notificaciones` is untouched). The downgrade drops the three.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270131_odoo_avisos"
down_revision: Union[str, None] = "20270130_crm_oportunidades"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _usuario_id(primary_key: bool) -> sa.Column:
    return sa.Column(
        "usuario_id",
        sa.Integer(),
        sa.ForeignKey("usuarios.id", ondelete="CASCADE"),
        primary_key=primary_key,
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "odoo_avisos_usuarios",
        _usuario_id(True),
        sa.Column("revisado_el", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tareas_cursor_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tareas_cursor_id", sa.Integer(), nullable=True),
        sa.Column("eventos_cursor_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eventos_cursor_id", sa.Integer(), nullable=True),
    )
    op.create_table(
        "odoo_avisos_registros",
        _usuario_id(True),
        sa.Column("modelo", sa.String(10), primary_key=True),
        sa.Column("registro_id", sa.Integer(), primary_key=True),
        sa.Column("etapa_id", sa.Integer(), nullable=True),
        sa.Column("fin", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "odoo_avisos_enviados",
        sa.Column("id", sa.Integer(), primary_key=True),
        _usuario_id(False),
        sa.Column("codigo", sa.String(120), nullable=False),
        sa.Column("creado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("usuario_id", "codigo", name="uq_odoo_avisos_enviados_usuario_codigo"),
    )
    op.create_index("ix_odoo_avisos_enviados_creado_el", "odoo_avisos_enviados", ["creado_el"])


def downgrade() -> None:
    op.drop_table("odoo_avisos_enviados")
    op.drop_table("odoo_avisos_registros")
    op.drop_table("odoo_avisos_usuarios")
