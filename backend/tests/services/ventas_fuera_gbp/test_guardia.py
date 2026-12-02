"""Live-GBP study §8.3: after writing, each document's rows must add up to its eligible GBP lines' own qty x price
(tolerance 0.05); a document that does not is reported. Invented data."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.services.ventas_fuera_gbp.guardia import TOLERANCIA, Descuadre, descuadres
from app.services.ventas_fuera_gbp.lineas import monto_por_documento


def _linea(ct: int, monto) -> SimpleNamespace:
    return SimpleNamespace(ct_transaction=ct, monto_total=None if monto is None else Decimal(monto))


def test_expected_amount_is_the_sum_of_each_documents_own_lines() -> None:
    lineas = [_linea(1, "100.1234"), _linea(2, "5"), _linea(1, "0"), _linea(1, None), _linea(1, "-20")]

    assert monto_por_documento(lineas) == {1: Decimal("80.1234"), 2: Decimal("5")}


def test_tolerance_is_five_cents() -> None:
    assert TOLERANCIA == Decimal("0.05")


def test_documents_within_the_tolerance_add_up() -> None:
    esperado = {1: Decimal("100.1234"), 2: Decimal("50")}
    escrito = {1: Decimal("100.12"), 2: Decimal("50.05")}

    assert descuadres(esperado, escrito) == []


def test_a_document_whose_rows_do_not_add_up_is_reported_with_its_amounts() -> None:
    esperado = {1: Decimal("3208876.92"), 2: Decimal("50")}
    escrito = {1: Decimal("9626630.76"), 2: Decimal("50")}

    assert descuadres(esperado, escrito) == [Descuadre(1, Decimal("3208876.92"), Decimal("9626630.76"))]


def test_a_document_with_no_rows_written_counts_as_zero() -> None:
    assert descuadres({7: Decimal("10")}, {}) == [Descuadre(7, Decimal("10"), Decimal("0"))]


def test_six_cents_off_is_reported() -> None:
    assert descuadres({1: Decimal("1.00")}, {1: Decimal("1.06")}) == [Descuadre(1, Decimal("1.00"), Decimal("1.06"))]


def test_each_written_row_adds_half_a_cent_of_rounding_to_the_tolerance() -> None:
    """Rows are stored rounded to 2 decimals and the lines keep 4: 30 rows each 0.004 off add up to 0.12 and the
    document is still right; a real gap stays reported."""
    assert descuadres({1: Decimal("100.0000")}, {1: Decimal("100.12")}, filas={1: 30}) == []
    assert descuadres({1: Decimal("100.0000")}, {1: Decimal("100.21")}, filas={1: 30}) == [
        Descuadre(1, Decimal("100.0000"), Decimal("100.21"))
    ]
