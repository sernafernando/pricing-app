"""Mail E6 (handoffs/mail-imap-plan.md §2, owner 14/12): a linked customer's mail counts in the seller's CRM day like a
WhatsApp chat: it requires an answer as soon as it arrives, and is answered when the seller's mailbox sends a reply in
the same thread. A mailbox counts for its single assigned user (like a WhatsApp line's owner; a shared one is
nobody's). And an unanswered WhatsApp chat whose customer got a mail afterwards is "Contactado por mail" by itself.
Invented data; the day is Monday 2026-12-14 (Buenos Aires, UTC-3)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.models.crm_clasificacion import CONTACTADO_MAIL
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje
from app.services import crm_actividad as actividad
from app.services import crm_clasificaciones as clasificaciones
from app.services import crm_whatsapp_conversaciones as whatsapp
from app.services.crm_whatsapp_conversaciones import ZONA, Conversacion

DIA = date(2026, 12, 14)


def utc(hora: int, minuto: int = 0) -> datetime:
    return datetime(2026, 12, 14, hora + 3, minuto, tzinfo=UTC)  # hora is Buenos Aires time


def _buzon(db, direccion, **asignacion) -> MailBuzon:
    b = MailBuzon(
        direccion=direccion,
        nombre=direccion,
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario=direccion,
        password_cifrada=b"x",
    )
    db.add(b)
    db.flush()
    db.add(MailBuzonAsignacion(buzon_id=b.id, **asignacion))
    return b


def _mail(db, buzon, uid, cuando, *, entrante=True, hilo="<h1>", cliente=100, de="cliente@example.org") -> MailMensaje:
    m = MailMensaje(
        buzon_id=buzon.id,
        carpeta="INBOX" if entrante else "Sent",
        uidvalidity=1,
        uid=uid,
        hilo_id=hilo,
        entrante=entrante,
        de=de if entrante else buzon.direccion,
        de_nombre="Cliente Ejemplo" if entrante else None,
        para=[],
        cc=[],
        contraparte=de,
        cliente_cust_id=cliente,
        fecha=cuando,
    )
    db.add(m)
    db.flush()
    return m


@pytest.fixture(autouse=True)
def sin_whatsapp(monkeypatch) -> list[Conversacion]:
    chats: list[Conversacion] = []
    monkeypatch.setattr(
        whatsapp, "conversaciones", lambda db, ids, desde, hasta: [c for c in chats if c.usuario_id in ids]
    )
    return chats


@pytest.fixture()
def mails(db, active_user, rol_ventas):
    propio = _buzon(db, "ana@example.com", usuario_id=active_user.id)
    compartido = _buzon(db, "ventas@example.com", rol_id=rol_ventas.id)
    respondido = _mail(db, propio, 1, utc(10), hilo="<h1>")
    _mail(db, propio, 2, utc(10, 30), entrante=False, hilo="<h1>")
    sin_respuesta = _mail(db, propio, 3, utc(11), hilo="<h2>", cliente=200)
    _mail(db, propio, 4, utc(12), hilo="<h3>", cliente=None)  # not linked: not the CRM's
    _mail(db, compartido, 5, utc(9), hilo="<h4>")  # a shared mailbox is nobody's
    db.commit()
    return {"respondido": respondido, "sin_respuesta": sin_respuesta}


class TestContadores:
    def test_linked_mail_threads_of_my_mailbox_count_like_chats(self, db, active_user, mails):
        d = actividad._Derivados(db, [active_user.id], DIA, DIA)
        clave = (active_user.id, DIA)
        assert (d.requerian[clave], d.respondidas[clave], d.minutos[clave]) == (2, 1, [30])
        assert d.conversaciones[clave] == 0  # the WhatsApp counter stays WhatsApp's
        assert d.chats_pendientes[clave] == 0  # a mail is never left "sin clasificar"

    def test_mi_dia_lists_them_with_the_unanswered_one_pending(self, db, active_user, mails):
        items = [i for i in clasificaciones.items(db, active_user.id, DIA)["items"] if i["origen"] == "mail"]
        por_id = {i["id"]: i for i in items}
        assert set(por_id) == {mails["respondido"].id, mails["sin_respuesta"].id}
        abierto = por_id[mails["sin_respuesta"].id]
        assert (
            abierto["requiere_respuesta"],
            abierto["respondida"],
            abierto["pendiente"],
            abierto["clasificable"],
        ) == (
            True,
            False,
            True,
            False,
        )
        assert (abierto["contacto"], abierto["cust_id"]) == ("Cliente Ejemplo", 200)
        assert por_id[mails["respondido"].id]["minutos_respuesta"] == 30


class TestWhatsappContactadoPorMail:
    def test_an_unanswered_chat_whose_customer_got_a_mail_afterwards_is_contacted_by_mail(
        self, db, active_user, sin_whatsapp
    ):
        b = _buzon(db, "ana@example.com", usuario_id=active_user.id)
        _mail(db, b, 1, utc(11), entrante=False, hilo="<x>", cliente=100)
        db.commit()
        chat = Conversacion(
            usuario_id=active_user.id,
            fecha=DIA,
            whatsapp_chat_id=77,
            cust_id=100,
            nombre="Cliente",
            tuvo_respuesta=False,
            primer_entrante=utc(9).astimezone(ZONA),
        )
        antes = Conversacion(**{**chat.__dict__, "whatsapp_chat_id": 78, "primer_entrante": utc(12).astimezone(ZONA)})
        sin_whatsapp.extend([chat, antes])
        d = actividad._Derivados(db, [active_user.id], DIA, DIA)
        clave = (active_user.id, DIA)
        assert (d.requerian[clave], d.por_mail[clave]) == (2, 1)  # the mail came after chat 77, before chat 78
        items = {
            i["id"]: i for i in clasificaciones.items(db, active_user.id, DIA)["items"] if i["origen"] == "whatsapp"
        }
        assert (items[77]["tipo"], items[78]["tipo"]) == (CONTACTADO_MAIL, None)
        assert (items[77]["cierre_automatico"], items[78]["cierre_automatico"]) == (True, False)


def test_a_mail_item_takes_no_class(client, auth_headers, rol_ventas, grant_permiso, monkeypatch):
    grant_permiso(rol_ventas, "crm.cargar_actividad")
    monkeypatch.setattr(actividad, "hoy", lambda: DIA)
    r = client.put(f"/api/crm/actividad/{DIA}/items/mail/1", json={"tipo": "consulta"}, headers=auth_headers)
    assert r.status_code == 422
