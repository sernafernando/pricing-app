"""whatsapp_messages.contactos: the name and phones of a contact card

Revision ID: 20270206_wa_contact_cards
Revises: 20270201_mp_transferencias
Create Date: 2026-12-28

Owner 28/12: share a contact from Pricing, and read the ones that arrive. A card came in as a message without text, so
Pricing could not say whose it was. `contactos` keeps `[{"nombre", "telefonos"}]`; nullable, no default, NULL for any
other message and for the cards stored before this.

LOCK NOTE: ADD COLUMN without a default is catalog-only (no rewrite) but takes an ACCESS EXCLUSIVE lock on
`whatsapp_messages`; both ways run with `lock_timeout = '5s'` and fail fast instead of queueing behind an open writer.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270206_wa_contact_cards"
down_revision: Union[str, None] = "20270201_mp_transferencias"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "whatsapp_messages"
COLUMN = "contactos"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('wa_cards.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('wa_cards.lock_timeout_previous'), true)")


def upgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.add_column(TABLE, sa.Column(COLUMN, postgresql.JSONB(), nullable=True))
    if postgres:
        _restore_lock_timeout()


def downgrade() -> None:
    postgres = _is_postgres()
    if postgres:
        _set_lock_timeout()
    op.drop_column(TABLE, COLUMN)
    if postgres:
        _restore_lock_timeout()
