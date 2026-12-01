"""Sell-out cap allocation (sell-in-sell-out T7): a pure function, no database.

A campaign has ONE cap shared by every product of all its groups (owner,
2026-10-19), in units (`tope_unidades`), money (`tope_monto`, in the campaign
currency), both, or none. `asignar` gives one campaign's sales their credit
until the cap runs out and returns exactly the `sell_out_consumos` rows to
store. It is a function of its inputs only: the allocator rebuilds a whole
campaign from scratch on every recompute, so a late sale dated earlier
displaces a later one, and a cancellation frees units for the next sale.

Ordering (deterministic, the same tuple sell in uses in `sell_in.fifo`):
`(fecha, unidades < 0, canal, venta_ref)`. A day's returns come after its
sales: dates carry no time, so a same-day return must find its sale done.

A sale takes the units the cap still has left, so the line that reaches the
cap is split: it keeps only what was left. With a money cap, the line that
reaches it takes the units needed to cover the money left (rounded up) and
its amount is capped at that money.

`ocupadas` are the line's units already taken by an exclusive (non
`acumulable`) campaign with precedence; only the rest is available here. On a
return they are the returned units given back to that campaign instead.

Returns mirror sell in (`sell_in.fifo`, owner's decision 2026-10-17): a return
(`unidades < 0`) frees its units, in order, from
1. its `objetivo`, the sale it reverses (resolved by the caller, like
   `sell_in.costing.resolver_objetivos`), up to what that sale still holds here;
2. then the most recent earlier sale OF THE SAME PRODUCT still holding units.
   A return carrying a `cliente` (a fuera credit note, diagnosis 4a) looks only
   at its own customer's earlier sales of its own channel, never another
   channel's or another customer's.
Freed units and money go to LATER sales of any channel, in order: the cap is
ONE pool for every channel (owner, verbatim: "si tienen un total se resta por
igual no por separado, si tenés un tope de 70 y se venden primero 70 por ml en
ventas por fuera no entra ninguna, y viceversa."). A return finding nothing to
free frees nothing. A sale whose units all go back leaves no row.

Amount per unit, in the campaign currency (VAT: owner, 2026-10-20; sell out
applies against the net without VAT):
- `por_unidad`: the line's product's own amount (`montos_item`, T22b: legacy
  grouped offsets) or else `monto_unit`, divided by `1 + iva_pct / 100` of the
  line's own product when the campaign was loaded with VAT (`monto_incluye_iva`).
  Every product shares the one cap, whatever its amount;
- `porcentaje`: `base_unit * porcentaje / 100`. The caller passes the base
  without VAT already (the cost, or the net sale price) converted to the
  campaign currency, so `monto_incluye_iva` does not apply to it.
- `monto_total` (T26b): none. Its rows only carry the units each sale keeps
  (returns as above, never capped); the allocator then spreads each product's
  share over them (`reparto.repartir`).

Rounding: the unit amount is kept unrounded; each row's amount is
`units * unit amount` rounded ONCE to cents, half up (like Postgres NUMERIC).
The money cap is enforced on those rounded amounts, so the stored rows never
add up to more than `tope_monto`. When a return shrinks a row, its amount
becomes its remaining units' rounded worth. That is never more than it held: a
capped row holds at most `ceil(money / unit amount)` units, so all but one of
them are worth less than its money.

`por_linea`, when given, receives `{(canal, venta_ref, item_id): units}` for every line
with units available here: what a sale took when its turn came (a later return
does not change it) and what a return freed. The allocator passes it on as
`ocupadas` to the campaigns this one takes precedence over.

Inputs are checked, never repaired: anything inconsistent raises `ValueError`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

CENT = Decimal("0.01")
CIEN = Decimal(100)

Clave = Tuple[str, int, int]  # (canal, venta_ref, item_id): a combo sale is one line per component


@dataclass(frozen=True)
class Campana:
    """What the allocation needs from a `SellOutCampana`."""

    tipo: str  # 'por_unidad' | 'porcentaje' | 'monto_total'
    moneda: str  # every amount here is in this currency
    monto_unit: Optional[Decimal] = None
    porcentaje: Optional[Decimal] = None
    monto_incluye_iva: bool = False
    tope_unidades: Optional[int] = None
    tope_monto: Optional[Decimal] = None
    # `por_unidad` only: item_id -> that product's own amount per unit, instead of `monto_unit`
    montos_item: Mapping[int, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class Linea:
    """A sale line (`unidades > 0`) or a return (`unidades < 0`) of a campaign product."""

    canal: str
    venta_ref: int
    item_id: int
    fecha: date
    unidades: int
    iva_pct: Decimal = Decimal(0)  # the product's own VAT rate, in percent
    base_unit: Optional[Decimal] = None  # `porcentaje` only: per unit, campaign currency, without VAT
    ocupadas: int = 0
    objetivo: Optional[Tuple[str, int]] = None  # a return's original (canal, venta_ref), when the caller resolved one
    cliente: Optional[str] = None  # fuera: the customer; a return with one frees only that customer's sales


@dataclass(frozen=True)
class Consumo:
    """One `sell_out_consumos` row (without `campana_id` and `tc_venta`, set by the writer)."""

    canal: str
    venta_ref: int
    item_id: int
    fecha_venta: date
    unidades: int
    monto: Decimal  # campaign currency, cents


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def credito_unitario(campana: Campana, linea: Linea) -> Decimal:
    """One unit's credit of `linea`, unrounded, in the campaign currency (module docstring)."""
    if campana.tipo == "porcentaje":
        if linea.base_unit is None:
            raise ValueError(f"sale {(linea.canal, linea.venta_ref)} has no percentage base")
        return linea.base_unit * campana.porcentaje / CIEN
    if campana.tipo == "monto_total":
        return Decimal(0)
    monto = campana.montos_item.get(linea.item_id, campana.monto_unit)
    if campana.monto_incluye_iva:
        return monto / (1 + linea.iva_pct / CIEN)
    return monto


def _validar(campana: Campana, lineas: List[Linea]) -> None:
    if campana.tipo == "por_unidad":
        if campana.monto_unit is None or campana.monto_unit < 0:
            raise ValueError("a per-unit campaign needs a non-negative monto_unit")
        for item_id, monto in campana.montos_item.items():
            if monto is None or monto <= 0:
                raise ValueError(f"product {item_id} needs a positive amount")
    elif campana.tipo == "porcentaje":
        if campana.porcentaje is None or campana.porcentaje < 0:
            raise ValueError("a percentage campaign needs a non-negative porcentaje")
    elif campana.tipo == "monto_total":
        if campana.tope_unidades is not None or campana.tope_monto is not None:
            raise ValueError("a monto_total campaign has no cap: the total is its cap")
    else:
        raise ValueError(f"unknown campaign tipo {campana.tipo!r}")
    if campana.tope_unidades is not None and campana.tope_unidades <= 0:
        raise ValueError("tope_unidades must be positive")
    if campana.tope_monto is not None and campana.tope_monto <= 0:
        raise ValueError("tope_monto must be positive")
    vistas = set()
    for linea in lineas:
        clave = (linea.canal, linea.venta_ref, linea.item_id)
        if clave in vistas:
            raise ValueError(f"sale {clave} appears more than once")
        vistas.add(clave)
        if not 0 <= linea.ocupadas <= abs(linea.unidades):
            raise ValueError(f"sale {clave} has ocupadas {linea.ocupadas} for {linea.unidades} units")
        if linea.iva_pct < 0:
            raise ValueError(f"sale {clave} has a negative iva_pct")
        if linea.base_unit is not None and linea.base_unit < 0:
            raise ValueError(f"sale {clave} has a negative base")


def asignar(campana: Campana, lineas: Iterable[Linea], por_linea: Optional[Dict[Clave, int]] = None) -> List[Consumo]:
    """The consumption rows of ONE campaign, in sale order; see the module docstring for `por_linea`."""
    lineas = sorted(lineas, key=lambda x: (x.fecha, x.unidades < 0, x.canal, x.venta_ref))
    _validar(campana, lineas)
    unidades_libres = campana.tope_unidades  # None: no unit cap
    monto_libre = None if campana.tope_monto is None else cents(campana.tope_monto)  # None: no money cap
    # sale -> [units, amount, unit amount], in the order the sales were processed
    tenencia: Dict[Clave, List] = {}
    ventas: Dict[Clave, Linea] = {}
    for linea in lineas:
        clave = (linea.canal, linea.venta_ref, linea.item_id)
        disponibles = abs(linea.unidades) - linea.ocupadas
        if disponibles == 0:
            continue
        if linea.unidades > 0:
            unitario = credito_unitario(campana, linea)
            toma = disponibles
            if unidades_libres is not None:
                toma = min(toma, unidades_libres)
            if monto_libre is not None and unitario > 0:
                toma = min(toma, math.ceil(monto_libre / unitario))
            if toma <= 0:
                continue
            monto = cents(unitario * toma)
            if monto_libre is not None:
                monto = min(monto, monto_libre)
                monto_libre -= monto
            if unidades_libres is not None:
                unidades_libres -= toma
            tenencia[clave] = [toma, monto, unitario]
            ventas[clave] = linea
            if por_linea is not None:
                por_linea[clave] = toma
            continue
        # A return: its target first, then the latest earlier holder of the same product.
        mismo_producto = [
            c
            for c in reversed(tenencia)
            if ventas[c].item_id == linea.item_id
            and (linea.cliente is None or (ventas[c].canal, ventas[c].cliente) == (linea.canal, linea.cliente))
        ]
        objetivo = (*linea.objetivo, linea.item_id) if linea.objetivo is not None else None
        candidatas = [objetivo] if objetivo in mismo_producto else []
        candidatas += [c for c in mismo_producto if c != objetivo]
        falta = disponibles
        for candidata in candidatas:
            if falta == 0:
                break
            unidades, monto, unitario = tenencia[candidata]
            suelta = min(falta, unidades)
            restante = unidades - suelta
            nuevo_monto = cents(unitario * restante)  # <= monto: see the module docstring
            tenencia[candidata] = [restante, nuevo_monto, unitario]
            falta -= suelta
            if unidades_libres is not None:
                unidades_libres += suelta
            if monto_libre is not None:
                monto_libre += monto - nuevo_monto
        if por_linea is not None:
            por_linea[clave] = disponibles - falta
    return [
        Consumo(
            canal=clave[0],
            venta_ref=clave[1],
            item_id=ventas[clave].item_id,
            fecha_venta=ventas[clave].fecha,
            unidades=unidades,
            monto=monto,
        )
        for clave, (unidades, monto, _) in tenencia.items()
        if unidades > 0
    ]
