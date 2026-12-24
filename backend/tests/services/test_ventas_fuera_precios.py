"""Prices of a venta por fuera: what is typed is what the Odoo invoice totals, to the cent, and the price or markup of a
whole order reaches exactly the one that was typed. Invented figures."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace
from decimal import Decimal

import pytest

from app.services.ventas_fuera_precios import (
    CON_IVA,
    IMPORTE_CON_IVA,
    MARKUP,
    SIN_IVA,
    Linea,
    PrecioImposible,
    calcular,
    markup,
    repartir,
)

D = Decimal
TASAS = [D(t) for t in ("2.5", "5", "10.5", "21", "27")]
EXENTO = D(0)  # Pricing does not sell it here yet: the arithmetic holds


def _redondear(valor: float) -> float:
    """Odoo's `float_round` at two decimals, HALF-UP: with its tolerance for the noise of floats."""
    normal = valor * 100.0
    if not normal:
        return 0.0
    normal += math.copysign(2 ** (math.log2(abs(normal)) - 50), normal)
    entero = round(normal)
    return (normal + math.copysign(0.5, normal) if round(normal + 1) - entero != 1 else entero) / 100.0


@dataclass
class Factura:
    total: float  # `amount_total`: what the invoice says and ARCA gets as ImpTotal
    neto: float  # `amount_untaxed`
    neto_arca: float  # `vat_taxable_amount`: ImpNeto, the sum of the bases of each rate
    iva: float


def odoo(lineas: list[Linea]) -> Factura:
    """The invoice as Odoo 18 makes it, in floats as it does. Written from its source (`account.tax`'s
    `_round_tax_details_tax_amounts` and `_round_tax_details_base_lines`, l10n_ar's `_l10n_ar_get_amounts`), not from
    the code under test."""
    crudo, bases, impuestos = 0.0, {}, {}
    for ln in lineas:
        base = float(ln.neto) * float(ln.cantidad)
        crudo += base
        bases[ln.iva] = bases.get(ln.iva, 0.0) + base
        impuestos[ln.iva] = impuestos.get(ln.iva, 0.0) + base * float(ln.iva) / 100
    iva = round(sum(map(_redondear, impuestos.values())), 2)
    neto = _redondear(crudo)
    return Factura(round(neto + iva, 2), neto, round(sum(map(_redondear, bases.values())), 2), iva)


def coincide(lineas: list[Linea], totales) -> None:
    factura = odoo(lineas)
    assert (factura.neto, factura.total) == (float(totales.neto), float(totales.total))
    # ARCA: ImpTotal = ImpNeto + ImpIVA, with ImpNeto the sum of each rate's base.
    assert factura.neto_arca == factura.neto


def linea(valor="1000", cantidad=1, iva="21", modo=CON_IVA, **datos) -> Linea:
    valor = None if valor is None else D(valor)
    return Linea(nombre="Demo", cantidad=D(cantidad), iva=D(iva), modo=modo, valor=valor, **datos)


@pytest.mark.parametrize("iva", [*TASAS, EXENTO])
@pytest.mark.parametrize("cantidad", [1, 3, 10, 99_999])
def test_a_price_with_iva_totals_exactly_itself(iva, cantidad) -> None:
    lineas = [linea("1000", cantidad, iva)]
    totales = calcular(lineas)
    assert totales.total == 1000 * cantidad
    coincide(lineas, totales)


def test_two_decimals_would_miss_it() -> None:
    """Why the net keeps more than the two decimals it had: 826.45 x 10 with IVA is 10,000.05."""
    lineas = [linea("826.45", 10, modo=SIN_IVA)]
    assert calcular(lineas).total == D("10000.05")
    assert calcular([linea("1000", 10)]).total == D("10000.00")


def test_several_rates_and_quantities_never_miss_a_cent() -> None:
    azar, movidas = random.Random(18), 0
    for _ in range(4000):
        lineas = [
            linea(
                D(azar.randint(1, 9_999_999)) / 100,
                azar.choice([1, 2, 3, 7, 12, 144, 5000]),
                azar.choice([*TASAS, EXENTO]),
            )
            for _ in range(azar.randint(1, 8))
        ]
        totales = calcular(lineas)
        assert totales.total == sum(ln.valor * ln.cantidad for ln in lineas)
        coincide(lineas, totales)
        for ln in lineas:
            diferencia = abs(ln.importe * (1 + ln.iva / 100) - ln.valor * ln.cantidad)
            assert diferencia < D("0.005")  # moved or not, the line is still printed with what was typed
            movidas += diferencia > D("0.0001")
    assert movidas


def test_the_two_common_rates_in_every_combination_of_cents() -> None:
    """21 repeats every 1.21 and 10.5 every 2.21: these are all the ways their cents can meet."""
    for a in range(1, 122, 3):
        for b in range(1, 222):
            lineas = [linea(100 + D(a) / 100, 1, "21"), linea(100 + D(b) / 100, 1, "10.5")]
            totales = calcular(lineas)
            assert totales.total == lineas[0].valor + lineas[1].valor
            coincide(lineas, totales)


def test_unmoved_two_rates_would_miss_by_a_cent() -> None:
    """The case it is for: nets of 8.264 and 14.480 cents round down on their own and up together."""
    lineas = [linea("0.10", 1, "21", IMPORTE_CON_IVA), linea("0.16", 1, "10.5", IMPORTE_CON_IVA)]
    sin_mover = [replace(ln, neto=ln.valor / (1 + ln.iva / 100)) for ln in lineas]
    assert (odoo(sin_mover).total, odoo(sin_mover).neto_arca) != (0.26, odoo(sin_mover).neto)
    assert calcular(lineas).total == D("0.26")


def test_what_was_typed_without_iva_is_not_moved() -> None:
    lineas = [linea("33.33", 3, modo=SIN_IVA), linea("99.99", 1, "10.5"), linea("0.07", 7, "21")]
    totales = calcular(lineas)
    assert lineas[0].neto == D("33.33")
    coincide(lineas, totales)


def test_a_markup_is_over_the_cost_and_needs_it() -> None:
    lineas = [linea("30", 2, modo=MARKUP, costo=D("1065")), linea("30", 2, modo=MARKUP)]
    totales = calcular(lineas)
    assert (lineas[0].neto, lineas[1].neto) == (D("1384.50"), None)
    assert totales.neto == D("2769.00")
    assert markup(lineas[0].neto, lineas[0].costo) == 30
    assert markup(D(10), D(0)) is markup(D(10), None) is None


# --- the whole order ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("modo", [CON_IVA, SIN_IVA])
def test_the_price_of_the_order_is_reached_to_the_cent(modo) -> None:
    azar = random.Random(7)
    for _ in range(2000):
        lineas = [
            linea(
                D(azar.randint(1000, 500_000)) / 100,
                azar.choice([1, 2, 3, 7, 30]),
                azar.choice(TASAS),
                azar.choice([CON_IVA, SIN_IVA]),
                fijo=i > 0 and azar.random() < 0.3,
            )
            for i in range(azar.randint(1, 7))
        ]
        antes = calcular(lineas)
        fijos = [(ln.modo, ln.valor) for ln in lineas if ln.fijo]
        # Within what the free lines can take: never under what the fixed ones are worth.
        pedido = (antes.total if modo == CON_IVA else antes.neto) + D(azar.randint(-300, 90_000)) / 100
        repartir(lineas, modo, pedido)
        totales = calcular(lineas)
        assert (totales.total if modo == CON_IVA else totales.neto) == pedido
        coincide(lineas, totales)
        assert [(ln.modo, ln.valor) for ln in lineas if ln.fijo] == fijos


def test_the_price_of_the_order_keeps_the_proportions_and_the_cents_go_to_one_line() -> None:
    lineas = [linea("100", 1), linea("100", 1), linea("100", 1)]
    repartir(lineas, CON_IVA, D("100"))
    assert [ln.valor for ln in lineas] == [D("33.34"), D("33.33"), D("33.33")]
    lineas = [linea("300", 1), linea("100", 2)]
    repartir(lineas, CON_IVA, D("1000"))
    assert [(ln.modo, ln.valor) for ln in lineas] == [(IMPORTE_CON_IVA, D(600)), (IMPORTE_CON_IVA, D(400))]


def test_without_a_price_in_some_line_all_start_from_the_same_markup() -> None:
    lineas = [linea("999", 1, costo=D(100)), linea(None, 2, "10.5", costo=D(100))]
    repartir(lineas, SIN_IVA, D("450"))
    assert [ln.valor for ln in lineas] == [D("150"), D("300")]
    lineas[1] = linea(None, 2)
    with pytest.raises(PrecioImposible, match="Poné un precio en Demo"):
        repartir(lineas, SIN_IVA, D("450"))


def test_the_markup_of_the_order() -> None:
    lineas = [linea("1", 3, costo=D(100)), linea("1", 1, costo=D(1000)), linea("7", 1)]
    repartir(lineas, MARKUP, D("25"))
    calcular(lineas)
    assert [(ln.modo, ln.valor, ln.neto) for ln in lineas[:2]] == [(MARKUP, 25, 125), (MARKUP, 25, 1250)]
    assert (lineas[2].modo, lineas[2].valor) == (CON_IVA, 7)  # no cost: as it was
    # A fixed line keeps its price: the rest takes the order there, on totals and not on the average of the markups.
    lineas = [linea("150", 1, modo=SIN_IVA, costo=D(100), fijo=True), linea("1", 1, costo=D(1000))]
    repartir(lineas, MARKUP, D("20"))
    calcular(lineas)
    assert lineas[1].neto == D("1170.00")
    assert markup(sum(ln.importe for ln in lineas), D(1100)) == 20


@pytest.mark.parametrize(
    ("lineas", "modo", "valor", "texto"),
    [
        ([], CON_IVA, 10, "Agregá"),
        ([linea(fijo=True)], CON_IVA, 10, "Todas las líneas están fijas"),
        ([linea(None, fijo=True), linea()], CON_IVA, 10, "está fija y no tiene precio"),
        ([linea("1000", fijo=True), linea()], CON_IVA, 900, "líneas fijas"),
        ([linea("1000", fijo=True), linea()], CON_IVA, 1000, "líneas fijas"),
        ([linea(), linea(), linea()], CON_IVA, D("0.02"), "no alcanza"),
        ([linea()], MARKUP, 10, "tiene costo"),
        ([linea("9000", fijo=True, costo=D(1)), linea(costo=D(1))], MARKUP, 10, "cero o menos"),
    ],
)
def test_what_cannot_be_reached_is_refused_and_changes_nothing(lineas, modo, valor, texto) -> None:
    antes = [(ln.modo, ln.valor) for ln in lineas]
    with pytest.raises(PrecioImposible, match=texto):
        repartir(lineas, modo, D(valor))
    assert [(ln.modo, ln.valor) for ln in lineas] == antes
