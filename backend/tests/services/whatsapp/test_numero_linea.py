"""The gate that keeps another phone's chats out of a line (owner 28/12). Invented numbers."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models.whatsapp import WhatsappPhone
from app.services.whatsapp.numero import numero_de, rechazo

AHORA = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
PROPIO, AJENO = "5491100000860", "5491100000907"


@pytest.mark.parametrize(
    "me,numero",
    [
        ({"id": f"{PROPIO}@c.us"}, PROPIO),
        ({"id": f"{PROPIO}:12@s.whatsapp.net"}, PROPIO),
        ({"id": "123456@lid"}, None),
        ({"id": None}, None),
        ({"id": "@c.us"}, None),
        (None, None),
        ("x", None),
    ],
)
def test_reads_the_connected_number(me, numero):
    assert numero_de(me) == numero


@pytest.mark.parametrize(
    "numero,conectado,motivo",
    [
        (PROPIO, PROPIO, None),
        (PROPIO, AJENO, "otro_numero"),
        (PROPIO, None, "sin_conectado"),
        (None, None, "sin_conectado"),
        (None, PROPIO, "falta_numero"),  # never taken from the phone connected
        ("5491140000000", "541140000000", None),  # a landline: WhatsApp names it without the 9
        ("5491140000000", "541140000001", "otro_numero"),
    ],
)
def test_only_the_lines_own_phone_may_store(numero, conectado, motivo):
    phone = WhatsappPhone(numero=numero)
    assert rechazo(phone, conectado) == motivo
    assert phone.numero == numero
