"""Familiar chats and the internal-numbers list (handoffs/whatsapp-familiar-plan.md F2, #21): "Marcar como interno" on a
familiar chat is a 404 for anyone but the line's owner (the chat does not exist for them) and a 409 for the owner
(the internal list is global: it would label other lines' chats with this contact's name). Invented numbers."""

from __future__ import annotations

import pytest

from app.models.whatsapp import WhatsappNumeroInterno
from app.services import whatsapp_internos
from app.services.cliente_contacto import ContactoError
from tests.services.test_whatsapp_familiares_postgres import db, escena  # noqa: F401  (shared fixtures)

pytestmark = pytest.mark.postgres

DUENO, ADMIN = 1, 2


def _sin_vincular(db, *chats):  # noqa: F811
    for chat in chats:
        chat.link_status, chat.cust_id = "pendiente", None
    db.commit()


@pytest.mark.parametrize(("usuario_id", "status"), [(ADMIN, 404), (DUENO, 409)])
def test_a_familiar_chat_is_never_marked_internal(db, escena, usuario_id, status):  # noqa: F811
    _sin_vincular(db, escena.familiar)
    with pytest.raises(ContactoError) as error:
        whatsapp_internos.marcar_chat(db, escena.familiar.id, None, usuario_id)
    assert error.value.status == status
    assert db.query(WhatsappNumeroInterno).count() == 0


def test_the_same_number_on_the_shared_line_is_still_marked_internal(db, escena):  # noqa: F811
    _sin_vincular(db, escena.en_general)
    fila = whatsapp_internos.marcar_chat(db, escena.en_general.id, "Depósito", ADMIN)
    assert (fila.phone, fila.label) == (escena.en_general.peer_phone, "Depósito")
