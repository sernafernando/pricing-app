"""Mercado Pago reports: the task Mercado Pago opened for each one, and its last state

Revision ID: 20270210_mp_report_task
Revises: 20270206_wa_contact_cards
Create Date: 2026-12-28

Two empty columns, so that a report accepted and never made can be followed (`GET .../release_report/task/{id}`).
down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270210_mp_report_task"
down_revision: Union[str, None] = "20270206_wa_contact_cards"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("mp_informes", sa.Column("mp_task_id", sa.BigInteger(), nullable=True))
    op.add_column("mp_informes", sa.Column("mp_task_status", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("mp_informes", "mp_task_status")
    op.drop_column("mp_informes", "mp_task_id")
