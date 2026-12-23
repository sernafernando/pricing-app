"""Mail E5 (handoffs/mail-imap-plan.md §2): `mail.escribir` replies and writes from an assigned mailbox. The mail goes
out by SMTP and a copy is appended to the server's Sent folder; a reply carries the thread headers. At most 10
recipients per field (no mass mail). Drafts live in Pricing. Every send is recorded and audited. Invented data."""

from __future__ import annotations

import email
import json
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
from app.models.mail_mensaje import MailMensaje, MailSyncEstado
from app.services.mail import attachments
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


class TestBcc:
    """Owner 17/12: "falta CCO en el mail". Hidden recipients get the mail, nobody else learns it, the sender does."""

    BCC = ["jefe@example.org", "archivo@example.org"]

    def test_they_get_the_mail_and_no_header_sent_out_names_them(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        pedido = {**CUERPO, "buzon_id": buzon.id, "cc": ["copia@example.org"], "bcc": self.BCC}
        r = client.post(ENVIAR, json=pedido, headers=auth_headers)
        assert r.status_code == 200, r.text
        destinatarios, crudo = servidor["smtp"][0][5:]
        assert destinatarios == ["cliente@cliente.example", "copia@example.org", *self.BCC]
        assert b"bcc" not in crudo.lower()
        assert not any(d.encode() in crudo for d in self.BCC)
        assert db.query(MailEnvio).one().bcc == self.BCC

    def test_the_audit_log_says_how_many_never_who(
        self, client, db, auth_headers, escribir, buzon, servidor, rol_ventas, grant_permiso
    ):
        """Review of #2838: `productos.ver_auditoria` reads every audit row, whoever the mailbox belongs to."""
        r = client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id, "bcc": self.BCC}, headers=auth_headers)
        assert r.status_code == 200, r.text
        db.query(MailBuzonAsignacion).delete()  # the reader has no mailbox
        db.commit()
        grant_permiso(rol_ventas, "productos.ver_auditoria")
        r = client.get("/api/auditoria", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert '"bcc_count":2' in r.text.replace(" ", "")  # the row is there
        assert not any(d in r.text for d in self.BCC)

    def test_the_sender_sees_them_in_enviados_at_once_and_after_the_sync(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id, "bcc": self.BCC}, headers=auth_headers)
        copia = servidor["append"][0][1]
        assert email.message_from_bytes(copia, policy=policy.default)["Bcc"] == ", ".join(self.BCC)

        def visto():
            (enviado,) = _enviados(client, auth_headers)
            return client.get(f"/api/mail/mensajes/{enviado['id']}", headers=auth_headers).json()["bcc"]

        assert visto() == self.BCC
        _sincronizar(db, {"INBOX": (7, {}), "INBOX.Sent": (9, {42: copia})})
        assert visto() == self.BCC
        # Read only from the server (the send's own copy is gone): the Sent copy still says it.
        db.query(MailMensaje).delete()
        db.query(MailSyncEstado).delete()
        db.commit()
        _sincronizar(db, {"INBOX": (7, {}), "INBOX.Sent": (9, {42: copia})})
        assert visto() == self.BCC

    def test_a_received_mail_never_shows_a_bcc_header(self, buzon):
        crudo = b"From: a@example.org\r\nTo: b@example.org\r\nBcc: c@example.org\r\nSubject: x\r\n\r\nhola"
        assert sync.mensaje(buzon.id, "INBOX", 1, 1, crudo, entrante=True).bcc is None
        assert sync.mensaje(buzon.id, "INBOX.Sent", 1, 1, crudo, entrante=False).bcc == ["c@example.org"]

    def test_with_files_they_stay_hidden_too(self, client, auth_headers, escribir, buzon, servidor):
        datos = {**CUERPO, "buzon_id": buzon.id, "bcc": self.BCC}
        r = client.post(
            "/api/mail/enviar-con-adjuntos",
            data={"datos": json.dumps(datos)},
            files=[("archivos", ("lista.pdf", b"%PDF-1.4 lista", "application/pdf"))],
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        destinatarios, crudo = servidor["smtp"][0][5:]
        assert destinatarios[-2:] == self.BCC
        assert b"bcc" not in crudo.lower() and b"jefe@example.org" not in crudo

    def test_a_draft_keeps_to_cc_and_bcc_and_sends_them(self, client, auth_headers, escribir, buzon, servidor):
        pedido = {**CUERPO, "buzon_id": buzon.id, "cc": ["copia@example.org"], "bcc": self.BCC}
        r = client.post("/api/mail/borradores", json=pedido, headers=auth_headers)
        assert r.status_code == 201, r.text
        url = f"/api/mail/borradores/{r.json()['id']}"
        (b,) = client.get("/api/mail/borradores", headers=auth_headers).json()
        assert (b["para"], b["cc"], b["bcc"]) == (CUERPO["para"], ["copia@example.org"], self.BCC)
        assert client.put(url, json={"asunto": "Otro"}, headers=auth_headers).json()["bcc"] == self.BCC
        assert client.put(url, json={"bcc": self.BCC[:1]}, headers=auth_headers).json()["bcc"] == self.BCC[:1]
        assert client.post(ENVIAR, json={"borrador_id": b["id"]}, headers=auth_headers).status_code == 200
        assert servidor["smtp"][0][5] == [*CUERPO["para"], "copia@example.org", *self.BCC[:1]]

    @pytest.mark.parametrize("bcc", [["no-es-un-mail"], [f"c{i}@example.org" for i in range(11)]])
    def test_bad_or_mass_bcc_is_refused(self, client, auth_headers, escribir, buzon, servidor, bcc):
        r = client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id, "bcc": bcc}, headers=auth_headers)
        assert r.status_code == 422
        assert servidor["smtp"] == []

    def test_without_bcc_sent_and_smtp_get_the_same_bytes(self, client, auth_headers, escribir, buzon, servidor):
        client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers)
        assert servidor["append"][0][1] == servidor["smtp"][0][-1]
        (enviado,) = _enviados(client, auth_headers)
        assert client.get(f"/api/mail/mensajes/{enviado['id']}", headers=auth_headers).json()["bcc"] == []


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


CON_ADJUNTOS = "/api/mail/enviar-con-adjuntos"
PDF = b"%PDF-1.4 lista de precios"
MIB = 1024 * 1024


def _con_adjuntos(client, auth_headers, datos, archivos):
    """POST multipart: `datos` is the same JSON /mail/enviar takes; `archivos` [(name, bytes, client type)]."""
    return client.post(
        CON_ADJUNTOS,
        data={"datos": json.dumps(datos)},
        files=[("archivos", archivo) for archivo in archivos],
        headers=auth_headers,
    )


def _adjuntos(crudo: bytes) -> list[tuple]:
    mensaje = email.message_from_bytes(crudo, policy=policy.default)
    return [(p.get_filename(), p.get_content_type(), p.get_payload(decode=True)) for p in mensaje.iter_attachments()]


def _sin_efectos(db, servidor) -> None:
    assert servidor["smtp"] == [] and servidor["append"] == []
    assert db.query(MailEnvio).count() == 0 and db.query(MailMensaje).count() == 0
    assert db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_ENVIADO).count() == 0


class TestAdjuntos:
    """S2: files attached when composing or replying go out as MIME attachments, in the same bytes SMTP sends and Sent
    keeps. At most 10 files and 10 MiB in total, checked before anything is sent."""

    def test_a_new_mail_goes_out_with_its_files_as_attachments(
        self, client, db, auth_headers, escribir, buzon, servidor, active_user
    ):
        r = _con_adjuntos(
            client,
            auth_headers,
            {**CUERPO, "buzon_id": buzon.id},
            [("lista.pdf", PDF, "application/pdf"), ("datos.bin", b"\x00\x01", "text/html")],
        )
        assert r.status_code == 200, r.text
        assert r.json()["copia_en_enviados"] is True
        ((*_, destinatarios, crudo),) = servidor["smtp"]
        assert destinatarios == ["cliente@cliente.example"]
        mensaje = email.message_from_bytes(crudo, policy=policy.default)
        assert mensaje.get_content_type() == "multipart/mixed"
        texto = mensaje.get_body(("plain",))
        assert texto is not None and texto.get_content().strip() == "Sí, hay stock."
        # The type comes from the vetted name, never from what the browser said.
        assert _adjuntos(crudo) == [
            ("lista.pdf", "application/pdf", PDF),
            ("datos.bin", "application/octet-stream", b"\x00\x01"),
        ]
        assert servidor["append"] == [("INBOX.Sent", crudo)]
        (fila,) = db.query(MailMensaje).all()
        assert fila.tiene_adjuntos is True
        (envio,) = db.query(MailEnvio).all()
        assert (envio.resultado, envio.message_id) == ("ok", mensaje["Message-ID"])
        (audit,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_ENVIADO).all()
        assert audit.usuario_id == active_user.id

    def test_a_reply_with_files_keeps_its_thread_and_signature(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        original = _original(db, buzon)
        firma = {"logo_url": None, "contenido": "<p>Ana</p>"}
        r = _con_adjuntos(
            client,
            auth_headers,
            {**CUERPO, "buzon_id": buzon.id, "en_respuesta_a": original.id, "firma": firma},
            [("foto.JPG", b"jpeg", "image/jpeg")],
        )
        assert r.status_code == 200, r.text
        crudo = servidor["smtp"][0][-1]
        mensaje = email.message_from_bytes(crudo, policy=policy.default)
        assert mensaje["In-Reply-To"] == "<orig@cliente.example>"
        assert mensaje["References"] == "<raiz@cliente.example> <orig@cliente.example>"
        texto = mensaje.get_body(("plain",))
        assert mensaje.get_body(("html",)) is not None and texto is not None and "Ana" in texto.get_content()
        assert _adjuntos(crudo) == [("foto.JPG", "image/jpeg", b"jpeg")]
        assert servidor["append"] == [("INBOX.Sent", crudo)]
        hilo = client.get(f"/api/mail/mensajes/{original.id}", headers=auth_headers).json()["hilo"]
        assert [h["entrante"] for h in hilo] == [True, False]

    def test_a_reopened_draft_is_sent_with_files_and_removed(self, client, db, auth_headers, escribir, buzon, servidor):
        borrador = client.post("/api/mail/borradores", json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers)
        borrador_id = borrador.json()["id"]
        r = _con_adjuntos(client, auth_headers, {"borrador_id": borrador_id}, [("lista.pdf", PDF, "application/pdf")])
        assert r.status_code == 200, r.text
        assert _adjuntos(servidor["smtp"][0][-1]) == [("lista.pdf", "application/pdf", PDF)]
        assert db.get(MailBorrador, borrador_id) is None

    @pytest.mark.parametrize(
        ("nombre", "esperado"),
        [
            ("../../etc/lista.pdf", "lista.pdf"),
            ("C:\\Users\\ana\\lista.pdf", "lista.pdf"),
            ("x" * 300 + ".pdf", "x" * 146 + ".pdf"),
        ],
    )
    def test_a_file_name_loses_its_path_and_control_characters_and_never_adds_recipients(
        self, client, auth_headers, escribir, buzon, servidor, nombre, esperado
    ):
        r = _con_adjuntos(client, auth_headers, {**CUERPO, "buzon_id": buzon.id}, [(nombre, PDF, "application/pdf")])
        assert r.status_code == 200, r.text
        ((*_, destinatarios, crudo),) = servidor["smtp"]
        assert destinatarios == ["cliente@cliente.example"]
        mensaje = email.message_from_bytes(crudo, policy=policy.default)
        assert mensaje["Bcc"] is None and mensaje["To"] == "cliente@cliente.example"
        assert _adjuntos(crudo) == [(esperado, "application/pdf", PDF)]

    def test_a_raw_line_break_in_a_name_is_removed(self):
        """httpx escapes control characters on the wire; another client may not."""
        assert attachments.nombre_seguro("lista\x07\x1b\t.pdf") == "lista.pdf"
        assert attachments.nombre_seguro("a\r\nBcc: todos@example.org.pdf") == "aBcc: todos@example.org.pdf"
        assert attachments.nombre_seguro("../\r\n") == attachments.NOMBRE_POR_DEFECTO

    def test_more_than_ten_files_is_413_and_nothing_is_sent(
        self, client, db, auth_headers, escribir, buzon, servidor, monkeypatch
    ):
        monkeypatch.setattr(servicio, "cifrador_mail", lambda: pytest.fail("must not read the mailbox password"))
        r = _con_adjuntos(
            client,
            auth_headers,
            {**CUERPO, "buzon_id": buzon.id},
            [(f"a{i}.pdf", PDF, "application/pdf") for i in range(11)],
        )
        assert r.status_code == 413
        assert r.json()["error"]["message"] == "Podés adjuntar hasta 10 archivos por mail"
        _sin_efectos(db, servidor)

    def test_more_than_ten_mib_in_total_is_413_and_nothing_is_sent(
        self, client, db, auth_headers, escribir, buzon, servidor, monkeypatch
    ):
        monkeypatch.setattr(servicio, "cifrador_mail", lambda: pytest.fail("must not read the mailbox password"))
        archivos = [("a.pdf", b"a" * (5 * MIB), "application/pdf"), ("b.pdf", b"b" * (5 * MIB + 1), "application/pdf")]
        r = _con_adjuntos(client, auth_headers, {**CUERPO, "buzon_id": buzon.id}, archivos)
        assert r.status_code == 413
        assert r.json()["error"]["message"] == "Los adjuntos superan los 10 MB en total"
        _sin_efectos(db, servidor)

    def test_exactly_ten_files_and_ten_mib_go_out(self, client, auth_headers, escribir, buzon, servidor):
        archivos = [(f"a{i}.pdf", b"a" * MIB, "application/pdf") for i in range(10)]
        r = _con_adjuntos(client, auth_headers, {**CUERPO, "buzon_id": buzon.id}, archivos)
        assert r.status_code == 200, r.text
        assert len(_adjuntos(servidor["smtp"][0][-1])) == 10

    def test_without_mail_escribir_it_is_403_and_nothing_is_sent(
        self, client, db, auth_headers, rol_ventas, grant_permiso, buzon, servidor
    ):
        grant_permiso(rol_ventas, "mail.ver")
        r = _con_adjuntos(client, auth_headers, {**CUERPO, "buzon_id": buzon.id}, [("a.pdf", PDF, "application/pdf")])
        assert r.status_code == 403
        _sin_efectos(db, servidor)

    def test_without_a_session_it_is_refused(self, client, db, buzon, servidor):
        r = client.post(
            CON_ADJUNTOS,
            data={"datos": json.dumps({**CUERPO, "buzon_id": buzon.id})},
            files=[("archivos", ("a.pdf", PDF))],
        )
        assert r.status_code in (401, 403)
        _sin_efectos(db, servidor)

    def test_a_mailbox_that_is_not_mine_is_404_and_nothing_is_sent(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        db.query(MailBuzonAsignacion).delete()
        db.commit()
        r = _con_adjuntos(client, auth_headers, {**CUERPO, "buzon_id": buzon.id}, [("a.pdf", PDF, "application/pdf")])
        assert r.status_code == 404
        _sin_efectos(db, servidor)

    @pytest.mark.parametrize(
        "datos",
        [
            {**CUERPO, "para": ["no-es-un-mail"]},
            {**CUERPO, "asunto": "Hola\r\nBcc: todos@example.org"},
            {**CUERPO, "bcc": ["no-es-un-mail"]},
            {**CUERPO, "reply_to": ["todos@example.org"]},
        ],
    )
    def test_the_mail_data_is_validated_like_a_send_without_files(
        self, client, db, auth_headers, escribir, buzon, servidor, datos
    ):
        r = _con_adjuntos(client, auth_headers, {**datos, "buzon_id": buzon.id}, [("a.pdf", PDF, "application/pdf")])
        assert r.status_code == 422
        _sin_efectos(db, servidor)

    def test_a_send_without_files_keeps_its_plain_text_body(self, client, auth_headers, escribir, buzon, servidor):
        """PRESERVE: /mail/enviar (the inbox without files and the MCP) still sends one plain text part."""
        assert client.post(ENVIAR, json={**CUERPO, "buzon_id": buzon.id}, headers=auth_headers).status_code == 200
        mensaje = email.message_from_bytes(servidor["smtp"][0][-1], policy=policy.default)
        assert (mensaje.get_content_type(), mensaje.get_content().strip()) == ("text/plain", "Sí, hay stock.")


TEXTO_FORMATO = "Hola\n\n- uno\n- dos\n1. primero\nVer precios (https://example.org/precios)"
HTML_FORMATO = (
    "<p>Hola</p><p></p><ul><li><p><strong>uno</strong></p></li><li><p><em>dos</em></p></li></ul>"
    '<ol><li><p>primero</p></li></ol><p><a href="https://example.org/precios">Ver precios</a></p>'
)
FORMATEADO = {**CUERPO, "cuerpo": TEXTO_FORMATO, "cuerpo_html": HTML_FORMATO}


def _partes(crudo: bytes) -> tuple:
    """(content type tree, plain part, html part or None) of a sent mail."""
    mensaje = email.message_from_bytes(crudo, policy=policy.default)
    arbol = [p.get_content_type() for p in mensaje.walk()]
    texto, html = mensaje.get_body(("plain",)), mensaje.get_body(("html",))
    assert texto is not None
    return arbol, texto.get_content(), html.get_content() if html is not None else None


class TestFormato:
    """S3: a formatted compose/reply body goes out as HTML with a plain-text alternative. The HTML is sanitized by the
    server on a strict allowlist; the typed plain text stays the text part (and what drafts keep)."""

    def test_a_formatted_mail_goes_as_text_then_html(self, client, db, auth_headers, escribir, buzon, servidor):
        r = client.post(ENVIAR, json={**FORMATEADO, "buzon_id": buzon.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        crudo = servidor["smtp"][0][-1]
        arbol, texto, html = _partes(crudo)
        assert arbol == ["multipart/alternative", "text/plain", "text/html"]
        assert texto.rstrip("\n") == TEXTO_FORMATO
        for marca in ("<strong>uno</strong>", "<em>dos</em>", "<ul", "<ol", "<li>", ">Ver precios</a>"):
            assert marca in html
        assert 'href="https://example.org/precios"' in html
        assert '<p style="margin:0;"><br></p>' in html  # an empty line keeps its height
        assert servidor["append"] == [("INBOX.Sent", crudo)]
        assert db.query(MailMensaje).one().texto.rstrip("\n") == TEXTO_FORMATO

    def test_a_signed_formatted_reply_carries_both_variants(self, client, db, auth_headers, escribir, buzon, servidor):
        original = _original(db, buzon)
        firma = {"logo_url": None, "contenido": "<p>Ana</p>"}
        datos = {**FORMATEADO, "buzon_id": buzon.id, "en_respuesta_a": original.id, "firma": firma}
        assert client.post(ENVIAR, json=datos, headers=auth_headers).status_code == 200
        mensaje = email.message_from_bytes(servidor["smtp"][0][-1], policy=policy.default)
        assert mensaje["In-Reply-To"] == "<orig@cliente.example>"
        arbol, texto, html = _partes(servidor["smtp"][0][-1])
        assert arbol == ["multipart/alternative", "text/plain", "text/html"]
        assert texto == f"{TEXTO_FORMATO}\n\n-- \nAna\n"
        assert html.index("<strong>uno</strong>") < html.index("Ana") and "&lt;strong&gt;" not in html

    @pytest.mark.parametrize("firma", [None, {"logo_url": None, "contenido": "<p>Ana</p>"}])
    def test_a_formatted_mail_with_files_is_mixed_alternative_then_attachments(
        self, client, auth_headers, escribir, buzon, servidor, firma
    ):
        datos = {**FORMATEADO, "buzon_id": buzon.id, **({"firma": firma} if firma else {})}
        r = _con_adjuntos(client, auth_headers, datos, [("lista.pdf", PDF, "application/pdf")])
        assert r.status_code == 200, r.text
        crudo = servidor["smtp"][0][-1]
        arbol, texto, html = _partes(crudo)
        assert arbol == ["multipart/mixed", "multipart/alternative", "text/plain", "text/html", "application/pdf"]
        assert texto.startswith(TEXTO_FORMATO) and "<strong>uno</strong>" in html
        assert _adjuntos(crudo) == [("lista.pdf", "application/pdf", PDF)]

    def test_a_reopened_draft_is_sent_formatted_and_keeps_only_text_stored(
        self, client, db, auth_headers, escribir, buzon, servidor
    ):
        r = client.post(
            "/api/mail/borradores", json={**CUERPO, "buzon_id": buzon.id, "cuerpo": TEXTO_FORMATO}, headers=auth_headers
        )
        borrador_id = r.json()["id"]
        assert client.get("/api/mail/borradores", headers=auth_headers).json()[0]["cuerpo"] == TEXTO_FORMATO
        r = client.post(ENVIAR, json={"borrador_id": borrador_id, "cuerpo_html": HTML_FORMATO}, headers=auth_headers)
        assert r.status_code == 200, r.text
        arbol, texto, html = _partes(servidor["smtp"][0][-1])
        assert arbol == ["multipart/alternative", "text/plain", "text/html"]
        assert texto.rstrip("\n") == TEXTO_FORMATO and "<strong>uno</strong>" in html
        assert db.get(MailBorrador, borrador_id) is None

    def test_a_draft_does_not_take_html(self, client, db, auth_headers, escribir, buzon, servidor):
        """PRESERVE: drafts keep plain text; the formatted body only travels with the send."""
        r = client.post("/api/mail/borradores", json={**FORMATEADO, "buzon_id": buzon.id}, headers=auth_headers)
        assert r.status_code == 422
        assert db.query(MailBorrador).count() == 0

    def test_another_users_draft_is_still_404_with_html(
        self, client, db, auth_headers, escribir, buzon, servidor, admin_user
    ):
        ajeno = MailBorrador(usuario_id=admin_user.id, buzon_id=buzon.id, para=["x@example.org"], cc=[], origen="ui")
        db.add(ajeno)
        db.commit()
        r = client.post(ENVIAR, json={"borrador_id": ajeno.id, "cuerpo_html": HTML_FORMATO}, headers=auth_headers)
        assert r.status_code == 404
        _sin_efectos(db, servidor)

    @pytest.mark.parametrize(
        ("inseguro", "ausente"),
        [
            ('<p onclick="marcador()">Hola</p>', ["onclick", "marcador"]),
            ("<p>Hola</p><script>marcador_script()</script>", ["<script", "marcador_script"]),
            ("<style>p{color:red}</style><p>Hola</p>", ["<style", "color:red"]),
            ('<p>Hola</p><img src="https://example.org/pixel.png" alt="x">', ["<img", "pixel.png"]),
            ('<p style="background:url(https://example.org/x.png)">Hola</p>', ["background", "x.png"]),
            ('<p><a href="javascript:void(0)">Hola</a></p>', ["javascript:"]),
            ('<p><a href="data:text/html,marcador">Hola</a></p>', ["data:", "marcador"]),
            ('<p><a href="/relativo">Hola</a></p>', ["/relativo"]),
            ('<iframe src="https://example.org/marco"></iframe><p>Hola</p>', ["<iframe", "marco"]),
            ('<p class="x" id="y">Hola</p><!-- nota -->', ['class="x"', 'id="y"', "nota"]),
        ],
    )
    def test_unsafe_markup_never_goes_out(self, client, auth_headers, escribir, buzon, servidor, inseguro, ausente):
        datos = {**CUERPO, "buzon_id": buzon.id, "cuerpo_html": inseguro}
        assert client.post(ENVIAR, json=datos, headers=auth_headers).status_code == 200
        arbol, texto, html = _partes(servidor["smtp"][0][-1])
        assert arbol == ["multipart/alternative", "text/plain", "text/html"]
        assert "Hola" in html and texto.strip() == "Sí, hay stock."
        for resto in ausente:
            assert resto not in html

    @pytest.mark.parametrize(
        "vacio", ["", "<p></p>", "<script>marcador()</script>", '<img src="https://example.org/p.png">']
    )
    def test_html_without_text_after_cleaning_goes_as_plain_text(
        self, client, auth_headers, escribir, buzon, servidor, vacio
    ):
        datos = {**CUERPO, "buzon_id": buzon.id, "cuerpo_html": vacio}
        assert client.post(ENVIAR, json=datos, headers=auth_headers).status_code == 200
        mensaje = email.message_from_bytes(servidor["smtp"][0][-1], policy=policy.default)
        assert (mensaje.get_content_type(), mensaje.get_content().strip()) == ("text/plain", "Sí, hay stock.")

    def test_a_signed_mail_without_html_keeps_the_escaped_text(self, client, auth_headers, escribir, buzon, servidor):
        """PRESERVE: a signed unformatted mail still shows the typed text escaped, as before."""
        datos = {
            **CUERPO,
            "cuerpo": "a <b> c",
            "buzon_id": buzon.id,
            "firma": {"logo_url": None, "contenido": "<p>Ana</p>"},
        }
        assert client.post(ENVIAR, json=datos, headers=auth_headers).status_code == 200
        _, texto, html = _partes(servidor["smtp"][0][-1])
        assert "a &lt;b&gt; c" in html and texto.startswith("a <b> c")
