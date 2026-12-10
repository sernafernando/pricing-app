"""The WAHA webhook's HMAC check: `X-Webhook-Hmac` is the hex HMAC-SHA512 of the raw body with the shared key
(https://waha.devlike.pro/docs/how-to/events/#hmac-authentication). The known-answer vector is WAHA's own."""

from __future__ import annotations

import pytest

from app.services.whatsapp.webhook import firma_valida

# WAHA's documented example: body, key and the HMAC it sends.
CUERPO = b'{"event":"message","session":"default","engine":"WEBJS"}'
CLAVE = "my-secret-key"
FIRMA = (
    "208f8a55dde9e05519e898b10b89bf0d0b3b0fdf11fdbf09b6b90476301b98d8"
    "097c462b2b17a6ce93b6b47a136cf2e78a33a63f6752c2c1631777076153fa89"
)


def test_wahas_documented_example_is_valid() -> None:
    assert firma_valida(CUERPO, FIRMA, CLAVE) is True


def test_the_hex_case_does_not_matter() -> None:
    assert firma_valida(CUERPO, FIRMA.upper(), CLAVE) is True


@pytest.mark.parametrize(
    "cuerpo, firma, clave",
    [
        (CUERPO, None, CLAVE),  # unsigned
        (CUERPO, "", CLAVE),
        (CUERPO, "not-hex", CLAVE),
        (CUERPO, FIRMA, "another-key"),
        (CUERPO + b" ", FIRMA, CLAVE),  # one byte more in the body
        (CUERPO, FIRMA[:-2], CLAVE),
    ],
)
def test_anything_else_is_invalid(cuerpo: bytes, firma, clave: str) -> None:
    assert firma_valida(cuerpo, firma, clave) is False


def test_an_empty_key_never_validates() -> None:
    assert firma_valida(CUERPO, FIRMA, "") is False
