"""Why a venta por fuera cannot be invoiced (odoo-roadmap track C, P6). Checked when the box opens, when the button is
pressed and before sending, always here.

The customer is read as the customers' load reads it (`odoo/clientes_carga.read_customers`), so the invoice and the
load never send Odoo different things. The main worker imports this: it stays clear of the products listing.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.odoo_cliente import OdooCliente
from app.models.producto import ProductoERP
from app.models.venta_pedido import HOMOLOGACION, PRODUCCION, VentaPedido
from app.schemas.ventas_fuera_facturas import MotivoOut
from app.services import sale_units, trial_products
from app.services.clientes_condicion_iva import condicion_iva_efectiva
from app.services.gbp.clientes import TIPO_DOCUMENTO_GBP
from app.services.odoo import clientes, clientes_reglas, on_choice
from app.services.odoo.clientes_carga import read_customers
from app.services import sale_shipping_charge as shipping

# Those of ARCA that Odoo's invoices were tried with (`odoo/facturas.CODIGOS_IVA`).
TASAS_IVA = {Decimal(t) for t in ("10.5", "21", "27")}
IVA_SIN_HABILITAR = "Su IVA todavía no está habilitado para facturar"

_BLOQUEOS = {
    clientes_reglas.NO_NAME: "El cliente no tiene nombre",
    clientes_reglas.NO_DOCUMENT: "El cliente no tiene documento",
    clientes_reglas.BAD_DOCUMENT: "El documento del cliente está mal",
    clientes_reglas.NO_CONDITION: "El cliente no tiene una condición de IVA que se pueda facturar",
    clientes_reglas.NEEDS_CUIT: "Por su condición de IVA, el cliente necesita CUIT",
}


def sin_habilitar() -> Optional[str]:
    """Why nothing is invoiced at all, or None."""
    if settings.ODOO_ARCA_AMBIENTE != HOMOLOGACION:
        return "Por ahora se factura solo en pruebas, con ARCA en homologación"
    return None if clientes.configurado() else "Odoo no está configurado"


def motivos(db: Session, pedido: VentaPedido, cliente: Optional[clientes_reglas.Customer]) -> list[MotivoOut]:
    """Everything that has to be corrected before this sale is invoiced to `cliente`; empty when it can be."""
    encontrados = [MotivoOut(texto=texto)] if (texto := sin_habilitar()) else []
    if texto := _motivo_cliente(db, pedido.pricing_cust_id, cliente):
        encontrados.append(MotivoOut(texto=texto, cust_id=pedido.pricing_cust_id))
    item_ids = {linea.item_id for linea in pedido.lineas}
    sin_pasar = on_choice.product_notices(db, item_ids)
    productos = _motivos_productos(db, item_ids)
    vistos: set[int] = set()
    for linea in pedido.lineas:
        motivo = productos.get(linea.item_id, "Ya no está en Pricing")
        if motivo is None and linea.iva not in TASAS_IVA:
            motivo = IVA_SIN_HABILITAR
        if motivo is None and linea.item_id in sin_pasar:
            motivo = sin_pasar[linea.item_id].text
        if motivo and linea.item_id not in vistos:
            vistos.add(linea.item_id)
            encontrados.append(MotivoOut(texto=f"{linea.descripcion}: {motivo}", item_id=linea.item_id))
    if shipping.of_no_shipment(db, pedido):
        encontrados.append(MotivoOut(texto="Cobra un envío que ya no va: corregí la venta para sacarlo"))
    return encontrados + [MotivoOut(texto=texto) for texto in sale_units.reasons(db, pedido)]


# --- The customer ------------------------------------------------------------------------------------------------


def leer_cliente(db: Session, cust_id: int) -> Optional[clientes_reglas.Customer]:
    """The customer as the load sends it to Odoo. One just created here is not in GBP's mirror yet: from its record."""
    if leidos := read_customers(db, [cust_id]):
        return leidos[0]
    propio = db.get(OdooCliente, cust_id)
    if propio is None:
        return None
    return clientes_reglas.Customer(
        pricing_cust_id=cust_id,
        name=propio.nombre,
        document=propio.documento,
        gbp_document_type=TIPO_DOCUMENTO_GBP.get(propio.documento_tipo),
        condition=condicion_iva_efectiva(db, [cust_id]).get(cust_id),
        active=propio.active,
    )


def _motivo_cliente(db: Session, cust_id: int, cliente: Optional[clientes_reglas.Customer]) -> Optional[str]:
    propio = db.get(OdooCliente, cust_id)
    if propio is None or cliente is None:
        return f"Cliente: {on_choice.OFF if not on_choice.is_on(db) else on_choice.NOT_ASKED}"
    if not cliente.active:
        return "El cliente está inactivo"
    if bloqueo := clientes_reglas.block(cliente):
        return _BLOQUEOS[bloqueo]
    if propio.odoo_partner_id is None:
        aviso = on_choice.customer_notice(db, cust_id)
        if aviso is None:
            return None  # it arrived meanwhile
        if aviso.delayed:
            return f"Cliente: {aviso.text}"
        return "El cliente se está pasando a Odoo, probá en unos minutos"
    return None


# --- Its products ------------------------------------------------------------------------------------------------


def motivo_producto(activo: bool, iva: Optional[Decimal]) -> Optional[str]:
    """Why a product cannot be sold here, or None: one that is not in Odoo yet can. `iva` rounded to cents."""
    if not activo:
        return "Está dado de baja"
    return None if iva in TASAS_IVA else IVA_SIN_HABILITAR


def _motivos_productos(db: Session, item_ids: Iterable[int]) -> dict[int, Optional[str]]:
    """By product; one that does not exist is not there."""
    real = settings.ODOO_ARCA_AMBIENTE == PRODUCCION
    de_prueba = {
        p.item_id: trial_products.NOT_INVOICED if real else motivo_producto(p.active, p.vat)
        for p in trial_products.read(db, item_ids).values()
    }
    filas = db.execute(
        select(ProductoERP.item_id, ProductoERP.activo, ProductoERP.iva).where(ProductoERP.item_id.in_(item_ids))
    )
    motivos = de_prueba | {
        item_id: motivo_producto(activo, None if iva is None else round(Decimal(str(iva)), 2))
        for item_id, activo, iva in filas
    }
    if shipping.ITEM in item_ids:  # a service: it is not among the products of GBP that Pricing has
        motivos[shipping.ITEM] = None
    return motivos
