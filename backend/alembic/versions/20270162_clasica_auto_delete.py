"""Automatic Clásica price deletion: global rule, per-product values and the deletion log.

Revision ID: 20270162_clasica_auto_delete
Revises: 20270161_ml_publicar_abm
Create Date: 2026-12-21

- `clasica_auto_delete_settings`: one row (id=1) with the global rule, seeded with the proposed defaults.
- `clasica_auto_delete_overrides`: per-product values, NULL = use the global one.
- `clasica_price_deletions`: one row per deleted Clásica price, with the removed prices (to restore them), the
  markup the action keeps and the Clásica price set from it.
- `productos_pricing.clasica_origin_deletion_id` (nullable): the deletion that set the current Clásica price (badge).
No existing row is changed: the new column reads NULL. The downgrade drops the column and the three tables.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270162_clasica_auto_delete"
down_revision: Union[str, None] = "20270161_ml_publicar_abm"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ACTION_CHECK = "action IN ('delete', 'average_markup', 'safety_markup')"

# Proposed defaults (the owner confirms them in the PR): 30 days without stock OR 30 days with every publication paused;
# the action only deletes the price; safety markup 20%.
DEFAULT_STOCK_DAYS = 30
DEFAULT_PAUSED_DAYS = 30
DEFAULT_ACTION = "delete"
DEFAULT_SAFETY_MARKUP = 20


def upgrade() -> None:
    op.create_table(
        "clasica_auto_delete_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("stock_days", sa.Integer(), nullable=False),
        sa.Column("paused_days", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("safety_markup", sa.Numeric(10, 2), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_clasica_auto_delete_settings_singleton"),
        sa.CheckConstraint(_ACTION_CHECK, name="ck_clasica_auto_delete_settings_action"),
    )
    op.execute(
        sa.text(
            "INSERT INTO clasica_auto_delete_settings (id, stock_days, paused_days, action, safety_markup) "
            "VALUES (1, :stock_days, :paused_days, :action, :safety_markup)"
        ).bindparams(
            stock_days=DEFAULT_STOCK_DAYS,
            paused_days=DEFAULT_PAUSED_DAYS,
            action=DEFAULT_ACTION,
            safety_markup=DEFAULT_SAFETY_MARKUP,
        )
    )

    op.create_table(
        "clasica_auto_delete_overrides",
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("productos_erp.item_id"), primary_key=True),
        sa.Column("stock_days", sa.Integer(), nullable=True),
        sa.Column("paused_days", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(20), nullable=True),
        sa.Column("safety_markup", sa.Numeric(10, 2), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.CheckConstraint(f"action IS NULL OR {_ACTION_CHECK}", name="ck_clasica_auto_delete_overrides_action"),
    )

    op.create_table(
        "clasica_price_deletions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("productos_erp.item_id"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("deleted_by", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.Column("precio_lista_ml", sa.Float(), nullable=True),
        sa.Column("precio_3_cuotas", sa.Numeric(15, 2), nullable=True),
        sa.Column("precio_6_cuotas", sa.Numeric(15, 2), nullable=True),
        sa.Column("precio_9_cuotas", sa.Numeric(15, 2), nullable=True),
        sa.Column("precio_12_cuotas", sa.Numeric(15, 2), nullable=True),
        sa.Column("precio_web_transferencia", sa.Numeric(15, 2), nullable=True),
        sa.Column("markup_calculado", sa.Float(), nullable=True),
        sa.Column("kept_markup", sa.Numeric(10, 2), nullable=True),
        sa.Column("kept_markup_source", sa.String(10), nullable=True),
        sa.Column("average_sales_count", sa.Integer(), nullable=True),
        sa.Column("new_price", sa.Float(), nullable=True),
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restored_by", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
    )
    op.create_index("ix_clasica_price_deletions_item_deleted", "clasica_price_deletions", ["item_id", "deleted_at"])
    # Nullable, no default: no table rewrite; every existing row reads NULL (a normal price, no badge).
    op.add_column(
        "productos_pricing",
        sa.Column(
            "clasica_origin_deletion_id",
            sa.Integer(),
            sa.ForeignKey("clasica_price_deletions.id", name="fk_productos_pricing_clasica_origin_deletion"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_constraint("fk_productos_pricing_clasica_origin_deletion", "productos_pricing", type_="foreignkey")
    op.drop_column("productos_pricing", "clasica_origin_deletion_id")
    op.drop_index("ix_clasica_price_deletions_item_deleted", table_name="clasica_price_deletions")
    op.drop_table("clasica_price_deletions")
    op.drop_table("clasica_auto_delete_overrides")
    op.drop_table("clasica_auto_delete_settings")
