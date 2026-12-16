"""Mail E5 (handoffs/mail-imap-plan.md §2): `mail.escribir` replies and writes from an assigned mailbox. The mail goes
out by SMTP and a copy is appended to the server's Sent folder; a reply carries the thread headers. At most 10
recipients per field (no mass mail). Drafts live in Pricing. Every send is recorded and audited. Invented data."""

from __future__ import annotations

import email
from email import policy
from contextlib import nullcontext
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
from app.services.mail import sync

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
        return salida.get("appenduid")  # (UIDVALIDITY, UID) when the server answers APPENDUID, else None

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


def _sincronizar(db, carpetas):
    """One `mail.sync` pass over a fake server that holds `carpetas` ({folder: (uidvalidity, {uid: raw})})."""

    class Falso:
        def uidvalidity(self, carpeta):
            return carpetas[carpeta][0]

        def uids(self, carpeta, desde=1, hasta=None):
            return sorted(u for u in carpetas[carpeta][1] if u >= desde and (hasta is None or u <= hasta))

        def traer(self, carpeta, uids):
            return [(u, carpetas[carpeta][1][u]) for u in uids]

        def carpeta_enviados(self):
            return "INBOX.Sent"

        def listar(self):
            return [(n, ".", []) for n in carpetas]

        def vistos(self, carpeta, uids):
            return {}

        def marcar_vistos(self, carpeta, uids):
            pass

        def cerrar(self):
            pass

    return sync.sincronizar(lambda: nullcontext(db), conectar=lambda *a: Falso())


def _enviados(client, auth_headers):
    r = client.get("/api/mail/mensajes", params={"carpeta": "enviados"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    return r.json()["mensajes"]


class TestEnviadosAlToque:
    """Owner 15/12: "acabo de mandar un mail, llegó al destinatario y no lo veo en los enviados". A sent mail was only
    stored when `mail.sync` read it back from the Sent folder (up to 2 minutes later)."""

    def test_a_sent_mail_is_in_enviados_right_away_under_the_uid_the_server_answered(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        servidor["appenduid"] = (9, 42)
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 200
        (enviado,) = _enviados(client, auth_headers)
        assert (enviado["asunto"], enviado["entrante"], enviado["para"]) == (
            "Re: Consulta",
            False,
            ["cliente@cliente.example"],
        )
        (fila,) = db.query(MailMensaje).all()
        assert (fila.carpeta, fila.uidvalidity, fila.uid) == ("INBOX.Sent", 9, 42)
        assert fila.message_id == db.query(MailEnvio).one().message_id
        assert fila.texto.strip() == "Sí, hay stock."
        # The sync reads the same message back from the Sent folder: it is not stored twice.
        _sincronizar(db, {"INBOX": (7, {}), "INBOX.Sent": (9, {42: servidor["append"][0][1]})})
        assert db.query(MailMensaje).count() == 1
        assert len(_enviados(client, auth_headers)) == 1

    def test_without_appenduid_the_copy_is_stored_and_the_sync_takes_it_over_by_message_id(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 200
        assert len(_enviados(client, auth_headers)) == 1
        (fila,) = db.query(MailMensaje).all()
        assert fila.uidvalidity == servicio.UIDVALIDITY_LOCAL
        _sincronizar(db, {"INBOX": (7, {}), "INBOX.Sent": (9, {42: servidor["append"][0][1]})})
        (fila,) = db.query(MailMensaje).all()
        assert (fila.uidvalidity, fila.uid) == (9, 42)  # now the server's: its attachments load like any mail
        # A later pass does not undo it nor store it again.
        _sincronizar(db, {"INBOX": (7, {}), "INBOX.Sent": (9, {42: servidor["append"][0][1]})})
        assert [(f.uidvalidity, f.uid) for f in db.query(MailMensaje).all()] == [(9, 42)]

    def test_when_the_sync_stores_it_first_the_send_does_not_store_it_again(
        self, client, db, auth_headers, escribir, buzon, servidor, monkeypatch
    ):
        """The sync can read the Sent folder between the APPEND and the send storing its copy."""

        def append(host, puerto, usuario, password, carpeta, crudo):
            servidor["append"].append((carpeta, crudo))
            _sincronizar(db, {"INBOX": (7, {}), "INBOX.Sent": (9, {42: crudo})})
            return None

        monkeypatch.setattr(servicio, "copiar_a_enviados", append)
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 200
        assert [(f.uidvalidity, f.uid) for f in db.query(MailMensaje).all()] == [(9, 42)]
        assert len(_enviados(client, auth_headers)) == 1

    def test_a_mail_whose_copy_to_sent_failed_still_shows_in_enviados(
        self, client, auth_headers, escribir, buzon, servidor, monkeypatch
    ):
        def append(*args):
            raise RuntimeError("APPEND failed")

        monkeypatch.setattr(servicio, "copiar_a_enviados", append)
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 200
        assert len(_enviados(client, auth_headers)) == 1

    def test_an_attachment_of_a_copy_the_server_has_not_numbered_yet_never_goes_to_the_server(
        self, client, db, auth_headers, escribir, buzon, servidor, monkeypatch
    ):
        """GGA on #2720: the local copy has no server UID yet, so its attachments cannot be fetched: it says so
        (409) instead of asking the server for a negative UID and answering 410."""
        from app.models.mail_mensaje import MailAdjunto
        from app.services.mail import bandeja

        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 200
        (fila,) = db.query(MailMensaje).all()
        assert fila.tiene_adjuntos is False  # what Pricing sends today has none
        db.add(MailAdjunto(mensaje_id=fila.id, indice=0, nombre="lista.pdf", tipo="application/pdf", tamano=10))
        db.commit()

        def servidor_imap(*args):
            raise AssertionError("must not ask the server")

        monkeypatch.setattr(bandeja, "contenido_adjunto", servidor_imap)
        r = client.get(f"/api/mail/mensajes/{fila.id}/adjuntos/0", headers=auth_headers)
        assert r.status_code == 409
        assert "Enviados del servidor" in r.json()["error"]["message"]

    def test_a_reply_is_stored_in_its_thread(self, client, db, auth_headers, escribir, buzon, servidor):
        original = _original(db, buzon)
        r = client.post(
            ENVIAR, json={**CUERPO, "buzon_id": buzon.id, "en_respuesta_a": original.id}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
        hilo = client.get(f"/api/mail/mensajes/{original.id}", headers=auth_headers).json()["hilo"]
        assert [h["entrante"] for h in hilo] == [True, False]

    def test_only_the_users_of_the_mailbox_are_told_to_reload(
        self, client, auth_headers, escribir, buzon, servidor, monkeypatch, active_user, admin_user
    ):
        avisos = []
        monkeypatch.setattr(
            servicio,
            "sse_publish_any_process",
            lambda canal, data=None, *, usuario_id=None: avisos.append((canal, usuario_id)),
        )
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 200
        assert avisos == [("mail:nuevo", active_user.id)]  # admin_user is not assigned: nothing for them

    def test_without_a_known_sent_folder_the_copy_moves_to_the_one_the_sync_finds(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        """No Sent folder known at send time: the copy waits under `CARPETA_SIN_SERVIDOR`. When the sync finds the
        real Sent folder holding the same Message-ID, it takes the copy over instead of storing it twice."""
        buzon.carpeta_enviados = None
        db.commit()
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 200
        (fila,) = db.query(MailMensaje).all()
        assert (fila.carpeta, fila.uidvalidity) == (sync.CARPETA_SIN_SERVIDOR, sync.UIDVALIDITY_LOCAL)
        crudo = servidor["smtp"][0][-1]
        _sincronizar(db, {"INBOX": (7, {}), "INBOX.Sent": (9, {42: crudo})})
        db.expire_all()
        assert [(f.carpeta, f.uidvalidity, f.uid) for f in db.query(MailMensaje).all()] == [("INBOX.Sent", 9, 42)]
        assert len(_enviados(client, auth_headers)) == 1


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
