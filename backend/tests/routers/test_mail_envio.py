"""Mail E5 (handoffs/mail-imap-plan.md §2): `mail.escribir` replies and writes from an assigned mailbox. The mail goes
out by SMTP and a copy is appended to the server's Sent folder; a reply carries the thread headers. At most 10
recipients per field (no mass mail). Drafts live in Pricing. Every send is recorded and audited. Invented data."""

from __future__ import annotations

import email
from email import policy
from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.auditoria import Auditoria, TipoAccion
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_envio import MailBorrador, MailEnvio
from app.models.mail_mensaje import MailMensaje
from app.services.mail import envio as servicio

CLAVE = "clave-inventada"
ENVIAR = "/api/mail/enviar"


@pytest.fixture(autouse=True)
def claves(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture()
def escribir(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "mail.ver")
    grant_permiso(rol_ventas, "mail.escribir")


@pytest.fixture()
def buzon(db, active_user) -> MailBuzon:
    b = MailBuzon(
        direccion="ventas@example.com",
        nombre="Ventas Ejemplo",
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario="ventas@example.com",
        password_cifrada=cifrador_mail().cifrar(CLAVE),
        carpeta_enviados="INBOX.Sent",
    )
    db.add(b)
    db.flush()
    db.add(MailBuzonAsignacion(buzon_id=b.id, usuario_id=active_user.id))
    db.commit()
    return b


@pytest.fixture()
def servidor(monkeypatch):
    """Fake SMTP and IMAP APPEND: records what would go out."""
    salida = {"smtp": [], "append": []}

    def smtp(host, puerto, usuario, password, desde, destinatarios, crudo):
        salida["smtp"].append((host, puerto, usuario, password, desde, destinatarios, crudo))

    def append(host, puerto, usuario, password, carpeta, crudo):
        salida["append"].append((carpeta, crudo))

    monkeypatch.setattr(servicio, "enviar_smtp", smtp)
    monkeypatch.setattr(servicio, "copiar_a_enviados", append)
    return salida


def _original(db, buzon) -> MailMensaje:
    m = MailMensaje(
        buzon_id=buzon.id,
        carpeta="INBOX",
        uidvalidity=1,
        uid=1,
        message_id="<orig@cliente.example>",
        referencias="<raiz@cliente.example>",
        hilo_id="<raiz@cliente.example>",
        entrante=True,
        de="cliente@cliente.example",
        para=[buzon.direccion],
        cc=[],
        contraparte="cliente@cliente.example",
        asunto="Consulta",
        fecha=datetime(2026, 12, 14, 10, 0, tzinfo=UTC),
    )
    db.add(m)
    db.commit()
    return m


CUERPO = {"para": ["cliente@cliente.example"], "asunto": "Re: Consulta", "cuerpo": "Sí, hay stock."}


class TestPermisos:
    def test_without_mail_escribir_it_is_403(self, client, auth_headers, rol_ventas, grant_permiso, buzon):
        grant_permiso(rol_ventas, "mail.ver")
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 403

    def test_a_mailbox_that_is_not_mine_is_404(self, client, db, auth_headers, escribir, buzon, servidor):
        db.query(MailBuzonAsignacion).delete()
        db.commit()
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 404
        assert servidor["smtp"] == []


class TestEnviar:
    def test_a_reply_goes_out_with_the_thread_headers_and_a_copy_in_sent(
        self, client, db, auth_headers, escribir, buzon, servidor, active_user
    ):
        original = _original(db, buzon)
        r = client.post(
            ENVIAR, json={**CUERPO, "buzon_id": buzon.id, "en_respuesta_a": original.id}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
        assert r.json()["copia_en_enviados"] is True
        ((host, puerto, usuario, password, desde, destinatarios, crudo),) = servidor["smtp"]
        assert (host, puerto, usuario, password, desde) == (
            "smtp.example.com",
            465,
            "ventas@example.com",
            CLAVE,
            "ventas@example.com",
        )
        assert destinatarios == ["cliente@cliente.example"]
        mensaje = email.message_from_bytes(crudo, policy=policy.default)
        assert mensaje["From"] == "Ventas Ejemplo <ventas@example.com>"
        assert (mensaje["To"], mensaje["Subject"]) == ("cliente@cliente.example", "Re: Consulta")
        assert mensaje["In-Reply-To"] == "<orig@cliente.example>"
        assert mensaje["References"] == "<raiz@cliente.example> <orig@cliente.example>"
        assert mensaje.get_content().strip() == "Sí, hay stock."
        assert servidor["append"] == [("INBOX.Sent", crudo)]
        (envio,) = db.query(MailEnvio).all()
        assert (envio.usuario_id, envio.buzon_id, envio.resultado, envio.message_id) == (
            active_user.id,
            buzon.id,
            "ok",
            mensaje["Message-ID"],
        )
        (audit,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_ENVIADO).all()
        assert (audit.usuario_id, audit.entidad_id) == (active_user.id, buzon.id)
        assert audit.valores_nuevos["para"] == ["cliente@cliente.example"] and CLAVE not in str(audit.valores_nuevos)

    def test_a_reply_to_a_mail_without_references_keeps_its_thread(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        """The sync threads a mail by its first References id, else In-Reply-To: the reply must start the same way."""
        original = _original(db, buzon)
        original.referencias, original.in_reply_to = None, "<x@cliente.example>"
        db.commit()
        r = client.post(
            ENVIAR, json={**CUERPO, "buzon_id": buzon.id, "en_respuesta_a": original.id}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
        mensaje = email.message_from_bytes(servidor["smtp"][0][-1], policy=policy.default)
        assert mensaje["References"] == "<x@cliente.example> <orig@cliente.example>"

    @pytest.mark.parametrize(
        "cambio",
        [
            {"para": []},
            {"para": ["no-es-un-mail"]},
            {"para": [f"c{i}@example.org" for i in range(11)]},
            {"asunto": "Hola\r\nBcc: todos@example.org"},
        ],
    )
    def test_bad_recipients_mass_mail_and_header_injection_are_refused(
        self, client, auth_headers, escribir, buzon, servidor, cambio
    ):
        r = client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id, **cambio}, headers=auth_headers)
        assert r.status_code == 422
        assert servidor["smtp"] == []

    def test_an_smtp_failure_is_502_recorded_without_the_password(
        self, client, db, auth_headers, escribir, buzon, monkeypatch
    ):
        def smtp(*args):
            raise RuntimeError(f"535 auth failed {CLAVE}")

        monkeypatch.setattr(servicio, "enviar_smtp", smtp)
        r = client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers)
        assert r.status_code == 502
        assert CLAVE not in r.text
        (envio,) = db.query(MailEnvio).all()
        assert envio.resultado == "error" and CLAVE not in (envio.error or "")

    def test_a_failed_copy_to_sent_still_counts_as_sent(
        self, client, auth_headers, escribir, buzon, servidor, monkeypatch
    ):
        def append(*args):
            raise RuntimeError("APPEND failed")

        monkeypatch.setattr(servicio, "copiar_a_enviados", append)
        r = client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers)
        assert r.status_code == 200
        assert r.json()["copia_en_enviados"] is False
        assert len(servidor["smtp"]) == 1


class TestBorradores:
    def test_drafts_are_mine_and_sending_one_removes_it(
        self, client, db, auth_headers, escribir, buzon, servidor, admin_user
    ):
        r = client.post("/api/mail/borradores", json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers)
        assert r.status_code == 201, r.text
        borrador = r.json()
        assert borrador["origen"] == "ui"
        db.add(MailBorrador(usuario_id=admin_user.id, buzon_id=buzon.id, para=["x@example.org"], cc=[], origen="ui"))
        db.commit()
        assert [b["id"] for b in client.get("/api/mail/borradores", headers=auth_headers).json()] == [borrador["id"]]
        cambio = client.put(
            f"/api/mail/borradores/{borrador['id']}", json={"cuerpo": "Otro texto"}, headers=auth_headers
        )
        assert cambio.json()["cuerpo"] == "Otro texto"
        r = client.post(ENVIAR, json={"borrador_id": borrador["id"]}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert (
            email.message_from_bytes(servidor["smtp"][0][-1], policy=policy.default).get_content().strip()
            == "Otro texto"
        )
        assert db.get(MailBorrador, borrador["id"]) is None

    def test_writing_a_draft_needs_only_mail_ver(self, client, auth_headers, rol_ventas, grant_permiso, buzon):
        grant_permiso(rol_ventas, "mail.ver")
        r = client.post("/api/mail/borradores", json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers)
        assert r.status_code == 201
