"""Mail: the hidden recipients (CCO) of drafts, sends, stored mail and the deletion log.

Revision ID: 20270180_mail_bcc
Revises: 20270177_ml_coupon_seed_used
Create Date: 2026-12-23

handoffs/mail-destinatarios-cco-plantillas-tarea.md PR 1. New nullable columns: no data is changed, and the code before
this migration keeps writing its rows without them.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270180_mail_bcc"
down_revision: Union[str, None] = "20270177_ml_coupon_seed_used"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("mail_borradores", "mail_envios", "mail_mensajes", "mail_borrados")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("bcc", sa.JSON(), nullable=True))


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_column(table, "bcc")
