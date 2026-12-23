"""ventas_fuera_pedidos: a venta por fuera entered in Pricing, to be invoiced in Odoo and discounted from GBP's stock

Revision ID: 20270189_ventas_fuera_pedidos
Revises: 20270188_odoo_productos
Create Date: 2026-12-23

odoo-migracion-plan, slice P4. Two new tables, nothing existing is touched and nothing uses them yet:
- `ventas_fuera_pedidos`: one row per pedido, with its state, the key both systems get (`clave`), the invoice Odoo
  issued and the GBP document. The checks keep a state from existing without its data.
- `ventas_fuera_pedido_lineas`: its lines.

Which GBP document it is, and the collection, are not decided: `gbp_documento` accepts both and has no default, and
there is nothing about payments.

The downgrade drops both tables, with whatever they hold.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270189_ventas_fuera_pedidos"
down_revision: Union[str, None] = "20270188_odoo_productos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PEDIDOS = "ventas_fuera_pedidos"
LINEAS = "ventas_fuera_pedido_lineas"


def upgrade() -> None:
    op.create_table(
        PEDIDOS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("clave", sa.Uuid(), nullable=False),
        sa.Column("estado", sa.String(15), nullable=False, server_default="borrador"),
        sa.Column(
            "pricing_cust_id",
            sa.Integer(),
            sa.ForeignKey("odoo_clientes.pricing_cust_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("sm_id", sa.Integer(), nullable=True),
        sa.Column("moneda", sa.String(3), nullable=False, server_default="ARS"),
        sa.Column("cotizacion", sa.Numeric(18, 6), nullable=True),
        sa.Column("receptor_documento_tipo", sa.String(4), nullable=True),
        sa.Column("receptor_documento", sa.String(20), nullable=True),
        sa.Column("receptor_condicion_iva", sa.String(30), nullable=True),
        sa.Column("odoo_move_id", sa.Integer(), nullable=True),
        sa.Column("factura_ambiente", sa.String(12), nullable=True),
        sa.Column("factura_tipo", sa.String(3), nullable=True),
        sa.Column("factura_letra", sa.String(1), nullable=True),
        sa.Column("factura_numero", sa.String(20), nullable=True),
        sa.Column("factura_fecha", sa.Date(), nullable=True),
        sa.Column("cae", sa.String(14), nullable=True),
        sa.Column("cae_vence", sa.Date(), nullable=True),
        sa.Column("gbp_documento", sa.String(10), nullable=True),
        sa.Column("gbp_bra_id", sa.Integer(), nullable=True),
        sa.Column("gbp_soh_id", sa.Integer(), nullable=True),
        sa.Column("intentos", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("proximo_intento_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_error", sa.String(500), nullable=True),
        sa.Column(
            "creado_por_usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("creado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("clave", name="uq_ventas_fuera_pedidos_clave"),
        sa.UniqueConstraint("odoo_move_id", name="uq_ventas_fuera_pedidos_odoo_move"),
        sa.UniqueConstraint(
            "factura_ambiente", "factura_tipo", "factura_numero", name="uq_ventas_fuera_pedidos_factura"
        ),
        sa.UniqueConstraint("gbp_bra_id", "gbp_soh_id", name="uq_ventas_fuera_pedidos_gbp"),
        sa.CheckConstraint(
            "estado IN ('borrador', 'odoo_enviando', 'error', 'facturado', 'gbp_enviando', 'gbp_incierto', "
            "'gbp_creado')",
            name="ck_ventas_fuera_pedidos_estado",
        ),
        sa.CheckConstraint(
            "cotizacion IS NULL OR (cotizacion > 0 AND (moneda <> 'ARS' OR cotizacion = 1))",
            name="ck_ventas_fuera_pedidos_cotizacion",
        ),
        sa.CheckConstraint(
            "estado IN ('borrador', 'error') OR (sm_id IS NOT NULL AND cotizacion IS NOT NULL "
            "AND receptor_documento_tipo IS NOT NULL AND receptor_documento IS NOT NULL "
            "AND receptor_condicion_iva IS NOT NULL)",
            name="ck_ventas_fuera_pedidos_enviado_completo",
        ),
        sa.CheckConstraint(
            "num_nonnulls(odoo_move_id, factura_ambiente, factura_tipo, factura_letra, factura_numero, factura_fecha, "
            "cae, cae_vence) = CASE WHEN estado IN ('borrador', 'odoo_enviando', 'error') THEN 0 ELSE 8 END",
            name="ck_ventas_fuera_pedidos_factura",
        ),
        sa.CheckConstraint(
            "factura_ambiente IS NULL OR factura_ambiente IN ('homologation', 'production')",
            name="ck_ventas_fuera_pedidos_factura_ambiente",
        ),
        sa.CheckConstraint(
            "gbp_documento IS NULL OR gbp_documento IN ('remito', 'factura')",
            name="ck_ventas_fuera_pedidos_gbp_documento",
        ),
        sa.CheckConstraint(
            "estado NOT IN ('gbp_enviando', 'gbp_incierto', 'gbp_creado') OR gbp_documento IS NOT NULL",
            name="ck_ventas_fuera_pedidos_gbp_elegido",
        ),
        sa.CheckConstraint(
            "num_nonnulls(gbp_bra_id, gbp_soh_id) = CASE WHEN estado = 'gbp_creado' THEN 2 ELSE 0 END",
            name="ck_ventas_fuera_pedidos_gbp_creado",
        ),
    )
    op.create_index("ix_ventas_fuera_pedidos_pricing_cust_id", PEDIDOS, ["pricing_cust_id"])
    op.create_index("ix_ventas_fuera_pedidos_creado_por", PEDIDOS, ["creado_por_usuario_id"])
    op.create_index("ix_ventas_fuera_pedidos_estado", PEDIDOS, ["estado"])
    op.create_index(
        "ix_ventas_fuera_pedidos_proximo_intento",
        PEDIDOS,
        ["proximo_intento_el"],
        postgresql_where=sa.text("proximo_intento_el IS NOT NULL"),
    )
    op.create_table(
        LINEAS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pedido_id", sa.Integer(), sa.ForeignKey(f"{PEDIDOS}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("renglon", sa.SmallInteger(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("descripcion", sa.String(500), nullable=False),
        sa.Column("cantidad", sa.Numeric(18, 2), nullable=False),
        sa.Column("precio_neto", sa.Numeric(18, 2), nullable=False),
        sa.Column("iva", sa.Numeric(4, 2), nullable=False),
        # Its index also serves the foreign key.
        sa.UniqueConstraint("pedido_id", "renglon", name="uq_ventas_fuera_pedido_lineas_renglon"),
        sa.CheckConstraint("cantidad > 0", name="ck_ventas_fuera_pedido_lineas_cantidad"),
        sa.CheckConstraint("precio_neto >= 0", name="ck_ventas_fuera_pedido_lineas_precio"),
        sa.CheckConstraint("iva IN (2.5, 5, 10.5, 21, 27)", name="ck_ventas_fuera_pedido_lineas_iva"),
    )
    op.create_index("ix_ventas_fuera_pedido_lineas_item_id", LINEAS, ["item_id"])


def downgrade() -> None:
    op.drop_table(LINEAS)
    op.drop_table(PEDIDOS)
