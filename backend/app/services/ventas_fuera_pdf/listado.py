"""The PDF operations list (vpf-operaciones S2, S3): one row per document with its lines, filters, totals and the
"sin producto" summary by cause, read from the stored lines (their `item_id`, the manual fixes already applied).

Money rules = the Métricas board's (`app.services.ml_daily_metrics.fuera`): a line counts in the cost, Total Gauss
and markup only when it is ARS and has a cost (precio_costo != 0); cost = Costo D (precio_costo x the factor valid at
the document's date, `app.services.costo_d`, default) or precio_costo (`costo='costo'`); Total Gauss = precio - cost; markup (%) = Total Gauss / cost x 100; the
sale (`venta`) is the ARS lines' precio (without VAT); credit notes are negative as stored. `markup` is a percentage
rounded to 2 decimals. Total Gauss and markup are None for a caller without `ventas_fuera.ver_ganancia`. A Tienda
Nube discount line, payment or coupon (`ventas.es_descuento`; owner 09/12: "no tiene costo técnicamente, lo que hace es bajar el
valor de la factura") is "sin costo" (cost None, whatever it stores), its precio counts in Venta and Total Gauss and it
counts no unit, like the board.

Sell out (owner: "Las métricas de ventas por fuera no tienen el sell out, y las operaciones por fuera tampoco lo
tienen, en ambos lados tienen que aparecer..."): each line carries what the allocator credited to it, read with the
Ventas ML reader (`sell_in_out_ventas.montos_por_venta`, canal 'fuera', `venta_ref` = the line id): `sell_out_ars`
(None while a USD row has no rate), `sell_out_usd` (the USD campaigns' part), `sell_out_estimado`, and
`sell_out_pendiente` when a percentage campaign skips it while its base is unknown (`resumen.ventas_esperando_base`;
the screen says so, never 0). The figures WITH it are Métricas' (`board.ConSo`, `costo_si.so`): `total_gauss_sell` =
Total Gauss + sell out and `markup_sell` = `so.markup_con_so`, only on a line inside Total Gauss with a sell out. A
document and the totals add their lines like the board does: the sell out of the lines inside Total Gauss
(`sell_in_out_ventas.sumar`), and `sell_out_pendientes` counts the pending lines. All of it only with `ver_ganancia`.

A shipment tied to a document that charges none (`envios_vinculados.filas`, owner 28/12) is a row of its own after the
lines ("Gastos de envío", `envio_vinculado`): price 0, no unit, its real cost as is. It counts in the cost, Total Gauss
and markup of the document and the totals, never as a line. One only probable counts nothing and asks
(`envio_por_confirmar`).

An invoice that repeats a sale Mercado Libre counts (`ventas_fuera_gbp.ml_reinvoices`) is listed with its figures and its
sale's number (`ml_reinvoice`), and adds to no total.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import String, and_, case, cast, exists, func, literal, or_, select
from sqlalchemy.orm import Session

from app.models.producto import ProductoERP
from app.models.tb_item import TBItem
from app.models.usuario import Usuario
from app.models.venta_fuera_pdf import (
    VentaFueraLineaOverride,
    VentaFueraOperacion,
    VentaFueraOperacionLinea,
)
from app.services.costo_si import so
from app.services import costo_d
from app.services.ml_daily_metrics.fuera import _vendedores_guardados
from app.services.sell_in_out_ventas import MontosVenta, montos_por_venta, sumar
from app.services.sell_out.resumen import ventas_esperando_base
from app.services.ventas_fuera_gbp.vendedores import con_vendedor
from app.services.ventas_fuera_gbp.vigencia import cuenta_en_metricas, vigente
from app.services.ventas_fuera_pdf import envios, envios_vinculados
from app.services.ventas_fuera_pdf.carga import CONDICION_CHEQUE
from app.services.ventas_fuera_pdf.resolucion import causa_sin_producto
from app.services.ventas_fuera_pdf.ventas import (
    DESCUENTOS_SIN_COSTO,
    ENVIOS,
    combo_desglosado,
    es_descuento,
    es_linea_de_envio,
    linea_de_envio,
)

OP = VentaFueraOperacion.__table__
LN = VentaFueraOperacionLinea.__table__
COSTOS = ("costo_d", "costo")
ORDENES = ("fecha_desc", "fecha_asc", "importe_desc", "markup_asc")
CERO = Decimal("0")


@dataclass(frozen=True)
class Filtros:
    desde: date
    hasta: date
    empresas: tuple[str, ...] = ()
    vendedores: tuple[str, ...] = ()
    q: Optional[str] = None
    tipo: Optional[str] = None
    sin_producto: bool = False
    revisar: bool = False
    envio_por_confirmar: bool = False
    # Only the ones that may repeat a Mercado Libre sale, for a person to decide.
    ml_reinvoice_doubt: bool = False
    costo: str = "costo_d"
    page: int = 1
    page_size: int = 50
    sort: str = "fecha_desc"
    # metricas-vendedor-scope S2: the stored seller names the user may see (None: every seller; empty: none), on the
    # documents, totals and options alike (`visibilidad.alcance_vendedor`).
    alcance: Optional[tuple[str, ...]] = None


@dataclass
class Listado:
    total: int
    page: int
    page_size: int
    totales: dict
    facets: dict
    operaciones: list[dict] = field(default_factory=list)


def _factor(costo: str, fecha: Any) -> Any:
    """SQL: the Costo D factor valid at the document's `fecha` (`costo_d`), or 1 on the plain cost."""
    return costo_d.factor_sql(fecha) if costo == "costo_d" else literal(Decimal("1"))


def _num(valor: Any) -> Optional[float]:
    return None if valor is None else float(round(Decimal(valor), 2))


def _markup(total_gauss: Any, costo: Any) -> Optional[float]:
    if total_gauss is None or not costo:
        return None
    return float(round(Decimal(total_gauss) / Decimal(costo) * 100, 2))


CANAL_FUERA = "fuera"
SIN_SELL_OUT = {
    "sell_out_ars": None,
    "sell_out_usd": None,
    "sell_out_estimado": None,
    "total_gauss_sell": None,
    "markup_sell": None,
}


@dataclass
class _SellOut:
    """The page's sell out read once: per line id, what was credited and whether it waits for its base."""

    montos: dict[int, MontosVenta] = field(default_factory=dict)
    pendientes: set[int] = field(default_factory=set)


def _sell_out(db: Session, ids: list[int], desde: date, hasta: date) -> _SellOut:
    return _SellOut(montos_por_venta(db, CANAL_FUERA, ids), ventas_esperando_base(db, CANAL_FUERA, ids, desde, hasta))


def _con_so(montos: Optional[MontosVenta], total_gauss: Any, costo: Any) -> dict:
    """The sell out fields of a line, a document or the totals; `total_gauss` None = outside Total Gauss."""
    if montos is None:
        return dict(SIN_SELL_OUT)
    figuras = dict(SIN_SELL_OUT)
    figuras.update(
        sell_out_ars=_num(montos.sell_out_ars),
        sell_out_usd=_num(montos.sell_out_usd),
        sell_out_estimado=bool(montos.sell_out_estimado),
    )
    if total_gauss is not None and montos.sell_out_ars is not None:
        tg, cost = Decimal(total_gauss), Decimal(costo or 0)
        figuras["total_gauss_sell"] = _num(tg + montos.sell_out_ars)
        ratio = so.markup_con_so(tg + cost, montos.sell_out_ars, cost)
        figuras["markup_sell"] = None if ratio is None else float(round(ratio * 100, 2))
    return figuras


def _contado(ln: Any) -> bool:
    """A line inside Total Gauss and the markup: ARS with a cost (module docstring)."""
    return ln.moneda == "ARS" and Decimal(ln.precio_costo) != 0


def _agrupado(sell: _SellOut, lineas: list) -> tuple[Optional[MontosVenta], int]:
    """A document's or the totals' sell out: its lines inside Total Gauss summed, and how many lines are pending."""
    montos = sumar(sell.montos.get(ln.id) for ln in lineas if _contado(ln))
    return montos, sum(1 for ln in lineas if ln.id in sell.pendientes)


def _agregados(costo: str) -> Any:
    """Per document: lines, units, sale, cost, Total Gauss, sin producto lines and sale, lines to review. A combo
    whose document brings its breakdown is no sale (`combo_desglosado`): it counts as a line and as a line to review,
    never in units, sale, cost or Total Gauss. A discount line (`es_descuento`) has no cost and no unit; its precio
    counts. The shipments tied to a document that charges none (`envios_vinculados.filas`) add their cost, or replace the
    symbolic one of its shipping line (`envios_vinculados.en_lineas`)."""
    venta_linea = ~combo_desglosado(LN)
    ars = and_(LN.c.moneda == "ARS", venta_linea)
    descuento = es_descuento(LN.c.item_id)
    real = envios_vinculados.en_lineas()
    counted = and_(ars, or_(LN.c.precio_costo != 0, descuento, real.c.costo.is_not(None)))
    # A shipping line's cost is what we pay for it: no Costo D factor on it.
    cost = case(
        (descuento, 0),
        (real.c.costo.is_not(None), real.c.costo),
        (es_linea_de_envio(LN.c.item_id, LN.c.articulo), LN.c.precio_costo),
        else_=LN.c.precio_costo * _factor(costo, OP.c.fecha),
    )
    sin_producto = LN.c.item_id.is_(None)
    lineas = (
        select(
            LN.c.operacion_id,
            func.count().label("lineas"),
            func.sum(case((descuento, 0), (venta_linea, LN.c.cantidad), else_=0)).label("unidades"),
            func.sum(case((ars, LN.c.precio), else_=0)).label("venta"),
            func.sum(case((counted, cost), else_=0)).label("costo"),
            func.sum(case((counted, LN.c.precio - cost), else_=0)).label("total_gauss"),
            func.count().filter(sin_producto).label("sin_producto_lineas"),
            func.sum(case((sin_producto, LN.c.precio), else_=0)).label("sin_producto_venta"),
            func.count().filter(LN.c.override_estado == "revisar").label("revisar_lineas"),
        )
        .select_from(LN.join(OP, OP.c.id == LN.c.operacion_id).outerjoin(real, real.c.linea_id == LN.c.id))
        .group_by(LN.c.operacion_id)
        .subquery("vpf_agregados_lineas")
    )
    tied = envios_vinculados.filas()
    envio = (
        select(tied.c.operacion_id, func.sum(tied.c.costo).label("costo"))
        .where(tied.c.linea_id.is_(None))
        .group_by(tied.c.operacion_id)
        .subquery("vpf_agregados_envio")
    )
    costo_envio = func.coalesce(envio.c.costo, 0)
    con_envio = {"costo": lineas.c.costo + costo_envio, "total_gauss": lineas.c.total_gauss - costo_envio}
    return (
        select(*(con_envio[c.name].label(c.name) if c.name in con_envio else c for c in lineas.c))
        .select_from(lineas.outerjoin(envio, envio.c.operacion_id == lineas.c.operacion_id))
        .subquery("vpf_agregados")
    )


def _base(agg: Any) -> tuple[Any, Any]:
    """The documents joined with their figures and with what names their seller, and the seller expression: the seller
    a document counts under (`vendedores.con_vendedor`, one per GBP salesman), as Métricas shows it."""
    return con_vendedor(OP.outerjoin(agg, agg.c.operacion_id == OP.c.id), OP)


def _condiciones(
    f: Filtros, agg: Any, vendedor: Any, *, sin_empresas: bool = False, sin_vendedores: bool = False
) -> list:
    # The operations in force (`vigencia.vigente`): a PDF operation from VIVO_DESDE on is a control.
    condiciones = [OP.c.fecha.between(f.desde, f.hasta), vigente(OP.c.origen, OP.c.fecha)]
    if f.alcance is not None:
        condiciones.append(OP.c.vendedor.in_(f.alcance))
    if f.empresas and not sin_empresas:
        condiciones.append(OP.c.empresa.in_(f.empresas))
    if f.vendedores and not sin_vendedores:
        guardados = _vendedores_guardados(f.vendedores)
        condiciones.append(or_(vendedor.in_(guardados), OP.c.vendedor.in_(guardados)))
    if f.tipo:
        condiciones.append(OP.c.tipo == f.tipo)
    if f.q and f.q.strip():
        patron = f"%{f.q.strip()}%"
        en_lineas = exists().where(
            LN.c.operacion_id == OP.c.id, or_(LN.c.articulo.ilike(patron), LN.c.codigo.ilike(patron))
        )
        condiciones.append(or_(OP.c.cliente.ilike(patron), cast(OP.c.numero, String).ilike(patron), en_lineas))
    if f.sin_producto:
        condiciones.append(func.coalesce(agg.c.sin_producto_lineas, 0) > 0)
    if f.revisar:
        condiciones.append(func.coalesce(agg.c.revisar_lineas, 0) > 0)
    if f.envio_por_confirmar:
        condiciones.append(envios_vinculados.por_confirmar(OP))
    if f.ml_reinvoice_doubt:
        condiciones.append(OP.c.ml_reinvoice["doubt"].astext.is_not(None))
    return condiciones


def _orden(f: Filtros, agg: Any) -> list:
    if f.sort == "fecha_asc":
        return [OP.c.fecha.asc(), OP.c.id.asc()]
    if f.sort == "importe_desc":
        return [OP.c.importe.desc(), OP.c.id.desc()]
    if f.sort == "markup_asc":
        markup = agg.c.total_gauss / func.nullif(agg.c.costo, 0)
        return [markup.asc().nulls_last(), OP.c.id.asc()]
    return [OP.c.fecha.desc(), OP.c.id.desc()]


def listar(db: Session, f: Filtros, ver_ganancia: bool) -> Listado:
    """A page of documents with their lines, the filtered totals and the empresa / vendedor options (each narrowed by
    the other filter, never by its own, like the board's chips)."""
    agg = _agregados(f.costo)
    base, vendedor = _base(agg)
    condiciones = _condiciones(f, agg, vendedor)
    suma = OP.c.counted_in_ml.is_(False)
    listados = db.scalar(select(func.count()).select_from(base).where(*condiciones))
    totales = db.execute(
        select(
            func.count().label("documentos"),
            func.coalesce(func.sum(agg.c.lineas), 0),
            func.coalesce(func.sum(agg.c.unidades), 0),
            func.coalesce(func.sum(agg.c.venta), 0),
            func.coalesce(func.sum(agg.c.costo), 0),
            func.coalesce(func.sum(agg.c.total_gauss), 0),
            func.coalesce(func.sum(agg.c.sin_producto_lineas), 0),
            func.coalesce(func.sum(agg.c.sin_producto_venta), 0),
            func.coalesce(func.sum(agg.c.revisar_lineas), 0),
        )
        .select_from(base)
        .where(*condiciones, suma)
    ).one()
    documentos, lineas, unidades, venta, costo, total_gauss, sp_lineas, sp_venta, revisar = totales
    filas = (
        db.execute(
            select(OP, *(c for c in agg.c if c.name != "operacion_id"), vendedor.label("vendedor_visible"))
            .select_from(base)
            .where(*condiciones)
            .order_by(*_orden(f, agg))
            .limit(f.page_size)
            .offset((f.page - 1) * f.page_size)
        )
        .mappings()
        .all()
    )
    lineas_por_op = _lineas(db, [fila["id"] for fila in filas])
    detalle = _detalle(db, [ln for lns in lineas_por_op.values() for ln in lns], [fila["id"] for fila in filas])
    preguntas = detalle.envios_por_confirmar
    # Sell out: the lines of every filtered document (the totals), the page's among them.
    todas: list = []
    sell = _SellOut()
    if ver_ganancia:
        filtradas = select(OP.c.id).select_from(base).where(*condiciones, suma)
        todas = db.execute(
            select(LN.c.id, LN.c.moneda, LN.c.precio_costo).where(LN.c.operacion_id.in_(filtradas))
        ).all()
        sell = _sell_out(db, [ln.id for ln in todas], f.desde, f.hasta)
    operaciones = []
    for fila in filas:
        lineas_op = lineas_por_op.get(fila["id"], [])
        montos_op, pendientes_op = _agrupado(sell, lineas_op)
        operaciones.append(
            {
                "id": fila["id"],
                "fecha": fila["fecha"],
                # Costo D valid at the document's date, for the manual cost window (ModalEditarCosto).
                "costo_d_factor": float(detalle.factores.factor(fila["fecha"])),
                "empresa": fila["empresa"],
                "vendedor": fila["vendedor_visible"],
                "cliente": fila["cliente"],
                "tipo": fila["tipo"],
                "letra": fila["letra"],
                "punto_venta": fila["punto_venta"],
                "numero": fila["numero"],
                "condicion_venta": fila["condicion_venta"],
                "cheque": (fila["condicion_venta"] or "").upper().startswith(CONDICION_CHEQUE),
                "recargo_financiero": _num(fila["recargo_financiero"]),
                "importe": _num(fila["importe"]),
                "venta": _num(fila["venta"] or CERO),
                "costo": _num(fila["costo"] or CERO),
                "total_gauss": _num(fila["total_gauss"] or CERO) if ver_ganancia else None,
                "markup": _markup(fila["total_gauss"], fila["costo"]) if ver_ganancia else None,
                "sin_producto_lineas": fila["sin_producto_lineas"] or 0,
                "revisar_lineas": fila["revisar_lineas"] or 0,
                **(
                    _con_so(montos_op, fila["total_gauss"] or CERO, fila["costo"])
                    if ver_ganancia
                    else dict(SIN_SELL_OUT)
                ),
                "sell_out_pendientes": pendientes_op,
                "ml_reinvoice": (
                    {
                        "orders": fila["ml_reinvoice"]["orders"],
                        "doubt": fila["ml_reinvoice"]["doubt"],
                        "counted_in_ml": fila["counted_in_ml"],
                    }
                    if fila["ml_reinvoice"]
                    else None
                ),
                "envio_por_confirmar": (
                    {**preguntas[fila["id"]], "costo": _num(preguntas[fila["id"]]["costo"])}
                    if fila["id"] in preguntas
                    else None
                ),
                "lineas": [
                    *(linea_dict(ln, fila["fecha"], detalle, f.costo, ver_ganancia, sell) for ln in lineas_op),
                    *(
                        _linea_envio(envio, ver_ganancia)
                        for envio in detalle.envios_op.get(fila["id"], [])
                        if envio["linea_id"] is None
                    ),
                ],
            }
        )
    montos_total, pendientes_total = _agrupado(sell, todas)
    return Listado(
        total=listados,
        page=f.page,
        page_size=f.page_size,
        totales={
            "documentos": documentos,
            "lineas": int(lineas),
            "unidades": _num(unidades),
            "venta": _num(venta),
            "costo": _num(costo),
            "total_gauss": _num(total_gauss) if ver_ganancia else None,
            "markup": _markup(total_gauss, costo) if ver_ganancia else None,
            "sin_producto_lineas": int(sp_lineas),
            "sin_producto_venta": _num(sp_venta),
            "revisar_lineas": int(revisar),
            **(_con_so(montos_total, total_gauss, costo) if ver_ganancia else dict(SIN_SELL_OUT)),
            "sell_out_pendientes": pendientes_total,
        },
        facets=_facets(db, f, agg),
        operaciones=operaciones,
    )


def _facets(db: Session, f: Filtros, agg: Any) -> dict:
    def opciones(columna: str, **sin: bool) -> list[str]:
        base, vendedor = _base(agg)
        valor = OP.c.empresa if columna == "empresa" else vendedor
        consulta = (
            select(valor).select_from(base).where(*_condiciones(f, agg, vendedor, **sin)).distinct().order_by(valor)
        )
        return list(db.execute(consulta).scalars())

    return {
        "empresas": opciones("empresa", sin_empresas=True),
        "vendedores": opciones("vendedor", sin_vendedores=True),
    }


def _lineas(db: Session, operacion_ids: list[int]) -> dict[int, list[VentaFueraOperacionLinea]]:
    if not operacion_ids:
        return {}
    por_op: dict[int, list[VentaFueraOperacionLinea]] = {}
    for ln in db.execute(
        select(VentaFueraOperacionLinea)
        .where(VentaFueraOperacionLinea.operacion_id.in_(operacion_ids))
        .order_by(VentaFueraOperacionLinea.operacion_id, VentaFueraOperacionLinea.renglon)
    ).scalars():
        por_op.setdefault(ln.operacion_id, []).append(ln)
    return por_op


@dataclass
class _Detalle:
    productos: dict[int, tuple]
    overrides: dict[tuple, tuple]
    # The shipping lines' cost source, for the tooltip (`envios.fuentes`): {linea_id: real / estimado / pendiente}.
    fuentes_envio: dict[int, Optional[str]] = field(default_factory=dict)
    # Costo D by the document's date (app/services/costo_d.py).
    factores: Optional[costo_d.Factores] = None
    # The shipments tied to each document, and the one waiting for an answer (`envios_vinculados.de_operaciones`).
    envios_op: dict[int, list[dict]] = field(default_factory=dict)
    envios_por_confirmar: dict[int, dict] = field(default_factory=dict)

    def envios_de(self, ln: Any) -> list[dict]:
        """The shipments whose real cost the line `ln` takes in place of its own."""
        return [e for e in self.envios_op.get(ln.operacion_id, []) if e["linea_id"] == ln.id]


def _detalle(db: Session, lineas: list[VentaFueraOperacionLinea], operaciones: list[int]) -> _Detalle:
    """The products (description, brand, category) and the manual fixes (with their user's name) of `lineas`, and the
    shipments of `operaciones`, their documents."""
    item_ids = {ln.item_id for ln in lineas if ln.item_id is not None}
    productos: dict[int, tuple] = {}
    if item_ids:
        productos = {
            item_id: (descripcion, marca, categoria)
            for item_id, descripcion, marca, categoria in db.execute(
                select(ProductoERP.item_id, ProductoERP.descripcion, ProductoERP.marca, ProductoERP.categoria).where(
                    ProductoERP.item_id.in_(item_ids)
                )
            ).all()
        }
        faltan = item_ids - set(productos)
        if faltan:
            productos.update(
                (item_id, (descripcion, None, None))
                for item_id, descripcion in db.execute(
                    select(TBItem.item_id, func.min(TBItem.item_desc))
                    .where(TBItem.item_id.in_(faltan))
                    .group_by(TBItem.item_id)
                ).all()
            )
    operacion_ids = {ln.operacion_id for ln in lineas}
    overrides: dict[tuple, tuple] = {}
    if operacion_ids:
        O = VentaFueraLineaOverride
        filas = db.execute(
            select(OP.c.id, O, Usuario.nombre)
            .join(
                O,
                and_(
                    O.origen == OP.c.origen,
                    O.empresa == OP.c.empresa,
                    O.tipo == OP.c.tipo,
                    O.letra == OP.c.letra,
                    O.punto_venta == OP.c.punto_venta,
                    O.numero == OP.c.numero,
                ),
            )
            .outerjoin(Usuario, Usuario.id == O.usuario_id)
            .where(OP.c.id.in_(operacion_ids))
        ).all()
        overrides = {(op_id, o.renglon): (o, nombre) for op_id, o, nombre in filas}
    return _Detalle(
        productos,
        overrides,
        envios.fuentes(db, lineas),
        costo_d.Factores(db),
        *envios_vinculados.de_operaciones(db, operaciones),
    )


def linea_dict(
    ln: VentaFueraOperacionLinea,
    fecha: date,
    detalle: _Detalle,
    costo: str,
    ver_ganancia: bool,
    sell: Optional[_SellOut] = None,
) -> dict:
    """A line as the list shows it; `fecha`: its document's date (the Costo D factor's, given by the caller so no line
    loads its operation); `sell`: the page's sell out (module docstring), read only with `ver_ganancia`."""
    descuento = ln.item_id in DESCUENTOS_SIN_COSTO
    reales = detalle.envios_de(ln)
    precio_costo = sum((e["costo"] for e in reales), CERO) if reales else Decimal(ln.precio_costo)
    counted = (descuento and ln.moneda == "ARS") or _contado(ln) or bool(reales)
    envio = linea_de_envio(ln.item_id, ln.articulo)  # the only ones that take `reales`
    factor = detalle.factores.factor(fecha) if costo == "costo_d" and not envio else Decimal("1")
    costo_linea = CERO if descuento else precio_costo * factor
    tg = Decimal(ln.precio) - costo_linea if counted and ver_ganancia else None
    descripcion, marca, categoria = detalle.productos.get(ln.item_id, (None, None, None))
    override = detalle.overrides.get((ln.operacion_id, ln.renglon))
    sin_producto = ln.item_id is None
    return {
        "id": ln.id,
        "renglon": ln.renglon,
        "codigo": ln.codigo,
        "articulo": ln.articulo,
        "cantidad": _num(ln.cantidad),
        "moneda": ln.moneda,
        "precio": _num(ln.precio),
        "precio_costo": None if descuento else _num(precio_costo),
        "precio_costo_pdf": None
        if descuento
        else _num(ln.precio_costo_pdf if ln.precio_costo_pdf is not None else ln.precio_costo),
        "costo": None if descuento else _num(costo_linea),
        "sin_costo_d": envio,
        "total_gauss": _num(tg),
        "markup": _markup(tg, costo_linea) if tg is not None else None,
        **(_con_so(sell.montos.get(ln.id), tg, costo_linea) if sell is not None else dict(SIN_SELL_OUT)),
        "sell_out_pendiente": sell is not None and ln.id in sell.pendientes,
        "fuente_costo_envio": envios_vinculados.FUENTE if reales else detalle.fuentes_envio.get(ln.id),
        "envios_reales": [{k: e[k] for k in ("shipping_id", "fecha_envio", "via")} for e in reales],
        "item_id": ln.item_id,
        "item_origen": ln.item_origen,
        "producto": descripcion,
        "marca": marca,
        "categoria": categoria,
        "sin_producto": sin_producto,
        "sin_producto_causa": causa_sin_producto(ln.codigo, ln.articulo) if sin_producto else None,
        "override": (
            {
                "estado": override[0].estado,
                "costo_unitario": _num(override[0].costo_unitario),
                "item_id": override[0].item_id,
                "usuario": override[1],
                "updated_at": override[0].updated_at,
            }
            if override
            else None
        ),
    }


def _linea_envio(envio: dict, ver_ganancia: bool) -> dict:
    """The row of a shipment the document does not charge (module docstring), with `linea_dict`'s keys: a negative id
    (no stored line), nothing to correct."""
    return {
        "id": -envio["id"],
        "renglon": None,
        "codigo": None,
        "articulo": envios_vinculados.ARTICULO,
        "cantidad": 0.0,
        "moneda": "ARS",
        "precio": 0.0,
        "precio_costo": _num(envio["costo"]),
        "precio_costo_pdf": None,
        "costo": _num(envio["costo"]),
        "sin_costo_d": True,
        "total_gauss": _num(-envio["costo"]) if ver_ganancia else None,
        "markup": None,
        **SIN_SELL_OUT,
        "sell_out_pendiente": False,
        "fuente_costo_envio": envios_vinculados.FUENTE,
        "envio_vinculado": {k: envio[k] for k in ("shipping_id", "fecha_envio", "via")},
        "item_id": ENVIOS[0],
        "item_origen": None,
        "producto": None,
        "marca": None,
        "categoria": None,
        "sin_producto": False,
        "sin_producto_causa": None,
        "override": None,
    }


def linea_listado(db: Session, ln: VentaFueraOperacionLinea, ver_ganancia: bool, costo: str = "costo_d") -> dict:
    """One line as the list shows it (the answer of the fix endpoints)."""
    fecha = db.execute(select(OP.c.fecha).where(OP.c.id == ln.operacion_id)).scalar_one()
    sell = _sell_out(db, [ln.id], fecha, fecha) if ver_ganancia else None
    # Only a shipping line, a catalogue item or one typed by hand (no product), may take a shipment's cost.
    detalle = _detalle(db, [ln], [ln.operacion_id] if ln.item_id is None or ln.item_id in ENVIOS else [])
    return linea_dict(ln, fecha, detalle, costo, ver_ganancia, sell)


def resumen_sin_producto(
    db: Session, desde: Optional[date], hasta: Optional[date], alcance: Optional[tuple[str, ...]] = None
) -> list[dict]:
    """`[{causa, lineas, venta}]`: the lines without product by why they have none, most sold first (of the
    `alcance` sellers' documents only, when given: S2)."""
    consulta = select(LN.c.codigo, LN.c.articulo, LN.c.precio).select_from(LN.join(OP, OP.c.id == LN.c.operacion_id))
    consulta = consulta.where(LN.c.item_id.is_(None), cuenta_en_metricas(OP.c.origen, OP.c.fecha))
    if alcance is not None:
        consulta = consulta.where(OP.c.vendedor.in_(alcance))
    if desde is not None:
        consulta = consulta.where(OP.c.fecha >= desde)
    if hasta is not None:
        consulta = consulta.where(OP.c.fecha <= hasta)
    causas: dict[str, list] = {}
    for codigo, articulo, precio in db.execute(consulta).all():
        fila = causas.setdefault(causa_sin_producto(codigo, articulo), [0, CERO])
        fila[0] += 1
        fila[1] += precio
    return [
        {"causa": causa, "lineas": n, "venta": _num(venta)}
        for causa, (n, venta) in sorted(causas.items(), key=lambda c: (-c[1][1], c[0]))
    ]


__all__ = ["COSTOS", "ORDENES", "Filtros", "Listado", "linea_listado", "listar", "resumen_sin_producto"]
