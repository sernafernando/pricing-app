"""The entry of ventas por fuera (odoo-migracion-plan P5): the customers, products and prices it offers, and its drafts.

It only saves drafts (`ventas_pedidos` in `borrador`): it does not confirm, invoice nor touch GBP. The rules of what
comes after are in `services/ventas_pedidos`.

- What is not in Odoo yet can be chosen and saved: choosing it leaves it waiting to go by itself (`odoo/on_choice`), and
  only the invoice needs it there. A sale points at the customer's record, so saving makes it too. What cannot be sold (a
  product without a rate ARCA has, an inactive customer) is found too, marked, so nobody thinks it does not exist.
- Gremio and Sugerido are Tienda's, by its own SQL.
- What a price typed is worth is in `ventas_fuera_precios`: the screen asks `calcular` and saving computes it again.
- The shipping (`sale_shipping_charge`) is a line too, but nobody adds it nor takes it out here: only its price is typed.
- The cost never comes out of here, and a markup, which tells it, only for who has `ventas_fuera.ver_markup`. For the
  rest the price of an order is never spread by cost either: a line without a price starts from its Gremio.
- The trial products (`services/trial_products`) are offered and accepted only with their permission, with their own
  price as Gremio, and never in the same sale as real ones; the shipping item goes with both.
- A user with a seller of their own and without `clientes.asignar_vendedor` sees and enters only their sales.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from itertools import zip_longest
from typing import Any, Optional

from sqlalchemy import Integer, Numeric, column, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.endpoints.productos_listing import construir_orden_precios_derivados
from app.core.config import settings
from app.models.odoo_cliente import OdooCliente
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.producto import ProductoERP, ProductoPricing
from app.models.shipping_price import SaleShippingCharge
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.models.venta_pedido import (
    BORRADOR,
    EMITIDO,
    FACTURA,
    FUERA,
    NOTA_CREDITO,
    UNIQUE_REQUEST_KEY,
    VentaDocumento,
    VentaPedido,
    VentaPedidoLinea,
)
from app.schemas.ventas_fuera_pedidos import (
    AvisoPaseOut,
    CalculoIn,
    CalculoOut,
    ClienteOut,
    FacturaResumenOut,
    IvaOut,
    LineaCalculadaOut,
    LineaIn,
    LineaOut,
    PaseOut,
    PedidoIn,
    PedidoNuevoIn,
    PedidoOut,
    ProductoOut,
    ShippingLineOut,
)
from app.schemas.sale_shipments import ChargeIn, ChargeOut
from app.services import (
    cliente_contacto,
    clientes_alta,
    costo_d,
    document_history,
    sale_shipping_charge,
    trial_products,
)
from app.services import ventas_fuera_precios as precios
from app.services.clientes_busqueda import condicion_busqueda
from app.services.clientes_condicion_iva import candidatos
from app.services.costo_si import lote
from app.services.costo_si.overrides import hoy
from app.services.odoo import on_choice
from app.services.ml_daily_metrics.visibilidad import PERMISO_MARKUP
from app.services.permisos_service import PermisosService
from app.services.pricing_calculator import (
    obtener_constantes_pricing,
    obtener_tipo_cambio_actual,
    porcentaje_tienda,
)
from app.services.document_history import SALES_ORDER, Change
from app.services.ventas_fuera_motivos import motivo_producto
from app.services.ventas_fuera_pdf.ventas import ENVIOS
from app.services.ventas_pedidos import PedidoNoEncontrado, en_vigor, espera_respuesta, tomar

COMP_ID = 1
LIMITE = 20
_COSTO = Decimal("0.000001")  # `unit_cost`
_PRUEBA_SIN_PERMISO = "Es un producto de prueba y no tenés permiso para usarlo"


class DatosInvalidos(ValueError):
    """The sale cannot be saved like this; the message is for the operator."""


class VendedorAjeno(PermissionError):
    """The sale is another seller's."""


class MarkupReservado(PermissionError):
    """A markup tells the cost: only for who may see it."""


class CambioAjeno(RuntimeError):
    """It is not as the screen had read it, or it cannot be changed any more."""


def _centavos(valor: Any) -> Decimal:
    return precios.centavos(Decimal(str(valor)))


def ve_markup(db: Session, usuario: Usuario) -> bool:
    return PermisosService(db).tiene_permiso(usuario, PERMISO_MARKUP)


# --- Customers ---------------------------------------------------------------------------------------------------


def buscar_clientes(db: Session, texto: str) -> list[ClienteOut]:
    """As in Clientes, active ones."""
    ids = db.scalars(
        select(TBCustomer.cust_id)
        .where(
            TBCustomer.comp_id == COMP_ID,
            or_(TBCustomer.cust_inactive.is_(None), TBCustomer.cust_inactive.is_(False)),
            condicion_busqueda(texto),
        )
        .order_by(TBCustomer.cust_name, TBCustomer.cust_id)
        .limit(LIMITE)
    ).all()
    clientes = _clientes(db, ids)
    return [clientes[i] for i in ids if i in clientes]


def leer_cliente(db: Session, cust_id: int) -> Optional[ClienteOut]:
    return _clientes(db, [cust_id]).get(cust_id)


def _clientes(db: Session, cust_ids: Iterable[int]) -> dict[int, ClienteOut]:
    datos = candidatos(db, cust_ids)
    propios = dict(
        db.execute(
            select(OdooCliente.pricing_cust_id, OdooCliente.nombre).where(OdooCliente.pricing_cust_id.in_(datos))
        )
        .tuples()
        .all()
    )
    espejo = {
        fila.cust_id: fila
        for fila in db.execute(
            select(TBCustomer.cust_id, TBCustomer.cust_name, TBCustomer.cust_city, TBCustomer.cust_inactive).where(
                TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(datos)
            )
        )
    }
    return {
        cust_id: ClienteOut(
            cust_id=cust_id,
            nombre=propios.get(cust_id) or getattr(espejo.get(cust_id), "cust_name", None),
            documento_tipo=dato.documento_tipo,
            documento=dato.documento or None,
            condicion_iva=dato.condicion_fiscal,
            localidad=getattr(espejo.get(cust_id), "cust_city", None),
            motivo=_motivo_cliente(dato.documento, espejo.get(cust_id)),
        )
        for cust_id, dato in datos.items()
    }


def _motivo_cliente(documento: Optional[str], fila: Any) -> Optional[str]:
    if fila is not None and fila.cust_inactive:
        return "Está inactivo"
    # Its contact in Odoo is the company itself: the loads leave it out too.
    propia = _digitos(settings.AFIP_CUIT)
    return "Es nuestra propia empresa" if propia and _digitos(documento) == propia else None


def _digitos(texto: Optional[str]) -> str:
    return "".join(c for c in texto or "" if c in "0123456789")


# --- What is not in Odoo yet -------------------------------------------------------------------------------------


def pasar_a_odoo(db: Session, usuario: Usuario, cust_id: Optional[int], item_ids: Sequence[int]) -> PaseOut:
    """Leave what was chosen waiting to go to Odoo by itself, and say how it is. What cannot be sold is left alone."""
    if cust_id is not None and (cliente := leer_cliente(db, cust_id)) and not cliente.motivo:
        on_choice.ask_customer(db, cust_id)
    on_choice.ask_products(db, [i for i, producto in _productos(db, usuario, item_ids).items() if not producto.motivo])
    db.commit()
    return estado_en_odoo(db, cust_id, item_ids)


def estado_en_odoo(db: Session, cust_id: Optional[int], item_ids: Sequence[int]) -> PaseOut:
    """What to say of the ones that are not in Odoo; nothing of the ones that are."""
    cliente = None if cust_id is None else on_choice.customer_notice(db, cust_id)
    productos = on_choice.product_notices(db, item_ids)
    return PaseOut(
        cliente=cliente and AvisoPaseOut(texto=cliente.text, demorado=cliente.delayed),
        productos={i: AvisoPaseOut(texto=a.text, demorado=a.delayed) for i, a in productos.items()},
    )


# --- Products ----------------------------------------------------------------------------------------------------


def buscar_productos(db: Session, usuario: Usuario, texto: str) -> list[ProductoOut]:
    """By code or description, every word of it; an exact code first. The trial ones, also by EAN, after the real ones."""
    palabras = [
        or_(ProductoERP.codigo.icontains(p, autoescape=True), ProductoERP.descripcion.icontains(p, autoescape=True))
        for p in texto.split()
    ]
    consulta = (
        select(ProductoERP.item_id)
        .where(ProductoERP.activo.is_(True), ProductoERP.oculto_por_categoria.is_(False), *palabras)
        .order_by(
            (func.lower(ProductoERP.codigo) == texto.strip().lower()).desc().nulls_last(),
            ProductoERP.descripcion,
            ProductoERP.item_id,
        )
        .limit(LIMITE)
    )
    ids = list(db.scalars(consulta))
    if trial_products.may_use(db, usuario):
        de_prueba = [p.item_id for p in trial_products.search(db, texto, LIMITE)]
        ids = ids[: LIMITE - len(de_prueba)] + de_prueba  # a full page of real ones does not hide them
    return leer_productos(db, usuario, ids)


def leer_productos(db: Session, usuario: Usuario, ids: Sequence[int]) -> list[ProductoOut]:
    """These products with their prices of now, in the same order; the ones that do not exist are left out."""
    de_tienda = _precios(db, ids)
    costos = _costos(db, ids) if ve_markup(db, usuario) else {}
    productos = _productos(db, usuario, ids)
    for item_id, producto in productos.items():
        costo = costos.get(item_id, _SIN_COSTO).unitario
        for nombre, neto in zip(("gremio", "sugerido"), de_tienda.get(item_id, (None, None))):
            setattr(producto, f"precio_{nombre}", neto)
            if neto is not None and producto.iva is not None:
                setattr(producto, f"precio_{nombre}_con_iva", _centavos(neto * precios.factor(producto.iva)))
            setattr(producto, f"markup_{nombre}", precios.markup(neto, costo))
    return [productos[i] for i in ids if i in productos]


def _productos(db: Session, usuario: Usuario, item_ids: Iterable[int]) -> dict[int, ProductoOut]:
    """The products by id, without their prices."""
    filas = db.execute(
        select(
            ProductoERP.item_id,
            ProductoERP.codigo,
            ProductoERP.descripcion,
            ProductoERP.marca,
            ProductoERP.iva,
            ProductoERP.activo,
        ).where(ProductoERP.item_id.in_(set(item_ids)))
    )
    productos = {}
    for fila in filas:
        iva = None if fila.iva is None else _centavos(fila.iva)
        productos[fila.item_id] = ProductoOut(
            item_id=fila.item_id,
            codigo=fila.codigo,
            descripcion=fila.descripcion,
            marca=fila.marca,
            iva=iva,
            motivo=motivo_producto(fila.activo, iva),
        )
    if de_prueba := trial_products.read(db, item_ids):
        sin_permiso = None if trial_products.may_use(db, usuario) else _PRUEBA_SIN_PERMISO
        for item_id, p in de_prueba.items():
            productos[item_id] = ProductoOut(
                item_id=item_id,
                codigo=p.code,
                descripcion=p.name,
                iva=_centavos(p.vat),
                motivo=sin_permiso or motivo_producto(p.active, p.vat),
                trial=True,
            )
    return productos


def _precios(db: Session, item_ids: Iterable[int]) -> dict[int, tuple[Optional[Decimal], Optional[Decimal]]]:
    """Tienda's Gremio and Sugerido without IVA, by its own SQL (`construir_orden_precios_derivados`). A trial
    product has only its own price, as Gremio."""
    pedidos = {int(i) for i in item_ids}
    de_prueba = {i: (_centavos(p.price), None) for i, p in trial_products.read(db, pedidos).items()}
    ids = sorted(pedidos - de_prueba.keys())
    if not ids:
        return de_prueba
    tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
    conjunto = lote.sql_actual_conjunto(
        f"SELECT item_id FROM productos_erp WHERE item_id IN ({', '.join(map(str, ids))})",
        repr(float(tipo_cambio)) if tipo_cambio else "NULL",
    )
    costos = (
        text(f"SELECT csi_vf.item_id, csi_vf.costo_si_ars FROM ({conjunto}) csi_vf")
        .columns(column("item_id", Integer), column("costo_si_ars", Numeric))
        .subquery("csi_ventas_fuera")
    )
    joins, precio = construir_orden_precios_derivados(
        porcentaje_tienda(obtener_constantes_pricing(db)), tipo_cambio, costos=costos
    )
    consulta = (
        select(ProductoERP.item_id, precio["precio_gremio"], precio["precio_sugerido"])
        .select_from(ProductoERP)
        .outerjoin(ProductoPricing, ProductoPricing.item_id == ProductoERP.item_id)
        .outerjoin(costos, costos.c.item_id == ProductoERP.item_id)
        .where(ProductoERP.item_id.in_(ids))
    )
    for destino, condicion in joins:
        consulta = consulta.outerjoin(destino, condicion)
    return de_prueba | {
        item_id: tuple(None if p is None else _centavos(p) for p in (gremio, sugerido))
        for item_id, gremio, sugerido in db.execute(consulta)
    }


# --- The price of each line and of the order ---------------------------------------------------------------------


@dataclass(frozen=True)
class _Costo:
    """Costo D in pesos per unit and the dollar rate it was read with."""

    unitario: Optional[Decimal]
    tipo_cambio: Optional[Decimal]


_SIN_COSTO = _Costo(None, None)


def _costos(db: Session, item_ids: Iterable[int]) -> dict[int, _Costo]:
    """Today's Costo D, the one of the por fuera markups (`ventas_fuera_pdf/listado`). A trial product has only its own."""
    del_dia = costo_d.factor(db, hoy())
    de_prueba = {i: _Costo(p.cost, None) for i, p in trial_products.read(db, item_ids).items()}
    return de_prueba | {
        item_id: _Costo((costo.costo_ars * del_dia).quantize(_COSTO), costo.tipo_cambio)
        for item_id, costo in lote.actuales(db, item_ids).items()
        if costo.costo_ars and costo.costo_ars > 0
    }


@dataclass(frozen=True)
class _Shipping:
    charge: SaleShippingCharge
    quote: sale_shipping_charge.Quote


@dataclass
class _Renglon:
    pedida: LineaIn
    producto: ProductoOut
    costo: _Costo
    linea: precios.Linea
    shipping: Optional[_Shipping] = None


def calcular(db: Session, usuario: Usuario, datos: CalculoIn) -> CalculoOut:
    """What the lines are worth as they are typed, or with the price or markup given to the whole order."""
    con_markup = ve_markup(db, usuario)
    if datos.pedido and datos.pedido.modo == precios.MARKUP and not con_markup:
        raise MarkupReservado("No tenés permiso para poner precios por markup.")
    renglones = _renglones(db, usuario, datos.lineas, con_markup)
    if datos.pedido:
        de_hoy = _costos(db, [r.pedida.item_id for r in renglones])
        for r in renglones:
            if r.linea.fijo:
                continue
            # The order's price is a new one: from today's cost. What the line is worth now is only its weight.
            if r.linea.modo == precios.MARKUP and r.linea.neto is not None:
                r.linea.modo, r.linea.valor = precios.SIN_IVA, r.linea.neto
            r.costo = de_hoy.get(r.pedida.item_id, _SIN_COSTO)
            # Without it nothing of the spread can come from the cost: who may not see a markup could work it out.
            r.linea.costo = r.costo.unitario if con_markup else None
        if not con_markup and datos.pedido.modo != precios.MARKUP:
            _partir_de_gremio(db, renglones)
        antes = {id(r): (r.linea.modo, r.linea.valor) for r in renglones}
        try:
            precios.repartir([r.linea for r in renglones], datos.pedido.modo, datos.pedido.valor)
        except precios.PrecioImposible as error:
            raise DatosInvalidos(str(error)) from error
        for r in renglones:
            if (r.linea.modo, r.linea.valor) != antes[id(r)]:
                r.pedida.linea_id = None
    totales = precios.calcular([r.linea for r in renglones])
    con_costo = [r.linea for r in renglones if r.linea.costo and r.linea.neto is not None]
    return CalculoOut(
        lineas=[_calculada(r, con_markup) for r in renglones],
        neto=totales.neto,
        iva=_iva(totales),
        total=totales.total,
        markup=precios.markup(
            sum(ln.importe for ln in con_costo), sum((ln.costo * ln.cantidad for ln in con_costo), Decimal(0))
        )
        if con_markup and con_costo
        else None,
        sin_costo=list(dict.fromkeys(r.linea.nombre for r in renglones if not (r.linea.costo or r.shipping)))
        if con_markup
        else [],
    )


def _partir_de_gremio(db: Session, renglones: Sequence[_Renglon]) -> None:
    """The free lines without a price start from today's Gremio. Raises `DatosInvalidos` naming those without one."""
    faltan = [r for r in renglones if not r.linea.fijo and r.linea.neto is None]
    gremios = _precios(db, [r.pedida.item_id for r in faltan])
    sin_gremio = []
    for r in faltan:
        gremio = gremios.get(r.pedida.item_id, (None, None))[0]
        if gremio and gremio > 0:
            r.linea.modo, r.linea.valor = precios.SIN_IVA, gremio
        else:
            sin_gremio.append(r.linea.nombre)
    if sin_gremio:
        nombres = ", ".join(dict.fromkeys(sin_gremio))
        raise DatosInvalidos(f"Poné primero un precio en {nombres}: no tiene precio Gremio para calcularlo.")


def _renglones(db: Session, usuario: Usuario, pedidas: Sequence[LineaIn], con_markup: bool) -> list[_Renglon]:
    """The description and the rate are the product's, never what the screen sent. A saved line keeps the price it was
    given and the cost of that moment."""
    if trial_products.is_mixed(linea.item_id for linea in pedidas if linea.item_id not in ENVIOS):
        raise DatosInvalidos("Los productos de prueba y los de verdad no van en la misma venta. Quitá unos u otros.")
    productos = _productos(db, usuario, [ln.item_id for ln in pedidas if ln.item_id != sale_shipping_charge.ITEM])
    costos = _costos(db, productos)
    guardadas = _guardadas(db, usuario, [linea.linea_id for linea in pedidas if linea.linea_id is not None])
    renglones = []
    for numero, pedida in enumerate(pedidas, start=1):
        if pedida.item_id == sale_shipping_charge.ITEM:
            renglones.append(_shipping(db, pedida, guardadas, pedidas))
            continue
        producto = productos.get(pedida.item_id)
        if producto is None:
            raise DatosInvalidos(f"El producto de la línea {numero} no existe.")
        nombre = (producto.descripcion or producto.codigo or f"Producto {producto.item_id}")[:500]
        if producto.motivo:
            raise DatosInvalidos(f"{nombre}: {producto.motivo[0].lower()}{producto.motivo[1:]}.")
        modo, valor, costo = pedida.modo, pedida.valor, costos.get(pedida.item_id, _SIN_COSTO)
        if pedida.linea_id is not None:
            guardada = guardadas.get(pedida.linea_id)
            if guardada is None or guardada.item_id != pedida.item_id or guardada.price_mode is None:
                raise DatosInvalidos(f"{nombre}: el precio guardado ya no está. Volvé a abrir la venta.")
            modo, valor = guardada.price_mode, guardada.price_entered
            costo = _Costo(guardada.unit_cost, guardada.unit_cost_rate)
            if modo in (precios.IMPORTE_CON_IVA, precios.IMPORTE_SIN_IVA) and guardada.cantidad != pedida.cantidad:
                raise DatosInvalidos(f"{nombre}: cambió la cantidad, volvé a poner el precio.")
        elif modo == precios.MARKUP:
            if not con_markup:
                raise MarkupReservado("No tenés permiso para poner precios por markup.")
            if costo.unitario is None:
                raise DatosInvalidos(f"{nombre}: no tiene costo, no se puede usar el markup.")
        linea = precios.Linea(
            nombre=nombre,
            cantidad=Decimal(pedida.cantidad),
            iva=producto.iva,
            costo=costo.unitario,
            modo=modo,
            valor=valor,
            fijo=pedida.fijo,
        )
        renglones.append(_Renglon(pedida, producto, costo, linea))
    precios.calcular([r.linea for r in renglones])
    for r in renglones:
        waived = r.shipping is not None and r.shipping.quote.waived
        if r.linea.neto is not None and r.linea.neto <= 0 and not waived:
            raise DatosInvalidos(f"{r.linea.nombre}: con ese precio queda en cero.")
    return renglones


def _shipping(
    db: Session, pedida: LineaIn, guardadas: dict[int, VentaPedidoLinea], pedidas: Sequence[LineaIn]
) -> _Renglon:
    """The shipping's line, with the price for the products that the screen has now."""
    guardada = guardadas.get(pedida.linea_id)
    shipment = guardada and guardada.shipment_id and db.get(EtiquetaEnvio, guardada.shipment_id)
    charge = shipment and db.get(SaleShippingCharge, shipment.id)
    if not charge:
        raise DatosInvalidos("El envío se cobra desde la caja Envío. Volvé a abrir la venta.")
    wanted = sale_shipping_charge.as_it_is(charge)
    if pedida.shipping is not None:
        wanted = ChargeIn(size=wanted.size, price=pedida.shipping.price, waived=pedida.shipping.waived)
    products = [(p.item_id, p.cantidad) for p in pedidas if p.item_id != sale_shipping_charge.ITEM]
    quote = sale_shipping_charge.quote(db, shipment, charge, products, wanted)
    producto = ProductoOut(item_id=pedida.item_id, codigo=sale_shipping_charge.CODE, iva=sale_shipping_charge.VAT)
    return _Renglon(pedida, producto, _SIN_COSTO, sale_shipping_charge.price_line(quote), _Shipping(charge, quote))


def _guardadas(db: Session, usuario: Usuario, ids: Sequence[int]) -> dict[int, VentaPedidoLinea]:
    """The saved lines of sales this user may see."""
    if not ids:
        return {}
    consulta = (
        select(VentaPedidoLinea)
        .join(VentaPedido, VentaPedido.id == VentaPedidoLinea.pedido_id)
        .where(VentaPedidoLinea.id.in_(ids), VentaPedido.canal == FUERA)
    )
    propio = clientes_alta.vendedor_forzado(db, usuario)
    if propio is not None:
        consulta = consulta.where(VentaPedido.sm_id == propio)
    return {linea.id: linea for linea in db.scalars(consulta)}


def _calculada(r: _Renglon, con_markup: bool) -> LineaCalculadaOut:
    linea = r.linea
    modo, valor = _a_la_vista(linea.modo, linea.valor, linea.neto, con_markup)
    markup = precios.markup(linea.neto, linea.costo) if con_markup else None
    return LineaCalculadaOut(
        linea_id=r.pedida.linea_id,
        modo=modo,
        valor=valor,
        fijo=linea.fijo,
        markup=markup,
        bajo_costo=markup is not None and linea.neto < linea.costo,
        motivo_markup="Sin costo: no se puede usar el markup"
        if con_markup and not linea.costo and r.shipping is None
        else None,
        shipping=r.shipping and _shipping_a_la_vista(r.shipping),
        **_cifras(linea),
    )


def _shipping_a_la_vista(shipping: _Shipping) -> ShippingLineOut:
    quote = shipping.quote
    return ShippingLineOut(
        zone=quote.zone,
        size=quote.size,
        size_by_hand=quote.size_by_hand,
        price=quote.price,
        price_by_hand=quote.price_by_hand,
        waived=quote.waived,
        table_price=quote.table_price,
        outdated=quote.outdated,
    )


def _cifras(linea: precios.Linea) -> dict[str, Optional[Decimal]]:
    """A line's figures as they are shown: what was typed with IVA is itself, not what comes back from its net."""
    if linea.neto is None:
        return {}
    con_iva = linea.con_iva if linea.con_iva is not None else linea.importe * precios.factor(linea.iva)
    unitario = con_iva / linea.cantidad if linea.con_iva is not None else linea.neto * precios.factor(linea.iva)
    return {
        "precio_neto": _centavos(linea.neto),
        "precio_con_iva": _centavos(unitario),
        "subtotal": _centavos(linea.importe),
        "subtotal_con_iva": _centavos(con_iva),
    }


def _a_la_vista(
    modo: Optional[str], valor: Optional[Decimal], neto: Optional[Decimal], con_markup: bool
) -> tuple[Optional[str], Optional[Decimal]]:
    """What was typed, or the price it gave when it is a markup and this user may not see it."""
    if modo == precios.MARKUP and not con_markup:
        return precios.SIN_IVA, None if neto is None else _centavos(neto)
    return modo, None if valor is None else (valor if modo == precios.MARKUP else _centavos(valor))


def _iva(totales: precios.Totales) -> list[IvaOut]:
    # A shipping given for free may be the only one of its rate.
    return [IvaOut(tasa=tasa, importe=importe) for tasa, importe in totales.iva if importe]


# --- Drafts ------------------------------------------------------------------------------------------------------


def leer(db: Session, usuario: Usuario, pedido_id: int) -> PedidoOut:
    """One sale. Raises `PedidoNoEncontrado`, or `VendedorAjeno` when this user may not see it."""
    return salida(db, usuario, [exigir_acceso(db, usuario, pedido_id)])[0]


def exigir_acceso(db: Session, usuario: Usuario, pedido_id: int) -> VentaPedido:
    pedido = db.get(VentaPedido, pedido_id)
    if pedido is None or pedido.canal != FUERA:
        raise PedidoNoEncontrado(pedido_id)
    _exigir_propio(db, usuario, pedido)
    return pedido


def _exigir_propio(db: Session, usuario: Usuario, pedido: VentaPedido) -> None:
    propio = clientes_alta.vendedor_forzado(db, usuario)
    if pedido.canal != FUERA or (propio is not None and pedido.sm_id != propio):
        raise VendedorAjeno("Esa venta es de otro vendedor.")


def crear(db: Session, usuario: Usuario, datos: PedidoNuevoIn) -> PedidoOut:
    """Save a new draft. Its `request_key` again, after a lost answer, is the same sale."""
    pedido = VentaPedido(canal=FUERA, creado_por_usuario_id=usuario.id, request_key=datos.request_key)
    _llenar(db, usuario, pedido, datos)
    pedido.creado_el = pedido.actualizado_el  # equal: nobody changed it since
    contenido = _contenido(db, pedido)
    try:
        with db.begin_nested():
            db.add(pedido)
            db.flush()
    except IntegrityError as error:
        if getattr(getattr(error.orig, "diag", None), "constraint_name", None) != UNIQUE_REQUEST_KEY:
            raise
        return _ya_guardada(db, usuario, datos, contenido)
    document_history.record(db, SALES_ORDER, pedido.id, "Creó la venta", user_id=usuario.id)
    db.commit()
    return salida(db, usuario, [pedido])[0]


def _ya_guardada(db: Session, usuario: Usuario, datos: PedidoNuevoIn, contenido: _Contenido) -> PedidoOut:
    """The sale that `datos.request_key` made, with what was changed on the screen before saving it again."""
    pedido = db.scalars(select(VentaPedido).where(VentaPedido.request_key == datos.request_key)).one()
    if pedido.creado_por_usuario_id != usuario.id:
        raise CambioAjeno("Esa venta ya la guardó otra persona.")
    _exigir_propio(db, usuario, pedido)
    if _contenido(db, pedido) == contenido:
        return salida(db, usuario, [pedido])[0]
    if pedido.actualizado_el != pedido.creado_el:
        raise CambioAjeno(f"Esta venta ya se guardó como la N° {pedido.id} y después se cambió. Abrila de la lista.")
    return corregir(db, usuario, pedido.id, datos, pedido.actualizado_el)


def corregir(db: Session, usuario: Usuario, pedido_id: int, datos: PedidoIn, leido_el: datetime) -> PedidoOut:
    """Replace the content of a draft that is still as `leido_el`. Raises `PedidoNoEncontrado`."""
    pedido = tomar(db, pedido_id)
    _exigir_propio(db, usuario, pedido)
    if pedido.estado != BORRADOR:
        raise CambioAjeno("Esa venta ya no es un borrador: no se puede cambiar.")
    if en_vigor(db, pedido.id):
        # Its invoice was refused, it went back to draft, and it turned out to be issued.
        raise CambioAjeno("Esa venta ya está facturada: no se puede cambiar.")
    if pedido.actualizado_el != leido_el:
        raise CambioAjeno("Alguien cambió esta venta mientras la tenías abierta. Volvé a abrirla.")
    antes = _contenido(db, pedido)
    _llenar(db, usuario, pedido, datos)
    if cambios := _cambios(db, antes, _contenido(db, pedido), pedido.moneda):
        document_history.record(db, SALES_ORDER, pedido.id, "Corrigió la venta", user_id=usuario.id, changes=cambios)
    db.commit()
    document_history.publish(SALES_ORDER, pedido.id)
    return salida(db, usuario, [pedido])[0]


def _llenar(db: Session, usuario: Usuario, pedido: VentaPedido, datos: PedidoIn) -> None:
    sm_id = _vendedor(db, usuario, datos.sm_id)
    cliente = leer_cliente(db, datos.pricing_cust_id)
    if cliente is None:
        raise DatosInvalidos("Ese cliente no existe.")
    if cliente.motivo:
        raise DatosInvalidos(f"No se puede elegir ese cliente: {cliente.motivo}.")
    lineas = _lineas(db, usuario, pedido, datos)
    if not on_choice.ask_customer(db, datos.pricing_cust_id):
        raise DatosInvalidos("Ese cliente se está terminando de crear en GBP. Probá de nuevo en unos minutos.")
    on_choice.ask_products(db, [linea.item_id for linea in lineas])
    pedido.pricing_cust_id = datos.pricing_cust_id
    pedido.sm_id = sm_id
    if pedido.id is not None:
        pedido.lineas.clear()
        db.flush()  # out before the new ones, which have the same numbers
    pedido.lineas.extend(lineas)
    # By hand: a change of only the lines would not touch it, and it is what tells one version from another.
    pedido.actualizado_el = datetime.now(UTC)


_Lineas = dict[int, list[tuple[str, Decimal, Decimal]]]
# What it charges for each shipment.
_Envios = dict[int, str]
_Contenido = tuple[int, int, _Lineas, _Envios]


def _contenido(db: Session, pedido: VentaPedido) -> _Contenido:
    lineas: _Lineas = defaultdict(list)
    envios: _Envios = {}
    for linea in pedido.lineas:
        if linea.shipment_id is not None:
            envios[linea.shipment_id] = sale_shipping_charge.describe(db.get(SaleShippingCharge, linea.shipment_id))
            continue
        lineas[linea.item_id].append((linea.descripcion, Decimal(linea.cantidad), _centavos(linea.precio_neto)))
    return pedido.pricing_cust_id, pedido.sm_id, lineas, envios


def _cambios(db: Session, antes: _Contenido, despues: _Contenido, moneda: str) -> list[Change]:
    """What a correction changed, for its history. The lines of a product are told apart by their order."""
    cambios: list[Change] = []
    if antes[0] != despues[0]:
        clientes = _clientes(db, {antes[0], despues[0]})
        nombres = [
            f"{getattr(clientes.get(i), 'nombre', None) or 'Sin nombre'} (N° {i})" for i in (antes[0], despues[0])
        ]
        cambios.append(Change(label="Cliente", before=nombres[0], after=nombres[1]))
    if antes[1] != despues[1]:
        vendedores = cliente_contacto.nombres_vendedores(db, [antes[1], despues[1]])
        nombres = [vendedores.get(i) or f"Vendedor {i}" for i in (antes[1], despues[1])]
        cambios.append(Change(label="Vendedor", before=nombres[0], after=nombres[1]))

    def resumen(linea: tuple[str, Decimal, Decimal]) -> str:
        return f"{linea[0]}: {document_history.units(linea[1])} × {document_history.money(linea[2], moneda)}"

    for item_id in dict.fromkeys([*antes[2], *despues[2]]):
        for vieja, nueva in zip_longest(antes[2].get(item_id, []), despues[2].get(item_id, [])):
            if vieja is None:
                cambios.append(Change(label="Producto agregado", before=None, after=resumen(nueva)))
            elif nueva is None:
                cambios.append(Change(label="Producto quitado", before=resumen(vieja), after=None))
            else:
                if vieja[1] != nueva[1]:
                    unidades = [document_history.units(linea[1]) for linea in (vieja, nueva)]
                    cambios.append(Change(label=f"Cantidad de {nueva[0]}", before=unidades[0], after=unidades[1]))
                if vieja[2] != nueva[2]:
                    netos = [document_history.money(linea[2], moneda) for linea in (vieja, nueva)]
                    cambios.append(Change(label=f"Precio sin IVA de {nueva[0]}", before=netos[0], after=netos[1]))
    for shipment_id, before in antes[3].items():
        if before != despues[3].get(shipment_id):
            after = despues[3].get(shipment_id)
            cambios.append(Change(label="Se le cobra al cliente por el envío", before=before, after=after))
    return cambios


def _vendedor(db: Session, usuario: Usuario, sm_id: Optional[int]) -> int:
    try:
        return clientes_alta.elegir_vendedor(db, usuario, sm_id)
    except clientes_alta.AltaError as error:
        if error.codigo == "vendedor_no_permitido":
            raise VendedorAjeno("Solo podés cargar ventas con tu propio vendedor.") from error
        raise DatosInvalidos(error.detail) from error


def _lineas(db: Session, usuario: Usuario, pedido: VentaPedido, datos: PedidoIn) -> list[VentaPedidoLinea]:
    """The lines with the net price of what was typed, if they total what the operator saw."""
    propias = {linea.id for linea in pedido.lineas}
    if any(linea.linea_id is not None and linea.linea_id not in propias for linea in datos.lineas):
        raise DatosInvalidos("Uno de los precios guardados es de otra venta. Volvé a abrirla.")
    renglones = _renglones(db, usuario, datos.lineas, ve_markup(db, usuario))
    charged = [r.shipping.charge.shipment_id for r in renglones if r.shipping]
    if sorted(charged) != sorted(ln.shipment_id for ln in pedido.lineas if ln.shipment_id is not None):
        raise CambioAjeno("Cambió el envío de esta venta. Volvé a abrirla.")
    for r in renglones:
        if r.linea.neto is None:
            raise DatosInvalidos(f"{r.linea.nombre}: falta el precio.")
    if precios.calcular([r.linea for r in renglones]).total != datos.total:
        raise CambioAjeno("Los importes cambiaron mientras cargabas la venta. Revisalos y volvé a guardar.")
    # The shipping goes at the end, also after a product added later.
    renglones.sort(key=lambda r: r.shipping is not None)
    lineas = [
        VentaPedidoLinea(
            renglon=numero,
            item_id=r.pedida.item_id,
            descripcion=r.linea.nombre,
            cantidad=r.pedida.cantidad,
            precio_neto=r.linea.neto,
            iva=r.linea.iva,
            price_mode=r.linea.modo,
            price_entered=r.linea.valor,
            price_fixed=r.linea.fijo,
            unit_cost=r.costo.unitario,
            unit_cost_rate=r.costo.tipo_cambio,
        )
        for numero, r in enumerate(renglones, start=1)
    ]
    for linea, r in zip(lineas, renglones):
        if r.shipping:
            sale_shipping_charge.write(linea, r.shipping.charge, r.shipping.quote, usuario.id)
    return lineas


def salida(db: Session, usuario: Usuario, pedidos: Sequence[VentaPedido]) -> list[PedidoOut]:
    """Them as this user sees them, in the same order."""
    clientes = _clientes(db, {p.pricing_cust_id for p in pedidos})
    vendedores = cliente_contacto.nombres_vendedores(db, [p.sm_id for p in pedidos])
    item_ids = {linea.item_id for p in pedidos for linea in p.lineas}
    codigos = dict(
        db.execute(select(ProductoERP.item_id, ProductoERP.codigo).where(ProductoERP.item_id.in_(item_ids)))
        .tuples()
        .all()
    ) | {i: p.code for i, p in trial_products.read(db, item_ids).items()}
    usuarios = dict(
        db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.id.in_({p.creado_por_usuario_id for p in pedidos})))
        .tuples()
        .all()
    )
    codigos[sale_shipping_charge.ITEM] = sale_shipping_charge.CODE
    charges = sale_shipping_charge.shown(db, [ln.shipment_id for p in pedidos for ln in p.lineas if ln.shipment_id])
    con_markup = ve_markup(db, usuario)
    facturas = _facturas(db, [p.id for p in pedidos])
    salida = []
    for p in pedidos:
        lineas, totales = _guardado(p, codigos, charges, con_markup)
        salida.append(
            PedidoOut(
                id=p.id,
                estado=p.estado,
                editable=p.estado == BORRADOR,
                cliente=clientes[p.pricing_cust_id],
                vendedor={"sm_id": p.sm_id, "nombre": vendedores.get(p.sm_id)},
                lineas=lineas,
                neto=totales.neto,
                iva=_iva(totales),
                total=totales.total,
                factura=facturas.get(p.id),
                creado_por=usuarios.get(p.creado_por_usuario_id),
                creado_el=p.creado_el,
                actualizado_el=p.actualizado_el,
            )
        )
    return salida


def _facturas(db: Session, pedido_ids: list[int]) -> dict[int, FacturaResumenOut]:
    """The newest invoice of each sale, for its badge."""
    d = VentaDocumento
    filas = db.execute(
        select(
            d.pedido_id,
            d.id,
            d.origen_id,
            d.clase,
            d.estado,
            d.intentos,
            d.proximo_intento_el,
            d.ambiente,
            d.letra,
            d.numero,
        )
        .where(d.pedido_id.in_(pedido_ids), d.clase.in_((FACTURA, NOTA_CREDITO)))
        .order_by(d.id)
    ).all()
    acreditadas = {f.origen_id for f in filas if (f.clase, f.estado) == (NOTA_CREDITO, EMITIDO)}
    resumen = {}
    for f in filas:
        if f.clase != FACTURA:
            continue
        sin_respuesta, necesita_persona = espera_respuesta(f.estado, f.intentos, f.proximo_intento_el)
        resumen[f.pedido_id] = FacturaResumenOut(
            estado=f.estado,
            sin_respuesta=sin_respuesta,
            necesita_persona=necesita_persona,
            ambiente=f.ambiente,
            letra=f.letra,
            numero=f.numero,
            acreditada=f.id in acreditadas,
        )
    return resumen


def _guardado(
    pedido: VentaPedido, codigos: dict[int, Optional[str]], charges: dict[int, ChargeOut], con_markup: bool
) -> tuple[list[LineaOut], precios.Totales]:
    """A saved sale's lines and the figures of its Odoo invoice, from the net prices that were saved."""
    lineas, importes = [], []
    for guardada in pedido.lineas:
        linea = precios.Linea(
            nombre=guardada.descripcion,
            cantidad=guardada.cantidad,
            iva=guardada.iva,
            modo=guardada.price_mode,
            valor=guardada.price_entered,
            fijo=guardada.price_fixed,
            neto=guardada.precio_neto,
        )
        importes.append((linea.iva, linea.importe))
        modo, valor = _a_la_vista(linea.modo, linea.valor, linea.neto, con_markup)
        lineas.append(
            LineaOut(
                id=guardada.id,
                item_id=guardada.item_id,
                codigo=codigos.get(guardada.item_id),
                descripcion=guardada.descripcion,
                cantidad=int(guardada.cantidad),
                modo=modo,
                valor=valor,
                fijo=linea.fijo,
                iva=_centavos(linea.iva),
                shipping=charges.get(guardada.shipment_id),
                **_cifras(linea),
            )
        )
    return lineas, precios.sumar(importes)
