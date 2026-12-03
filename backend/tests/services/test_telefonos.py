"""Phone normalization shared by the Anura calls and the WhatsApp linking (waha-etapa1-diseno.md section c1)."""

from __future__ import annotations

import pytest

from app.services import telefonos


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("+54 9 11 2345-6789", "1123456789"),
        ("5491123456789", "1123456789"),
        ("541143216789", "1143216789"),
        ("011 4321-6789", "1143216789"),
        ("1123456789", "1123456789"),
        ("(0351) 15-456-7890", "3514567890"),
        ("011 15 2345-6789", "1123456789"),
        ("2229 15 45-6789", "2229456789"),
        ("351 15 456 7890", "3514567890"),
        ("+54 351 15 456-7890", "3514567890"),
        ("15 2345-6789", "23456789"),
        ("", ""),
        ("sin dato", ""),
    ],
)
def test_normalizar_keeps_digits_and_drops_the_country_and_trunk_prefixes(raw: str, expected: str) -> None:
    assert telefonos.normalizar(raw) == expected


def test_a_multi_number_field_is_split_on_every_separator() -> None:
    campo = "11 2345-6789 / 4321-0000; 351 456 7890, 1199998888 | 1177776666 y 1155554444 o 1133332222"
    assert telefonos.numeros(campo) == [
        "1123456789",
        "43210000",
        "3514567890",
        "1199998888",
        "1177776666",
        "1155554444",
        "1133332222",
    ]


def test_numeros_drops_empty_and_short_parts_and_repeats() -> None:
    assert telefonos.numeros("1123456789 / 1123456789 / 123 / -") == ["1123456789"]
    assert telefonos.numeros(None) == []


@pytest.mark.parametrize("raw", ["101", "2045", "1234567", "", None, "anonymous"])
def test_an_internal_extension_or_short_number_is_never_a_customer_phone(raw) -> None:
    assert telefonos.externo(raw) is None


def test_an_external_number_is_its_normalized_digits() -> None:
    assert telefonos.externo("+5491123456789") == "1123456789"
    assert telefonos.externo("43210000") == "43210000"


def test_claves_match_ten_digits_exactly_and_other_lengths_by_their_last_eight() -> None:
    exactos, sufijos = telefonos.claves(["1123456789", "0111523456789", "43210000"])
    assert exactos == {"1123456789"}
    assert sufijos == {"23456789", "43210000"}
