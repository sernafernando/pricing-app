"""W4: the seller's personal WhatsApp in his legajo, normalized to digits with the country code (AR: 549...)."""

from __future__ import annotations

import pytest

from app.services.whatsapp.derivar import normalizar_whatsapp


@pytest.mark.parametrize(
    "crudo,normal",
    [
        ("+54 9 11 2345-6789", "5491123456789"),
        ("5491123456789", "5491123456789"),
        ("54 11 2345 6789", "5491123456789"),  # international without the mobile 9
        ("011 2345-6789", "5491123456789"),  # national with the trunk 0
        ("11 2345 6789", "5491123456789"),  # national, area code + number
        ("(0351) 456-7890", "5493514567890"),
        ("0054 9 11 2345 6789", "5491123456789"),  # 00 international prefix
        ("+34 612 345 678", "34612345678"),  # another country, written with +
    ],
)
def test_normalizes_to_digits_with_the_country_code(crudo, normal):
    assert normalizar_whatsapp(crudo) == normal


@pytest.mark.parametrize("crudo", [None, "", "   ", "abc", "1234", "011 15 2345-6789", "+12"])
def test_refuses_what_is_not_a_whatsapp_number(crudo):
    assert normalizar_whatsapp(crudo) is None
