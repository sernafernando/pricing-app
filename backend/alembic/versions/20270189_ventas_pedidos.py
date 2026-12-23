"""ventas_pedidos: sales that Pricing invoices in Odoo, and the documents issued for them

Revision ID: 20270189_ventas_pedidos
Revises: 20270188_odoo_productos
Create Date: 2026-12-23

odoo-migracion-plan, slice P4. Four new tables, nothing existing is touched and nothing uses them yet:
- `ventas_pedidos` and `ventas_pedido_lineas`: what was sold, by which channel, and its stock step in GBP.
- `ventas_documentos` and `ventas_documento_lineas`: one row per invoice or note, each with its own key and state, the
  receiver and rate it was sent with, what ARCA gave, and how much of each line it has.

The checks keep a state from existing without its data. Which GBP document discounts the stock, whether a sale is
invoiced in parts, and the collection are the owner's open decisions: none of them has a default here.

The downgrade drops the four tables, with whatever they hold.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270189_ventas_pedidos"
down_revision: Union[str, None] = "20270188_odoo_productos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PEDIDOS = "ventas_pedidos"
PEDIDO_LINEAS = "ventas_pedido_lineas"
DOCUMENTOS = "ventas_documentos"
DOCUMENTO_LINEAS = "ventas_documento_lineas"


def _renglon(tabla: str) -> list:
    """What both tables of lines share."""
    return [
        sa.Column("renglon", sa.SmallInteger(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("descripcion", sa.String(500), nullable=False),
        sa.Column("cantidad", sa.Numeric(18, 2), nullable=False),
        sa.Column("precio_neto", sa.Numeric(18, 6), nullable=False),
        sa.Column("iva", sa.Numeric(4, 2), nullable=False),
        sa.CheckConstraint("cantidad > 0", name=f"ck_{tabla}_cantidad"),
        sa.CheckConstraint("precio_neto >= 0", name=f"ck_{tabla}_precio"),
        sa.CheckConstraint("iva IN (2.5, 5, 10.5, 21, 27)", name=f"ck_{tabla}_iva"),
    ]


def _usuario(columna: str) -> sa.Column:
    return sa.Column(columna, sa.Integer(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)


def _fechas() -> list:
    return [
        sa.Column("creado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actualizado_el", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    op.create_table(
        PEDIDOS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("canal", sa.String(10), nullable=False, server_default="fuera"),
        sa.Column("canal_pedido", sa.String(50), nullable=True),
        sa.Column("estado", sa.String(10), nullable=False, server_default="borrador"),
        sa.Column(
            "pricing_cust_id",
            sa.Integer(),
            sa.ForeignKey("odoo_clientes.pricing_cust_id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("sm_id", sa.Integer(), nullable=True),
        sa.Column("moneda", sa.String(3), nullable=False, server_default="ARS"),
        sa.Column("stock_estado", sa.String(10), nullable=False, server_default="pendiente"),
        sa.Column("stock_clave", sa.Uuid(), nullable=False),
        sa.Column("gbp_documento", sa.String(10), nullable=True),
        sa.Column("gbp_bra_id", sa.Integer(), nullable=True),
        sa.Column("gbp_soh_id", sa.Integer(), nullable=True),
        sa.Column("stock_intentos", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("stock_proximo_intento_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stock_ultimo_error", sa.String(500), nullable=True),
        _usuario("creado_por_usuario_id"),
        *_fechas(),
        sa.UniqueConstraint("canal", "canal_pedido", name="uq_ventas_pedidos_canal_pedido"),
        sa.UniqueConstraint("stock_clave", name="uq_ventas_pedidos_stock_clave"),
        sa.UniqueConstraint("gbp_bra_id", "gbp_soh_id", name="uq_ventas_pedidos_gbp"),
        sa.CheckConstraint("canal IN ('fuera', 'ml', 'tn')", name="ck_ventas_pedidos_canal"),
        sa.CheckConstraint("canal = 'fuera' OR canal_pedido IS NOT NULL", name="ck_ventas_pedidos_canal_pedido"),
        sa.CheckConstraint("estado IN ('borrador', 'confirmado', 'anulado')", name="ck_ventas_pedidos_estado"),
        sa.CheckConstraint("moneda IN ('ARS', 'USD')", name="ck_ventas_pedidos_moneda"),
        sa.CheckConstraint(
            "stock_estado IN ('no_aplica', 'pendiente', 'enviando', 'incierto', 'creado')",
            name="ck_ventas_pedidos_stock_estado",
        ),
        sa.CheckConstraint(
            "gbp_documento IS NULL OR gbp_documento IN ('pedido', 'remito', 'factura')",
            name="ck_ventas_pedidos_gbp_documento",
        ),
        sa.CheckConstraint(
            "stock_estado IN ('no_aplica', 'pendiente') OR gbp_documento IS NOT NULL",
            name="ck_ventas_pedidos_gbp_elegido",
        ),
        sa.CheckConstraint(
            "(stock_estado = 'creado' AND gbp_bra_id IS NOT NULL AND gbp_soh_id IS NOT NULL) "
            "OR (NOT (stock_estado = 'creado') AND gbp_bra_id IS NULL AND gbp_soh_id IS NULL)",
            name="ck_ventas_pedidos_gbp_creado",
        ),
    )
    op.create_index("ix_ventas_pedidos_pricing_cust_id", PEDIDOS, ["pricing_cust_id"])
    op.create_index("ix_ventas_pedidos_creado_por", PEDIDOS, ["creado_por_usuario_id"])
    op.create_index("ix_ventas_pedidos_estado", PEDIDOS, ["estado"])
    op.create_index(
        "ix_ventas_pedidos_stock_proximo_intento",
        PEDIDOS,
        ["stock_proximo_intento_el"],
        postgresql_where=sa.text("stock_proximo_intento_el IS NOT NULL"),
    )

    op.create_table(
        PEDIDO_LINEAS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pedido_id", sa.Integer(), sa.ForeignKey(f"{PEDIDOS}.id", ondelete="CASCADE"), nullable=False),
        *_renglon(PEDIDO_LINEAS),
        # Its index also serves the foreign key.
        sa.UniqueConstraint("pedido_id", "renglon", name="uq_ventas_pedido_lineas_renglon"),
    )
    op.create_index("ix_ventas_pedido_lineas_item_id", PEDIDO_LINEAS, ["item_id"])

    op.create_table(
        DOCUMENTOS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pedido_id", sa.Integer(), sa.ForeignKey(f"{PEDIDOS}.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("clase", sa.String(12), nullable=False),
        sa.Column("origen_id", sa.Integer(), nullable=True),
        sa.Column("clave", sa.Uuid(), nullable=False),
        sa.Column("estado", sa.String(10), nullable=False, server_default="enviando"),
        sa.Column("receptor_cust_id", sa.Integer(), nullable=False),
        sa.Column("receptor_documento_tipo", sa.String(4), nullable=False),
        sa.Column("receptor_documento", sa.String(20), nullable=False),
        sa.Column("receptor_condicion_iva", sa.String(30), nullable=False),
        sa.Column("moneda", sa.String(3), nullable=False),
        sa.Column("cotizacion", sa.Numeric(18, 6), nullable=False),
        sa.Column("odoo_move_id", sa.Integer(), nullable=True),
        sa.Column("ambiente", sa.String(12), nullable=True),
        sa.Column("tipo", sa.String(3), nullable=True),
        sa.Column("letra", sa.String(1), nullable=True),
        sa.Column("numero", sa.String(20), nullable=True),
        sa.Column("fecha", sa.Date(), nullable=True),
        sa.Column("cae", sa.String(14), nullable=True),
        sa.Column("cae_vence", sa.Date(), nullable=True),
        sa.Column("neto", sa.Numeric(18, 2), nullable=True),
        sa.Column("importe_iva", sa.Numeric(18, 2), nullable=True),
        sa.Column("total", sa.Numeric(18, 2), nullable=True),
        sa.Column("qr", sa.Text(), nullable=True),
        sa.Column("pdf", sa.LargeBinary(), nullable=True),
        sa.Column("intentos", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("proximo_intento_el", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_error", sa.String(500), nullable=True),
        sa.Column("resuelto_nota", sa.String(500), nullable=True),
        _usuario("resuelto_por_usuario_id"),
        _usuario("creado_por_usuario_id"),
        *_fechas(),
        sa.UniqueConstraint("clave", name="uq_ventas_documentos_clave"),
        sa.UniqueConstraint("odoo_move_id", name="uq_ventas_documentos_odoo_move"),
        sa.UniqueConstraint("ambiente", "tipo", "numero", name="uq_ventas_documentos_numero"),
        # For the foreign key below: a note credits an invoice of its own pedido.
        sa.UniqueConstraint("id", "pedido_id", name="uq_ventas_documentos_id_pedido"),
        sa.ForeignKeyConstraint(
            ["origen_id", "pedido_id"],
            [f"{DOCUMENTOS}.id", f"{DOCUMENTOS}.pedido_id"],
            name="fk_ventas_documentos_origen",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("clase IN ('factura', 'nota_credito', 'nota_debito')", name="ck_ventas_documentos_clase"),
        sa.CheckConstraint(
            "(clase <> 'factura' AND origen_id IS NOT NULL) OR (NOT (clase <> 'factura') AND origen_id IS NULL)",
            name="ck_ventas_documentos_origen",
        ),
        sa.CheckConstraint(
            "estado IN ('enviando', 'rechazado', 'emitido', 'cerrado')", name="ck_ventas_documentos_estado"
        ),
        sa.CheckConstraint("moneda IN ('ARS', 'USD')", name="ck_ventas_documentos_moneda"),
        sa.CheckConstraint(
            "cotizacion > 0 AND (moneda <> 'ARS' OR cotizacion = 1)", name="ck_ventas_documentos_cotizacion"
        ),
        sa.CheckConstraint(
            "(estado = 'emitido' AND odoo_move_id IS NOT NULL AND ambiente IS NOT NULL AND tipo IS NOT NULL "
            "AND letra IS NOT NULL AND numero IS NOT NULL AND fecha IS NOT NULL AND cae IS NOT NULL "
            "AND cae_vence IS NOT NULL AND neto IS NOT NULL AND importe_iva IS NOT NULL AND total IS NOT NULL) "
            "OR (NOT (estado = 'emitido') AND odoo_move_id IS NULL AND ambiente IS NULL AND tipo IS NULL "
            "AND letra IS NULL AND numero IS NULL AND fecha IS NULL AND cae IS NULL "
            "AND cae_vence IS NULL AND neto IS NULL AND importe_iva IS NULL AND total IS NULL)",
            name="ck_ventas_documentos_emitido",
        ),
        sa.CheckConstraint(
            "ambiente IS NULL OR ambiente IN ('homologation', 'production')", name="ck_ventas_documentos_ambiente"
        ),
        sa.CheckConstraint(
            "estado <> 'cerrado' OR resuelto_nota IS NOT NULL", name="ck_ventas_documentos_cerrado_con_nota"
        ),
    )
    op.create_index("ix_ventas_documentos_pedido_id", DOCUMENTOS, ["pedido_id"])
    op.create_index("ix_ventas_documentos_origen_id", DOCUMENTOS, ["origen_id"])
    op.create_index("ix_ventas_documentos_receptor_cust_id", DOCUMENTOS, ["receptor_cust_id"])
    op.create_index("ix_ventas_documentos_creado_por", DOCUMENTOS, ["creado_por_usuario_id"])
    op.create_index("ix_ventas_documentos_resuelto_por", DOCUMENTOS, ["resuelto_por_usuario_id"])
    op.create_index(
        "ix_ventas_documentos_proximo_intento",
        DOCUMENTOS,
        ["proximo_intento_el"],
        postgresql_where=sa.text("proximo_intento_el IS NOT NULL"),
    )

    op.create_table(
        DOCUMENTO_LINEAS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("documento_id", sa.Integer(), sa.ForeignKey(f"{DOCUMENTOS}.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "pedido_linea_id", sa.Integer(), sa.ForeignKey(f"{PEDIDO_LINEAS}.id", ondelete="SET NULL"), nullable=True
        ),
        *_renglon(DOCUMENTO_LINEAS),
        sa.UniqueConstraint("documento_id", "renglon", name="uq_ventas_documento_lineas_renglon"),
        sa.UniqueConstraint("documento_id", "pedido_linea_id", name="uq_ventas_documento_lineas_pedido_linea"),
    )
    op.create_index("ix_ventas_documento_lineas_pedido_linea_id", DOCUMENTO_LINEAS, ["pedido_linea_id"])
    op.create_index("ix_ventas_documento_lineas_item_id", DOCUMENTO_LINEAS, ["item_id"])


def downgrade() -> None:
    op.drop_table(DOCUMENTO_LINEAS)
    op.drop_table(DOCUMENTOS)
    op.drop_table(PEDIDO_LINEAS)
    op.drop_table(PEDIDOS)
