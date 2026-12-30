"""Sales that Pricing invoices in Odoo (odoo-migracion-plan, slice P4): the pedido, and the documents issued for it.

Three things that move on their own:

1. The pedido (`VentaPedido.estado`): what was sold, to whom, by whom.

       borrador <-> confirmado          both -> anulado

   Its content changes only in `borrador`. It goes back there while no document is in force (alive, and not an invoice
   wholly credited or its note) and the stock did not move.

2. Its documents (`VentaDocumento`), as many as it needs: invoices, whole or in parts, and their credit notes. Each has
   its own `clave`, saved BEFORE it is sent, because with no answer that key is the only way to find it.

       enviando -> emitido              ARCA approved it; final
           |  ^--> rechazado            nothing was issued: corrected, it is sent again with the same `clave`
           +-----> cerrado              a person found out that it was never issued, or undid it in ARCA's own page:
                                        final, and its lines are free again

   A document keeps its own copy of the receiver, the rate and the lines, so sending it again sends the same thing
   whatever changed in the customer since.

3. The stock in GBP (`VentaPedido.stock_estado`), whatever the documents do: Tienda Nube's and ML's orders are in GBP
   before anybody invoices them.

       pendiente -> enviando -> creado
           ^            |          ^
           +---------- incierto ---+    pendiente <-> no_aplica: no GBP document goes with it

   `enviando` is never sent again blindly: GBP does not recognise a repeated one. With no answer it goes to `incierto`,
   and only a look in GBP takes it out of there.

`app.services.ventas_pedidos` is the only place that changes them, and holds the rules between tables.

Open on purpose, waiting for the owner:
- Which GBP document discounts the stock (`gbp_documento`): there is no default.
- Whether a venta por fuera is invoiced in parts: the tables allow it, no screen offers it.
- The collection. It will hang from the documents.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    text,
)
from sqlalchemy.orm import deferred, relationship
from sqlalchemy.sql import func

from app.core.database import Base
from app.services.ventas_fuera_precios import MODOS

FUERA = "fuera"
CANALES = (FUERA, "ml", "tn")

BORRADOR = "borrador"
CONFIRMADO = "confirmado"
ANULADO = "anulado"
ESTADOS_PEDIDO = (BORRADOR, CONFIRMADO, ANULADO)
# How the sale's history begins when it is annulled. `cancelled_in_transit` reads the date from there.
EVENTO_ANULADA = "Anuló la venta"

FACTURA = "factura"
NOTA_CREDITO = "nota_credito"
NOTA_DEBITO = "nota_debito"  # the table takes it; nothing makes one yet
CLASES = (FACTURA, NOTA_CREDITO, NOTA_DEBITO)

ENVIANDO = "enviando"
EMITIDO = "emitido"
RECHAZADO = "rechazado"
CERRADO = "cerrado"
# From each state of a document, the ones it can go to.
TRANSICIONES_DOCUMENTO: dict[str, tuple[str, ...]] = {
    ENVIANDO: (EMITIDO, RECHAZADO, CERRADO),
    # To `emitido`: it turned out later that ARCA had it (`ventas_pedidos.registrar_emision`).
    RECHAZADO: (ENVIANDO, EMITIDO),
    EMITIDO: (),
    CERRADO: (EMITIDO,),
}
# It exists or it may exist.
VIVOS = (ENVIANDO, EMITIDO)

NO_APLICA = "no_aplica"
PENDIENTE = "pendiente"
INCIERTO = "incierto"
CREADO = "creado"
TRANSICIONES_STOCK: dict[str, tuple[str, ...]] = {
    NO_APLICA: (PENDIENTE,),
    PENDIENTE: (ENVIANDO, NO_APLICA),
    ENVIANDO: (CREADO, INCIERTO, PENDIENTE),
    INCIERTO: (CREADO, PENDIENTE),
    CREADO: (),
}

DOCUMENTOS_GBP = ("pedido", "remito", "factura")
PESOS = "ARS"
MONEDAS = (PESOS, "USD")
HOMOLOGACION = "homologation"
PRODUCCION = "production"
AMBIENTES_ARCA = (HOMOLOGACION, PRODUCCION)

# What ARCA and Odoo give with an issued document: all of it or nothing.
COMPROBANTE = (
    "odoo_move_id",
    "ambiente",
    "tipo",
    "letra",
    "numero",
    "fecha",
    "cae",
    "cae_vence",
    "neto",
    "importe_iva",
    "total",
)


def _en(columna: str, valores: tuple[str, ...]) -> str:
    return f"{columna} IN ({', '.join(repr(v) for v in valores)})"


def _todas(columnas: tuple[str, ...], condicion: str) -> str:
    return " AND ".join(f"{c} {condicion}" for c in columnas)


def _solo_si(condicion: str, columnas: tuple[str, ...]) -> str:
    """The columns are all there exactly when the condition holds. Plain SQL: the test suite also runs on SQLite."""
    return (
        f"({condicion} AND {_todas(columnas, 'IS NOT NULL')}) OR (NOT ({condicion}) AND {_todas(columnas, 'IS NULL')})"
    )


UNIQUE_REQUEST_KEY = "uq_ventas_pedidos_request_key"


class VentaPedido(Base):
    __tablename__ = "ventas_pedidos"

    id = Column(Integer, primary_key=True)
    canal = Column(String(10), nullable=False, default=FUERA, server_default=FUERA)
    # The channel's own order number: an order of ML or Tienda Nube comes in once.
    canal_pedido = Column(String(50), nullable=True)
    # The page's own key of a new sale: the same one again is the same sale, whose answer was lost.
    request_key = Column(Uuid, nullable=True)
    estado = Column(String(10), nullable=False, default=BORRADOR, server_default=BORRADOR)

    # Both are asked for a venta por fuera, by the service: an ML buyer may be neither.
    pricing_cust_id = Column(Integer, ForeignKey("odoo_clientes.pricing_cust_id", ondelete="RESTRICT"), nullable=True)
    # The seller, GBP's `tb_salesman.sm_id`, as in `ventas_fuera_operaciones`.
    sm_id = Column(Integer, nullable=True)
    moneda = Column(String(3), nullable=False, default=PESOS, server_default=PESOS)

    stock_estado = Column(String(10), nullable=False, default=PENDIENTE, server_default=PENDIENTE)
    # Written in the GBP document's Observation, to look for it.
    stock_clave = Column(Uuid, nullable=False, default=uuid.uuid4)
    gbp_documento = Column(String(10), nullable=True)
    gbp_bra_id = Column(Integer, nullable=True)
    gbp_soh_id = Column(Integer, nullable=True)
    # `*_proximo_intento_el` NULL: no worker takes it, it waits for a person.
    stock_intentos = Column(SmallInteger, nullable=False, default=0, server_default="0")
    stock_proximo_intento_el = Column(DateTime(timezone=True), nullable=True)
    stock_ultimo_error = Column(String(500), nullable=True)

    creado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # The version an open page compares with. Not the database's `now()`: that one stands still inside a transaction.
    actualizado_el = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=lambda: datetime.now(UTC)
    )

    lineas = relationship(
        "VentaPedidoLinea", cascade="all, delete-orphan", passive_deletes=True, order_by="VentaPedidoLinea.renglon"
    )
    # Never deleted with the pedido: the database refuses to delete a pedido that has any.
    documentos = relationship("VentaDocumento", order_by="VentaDocumento.id", viewonly=True)

    __table_args__ = (
        UniqueConstraint("canal", "canal_pedido", name="uq_ventas_pedidos_canal_pedido"),
        UniqueConstraint("request_key", name=UNIQUE_REQUEST_KEY),
        UniqueConstraint("stock_clave", name="uq_ventas_pedidos_stock_clave"),
        UniqueConstraint("gbp_bra_id", "gbp_soh_id", name="uq_ventas_pedidos_gbp"),
        CheckConstraint(_en("canal", CANALES), name="ck_ventas_pedidos_canal"),
        CheckConstraint(f"canal = '{FUERA}' OR canal_pedido IS NOT NULL", name="ck_ventas_pedidos_canal_pedido"),
        CheckConstraint(_en("estado", ESTADOS_PEDIDO), name="ck_ventas_pedidos_estado"),
        CheckConstraint(_en("moneda", MONEDAS), name="ck_ventas_pedidos_moneda"),
        CheckConstraint(_en("stock_estado", tuple(TRANSICIONES_STOCK)), name="ck_ventas_pedidos_stock_estado"),
        CheckConstraint(
            f"gbp_documento IS NULL OR {_en('gbp_documento', DOCUMENTOS_GBP)}", name="ck_ventas_pedidos_gbp_documento"
        ),
        CheckConstraint(
            f"stock_estado IN ('{NO_APLICA}', '{PENDIENTE}') OR gbp_documento IS NOT NULL",
            name="ck_ventas_pedidos_gbp_elegido",
        ),
        CheckConstraint(
            _solo_si(f"stock_estado = '{CREADO}'", ("gbp_bra_id", "gbp_soh_id")), name="ck_ventas_pedidos_gbp_creado"
        ),
        Index("ix_ventas_pedidos_pricing_cust_id", "pricing_cust_id"),
        Index("ix_ventas_pedidos_creado_por", "creado_por_usuario_id"),
        Index("ix_ventas_pedidos_estado", "estado"),
        Index(
            "ix_ventas_pedidos_stock_proximo_intento",
            "stock_proximo_intento_el",
            postgresql_where=text("stock_proximo_intento_el IS NOT NULL"),
        ),
    )


class _Renglon:
    """What a line of a pedido and a line of a document share."""

    renglon = Column(SmallInteger, nullable=False)
    # Pricing's product key. No foreign key: the products table is a mirror of GBP's, and goes away with it.
    item_id = Column(Integer, nullable=False)
    descripcion = Column(String(500), nullable=False)
    cantidad = Column(Numeric(18, 2), nullable=False)
    # Per unit, without VAT, in the pedido's currency. Ten decimals: a price with VAT included rounded to cents does not
    # give back what was typed or paid (`services/ventas_fuera_precios`). Odoo keeps the whole unit price.
    precio_neto = Column(Numeric(22, 10), nullable=False)
    iva = Column(Numeric(4, 2), nullable=False)
    # Of a shipping given for free: what it was worth, as `precio_neto`, which is 0. The sums never read it.
    waived_price = Column(Numeric(22, 10), nullable=True)


def _checks_renglon(tabla: str) -> tuple[CheckConstraint, ...]:
    return (
        CheckConstraint("cantidad > 0", name=f"ck_{tabla}_cantidad"),
        CheckConstraint("precio_neto >= 0", name=f"ck_{tabla}_precio"),
        # ARCA's rates. No 0 %: exempt, untaxed and zero are different, and the invoice does not guess.
        CheckConstraint("iva IN (2.5, 5, 10.5, 21, 27)", name=f"ck_{tabla}_iva"),
    )


class VentaPedidoLinea(_Renglon, Base):
    __tablename__ = "ventas_pedido_lineas"

    id = Column(Integer, primary_key=True)
    pedido_id = Column(Integer, ForeignKey("ventas_pedidos.id", ondelete="CASCADE"), nullable=False)
    # What the operator typed, which `precio_neto` comes from. NULL: the price came with the channel's order.
    price_mode = Column(String(16), nullable=True)
    price_entered = Column(Numeric(18, 6), nullable=True)
    # The price of the whole order leaves it as it is.
    price_fixed = Column(Boolean, nullable=False, default=False, server_default=false())
    # Costo D in pesos per unit, and the dollar rate it was read with, when the price was typed: a later change of the
    # cost does not move the price. NULL: it had no cost, or its cost is in pesos. The metrics never read them: their
    # cost is always costo SI.
    unit_cost = Column(Numeric(18, 6), nullable=True)
    unit_cost_rate = Column(Numeric(18, 6), nullable=True)
    # The shipment that this line charges (`services/sale_shipping_charge`). NULL: it is a product.
    shipment_id = Column(Integer, ForeignKey("etiquetas_envio.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        UniqueConstraint("pedido_id", "renglon", name="uq_ventas_pedido_lineas_renglon"),
        CheckConstraint(f"price_mode IS NULL OR {_en('price_mode', MODOS)}", name="ck_ventas_pedido_lineas_price_mode"),
        CheckConstraint("(price_mode IS NULL) = (price_entered IS NULL)", name="ck_ventas_pedido_lineas_price_entered"),
        *_checks_renglon("ventas_pedido_lineas"),
        Index("ix_ventas_pedido_lineas_item_id", "item_id"),
        Index("ix_ventas_pedido_lineas_shipment_id", "shipment_id"),
    )


class VentaDocumento(Base):
    __tablename__ = "ventas_documentos"

    id = Column(Integer, primary_key=True)
    pedido_id = Column(Integer, ForeignKey("ventas_pedidos.id", ondelete="RESTRICT"), nullable=False)
    clase = Column(String(12), nullable=False)
    # The invoice that a note credits or debits, of the same pedido.
    origen_id = Column(Integer, nullable=True)
    # Odoo's `pricing_clave`.
    clave = Column(Uuid, nullable=False, default=uuid.uuid4)
    estado = Column(String(10), nullable=False, default=ENVIANDO, server_default=ENVIANDO)

    receptor_cust_id = Column(Integer, nullable=False)
    receptor_documento_tipo = Column(String(4), nullable=False)
    receptor_documento = Column(String(20), nullable=False)
    receptor_condicion_iva = Column(String(30), nullable=False)
    moneda = Column(String(3), nullable=False)
    # Pesos per unit of `moneda`: 1 for ARS.
    cotizacion = Column(Numeric(18, 6), nullable=False)

    # Why a credit note was made.
    credit_reason = Column(String(200), nullable=True)

    # As ARCA approved it (`services/odoo/facturas.Comprobante`).
    odoo_move_id = Column(Integer, nullable=True)
    # Which ARCA gave the CAE. One of homologation is a test: it is never a sale.
    ambiente = Column(String(12), nullable=True)
    tipo = Column(String(3), nullable=True)  # ARCA's code: 1 invoice A, 6 invoice B, 3 and 8 their credit notes
    letra = Column(String(1), nullable=True)
    numero = Column(String(20), nullable=True)  # 00001-00000002
    fecha = Column(Date, nullable=True)
    cae = Column(String(14), nullable=True)
    cae_vence = Column(Date, nullable=True)
    neto = Column(Numeric(18, 2), nullable=True)
    importe_iva = Column(Numeric(18, 2), nullable=True)
    total = Column(Numeric(18, 2), nullable=True)
    # These two may be missing in an issued one: they come after, or it was entered by hand.
    qr = Column(Text, nullable=True)
    # Kept as it was printed: Odoo would print an old one with the customer's data of today.
    pdf = deferred(Column(LargeBinary, nullable=True))

    intentos = Column(SmallInteger, nullable=False, default=0, server_default="0")
    proximo_intento_el = Column(DateTime(timezone=True), nullable=True)
    ultimo_error = Column(String(500), nullable=True)
    # What a person found and did, when the answer never came.
    resuelto_nota = Column(String(500), nullable=True)
    resuelto_por_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)

    creado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    lineas = relationship(
        "VentaDocumentoLinea",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="VentaDocumentoLinea.renglon",
    )

    __table_args__ = (
        UniqueConstraint("clave", name="uq_ventas_documentos_clave"),
        UniqueConstraint("odoo_move_id", name="uq_ventas_documentos_odoo_move"),
        UniqueConstraint("ambiente", "tipo", "numero", name="uq_ventas_documentos_numero"),
        UniqueConstraint("id", "pedido_id", name="uq_ventas_documentos_id_pedido"),
        ForeignKeyConstraint(
            ["origen_id", "pedido_id"],
            ["ventas_documentos.id", "ventas_documentos.pedido_id"],
            name="fk_ventas_documentos_origen",
            ondelete="RESTRICT",
        ),
        CheckConstraint(_en("clase", CLASES), name="ck_ventas_documentos_clase"),
        CheckConstraint(_solo_si(f"clase <> '{FACTURA}'", ("origen_id",)), name="ck_ventas_documentos_origen"),
        CheckConstraint(_en("estado", tuple(TRANSICIONES_DOCUMENTO)), name="ck_ventas_documentos_estado"),
        CheckConstraint(_en("moneda", MONEDAS), name="ck_ventas_documentos_moneda"),
        CheckConstraint(
            f"cotizacion > 0 AND (moneda <> '{PESOS}' OR cotizacion = 1)", name="ck_ventas_documentos_cotizacion"
        ),
        CheckConstraint(_solo_si(f"estado = '{EMITIDO}'", COMPROBANTE), name="ck_ventas_documentos_emitido"),
        CheckConstraint(f"ambiente IS NULL OR {_en('ambiente', AMBIENTES_ARCA)}", name="ck_ventas_documentos_ambiente"),
        CheckConstraint(
            f"estado <> '{CERRADO}' OR resuelto_nota IS NOT NULL", name="ck_ventas_documentos_cerrado_con_nota"
        ),
        Index("ix_ventas_documentos_pedido_id", "pedido_id"),
        Index("ix_ventas_documentos_origen_id", "origen_id"),
        Index("ix_ventas_documentos_receptor_cust_id", "receptor_cust_id"),
        Index("ix_ventas_documentos_creado_por", "creado_por_usuario_id"),
        Index("ix_ventas_documentos_resuelto_por", "resuelto_por_usuario_id"),
        Index(
            "ix_ventas_documentos_proximo_intento",
            "proximo_intento_el",
            postgresql_where=text("proximo_intento_el IS NOT NULL"),
        ),
    )


class VentaDocumentoLinea(_Renglon, Base):
    __tablename__ = "ventas_documento_lineas"

    id = Column(Integer, primary_key=True)
    documento_id = Column(Integer, ForeignKey("ventas_documentos.id", ondelete="CASCADE"), nullable=False)
    # The pedido's line that this quantity is of. A refused or closed document outlives it: the pedido was corrected.
    pedido_linea_id = Column(Integer, ForeignKey("ventas_pedido_lineas.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        UniqueConstraint("documento_id", "renglon", name="uq_ventas_documento_lineas_renglon"),
        UniqueConstraint("documento_id", "pedido_linea_id", name="uq_ventas_documento_lineas_pedido_linea"),
        *_checks_renglon("ventas_documento_lineas"),
        Index("ix_ventas_documento_lineas_pedido_linea_id", "pedido_linea_id"),
        Index("ix_ventas_documento_lineas_item_id", "item_id"),
    )
