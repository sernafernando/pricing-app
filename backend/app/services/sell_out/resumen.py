"""What each sell-out campaign credited, read for the sell-out screen (sell-in-sell-out T7 S5).

Read only. Everything comes from what the allocator already wrote or holds:
- the credited rows (`sell_out_consumos`, `asignacion.recalcular`): lines,
  units and amount in the campaign currency, also per channel;
- the ARS amount: each row's `monto x tc_venta`, rounded to cents half up like
  `tope` rounds amounts, summed (an ARS campaign's rows are already ARS). The
  allocator writes `tc_venta` by the campaign's `tc_modo`, so its rules are not
  repeated here. An `al_cobro` campaign whose rate is not set yet is an
  estimate at the latest BNA (`ars_estimado`). A USD row without its rate
  leaves the ARS amount unknown (None), never a partial sum;
- `pendientes_base`: the percentage sales the rebuild skips while their base
  is unknown, counted with the allocator's own rule (`asignacion.base_desconocida`)
  over the same sales (`alcance`), since the rebuild does not store them;
- `recalculo`, the rebuild state: `recalculando` while the allocator holds the
  campaign's advisory lock, `fallida` when the queue row carries an error
  (`detenida` once it is parked after `queue.MAX_ATTEMPTS`, until something
  queues it again), `en_cola` while queued, else `al_dia`;
- `reparto`, a `monto_total` campaign's split only (T26c): what its shares
  assign, the shares of products with no written row (no sale in the dates:
  "Asignado sin ventas") and the total nobody was given ("Sin asignar"), by
  the allocator's own rule (`reparto.resumen_monto_total`); None amounts when
  the stored shares cannot be split as they stand (`reparto.RepartoInvalido`,
  e.g. a product without VAT on a campaign loaded with VAT), with `motivo`.

The query count is fixed for a whole page, whatever the number of campaigns.

`remanentes` (T26b2, owner: "Está bien que sume al total"): what the
`monto_total` campaigns ending in a period add to the Métricas ML totals with
no sale row to carry it, see its docstring.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.producto import ProductoERP
from app.models.sell_out import SellOutCampana, SellOutConsumo, SellOutDirty
from app.models.tipo_cambio import TipoCambio
from app.services.sell_in.bonos import tasas_bna_por_fecha
from app.services.sell_out import alcance, asignacion, campanas as campanas_service, queue, reparto, tienda_scope
from app.services.sell_out.tope import cents

CANALES = ("ml", "fuera", "tn")

# Two-key advisory locks show the first key as `classid` and the second as `objid`, with `objsubid` 2.
# pg_locks lists the whole cluster, so only this database's locks are this database's campaigns.
_EN_CURSO_SQL = text(
    "SELECT DISTINCT objid FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 2 "
    "AND classid = :ns AND objid = ANY(CAST(:ids AS oid[])) "
    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
)


def _ars(campana: SellOutCampana, monto: Decimal, tc_venta: Optional[Decimal]) -> Optional[Decimal]:
    if campana.moneda == "ARS":
        return monto
    return None if tc_venta is None else cents(Decimal(monto) * Decimal(tc_venta))


def ars_estimado(campana: SellOutCampana) -> bool:
    return campana.moneda == "USD" and campana.tc_modo == "al_cobro" and campana.tipo_cambio is None


# One row's ARS amount in SQL, like `_ars`: NULL for an ARS row (no rate) or a USD row without its rate.
ARS_FILA = func.round(SellOutConsumo.monto * SellOutConsumo.tc_venta, 2)


def monto_ars(
    campana: SellOutCampana, monto: Decimal, montos_ars_fila: Iterable[Optional[Decimal]], sin_tasa: int
) -> Optional[Decimal]:
    """The ARS amount of some of a campaign's rows, from their `monto` sum, their `ARS_FILA` sums and how
    many of them lack `tc_venta`: an ARS campaign's `monto` is already ARS; a row without its rate leaves
    it unknown (None), never a partial sum."""
    if campana.moneda == "ARS":
        return monto
    if sin_tasa:
        return None
    return sum((Decimal(str(x)) for x in montos_ars_fila), Decimal(0))


def _montos(db: Session, campanas: Dict[int, SellOutCampana]) -> Dict[int, Dict[str, tuple]]:
    """`{campana_id: {canal: (lineas, unidades, monto, monto_ars, sin_tasa)}}` in one query."""
    t = SellOutConsumo
    rows = (
        db.query(
            t.campana_id,
            t.canal,
            func.count(),
            func.sum(t.unidades),
            func.sum(t.monto),
            func.sum(ARS_FILA),
            func.count() - func.count(t.tc_venta),
        )
        .filter(t.campana_id.in_(list(campanas)))
        .group_by(t.campana_id, t.canal)
    )
    salida: Dict[int, Dict[str, tuple]] = defaultdict(dict)
    for cid, canal, lineas, unidades, monto, monto_ars, sin_tasa in rows:
        salida[cid][canal] = (int(lineas), int(unidades), Decimal(monto), monto_ars, int(sin_tasa))
    return salida


def _pendientes_base(db: Session, campanas: List[SellOutCampana]) -> Dict[int, int]:
    porcentaje = [c for c in campanas if c.estado == "activa" and c.tipo == "porcentaje"]
    productos = alcance.productos(db, [c.id for c in porcentaje])
    items = {item for alcanzados in productos.values() for item in alcanzados}
    if not items:
        return {}
    desde = min(c.fecha_desde for c in porcentaje)
    scopes = tienda_scope.scopes_de(db, porcentaje)
    ventas = alcance.ventas(
        db, items, desde, max(c.fecha_hasta for c in porcentaje), tienda_scope.necesita_tiendas(scopes.values())
    )
    # A sale its product's costo SI override excludes never gets the campaign, so it is not waiting for its base:
    # the same test the allocator applies before counting (`asignacion.excluida`).
    overrides = asignacion.overrides_de(db, {v.item_id for v in ventas})
    salida: Dict[int, int] = {}
    for c in porcentaje:
        alcanzados = productos.get(c.id, {})
        scope = scopes.get(c.id)
        salida[c.id] = sum(1 for v in ventas if _espera_base(c, v, alcanzados, scope, overrides))
    return salida


def _espera_base(c: SellOutCampana, v: alcance.Venta, alcanzados, scope, overrides) -> bool:
    """`v` is a sale `c` reaches and skips while its base is unknown, with the allocator's own tests (scope,
    `asignacion.base_desconocida`, `asignacion.excluida`)."""
    return (
        v.item_id in alcanzados
        and alcance.en_campana(c, v)
        and tienda_scope.alcanza(scope, v.canal, v.store_id)
        and asignacion.base_desconocida(c, v)
        and not asignacion.excluida(c, v, overrides)
    )


def ventas_esperando_base(db: Session, canal: str, refs: Iterable[int], desde: date, hasta: date) -> Set[int]:
    """Which of the `canal` sales `refs`, dated `desde`..`hasta`, an active percentage campaign skips while their base
    (the cost, or the price) is unknown: their sell out is pending, never 0 (the Operaciones por fuera list). The same
    rule as each campaign's `pendientes_base`; a handful of queries, none when no such campaign overlaps the dates."""
    refs = set(refs)
    if not refs:
        return set()
    porcentaje = (
        db.query(SellOutCampana)
        .filter(
            SellOutCampana.estado == "activa",
            SellOutCampana.tipo == "porcentaje",
            SellOutCampana.fecha_desde <= hasta,
            SellOutCampana.fecha_hasta >= desde,
        )
        .all()
    )
    productos = alcance.productos(db, [c.id for c in porcentaje])
    items = {item for alcanzados in productos.values() for item in alcanzados}
    if not items:
        return set()
    scopes = tienda_scope.scopes_de(db, porcentaje)
    ventas = [
        v
        for v in alcance.ventas(db, items, desde, hasta, tienda_scope.necesita_tiendas(scopes.values()))
        if v.canal == canal and v.venta_ref in refs
    ]
    overrides = asignacion.overrides_de(db, {v.item_id for v in ventas})
    return {
        v.venta_ref
        for c in porcentaje
        for v in ventas
        if _espera_base(c, v, productos.get(c.id, {}), scopes.get(c.id), overrides)
    }


def _recalculos(db: Session, ids: List[int]) -> Tuple[Dict[int, SellOutDirty], set]:
    cola = {d.campana_id: d for d in db.query(SellOutDirty).filter(SellOutDirty.campana_id.in_(ids))}
    en_curso: set = set()
    if db.get_bind().dialect.name == "postgresql":  # the allocator only locks on Postgres
        en_curso = {int(r[0]) for r in db.execute(_EN_CURSO_SQL, {"ns": asignacion.LOCK_NAMESPACE, "ids": ids})}
    return cola, en_curso


def _recalculo(fila: Optional[SellOutDirty], en_curso: bool) -> dict:
    intentos = fila.attempts if fila is not None else 0
    error = fila.last_error if fila is not None else None
    if en_curso:
        estado = "recalculando"
    elif error is not None:
        estado = "fallida"
    elif fila is not None:
        estado = "en_cola"
    else:
        estado = "al_dia"
    return {
        "estado": estado,
        "intentos": intentos,
        "error": error,
        "detenida": intentos >= queue.MAX_ATTEMPTS,
        "encolada_en": fila.enqueued_at if fila is not None else None,
    }


def _montos_totales(
    db: Session, total: List[SellOutCampana], *, todo_el_alcance: bool = False
) -> Tuple[Dict[int, reparto.MontoTotal], Dict[int, set], Dict[int, Dict[int, Optional[Decimal]]]]:
    """`(MontoTotal, products with a written row, reach {item_id: iva})` of each `monto_total` campaign, in at most
    three queries. The reach is read for the campaigns loaded with VAT only (its rates), or for every one with
    `todo_el_alcance`."""
    ids = [c.id for c in total]
    repartos = asignacion.repartos_item(db, total)
    con_alcance = ids if todo_el_alcance else [c.id for c in total if c.monto_incluye_iva]
    ivas = alcance.productos(db, con_alcance) if con_alcance else {}
    con_ventas: Dict[int, set] = defaultdict(set)
    rows = db.query(SellOutConsumo.campana_id, SellOutConsumo.item_id).filter(SellOutConsumo.campana_id.in_(ids))
    for cid, item_id in rows.distinct():
        con_ventas[cid].add(item_id)
    mts = {
        c.id: reparto.MontoTotal(
            Decimal(c.monto_total),
            repartos.get(c.id, {}),
            c.monto_incluye_iva,
            ivas.get(c.id, {}),
            criterio=reparto.criterio_sell_out(c.reparto_criterio),
        )
        for c in total
    }
    return mts, con_ventas, ivas


def _excluidos(db: Session, campanas: List[SellOutCampana], mts: Dict[int, reparto.MontoTotal]) -> Dict[int, Set[int]]:
    """`{campana_id: products with a hand-set share whose costo SI override excludes the campaign on some day of its
    dates}` (owner A3: their share stays "Sin asignar (producto excluido)"). One query, none without hand-set
    shares."""
    manuales = [c for c in campanas if mts[c.id].criterio not in reparto.DINAMICOS and mts[c.id].repartos]
    ventanas = asignacion.overrides_de(db, {i for c in manuales for i in mts[c.id].repartos})
    salida: Dict[int, Set[int]] = defaultdict(set)
    for c in manuales:
        for item_id in mts[c.id].repartos:
            if any(
                v.excluye_campana(c.id, c.tipo)
                and v.desde <= c.fecha_hasta
                and (v.hasta is None or v.hasta > c.fecha_desde)
                for v in ventanas.get(item_id, ())
            ):
                salida[c.id].add(item_id)
    return salida


def _repartos(db: Session, campanas: List[SellOutCampana]) -> Dict[int, dict]:
    """`{campana_id: reparto summary}` of the `monto_total` campaigns, in at most four queries for the page."""
    total = [c for c in campanas if c.tipo == "monto_total"]
    if not total:
        return {}
    mts, con_ventas, ivas = _montos_totales(db, total)
    excluidos = _excluidos(db, total, mts)
    salida = {}
    for c in total:
        try:
            r = reparto.resumen_monto_total(mts[c.id], con_ventas[c.id], excluidos[c.id])
            excluido = sum(reparto.excluidas(mts[c.id], con_ventas[c.id], excluidos[c.id]).values(), Decimal("0.00"))
        # The stored shares cannot be split as they stand; anything else surfaces.
        except reparto.RepartoInvalido as exc:
            if exc.causa == "sin_iva" and exc.item_id not in ivas.get(c.id, {}):
                # No rate because the product left the reach (the rates come from it), not because it has no VAT.
                exc = reparto.RepartoInvalido(str(exc), causa="fuera_de_alcance", item_id=exc.item_id)
            motivo = campanas_service.mensaje_reparto(exc)
            salida[c.id] = {
                "asignado": None,
                "asignado_sin_ventas": None,
                "sin_asignar": None,
                "sin_asignar_excluido": None,
                "motivo": motivo,
            }
            continue
        asignado = cents(Decimal(c.monto_total)) - r["sin_asignar"] - excluido
        salida[c.id] = {"asignado": asignado, **r, "sin_asignar_excluido": excluido, "motivo": None}
    return salida


@dataclass(frozen=True)
class Remanente:
    """`remanentes`' result: the known ARS (`monto_ars`), how many campaigns are left out because their USD amount
    has no rate yet (`pendientes`, never read as 0) and how many are in at an estimated rate (`estimados`)."""

    monto_ars: Decimal
    pendientes: int
    estimados: int

    @property
    def suma(self) -> bool:
        """Whether it adds anything to the totals (a known amount, or one pending or estimated): the ONE test the
        Métricas ML KPIs and the CSV closing line share."""
        return bool(self.monto_ars or self.pendientes or self.estimados)


def _ultima_bna(db: Session) -> Optional[Decimal]:
    fila = (
        db.query(TipoCambio.venta)
        .filter(TipoCambio.moneda == "USD", TipoCambio.venta > 0)
        .order_by(TipoCambio.fecha.desc(), TipoCambio.id.desc())
        .first()
    )
    return Decimal(str(fila[0])) if fila else None


def remanentes(db: Session, desde: date, hasta: date, item_ids: Any = None, *, visibles: Any = None) -> Remanente:
    """What the ACTIVE `monto_total` campaigns whose `fecha_hasta` is in `desde`..`hasta` add to the Métricas ML
    totals with no sale row to carry it (T26b2, S34/S35/S37): once per campaign, its "Asignado sin ventas" plus its
    "Sin asignar", as the panel shows them (a share net of its own product's VAT when loaded with VAT, the
    remainder as loaded, since it is applied to no product), in ARS. A campaign with nothing left adds nothing, and
    needs no rate. A USD amount converts at the rate the allocator would give a sale on `fecha_hasta`
    (`asignacion.tasa_en`: the campaign's own rate, the BNA of that date, or for `al_cobro` without its rate the
    latest BNA, an estimate); with no rate it is pending, never 0. Shares that cannot be split as they stand count
    nothing (the allocator fails the campaign too).

    `item_ids` (a selectable or list of product ids, or None for every product): only the campaigns whose groups
    reach one of them count (the board's filtered products).

    `visibles` (a selectable or list of product ids, or None for a viewer who sees every product: the PM scope): a
    scoped viewer gets only the "Asignado sin ventas" of the products they see, and the "Sin asignar" (it belongs
    to no product) only of a campaign whose whole reach they see.

    Statements: the lookup alone when no campaign matches; else at most nine, whatever the number of campaigns."""
    c = SellOutCampana
    ids_q = select(c.id).where(c.tipo == "monto_total", c.estado == "activa", c.fecha_hasta.between(desde, hasta))
    if item_ids is not None:
        ids_q = ids_q.where(c.id.in_(alcance.campanas_que_alcanzan(db, item_ids).subquery().select()))
    ids = [int(i) for (i,) in db.execute(ids_q)]
    if not ids:
        return Remanente(Decimal("0"), 0, 0)
    campanas = db.query(c).filter(c.id.in_(ids)).order_by(c.id).all()
    mts, con_ventas, alcances = _montos_totales(db, campanas, todo_el_alcance=visibles is not None)
    vistos: Optional[set] = None
    if visibles is not None:
        alcanzados = {i for productos in alcances.values() for i in productos}
        p = ProductoERP
        vistos = (
            set(db.execute(select(p.item_id).where(p.item_id.in_(alcanzados), p.item_id.in_(visibles))).scalars())
            if alcanzados
            else set()
        )
    excluidos = _excluidos(db, campanas, mts)
    montos: Dict[int, Decimal] = {}
    for x in campanas:
        try:
            por_producto = reparto.sin_ventas(mts[x.id], con_ventas[x.id], excluidos[x.id])
            # An excluded product's share is unassigned (owner A3): it counts like "Sin asignar", never as its own.
            sin_asignar = reparto.resumen_monto_total(mts[x.id], con_ventas[x.id], excluidos[x.id])[
                "sin_asignar"
            ] + sum(reparto.excluidas(mts[x.id], con_ventas[x.id], excluidos[x.id]).values(), Decimal("0.00"))
        except reparto.RepartoInvalido:
            continue
        if vistos is None:
            monto = sum(por_producto.values(), Decimal("0.00")) + sin_asignar
        else:
            monto = sum((v for i, v in por_producto.items() if i in vistos), Decimal("0.00"))
            if set(alcances.get(x.id, {})) <= vistos:
                monto += sin_asignar
        if monto:
            montos[x.id] = monto
    usd = [x for x in campanas if x.moneda == "USD" and x.id in montos]
    por_dia = tasas_bna_por_fecha(db, {x.fecha_hasta for x in usd if x.tc_modo == "dia_venta"})
    actual = _ultima_bna(db) if any(x.tc_modo == "al_cobro" and x.tipo_cambio is None for x in usd) else None
    total, pendientes, estimados = Decimal("0"), 0, 0
    for x in campanas:
        if x.id not in montos:
            continue
        monto = montos[x.id]
        if x.moneda == "USD":
            try:
                tasa = asignacion.tasa_en(x, x.fecha_hasta, por_dia.get(x.fecha_hasta), actual)
            except asignacion.SellOutAsignacionError:  # no rate yet
                pendientes += 1
                continue
            monto = cents(monto * tasa)
            estimados += int(ars_estimado(x))
        total += monto
    return Remanente(total, pendientes, estimados)


def resumenes(db: Session, campanas: List[SellOutCampana]) -> Dict[int, dict]:
    """`{campana_id: summary}` for a page of campaigns (module docstring)."""
    por_id = {c.id: c for c in campanas}
    if not por_id:
        return {}
    ids = sorted(por_id)
    montos = _montos(db, por_id)
    pendientes = _pendientes_base(db, campanas)
    cola, en_curso = _recalculos(db, ids)
    repartos = _repartos(db, campanas)
    por_tienda = _usado_por_tienda(db, campanas)
    salida = {}
    for cid, c in por_id.items():
        canales = montos.get(cid, {})
        lineas = sum(x[0] for x in canales.values())
        unidades = sum(x[1] for x in canales.values())
        monto = sum((x[2] for x in canales.values()), Decimal(0))
        salida[cid] = {
            "lineas": lineas,
            "unidades": unidades,
            "monto": monto,
            "monto_ars": monto_ars(c, monto, (x[3] for x in canales.values()), sum(x[4] for x in canales.values())),
            "ars_estimado": ars_estimado(c),
            **_restantes(c, unidades, monto, por_tienda.get(cid)),
            "por_canal": [
                {"canal": canal, "lineas": canales[canal][0], "unidades": canales[canal][1], "monto": canales[canal][2]}
                for canal in CANALES
                if canal in canales
            ],
            "pendientes_base": pendientes.get(cid, 0),
            "recalculo": _recalculo(cola.get(cid), cid in en_curso),
        }
        if cid in repartos:
            salida[cid]["reparto"] = repartos[cid]
    return salida


class _PorTienda(NamedTuple):
    contadores: Set[tienda_scope.TargetKey]
    unidades: Dict[tienda_scope.TargetKey, int]
    monto: Dict[tienda_scope.TargetKey, Decimal]


def _usado_por_tienda(db: Session, campanas: List[SellOutCampana]) -> Dict[int, _PorTienda]:
    """What each capped campaign with a per-store cap credited per counter (`tienda_scope.contadores`); no query
    without one."""
    capadas = [c for c in campanas if c.tope_unidades is not None or c.tope_monto is not None]
    scopes = {cid: s for cid, s in tienda_scope.scopes_de(db, capadas).items() if tienda_scope.por_tienda(s)}
    if not scopes:
        return {}
    t = SellOutConsumo
    usados = tienda_scope.usado_por_contador(db, (t.campana_id, t.canal, t.venta_ref, t.unidades, t.monto), scopes)
    activas = tienda_scope.tiendas_activas(db) if any(s.todas_tiendas for s in scopes.values()) else set()
    salida = {cid: _PorTienda(tienda_scope.contadores(s, activas), *usados[cid]) for cid, s in scopes.items()}
    return salida


def _restantes(c: SellOutCampana, unidades: int, monto: Decimal, por_tienda: Optional[_PorTienda]) -> dict:
    """What each cap has left. Shared: the cap minus what the campaign credited. Per store: how much more it can
    still credit between every store and channel (`tienda_scope.restante`), never below zero."""
    if por_tienda is None:
        return {
            "tope_unidades_restantes": None if c.tope_unidades is None else c.tope_unidades - unidades,
            "tope_monto_restante": None if c.tope_monto is None else Decimal(c.tope_monto) - monto,
            "tope_por_tienda": False,
        }
    return {
        "tope_unidades_restantes": None
        if c.tope_unidades is None
        else tienda_scope.restante(c.tope_unidades, dict(por_tienda.unidades), por_tienda.contadores, 0),
        "tope_monto_restante": None
        if c.tope_monto is None
        else tienda_scope.restante(Decimal(c.tope_monto), por_tienda.monto, por_tienda.contadores, Decimal(0)),
        "tope_por_tienda": True,
    }


def serializar(db: Session, campanas: List[SellOutCampana]) -> List[dict]:
    """The campaigns as the API returns them: `campanas.serializar` plus each one's `resumen`."""
    por_id = resumenes(db, campanas)
    return [{**fila, "resumen": por_id[c.id]} for c, fila in zip(campanas, campanas_service.serializar(db, campanas))]


def consumos(db: Session, campana: SellOutCampana, *, page: int = 1, page_size: int = 50) -> Tuple[List[dict], int]:
    """One page of a campaign's credited lines, in sale order, and their total. A return inside the
    campaign is already netted into the row of the sale it returns (fewer units), as the allocator
    stores it: there are no negative rows."""
    t, p = SellOutConsumo, ProductoERP
    query = db.query(t).filter(t.campana_id == campana.id)
    total = query.count()
    rows = (
        db.query(t, p.codigo, p.descripcion)
        .outerjoin(p, p.item_id == t.item_id)
        .filter(t.campana_id == campana.id)
        .order_by(t.fecha_venta, t.canal, t.venta_ref)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return [
        {
            "id": x.id,
            "canal": x.canal,
            "venta_ref": x.venta_ref,
            "fecha_venta": x.fecha_venta,
            "item_id": x.item_id,
            "codigo": codigo,
            "descripcion": descripcion,
            "unidades": x.unidades,
            "monto": x.monto,
            "tc_venta": x.tc_venta,
            "monto_ars": _ars(campana, x.monto, x.tc_venta),
        }
        for x, codigo, descripcion in rows
    ], total
