"""A `monto_total` campaign's split (sell-in-sell-out T26b, S34/S35): a pure function, no database.

The PM or an admin shares the campaign's one amount out by hand per product
(`sell_out_campana_items`): a % of the total (`reparto_porcentaje`, so it has
the total's sign) or a fixed amount (`reparto_monto`). A product's share
(`cuota`), in the campaign currency, rounded once to cents half away from zero
(like Postgres NUMERIC), spreads over that product's sales in the campaign's
dates by units (owner: not equal, not by units across products; the split
across products is the manual share). `repartir` gets the sales' net units
from `tope.asignar` (its returns handling), so a return inside the dates moves
the share to the units kept. Cents by cumulative rounding: a row's amount is
`cents(share * units up to it / product units) - what the rows before it got`,
so the product's rows add up exactly to its share. A row left with no money
(a share of a few cents over many sales) is not written.

VAT: with `monto_incluye_iva` a share is divided by its own product's VAT,
like a per-unit amount (`tope.credito_unitario`), then rounded to cents.

Not written, only reported (`resumen_monto_total`; readers count both on the
campaign's `fecha_hasta`, T26b2): a share whose product has no sale in the
dates ("Asignado sin ventas", net of VAT like the rows it would have written)
and the remainder nobody was given, total − Σ shares ("Sin asignar", as
loaded: it has no product, so no VAT rate to strip). A share of a product whose
costo SI override excludes the campaign (and no row carries) is neither: it is
"Sin asignar (producto excluido)" (`excluidas`, owner A3), counted like "Sin
asignar"; the other products' hand-set shares never grow to cover it.

By units (`criterio = 'unidades'`, tactical monto total S2 (b)): no stored share; the whole total spreads over
every net unit of the campaign's products in its dates (`repartir_por_unidades`), so it follows sales and returns
as the drain rebuilds it. Nothing is "Asignado sin ventas"; the total is "Sin asignar" only while no sale carries it.

Sell out in equal parts (`criterio = 'iguales'` on a sell out campaign, mapped by `criterio_sell_out` to
`IGUALES_VENDIDOS`; tactical iguales sell out S2/S3), owner: "Si es Sell Out lo que no haya vendido ese producto lo
consumió otro por ende no, el % no es para ese producto es para el que lo vendió". No stored share: every rebuild
splits the total in equal parts among the products with net units in `consumos` (`repartir_entre_vendidos`, cent-exact
through `sell_in.split`, a negative total by its absolute value), then each part spreads over its product's units like
a fixed share. Sell out `costo` (`COSTO_VENDIDOS`, orchestrator L2: the same owner rule) keeps its stored cost shares,
fixed when split, but only as weights: the total is split by them among the products that sold. A return that leaves a
product without net units moves its part to the others on the next rebuild, so
the rebuild of the last change dated inside the range is the end-of-range recalculation. Like `unidades`, nothing is
"Asignado sin ventas". Sell in's `iguales` and `costo` (a cost discount, "por más que no tenga venta se descuenta el
costo") keep their fixed shares: `sell_in.bonos_costo` passes the criterion unmapped.

Shares are checked, never repaired (`validar`, also run by `repartir` and
`resumen_monto_total`): a share must be a % or an amount, a fixed share has the
total's sign and |Σ shares| <= |total|, compared before rounding so a whole
split of an odd-cent total is not refused for its cents. Like `tope`, anything
inconsistent raises `ValueError`; the allocator fails the campaign with it.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

from app.services.sell_in.split import Line, split
from app.services.sell_out.tope import CIEN, Consumo, cents

Reparto = Tuple[Optional[Decimal], Optional[Decimal]]  # (reparto_porcentaje, reparto_monto): exactly one is set


@dataclass(frozen=True)
class MontoTotal:
    """What the split needs from a `monto_total` `SellOutCampana` and its shares."""

    monto_total: Decimal  # campaign currency; negative: a deduction (S35)
    repartos: Mapping[int, Reparto]  # item_id -> its share
    monto_incluye_iva: bool = False
    ivas: Mapping[int, Optional[Decimal]] = field(default_factory=dict)  # item_id -> its VAT rate, in percent
    # `SellOutCampana.reparto_criterio`; `unidades`: the total spreads over every unit, `repartos` unread.
    criterio: Optional[str] = None


UNIDADES = "unidades"
IGUALES = "iguales"
COSTO = "costo"
IGUALES_VENDIDOS = "iguales_vendidos"  # sell out's `iguales`: only the products that sold (module docstring)
COSTO_VENDIDOS = "costo_vendidos"  # sell out's `costo`: its stored cost shares weigh the products that sold
SIN_CUOTAS = (UNIDADES, IGUALES_VENDIDOS)  # no stored share is read
DINAMICOS = SIN_CUOTAS + (COSTO_VENDIDOS,)  # the split follows the sales: nothing waits for a product's sales
_DE_SELL_OUT = {IGUALES: IGUALES_VENDIDOS, COSTO: COSTO_VENDIDOS}


def criterio_sell_out(criterio: Optional[str]) -> Optional[str]:
    """The criterion a sell out campaign's `reparto_criterio` is split by here: `iguales` and `costo` among the
    products that sold (`IGUALES_VENDIDOS`, `COSTO_VENDIDOS`), any other as is."""
    return _DE_SELL_OUT.get(criterio, criterio)


class RepartoInvalido(ValueError):
    """The shares cannot be split as they stand, with what broke for a message to the operator (`causa`):
    `signo`, the product whose share does not have the total's sign (`item_id`); `excede`, the shares' sum over
    the total (`suma`, `total`, exact, before rounding: an excess may be below a cent); `sin_iva`, a product
    without a VAT rate on a campaign loaded with VAT (`item_id`); `fuera_de_alcance`, set by readers that know the
    reach (`resumen`), a share whose product is no longer in the campaign's groups (`item_id`)."""

    def __init__(
        self,
        message: str,
        *,
        causa: str = "excede",
        item_id: Optional[int] = None,
        suma: Optional[Decimal] = None,
        total: Optional[Decimal] = None,
    ) -> None:
        super().__init__(message)
        self.causa, self.item_id, self.suma, self.total = causa, item_id, suma, total


def _exacta(c: MontoTotal, item_id: int) -> Decimal:
    porcentaje, monto = c.repartos[item_id]
    if porcentaje is None and monto is None:
        raise ValueError(f"product {item_id} has no share: neither a percent nor an amount")
    return Decimal(monto) if porcentaje is None else Decimal(c.monto_total) * Decimal(porcentaje) / CIEN


def _cargada(c: MontoTotal, item_id: int) -> Decimal:
    return cents(_exacta(c, item_id))


def validar(c: MontoTotal) -> None:
    """Raises `RepartoInvalido` (a `ValueError`) when the shares cannot be split as they stand (module docstring)."""
    if c.criterio in DINAMICOS:
        return
    total = Decimal(c.monto_total)
    suma = Decimal(0)
    for item_id in c.repartos:
        exacta = _exacta(c, item_id)
        if (exacta < 0) != (total < 0):
            raise RepartoInvalido(
                f"product {item_id}'s share {exacta} does not have the total's sign", causa="signo", item_id=item_id
            )
        suma += exacta
    if abs(suma) > abs(total):
        raise RepartoInvalido(f"the shares ({cents(suma)}) exceed the total ({cents(total)})", suma=suma, total=total)


def cuota(c: MontoTotal, item_id: int) -> Decimal:
    """A product's share in the campaign currency, cents, net of its own VAT when loaded with it."""
    cargada = _cargada(c, item_id)
    if not c.monto_incluye_iva:
        return cargada
    iva = c.ivas.get(item_id)
    if iva is None:
        raise RepartoInvalido(f"product {item_id} has no VAT rate", causa="sin_iva", item_id=item_id)
    return cents(cargada / (1 + Decimal(iva) / CIEN))


def repartir(c: MontoTotal, consumos: Iterable[Consumo]) -> List[Consumo]:
    """The rows of the campaign: each product's share over its `consumos` (net units, sale order) by units."""
    if c.criterio == UNIDADES:
        return repartir_por_unidades(c, consumos)
    if c.criterio in (IGUALES_VENDIDOS, COSTO_VENDIDOS):
        return repartir_entre_vendidos(c, consumos)
    validar(c)
    consumos = [x for x in consumos if x.item_id in c.repartos and x.unidades > 0]
    totales: Dict[int, int] = {}
    for x in consumos:
        totales[x.item_id] = totales.get(x.item_id, 0) + x.unidades
    cuotas = {item_id: cuota(c, item_id) for item_id in totales}
    llevadas: Dict[int, Tuple[int, Decimal]] = {}  # item_id -> (units so far, money so far)
    salida = []
    for x in consumos:
        unidades, dado = llevadas.get(x.item_id, (0, Decimal("0.00")))
        unidades += x.unidades
        acumulado = cents(cuotas[x.item_id] * unidades / totales[x.item_id])
        llevadas[x.item_id] = (unidades, acumulado)
        if acumulado != dado:
            salida.append(Consumo(x.canal, x.venta_ref, x.item_id, x.fecha_venta, x.unidades, acumulado - dado))
    return salida


def repartir_por_unidades(c: MontoTotal, consumos: Iterable[Consumo]) -> List[Consumo]:
    """`reparto_criterio = 'unidades'`: the whole total over every net unit of `consumos`, whatever its product, so
    each unit gets the same share. Cents by cumulative rounding over all the rows (they add up exactly to the total);
    with `monto_incluye_iva` each row is then divided by its own product's VAT, like `cuota`."""
    consumos = [x for x in consumos if x.unidades > 0]
    total_unidades = sum(x.unidades for x in consumos)
    total = Decimal(c.monto_total)
    salida, unidades, dado = [], 0, Decimal("0.00")
    for x in consumos:
        unidades += x.unidades
        acumulado = cents(total * unidades / total_unidades)
        monto = acumulado - dado
        dado = acumulado
        if c.monto_incluye_iva:
            iva = c.ivas.get(x.item_id)
            if iva is None:
                raise RepartoInvalido(f"product {x.item_id} has no VAT rate", causa="sin_iva", item_id=x.item_id)
            monto = cents(monto / (1 + Decimal(iva) / CIEN))
        if monto:
            salida.append(Consumo(x.canal, x.venta_ref, x.item_id, x.fecha_venta, x.unidades, monto))
    return salida


def partes_iguales(total: Decimal, item_ids: Iterable[int]) -> Dict[int, Decimal]:
    """`{item_id: its part}` of `total` in equal parts over `item_ids`, adding up exactly to it (`sell_in.split`
    `por_unidad`, one unit each); a negative total is split by its absolute value and negated."""
    ids, total = sorted(set(item_ids)), cents(Decimal(total))
    if not ids or not total:
        return {}
    montos = split("por_unidad", abs(total), [Line(i, 1, Decimal(0)) for i in ids])
    signo = -1 if total < 0 else 1
    return {i: signo * m for i, m in zip(ids, montos)}


def partes_por_peso(total: Decimal, pesos: Mapping[int, Decimal]) -> Dict[int, Decimal]:
    """`{item_id: its part}` of `total` proportional to `pesos` (positive weights; a product without one gets no
    part), adding up exactly to it (`sell_in.split` `proporcional`); a negative total is split by its absolute value
    and negated."""
    ids, total = sorted(i for i, p in pesos.items() if p > 0), cents(Decimal(total))
    if not ids or not total:
        return {}
    montos = split("proporcional", abs(total), [Line(i, 1, Decimal(pesos[i])) for i in ids])
    signo = -1 if total < 0 else 1
    return {i: signo * m for i, m in zip(ids, montos)}


def repartir_entre_vendidos(c: MontoTotal, consumos: Iterable[Consumo]) -> List[Consumo]:
    """Sell out `iguales` / `costo` (module docstring): the total among the products with net units in `consumos`, in
    equal parts or weighted by each one's stored cost share, each part spread over its product's units by `repartir`
    as a fixed share."""
    consumos = [x for x in consumos if x.unidades > 0]
    vendidos = {x.item_id for x in consumos}
    if c.criterio == COSTO_VENDIDOS:
        pesos = {i: abs(_exacta(c, i)) for i in vendidos if i in c.repartos}
        partes = partes_por_peso(Decimal(c.monto_total), pesos)
    else:
        partes = partes_iguales(Decimal(c.monto_total), vendidos)
    fijo = replace(c, repartos={i: (None, m) for i, m in partes.items()}, criterio=None)
    return repartir(fijo, consumos)


def sin_ventas(c: MontoTotal, con_ventas: Iterable[int], excluidos: Iterable[int] = ()) -> Dict[int, Decimal]:
    """`{item_id: its share}` of the products whose share no row carries ("Asignado sin ventas", `cuota`).
    `excluidos`: products whose costo SI override excludes the campaign; their share is not "Asignado sin ventas"
    but "Sin asignar (producto excluido)" (`excluidas`)."""
    if c.criterio in DINAMICOS:  # no share is fixed per product: none is waiting for its sales
        return {}
    validar(c)
    fuera = set(con_ventas) | set(excluidos)
    return {i: cuota(c, i) for i in c.repartos if i not in fuera}


def excluidas(c: MontoTotal, con_ventas: Iterable[int], excluidos: Iterable[int]) -> Dict[int, Decimal]:
    """`{item_id: its share}` of the excluded products whose share no row carries (owner A3): it stays unassigned,
    the other products' hand-set shares never grow to cover it. Net of the product's VAT like its share (`cuota`)."""
    if c.criterio in DINAMICOS:  # the dynamic criteria already split among the products whose sales count
        return {}
    validar(c)
    con_ventas = set(con_ventas)
    return {i: cuota(c, i) for i in c.repartos if i in set(excluidos) and i not in con_ventas}


def resumen_monto_total(c: MontoTotal, con_ventas: Iterable[int], excluidos: Iterable[int] = ()) -> Dict[str, Decimal]:
    """`{asignado_sin_ventas, sin_asignar}`: what the campaign's rows do not carry (module docstring).
    `con_ventas`: the products with sales the campaign reaches in its dates, as the readers pass them: the products
    with a written row. `excluidos`: the products whose costo SI override excludes the campaign; their share is in
    neither amount but in `excluidas` ("Sin asignar (producto excluido)"). By `unidades`: all of it goes to the rows
    once any row carries it, else (no sale, or every sale returned in the dates, so no row) it is all "Sin asignar"."""
    if c.criterio in DINAMICOS:
        hay = bool(set(con_ventas))
        return {"asignado_sin_ventas": Decimal("0.00"), "sin_asignar": Decimal("0.00") if hay else cents(c.monto_total)}
    sin_ventas_ = sum(sin_ventas(c, con_ventas, excluidos).values(), Decimal("0.00"))
    asignado = sum((_cargada(c, i) for i in c.repartos), Decimal("0.00"))
    return {"asignado_sin_ventas": sin_ventas_, "sin_asignar": cents(Decimal(c.monto_total)) - asignado}
