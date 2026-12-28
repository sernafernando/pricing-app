"""whatsapp_phones.numero and the linking attempt: link a line's phone from Pricing

Revision ID: 20270200_wa_line_number
Revises: 20270199_etiqueta_copias
Create Date: 2026-12-28

Owner 28/12: a phone that got unlinked is linked again from Pricing. `numero` is the line's own number, so a QR scanned
with another phone is told apart before any of its chats is stored; `vinculando_*` hold who is linking the line, since
when, and when the last QR was shown and to whom. Nothing about the QR itself is stored. All nullable, no default: `numero` starts
empty and a line being read takes the number WAHA says is connected.

LOCK NOTE: ADD COLUMN without a default is catalog-only (no rewrite) but takes an ACCESS EXCLUSIVE lock on
`whatsapp_phones` (and a brief one on `usuarios` for the foreign key); both ways run with `lock_timeout = '5s'` and
fail fast instead of queueing behind an open writer.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270200_wa_line_number"
down_revision: Union[str, None] = "20270199_etiqueta_copias"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "whatsapp_phones"
COLUMNS = ("numero", "vinculando_usuario_id", "vinculando_desde", "vinculando_qr_at", "vinculando_qr_usuario_id")
FK = "fk_whatsapp_phones_vinculando_usuario"
FK_QR = "fk_whatsapp_phones_vinculando_qr_usuario"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('wa_line.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('wa_line.lock_timeout_previous'), true)")


def upgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.add_column(TABLE, sa.Column("numero", sa.String(20), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "vinculando_usuario_id",
            sa.Integer(),
            sa.ForeignKey("usuarios.id", name=FK, ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(TABLE, sa.Column("vinculando_desde", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("vinculando_qr_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "vinculando_qr_usuario_id",
            sa.Integer(),
            sa.ForeignKey("usuarios.id", name=FK_QR, ondelete="SET NULL"),
            nullable=True,
        ),
    )
    if postgres:
        _restore_lock_timeout()


def downgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    for column in reversed(COLUMNS):
        op.drop_column(TABLE, column)
    if postgres:
        _restore_lock_timeout()
