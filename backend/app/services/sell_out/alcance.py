"""Which sales a sell-out campaign reaches (sell-in-sell-out T7 S2).

Products: a campaign reaches every `productos_erp` row matched by a filter row
(`offset_grupo_filtros`) of any of its groups. Within a row the fields that are
set (`marca`, `categoria`, `subcategoria_id`, `item_id`; NULL, '' or 0 is
unset, like the legacy offsets) must ALL match, exactly; a product matching ANY
row is reached. A row with nothing set reaches nothing (fail-closed: the API
refuses it, a stray one must not reach the whole catalog).

Sales: every channel, all app-owned (`ml_sale_lines`, the ventas por fuera PDF
lines (`fuera`, VPF T4: never the GBP sync), `ventas_tienda_nube_metricas`; ERP
independence, owner 2026-10-17), read the way the sell-in allocation reads them
(`sell_in.costing`): ML `item_row_id`, `day`, `qty`; fuera / TN `it_transaction`
(the PDF line id), the UTC date of `fecha_venta` and `signo *
cantidad`, a return's original sale resolved by `costing.resolver_objetivos`. A sale
belongs to a campaign when it is dated inside its inclusive range, and so does a
return: only a return dated inside it frees units (`tope.asignar`). A return
dated after the end keeps the credit of its sale (owner, 2026-10-21: "si el
producto se devuelve después del cierre de la campaña computa como venta").
Every campaign has an end (`fecha_hasta` is NOT NULL).

Each sale also carries, per unit and in ARS, what a percentage campaign needs,
as recorded ON THE SALE (never the current `productos_erp.costo`); None when
unknown:
- cost without VAT: ML `mcosto / qty` (the line's share of the order's frozen
  cost of goods; 0 means unknown), fuera / TN `costo_total / units` (fuera: Costo D,
  'Precio Costo' x the dated Costo D factor, owner L14);
- price: ML `gross / qty` (unit price x qty, WITH VAT; 0 means unknown: an
  unsettled or non-ARS order), fuera / TN `monto_total / units` (without VAT).

Combos (owner, 2026-11-05: "cuenta para sus campañas de sell out. En una campaña por % de precio, a la notebook le
toca la parte del precio del combo proporcional a su costo dentro del combo."): a sale or return of a combo is read
as one of each component, `qty x cantidad` units under the component's `item_id` and the sale's own `venta_ref`, its
unit price and cost being the combo line's amount split by the component's share (`combos.ventas.Parte.peso`,
to the cent: `combos.ventas.repartir`) over the component's units. The
combo itself is never a sale of its own (never twice), and with the bill of materials unsynced this refuses
(`CombosNoSincronizados`). A PC is the exception (`combos.pcs`, L-owner-2): its sale is its own, for its own campaigns
and cost bonuses, never its components'.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import Integer, String, and_, cast, func, literal, or_, select, union_all
from sqlalchemy.orm import Session

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado as Pub
from app.models.ml_sale_line import MlSaleLine
from app.models.offset_grupo_filtro import OffsetGrupoFiltro
from app.models.producto import ProductoERP
from app.models.sell_out import SellOutCampana, SellOutCampanaGrupo
from app.services.combos.ventas import Parte, partes_de_combos, repartir, unidades_de
from app.services.ventas_fuera_pdf.costo_erp import lineas_de_combo_desglosado
from app.services.ventas_fuera_pdf.ventas import CANAL as CANAL_FUERA
from app.services.sell_in.costing import VENTAS_FACTURADAS, resolver_objetivos, unidades_firmadas, utc_date


@dataclass(frozen=True)
class Venta:
    canal: str
    venta_ref: int
    item_id: int
    fecha: date
    unidades: int  # negative: a return
    objetivo: Optional[Tuple[str, int]] = None  # a return's original sale, when resolved
    costo_unit: Optional[Decimal] = None  # ARS, without VAT
    precio_unit: Optional[Decimal] = None  # ARS; with VAT when `precio_con_iva`
    precio_con_iva: bool = False
    # ML only: current official store of the publication (`mla`); None = sin_tienda / unknown / fuera|tn
    store_id: Optional[int] = None
    # fuera only: the customer (`VentasPdf.cust_id`); a return without target frees only its sales (`tope`, 4a)
    cliente: Optional[str] = None


def stores_por_mla(db: Session, mlas: Set[str]) -> Dict[str, Optional[int]]:
    """Current `mlp_official_store_id` per MLA (latest publicado row for that publication id): the store a sale is
    credited under. The allocators, the cost lines and the markup context all read it here. An MLA with no row, or
    a row with no store, is sin_tienda (None). A failing read raises: the allocators write only the difference, so
    an empty map would silently drop the credits of every store-scoped tactical."""
    if not mlas:
        return {}
    tienda = ultima_tienda(list(mlas))
    rows = db.query(tienda.c.mla, tienda.c.store_id)
    return {str(mla): (int(store) if store is not None else None) for mla, store in rows}


def ultima_tienda(mlas: Any) -> Any:
    """`(mla, store_id)` of each MLA among `mlas` (a list, or a select of them): its latest publicado row's store
    (`stores_por_mla`). A subquery, so a read can group by the store in SQL (`tienda_scope.usado_por_contador`)."""
    latest = (
        select(func.max(Pub.mlp_id).label("mlp_id"))
        .where(Pub.mlp_publicationID.isnot(None), Pub.mlp_publicationID.in_(mlas))
        .group_by(Pub.mlp_publicationID)
        .subquery()
    )
    return (
        select(Pub.mlp_publicationID.label("mla"), Pub.mlp_official_store_id.label("store_id"))
        .join(latest, Pub.mlp_id == latest.c.mlp_id)
        .subquery()
    )


def _positivo(x: Decimal) -> bool:
    return x > 0


def _no_negativo(x: Decimal) -> bool:
    return x >= 0


def _por_unidad(total, unidades: int, conocido) -> Optional[Decimal]:
    return Decimal(total) / unidades if total is not None and conocido(Decimal(total)) else None


def _texto(columna, producto):
    return or_(func.coalesce(columna, "") == "", producto == columna)


def _numero(columna, producto):
    return or_(func.coalesce(columna, 0) == 0, producto == columna)


def filtro_alcanza(f=OffsetGrupoFiltro, p=ProductoERP):
    """A group filter row reaches a product: every field the row sets matches it (an empty row reaches nothing)."""
    algo = or_(
        func.coalesce(f.marca, "") != "",
        func.coalesce(f.categoria, "") != "",
        func.coalesce(f.subcategoria_id, 0) != 0,
        func.coalesce(f.item_id, 0) != 0,
    )
    return and_(
        algo,
        _texto(f.marca, p.marca),
        _texto(f.categoria, p.categoria),
        _numero(f.subcategoria_id, p.subcategoria_id),
        _numero(f.item_id, p.item_id),
    )


def _alcanzados(db: Session, *columnas):
    """`columnas` over every (campaign, product) pair a filter row of the campaign's groups reaches."""
    f, p = OffsetGrupoFiltro, ProductoERP
    return (
        db.query(*columnas)
        .select_from(SellOutCampanaGrupo)
        .join(f, f.grupo_id == SellOutCampanaGrupo.grupo_id)
        .join(p, filtro_alcanza(f, p))
    )


def productos_de_grupo(db: Session, grupo_id: int, item_ids: Iterable[int]) -> set[int]:
    """Which of `item_ids` an existing group reaches, with the same rule as a campaign linked to it (read-only: the
    offsets migration's dry run checks a group before any campaign exists)."""
    ids = list(item_ids)
    if not ids:
        return set()
    f, p = OffsetGrupoFiltro, ProductoERP
    rows = db.query(p.item_id).join(f, filtro_alcanza(f, p)).filter(f.grupo_id == grupo_id, p.item_id.in_(ids))
    return {i for (i,) in rows.distinct()}


def productos_por_grupo(db: Session) -> Dict[int, int]:
    """`{grupo_id: products reached}` of every group, with the same rule as a campaign linked to it, in ONE query
    (the Grupos panel's preview); a group reaching nothing is absent."""
    f, p = OffsetGrupoFiltro, ProductoERP
    rows = db.query(f.grupo_id, func.count(func.distinct(p.item_id))).join(p, filtro_alcanza(f, p)).group_by(f.grupo_id)
    return {grupo_id: total for grupo_id, total in rows}


def productos_con_cambio(
    db: Session, grupo_id: int, agregar: Optional[Dict[str, Any]] = None, quitar_filtro_id: Optional[int] = None
) -> int:
    """How many products the group would reach with one filter row added (`agregar`: marca / categoria /
    subcategoria_id / item_id) and/or one removed, with the same rule as a campaign linked to it and without
    writing anything (the Grupos panel asks before a change re-queues active campaigns)."""
    f, p = OffsetGrupoFiltro, ProductoERP
    existentes = select(
        f.marca.label("marca"),
        f.categoria.label("categoria"),
        f.subcategoria_id.label("subcategoria_id"),
        f.item_id.label("item_id"),
    ).where(f.grupo_id == grupo_id)
    if quitar_filtro_id is not None:
        existentes = existentes.where(f.id != quitar_filtro_id)
    filas = existentes
    if agregar is not None:
        nueva = select(
            cast(literal(agregar.get("marca")), String).label("marca"),
            cast(literal(agregar.get("categoria")), String).label("categoria"),
            cast(literal(agregar.get("subcategoria_id")), Integer).label("subcategoria_id"),
            cast(literal(agregar.get("item_id")), Integer).label("item_id"),
        )
        filas = union_all(existentes, nueva)
    propuestas = filas.subquery("propuestas")
    total = (
        db.query(func.count(func.distinct(p.item_id))).select_from(propuestas).join(p, filtro_alcanza(propuestas.c, p))
    )
    return total.scalar() or 0


def campanas_que_alcanzan(db: Session, item_ids: Any):
    """The ids of the campaigns whose groups reach one of `item_ids` (a list or a selectable of product ids), as an
    unexecuted query (a caller filters on it), with the same rule as `productos`."""
    return _alcanzados(db, SellOutCampanaGrupo.campana_id).filter(ProductoERP.item_id.in_(item_ids))


def productos(db: Session, campana_ids: Iterable[int]) -> Dict[int, Dict[int, Optional[Decimal]]]:
    """`{campana_id: {item_id: iva_pct}}` of the given campaigns, in ONE query; a campaign
    reaching nothing is absent."""
    ids = sorted({int(i) for i in campana_ids})
    if not ids:
        return {}
    p = ProductoERP
    rows = (
        _alcanzados(db, SellOutCampanaGrupo.campana_id, p.item_id, p.iva)
        .filter(SellOutCampanaGrupo.campana_id.in_(ids))
        .distinct()
    )
    salida: Dict[int, Dict[int, Optional[Decimal]]] = defaultdict(dict)
    for campana_id, item_id, iva in rows:
        salida[campana_id][item_id] = Decimal(str(iva)) if iva is not None else None
    return dict(salida)


def campanas_por_venta(db: Session, ventas: Iterable[Tuple[int, date]]) -> Set[int]:
    """The ACTIVE campaigns reaching some `(item_id, fecha)` sale inside their range, in ONE query
    over the sales' products and overall dates (sell-out queue fan-out, T7 S3)."""
    return set().union(*campanas_por_item(db, ventas).values())


def campanas_por_item(db: Session, ventas: Iterable[Tuple[int, date]]) -> Dict[int, Set[int]]:
    """`{item_id: campaign ids}`: `campanas_por_venta` keeping which product each campaign reaches
    (an item none reaches is absent). ONE query."""
    ventas = set(ventas)
    if not ventas:
        return {}
    return campanas_de_filas(consulta_campanas_por_item(db, ventas), ventas)


def consulta_campanas_por_item(db: Session, ventas: Set[Tuple[int, date]]):
    """`campanas_por_item`'s query, unexecuted (a caller may run it together with another one): `(campana_id,
    item_id, fecha_desde, fecha_hasta)` rows of the active campaigns reaching the items around their dates.
    `ventas` must not be empty."""
    c, g = SellOutCampana, SellOutCampanaGrupo
    return (
        _alcanzados(db, c.id, ProductoERP.item_id, c.fecha_desde, c.fecha_hasta)
        .join(c, c.id == g.campana_id)
        .filter(
            c.estado == "activa",
            ProductoERP.item_id.in_(sorted({item for item, _ in ventas})),
            c.fecha_desde <= max(dia for _, dia in ventas),
            c.fecha_hasta >= min(dia for _, dia in ventas),
        )
        .distinct()
    )


def campanas_de_filas(rows, ventas: Set[Tuple[int, date]]) -> Dict[int, Set[int]]:
    """`campanas_por_item`'s result from its query's rows."""
    fechas: Dict[int, Set[date]] = defaultdict(set)
    for item, dia in ventas:
        fechas[item].add(dia)
    salida: Dict[int, Set[int]] = defaultdict(set)
    for cid, item, desde, hasta in rows:
        if any(desde <= dia <= hasta for dia in fechas[item]):
            salida[item].add(cid)
    return dict(salida)


def en_campana(campana: SellOutCampana, venta: Venta) -> bool:
    """Sales and returns alike: inside the campaign's inclusive range (module docstring)."""
    return campana.fecha_desde <= venta.fecha <= campana.fecha_hasta


def ventas(db: Session, item_ids: Set[int], desde: date, hasta: date, con_tiendas: bool = True) -> List[Venta]:
    """The sales and returns of `item_ids` dated `desde`..`hasta`, every channel: one query per
    channel plus one per channel with returns (their original sales). `con_tiendas` False skips the official-store
    lookup (`store_id` stays None) when no scope reads it (`tienda_scope.necesita_tiendas`)."""
    if not item_ids:
        return []
    combos = partes_de_combos(db, item_ids, pc_entidad=True)  # a PC sells as itself (`combos.pcs`)
    ids = sorted(set(item_ids) | set(combos))
    ml_rows = list(
        db.query(
            MlSaleLine.item_row_id,
            MlSaleLine.product,
            MlSaleLine.day,
            MlSaleLine.qty,
            MlSaleLine.gross,
            MlSaleLine.mcosto,
            MlSaleLine.mla,
        ).filter(MlSaleLine.product.in_(ids), MlSaleLine.day.between(desde, hasta), MlSaleLine.qty > 0)
    )
    stores = stores_por_mla(db, {mla for *_, mla in ml_rows}) if con_tiendas else {}
    salida = [
        Venta(
            "ml",
            ref,
            item_id,
            dia,
            int(qty),
            costo_unit=_por_unidad(mcosto, qty, _positivo),
            precio_unit=_por_unidad(gross, qty, _positivo),
            precio_con_iva=True,
            store_id=stores.get(mla),
        )
        for ref, item_id, dia, qty, gross, mcosto, mla in ml_rows
    ]
    inicio = datetime.combine(desde, time(0), tzinfo=timezone.utc)
    fin = datetime.combine(hasta, time.max, tzinfo=timezone.utc)
    for canal, model in VENTAS_FACTURADAS:
        rows = db.query(
            model.it_transaction,
            model.item_id,
            model.fecha_venta,
            model.signo,
            model.cantidad,
            model.cust_id,
            model.monto_total,
            model.costo_total,
        ).filter(
            model.item_id.in_(ids),
            model.fecha_venta >= inicio,
            model.fecha_venta <= fin,
        )
        rows = list(rows)
        # fuera: a combo whose document brings its breakdown counts no units, its components do (4b, like costing).
        desglosadas = (
            lineas_de_combo_desglosado(db, [r[0] for r in rows if r[1] in combos]) if canal == CANAL_FUERA else set()
        )
        devoluciones = []
        for ref, item_id, fecha, signo, cantidad, cust_id, monto, costo in rows:
            if ref in desglosadas:
                continue
            unidades = unidades_firmadas(signo, cantidad)
            cliente = cust_id if canal == CANAL_FUERA else None
            if unidades > 0:
                costo_unit = _por_unidad(costo, unidades, _positivo)
                precio_unit = _por_unidad(monto, unidades, _no_negativo)
                salida.append(
                    Venta(
                        canal, ref, item_id, utc_date(fecha), unidades, None, costo_unit, precio_unit, cliente=cliente
                    )
                )
            elif unidades < 0:
                devoluciones.append((ref, item_id, utc_date(fecha), unidades, cust_id))
        objetivos = resolver_objetivos(db, model, devoluciones)
        for ref, item_id, fecha, unidades, cust_id in devoluciones:
            objetivo = objetivos.get(ref)
            cliente = cust_id if canal == CANAL_FUERA else None
            salida.append(
                Venta(canal, ref, item_id, fecha, unidades, (canal, objetivo) if objetivo else None, cliente=cliente)
            )
    return [suya for venta in salida for suya in _de_componentes(venta, combos, item_ids)]


def _de_componentes(venta: Venta, combos: Dict[int, List[Parte]], item_ids: Set[int]) -> List[Venta]:
    """A combo's sale as its components' sales among `item_ids` (module docstring); a plain product's sale as is."""
    if venta.item_id not in combos:
        return [venta] if venta.item_id in item_ids else []
    partes = combos[venta.item_id]
    unidades = [unidades_de(venta.unidades, p) for p in partes]
    costos = _por_componente(venta.costo_unit, venta.unidades, partes, unidades)
    precios = _por_componente(venta.precio_unit, venta.unidades, partes, unidades)
    return [
        replace(venta, item_id=p.componente, unidades=suyas, costo_unit=costo, precio_unit=precio)
        for p, suyas, costo, precio in zip(partes, unidades, costos, precios)
        if p.componente in item_ids
    ]


def _por_componente(
    valor: Optional[Decimal], unidades: int, partes: List[Parte], suyas: List[int]
) -> List[Optional[Decimal]]:
    """Each component's unit value: the combo line's amount (`valor` x `unidades`) split by `combos.ventas.repartir`,
    so the components' amounts add up to the line's to the cent, over the component's own units."""
    if valor is None:
        return [None] * len(partes)
    montos = repartir(valor * abs(unidades), partes)
    return [monto / abs(n) for monto, n in zip(montos, suyas)]
