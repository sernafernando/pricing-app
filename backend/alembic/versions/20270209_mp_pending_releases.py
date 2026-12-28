"""Mercado Pago pending releases: our copy of the payments to be released, by day

Revision ID: 20270209_mp_pending_releases
Revises: 20270206_wa_contact_cards
Create Date: 2026-12-28

Two new, empty tables: the worker fills them. It uses the permission `mercadopago.ver_transferencias`, already there.
down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270209_mp_pending_releases"
down_revision: Union[str, None] = "20270206_wa_contact_cards"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mp_release_days",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(300), nullable=True),
    )
    op.create_table(
        "mp_release_payments",
        sa.Column("payment_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("release_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("release_status", sa.String(30), nullable=True),
        sa.Column("operation_type", sa.String(40), nullable=True),
        sa.Column("currency", sa.String(10), nullable=True),
        sa.Column("net_amount", sa.Numeric(17, 2), nullable=True),
        sa.Column("refunded_amount", sa.Numeric(17, 2), nullable=False),
    )
    op.create_index("ix_mp_release_payments_day", "mp_release_payments", ["day"])


def downgrade() -> None:
    op.drop_table("mp_release_payments")
    op.drop_table("mp_release_days")
