"""A por fuera invoice that repeats a Mercado Libre sale already invoiced and credited counts once (owner 30/12).

Revision ID: 20270232_ml_reinvoices
Revises: 20270229_ml_buyer_document_index

Two columns on `ventas_fuera_operaciones`: which sale it repeats, and whether Mercado Libre counts that sale now. Both
are written by the live load (`app.services.ventas_fuera_gbp.ml_reinvoices`), so the figures only change when it runs.
Adding them rewrites no row; `lock_timeout` keeps a busy table from holding the deploy. The downgrade drops them: every
invoice adds again.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision: str = "20270232_ml_reinvoices"
down_revision: Union[str, None] = "20270229_ml_buyer_document_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "ventas_fuera_operaciones"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column(TABLE, sa.Column("ml_reinvoice", JSONB(), nullable=True))
    op.add_column(TABLE, sa.Column("counted_in_ml", sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.drop_column(TABLE, "counted_in_ml")
    op.drop_column(TABLE, "ml_reinvoice")
