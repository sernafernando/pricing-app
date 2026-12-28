"""The gate that keeps another phone's chats out of a line (owner 28/12). Invented numbers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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
    "numero,conectado,leida_hace,motivo",
    [
        (PROPIO, PROPIO, None, None),
        (PROPIO, AJENO, 0, "otro_numero"),
        (PROPIO, None, 0, "sin_conectado"),
        (None, None, 0, "sin_conectado"),
        (None, PROPIO, 0.5, None),  # being read until now: the phone it already had
        (None, PROPIO, 2, "falta_numero"),
        ("5491140000000", "541140000000", None, None),  # a landline: WhatsApp names it without the 9
        ("5491140000000", "541140000001", None, "otro_numero"),
        (None, PROPIO, None, "falta_numero"),
    ],
)
def test_only_the_lines_own_phone_may_store(numero, conectado, leida_hace, motivo):
    leida = None if leida_hace is None else AHORA - timedelta(hours=leida_hace)
    phone = WhatsappPhone(numero=numero, last_reconciled_at=leida)
    assert rechazo(phone, conectado, AHORA) == motivo
    assert phone.numero == (numero or PROPIO if motivo is None else numero)
