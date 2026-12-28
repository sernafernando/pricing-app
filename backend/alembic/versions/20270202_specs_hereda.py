"""producto_specs.hereda: whether a notebook variant follows its base's specs

Revision ID: 20270202_specs_hereda
Revises: 20270201_mp_transferencias
Create Date: 2026-12-28

The rows that exist today get false and change nothing until the owner approves their list (`app.scripts.herencia_specs`);
every row created from now on gets true. Adding a column with a constant default does not rewrite the table. The
downgrade drops the column: the values variants already took from their base stay in their rows.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270202_specs_hereda"
down_revision: Union[str, None] = "20270201_mp_transferencias"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "producto_specs"
COLUMN = "hereda"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.alter_column(TABLE, COLUMN, server_default=sa.text("true"))


def downgrade() -> None:
    op.drop_column(TABLE, COLUMN)
