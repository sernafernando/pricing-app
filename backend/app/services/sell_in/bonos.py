"""Bonus reconcile (sell-in-sell-out T3c-3, scopes and % in T3e-2).

A bonus (`SellInBonoMarca`) pays on the INVOICED units of the items it reaches
(owner 2026-10-19: "es sobre lo facturado, no importa lo recibido"; invoiced
100 with a credit note of 10 pays "sobre 90") on every Compras operation whose
supplier invoice date (`pedidos_compra.fecha_factura`) falls in its range.
Its `alcance` says which items it reaches: its brand (`productos_erp.marca`,
exact, like the list's brand filter), its category (`productos_erp.categoria`,
exact), its models (`sell_in_bono_items`, of any brand) or every line of ONE
operation (`pedido_id`, whatever its invoice date: an invoice bonus's range follows its invoice, `_seguir_factura`). Lines
whose item is not in the catalog are never read. Its `tipo` says how much:
`monto_unit` per unit, or `porcentaje` of each line's invoiced net
(`pedido_compra_lineas_facturadas.importe_neto`, net of credit notes).
A model of a models bonus may carry its own `monto_unit` or `porcentaje`
(`sell_in_bono_items`, T23a: legacy grouped offsets), which replaces the
bonus's for that model; the others take the bonus's.

An invoice bonus may carry an item list (sell in factura items, design §3: `sell_in_bono_items` +
`sell_in_bono_grupos`). With no rows it reaches its whole invoice with its own value, as before. With rows it reaches
ONLY its listed items (Q4, owner L3 "opción 2": an invoiced item with no row gets nothing, no cap, no costo SI, and is
reported by `items_sin_cargar` as "Ítem nuevo sin cargar"), each paid by its own kind, whatever the bonus's `tipo`:
its own % or amount per unit, its group's % or amount per unit, its share of its group's total (split among the
group's invoiced items by the group's criterion, `sell_out.criterio`: `iguales` / `costo` fixed shares, costs at the
latest BNA rate; `unidades` = invoiced units; a later invoice with more units re-splits the same total), or the
bonus's value (a row with no value); a `sin_descuento` row is left out. A group's total uses no cap (the total is its
cap) and is not cut by an earlier non-acumulable bonus; every other line does both.

Every line written carries its effective % of the invoiced net (`sell_in_compra_items.porcentaje`): its own % for a %
line, else `monto_asignado / (cantidad x costo_base_unit) x 100` (costo SI's own formula for an amount), which costo
SI reads first (`costo_si.fuentes.sell_ins_compras`): a purchase mixing kinds, and a models bonus's own % per model,
reach the cost item by item.

It is applied by itself (owner: "los pedidos se tienen que aplicar solos a esa
marca"): `reconciliar` keeps ONE sell-in purchase per (bonus,
operation) in step with the rules below. The full reconcile script runs it
for every bonus; the queue's consumer (the `sell_in.bono` worker, shipped on
its own) runs it for every queued change (`bono_queue`).

Desired state of a pair, recomputed from scratch on every call:

- it applies when the bonus is `activa`, the operation exists, is not
  `cancelado`/`rechazado`, has an invoice date inside the bonus's inclusive
  range (an invoice bonus: any invoice date), and has invoiced units (`pedido_compra_lineas_facturadas`, net of
  credit notes) of items the bonus reaches;
- then its purchase holds one line per such item: `cantidad` = invoiced units,
  `monto_asignado` = units x `monto_unit` (`formula = 'por_unidad'`) or the %
  of the line's invoiced net, half up to cents (`tipo = 'porcentaje'`,
  `formula = 'manual'`, like a % sell in loaded by hand; a line whose share is
  0 is left out), in the bonus's currency for an amount per unit and in the invoice's currency for a %
  (`_moneda_compra`: a % has no currency, owner L38; the bonus's when the lines mix currencies or the bonus has a
  money cap), dated the invoice date
  (`cuenta_desde = 'compra'`), of the operation's supplier, linked to the
  operation (`sell_in_compra_pedidos`), authored by the
  bonus's author;
- a USD purchase converts at the operation's own rate (`pedidos_compra.tipo_cambio`,
  the effective rate the Compras module keeps), like every sell in (owner
  2026-10-17: the purchase's own rate). An operation without one (an ARS
  operation) takes the BNA rate of its invoice date (`tipo_cambio`, USD venta,
  the latest on or before it). With no rate at all the pair FAILS
  (`ReconcileResult.fallidas`) and is left as it was: never a guessed rate.
  A % line invoiced in a currency other than the purchase's (lines that mix
  currencies, a money cap) converts its share at that same rate; a line whose invoiced net mixes currencies (`importe_neto` NULL) fails
  the pair too.

A bonus may carry ONE cap shared by every product and operation it reaches (T24, owner 2026-10-28: "muchos
rebates aplican a un tope conjunto"): `tope_unidades` (invoiced units) and/or `tope_monto` (in the bonus's
currency). It is allocated the way sell out allocates a campaign's cap, by the same function
(`sell_out.tope.asignar`): the bonus's desired lines, each with the amount computed above, go in invoice order
(`fecha_factura`, operation id, item id); the line that crosses the cap keeps only the units left (with a money
cap, the units needed to cover the money left, its amount capped at it), later lines get nothing, and an operation
left with nothing has no purchase. A capped bonus's operations depend on each other, so any call that looks at
one of them looks at all of them (`_pares`) and the allocation is rebuilt from scratch: an edit, a cancelled
operation or a credit note frees the cap for the later ones. So does a deleted operation: voiding its orphan
purchase recomputes the bonus's other operations. When an operation of a capped bonus FAILS, the
bonus's later operations are left as they were too (reported in `fallidas`): their share is unknown.

`acumulable` (T27b, S36, owner: "agregaselo"), sell out's meaning (`sell_out.asignacion`): bonuses on the same
product and operation stack unless one of them is not acumulable; then the one with the lower id takes precedence
and the other takes only the invoiced units it left. Bonuses go in id order; each records which of a line's invoiced
units it took (the lowest free ones), and a later bonus's line starts without those of every earlier bonus it does
not stack with (`tope.asignar`'s `ocupadas`), then its own cap applies. A line left with part of its units gets that
share of its amount; one left with none drops out, and an operation left with nothing has no purchase. So two
acumulable bonuses both pay every unit, and a third acumulable one after an exclusive one pays only the units the
exclusive one left. The bonuses sharing an operation with a non-acumulable one depend on each other, so any call
that looks at that operation looks at all of them (`_pares`); a pair whose earlier exclusive bonus FAILS on that
operation is left as it was too.

Writes, set against what is stored:

- no purchase and it applies → created (audit `SELL_IN_COMPRA_CREADA` per line);
- a purchase and it no longer applies → voided once (`SELL_IN_COMPRA_ANULADA`);
- a purchase and it applies with different units, amounts, dates, rate,
  supplier or estado → updated IN PLACE (a voided one is reactivated: the pair
  keeps one purchase for good), lines added, changed or removed, and one audit
  row with the lines before and after (`SELL_IN_COMPRA_BONO_ACTUALIZADA`);
- otherwise nothing: a re-run writes nothing.

A line's `costo_base_unit` (the screen's "Costo antes") is the invoice unit price (owner L38, sell in incident
2026-11-24: "te entran 200 unidades con un descuento del 1% son 200 unidades con un costo más barato que el de la
factura"): the line's invoiced net over its invoiced units, in the purchase currency (converted at the pair's rate
when the invoice is in the other one), so "Costo después" (`compras.serializar`) is that price less the line's unit
sell in. A line with no single-currency invoiced net yet takes the product's cost, frozen. It is set when a line is
written or changed; a line that stays is never rewritten (stored rows are fixed only by a reviewed data fix).

A write no longer allocates sales to the purchases (sell-in-costo-si T5 PR A:
costo SI replaced the FIFO lots, S14); costo SI's triggers queue the products
it touches. Manual
purchases (`origen = 'manual'`) are never read nor written here. A generated
purchase whose operation was deleted (`bono_pedido_id` set NULL by its FK) is
voided by any call.

ERP independence (owner, 2026-10-17): reads only app tables (`sell_in_*`,
`pedidos_compra`, `pedido_compra_lineas_facturadas`, `productos_erp`,
`tipo_cambio`), never `tb_*`.

Concurrency: before reading what is stored, every call takes
`pg_advisory_xact_lock(LOCK_NAMESPACE, bono_id)` for every bonus involved, in id
order, so two calls never generate the same pair twice (the partial unique
index `uq_sell_in_compras_bono_pedido` backs it). The costing's per-product
locks come after, in the same order everywhere.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Collection, Dict, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple

from sqlalchemy import ColumnElement, and_, func, or_, text
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_linea_facturada import PedidoCompraLineaFacturada
from app.models.producto import ProductoERP
from app.models.sell_in import (
    SellInBonoGrupo,
    SellInBonoItem,
    SellInBonoMarca,
    SellInCompra,
    SellInCompraItem,
    SellInCompraPedido,
)
from app.models.tactical import Tactical
from app.models.tipo_cambio import TipoCambio
from app.schemas.sell_in_bonos import BASE_FACTURA
from app.services.costo_si import fuentes as costo_si_fuentes
from app.services.costo_si.overrides_vigentes import OverrideVigente, vigente_en
from app.services.sell_in import facturas_elegidas
from app.services.sell_in.compras import SellInError, audit, costo_en_moneda, moneda
from app.services.sell_in.pedidos_anulados import ESTADOS_EXCLUIDOS, frozen, paused
from app.services.sell_in.split import CENT, Line, SellInSplitError, split
from app.services.sell_out import tope

# First key of the two-key advisory lock; the second is the bonus id. Distinct from costing's 0x5E11.
LOCK_NAMESPACE = 0x5E12
ORIGEN = "bono_marca"

LOCK_SQL = text(
    "SELECT pg_advisory_xact_lock(:ns, i) FROM (SELECT DISTINCT i FROM unnest(CAST(:ids AS integer[])) AS t(i) "
    "ORDER BY i) AS ordered"
)

Par = Tuple[int, int]  # (bono_id, pedido_id)
PORCENTAJE, POR_UNIDAD, GRUPO_TOTAL = "porcentaje", "por_unidad", "grupo_total"
CUATRO = Decimal("0.0001")  # sell_in_compra_items.porcentaje, and costo SI's quantum
PORCENTAJE_MAX = Decimal("1000")  # NUMERIC(7, 4): a derived % at or above it is not stored (NULL: costo SI derives it)


@dataclass
class ReconcileResult:
    creadas: int = 0
    actualizadas: int = 0
    anuladas: int = 0
    # (bono_id, pedido_id) -> why that pair could not be reconciled (left as it was).
    fallidas: Dict[Par, str] = field(default_factory=dict)
    # Already collected, left as it was, though the operation now gives something else: someone reviews it.
    distintas: Set[Par] = field(default_factory=set)


@dataclass(frozen=True)
class _Pedido:
    id: int
    proveedor_id: int
    estado: str
    tipo_cambio: Optional[Decimal]
    fecha_factura: Optional[date]


class _Linea(NamedTuple):
    """An invoiced line of an operation, joined to its product (a line with no product is never read)."""

    item_id: int
    cantidad: int
    marca: Optional[str]
    categoria: Optional[str]
    importe_neto: Optional[Decimal]
    moneda: Optional[str]
    costo: object
    moneda_costo: object


@dataclass(frozen=True)
class _Deseada:
    """What a pair's purchase must be: header values and `{item_id: (cantidad, monto_asignado)}`. `porcentajes`: the
    own % of each % line (a line not in it derives its % from its amount, `_porcentaje_linea`); `fijas`: the lines
    that are a share of a group's total (no cap, not cut by an earlier exclusive bonus, `_aplicar_topes`)."""

    cabecera: dict
    lineas: Dict[int, Tuple[int, Decimal]]
    porcentajes: Mapping[int, Decimal] = field(default_factory=dict)
    fijas: frozenset = frozenset()


@dataclass(frozen=True)
class _Grupo:
    """A group of an invoice bonus (`SellInBonoGrupo`)."""

    id: int
    nombre: str
    tipo: str
    porcentaje: Optional[Decimal]
    monto_unit: Optional[Decimal]
    monto_total: Optional[Decimal]
    reparto_criterio: Optional[str]


@dataclass(frozen=True)
class _ItemLista:
    """A row of an invoice bonus's item list: at most one of these is set; none takes the bonus's value. A row with
    none on a bonus with no value of its own is read as `sin_descuento` (`_sin_descuento`)."""

    porcentaje: Optional[Decimal] = None
    monto_unit: Optional[Decimal] = None
    grupo_id: Optional[int] = None
    sin_descuento: bool = False
    cuota: Optional[Decimal] = None  # its fixed share of an `iguales` / `costo` group total (`bonos_crud.fijar_cuotas`)


@dataclass(frozen=True)
class _Lista:
    """An invoice bonus's item list (only bonuses with rows have one)."""

    items: Mapping[int, _ItemLista]
    grupos: Mapping[int, _Grupo]

    def alcanzados(self) -> Set[int]:
        """The listed items it pays: every row but a `sin_descuento` one."""
        return {i for i, fila in self.items.items() if not fila.sin_descuento}


@dataclass(frozen=True)
class _Valor:
    """How one reached line is paid: `porcentaje` / `por_unidad` with `valor`, or `grupo_total` with `grupo`."""

    tipo: str
    valor: Optional[Decimal] = None
    grupo: Optional[_Grupo] = None


# Splits a group's total among its reached lines: `{item_id: share}` in the bonus's currency (`_repartidor`).
Repartir = Callable[[SellInBonoMarca, _Grupo, List[_Linea]], Dict[int, Decimal]]


def _bloquear(db: Session, bono_ids: Iterable[int]) -> None:
    ids = sorted({int(i) for i in bono_ids})
    if ids and db.get_bind().dialect.name == "postgresql":
        db.execute(LOCK_SQL, {"ns": LOCK_NAMESPACE, "ids": ids})


def _pares(db: Session, bono_ids: Set[int], pedido_ids: Set[int]) -> Set[Par]:
    """Every pair a call must look at: what may apply now plus what was generated before, closed over what couples
    pairs. A capped bonus's operations share its cap: looking at one of them means looking at all of them. A bonus's
    share of an operation depends on the bonuses there it does not stack with (S36): the operations the given bonuses
    reach are looked at with every active bonus on them (an edit, a void or an `acumulable` change moves the others),
    and so is any operation reached on the way that an active non-acumulable bonus covers."""
    bonos_ = set(bono_ids)
    pedidos_ = set(pedido_ids) | {pid for _, pid in _directos(db, bonos_, set())}
    while True:
        pares = _directos(db, bonos_, pedidos_)
        mas_bonos = _con_tope(db, {bid for bid, _ in pares} - bonos_)
        mas_pedidos = _con_exclusivo(db, {pid for _, pid in pares} - pedidos_)
        if not mas_bonos and not mas_pedidos:
            return pares
        bonos_ |= mas_bonos
        pedidos_ |= mas_pedidos


def _en_rango() -> ColumnElement[bool]:
    return and_(
        or_(
            and_(
                SellInBonoMarca.alcance != "factura",
                PedidoCompra.fecha_factura >= SellInBonoMarca.fecha_desde,
                PedidoCompra.fecha_factura <= SellInBonoMarca.fecha_hasta,
            ),
            # An invoice bonus reaches its own operation only, whatever its invoice date (`_seguir_factura`).
            and_(
                SellInBonoMarca.alcance == "factura",
                SellInBonoMarca.pedido_id == PedidoCompra.id,
                PedidoCompra.fecha_factura.isnot(None),
            ),
        ),
        # A % of the sale's cost bonus (T25) never generates a purchase (`bonos_costo`).
        SellInBonoMarca.base == BASE_FACTURA,
    )


def _directos(db: Session, bono_ids: Set[int], pedido_ids: Set[int]) -> Set[Par]:
    """The given bonuses with every operation in their range, the given operations with every active bonus covering
    them, and what was generated for either."""
    pares: Set[Par] = set()
    if bono_ids:
        # Each given bonus (any state) with every operation invoiced in its range.
        pares.update(
            (int(bid), int(pid))
            for bid, pid in db.query(SellInBonoMarca.id, PedidoCompra.id)
            .join(PedidoCompra, _en_rango())
            .filter(SellInBonoMarca.id.in_(bono_ids))
        )
    if pedido_ids:
        # Each given operation with every ACTIVE bonus whose range covers its invoice date.
        pares.update(
            (int(bid), int(pid))
            for bid, pid in db.query(SellInBonoMarca.id, PedidoCompra.id)
            .join(PedidoCompra, _en_rango())
            .filter(PedidoCompra.id.in_(pedido_ids), SellInBonoMarca.estado == "activa")
        )
    generadas = db.query(SellInCompra.bono_id, SellInCompra.bono_pedido_id).filter(
        SellInCompra.origen == ORIGEN,
        SellInCompra.bono_pedido_id.isnot(None),
        or_(SellInCompra.bono_id.in_(bono_ids or [-1]), SellInCompra.bono_pedido_id.in_(pedido_ids or [-1])),
    )
    pares.update((int(bid), int(pid)) for bid, pid in generadas)
    return pares


def _con_exclusivo(db: Session, pedido_ids: Set[int]) -> Set[int]:
    """The given operations an active non-acumulable invoice bonus covers (by date: a scope it misses is harmless)."""
    if not pedido_ids:
        return set()
    return {
        int(pid)
        for (pid,) in db.query(PedidoCompra.id)
        .join(SellInBonoMarca, _en_rango())
        .filter(
            PedidoCompra.id.in_(pedido_ids),
            SellInBonoMarca.estado == "activa",
            SellInBonoMarca.acumulable.is_(False),
        )
        .distinct()
    }


def _con_tope(db: Session, bono_ids: Set[int]) -> Set[int]:
    """The given bonuses that carry a cap (units or money)."""
    if not bono_ids:
        return set()
    return {
        int(bid)
        for (bid,) in db.query(SellInBonoMarca.id).filter(
            SellInBonoMarca.id.in_(bono_ids),
            or_(SellInBonoMarca.tope_unidades.isnot(None), SellInBonoMarca.tope_monto.isnot(None)),
        )
    }


def _huerfanas(db: Session) -> List[SellInCompra]:
    """Active generated purchases whose operation was deleted (`bono_pedido_id` set NULL by the FK)."""
    return (
        db.query(SellInCompra)
        .filter(SellInCompra.origen == ORIGEN, SellInCompra.bono_pedido_id.is_(None), SellInCompra.estado == "activa")
        .order_by(SellInCompra.id)
        .all()
    )


def tasas_bna_por_fecha(db: Session, fechas: Set[date]) -> Dict[date, Optional[Decimal]]:
    """The BNA USD rate of each date (the latest positive one on or before it; on a tie of dates, the
    highest id), all in ONE read: the rows from the latest one on or before the earliest date through
    the latest date, bisected here."""
    if not fechas:
        return {}
    usd = and_(TipoCambio.moneda == "USD", TipoCambio.venta > 0)
    desde = db.query(func.max(TipoCambio.fecha)).filter(usd, TipoCambio.fecha <= min(fechas)).scalar_subquery()
    filas = (
        db.query(TipoCambio.fecha, TipoCambio.venta)
        .filter(usd, TipoCambio.fecha >= func.coalesce(desde, min(fechas)), TipoCambio.fecha <= max(fechas))
        .order_by(TipoCambio.fecha, TipoCambio.id)
        .all()
    )
    dias = [f for f, _ in filas]
    tasas: Dict[date, Optional[Decimal]] = {}
    for fecha in fechas:
        i = bisect_right(dias, fecha)  # the last row on or before `fecha` (the highest id of its day)
        tasas[fecha] = Decimal(str(filas[i - 1][1])) if i else None
    return tasas


def _sin_valor(bono: SellInBonoMarca) -> bool:
    """A per-unit invoice bonus with no amount of its own (owner 2026-12-29): only the items with one are paid."""
    return bono.tipo == "por_unidad" and bono.monto_unit is None


def _sin_descuento(bono: SellInBonoMarca, sin_descuento, monto_unit, porcentaje, grupo_id) -> bool:
    """Whether an item's row gets nothing: marked so, or left with no value on a bonus that has none either."""
    return bool(sin_descuento) or (_sin_valor(bono) and monto_unit is None and porcentaje is None and grupo_id is None)


def _alcanzadas(
    bono: SellInBonoMarca,
    pedido: _Pedido,
    lineas: List[_Linea],
    modelos: Collection[int],
    lista: Optional[Collection[int]] = None,
) -> List[_Linea]:
    """The operation's lines the bonus reaches. No duplicate or non-positive units: the snapshot has
    UNIQUE(pedido_id, item_id) and CHECK(cantidad > 0). `lista`: the items an invoice bonus's item list pays (Q4:
    only those); None: it has no list and reaches its whole invoice, or nothing without an amount of its own."""
    if bono.alcance == "categoria":
        return [linea for linea in lineas if linea.categoria == bono.categoria]
    if bono.alcance == "modelos":
        return [linea for linea in lineas if linea.item_id in modelos]
    if bono.alcance == "factura":
        if bono.pedido_id != pedido.id:
            return []
        if lista is None and _sin_valor(bono):
            return []
        return list(lineas) if lista is None else [linea for linea in lineas if linea.item_id in lista]
    return [
        linea
        for linea in lineas
        if linea.marca == bono.marca and (bono.categoria is None or linea.categoria == bono.categoria)
    ]


def _monto_porcentaje(
    moneda_compra: str, pedido: _Pedido, linea: _Linea, tasa: Optional[Decimal], porcentaje: Decimal
) -> Decimal:
    """`porcentaje` (the bonus's, or the model's own) of the line's invoiced net, in the purchase's currency
    (`_moneda_compra`; converted at the pair's rate when the invoice is in the other one), half up to cents."""
    if linea.importe_neto is None or linea.moneda is None:
        raise SellInError(
            f"El facturado del item {linea.item_id} en el pedido {pedido.id} mezcla monedas: no sirve de base"
        )
    monto = Decimal(linea.importe_neto) * Decimal(porcentaje) / 100
    if linea.moneda != moneda_compra:
        if tasa is None:
            raise SellInError(
                f"El pedido {pedido.id} no tiene tipo de cambio para pasar a {moneda_compra} lo facturado del item "
                f"{linea.item_id}"
            )
        monto = monto / tasa if moneda_compra == "USD" else monto * tasa
    return monto.quantize(CENT, rounding=ROUND_HALF_UP)


def _moneda_compra(bono: SellInBonoMarca, lineas: List[_Linea], valores: Mapping[int, _Valor]) -> str:
    """The generated purchase's currency. A % has no currency of its own (owner L38: units x invoice unit price x %,
    in the invoice's currency; sell in incident 2026-11-24 S3): a purchase whose every line is a % is in the currency
    its reached lines were invoiced in. It keeps the bonus's currency when those lines are invoiced in more than one
    (each converted at the pair's rate), when the bonus has a money cap (`tope_monto` is in the bonus's currency) and
    when some line is an amount per unit or a group's total, which are in the bonus's currency."""
    monedas = {linea.moneda for linea in lineas}
    todo_porcentaje = all(valores[linea.item_id].tipo == PORCENTAJE for linea in lineas)
    if not todo_porcentaje or bono.tope_monto is not None or len(monedas) != 1 or None in monedas:
        return bono.moneda
    return monedas.pop()


def _valores(
    bono: SellInBonoMarca,
    propias: List[_Linea],
    modelos: Mapping[int, Optional[Decimal]],
    lista: Optional[_Lista],
) -> Dict[int, _Valor]:
    """How each reached line is paid. Without an item list: the bonus's kind with the model's own value or the
    bonus's (today's rule). With one (an invoice bonus): the row's own value of either kind, else its group's, else
    the bonus's."""
    del_bono = PORCENTAJE if bono.tipo == "porcentaje" else POR_UNIDAD
    valor_bono = bono.porcentaje if bono.tipo == "porcentaje" else bono.monto_unit
    valores: Dict[int, _Valor] = {}
    for linea in propias:
        fila = lista.items.get(linea.item_id) if lista is not None else None
        if fila is None:
            valores[linea.item_id] = _Valor(del_bono, _propio(modelos, linea, valor_bono))
        elif fila.porcentaje is not None:
            valores[linea.item_id] = _Valor(PORCENTAJE, Decimal(fila.porcentaje))
        elif fila.monto_unit is not None:
            valores[linea.item_id] = _Valor(POR_UNIDAD, Decimal(fila.monto_unit))
        elif fila.grupo_id is not None:
            grupo = lista.grupos[fila.grupo_id]
            if grupo.tipo == "monto_total":
                valores[linea.item_id] = _Valor(GRUPO_TOTAL, grupo=grupo)
            elif grupo.tipo == "porcentaje":
                valores[linea.item_id] = _Valor(PORCENTAJE, Decimal(grupo.porcentaje))
            else:
                valores[linea.item_id] = _Valor(POR_UNIDAD, Decimal(grupo.monto_unit))
        else:
            valores[linea.item_id] = _Valor(del_bono, Decimal(valor_bono))
    return valores


def _repartidor(db: Session) -> Repartir:
    """Splits a `unidades` group total among the group's reached lines by invoiced units (`split.split('por_unidad')`,
    owner L2 Q3, design §3): the units are facts of the invoice, so a later invoice re-splits the same total. An
    `iguales` / `costo` total is not split here: its shares were fixed when the list was saved (`_cuotas_guardadas`).
    A split that cannot be made is a `SellInError`: the pair fails and is left as it was."""

    def repartir(bono: SellInBonoMarca, grupo: _Grupo, lineas: List[_Linea]) -> Dict[int, Decimal]:
        orden = [Line(linea.item_id, linea.cantidad, Decimal(0)) for linea in sorted(lineas)]
        try:
            return {ln.item_id: m for ln, m in zip(orden, split("por_unidad", Decimal(grupo.monto_total), orden))}
        except SellInSplitError as exc:
            raise SellInError(f"Bono {bono.id}, grupo {grupo.nombre}: {exc}") from exc

    return repartir


# Group totals whose shares are fixed when the list is saved (`bonos_crud.fijar_cuotas`), like today's total over
# several products: never split again by the reconcile with later costs or rates (verifier B1).
CUOTAS_GUARDADAS = ("iguales", "costo")


def _cuotas_guardadas(
    bono: SellInBonoMarca, grupo: _Grupo, lineas: List[_Linea], lista: Optional[_Lista]
) -> Dict[int, Decimal]:
    """The stored fixed share of each reached member. A member with none (a list written around the save step) fails
    the pair, never a share guessed from today's costs."""
    partes = {}
    for linea in lineas:
        fila = lista.items.get(linea.item_id) if lista is not None else None
        if fila is None or fila.cuota is None:
            raise SellInError(
                f"Bono {bono.id}, grupo {grupo.nombre}: sus partes fijas no están guardadas; volvé a guardar la lista"
            )
        partes[linea.item_id] = Decimal(fila.cuota)
    return partes


_ETIQUETAS = {"categoria": "Bono de categoría", "modelos": "Bono de modelos", "factura": "Bono de factura"}


def _etiqueta(bono: Optional[SellInBonoMarca]) -> str:
    return _ETIQUETAS.get(bono.alcance, "Bono de marca") if bono is not None else "Bono de marca"


def _descripcion(bono: SellInBonoMarca) -> str:
    if bono.alcance == "categoria":
        return f"{_etiqueta(bono)} {bono.categoria} (bono {bono.id})"
    if bono.alcance == "marca":
        alcance = f"{bono.marca} · {bono.categoria}" if bono.categoria is not None else bono.marca
        return f"{_etiqueta(bono)} {alcance} (bono {bono.id})"
    return f"{_etiqueta(bono)} (bono {bono.id})"


def _deseada(
    bono: SellInBonoMarca,
    pedido: Optional[_Pedido],
    lineas: List[_Linea],
    tasas_bna: Dict[date, Optional[Decimal]],
    modelos: Mapping[int, Optional[Decimal]],
    lista: Optional[_Lista] = None,
    repartir: Optional[Repartir] = None,
) -> Optional[_Deseada]:
    """The purchase the pair must have, or None when the bonus does not apply to it. Raises `SellInError`
    when it applies but an amount cannot be computed: a USD purchase or a currency conversion with no
    rate, a % line whose invoiced net mixes currencies, or a group total that cannot be split. `tasas_bna` holds the
    BNA rate per invoice date for the whole call; `modelos` the item ids of a models bonus, each with its own value of
    the bonus's kind (`monto_unit` or `porcentaje`; None: the bonus's), which replaces the bonus's for that item;
    `lista` an invoice bonus's item list (None: it has none, its whole invoice with its value); `repartir` splits a
    group's total (required when the list has one)."""
    if bono.estado != "activa" or bono.base != BASE_FACTURA or pedido is None or pedido.estado in ESTADOS_EXCLUIDOS:
        return None
    fecha = pedido.fecha_factura
    if fecha is None:
        return None
    # An invoice bonus follows its own invoice whatever its date (`_seguir_factura`); the others need it in range.
    if bono.alcance != "factura" and not (bono.fecha_desde <= fecha <= bono.fecha_hasta):
        return None
    propias = _alcanzadas(bono, pedido, lineas, modelos, lista.alcanzados() if lista is not None else None)
    if not propias:
        return None
    valores = _valores(bono, propias, modelos, lista)
    tasa = pedido.tipo_cambio
    if tasa is None:
        tasa = tasas_bna.get(fecha)
    moneda_compra = _moneda_compra(bono, propias, valores)
    if moneda_compra == "USD" and tasa is None:
        raise SellInError(
            f"El pedido {pedido.id} no tiene tipo de cambio y no hay cotización del dólar al {fecha.isoformat()}"
        )
    montos: Dict[int, Decimal] = {}
    porcentajes: Dict[int, Decimal] = {}
    por_grupo: Dict[int, List[_Linea]] = defaultdict(list)
    for linea in propias:
        valor = valores[linea.item_id]
        if valor.tipo == PORCENTAJE:
            montos[linea.item_id] = _monto_porcentaje(moneda_compra, pedido, linea, tasa, valor.valor)
            porcentajes[linea.item_id] = valor.valor.quantize(CUATRO)
        elif valor.tipo == POR_UNIDAD:
            montos[linea.item_id] = (valor.valor * linea.cantidad).quantize(CENT)
        else:
            por_grupo[valor.grupo.id].append(linea)
    fijas = set()
    for de_grupo in por_grupo.values():
        grupo = valores[de_grupo[0].item_id].grupo
        partes = (
            _cuotas_guardadas(bono, grupo, de_grupo, lista)
            if grupo.reparto_criterio in CUOTAS_GUARDADAS
            else repartir(bono, grupo, de_grupo)
        )
        for item_id, monto in partes.items():
            montos[item_id] = monto
            fijas.add(item_id)
    # A share that rounds to nothing pays nothing; with no line left the bonus does not apply.
    detalle = {linea.item_id: (linea.cantidad, montos[linea.item_id]) for linea in propias if montos.get(linea.item_id)}
    if not detalle:
        return None
    # A purchase whose lines are all of the bonus's kind keeps today's header; one mixing kinds gives each line's amount.
    mezcla = any(v.tipo != (PORCENTAJE if bono.tipo == "porcentaje" else POR_UNIDAD) for v in valores.values())
    cabecera = {
        "estado": "activa",
        "proveedor_id": pedido.proveedor_id,
        "fecha_compra": fecha,
        "moneda": moneda_compra,
        "tipo_cambio": tasa.quantize(Decimal("0.000001")) if tasa is not None else None,
        "monto_total": sum((monto for _, monto in detalle.values()), Decimal("0")),
        # A % bonus is stored like a % sell in loaded by hand (T3g): each line's amount is given.
        "tipo": "porcentaje" if bono.tipo == "porcentaje" else "monto",
        "porcentaje": Decimal(bono.porcentaje) if bono.tipo == "porcentaje" else None,
        "formula": "manual" if bono.tipo == "porcentaje" or mezcla else "por_unidad",
        "descripcion": _descripcion(bono),
        "usuario_id": bono.usuario_id,
    }
    return _Deseada(
        cabecera,
        detalle,
        {i: p for i, p in porcentajes.items() if i in detalle},
        frozenset(i for i in fijas if i in detalle),
    )


def _porcentaje_linea(
    propio: Optional[Decimal], cantidad: int, monto: Decimal, costo_base_unit, de_porcentaje: bool = False
) -> Optional[Decimal]:
    """A written line's `porcentaje`: its own % (a % line), else costo SI's formula for an amount, `monto / (cantidad
    x costo_base_unit) x 100` over the values as stored (the cost at NUMERIC(18, 6)), at costo SI's quantum, so the
    stored % reads exactly what costo SI derived before. When it cannot be derived (no cost) or does not fit: None on
    an amount purchase (costo SI derives it as before), but 0 on a % purchase (`de_porcentaje`), whose NULL line costo
    SI would read at the header's % (#2424 verify advisory): its amount stays, costo SI takes nothing off its cost,
    and `items_sin_porcentaje` reports it. Never a silent header %."""
    if propio is not None:
        return Decimal(propio).quantize(CUATRO)
    sin_derivar = Decimal("0.0000") if de_porcentaje else None
    base = Decimal(str(costo_base_unit)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    if not cantidad or not base:
        return sin_derivar
    porcentaje = (Decimal(monto) / (Decimal(cantidad) * base) * 100).quantize(CUATRO)
    return porcentaje if porcentaje < PORCENTAJE_MAX else sin_derivar


def _propio(modelos: Mapping[int, Optional[Decimal]], linea: _Linea, del_bono) -> Decimal:
    """The model's own value when it has one, else the bonus's."""
    propio = modelos.get(linea.item_id)
    return Decimal(propio if propio is not None else del_bono)


def _precio_factura(linea: _Linea) -> bool:
    """Whether the line has an invoice unit price: a single-currency invoiced net over its units."""
    return linea.importe_neto is not None and linea.moneda is not None and linea.cantidad > 0


def _costo(linea: _Linea, moneda_compra: str, tasa: Optional[Decimal]) -> Decimal:
    """A written line's "cost before" (`costo_base_unit`), in the purchase currency: the invoice unit price (the
    line's invoiced net over its invoiced units, owner L38: "un costo más barato que el de la factura"), else, while
    the line has no single-currency invoiced net, the product's cost as before. 0 when neither can be had or
    converted (informational only: the bonus amount never depends on it)."""
    if _precio_factura(linea):
        costo, moneda_costo = Decimal(str(linea.importe_neto)) / linea.cantidad, linea.moneda
    elif linea.costo is not None:
        costo, moneda_costo = Decimal(str(linea.costo)), moneda(linea.moneda_costo)
    else:
        return Decimal("0")
    try:
        return costo_en_moneda(costo, moneda_costo, moneda_compra, tasa)
    except SellInError:
        return Decimal("0")


def _lineas_de(items: List[SellInCompraItem]) -> Dict[int, Tuple[int, Decimal]]:
    return {i.item_id: (i.cantidad, Decimal(i.monto_asignado)) for i in items}


def _audit_cambio(db: Session, compra: SellInCompra, antes: dict, despues: dict) -> None:
    def _json(valores: dict) -> dict:
        return {k: (str(v) if v is not None and not isinstance(v, (int, str, list)) else v) for k, v in valores.items()}

    db.add(
        Auditoria(
            item_id=None,
            usuario_id=compra.usuario_id,
            tipo_accion=TipoAccion.SELL_IN_COMPRA_BONO_ACTUALIZADA,
            valores_anteriores=_json(antes),
            valores_nuevos=_json(despues),
            es_masivo=False,
            comentario=None,
            fecha=datetime.now(timezone.utc).replace(tzinfo=None),  # naive UTC, like the column's default
        )
    )


def _foto(
    compra: SellInCompra, lineas: Dict[int, Tuple[int, Decimal]], porcentajes: Mapping[int, Optional[Decimal]]
) -> dict:
    return {
        "compra_id": compra.id,
        "bono_id": compra.bono_id,
        "pedido_id": compra.bono_pedido_id,
        **{k: getattr(compra, k) for k in _CABECERA},
        "lineas": [[item, cant, str(monto)] for item, (cant, monto) in sorted(lineas.items())],
        # Each line's stored % (sell in factura items); None: costo SI derives it from the purchase.
        "porcentajes": [[item, _texto(porcentajes.get(item))] for item in sorted(lineas)],
    }


def _texto(valor: Optional[Decimal]) -> Optional[str]:
    return str(valor) if valor is not None else None


_CABECERA = (
    "estado",
    "proveedor_id",
    "fecha_compra",
    "moneda",
    "tipo_cambio",
    "monto_total",
    "tipo",
    "porcentaje",
    "formula",
    "descripcion",
    "usuario_id",
)


def reconciliar(db: Session, *, bono_ids: Iterable[int] = (), pedido_ids: Iterable[int] = ()) -> ReconcileResult:
    """Brings the purchases generated for the given bonuses and operations in line with the rules (module
    docstring). Does not commit. A pair whose rate is missing is skipped and reported in `fallidas`; any
    other error propagates and the caller rolls back."""
    bono_set = {int(i) for i in bono_ids}
    pedido_set = {int(i) for i in pedido_ids}
    result = ReconcileResult()
    huerfanas = _huerfanas(db)
    # Voiding an orphan of a capped bonus (its operation was deleted) frees part of the cap: the bonus's other
    # operations are recomputed with it, or they would keep their old capped share.
    bono_set |= _con_tope(db, {c.bono_id for c in huerfanas})
    pares = _pares(db, bono_set, pedido_set)
    if not pares and not huerfanas:
        return result
    bloqueados = {bid for bid, _ in pares} | {c.bono_id for c in huerfanas}
    _bloquear(db, bloqueados)
    # Again, now that no other call can write these bonuses' purchases, and ONLY for them: a bonus that
    # appeared while this call waited (activated, its range or brand changed, a purchase of another
    # call) is not locked here, and the change that made it appear queued it through its own trigger.
    pares = {par for par in _pares(db, bono_set, pedido_set) if par[0] in bloqueados}
    huerfanas = [c for c in _huerfanas(db) if c.bono_id in bloqueados]

    # Fresh: a worker batch shares the session, so rows loaded before the lock may be stale.
    bonos = {
        x.id: x
        for x in db.query(SellInBonoMarca)
        .filter(SellInBonoMarca.id.in_({bid for bid, _ in pares} | {c.bono_id for c in huerfanas}))
        .populate_existing()
    }
    pids = {pid for _, pid in pares}
    en_pausa = paused(db, pids)  # sent back to be corrected: like a rejected one until it is approved
    pedidos = {
        row.id: _Pedido(
            row.id,
            row.proveedor_id,
            "rechazado" if row.id in en_pausa else row.estado,
            Decimal(row.tipo_cambio) if row.tipo_cambio is not None else None,
            row.fecha_factura,
        )
        for row in db.query(
            PedidoCompra.id,
            PedidoCompra.proveedor_id,
            PedidoCompra.estado,
            PedidoCompra.tipo_cambio,
            PedidoCompra.fecha_factura,
        ).filter(PedidoCompra.id.in_(pids or [-1]))
    }
    lineas: Dict[int, List[_Linea]] = defaultdict(list)
    for pid, *linea in (
        db.query(
            PedidoCompraLineaFacturada.pedido_id,
            PedidoCompraLineaFacturada.item_id,
            PedidoCompraLineaFacturada.cantidad,
            ProductoERP.marca,
            ProductoERP.categoria,
            PedidoCompraLineaFacturada.importe_neto,
            PedidoCompraLineaFacturada.moneda,
            ProductoERP.costo,
            ProductoERP.moneda_costo,
        )
        .join(ProductoERP, ProductoERP.item_id == PedidoCompraLineaFacturada.item_id)
        .filter(PedidoCompraLineaFacturada.pedido_id.in_(pids or [-1]))
    ):
        lineas[pid].append(_Linea(*linea))
    # An invoice bonus of a tactical line that picks specific invoices (sell in varias facturas S3) reads only those
    # invoices; every other bonus reads the operation's aggregate, as before.
    elegidas = facturas_elegidas.de_lineas(
        db, [(b.tactical_id, b.tactical_linea) for b in bonos.values() if b.alcance == "factura"]
    )
    de_eleccion: Dict[Par, List[_Linea]] = {
        (bid, pid): _lineas_elegidas(db, pid, elegidas[(bonos[bid].tactical_id, bonos[bid].tactical_linea)])
        for bid, pid in pares
        if bonos[bid].alcance == "factura" and (bonos[bid].tactical_id, bonos[bid].tactical_linea) in elegidas
    }

    def lineas_del_par(par: Par) -> List[_Linea]:
        return de_eleccion[par] if par in de_eleccion else lineas.get(par[1], [])

    modelos, listas = _modelos_y_listas(db, bonos)
    repartir = _repartidor(db)
    congelados = frozen(db, {(bonos[bid].tactical_id, pid) for bid, pid in pares})
    existentes: Dict[Par, SellInCompra] = {
        (c.bono_id, c.bono_pedido_id): c
        for c in db.query(SellInCompra).filter(
            SellInCompra.origen == ORIGEN, SellInCompra.bono_id.in_({bid for bid, _ in pares})
        )
        if (c.bono_id, c.bono_pedido_id) in pares
    }
    items_por_compra: Dict[int, List[SellInCompraItem]] = defaultdict(list)
    compra_ids = [c.id for c in existentes.values()] + [c.id for c in huerfanas]
    for item in db.query(SellInCompraItem).filter(SellInCompraItem.compra_id.in_(compra_ids or [-1])):
        items_por_compra[item.compra_id].append(item)

    _cabeceras_por_factura(db, _seguir_factura(bonos.values(), pedidos))

    tasas_bna = tasas_bna_por_fecha(
        db, {p.fecha_factura for p in pedidos.values() if p.tipo_cambio is None and p.fecha_factura is not None}
    )
    for compra in huerfanas:
        actuales = items_por_compra.get(compra.id, [])
        compra.estado = "anulada"
        audit(
            db,
            compra,
            actuales,
            TipoAccion.SELL_IN_COMPRA_ANULADA,
            compra.usuario_id,
            _motivo(None, bonos.get(compra.bono_id)),
        )
        result.anuladas += 1
    deseadas: Dict[Par, Optional[_Deseada]] = {}
    for par in sorted(pares):
        bono_id, pedido_id = par
        try:
            deseadas[par] = _deseada(
                bonos[bono_id],
                _como_vigente(
                    pedidos.get(pedido_id), existentes.get(par), (bonos[bono_id].tactical_id, pedido_id) in congelados
                ),
                lineas_del_par(par),
                tasas_bna,
                modelos[bono_id],
                listas.get(bono_id),
                repartir,
            )
        except SellInError as exc:
            result.fallidas[par] = str(exc)
    _aplicar_topes(bonos, pedidos, deseadas, result.fallidas, _fuera_del_tope(db, bonos, pedidos, deseadas))
    for par in sorted(deseadas):
        bono_id, pedido_id = par
        pedido = pedidos.get(pedido_id)
        deseada = deseadas[par]
        compra = existentes.get(par)
        actuales = items_por_compra.get(compra.id, []) if compra is not None else []
        if (bonos[bono_id].tactical_id, pedido_id) in congelados and compra is not None and compra.estado == "activa":
            if deseada is None or _lineas_de(actuales) != deseada.lineas:
                result.distintas.add(par)
        elif compra is None and deseada is not None:
            _crear(db, bonos[bono_id], pedido_id, deseada, lineas_del_par(par))
            result.creadas += 1
        elif compra is not None and deseada is None:
            if compra.estado == "activa":
                compra.estado = "anulada"
                audit(
                    db,
                    compra,
                    actuales,
                    TipoAccion.SELL_IN_COMPRA_ANULADA,
                    compra.usuario_id,
                    _motivo(pedido, bonos[bono_id]),
                )
                result.anuladas += 1
        elif compra is not None and deseada is not None:
            cambiados = _actualizar(db, compra, actuales, deseada, lineas_del_par(par))
            if cambiados:
                result.actualizadas += 1
    db.flush()
    # T5 PR A: no FIFO allocation any more (costo SI replaced the lots, S14); costo SI's triggers queue the products.
    return result


def _como_vigente(pedido: Optional[_Pedido], compra: Optional[SellInCompra], congelado: bool) -> Optional[_Pedido]:
    """An operation cancelled or sent back keeps counting for the sell in already collected on it: that money is not
    touched, someone reviews it (`pedidos_anulados.frozen`). Never a reason to generate a new one."""
    if pedido is None or not congelado or pedido.estado not in ESTADOS_EXCLUIDOS:
        return pedido
    return replace(pedido, estado="aprobado") if compra is not None and compra.estado == "activa" else pedido


def _modelos_y_listas(
    db: Session, bonos: Mapping[int, SellInBonoMarca]
) -> Tuple[Dict[int, Dict[int, Optional[Decimal]]], Dict[int, _Lista]]:
    """What `_deseada` reads besides the bonus: each models bonus's models with their own value of the bonus's kind
    (None: the bonus's), and each invoice bonus's item list with its groups (only a bonus with rows has one). Two
    queries."""
    modelos: Dict[int, Dict[int, Optional[Decimal]]] = defaultdict(dict)
    filas: Dict[int, Dict[int, _ItemLista]] = defaultdict(dict)
    i = SellInBonoItem
    for bid, item_id, monto_unit, porcentaje, grupo_id, sin_descuento, cuota in db.query(
        i.bono_id, i.item_id, i.monto_unit, i.porcentaje, i.grupo_id, i.sin_descuento, i.cuota
    ).filter(i.bono_id.in_(list(bonos) or [-1])):
        if bonos[bid].alcance == "factura":
            sin = _sin_descuento(bonos[bid], sin_descuento, monto_unit, porcentaje, grupo_id)
            filas[bid][item_id] = _ItemLista(porcentaje, monto_unit, grupo_id, sin, cuota)
        else:
            modelos[bid][item_id] = porcentaje if bonos[bid].tipo == "porcentaje" else monto_unit
    grupos: Dict[int, Dict[int, _Grupo]] = defaultdict(dict)
    if filas:
        g = SellInBonoGrupo
        for fila in db.query(g).filter(g.bono_id.in_(list(filas))):
            grupos[fila.bono_id][fila.id] = _Grupo(
                fila.id,
                fila.nombre,
                fila.tipo,
                fila.porcentaje,
                fila.monto_unit,
                fila.monto_total,
                fila.reparto_criterio,
            )
    return modelos, {bid: _Lista(items, grupos.get(bid, {})) for bid, items in filas.items()}


def items_sin_porcentaje(db: Session, bono_ids: Iterable[int]) -> Dict[int, List[int]]:
    """Per bonus, the items of its active % purchases that keep an amount but got no % for costo SI (0 %: no cost, or
    a % of 1000 or more, `_porcentaje_linea`), by item id: flagged for review like "Ítem nuevo sin cargar". A bonus
    with none is not in the result. Computed from the stored purchases, never stored apart."""
    salida: Dict[int, List[int]] = defaultdict(list)
    for bono_id, item_id in (
        db.query(SellInCompra.bono_id, SellInCompraItem.item_id)
        .join(SellInCompraItem, SellInCompraItem.compra_id == SellInCompra.id)
        .filter(
            SellInCompra.bono_id.in_(list(bono_ids) or [-1]),
            SellInCompra.estado == "activa",
            SellInCompra.tipo == "porcentaje",
            SellInCompraItem.porcentaje == 0,
            SellInCompraItem.monto_asignado > 0,
        )
        .order_by(SellInCompra.bono_id, SellInCompraItem.item_id)
        .distinct()
    ):
        salida[bono_id].append(item_id)
    return dict(salida)


def items_sin_cargar(db: Session, bono_ids: Iterable[int]) -> Dict[int, List[int]]:
    """Q4 (owner L3, "Ítem nuevo sin cargar"): per invoice bonus with an item list, the items invoiced on its
    operation (its tactical line's picked invoices when it picks some) that have no row in the list, by item id. Those
    get nothing until someone loads them. Computed, never stored. A bonus with no list (it reaches its whole invoice),
    or not an invoice bonus, has none (not in the result). Reads like the reconcile: lines with no product are never
    read."""
    bonos = {
        b.id: b
        for b in db.query(SellInBonoMarca).filter(
            SellInBonoMarca.id.in_(list(bono_ids) or [-1]),
            SellInBonoMarca.alcance == "factura",
            SellInBonoMarca.pedido_id.isnot(None),
        )
    }
    listados: Dict[int, Set[int]] = defaultdict(set)
    for bid, item_id in db.query(SellInBonoItem.bono_id, SellInBonoItem.item_id).filter(
        SellInBonoItem.bono_id.in_(list(bonos) or [-1])
    ):
        listados[bid].add(item_id)
    if not listados:
        return {}
    elegidas = facturas_elegidas.de_lineas(
        db, [(bonos[bid].tactical_id, bonos[bid].tactical_linea) for bid in listados]
    )
    pedidos = {bonos[bid].pedido_id for bid in listados}
    facturados: Dict[int, Set[int]] = defaultdict(set)
    for pid, item_id in (
        db.query(PedidoCompraLineaFacturada.pedido_id, PedidoCompraLineaFacturada.item_id)
        .join(ProductoERP, ProductoERP.item_id == PedidoCompraLineaFacturada.item_id)
        .filter(PedidoCompraLineaFacturada.pedido_id.in_(pedidos))
    ):
        facturados[pid].add(item_id)
    # Every picked operation's lines in one batch: a page of tacticals reads them a fixed number of times (PR-B).
    por_pick = _lineas_elegidas_de(
        db,
        [
            (bonos[bid].pedido_id, elegidas[clave])
            for bid in listados
            if (clave := (bonos[bid].tactical_id, bonos[bid].tactical_linea)) in elegidas
        ],
    )
    salida: Dict[int, List[int]] = {}
    for bid in sorted(listados):
        bono = bonos[bid]
        clave = (bono.tactical_id, bono.tactical_linea)
        if clave in elegidas:
            items = {ln.item_id for ln in por_pick[(bono.pedido_id, elegidas[clave])]}
        else:
            items = facturados.get(bono.pedido_id, set())
        salida[bid] = sorted(items - listados[bid])
    return salida


def bonos_que_alcanzan(db: Session, item_id: int) -> List[SellInBonoMarca]:
    """The active invoice-based bonuses this reconcile applies to `item_id` on some operation, by its own rules and
    source: an operation invoiced in the bonus's range (an invoice bonus: its own), not cancelled or rejected, whose
    invoiced lines (the snapshot, or a tactical line's picked invoices) hold units of the product the bonus reaches
    (`_alcanzadas`). What a costo SI override can exclude for that product (`costo_si.overrides`), whether or not its
    cap left the product a share. Id order."""
    con_unidades = db.query(PedidoCompraLineaFacturada.pedido_id).filter(PedidoCompraLineaFacturada.item_id == item_id)
    pares = (
        db.query(SellInBonoMarca, PedidoCompra.id, PedidoCompra.fecha_factura)
        .join(PedidoCompra, _en_rango())
        .filter(
            SellInBonoMarca.estado == "activa",
            PedidoCompra.fecha_factura.isnot(None),
            PedidoCompra.estado.notin_(ESTADOS_EXCLUIDOS),
            PedidoCompra.id.in_(con_unidades),
        )
        .order_by(SellInBonoMarca.id, PedidoCompra.id)
        .all()
    )
    if not pares:
        return []
    bonos = {b.id: b for b, _, _ in pares}
    producto = (
        db.query(ProductoERP.marca, ProductoERP.categoria, ProductoERP.costo, ProductoERP.moneda_costo)
        .filter(ProductoERP.item_id == item_id)
        .first()
    )
    if producto is None:  # a line with no product is never read
        return []
    agregado = {
        pid: _Linea(
            item_id, cantidad, producto.marca, producto.categoria, neto, moneda, producto.costo, producto.moneda_costo
        )
        for pid, cantidad, neto, moneda in db.query(
            PedidoCompraLineaFacturada.pedido_id,
            PedidoCompraLineaFacturada.cantidad,
            PedidoCompraLineaFacturada.importe_neto,
            PedidoCompraLineaFacturada.moneda,
        ).filter(PedidoCompraLineaFacturada.item_id == item_id)
    }
    elegidas = facturas_elegidas.de_lineas(
        db, [(b.tactical_id, b.tactical_linea) for b in bonos.values() if b.alcance == "factura"]
    )
    filas = {
        bid: _sin_descuento(bonos[bid], *valores)
        for bid, *valores in db.query(
            SellInBonoItem.bono_id,
            SellInBonoItem.sin_descuento,
            SellInBonoItem.monto_unit,
            SellInBonoItem.porcentaje,
            SellInBonoItem.grupo_id,
        ).filter(SellInBonoItem.bono_id.in_(list(bonos)), SellInBonoItem.item_id == item_id)
    }
    modelos = {bid for bid in filas if bonos[bid].alcance != "factura"}
    # An invoice bonus with an item list reaches the product only through a row that pays (Q4).
    de_factura = [bid for bid, b in bonos.items() if b.alcance == "factura"]
    con_lista = (
        {bid for (bid,) in db.query(SellInBonoItem.bono_id).filter(SellInBonoItem.bono_id.in_(de_factura)).distinct()}
        if de_factura
        else set()
    )
    alcanzan: Dict[int, SellInBonoMarca] = {}
    for bono, pid, fecha in pares:
        if bono.id in alcanzan:
            continue
        clave = (bono.tactical_id, bono.tactical_linea)
        if bono.alcance == "factura" and clave in elegidas:
            lineas = [ln for ln in _lineas_elegidas(db, pid, elegidas[clave]) if ln.item_id == item_id]
        else:
            lineas = [agregado[pid]] if pid in agregado else []
        pedido = _Pedido(pid, 0, "", None, fecha)
        lista = ({item_id} if filas.get(bono.id) is False else set()) if bono.id in con_lista else None
        if _alcanzadas(bono, pedido, lineas, {item_id} if bono.id in modelos else (), lista):
            alcanzan[bono.id] = bono
    return [alcanzan[bid] for bid in sorted(alcanzan)]


def _lineas_elegidas(db: Session, pedido_id: int, elegidas: frozenset) -> List[_Linea]:
    """An operation's invoiced lines over the picked invoices only (`facturas_elegidas.facturado_elegido`), joined to
    their product like the aggregate's (a line with no product is never read)."""
    elegidas = frozenset(int(ct) for ct in elegidas)
    return _lineas_elegidas_de(db, [(pedido_id, elegidas)])[(pedido_id, elegidas)]


def _lineas_elegidas_de(
    db: Session, pares: Iterable[Tuple[int, frozenset]]
) -> Dict[Tuple[int, frozenset], List[_Linea]]:
    """`_lineas_elegidas` of several (operation, pick) pairs in a fixed number of reads, keyed like
    `facturas_elegidas.facturado_elegidos`."""
    facturados = facturas_elegidas.facturado_elegidos(db, pares)
    ids = {item_id for facturado in facturados.values() for item_id in facturado}
    productos = {
        p.item_id: p
        for p in db.query(
            ProductoERP.item_id, ProductoERP.marca, ProductoERP.categoria, ProductoERP.costo, ProductoERP.moneda_costo
        ).filter(ProductoERP.item_id.in_(list(ids) or [-1]))
    }
    return {
        par: [
            _Linea(item_id, f.cantidad, p.marca, p.categoria, f.importe_neto, f.moneda, p.costo, p.moneda_costo)
            for item_id, f in facturado.items()
            if (p := productos.get(item_id)) is not None
        ]
        for par, facturado in facturados.items()
    }


def _seguir_factura(bonos: Iterable[SellInBonoMarca], pedidos: Mapping[int, _Pedido]) -> Set[int]:
    """An invoice bonus has no dates of its own (tactical factura sin fecha L6/L7, owner: "si cambian la fecha no se
    debería anular porque está aplicando a una factura"): when its operation's invoice date leaves the bonus's range
    (Compras corrected it), the bonus's range moves to that one date. It keeps the queue's triggers
    (`bono_queue.sell_in_bono_cubre*`, which read the bonus's range) covering the invoice; an invoice inside the
    range leaves the stored range as it is. The UPDATE queues the bonus again through its own trigger: the next drain
    finds the invoice inside the moved range and changes nothing (one extra pass, no loop). Returns the tacticals
    of the moved bonuses."""
    tacticals: Set[int] = set()
    for bono in bonos:
        pedido = pedidos.get(bono.pedido_id) if bono.alcance == "factura" else None
        fecha = pedido.fecha_factura if pedido is not None else None
        if fecha is not None and not (bono.fecha_desde <= fecha <= bono.fecha_hasta):
            bono.fecha_desde = bono.fecha_hasta = fecha
            if bono.tactical_id is not None:
                tacticals.add(bono.tactical_id)
    return tacticals


def _cabeceras_por_factura(db: Session, tactical_ids: Set[int]) -> None:
    """An all-invoice tactical's header spans its invoices, oldest to newest (tactical factura sin fecha S2c): after
    `_seguir_factura` moved one of its bonuses, the header follows the corrected invoice date. A tactical with any
    other child (a mixed one) keeps its own dates: they belong to its other lines."""
    for tactical_id in sorted(tactical_ids):
        tactical = db.get(Tactical, tactical_id)
        otra = (
            db.query(SellInBonoMarca.id)
            .filter(SellInBonoMarca.tactical_id == tactical_id, SellInBonoMarca.alcance != "factura")
            .first()
        )
        if tactical is None or tactical.tipo != "sell_in" or otra is not None:
            continue
        de_bonos = db.query(SellInBonoMarca.pedido_id).filter(SellInBonoMarca.tactical_id == tactical_id)
        de_totales = (
            db.query(SellInCompraPedido.pedido_compra_id)
            .join(SellInCompra, SellInCompra.id == SellInCompraPedido.compra_id)
            .filter(SellInCompra.tactical_id == tactical_id)
        )
        desde, hasta = (
            db.query(func.min(PedidoCompra.fecha_factura), func.max(PedidoCompra.fecha_factura))
            .filter(or_(PedidoCompra.id.in_(de_bonos), PedidoCompra.id.in_(de_totales)))
            .one()
        )
        if desde is not None and (tactical.fecha_desde, tactical.fecha_hasta) != (desde, hasta):
            tactical.fecha_desde, tactical.fecha_hasta = desde, hasta


def _orden(pedido: _Pedido) -> Tuple[date, int]:
    return (pedido.fecha_factura, pedido.id)


# Whether a capped bonus's line of a product on an invoice date is out of its cap walk (`_fuera_del_tope`).
Fuera = Callable[[SellInBonoMarca, int, date], bool]


def _fuera_del_tope(
    db: Session,
    bonos: Mapping[int, SellInBonoMarca],
    pedidos: Mapping[int, _Pedido],
    deseadas: Mapping[Par, Optional[_Deseada]],
) -> Optional[Fuera]:
    """Costo SI overrides (owner L74, `costo_si.overrides_vigentes`): a product whose override governs an invoice's
    day and does not apply a capped bonus there (by its Alcance, by its id, or fijo: `no_aplica_bono`) does not use up
    that bonus's cap, and the bonus's other products get what it frees. The overrides are the ones costo SI honours
    (`fuentes.overrides_de`, the reader the sell out allocator uses too), so the cap and the costo SI walk agree. None
    (today's allocation, untouched) when no capped bonus has a line or none of its products has one.

    An operation has an invoice date and no instant (its invoices may have entered at different times), so an
    override typed on that very day governs its whole day here (`vigente_en` with no instant: as the costo SI walk
    treats a purchase with no goods entry, which goes after the reset); back-dated ones govern from 00:00 anyway."""
    items = {
        item_id
        for (bono_id, _), deseada in deseadas.items()
        if deseada is not None and (bonos[bono_id].tope_unidades is not None or bonos[bono_id].tope_monto is not None)
        for item_id in deseada.lineas
    }
    if not items:
        return None
    hoy = datetime.now(costo_si_fuentes.ZONA).date()
    ventanas: Dict[int, List[OverrideVigente]] = costo_si_fuentes.overrides_de(db, items, hoy)
    if not ventanas:
        return None

    def fuera(bono: SellInBonoMarca, item_id: int, fecha: date) -> bool:
        v = vigente_en(ventanas.get(item_id, ()), fecha, None)
        return v is not None and v.no_aplica_bono(bono.id, bono.alcance)

    return fuera


def _aplicar_topes(
    bonos: Mapping[int, SellInBonoMarca],
    pedidos: Mapping[int, _Pedido],
    deseadas: Dict[Par, Optional[_Deseada]],
    fallidas: Dict[Par, str],
    fuera: Optional[Fuera] = None,
) -> None:
    """Cuts the desired purchases down to what each bonus takes, in place, bonuses in id order (module docstring):
    the units of earlier bonuses it does not stack with (S36), then its cap. A pair moves from `deseadas` to
    `fallidas` when an earlier bonus it does not stack with failed on that operation (its free units are unknown),
    or when its operation comes after a failed one of the same capped bonus. `fuera`: a capped bonus's lines a costo
    SI override takes out of its cap walk (`_fuera_del_tope`) are dropped before the cap is allocated."""
    por_bono: Dict[int, List[int]] = defaultdict(list)
    for bono_id, pedido_id in list(deseadas) + list(fallidas):
        if bono_id in bonos:
            por_bono[bono_id].append(pedido_id)
    orden = sorted(por_bono)
    tenidas: Dict[int, Dict[Tuple[int, int], List[int]]] = {}  # per bonus and (operation, item): the units it took
    for bono_id in orden:
        bono = bonos[bono_id]
        antes = [p for p in orden if p < bono_id and not (bonos[p].acumulable and bono.acumulable)]
        for pid in por_bono[bono_id]:
            par = (bono_id, pid)
            previa = next((p for p in antes if (p, pid) in fallidas), None)
            if deseadas.get(par) is not None and previa is not None:
                del deseadas[par]
                fallidas[par] = (
                    f"El bono {previa} no se pudo calcular en el pedido {pid} y no se acumula con el bono {bono_id}: "
                    "las unidades que le deja quedan sin definir"
                )
        con_tope = bono.tope_unidades is not None or bono.tope_monto is not None
        # A group's total takes no part (sell in factura items: "the total is its cap"): set aside, put back after.
        apartadas = _apartar_fijas(bono_id, por_bono[bono_id], deseadas)
        # Only applying pairs have a date to sort by; the others desire nothing whatever the cap.
        vigentes = sorted(
            (pedidos[pid] for pid in por_bono[bono_id] if deseadas.get((bono_id, pid)) is not None), key=_orden
        )
        if con_tope:
            # A pair only fails once its operation is known and dated (`_deseada`); `.get` keeps any other one harmless.
            fallas = [pedidos.get(pid) for pid in por_bono[bono_id] if (bono_id, pid) in fallidas]
            fallas = [p for p in fallas if p is not None and p.fecha_factura is not None]
            corte = min((_orden(p) for p in fallas), default=None)
            if corte is not None:
                for pedido in vigentes:
                    if _orden(pedido) > corte:
                        del deseadas[(bono_id, pedido.id)]
                        fallidas[(bono_id, pedido.id)] = (
                            f"El bono {bono_id} tiene tope y un pedido anterior al {pedido.id} no se pudo calcular: "
                            "su parte del tope queda sin definir"
                        )
                vigentes = [p for p in vigentes if _orden(p) < corte]
            if fuera is not None:
                vigentes = _sin_fuera(bono, vigentes, deseadas, fuera)
        ocupado: Dict[Tuple[int, int], Set[int]] = {}
        for pedido in vigentes:
            for item_id in deseadas[(bono_id, pedido.id)].lineas:
                clave = (pedido.id, item_id)
                ocupado[clave] = set().union(*(tenidas[p].get(clave, ()) for p in antes))
        if not con_tope and not any(ocupado.values()):
            # Nothing to cut: every desired line stays whole (the amounts computed, untouched).
            tenidas[bono_id] = {
                (pedido.id, item_id): list(range(cantidad))
                for pedido in vigentes
                for item_id, (cantidad, _) in deseadas[(bono_id, pedido.id)].lineas.items()
            }
        else:
            tenidas[bono_id] = _topear(bono, vigentes, deseadas, ocupado)
        _devolver_fijas(bono_id, apartadas, deseadas, fallidas, tenidas[bono_id])


def _apartar_fijas(bono_id: int, pedido_ids: List[int], deseadas: Dict[Par, Optional[_Deseada]]) -> Dict[int, _Deseada]:
    """Takes the group-total lines (`_Deseada.fijas`) out of the bonus's desired purchases, in place, so the cap and
    the exclusive bonuses' cut never see them; returns each operation's full desired purchase to put them back."""
    apartadas: Dict[int, _Deseada] = {}
    for pid in pedido_ids:
        deseada = deseadas.get((bono_id, pid))
        if deseada is None or not deseada.fijas:
            continue
        apartadas[pid] = deseada
        resto = {i: v for i, v in deseada.lineas.items() if i not in deseada.fijas}
        deseadas[(bono_id, pid)] = replace(deseada, lineas=resto) if resto else None
    return apartadas


def _devolver_fijas(
    bono_id: int,
    apartadas: Mapping[int, _Deseada],
    deseadas: Dict[Par, Optional[_Deseada]],
    fallidas: Mapping[Par, str],
    tenidas: Dict[Tuple[int, int], List[int]],
) -> None:
    """Puts the group-total lines `_apartar_fijas` set aside back, whole, with what the cap left of the others (a
    pair that failed stays failed); they hold all their units against a later exclusive bonus."""
    for pid, completa in apartadas.items():
        par = (bono_id, pid)
        if par in fallidas:
            continue
        actual = deseadas.get(par)
        fijas = {i: completa.lineas[i] for i in completa.fijas}
        lineas = {**(actual.lineas if actual is not None else {}), **fijas}
        cabecera = {**completa.cabecera, "monto_total": sum((m for _, m in lineas.values()), Decimal("0"))}
        deseadas[par] = replace(completa, cabecera=cabecera, lineas=lineas)
        for item_id, (cantidad, _) in fijas.items():
            tenidas[(pid, item_id)] = list(range(cantidad))


def _sin_fuera(
    bono: SellInBonoMarca, vigentes: List[_Pedido], deseadas: Dict[Par, Optional[_Deseada]], fuera: Fuera
) -> List[_Pedido]:
    """`vigentes` with the lines `fuera` takes out of the bonus's cap walk removed from their desired purchase (they
    take nothing); an operation left with no line desires nothing (no purchase) and leaves the walk."""
    quedan = []
    for pedido in vigentes:
        par = (bono.id, pedido.id)
        deseada = deseadas[par]
        lineas = {i: v for i, v in deseada.lineas.items() if not fuera(bono, i, pedido.fecha_factura)}
        if len(lineas) != len(deseada.lineas):
            deseadas[par] = replace(deseada, lineas=lineas) if lineas else None
        if lineas:
            quedan.append(pedido)
    return quedan


def _topear(
    bono: SellInBonoMarca,
    vigentes: List[_Pedido],
    deseadas: Dict[Par, Optional[_Deseada]],
    ocupado: Mapping[Tuple[int, int], Set[int]],
) -> Dict[Tuple[int, int], List[int]]:
    """Allocates the bonus's cap over its applying pairs (`vigentes`, in invoice order) through `tope.asignar`, each
    line without the units earlier bonuses it does not stack with took (`ocupado`, per (operation, item): their unit
    numbers, as `ocupadas`). Returns the unit numbers it took per (operation, item): the lowest free ones.

    Each desired line becomes a `tope.Linea` whose per-unit credit is its own amount over its units (a 100%
    "percentage" of that base: the amount is already in the bonus's currency, VAT and rate applied), so a line the
    cap leaves whole gets back exactly its amount, and the line that crosses it, or keeps only the free units, gets
    what sell out would give."""
    # Every desired line has units: the invoiced snapshot keeps CHECK(cantidad > 0), so `monto / cantidad` is safe.
    lineas: List[tope.Linea] = []
    origen: Dict[int, Tuple[int, int]] = {}  # venta_ref -> (pedido_id, item_id)
    libres: Dict[Tuple[int, int], List[int]] = {}
    for pedido in vigentes:
        for item_id, (cantidad, monto) in sorted(deseadas[(bono.id, pedido.id)].lineas.items()):
            ref = len(lineas)
            clave = (pedido.id, item_id)
            origen[ref] = clave
            libres[clave] = [u for u in range(cantidad) if u not in ocupado.get(clave, ())]
            lineas.append(
                tope.Linea(
                    canal="compra",
                    venta_ref=ref,
                    item_id=item_id,
                    fecha=pedido.fecha_factura,
                    unidades=cantidad,
                    base_unit=monto / cantidad,
                    ocupadas=cantidad - len(libres[clave]),
                )
            )
    campana = tope.Campana(
        tipo="porcentaje",
        moneda=bono.moneda,
        porcentaje=Decimal(100),
        tope_unidades=bono.tope_unidades,
        tope_monto=Decimal(bono.tope_monto) if bono.tope_monto is not None else None,
    )
    topeadas: Dict[int, Dict[int, Tuple[int, Decimal]]] = defaultdict(dict)
    por_linea: Dict[tope.Clave, int] = {}
    for consumo in tope.asignar(campana, lineas, por_linea=por_linea):
        pedido_id, item_id = origen[consumo.venta_ref]
        topeadas[pedido_id][item_id] = (consumo.unidades, consumo.monto)
    for pedido in vigentes:
        par = (bono.id, pedido.id)
        detalle = topeadas.get(pedido.id)
        if not detalle:
            deseadas[par] = None
            continue
        anterior = deseadas[par]
        cabecera = {**anterior.cabecera, "monto_total": sum((m for _, m in detalle.values()), Decimal("0"))}
        deseadas[par] = replace(anterior, cabecera=cabecera, lineas=detalle)
    return {origen[ref]: libres[origen[ref]][:n] for (_, ref, _), n in por_linea.items()}


def _motivo(pedido: Optional[_Pedido], bono: Optional[SellInBonoMarca]) -> str:
    if pedido is None:
        return f"{_etiqueta(bono)}: el pedido de compra ya no existe"
    return f"{_etiqueta(bono)}: el pedido ya no está alcanzado por el bono"


def _crear(db: Session, bono: SellInBonoMarca, pedido_id: int, deseada: _Deseada, lineas: List[_Linea]) -> None:
    compra = SellInCompra(
        **deseada.cabecera,
        cuenta_desde="compra",
        origen=ORIGEN,
        bono_id=bono.id,
        bono_pedido_id=pedido_id,
    )
    db.add(compra)
    db.flush()
    db.add(SellInCompraPedido(compra_id=compra.id, pedido_compra_id=pedido_id))
    por_item = {linea.item_id: linea for linea in lineas}
    items = []
    for item_id, (cantidad, monto) in sorted(deseada.lineas.items()):
        costo = _costo(por_item[item_id], compra.moneda, compra.tipo_cambio)
        items.append(
            SellInCompraItem(
                compra_id=compra.id,
                item_id=item_id,
                cantidad=cantidad,
                costo_base_unit=costo,
                monto_asignado=monto,
                porcentaje=_porcentaje_linea(
                    deseada.porcentajes.get(item_id), cantidad, monto, costo, compra.tipo == "porcentaje"
                ),
            )
        )
    db.add_all(items)
    db.flush()
    audit(db, compra, items, TipoAccion.SELL_IN_COMPRA_CREADA, compra.usuario_id)


def _actualizar(
    db: Session, compra: SellInCompra, actuales: List[SellInCompraItem], deseada: _Deseada, lineas: List[_Linea]
) -> Set[int]:
    """Updates the purchase in place when it differs (header, units, amounts or a line's %); returns the products
    touched (empty: nothing changed)."""
    antes_lineas = _lineas_de(actuales)
    por_item = {linea.item_id: linea for linea in lineas}
    # The cost each desired line keeps or takes: a changed line with an invoice price takes it; a line that stays
    # keeps its stored cost (fixing stored rows is a reviewed data fix, never a side effect of a reconcile), and so
    # does one with no invoice price (the product's cost stays frozen).
    costos: Dict[int, object] = {}
    for item in actuales:
        if item.item_id in deseada.lineas:
            cambia = antes_lineas[item.item_id] != deseada.lineas[item.item_id]
            costos[item.item_id] = (
                _costo(por_item[item.item_id], compra.moneda, compra.tipo_cambio)
                if cambia and _precio_factura(por_item[item.item_id])
                else item.costo_base_unit
            )
    for item_id in deseada.lineas:
        if item_id not in costos:
            costos[item_id] = _costo(por_item[item_id], compra.moneda, compra.tipo_cambio)
    porcentajes = {
        item_id: _porcentaje_linea(
            deseada.porcentajes.get(item_id), cantidad, monto, costos[item_id], deseada.cabecera["tipo"] == "porcentaje"
        )
        for item_id, (cantidad, monto) in deseada.lineas.items()
    }
    antes_porcentajes = {i.item_id: (Decimal(i.porcentaje) if i.porcentaje is not None else None) for i in actuales}
    cabecera_igual = all(getattr(compra, k) == v for k, v in deseada.cabecera.items())
    if cabecera_igual and antes_lineas == deseada.lineas and antes_porcentajes == porcentajes:
        return set()
    antes = _foto(compra, antes_lineas, antes_porcentajes)
    for k, v in deseada.cabecera.items():
        setattr(compra, k, v)
    for item in actuales:
        if item.item_id not in deseada.lineas:
            db.delete(item)
            continue
        if antes_lineas[item.item_id] != deseada.lineas[item.item_id]:
            item.cantidad, item.monto_asignado = deseada.lineas[item.item_id]
            item.costo_base_unit = costos[item.item_id]
        if antes_porcentajes[item.item_id] != porcentajes[item.item_id]:
            item.porcentaje = porcentajes[item.item_id]
    for item_id, (cantidad, monto) in sorted(deseada.lineas.items()):
        if item_id not in antes_lineas:
            db.add(
                SellInCompraItem(
                    compra_id=compra.id,
                    item_id=item_id,
                    cantidad=cantidad,
                    costo_base_unit=costos[item_id],
                    monto_asignado=monto,
                    porcentaje=porcentajes[item_id],
                )
            )
    db.flush()
    _audit_cambio(db, compra, antes, _foto(compra, deseada.lineas, porcentajes))
    return set(antes_lineas) | set(deseada.lineas)
