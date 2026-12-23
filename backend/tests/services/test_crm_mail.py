"""Mail E6 (handoffs/mail-imap-plan.md §2, owner 14/12): a linked customer's mail counts in the CRM day like a WhatsApp
chat: it requires an answer as soon as it arrives, and is answered when its mailbox replies in the same thread.
(a) A shared mailbox counts for EVERY seller assigned to it (directly or by role); one answer clears it for all.
(b) Never an automatic "Contactado por mail": after sending a mail, the customer's unanswered WhatsApp chats are
OFFERED to be marked, one click, audited. (c) A mail item can be closed by hand "Listo", shared like a chat's close.
Invented data; the day is Monday 2026-12-14 (Buenos Aires, UTC-3)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.auditoria import Auditoria, TipoAccion
from app.models.crm_clasificacion import CrmClasificacion
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje
from app.models.tb_customer import TBCustomer
from app.services import crm_actividad as actividad
from app.services import crm_clasificaciones as clasificaciones
from app.services import crm_whatsapp_conversaciones as whatsapp
from app.services.crm_whatsapp_conversaciones import ZONA, Conversacion
from app.services.mail import envio

DIA = date(2026, 12, 14)
CARGAR = "crm.cargar_actividad"


def utc(hora: int, minuto: int = 0) -> datetime:
    return datetime(2026, 12, 14, hora + 3, minuto, tzinfo=UTC)  # hora is Buenos Aires time


def _buzon(db, direccion, *asignaciones) -> MailBuzon:
    b = MailBuzon(
        direccion=direccion,
        nombre=direccion,
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario=direccion,
        password_cifrada=cifrador_mail().cifrar("x"),
    )
    db.add(b)
    db.flush()
    for a in asignaciones:
        db.add(MailBuzonAsignacion(buzon_id=b.id, **a))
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
        para=[] if entrante else [de],  # a reply goes to the customer
        cc=[],
        contraparte=de,
        cliente_cust_id=cliente,
        fecha=cuando,
    )
    db.add(m)
    db.flush()
    return m


def _chat(usuario_id: int, chat_id: int = 77) -> Conversacion:
    return Conversacion(usuario_id, DIA, chat_id, 100, "Cliente SA", False, primer_entrante=utc(9).astimezone(ZONA))


@pytest.fixture(autouse=True)
def entorno(monkeypatch) -> list[Conversacion]:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())
    monkeypatch.setattr(actividad, "hoy", lambda: DIA)
    chats: list[Conversacion] = []
    monkeypatch.setattr(
        whatsapp, "conversaciones", lambda db, ids, desde, hasta: [c for c in chats if c.usuario_id in ids]
    )
    return chats


@pytest.fixture()
def mails(db, active_user, admin_user, rol_ventas):
    propio = _buzon(db, "ana@example.com", {"usuario_id": active_user.id})
    compartido = _buzon(db, "ventas@example.com", {"rol_id": rol_ventas.id}, {"usuario_id": admin_user.id})
    respondido = _mail(db, propio, 1, utc(10), hilo="<h1>")
    _mail(db, propio, 2, utc(10, 30), entrante=False, hilo="<h1>")
    sin_respuesta = _mail(db, propio, 3, utc(11), hilo="<h2>", cliente=200)
    _mail(db, propio, 4, utc(12), hilo="<h3>", cliente=None)  # not linked: not the CRM's
    compartido_abierto = _mail(db, compartido, 5, utc(9), hilo="<h4>")
    db.commit()
    return {
        "respondido": respondido,
        "sin_respuesta": sin_respuesta,
        "compartido": compartido_abierto,
        "buzon_compartido": compartido,
    }


class TestContadores:
    def test_linked_mail_threads_count_like_chats(self, db, active_user, mails):
        d = actividad._Derivados(db, [active_user.id], DIA, DIA)
        clave = (active_user.id, DIA)
        # Mine: one answered (30 min) and one open; the shared mailbox (through my role): one open. The reply was not
        # sent from Pricing: its time is the team's "sin asignar", never this seller's (crm-mail-tiempo-respuesta S2).
        assert (d.requerian[clave], d.respondidas[clave], d.minutos_mail.get(clave)) == (3, 1, None)
        assert d.conversaciones[clave] == 0  # the WhatsApp counter stays WhatsApp's
        assert d.chats_pendientes[clave] == 0  # a mail is never left "sin clasificar"

    def test_a_shared_mailbox_counts_for_every_assigned_seller_and_one_reply_clears_it_for_all(
        self, db, active_user, admin_user, mails
    ):
        ids = [active_user.id, admin_user.id]
        d = actividad._Derivados(db, ids, DIA, DIA)
        assert (d.requerian[(admin_user.id, DIA)], d.respondidas[(admin_user.id, DIA)]) == (1, 0)
        _mail(db, mails["buzon_compartido"], 6, utc(9, 20), entrante=False, hilo="<h4>")
        db.commit()
        d = actividad._Derivados(db, ids, DIA, DIA)
        assert (d.respondidas[(admin_user.id, DIA)], d.respondidas[(active_user.id, DIA)]) == (1, 2)

    def test_mi_dia_lists_them_with_the_unanswered_ones_pending(self, db, active_user, mails):
        items = [i for i in clasificaciones.items(db, active_user.id, DIA)["items"] if i["origen"] == "mail"]
        por_id = {i["id"]: i for i in items}
        assert set(por_id) == {mails["respondido"].id, mails["sin_respuesta"].id, mails["compartido"].id}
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


class TestCierreListo:
    def test_closing_a_mail_listo_is_shared_audited_and_undoable(
        self, client, db, auth_headers, rol_ventas, grant_permiso, active_user, admin_user, mails
    ):
        grant_permiso(rol_ventas, CARGAR)
        item = mails["compartido"].id
        url = f"/api/crm/actividad/{DIA}/items/mail/{item}"
        r = client.put(url, json={"tipo": "no_correspondia"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert (r.json()["tipo"], r.json()["pendiente"], r.json()["marcado_por"]) == (
            "no_correspondia",
            False,
            active_user.id,
        )
        (fila,) = db.query(CrmClasificacion).filter_by(origen="mail").all()
        assert (fila.mail_mensaje_id, fila.fecha) == (item, DIA)
        d = actividad._Derivados(db, [active_user.id, admin_user.id], DIA, DIA)
        for u in (active_user.id, admin_user.id):  # closed for every seller of the mailbox
            assert d.cerradas[(u, DIA)] == 1
        assert d.requerian[(admin_user.id, DIA)] == 0
        (audit,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_CIERRE).all()
        assert (audit.entidad_id, audit.valores_nuevos["tipo"]) == (item, "no_correspondia")
        r = client.put(url, json={"tipo": None}, headers=auth_headers)
        assert r.json()["pendiente"] is True and db.query(CrmClasificacion).count() == 0

    def test_a_mail_takes_no_class_and_an_answered_one_no_close(
        self, client, auth_headers, rol_ventas, grant_permiso, mails
    ):
        grant_permiso(rol_ventas, CARGAR)
        abierto = f"/api/crm/actividad/{DIA}/items/mail/{mails['sin_respuesta'].id}"
        respondido = f"/api/crm/actividad/{DIA}/items/mail/{mails['respondido'].id}"
        assert client.put(abierto, json={"tipo": "cotizacion"}, headers=auth_headers).status_code == 422
        assert client.put(abierto, json={"tipo": "contactado_mail"}, headers=auth_headers).status_code == 422
        assert client.put(respondido, json={"tipo": "no_correspondia"}, headers=auth_headers).status_code == 422


class TestOfertaContactadoPorMail:
    def test_a_later_mail_never_closes_a_chat_by_itself(self, db, active_user, entorno):
        b = _buzon(db, "ana@example.com", {"usuario_id": active_user.id})
        _mail(db, b, 1, utc(11), entrante=False, hilo="<x>", cliente=100)
        db.commit()
        entorno.append(_chat(active_user.id))
        d = actividad._Derivados(db, [active_user.id], DIA, DIA)
        assert (d.requerian[(active_user.id, DIA)], d.por_mail[(active_user.id, DIA)]) == (1, 0)

    def test_sending_offers_the_customers_unanswered_chats_without_marking_them(
        self, client, db, auth_headers, rol_ventas, grant_permiso, active_user, entorno, monkeypatch
    ):
        for codigo in ("mail.ver", "mail.escribir"):
            grant_permiso(rol_ventas, codigo)
        monkeypatch.setattr(envio, "enviar_smtp", lambda *a: None)
        monkeypatch.setattr(envio, "copiar_a_enviados", lambda *a: None)
        b = _buzon(db, "ana@example.com", {"usuario_id": active_user.id})
        db.add(TBCustomer(comp_id=1, cust_id=100, cust_name="Cliente SA", cust_email="cliente@example.org"))
        db.commit()
        entorno.extend([_chat(active_user.id), _chat(active_user.id + 1000, 78)])  # another seller's chat: not offered
        r = client.post(
            "/api/mail/enviar",
            json={"buzon_id": b.id, "para": ["cliente@example.org"], "asunto": "Hola", "cuerpo": "x"},
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        assert r.json()["whatsapp_sin_responder"] == [{"chat_id": 77, "fecha": "2026-12-14", "contacto": "Cliente SA"}]
        assert db.query(CrmClasificacion).count() == 0  # nothing marked until the seller clicks


class TestDiaDeOtroVendedor:
    def test_a_viewer_sees_and_closes_the_viewed_sellers_mail_recorded_for_that_seller(
        self, client, db, admin_auth_headers, rol_admin, grant_permiso, active_user, admin_user, mails
    ):
        """crm.ver_equipo on another seller's Mi día: their mail items, and a "Listo" set for them (it is theirs, the
        audit names the viewer), like a chat's mark (#2670)."""
        grant_permiso(rol_admin, "crm.ver_equipo")
        ver = client.get(
            f"/api/crm/actividad/{DIA}/items", params={"usuario_id": active_user.id}, headers=admin_auth_headers
        )
        assert ver.status_code == 200, ver.text
        propios = {i["id"] for i in ver.json()["items"] if i["origen"] == "mail"}
        assert propios == {mails["respondido"].id, mails["sin_respuesta"].id, mails["compartido"].id}
        item = mails["sin_respuesta"].id  # only in the seller's own mailbox, not the viewer's
        r = client.put(
            f"/api/crm/actividad/{DIA}/items/mail/{item}",
            params={"usuario_id": active_user.id},
            json={"tipo": "no_correspondia"},
            headers=admin_auth_headers,
        )
        assert r.status_code == 200, r.text
        (fila,) = db.query(CrmClasificacion).filter_by(origen="mail").all()
        assert (fila.usuario_id, fila.clasificado_por) == (active_user.id, admin_user.id)
        (audit,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_CIERRE).all()
        assert (audit.usuario_id, audit.valores_nuevos["vendedor_id"]) == (admin_user.id, active_user.id)
        d = actividad._Derivados(db, [active_user.id], DIA, DIA)
        assert d.cerradas[(active_user.id, DIA)] == 1
