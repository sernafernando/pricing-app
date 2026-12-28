"""serial_units: one row per physical unit of a product that needs a serial

Revision ID: 20270207_serial_units
Revises: 20270206_wa_contact_cards
Create Date: 2026-12-28

Owner 28/12: the units in stock are always the serials loaded. A new table, empty: nothing reads it until "Seriar
productos" is turned on, and no existing data changes. The downgrade drops it with the serials it holds.

LOCK NOTE: its foreign keys lock `pedidos_compra`, `usuarios` and `operadores` for an instant, both ways;
`lock_timeout = '5s'` fails fast instead of queueing behind an open writer.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270207_serial_units"
down_revision: Union[str, None] = "20270206_wa_contact_cards"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "serial_units"


def _user(name: str, table: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=nullable)


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('serial_units.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('serial_units.lock_timeout_previous'), true)")


def upgrade() -> None:
    _set_lock_timeout()
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("serial", sa.String(100), nullable=False),
        sa.Column("pedido_id", sa.BigInteger(), sa.ForeignKey("pedidos_compra.id", ondelete="SET NULL")),
        sa.Column("oc_comp_id", sa.Integer()),
        sa.Column("oc_bra_id", sa.Integer()),
        sa.Column("oc_poh_id", sa.BigInteger()),
        sa.Column("pod_id", sa.BigInteger()),
        _user("usuario_id", "usuarios", nullable=False),
        _user("operador_id", "operadores"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("removed_at", sa.DateTime(timezone=True)),
        _user("removed_by_id", "usuarios"),
        _user("removed_operador_id", "operadores"),
        sa.CheckConstraint("serial = trim(serial) AND serial <> ''", name="ck_serial_units_serial"),
        sa.CheckConstraint("(removed_at IS NULL) = (removed_by_id IS NULL)", name="ck_serial_units_removed"),
    )
    op.create_index(
        "uq_serial_units_serial",
        TABLE,
        [sa.text("upper(serial)")],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL"),
    )
    op.create_index("ix_serial_units_item_id", TABLE, ["item_id"])
    op.create_index("ix_serial_units_pedido_id", TABLE, ["pedido_id"])
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    op.drop_table(TABLE)
    _restore_lock_timeout()
