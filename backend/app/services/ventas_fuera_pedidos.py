"""The entry of ventas por fuera (odoo-migracion-plan P5): the customers, products and prices it offers, and its drafts.

It only saves drafts (`ventas_pedidos` in `borrador`): it does not confirm, invoice nor touch GBP. The rules of what
comes after are in `services/ventas_pedidos`.

- A customer needs Pricing's own record (`odoo_clientes`), and a product its Odoo product and a rate ARCA has: those are
  what the invoice is made with. The rest is found too, marked, so nobody thinks it does not exist.
- Gremio and Sugerido are Tienda's, by its own SQL. No cost, markup or profit comes out of here.
- A user with a seller of their own and without `clientes.asignar_vendedor` sees and enters only their sales.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

from sqlalchemy import Integer, Numeric, column, func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from app.api.endpoints.productos_listing import construir_orden_precios_derivados
from app.models.odoo_cliente import OdooCliente
from app.models.odoo_producto import OdooProducto
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.models.venta_pedido import BORRADOR, FUERA, VentaPedido, VentaPedidoLinea
from app.schemas.ventas_fuera_pedidos import (
    ClienteOut,
    IvaOut,
    LineaIn,
    LineaOut,
    PedidoIn,
    PedidoOut,
    PedidosOut,
    ProductoOut,
)
from app.services import cliente_contacto, clientes_alta
from app.services.clientes_busqueda import condicion_busqueda
from app.services.clientes_condicion_iva import candidatos
from app.services.costo_si import lote
from app.services.pricing_calculator import (
    obtener_constantes_pricing,
    obtener_tipo_cambio_actual,
    porcentaje_tienda,
)
from app.services.ventas_pedidos import tomar

COMP_ID = 1
LIMITE = 20
LIMITE_LISTA = 100
# ARCA's rates (`ck_ventas_pedido_lineas_iva`).
TASAS_IVA = {Decimal(t) for t in ("2.5", "5", "10.5", "21", "27")}
_CENTAVO = Decimal("0.01")


class DatosInvalidos(ValueError):
    """The sale cannot be saved like this; the message is for the operator."""


class VendedorAjeno(PermissionError):
    """The sale is another seller's."""


class CambioAjeno(RuntimeError):
    """It is not as the screen had read it, or it cannot be changed any more."""


def _centavos(valor: Any) -> Decimal:
    return Decimal(str(valor)).quantize(_CENTAVO, ROUND_HALF_UP)


# --- Customers ---------------------------------------------------------------------------------------------------


def buscar_clientes(db: Session, texto: str) -> list[ClienteOut]:
    """As in Clientes, active ones, those that can be chosen first."""
    propio = OdooCliente.pricing_cust_id
    ids = db.scalars(
        select(TBCustomer.cust_id)
        .outerjoin(OdooCliente, propio == TBCustomer.cust_id)
        .where(
            TBCustomer.comp_id == COMP_ID,
            or_(TBCustomer.cust_inactive.is_(None), TBCustomer.cust_inactive.is_(False)),
            condicion_busqueda(texto),
        )
        .order_by(propio.is_(None), TBCustomer.cust_name, TBCustomer.cust_id)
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
            motivo=_motivo_cliente(cust_id in propios, espejo.get(cust_id)),
        )
        for cust_id, dato in datos.items()
    }


def _motivo_cliente(en_odoo: bool, fila: Any) -> Optional[str]:
    if fila is not None and fila.cust_inactive:
        return "Está inactivo"
    return None if en_odoo else "Falta pasarlo a Odoo"


# --- Products ----------------------------------------------------------------------------------------------------


def buscar_productos(db: Session, texto: str) -> list[ProductoOut]:
    """By code or description, every word of it; an exact code first, then those that can be chosen."""
    palabras = [
        or_(ProductoERP.codigo.icontains(p, autoescape=True), ProductoERP.descripcion.icontains(p, autoescape=True))
        for p in texto.split()
    ]
    consulta = (
        select(ProductoERP.item_id)
        .outerjoin(OdooProducto, OdooProducto.pricing_item_id == ProductoERP.item_id)
        .where(ProductoERP.activo.is_(True), ProductoERP.oculto_por_categoria.is_(False), *palabras)
        .order_by(
            (func.lower(ProductoERP.codigo) == texto.strip().lower()).desc().nulls_last(),
            OdooProducto.odoo_product_id.is_(None),
            ProductoERP.descripcion,
            ProductoERP.item_id,
        )
        .limit(LIMITE)
    )
    return leer_productos(db, db.scalars(consulta).all())


def leer_productos(db: Session, ids: Sequence[int]) -> list[ProductoOut]:
    """These products with their prices of now, in the same order; the ones that do not exist are left out."""
    precios = _precios(db, ids)
    productos = _productos(db, ids)
    for item_id, producto in productos.items():
        producto.precio_gremio, producto.precio_sugerido = precios.get(item_id, (None, None))
    return [productos[i] for i in ids if i in productos]


def _productos(db: Session, item_ids: Iterable[int]) -> dict[int, ProductoOut]:
    """The products by id, without their prices."""
    filas = db.execute(
        select(
            ProductoERP.item_id,
            ProductoERP.codigo,
            ProductoERP.descripcion,
            ProductoERP.marca,
            ProductoERP.iva,
            ProductoERP.activo,
            OdooProducto.odoo_product_id,
        )
        .outerjoin(OdooProducto, OdooProducto.pricing_item_id == ProductoERP.item_id)
        .where(ProductoERP.item_id.in_(set(item_ids)))
    )
    productos = {}
    for fila in filas:
        iva = None if fila.iva is None else _centavos(fila.iva)
        motivo = None
        if not fila.activo:
            motivo = "Está dado de baja"
        elif fila.odoo_product_id is None:
            motivo = "Falta pasarlo a Odoo"
        elif iva not in TASAS_IVA:
            motivo = "Su IVA no se puede facturar: revisalo en el producto"
        productos[fila.item_id] = ProductoOut(
            item_id=fila.item_id,
            codigo=fila.codigo,
            descripcion=fila.descripcion,
            marca=fila.marca,
            iva=iva,
            motivo=motivo,
        )
    return productos


def _precios(db: Session, item_ids: Iterable[int]) -> dict[int, tuple[Optional[Decimal], Optional[Decimal]]]:
    """Tienda's Gremio and Sugerido without IVA, by its own SQL (`construir_orden_precios_derivados`)."""
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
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
    return {
        item_id: tuple(None if p is None else _centavos(p) for p in (gremio, sugerido))
        for item_id, gremio, sugerido in db.execute(consulta)
    }


# --- Drafts ------------------------------------------------------------------------------------------------------


def listar(db: Session, usuario: Usuario) -> PedidosOut:
    """The latest ones this user may see, newest first, and how many there are."""
    condiciones = [VentaPedido.canal == FUERA]
    propio = clientes_alta.vendedor_forzado(db, usuario)
    if propio is not None:
        condiciones.append(VentaPedido.sm_id == propio)
    pedidos = db.scalars(
        select(VentaPedido)
        .where(*condiciones)
        .options(selectinload(VentaPedido.lineas))
        .order_by(VentaPedido.id.desc())
        .limit(LIMITE_LISTA)
    ).all()
    total = db.scalar(select(func.count()).select_from(VentaPedido).where(*condiciones))
    return PedidosOut(total=total, pedidos=_salida(db, pedidos))


def crear(db: Session, usuario: Usuario, datos: PedidoIn) -> PedidoOut:
    pedido = VentaPedido(canal=FUERA, creado_por_usuario_id=usuario.id)
    _llenar(db, usuario, pedido, datos)
    db.add(pedido)
    db.commit()
    return _salida(db, [pedido])[0]


def corregir(db: Session, usuario: Usuario, pedido_id: int, datos: PedidoIn, leido_el: datetime) -> PedidoOut:
    """Replace the content of a draft that is still as `leido_el`. Raises `PedidoNoEncontrado`."""
    pedido = tomar(db, pedido_id)
    propio = clientes_alta.vendedor_forzado(db, usuario)
    if pedido.canal != FUERA or (propio is not None and pedido.sm_id != propio):
        raise VendedorAjeno("Esa venta es de otro vendedor.")
    if pedido.estado != BORRADOR:
        raise CambioAjeno("Esa venta ya no es un borrador: no se puede cambiar.")
    if pedido.actualizado_el != leido_el:
        raise CambioAjeno("Alguien cambió esta venta mientras la tenías abierta. Volvé a abrirla.")
    _llenar(db, usuario, pedido, datos)
    db.commit()
    return _salida(db, [pedido])[0]


def _llenar(db: Session, usuario: Usuario, pedido: VentaPedido, datos: PedidoIn) -> None:
    sm_id = _vendedor(db, usuario, datos.sm_id)
    cliente = leer_cliente(db, datos.pricing_cust_id)
    if cliente is None:
        raise DatosInvalidos("Ese cliente no existe.")
    if cliente.motivo:
        raise DatosInvalidos(f"No se puede elegir ese cliente: {cliente.motivo}.")
    lineas = _lineas(db, datos.lineas)
    pedido.pricing_cust_id = datos.pricing_cust_id
    pedido.sm_id = sm_id
    if pedido.id is not None:
        pedido.lineas.clear()
        db.flush()  # out before the new ones, which have the same numbers
    pedido.lineas.extend(lineas)
    # By hand: a change of only the lines would not touch it, and it is what tells one version from another.
    pedido.actualizado_el = datetime.now(UTC)


def _vendedor(db: Session, usuario: Usuario, sm_id: Optional[int]) -> int:
    try:
        return clientes_alta.elegir_vendedor(db, usuario, sm_id)
    except clientes_alta.AltaError as error:
        if error.codigo == "vendedor_no_permitido":
            raise VendedorAjeno("Solo podés cargar ventas con tu propio vendedor.") from error
        raise DatosInvalidos(error.detail) from error


def _lineas(db: Session, pedidas: list[LineaIn]) -> list[VentaPedidoLinea]:
    """The description and the rate are the product's, never what the screen sent."""
    productos = _productos(db, [linea.item_id for linea in pedidas])
    lineas = []
    for renglon, linea in enumerate(pedidas, start=1):
        producto = productos.get(linea.item_id)
        if producto is None:
            raise DatosInvalidos(f"El producto de la línea {renglon} no existe.")
        descripcion = producto.descripcion or producto.codigo or f"Producto {producto.item_id}"
        if producto.motivo:
            raise DatosInvalidos(f"{descripcion}: {producto.motivo[0].lower()}{producto.motivo[1:]}.")
        lineas.append(
            VentaPedidoLinea(
                renglon=renglon,
                item_id=linea.item_id,
                descripcion=descripcion[:500],
                cantidad=linea.cantidad,
                precio_neto=linea.precio_neto,
                iva=producto.iva,
            )
        )
    return lineas


def _salida(db: Session, pedidos: list[VentaPedido]) -> list[PedidoOut]:
    clientes = _clientes(db, {p.pricing_cust_id for p in pedidos})
    vendedores = cliente_contacto.nombres_vendedores(db, [p.sm_id for p in pedidos])
    item_ids = {linea.item_id for p in pedidos for linea in p.lineas}
    codigos = dict(
        db.execute(select(ProductoERP.item_id, ProductoERP.codigo).where(ProductoERP.item_id.in_(item_ids)))
        .tuples()
        .all()
    )
    usuarios = dict(
        db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.id.in_({p.creado_por_usuario_id for p in pedidos})))
        .tuples()
        .all()
    )
    salida = []
    for p in pedidos:
        lineas = [
            LineaOut(
                item_id=linea.item_id,
                codigo=codigos.get(linea.item_id),
                descripcion=linea.descripcion,
                cantidad=int(linea.cantidad),
                precio_neto=_centavos(linea.precio_neto),
                iva=_centavos(linea.iva),
                subtotal=_centavos(linea.cantidad * _centavos(linea.precio_neto)),
            )
            for linea in p.lineas
        ]
        neto, iva = _totales(lineas)
        salida.append(
            PedidoOut(
                id=p.id,
                estado=p.estado,
                editable=p.estado == BORRADOR,
                cliente=clientes[p.pricing_cust_id],
                vendedor={"sm_id": p.sm_id, "nombre": vendedores.get(p.sm_id)},
                lineas=lineas,
                neto=neto,
                iva=iva,
                total=neto + sum(i.importe for i in iva),
                creado_por=usuarios.get(p.creado_por_usuario_id),
                creado_el=p.creado_el,
                actualizado_el=p.actualizado_el,
            )
        )
    return salida


def _totales(lineas: list[LineaOut]) -> tuple[Decimal, list[IvaOut]]:
    """The figures of the Odoo invoice, to the cent (`utils/ventaFueraPedido.js` shows the same ones while it is typed).

    Odoo keeps two decimals of a price ("Product Price"), so each line is quantity x the rounded price, and the company
    rounds globally (`round_globally`, read 23/12): the IVA of a rate is rounded once, over its whole base."""
    bases: dict[Decimal, Decimal] = defaultdict(Decimal)
    for linea in lineas:
        bases[linea.iva] += linea.subtotal
    iva = [IvaOut(tasa=tasa, importe=_centavos(base * tasa / 100)) for tasa, base in sorted(bases.items())]
    return sum(bases.values(), Decimal(0)), iva
