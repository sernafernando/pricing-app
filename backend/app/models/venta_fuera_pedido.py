"""A venta por fuera entered in Pricing (odoo-migracion-plan, slice P4): invoiced in Odoo, then its stock discounted by
a document in GBP.

    borrador -> odoo_enviando -> facturado -> gbp_enviando -> gbp_creado
                      |              ^             |
                    error            +--- gbp_incierto

Each `*_enviando` is committed BEFORE its external call, which cannot be undone, so a crash is always visible:
- `odoo_enviando`: the invoice may exist. Always safe to send again: `clave` never issues two.
- `error`: it was refused, nothing was issued. A person corrects it and sends it with the same `clave`.
- `gbp_enviando`: the GBP document may exist. NEVER sent again blindly: with no answer it goes to `gbp_incierto`, and
  only a look in GBP takes it to `gbp_creado` or back to `facturado` (surely not created: send again).

The content is frozen from `odoo_enviando` on, the receiver's fiscal data and the exchange rate included: the invoice
sent again has to be the same one, whatever changed in the customer since. After the CAE, a correction is a credit
note and a new pedido.

`app.services.ventas_fuera_pedidos` is the only place that changes `estado`.

Open on purpose, both waiting for the owner:
- Which GBP document discounts the stock (`gbp_documento`): either is accepted, none is assumed, and without one the
  pedido stays `facturado`.
- The collection: nothing here says how or whether it was paid.
"""

import uuid

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base

BORRADOR = "borrador"
ODOO_ENVIANDO = "odoo_enviando"
ERROR = "error"
FACTURADO = "facturado"
GBP_ENVIANDO = "gbp_enviando"
GBP_INCIERTO = "gbp_incierto"
GBP_CREADO = "gbp_creado"

# From each state, the ones it can go to.
TRANSICIONES: dict[str, tuple[str, ...]] = {
    BORRADOR: (ODOO_ENVIANDO,),
    ODOO_ENVIANDO: (FACTURADO, ERROR),
    ERROR: (BORRADOR, ODOO_ENVIANDO),
    FACTURADO: (GBP_ENVIANDO,),
    GBP_ENVIANDO: (GBP_CREADO, GBP_INCIERTO, FACTURADO),
    GBP_INCIERTO: (GBP_CREADO, FACTURADO),
    GBP_CREADO: (),
}
EDITABLES = (BORRADOR, ERROR)

DOCUMENTOS_GBP = ("remito", "factura")
PESOS = "ARS"
AMBIENTES_ARCA = ("homologation", "production")


def _lista(valores: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in valores)


class VentaFueraPedido(Base):
    __tablename__ = "ventas_fuera_pedidos"

    id = Column(Integer, primary_key=True)
    # The key both systems get: Odoo's `pricing_clave` and the GBP document's Observation.
    clave = Column(Uuid, nullable=False, default=uuid.uuid4)
    estado = Column(String(15), nullable=False, default=BORRADOR, server_default=BORRADOR)

    pricing_cust_id = Column(Integer, ForeignKey("odoo_clientes.pricing_cust_id", ondelete="RESTRICT"), nullable=False)
    # The seller, GBP's `tb_salesman.sm_id`, as in `ventas_fuera_operaciones`.
    sm_id = Column(Integer, nullable=True)
    moneda = Column(String(3), nullable=False, default=PESOS, server_default=PESOS)
    # Pesos per unit of `moneda`: 1 for ARS. Set when it is sent, as the receiver's data below.
    cotizacion = Column(Numeric(18, 6), nullable=True)
    receptor_documento_tipo = Column(String(4), nullable=True)
    receptor_documento = Column(String(20), nullable=True)
    receptor_condicion_iva = Column(String(30), nullable=True)

    # The invoice, as ARCA approved it (`services/odoo/facturas.Comprobante`).
    odoo_move_id = Column(Integer, nullable=True)
    # Which ARCA gave the CAE. One of homologation is a test: it is never a sale.
    factura_ambiente = Column(String(12), nullable=True)
    factura_tipo = Column(String(3), nullable=True)  # ARCA's code: 1 invoice A, 6 invoice B
    factura_letra = Column(String(1), nullable=True)
    factura_numero = Column(String(20), nullable=True)  # 00001-00000002
    factura_fecha = Column(Date, nullable=True)
    cae = Column(String(14), nullable=True)
    cae_vence = Column(Date, nullable=True)

    gbp_documento = Column(String(10), nullable=True)
    gbp_bra_id = Column(Integer, nullable=True)
    gbp_soh_id = Column(Integer, nullable=True)

    # The step in course. `proximo_intento_el` NULL: no worker takes it, it waits for a person.
    intentos = Column(SmallInteger, nullable=False, default=0, server_default="0")
    proximo_intento_el = Column(DateTime(timezone=True), nullable=True)
    ultimo_error = Column(String(500), nullable=True)

    creado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    lineas = relationship(
        "VentaFueraPedidoLinea",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="VentaFueraPedidoLinea.renglon",
    )

    __table_args__ = (
        UniqueConstraint("clave", name="uq_ventas_fuera_pedidos_clave"),
        UniqueConstraint("odoo_move_id", name="uq_ventas_fuera_pedidos_odoo_move"),
        UniqueConstraint("factura_ambiente", "factura_tipo", "factura_numero", name="uq_ventas_fuera_pedidos_factura"),
        UniqueConstraint("gbp_bra_id", "gbp_soh_id", name="uq_ventas_fuera_pedidos_gbp"),
        CheckConstraint(f"estado IN ({_lista(tuple(TRANSICIONES))})", name="ck_ventas_fuera_pedidos_estado"),
        CheckConstraint(
            f"cotizacion IS NULL OR (cotizacion > 0 AND (moneda <> '{PESOS}' OR cotizacion = 1))",
            name="ck_ventas_fuera_pedidos_cotizacion",
        ),
        CheckConstraint(
            f"estado IN ({_lista(EDITABLES)}) OR (sm_id IS NOT NULL AND cotizacion IS NOT NULL "
            "AND receptor_documento_tipo IS NOT NULL AND receptor_documento IS NOT NULL "
            "AND receptor_condicion_iva IS NOT NULL)",
            name="ck_ventas_fuera_pedidos_enviado_completo",
        ),
        # The invoice's data is there, whole, exactly when it was issued.
        CheckConstraint(
            "num_nonnulls(odoo_move_id, factura_ambiente, factura_tipo, factura_letra, factura_numero, factura_fecha, "
            f"cae, cae_vence) = CASE WHEN estado IN ({_lista((BORRADOR, ODOO_ENVIANDO, ERROR))}) THEN 0 ELSE 8 END",
            name="ck_ventas_fuera_pedidos_factura",
        ),
        CheckConstraint(
            f"factura_ambiente IS NULL OR factura_ambiente IN ({_lista(AMBIENTES_ARCA)})",
            name="ck_ventas_fuera_pedidos_factura_ambiente",
        ),
        CheckConstraint(
            f"gbp_documento IS NULL OR gbp_documento IN ({_lista(DOCUMENTOS_GBP)})",
            name="ck_ventas_fuera_pedidos_gbp_documento",
        ),
        CheckConstraint(
            f"estado NOT IN ({_lista((GBP_ENVIANDO, GBP_INCIERTO, GBP_CREADO))}) OR gbp_documento IS NOT NULL",
            name="ck_ventas_fuera_pedidos_gbp_elegido",
        ),
        CheckConstraint(
            f"num_nonnulls(gbp_bra_id, gbp_soh_id) = CASE WHEN estado = '{GBP_CREADO}' THEN 2 ELSE 0 END",
            name="ck_ventas_fuera_pedidos_gbp_creado",
        ),
        Index("ix_ventas_fuera_pedidos_pricing_cust_id", "pricing_cust_id"),
        Index("ix_ventas_fuera_pedidos_creado_por", "creado_por_usuario_id"),
        Index("ix_ventas_fuera_pedidos_estado", "estado"),
        Index(
            "ix_ventas_fuera_pedidos_proximo_intento",
            "proximo_intento_el",
            postgresql_where=text("proximo_intento_el IS NOT NULL"),
        ),
    )


class VentaFueraPedidoLinea(Base):
    __tablename__ = "ventas_fuera_pedido_lineas"

    id = Column(Integer, primary_key=True)
    pedido_id = Column(Integer, ForeignKey("ventas_fuera_pedidos.id", ondelete="CASCADE"), nullable=False)
    renglon = Column(SmallInteger, nullable=False)
    # Pricing's product key. No foreign key: the products table is a mirror of GBP's, and goes away with it.
    item_id = Column(Integer, nullable=False, index=True)
    descripcion = Column(String(500), nullable=False)
    cantidad = Column(Numeric(18, 2), nullable=False)
    # Per unit, without VAT, in the pedido's currency. Its cost is not kept: it is always costo SI.
    precio_neto = Column(Numeric(18, 2), nullable=False)
    iva = Column(Numeric(4, 2), nullable=False)

    __table_args__ = (
        UniqueConstraint("pedido_id", "renglon", name="uq_ventas_fuera_pedido_lineas_renglon"),
        CheckConstraint("cantidad > 0", name="ck_ventas_fuera_pedido_lineas_cantidad"),
        CheckConstraint("precio_neto >= 0", name="ck_ventas_fuera_pedido_lineas_precio"),
        # ARCA's rates. No 0 %: exempt, untaxed and zero are different, and the invoice does not guess.
        CheckConstraint("iva IN (2.5, 5, 10.5, 21, 27)", name="ck_ventas_fuera_pedido_lineas_iva"),
    )
