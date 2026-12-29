"""Purchase orders made in Pricing: test suppliers, orders, their lines and what happened to them

Revision ID: 20270216_supplier_orders
Revises: 20270213_serials_from_gbp
Create Date: 2026-12-29

odoo-roadmap N. Four new tables; today's Compras is not touched. No permission is added: the screens ask for today's of
Compras plus `ventas_fuera.use_trial_products`.
- Two invented suppliers. An order can only have one of them, and only trial products.
- Nothing of money: payments, balances and the supplier's account live in Odoo.
- Going back deletes the test orders. It keeps their counter in `numeracion_contadores`, so no number is given twice.
- The foreign keys take a SHARE ROW EXCLUSIVE lock on `empresas`, `usuarios` and `trial_products`; with
  `lock_timeout = '5s'` it fails fast instead of queueing.
down_revision must be the single alembic head of origin/main at merge; re-chain it if main advanced.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20270216_supplier_orders"
down_revision: Union[str, None] = "20270213_serials_from_gbp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BASE = 900_000_000


def _set_lock_timeout() -> None:
    op.execute("SELECT set_config('supplier_orders.lock_timeout_previous', current_setting('lock_timeout'), true)")
    op.execute("SELECT set_config('lock_timeout', '5s', true)")


def _restore_lock_timeout() -> None:
    op.execute("SELECT set_config('lock_timeout', current_setting('supplier_orders.lock_timeout_previous'), true)")


def _fk(name: str, target: str, *, ondelete: str = "RESTRICT", nullable: bool = False, big: bool = False) -> sa.Column:
    kind = sa.BigInteger() if big else sa.Integer()
    return sa.Column(name, kind, sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    _set_lock_timeout()
    suppliers = op.create_table(
        "trial_suppliers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("name", sa.String(255), nullable=False, unique=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint(f"id >= {BASE + 1}", name="ck_trial_suppliers_id"),
    )
    op.create_table(
        "supplier_orders",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("number", sa.String(32), nullable=False, unique=True),
        _fk("company_id", "empresas.id"),
        _fk("supplier_id", "trial_suppliers.id"),
        sa.Column("status", sa.String(24), nullable=False, server_default="borrador"),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("exchange_rate", sa.Numeric(18, 6), nullable=True),
        sa.Column("net", sa.Numeric(18, 2), nullable=False),
        sa.Column("vat", sa.Numeric(18, 2), nullable=False),
        sa.Column("total", sa.Numeric(18, 2), nullable=False),
        sa.Column("payment_terms", sa.String(200), nullable=True),
        sa.Column("payment_date", sa.Date(), nullable=True),
        sa.Column("needs_pickup", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("invoice_number", sa.String(50), nullable=True),
        sa.Column("invoice_documents", sa.String(500), nullable=True),
        sa.Column("order_documents", sa.String(500), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        _fk("created_by_id", "usuarios.id"),
        _fk("approved_by_id", "usuarios.id", nullable=True),
        _fk("corrects_id", "supplier_orders.id", nullable=True, big=True),
        _now("created_at"),
        _now("updated_at"),
        sa.UniqueConstraint("corrects_id"),
        sa.CheckConstraint(
            "status IN ('borrador', 'pendiente_aprobacion', 'aprobado', 'rechazado', 'cancelado')",
            name="ck_supplier_orders_status",
        ),
        sa.CheckConstraint("currency IN ('ARS', 'USD')", name="ck_supplier_orders_currency"),
        sa.CheckConstraint(
            "exchange_rate IS NULL OR (currency = 'USD' AND exchange_rate > 0)",
            name="ck_supplier_orders_exchange_rate",
        ),
        sa.CheckConstraint("total > 0 AND total = net + vat", name="ck_supplier_orders_total"),
    )
    for column in ("company_id", "supplier_id", "status", "created_by_id", "approved_by_id"):
        op.create_index(f"ix_supplier_orders_{column}", "supplier_orders", [column])
    op.create_table(
        "supplier_order_lines",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        _fk("order_id", "supplier_orders.id", ondelete="CASCADE", big=True),
        _fk("item_id", "trial_products.item_id"),
        sa.Column("code", sa.String(100), nullable=False),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("vat_rate", sa.Numeric(4, 2), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_cost", sa.Numeric(18, 4), nullable=False),
        sa.Column("discount", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("net", sa.Numeric(18, 2), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_supplier_order_lines_quantity"),
        sa.CheckConstraint("unit_cost >= 0", name="ck_supplier_order_lines_unit_cost"),
        sa.CheckConstraint("discount BETWEEN 0 AND 100", name="ck_supplier_order_lines_discount"),
    )
    op.create_table(
        "supplier_order_events",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        _fk("order_id", "supplier_orders.id", ondelete="CASCADE", big=True),
        sa.Column("kind", sa.String(48), nullable=False),
        _fk("user_id", "usuarios.id"),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        _now("created_at"),
    )
    for table, column in (
        ("supplier_order_lines", "order_id"),
        ("supplier_order_lines", "item_id"),
        ("supplier_order_events", "order_id"),
        ("supplier_order_events", "user_id"),
    ):
        op.create_index(f"ix_{table}_{column}", table, [column])
    op.bulk_insert(suppliers, [{"id": BASE + n, "name": f"Proveedor de Prueba {n}"} for n in (1, 2)])
    _restore_lock_timeout()


def downgrade() -> None:
    _set_lock_timeout()
    for table in ("supplier_order_events", "supplier_order_lines", "supplier_orders", "trial_suppliers"):
        op.drop_table(table)
    _restore_lock_timeout()
