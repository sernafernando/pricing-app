"""Text variables in Mail: the values changed in the mails to one address, and what the owners of the private variables in
shared templates answered about giving them.

Two new tables; no existing data changes. Runs with `lock_timeout = '5s'` (as 20270227): the foreign keys lock `usuarios`,
`text_variables` and `mail_templates` for a moment.

Revision ID: 20270231_mail_text_values
Revises: 20270229_ml_buyer_document_index
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270231_mail_text_values"
down_revision: Union[str, None] = "20270229_ml_buyer_document_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "text_variable_mail_values"
ANSWERS = "mail_template_variables"


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('mail_text_values.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('mail_text_values.lock_timeout_previous'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("address", sa.String(320), nullable=False),
        sa.Column("variable_id", sa.Integer(), sa.ForeignKey("text_variables.id", ondelete="CASCADE"), nullable=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("changed_by", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(f"ix_{TABLE}_variable_id", TABLE, ["variable_id"])
    op.create_index(
        f"uq_{TABLE}_variable",
        TABLE,
        ["address", "variable_id"],
        unique=True,
        postgresql_where=sa.text("variable_id IS NOT NULL"),
    )
    op.create_index(
        f"uq_{TABLE}_name", TABLE, ["address"], unique=True, postgresql_where=sa.text("variable_id IS NULL")
    )
    op.create_table(
        ANSWERS,
        sa.Column(
            "template_id", sa.Integer(), sa.ForeignKey("mail_templates.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "variable_id", sa.Integer(), sa.ForeignKey("text_variables.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("shared", sa.Boolean(), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(f"ix_{ANSWERS}_variable_id", ANSWERS, ["variable_id"])
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    op.drop_table(ANSWERS)
    op.drop_table(TABLE)
    _restore_lock_timeout()
