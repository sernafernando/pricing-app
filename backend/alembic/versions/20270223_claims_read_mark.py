"""rma_claims_ml: when it was last read whole from ML, and what `resource_id` is the number of

Revision ID: 20270223_claims_read_mark
Revises: 20270222_cancelled_parcel_marks
Create Date: 2026-12-30

down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.

Two empty columns. `read_at`: the start of the last reading in which ML answered the claim, its return and its review;
NULL = never read whole. `resource_type`: `order` or `shipment`, filled here for the rows whose full claim is stored
(some 1,200). `updated_at` is not touched: Traza compares it with ML's notices.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270223_claims_read_mark"
down_revision: Union[str, None] = "20270222_cancelled_parcel_marks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "rma_claims_ml"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_TABLE, sa.Column("read_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(_TABLE, sa.Column("resource_type", sa.String(20), nullable=True))
    op.execute(
        f"UPDATE {_TABLE} SET resource_type = left(raw_claim->>'resource', 20) WHERE raw_claim->>'resource' IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column(_TABLE, "resource_type")
    op.drop_column(_TABLE, "read_at")
