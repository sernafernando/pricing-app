"""What people say about the cancelled parcels that have to come back

Revision ID: 20270222_cancelled_parcel_marks
Revises: 20270221_flex_cancelled_visit
Create Date: 2026-12-30

down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.

One new, empty table: no row of another one changes. Going back loses how each parcel was checked and which ones were
lost, invoiced or covered; "Retornado" stays in `etiquetas_envio`.
- With `lock_timeout = '5s'` it fails fast instead of queueing the app behind the lock on `usuarios`.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270222_cancelled_parcel_marks"
down_revision: Union[str, None] = "20270221_flex_cancelled_visit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "cancelled_parcel_marks"


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)


def _wait_little() -> None:
    op.execute("SELECT set_config('cancelled_parcels.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _as_before() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('cancelled_parcels.lock_timeout_previous'), true)")


def upgrade() -> None:
    _wait_little()
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipping_id", sa.String(50), nullable=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("source", sa.String(10), nullable=False, server_default="person"),
        sa.Column("method", sa.String(10), nullable=True),
        sa.Column("code_read", sa.String(200), nullable=True),
        sa.Column("item_id", sa.Integer(), nullable=True),
        sa.Column("serial", sa.String(100), nullable=True),
        sa.Column("chosen_among", sa.Integer(), nullable=True),
        sa.Column("condition", sa.String(15), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("from_id", sa.Integer(), sa.ForeignKey(f"{TABLE}.id", ondelete="RESTRICT"), nullable=True),
        _user("user_id"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        _user("undone_by_id"),
        sa.CheckConstraint(
            "kind IN ('returned', 'unit', 'lost', 'invoiced', 'covered', 'loose')",
            name="ck_cancelled_parcel_marks_kind",
        ),
        sa.CheckConstraint("source IN ('person', 'odoo')", name="ck_cancelled_parcel_marks_source"),
        sa.CheckConstraint(
            "method IS NULL OR method IN ('label', 'typed', 'serial', 'ean', 'by_hand', 'shipments')",
            name="ck_cancelled_parcel_marks_method",
        ),
        sa.CheckConstraint(
            "condition IS NULL OR condition IN ('empty', 'broken', 'incomplete', 'wrong_product', 'other_serial')",
            name="ck_cancelled_parcel_marks_condition",
        ),
        sa.CheckConstraint("(kind = 'loose') = (shipping_id IS NULL)", name="ck_cancelled_parcel_marks_shipping_id"),
        sa.CheckConstraint("source <> 'person' OR user_id IS NOT NULL", name="ck_cancelled_parcel_marks_user"),
    )
    op.create_index(
        "uq_cancelled_parcel_marks_single",
        TABLE,
        ["shipping_id", "kind"],
        unique=True,
        postgresql_where=sa.text("undone_at IS NULL AND kind IN ('returned', 'lost', 'invoiced', 'covered')"),
    )
    op.create_index("ix_cancelled_parcel_marks_shipping_id", TABLE, ["shipping_id"])
    op.create_index("ix_cancelled_parcel_marks_from_id", TABLE, ["from_id"])
    _as_before()


def downgrade() -> None:
    # Its foreign keys need `usuarios` too.
    _wait_little()
    op.drop_table(TABLE)
    _as_before()
