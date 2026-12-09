"""WhatsApp familiar marks bound to their owner: whatsapp_familiares.duenio_usuario_id + whatsapp_phones.owner_asignado_por

Revision ID: 20270116_whatsapp_familiares_duenio
Revises: 20270115_whatsapp_familiares
Create Date: 2026-12-09

Orchestrator's rule (verbatim): "familiar marks are bound to the owner who made/received them; when a line's owner
changes, existing familiar chats stay hidden from EVERYONE (new owner included) until the new owner re-marks/unmarks;
config can never read them."

- `whatsapp_familiares.duenio_usuario_id`: the line owner the mark is bound to; only he, while he owns the line, sees
  its chat. Backfilled with the line's current owner, so nothing changes for existing marks.
- `whatsapp_phones.owner_asignado_por`: who last set the owner. An owner who appointed himself cannot adopt or
  release inherited marks.

Downgrade drops both columns: the bindings are lost (the marks themselves stay).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270116_whatsapp_familiares_duenio"
down_revision: Union[str, None] = "20270115_whatsapp_familiares"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_familiares",
        sa.Column("duenio_usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_whatsapp_familiares_duenio_usuario_id", "whatsapp_familiares", ["duenio_usuario_id"])
    op.add_column(
        "whatsapp_phones",
        sa.Column("owner_asignado_por", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
    )
    op.execute(
        "UPDATE whatsapp_familiares f SET duenio_usuario_id = p.owner_usuario_id "
        "FROM whatsapp_phones p WHERE p.id = f.phone_id"
    )


def downgrade() -> None:
    op.drop_column("whatsapp_phones", "owner_asignado_por")
    op.drop_index("ix_whatsapp_familiares_duenio_usuario_id", table_name="whatsapp_familiares")
    op.drop_column("whatsapp_familiares", "duenio_usuario_id")
