"""Index of the customers with an email, for the address suggestions of Mail (a few thousand of about 400,000: without
it every search reads the whole table).

An index only: no data is changed.

Revision ID: 20270186_customer_email_index
Revises: 20270183_mail_conversaciones
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270186_customer_email_index"
down_revision: Union[str, None] = "20270183_mail_conversaciones"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_tb_customer_con_email", "tb_customer", ["comp_id", "cust_id"], postgresql_where=sa.text("cust_email <> ''")
    )


def downgrade() -> None:
    op.drop_index("ix_tb_customer_con_email", table_name="tb_customer")
