"""Costo SI engine (sell-in-costo-si T2): the moving weighted average per product, pure (no database).

Spec: handoffs/sell-in-costo-si-feature.md S1, S5, S9, S10. Invented numbers except Alejandro's L1 table, which is the
owner's own example and must be reproduced exactly.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from app.services.costo_si.engine import Aplicacion, Compra, Inicio, Lista, SellIn, calcular

D = Decimal


def _compra(dia: int, cantidad: int, neto: str, stock_antes: int, *pcts: str) -> Compra:
    return Compra(
        fecha=date(2026, 11, dia),
        ct_transaction=1000 + dia,
        cantidad=cantidad,
        costo_neto_usd=D(neto),
        sell_ins=tuple(SellIn("compra", i, D(p)) for i, p in enumerate(pcts, 1)),
        stock_antes=stock_antes,
    )


def test_alejandros_l1_table_is_reproduced_exactly() -> None:
    """S1: 200 at 25; A +100 at 22 -2.5 %; a sale of 20 (stock 280); B +50 at 20 -5 %; C +50 at 21 -2 %."""
    pasos = calcular(
        Inicio(fecha=date(2026, 11, 1), stock=200, costo_usd=D("25")),
        [
            _compra(2, 100, "22", 200, "2.5"),
            _compra(3, 50, "20", 280, "5"),
            _compra(4, 50, "21", 330, "2"),
        ],
    )

    assert [(p.tipo, p.stock_despues, p.costo_neto_neto_usd, p.promedio_usd) for p in pasos] == [
        ("inicio", 200, D("25.00000"), D("25.00000")),
        ("compra", 300, D("21.45000"), D("23.81667")),
        ("compra", 330, D("19.00000"), D("23.08687")),
        ("compra", 380, D("20.58000"), D("22.75702")),
    ]
    # S10: stored with 5 decimals (shown with 2 by the readers).
    assert all(p.promedio_usd.as_tuple().exponent == -5 for p in pasos)


def test_a_sale_changes_only_the_stock_never_the_average() -> None:
    """S1/S12: between purchases the average stays; only the stock read before the next purchase moved."""
    pasos = calcular(Inicio(date(2026, 11, 1), 200, D("25")), [_compra(2, 100, "22", 200, "2.5")])

    assert pasos[-1].promedio_usd == D("23.81667")
    assert pasos[-1].stock_antes == 200


def test_every_sell_in_is_a_percent_of_the_same_net_and_they_add_up() -> None:
    """S5 (L5): 100 x (1 - 0.05 - 0.036) = 91.40, not 100 x 0.95 x 0.964."""
    (_, paso) = calcular(Inicio(date(2026, 11, 1), 0, D("80")), [_compra(2, 10, "100", 0, "5", "3.6")])

    assert paso.sell_in_pct == D("8.6")
    assert paso.costo_neto_neto_usd == D("91.40000")
    assert [s.porcentaje for s in paso.sell_ins] == [D("5"), D("3.6")]


def test_a_purchase_without_sell_in_still_enters_the_average() -> None:
    """S4 (L2.3): "sí entran, porque si mañana entra una factura tiene que tener el promedio"."""
    (_, paso) = calcular(Inicio(date(2026, 11, 1), 100, D("10")), [_compra(2, 100, "20", 100)])

    assert paso.costo_neto_neto_usd == D("20.00000")
    assert paso.promedio_usd == D("15.00000")


def test_negative_stock_at_a_purchase_counts_as_zero_and_restarts_the_average() -> None:
    """S9 (L4.6): "Si está negativo, calculalo como 0, arrancaría con el stock nuevo directamente"."""
    (_, negativo) = calcular(Inicio(date(2026, 11, 1), 50, D("30")), [_compra(2, 40, "20", -7, "10")])

    assert negativo.stock_antes == -7  # what the source said, kept for the breakdown
    assert negativo.stock_base == 0
    assert negativo.stock_despues == 40
    assert negativo.promedio_usd == D("18.00000")


def test_zero_stock_at_a_purchase_restarts_too() -> None:
    (_, cero) = calcular(Inicio(date(2026, 11, 1), 50, D("30")), [_compra(2, 10, "12", 0)])

    assert cero.promedio_usd == D("12.00000")


def test_a_start_without_a_historical_cost_starts_at_the_first_purchase() -> None:
    """No list cost before the start: there is nothing to weigh the old stock with, so the first purchase sets it."""
    pasos = calcular(Inicio(date(2026, 11, 1), 30, None), [_compra(2, 10, "12", 30)])

    assert pasos[0].promedio_usd is None
    assert pasos[1].promedio_usd == D("12.00000")


def test_a_timed_list_change_falls_between_the_day_s_purchases_by_goods_entry() -> None:
    """L45: a list change counts from its own instant. Invoice 1 entered at 15:00, invoice 2 at 09:00 (given in
    invoice order), the list changed at 12:00: invoice 2, then the list, then invoice 1."""

    def compra(ct: int, hora: int, neto: str) -> Compra:
        return Compra(
            fecha=date(2026, 11, 10),
            ct_transaction=ct,
            cantidad=10,
            costo_neto_usd=D(neto),
            sell_ins=(),
            stock_antes=0,
            entrada=datetime(2026, 11, 10, hora),
        )

    pasos = calcular(
        Inicio(fecha=date(2026, 11, 1), stock=0, costo_usd=D("10")),
        [compra(1, 15, "20"), compra(2, 9, "30")],
        listas=[Lista(date(2026, 11, 10), D("50"), 0, datetime(2026, 11, 10, 12))],
    )

    assert [(p.tipo, p.ct_transaction) for p in pasos] == [
        ("inicio", None),
        ("compra", 2),
        ("lista", None),
        ("compra", 1),
    ]


def test_reordering_a_day_s_purchases_by_goods_entry_moves_their_stock_before_too() -> None:
    """The source reconstructs each stock before in invoice order (00:00 stock 100: invoice 1 sees 100, invoice 2
    sees 100 + invoice 1's 10). Once invoice 2 (09:00) goes first, it sees 100 and invoice 1 (15:00) sees 120."""

    def compra(ct: int, hora: int, cantidad: int, stock_antes: int) -> Compra:
        return Compra(date(2026, 11, 10), ct, cantidad, D("20"), (), stock_antes, entrada=datetime(2026, 11, 10, hora))

    pasos = calcular(
        Inicio(fecha=date(2026, 11, 1), stock=100, costo_usd=D("10")),
        [compra(1, 15, 10, 100), compra(2, 9, 20, 110)],
        listas=[Lista(date(2026, 11, 10), D("50"), 100, datetime(2026, 11, 10, 12))],
    )

    assert [(p.ct_transaction, p.stock_antes) for p in pasos if p.tipo == "compra"] == [(2, 100), (1, 120)]


def test_a_timed_list_change_after_a_same_day_purchase_shows_the_stock_at_its_instant() -> None:
    """Display only (the next purchase weighs its own stock before): a 12:00 change after 20 units entered at 09:00,
    on a 00:00 stock of 100, shows 120. A purchase whose goods entered after the change does not count."""

    def compra(ct: int, hora: int, cantidad: int, stock_antes: int) -> Compra:
        return Compra(date(2026, 11, 10), ct, cantidad, D("20"), (), stock_antes, entrada=datetime(2026, 11, 10, hora))

    pasos = calcular(
        Inicio(fecha=date(2026, 11, 1), stock=100, costo_usd=D("10")),
        [compra(1, 9, 20, 100), compra(2, 15, 5, 120)],
        listas=[Lista(date(2026, 11, 10), D("50"), 100, datetime(2026, 11, 10, 12))],
    )

    lista = next(p for p in pasos if p.tipo == "lista")
    assert (lista.cantidad, lista.stock_antes, lista.stock_base, lista.stock_despues) == (120, 120, 120, 120)


def test_a_timed_list_change_counts_goods_that_entered_that_day_from_invoices_of_other_dates() -> None:
    """Invoice 1 is dated 11-05 but its 30 units entered on 11-10 at 09:00; invoice 2 is dated 11-12 but its 7 units
    entered on 11-10 at 11:00; invoice 3's 4 units entered at 13:00, after the 12:00 change. The change shows the 00:00
    stock 100 plus the 37 units on hand by then."""

    def compra(ct: int, fecha: date, hora: int, cantidad: int) -> Compra:
        return Compra(fecha, ct, cantidad, D("20"), (), 100, entrada=datetime(2026, 11, 10, hora))

    pasos = calcular(
        Inicio(fecha=date(2026, 11, 1), stock=100, costo_usd=D("10")),
        [
            compra(1, date(2026, 11, 5), 9, 30),
            compra(2, date(2026, 11, 12), 11, 7),
            compra(3, date(2026, 11, 12), 13, 4),
        ],
        listas=[Lista(date(2026, 11, 10), D("50"), 100, datetime(2026, 11, 10, 12))],
    )

    assert next(p for p in pasos if p.tipo == "lista").stock_antes == 137


def test_without_a_list_change_the_day_s_purchases_keep_their_order() -> None:
    def compra(ct: int, hora: int) -> Compra:
        return Compra(date(2026, 11, 10), ct, 10, D("20"), (), 0, entrada=datetime(2026, 11, 10, hora))

    pasos = calcular(Inicio(fecha=date(2026, 11, 1), stock=0, costo_usd=D("10")), [compra(1, 15), compra(2, 9)])

    assert [p.ct_transaction for p in pasos] == [None, 1, 2]


def test_a_timed_list_change_on_a_bonus_first_day_goes_after_the_bonus_on_the_stock_on_hand() -> None:
    """L62 brings list changes to products with sell in: a bonus lands on the stock on hand at 00:00 of its first
    day, so a manual change at 14:00 that day comes after it and stands at its own cost (no bonus on top)."""
    pasos = calcular(
        Inicio(fecha=date(2026, 10, 1), stock=100, costo_usd=D("20")),
        [],
        listas=[Lista(date(2026, 10, 13), D("30"), 100, datetime(2026, 10, 13, 14))],
        aplicaciones=[Aplicacion(date(2026, 10, 13), 100, (SellIn("bono", 1, D("10")),))],
    )

    assert [(p.tipo, p.promedio_usd) for p in pasos] == [
        ("inicio", D("20.00000")),
        ("sell_in", D("18.00000")),
        ("lista", D("30.00000")),
    ]
