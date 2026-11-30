"""The costo SI arithmetic (S1, S5, S9, S10), pure: no database, no clock.

A product starts at its first sell-in date with the stock it had then, valued at the historical list cost of that day
(`Inicio`). Every purchase invoice after that enters in two steps (S5, L3): its stored NET unit cost, then every
sell in that applies to it, all as a % of that same net and added up: 100 x (1 - 0.05 - 0.036) = 91.40 (L5). Then

    new average = (stock before x average + qty x net-net) / (stock before + qty)            (S1)

Sales, returns and adjustments never change the average: they only move the stock, which the caller reads before each
purchase (`Compra.stock_antes`). A stock of zero or less counts as zero, so the average restarts at that purchase's
net-net (S9, L4.6). Every product also resets at each manual change of its list cost (`Lista`, L23, L62 with or
without sell in): from that instant the average is the new list cost, and later purchases average from it. Averages are kept with 5
decimals (S10); each step uses the stored, rounded value, so the history can be re-derived from the stored rows alone.

A costo SI typed in Pricing (owner L69-L74, `overrides_vigentes`) is a reset too: back-dated, at 00:00 of its day,
after that day's bonus on the stock on hand and before its purchases and timed list changes; typed on its own day,
from that instant, like a GBP manual change (the later of the two has the last word). The typed value is the final
costo SI ('override' step). Ticked (`se_actualiza`), later purchases, manual list changes and sell ins move it as usual (the
caller drops the sell ins it excludes). Unticked (fijo), nothing moves it until the next override: manual list
changes are skipped, purchases add their units to the stock at the average in force and every sell in is dropped.

A brand bonus also lands on the stock on hand at 00:00 of its first day (owner L39-L41: "toda aplicación que sea por
marca tiene que aplicar [...] todo aplica igual"): on the start itself (`Inicio.sell_ins`) when it starts that day,
else as a 'sell_in' step (`Aplicacion`) that lowers the average in force by its % (net-net = average x (1 - %)),
before the purchases of that day. A per-unit amount (`SellIn.monto_unit`) is turned into the % of the cost it lands
on, never above it.

A suspicious purchase (owner L29) does not enter the average until a reviewer accepts it: its net unit price, before
sell ins, is below 1/10 or above 10x the reference, the average in force right before it (after a same-day list
re-anchor), or, with no average yet, the list cost on its date (`Compra.referencia_lista`). Without any reference it
is not checked. It becomes an 'excluido' step: its units are valued at the average in force, which carries forward
(at the reference when there was no average). Accepted (`aceptadas`), it averages in like any purchase. Either way
the step carries its reference, so the caller can list it for review.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import AbstractSet, Iterable, List, Optional, Tuple

DECIMALS = Decimal("0.00001")
CIEN = Decimal(100)
SOSPECHA_FACTOR = Decimal(10)  # L29: below 1/10 or above 10x the reference
FUENTE_REF_COSTO_SI = "costo_si"
FUENTE_REF_LISTA = "lista"


def redondear(value: Decimal) -> Decimal:
    """5 decimals, half up (S10)."""
    return value.quantize(DECIMALS, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class SellIn:
    """One sell in applied to a purchase: `origen` 'compra' (a Compras sell in, `ref` = `sell_in_compras.id`) or
    'bono' (a brand bonus such as a loyalty, `ref` = `sell_in_bonos_marca.id`), as a % of the purchase's net."""

    origen: str
    ref: int
    porcentaje: Decimal
    # On the stock on hand only: an amount per unit in the product's currency instead of a % (`porcentaje` is then 0),
    # turned into the % of the cost it lands on (`resolver`).
    monto_unit: Optional[Decimal] = None


@dataclass(frozen=True)
class Inicio:
    fecha: date
    stock: int
    costo_usd: Optional[Decimal]  # historical list cost in force; None: there is none
    # The brand bonuses that start on `fecha` (owner L39-L41): the starting stock gets them, as a % of its cost.
    sell_ins: Tuple[SellIn, ...] = ()
    # Where the start cost came from (L58): 'lista' (the row in force), 'factura' (the last pre-start invoice) or
    # 'lista_posterior' (the first list cost after the start, S2), with that row's iclh_id or the invoice's
    # ct_transaction. None: the start is unknown.
    fuente: Optional[str] = None
    ref: Optional[int] = None


@dataclass(frozen=True)
class Aplicacion:
    """The stock on hand at 00:00 of `fecha`, the first day of the brand bonuses in `sell_ins` (owner L41): it gets
    them at the average in force."""

    fecha: date
    stock: int  # available stock at that instant
    sell_ins: Tuple[SellIn, ...]


@dataclass(frozen=True)
class Lista:
    """A manual list-cost change (L23, L62: every product): from `momento` (the ERP row's own timestamp, L45) the
    average is `costo_usd`; `fecha` is that instant's day. Without `momento` it is in force from 00:00 of `fecha`."""

    fecha: date
    costo_usd: Decimal
    stock: int  # available stock at 00:00 of `fecha`
    momento: Optional[datetime] = None
    # A costo SI typed in Pricing (owner L69-L74): an 'override' step, from 00:00 of `fecha` when back-dated (no
    # `momento`), else from the instant it was typed, like a timed list change.
    # `se_actualiza` False (fijo): nothing after it moves the average until the next override.
    override: bool = False
    se_actualiza: bool = True


@dataclass(frozen=True)
class Compra:
    fecha: date  # supplier invoice date (S4, L4.4)
    ct_transaction: int
    cantidad: int
    costo_neto_usd: Decimal  # net unit cost in USD, before any sell in
    sell_ins: Tuple[SellIn, ...]
    stock_antes: int  # available stock right before it (S3), as the source reconstructed it
    tipo_cambio: Optional[Decimal] = None
    fuente_tc: Optional[str] = None  # 'usd' | 'ars' (in the product's currency) | 'manual' | 'pedido' | 'fecha_factura'
    en_compras: bool = False  # linked to a Compras operation (S7)
    referencia_lista: Optional[Decimal] = None  # list cost on its date: the L29 reference when there is no average
    # The unit price as loaded on the invoice, in its own currency (L29: what a reviewer looks for on the invoice).
    precio_factura: Optional[Decimal] = None
    moneda_factura: Optional[str] = None
    entrada: Optional[datetime] = None  # when its goods entered the depot (`it_cd`): orders it against a list change


@dataclass(frozen=True)
class Paso:
    """One step of a product's history: the average in force from `fecha` on, with its breakdown."""

    tipo: str  # 'inicio' | 'compra' | 'lista' (L23) | 'excluido' (L29) | 'sell_in' (L41) | 'override' (L69)
    fecha: date
    ct_transaction: Optional[int]
    cantidad: int
    costo_neto_usd: Optional[Decimal]
    sell_ins: Tuple[SellIn, ...]
    sell_in_pct: Decimal
    costo_neto_neto_usd: Optional[Decimal]
    stock_antes: int
    stock_base: int  # the stock the average weighs: stock_antes, or 0 when it was 0 or less (S9)
    stock_despues: int
    promedio_usd: Optional[Decimal]
    tipo_cambio: Optional[Decimal] = None
    fuente_tc: Optional[str] = None
    en_compras: bool = False
    # A suspicious purchase (L29), excluded or accepted: the cost it was checked against, and where it came from
    # ('costo_si' | 'lista'). Not stored in the steps: the review table keeps it.
    referencia: Optional[Decimal] = None
    fuente_ref: Optional[str] = None
    precio_factura: Optional[Decimal] = None  # the invoice's own unit price and currency, set with `referencia`
    moneda_factura: Optional[str] = None
    inicio_fuente: Optional[str] = None  # the start step only: `Inicio.fuente` / `Inicio.ref`
    inicio_ref: Optional[int] = None


def sospechoso(precio: Decimal, referencia: Optional[Decimal]) -> bool:
    """L29: below 1/10 or above 10x a positive reference; exactly 1/10 or 10x is not suspicious."""
    if referencia is None or referencia <= 0:
        return False
    return precio * SOSPECHA_FACTOR < referencia or precio > referencia * SOSPECHA_FACTOR


def neto_neto(neto: Decimal, sell_ins: Iterable[SellIn]) -> Tuple[Decimal, Decimal]:
    """(sum of the %, net-net): every sell in is a % of the same net and they add up (S5). Never below zero."""
    pct = sum((s.porcentaje for s in sell_ins), Decimal(0))
    return pct, redondear(max(neto * (1 - pct / CIEN), Decimal(0)))


def resolver(sell_ins: Iterable[SellIn], costo: Optional[Decimal]) -> Tuple[SellIn, ...]:
    """Each sell in as a % of `costo`: a per-unit amount is the % of it it takes, never above 100; with no cost it
    cannot be told and is left out (§7), a % is kept."""
    out = []
    for s in sell_ins:
        if s.monto_unit is None:
            out.append(s)
        elif costo is not None and costo > 0 and s.monto_unit > 0:
            pct = (min(s.monto_unit, costo) / costo * CIEN).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            out.append(SellIn(s.origen, s.ref, pct))
    return tuple(out)


def _aplicacion(a: Aplicacion, promedio: Optional[Decimal]) -> Paso:
    sell_ins = resolver(a.sell_ins, promedio)
    pct = sum((s.porcentaje for s in sell_ins), Decimal(0))
    nn = neto_neto(promedio, sell_ins)[1] if promedio is not None else None
    base = max(a.stock, 0)
    return Paso(
        tipo="sell_in",
        fecha=a.fecha,
        ct_transaction=None,
        cantidad=a.stock,
        costo_neto_usd=promedio,
        sell_ins=sell_ins,
        sell_in_pct=pct,
        costo_neto_neto_usd=nn,
        stock_antes=a.stock,
        stock_base=base,
        stock_despues=base,
        promedio_usd=nn,
    )


def _anclaje(lista: Lista, entrado: int = 0) -> Paso:
    """`entrado`: units whose goods entered on the change's day before a timed change (L45), from invoices of any
    date, on top of the 00:00 stock. Display only: the next purchase weighs its own stock before, never this one."""
    stock = lista.stock + (entrado if lista.momento is not None else 0)
    costo = redondear(lista.costo_usd)
    base = max(stock, 0)
    return Paso(
        tipo="override" if lista.override else "lista",
        fecha=lista.fecha,
        ct_transaction=None,
        cantidad=stock,
        costo_neto_usd=costo,
        sell_ins=(),
        sell_in_pct=Decimal(0),
        costo_neto_neto_usd=costo,
        stock_antes=stock,
        stock_base=base,
        stock_despues=base,
        promedio_usd=costo,
    )


def calcular(
    inicio: Inicio,
    compras: Iterable[Compra],
    listas: Iterable[Lista] = (),
    aceptadas: AbstractSet[int] = frozenset(),
    aplicaciones: Iterable[Aplicacion] = (),
) -> List[Paso]:
    """The product's history: its start, then one step per purchase in the given order, with every list-cost
    re-anchor (L23), every bonus on the stock on hand (`aplicaciones`, L41) and every Pricing override (a `Lista` with
    `override`) placed before the purchases of its own day (they are in force from 00:00). A suspicious purchase (L29)
    whose invoice is not in `aceptadas` is an 'excluido' step that leaves the average as it was. After a fijo override
    nothing moves the average until the next override (`_fija`)."""
    # On a shared day: an untimed re-anchor (00:00), then the bonus on the stock on hand (00:00), then a back-dated
    # Pricing override (00:00, the final value), then the timed list changes by instant, an override typed that day
    # among them by the instant it was typed (L62: a product with a bonus has them too, and a change made during the
    # day has the last word).
    pendientes: List[Lista | Aplicacion] = sorted(
        [*listas, *aplicaciones],
        key=lambda x: (
            x.fecha,
            getattr(x, "momento", None) is not None,
            0
            if getattr(x, "momento", None) is not None
            else 2
            if getattr(x, "override", False)
            else int(isinstance(x, Aplicacion)),
            getattr(x, "momento", None) or datetime.min,
        ),
    )
    costo_inicio = redondear(inicio.costo_usd) if inicio.costo_usd is not None else None
    sell_ins_inicio = resolver(inicio.sell_ins, costo_inicio)
    pct_inicio = sum((s.porcentaje for s in sell_ins_inicio), Decimal(0))
    # An unknown start cost stays unknown, bonus or not: never a 0 (§7).
    promedio = neto_neto(costo_inicio, sell_ins_inicio)[1] if costo_inicio is not None else None
    base_inicio = max(inicio.stock, 0)
    pasos = [
        Paso(
            tipo="inicio",
            fecha=inicio.fecha,
            ct_transaction=None,
            cantidad=inicio.stock,
            costo_neto_usd=costo_inicio,
            sell_ins=sell_ins_inicio,
            sell_in_pct=pct_inicio,
            costo_neto_neto_usd=promedio,
            stock_antes=inicio.stock,
            stock_base=base_inicio,
            stock_despues=base_inicio,
            promedio_usd=promedio,
            inicio_fuente=inicio.fuente,
            inicio_ref=inicio.ref,
        )
    ]
    dias = {x.fecha for x in pendientes if isinstance(x, Lista) and x.momento is not None}
    compras = list(compras)
    fijo = False  # after an unticked override, until the next one

    def avanzar(x: Lista | Aplicacion) -> None:
        nonlocal promedio, fijo
        if fijo and isinstance(x, Lista) and not x.override:
            return  # a manual list change does not move a fixed costo SI
        if fijo and isinstance(x, Aplicacion):
            x = replace(x, sell_ins=())  # nor does a bonus on the stock on hand
        pasos.append(_pendiente(x, promedio, compras))
        promedio = pasos[-1].promedio_usd
        if isinstance(x, Lista) and x.override:
            fijo = not x.se_actualiza

    for c in _por_instante(compras, dias):
        while pendientes and _antes(pendientes[0], c):
            avanzar(pendientes.pop(0))
        if c.cantidad <= 0:
            continue
        if fijo:
            pasos.append(_fija(c, promedio))
            continue
        pct, nn = neto_neto(c.costo_neto_usd, c.sell_ins)
        base = max(c.stock_antes, 0)
        precio = redondear(c.costo_neto_usd)
        referencia, fuente_ref = (promedio, FUENTE_REF_COSTO_SI) if promedio is not None else (None, None)
        if referencia is None and c.referencia_lista is not None:
            referencia, fuente_ref = redondear(c.referencia_lista), FUENTE_REF_LISTA
        if not sospechoso(precio, referencia):
            referencia = fuente_ref = None
        excluida = referencia is not None and c.ct_transaction not in aceptadas
        if excluida:
            promedio = promedio if promedio is not None else referencia
        elif base == 0 or promedio is None:
            promedio = nn
        else:
            promedio = redondear((base * promedio + c.cantidad * nn) / (base + c.cantidad))
        pasos.append(
            Paso(
                tipo="excluido" if excluida else "compra",
                fecha=c.fecha,
                ct_transaction=c.ct_transaction,
                cantidad=c.cantidad,
                costo_neto_usd=precio,
                sell_ins=c.sell_ins,
                sell_in_pct=pct,
                costo_neto_neto_usd=nn,
                stock_antes=c.stock_antes,
                stock_base=base,
                stock_despues=base + c.cantidad,
                promedio_usd=promedio,
                tipo_cambio=c.tipo_cambio,
                fuente_tc=c.fuente_tc,
                en_compras=c.en_compras,
                referencia=referencia,
                fuente_ref=fuente_ref,
                precio_factura=c.precio_factura if referencia is not None else None,
                moneda_factura=c.moneda_factura if referencia is not None else None,
            )
        )
    for x in pendientes:
        avanzar(x)
    return pasos


def _fija(c: Compra, promedio: Optional[Decimal]) -> Paso:
    """A purchase after a fijo override: its units enter the stock at the average in force, no sell in, no check."""
    base = max(c.stock_antes, 0)
    precio = redondear(c.costo_neto_usd)
    return Paso(
        tipo="compra",
        fecha=c.fecha,
        ct_transaction=c.ct_transaction,
        cantidad=c.cantidad,
        costo_neto_usd=precio,
        sell_ins=(),
        sell_in_pct=Decimal(0),
        costo_neto_neto_usd=neto_neto(c.costo_neto_usd, ())[1],
        stock_antes=c.stock_antes,
        stock_base=base,
        stock_despues=base + c.cantidad,
        promedio_usd=promedio,
        tipo_cambio=c.tipo_cambio,
        fuente_tc=c.fuente_tc,
        en_compras=c.en_compras,
    )


def _por_instante(compras: List[Compra], dias: AbstractSet[date]) -> List[Compra]:
    """The purchases in the given order, except that on a day with a timed list change (`dias`) that day's run is
    ordered by goods entry, so the list change falls between them by instant. Every other day keeps its order."""
    salida: List[Compra] = []
    i = 0
    while i < len(compras):
        j = i
        while j < len(compras) and compras[j].fecha == compras[i].fecha:
            j += 1
        tramo = compras[i:j]
        if compras[i].fecha in dias:
            tramo = _reordenar(tramo)
        salida += tramo
        i = j
    return salida


def _reordenar(tramo: List[Compra]) -> List[Compra]:
    """One day's purchases ordered by goods entry, each with its stock before moved to match. The source built every
    stock before in invoice order (`fuentes._stock_antes`): a same-day purchase with goods entry counts its units in
    the stock of those after it and not of those before it, so moving it across another adds or takes away its units
    there. A purchase without goods entry counts the same either way."""
    orden = sorted(range(len(tramo)), key=lambda k: tramo[k].entrada or datetime.min)
    salida: List[Compra] = []
    for n, k in enumerate(orden):
        ahora_antes = sum(tramo[g].cantidad for g in orden[:n] if g > k and tramo[g].entrada is not None)
        ahora_despues = sum(tramo[g].cantidad for g in orden[n + 1 :] if g < k and tramo[g].entrada is not None)
        salida.append(replace(tramo[k], stock_antes=tramo[k].stock_antes + ahora_antes - ahora_despues))
    return salida


def _antes(x: Lista | Aplicacion, c: Compra) -> bool:
    """Whether `x` goes before purchase `c`: an earlier day; on the same day a bonus on the stock on hand (00:00), or a
    list change made before the purchase's goods entered (L45: a list change counts from its own timestamp, so a PM
    re-pricing after an invoice has the last word)."""
    if x.fecha != c.fecha:
        return x.fecha < c.fecha
    if isinstance(x, Aplicacion) or x.momento is None or c.entrada is None:
        return True
    return x.momento <= c.entrada


def _pendiente(x: Lista | Aplicacion, promedio: Optional[Decimal], compras: Iterable[Compra] = ()) -> Paso:
    if isinstance(x, Aplicacion):
        return _aplicacion(x, promedio)
    return _anclaje(x, _entrado(x, compras))


def _entrado(lista: Lista, compras: Iterable[Compra]) -> int:
    """The units whose goods entered on a timed change's day, up to its instant (the same `<=` as `_antes`)."""
    if lista.momento is None:
        return 0
    return sum(
        c.cantidad
        for c in compras
        if c.cantidad > 0 and c.entrada is not None and c.entrada.date() == lista.fecha and c.entrada <= lista.momento
    )
