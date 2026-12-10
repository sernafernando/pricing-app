"""WhatsApp familiar numbers: whatsapp_phones.owner_usuario_id + whatsapp_familiares

Revision ID: 20270115_whatsapp_familiares
Revises: 20270109_unificacion_legajo
Create Date: 2026-12-09

F1 of handoffs/whatsapp-familiar-plan.md. Owner 09/12 (L10): "una marca de familiar, y esos solo los puede ver quién
es el dueño de la línea"; (L12): "al revés, que arranquen abiertas hasta que definan sus familiares, el número es de
la empresa."

- `whatsapp_phones.owner_usuario_id`: the line's owner, the only user who sees its familiar chats. NULL = no owner
  (then a familiar chat is seen by nobody). Backfilled from `sm_id` when exactly one active user has that vendedor.
- `whatsapp_phones.owner_asignado_por`: who last set the owner. An owner who appointed himself cannot adopt or
  release the marks he inherited (orchestrator: "config can never read them").
- Table `whatsapp_familiares`: (line, number) pairs, numbers stored like `whatsapp_chats.peer_phone`, unique per line.
  Keyed by number so they can be loaded before the line ingests anything. `duenio_usuario_id` binds each mark to the
  line owner who made or received it (orchestrator: "familiar marks are bound to the owner who made/received them;
  when a line's owner changes, existing familiar chats stay hidden from EVERYONE (new owner included) until the new
  owner re-marks/unmarks").

Downgrade drops the table and both columns: every familiar mark is lost on rollback.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270115_whatsapp_familiares"
down_revision: Union[str, None] = "20270109_unificacion_legajo"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_phones",
        sa.Column("owner_usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_whatsapp_phones_owner_usuario_id", "whatsapp_phones", ["owner_usuario_id"])
    op.add_column(
        "whatsapp_phones",
        sa.Column("owner_asignado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
    )
    op.execute(
        """
        UPDATE whatsapp_phones p
           SET owner_usuario_id = (SELECT u.id FROM usuarios u WHERE u.sm_id = p.sm_id AND u.activo)
         WHERE p.sm_id IS NOT NULL
           AND (SELECT count(*) FROM usuarios u WHERE u.sm_id = p.sm_id AND u.activo) = 1
        """
    )
    op.create_table(
        "whatsapp_familiares",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("phone_id", sa.Integer(), sa.ForeignKey("whatsapp_phones.id", ondelete="CASCADE"), nullable=False),
        sa.Column("numero", sa.String(20), nullable=False),
        sa.Column("duenio_usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("phone_id", "numero", name="uq_whatsapp_familiares_phone_numero"),
    )
    op.create_index("ix_whatsapp_familiares_duenio_usuario_id", "whatsapp_familiares", ["duenio_usuario_id"])


def downgrade() -> None:
    op.drop_index("ix_whatsapp_familiares_duenio_usuario_id", table_name="whatsapp_familiares")
    op.drop_table("whatsapp_familiares")
    op.drop_column("whatsapp_phones", "owner_asignado_por")
    op.drop_index("ix_whatsapp_phones_owner_usuario_id", table_name="whatsapp_phones")
    op.drop_column("whatsapp_phones", "owner_usuario_id")
