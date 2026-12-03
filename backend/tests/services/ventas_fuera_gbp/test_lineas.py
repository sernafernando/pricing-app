"""Slice 1 of the live-GBP study (§8): how the GBP lines of one document become `ventas_fuera_ml_metricas` rows.

Owner (L0212-gbp-9 f): "una sola línea. ya hablamos que los combos son entidades a la hora de la venta." A combo is
ONE row at the combo price, shown as the combo item; every row's amount is the sum of its own lines' qty x price;
nothing comes from the Boolean `it_isassociationgroup`; a $0 line outside a combo stays $0.

The GBP shape (read-only in prod, 2026-12-02): a combo is a block of `it_isassociationgroup` lines in `it_order`; its
own line comes first, names the combo item (in `it_item_id_origin`) and has `it_priceofcost` 0; its components follow
until the next combo line. Invented data.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

from app.services.ventas_fuera_gbp.lineas import filas_de_lineas

_it = iter(range(1000, 100000))


def _linea(
    ct: int,
    orden: int,
    item: Optional[int],
    qty: str,
    precio: str,
    *,
    grupo: bool = False,
    costo_gbp: Optional[str] = "100",
    es_item_combo: bool = False,
    costo_unitario: Optional[str] = "10",
) -> SimpleNamespace:
    q, p = Decimal(qty), Decimal(precio)
    cu = None if costo_unitario is None else Decimal(costo_unitario)
    return SimpleNamespace(
        it_transaction=next(_it),
        ct_transaction=ct,
        it_order=orden,
        item_id=item,
        cantidad=q,
        it_price=p,
        monto_unitario=p,
        monto_total=q * p,
        en_grupo=grupo,
        it_priceofcost=None if costo_gbp is None else Decimal(costo_gbp),
        es_item_combo=es_item_combo,
        costo_unitario=cu,
        costo_total=None if cu is None else cu * q,
    )


def _cabecera(ct: int, orden: int, item: Optional[int], qty: str = "1", precio: str = "0", **kw) -> SimpleNamespace:
    """The combo's own line as GBP sends it: in the group, GBP cost 0, the combo item."""
    return _linea(ct, orden, item, qty, precio, grupo=True, costo_gbp="0", es_item_combo=item is not None, **kw)


def _componente(ct: int, orden: int, item: int, qty: str, precio: str, **kw) -> SimpleNamespace:
    return _linea(ct, orden, item, qty, precio, grupo=True, **kw)


def test_combo_of_three_lines_priced_on_one_is_one_row_at_the_combo_price_with_the_combo_item() -> None:
    cab = _cabecera(1, 1, 900, costo_unitario="999")
    lineas = [cab, _componente(1, 2, 11, "1", "3000"), _componente(1, 3, 12, "1", "0"), _componente(1, 4, 13, "1", "0")]

    (fila,) = filas_de_lineas(lineas)

    assert fila.linea is cab
    assert (fila.monto_total, fila.monto_unitario) == (Decimal("3000"), Decimal("3000"))
    assert fila.es_combo is True
    assert fila.componentes == tuple(lineas[1:])
    # the combo's cost = its components' costo SI x qty, never the combo line's own cost on top (owner L19)
    assert (fila.costo_total, fila.costo_unitario) == (Decimal("30"), Decimal("30"))


def test_combo_quantity_is_the_combo_lines_quantity() -> None:
    lineas = [_cabecera(1, 1, 900, qty="3"), _componente(1, 2, 11, "3", "1000"), _componente(1, 3, 12, "6", "500")]

    (fila,) = filas_de_lineas(lineas)

    assert fila.linea.cantidad == Decimal("3")
    assert (fila.monto_total, fila.monto_unitario) == (Decimal("6000"), Decimal("2000"))
    assert (fila.costo_total, fila.costo_unitario) == (Decimal("90"), Decimal("30"))


def test_two_combos_in_one_document_are_two_rows() -> None:
    a, b = _cabecera(1, 1, 900), _cabecera(1, 4, 901)
    lineas = [a, _componente(1, 2, 11, "1", "100"), _componente(1, 3, 12, "1", "200")]
    lineas += [b, _componente(1, 5, 13, "1", "400")]

    filas = filas_de_lineas(lineas)

    assert [(f.linea, f.monto_total) for f in filas] == [(a, Decimal("300")), (b, Decimal("400"))]


def test_non_combo_zero_price_line_stays_zero_with_its_own_cost() -> None:
    """The §8.2 bug (prod ct 810317: a notebook plus a free mouse and sleeve, none in a group): each $0 line is its
    own row at $0, never the document's priced lines."""
    nb, mouse, funda = _linea(1, 1, 50, "1", "3000"), _linea(1, 2, 51, "1", "0"), _linea(1, 3, 52, "1", "0")

    filas = filas_de_lineas([nb, mouse, funda])

    assert [(f.linea, f.monto_total, f.costo_total, f.es_combo) for f in filas] == [
        (nb, Decimal("3000"), Decimal("10"), False),
        (mouse, Decimal("0"), Decimal("10"), False),
        (funda, Decimal("0"), Decimal("10"), False),
    ]


def test_plain_line_keeps_its_own_amounts_and_cost_unchanged() -> None:
    linea = _linea(1, 1, 50, "2", "1234.5678", costo_unitario="7.123456")

    (fila,) = filas_de_lineas([linea])

    assert (fila.monto_total, fila.monto_unitario) == (linea.monto_total, linea.monto_unitario)
    assert (fila.costo_unitario, fila.costo_total) == (linea.costo_unitario, linea.costo_total)
    assert fila.componentes == ()


def test_credit_note_combo_keeps_its_amount_and_the_sign_comes_from_the_document() -> None:
    """Amounts are stored unsigned, as today; an Nc is negative through the document's `signo`."""
    cab = _cabecera(1, 1, 900)
    cab.signo = -1
    (fila,) = filas_de_lineas([cab, _componente(1, 2, 11, "1", "500")])

    assert fila.monto_total == Decimal("500")
    assert fila.linea.signo * fila.monto_total == Decimal("-500")


def test_document_with_a_combo_and_plain_lines() -> None:
    """Prod ct 588953: a plain line between the combo line and its components does not end the combo."""
    cab = _cabecera(1, 1, 900)
    suelta_medio, suelta_fin = _linea(1, 2, None, "1", "700"), _linea(1, 5, 60, "2", "50")
    lineas = [cab, suelta_medio, _componente(1, 3, 11, "1", "100"), _componente(1, 4, 12, "1", "200"), suelta_fin]

    filas = filas_de_lineas(lineas)

    assert [(f.linea, f.monto_total, f.es_combo) for f in filas] == [
        (cab, Decimal("300"), True),
        (suelta_medio, Decimal("700"), False),
        (suelta_fin, Decimal("100"), False),
    ]
    assert sum(f.monto_total for f in filas) == sum(ln.monto_total for ln in lineas)


def test_combo_line_is_found_by_its_gbp_cost_0_even_when_the_item_has_no_combo_definition() -> None:
    """Prod ct 895016: "PC ARMADA GAUSS" has no association rows, yet GBP stores it as the combo's own line."""
    cab = _linea(1, 3, 4676, "1", "0", grupo=True, costo_gbp="0")
    lineas = [_linea(1, 1, 50, "3", "100"), cab, _componente(1, 4, 11, "1", "1000"), _componente(1, 5, 12, "1", "0")]

    filas = filas_de_lineas(lineas)

    assert [(f.linea.it_order, f.monto_total) for f in filas] == [(1, Decimal("300")), (3, Decimal("1000"))]


def test_combo_line_without_any_item_heads_its_group() -> None:
    cab = _linea(1, 1, None, "1", "0", grupo=True, costo_gbp=None)

    (fila,) = filas_de_lineas([cab, _componente(1, 2, 11, "1", "100")])

    assert (fila.linea, fila.monto_total, fila.es_combo) == (cab, Decimal("100"), True)


def test_combo_item_sold_whole_without_components_is_its_own_row_at_its_own_price_and_cost() -> None:
    """Prod ct 805546: the combo line carries the price and no components follow."""
    cab = _cabecera(1, 1, 900, qty="9", precio="10", costo_unitario="4")

    (fila,) = filas_de_lineas([cab])

    assert (fila.monto_total, fila.costo_total, fila.es_combo) == (Decimal("90"), Decimal("36"), True)


def test_combo_with_an_unknown_component_cost_has_an_unknown_cost_never_a_partial_sum() -> None:
    lineas = [
        _cabecera(1, 1, 900),
        _componente(1, 2, 11, "1", "100"),
        _componente(1, 3, 12, "1", "1", costo_unitario=None),
    ]

    (fila,) = filas_de_lineas(lineas)

    assert (fila.costo_total, fila.costo_unitario) == (None, None)


def test_group_lines_before_any_combo_line_are_rows_of_their_own() -> None:
    sueltas = [_componente(1, 1, 11, "1", "100"), _componente(1, 2, 12, "1", "200")]

    filas = filas_de_lineas(sueltas)

    assert [(f.linea, f.monto_total, f.es_combo) for f in filas] == [
        (sueltas[0], Decimal("100"), False),
        (sueltas[1], Decimal("200"), False),
    ]


def test_lines_are_ordered_by_it_order_within_each_document_and_documents_stay_apart() -> None:
    cab = _cabecera(1, 1, 900)
    comp = _componente(1, 2, 11, "1", "100")
    otro_doc = _componente(2, 1, 11, "1", "50")

    filas = filas_de_lineas([comp, otro_doc, cab])

    assert [(f.linea, f.monto_total) for f in filas] == [(cab, Decimal("100")), (otro_doc, Decimal("50"))]


def test_a_null_price_line_counts_as_zero() -> None:
    linea = _linea(1, 1, 50, "1", "0")
    linea.it_price, linea.monto_unitario, linea.monto_total = None, None, None
    cab = _cabecera(2, 1, 900)
    comp = _componente(2, 2, 11, "1", "0")
    comp.it_price, comp.monto_total = None, None

    filas = filas_de_lineas([linea, cab, comp])

    assert [f.monto_total for f in filas] == [Decimal("0"), Decimal("0")]
