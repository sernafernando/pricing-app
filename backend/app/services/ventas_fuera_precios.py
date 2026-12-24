"""The prices of a venta por fuera: from what the operator typed to the net price of each line and the totals of the
Odoo invoice. Pure arithmetic, no database: the screen and what is saved use this same code.

**What was typed rules.** A line's price is typed with IVA, without it, or as a markup; the price of the whole order
leaves each line with its share as an amount (`IMPORTE_*`), so the lines add up to it.

**How Odoo rounds** (18.0's `account.tax._round_base_lines_tax_details`, taxes not included in the price, company set
to `round_globally`): it keeps the whole unit price; the invoice's net is rounded once over ALL the lines, and the net
and the IVA of each rate once per rate. With one rate a price with IVA always comes back exact. With two, their nets may
be rounded the same way: Odoo's total misses by a cent and is not the sum of what ARCA gets by rate. `calcular` then
moves the net of some lines by less than half a cent, so the total is the typed one and both agree. A line typed without
IVA or as a markup is never moved.

**Markup** is the one of the por fuera sales (`ventas_fuera_pdf/listado`, Métricas): net / cost - 1, on Costo D (costo SI
in pesos x the Costo D factor), with no commissions. An order's is computed on its totals.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from itertools import product
from typing import Optional

CON_IVA, SIN_IVA, MARKUP = "con_iva", "sin_iva", "markup"
# The whole line's amount, given by the price of the order.
IMPORTE_CON_IVA, IMPORTE_SIN_IVA = "importe_con_iva", "importe_sin_iva"
MODOS = (CON_IVA, SIN_IVA, MARKUP, IMPORTE_CON_IVA, IMPORTE_SIN_IVA)

CIEN = Decimal(100)
CENTAVO = Decimal("0.01")
_MEDIO = Decimal("0.005")
# How far from a rounding limit a moved net stays, so that Odoo's floats fall on the same side.
_MARGEN = Decimal("0.00003")
# The most an amount is moved: with IVA it is still under half a cent, so the line prints what was typed.
_TOPE = Decimal("0.0039")
_PRECIO = Decimal("0.0000000001")  # `precio_neto`
_MARKUP = Decimal("0.000001")  # `price_entered`


class PrecioImposible(ValueError):
    """The price of the order cannot be reached; the message is for the operator."""


@dataclass
class Linea:
    nombre: str
    cantidad: Decimal
    iva: Decimal
    costo: Optional[Decimal] = None  # per unit, Costo D in pesos; None: unknown
    modo: Optional[str] = None
    valor: Optional[Decimal] = None
    fijo: bool = False
    neto: Optional[Decimal] = None  # per unit, what `calcular` leaves

    @property
    def importe(self) -> Optional[Decimal]:
        """Its net amount, unrounded."""
        return None if self.neto is None else self.neto * self.cantidad

    @property
    def con_iva(self) -> Optional[Decimal]:
        """Its amount with IVA when that is what was typed."""
        if self.neto is None:
            return None
        return {CON_IVA: lambda: self.valor * self.cantidad, IMPORTE_CON_IVA: lambda: self.valor}.get(
            self.modo, lambda: None
        )()


@dataclass(frozen=True)
class Totales:
    neto: Decimal
    iva: list[tuple[Decimal, Decimal]]  # (rate, amount), lowest rate first

    @property
    def total(self) -> Decimal:
        return self.neto + sum(importe for _, importe in self.iva)


def centavos(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, ROUND_HALF_UP)


def factor(iva: Decimal) -> Decimal:
    return 1 + iva / CIEN


def markup(neto: Optional[Decimal], costo: Optional[Decimal]) -> Optional[Decimal]:
    """In percent, two decimals."""
    return None if neto is None or not costo or costo < 0 else centavos((neto / costo - 1) * CIEN)


def sumar(renglones: Sequence[tuple[Decimal, Decimal]]) -> Totales:
    """The invoice's totals from each line's (rate, unrounded net amount), rounded as Odoo does."""
    bases: dict[Decimal, Decimal] = defaultdict(Decimal)
    for iva, importe in renglones:
        bases[iva] += importe
    return Totales(
        centavos(sum(bases.values(), Decimal(0))),
        [(iva, centavos(base * iva / CIEN)) for iva, base in sorted(bases.items())],
    )


def calcular(lineas: Sequence[Linea]) -> Totales:
    """Leave each line's `neto` (None when its price is missing, or is a markup without a cost) and add them up."""
    for linea in lineas:
        linea.neto = _neto(linea)
    completas = [ln for ln in lineas if ln.neto is not None]
    con_iva = [ln for ln in completas if ln.con_iva is not None]
    if con_iva:
        _cerrar(completas, con_iva, _total_cargado(completas))
    return sumar([(ln.iva, ln.importe) for ln in completas])


def _total_cargado(lineas: Sequence[Linea]) -> Decimal:
    """What the invoice has to total: in each rate, its amounts typed with IVA plus the rest with theirs. Where the
    price of the order was given without IVA, the net rules and its IVA falls where it falls."""
    total = Decimal(0)
    for iva in {ln.iva for ln in lineas}:
        propias = [ln for ln in lineas if ln.iva == iva]
        if any(ln.con_iva is not None for ln in propias) and all(ln.modo != IMPORTE_SIN_IVA for ln in propias):
            total += centavos(sum(ln.importe * factor(iva) if ln.con_iva is None else ln.con_iva for ln in propias))
        else:
            total += sumar([(iva, ln.importe) for ln in propias]).total
    return total


def _neto(linea: Linea) -> Optional[Decimal]:
    if linea.valor is None or (linea.modo == MARKUP and not linea.costo):
        return None
    if linea.modo == MARKUP:
        return centavos(linea.costo * (1 + linea.valor / CIEN))
    neto = linea.valor
    if linea.modo in (CON_IVA, IMPORTE_CON_IVA):
        neto /= factor(linea.iva)
    if linea.modo in (IMPORTE_CON_IVA, IMPORTE_SIN_IVA):
        neto /= linea.cantidad
    return neto.quantize(_PRECIO, ROUND_HALF_UP)


@dataclass(frozen=True)
class _Tramo:
    """Between `desde` and `hasta`, the base of a rate rounds to `neto` and its IVA to `importe`."""

    desde: Decimal
    hasta: Decimal
    neto: Decimal
    importe: Decimal


def _cerrar(lineas: Sequence[Linea], movibles: Sequence[Linea], total: Decimal) -> None:
    """Move the lines typed with IVA the least it takes for the invoice to total `total`, and its net to be the sum of
    the nets of its rates."""
    bases: dict[Decimal, Decimal] = defaultdict(Decimal)
    for linea in lineas:
        bases[linea.iva] += linea.importe
    # The biggest of each rate: it is where it shows the least.
    mueve = {ln.iva: ln for ln in sorted(movibles, key=lambda ln: ln.importe)}
    opciones = [_tramos(base, iva, mueve.get(iva)) for iva, base in bases.items()]
    mejor: Optional[list[Decimal]] = None
    for tramos in product(*opciones):
        neto = sum(t.neto for t in tramos)
        if neto + sum(t.importe for t in tramos) != total:
            continue
        movidas = _ubicar(list(bases.values()), tramos, neto)
        if movidas and (mejor is None or sum(map(abs, movidas)) < sum(map(abs, mejor))):
            mejor = movidas
    for iva, cambio in zip(bases, mejor or []):
        if cambio:
            linea = mueve[iva]
            linea.neto = (linea.neto + cambio / linea.cantidad).quantize(_PRECIO, ROUND_HALF_UP)


def _tramos(base: Decimal, iva: Decimal, linea: Optional[Linea]) -> list[_Tramo]:
    tasa = iva / CIEN
    if linea is None:
        return [_Tramo(base, base, centavos(base), centavos(base * tasa))]
    desde, hasta = base - _TOPE, base + _TOPE
    # Where the net, or the IVA, goes to the next cent.
    cortes = [centavos(base) - _MEDIO, centavos(base) + _MEDIO]
    if tasa:
        cortes += [(centavos(base * tasa) + medio) / tasa for medio in (-_MEDIO, _MEDIO)]
    limites = [desde, *sorted(c for c in cortes if desde < c < hasta), hasta]
    margen = _MARGEN + linea.cantidad * _PRECIO
    return [
        _Tramo(a + margen, b - margen, centavos((a + b) / 2), centavos((a + b) / 2 * tasa))
        for a, b in zip(limites, limites[1:])
        if a + margen <= b - margen
    ]


def _ubicar(bases: Sequence[Decimal], tramos: Sequence[_Tramo], neto: Decimal) -> Optional[list[Decimal]]:
    """The least each base moves to be in its stretch with all of them adding up to `neto`, or None."""
    lugares = [min(max(base, t.desde), t.hasta) for base, t in zip(bases, tramos)]
    suma = sum(lugares)
    falta = min(max(suma, neto - _MEDIO + _MARGEN), neto + _MEDIO - _MARGEN) - suma
    for i, tramo in enumerate(tramos):
        paso = min(max(falta, tramo.desde - lugares[i]), tramo.hasta - lugares[i])
        lugares[i] += paso
        falta -= paso
    return None if falta else [lugar - base for lugar, base in zip(lugares, bases)]


# --- The whole order ---------------------------------------------------------------------------------------------


def repartir(lineas: Sequence[Linea], modo: str, valor: Decimal) -> None:
    """Give the order a total (`CON_IVA` or `SIN_IVA`) or a markup: change what the lines that are not `fijo` have
    typed. Raises `PrecioImposible`, and then nothing changed."""
    if not lineas:
        raise PrecioImposible("Agregá un producto antes de poner el precio del pedido.")
    calcular(lineas)
    libres = [ln for ln in lineas if not ln.fijo]
    if not libres:
        raise PrecioImposible("Todas las líneas están fijas: soltá alguna para poder repartir.")
    for linea in lineas:
        if linea.fijo and linea.neto is None:
            raise PrecioImposible(f"{linea.nombre} está fija y no tiene precio.")
    if modo == MARKUP:
        _repartir_markup(lineas, valor)
    else:
        _repartir_importe(lineas, libres, modo, valor)


def _repartir_markup(lineas: Sequence[Linea], valor: Decimal) -> None:
    """The same markup for every free line, the one that takes the order to `valor`: with nothing fixed, that one. A
    line without cost is in neither side of the account."""
    con_costo = [ln for ln in lineas if ln.costo]
    libres = [ln for ln in con_costo if not ln.fijo]
    if not libres:
        raise PrecioImposible("Ningún producto que se pueda cambiar tiene costo: no se puede usar el markup.")
    propio = valor
    fijas = [ln for ln in con_costo if ln.fijo]
    if fijas:
        buscado = sum(ln.costo * ln.cantidad for ln in con_costo) * (1 + valor / CIEN) - sum(ln.importe for ln in fijas)
        propio = (buscado / sum(ln.costo * ln.cantidad for ln in libres) - 1) * CIEN
        propio = propio.quantize(_MARKUP, ROUND_HALF_UP)
    if any(centavos(ln.costo * (1 + propio / CIEN)) <= 0 for ln in libres):
        raise PrecioImposible("No se puede llegar a ese markup: el resto de las líneas quedaría en cero o menos.")
    for linea in libres:
        linea.modo, linea.valor = MARKUP, propio


def _repartir_importe(lineas: Sequence[Linea], libres: Sequence[Linea], modo: str, valor: Decimal) -> None:
    """In proportion to what each line is worth now, or all from the same markup over cost when one has no price. The
    cents left over go to the biggest."""
    con_iva = modo == CON_IVA
    sin_precio = [ln for ln in libres if ln.neto is None]
    if sin_precio:
        for linea in libres:
            if not linea.costo:
                raise PrecioImposible(f"Poné un precio en {linea.nombre}: no tiene costo para calcularlo.")
        pesos = [ln.costo * ln.cantidad for ln in libres]
    else:
        pesos = [ln.importe for ln in libres]
    if con_iva:
        pesos = [peso * factor(ln.iva) for peso, ln in zip(pesos, libres)]

    def llegado(totales: Totales) -> Decimal:
        return totales.total if con_iva else totales.neto

    fijas = [ln for ln in lineas if ln.fijo]
    a_repartir = valor - llegado(sumar([(ln.iva, ln.importe) for ln in fijas]))
    importes = [(a_repartir * peso / sum(pesos)).quantize(CENTAVO, ROUND_DOWN) for peso in pesos]
    antes = [(ln.modo, ln.valor) for ln in libres]
    alcanza = False
    # The biggest line takes the cents left over. Hardly ever the roundings of the fixed ones skip that very total: the
    # cents in the next line find it.
    for recibe in sorted(range(len(libres)), key=lambda i: -pesos[i]):
        prueba = list(importes)
        falta = a_repartir - sum(importes)
        for _ in range(4):
            prueba[recibe] += falta
            if min(prueba) <= 0:
                break
            alcanza = True
            for linea, importe in zip(libres, prueba):
                linea.modo, linea.valor = (IMPORTE_CON_IVA if con_iva else IMPORTE_SIN_IVA), importe
            falta = valor - llegado(calcular(lineas))
            if not falta:
                return
    for linea, (modo_anterior, valor_anterior) in zip(libres, antes):
        linea.modo, linea.valor = modo_anterior, valor_anterior
    calcular(lineas)
    if alcanza:
        raise PrecioImposible("No se puede llegar justo a ese total con las líneas fijas: probá con un centavo más.")
    if fijas:
        raise PrecioImposible("No se puede llegar a ese total: con las líneas fijas, al resto no le queda importe.")
    raise PrecioImposible("Ese total no alcanza para todas las líneas.")
