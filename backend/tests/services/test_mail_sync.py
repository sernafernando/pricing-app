"""Mail E2 (handoffs/mail-imap-plan.md §2): the sync reads INBOX and the Sent folder of every active mailbox, newest
mail first, never twice; a UIDVALIDITY change starts the folder over without duplicating what was already stored.
The IMAP side is a fake connection; the parsing goes through imap-tools on a raw message. Invented data."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailAdjunto, MailMensaje, MailSyncEstado
from app.services.mail import bandeja, sync

CLAVE = "clave-inventada"


def crudo(
    uid: int, asunto: str, *, de="cliente@example.org", message_id=None, in_reply_to=None, adjunto=False
) -> bytes:
    message_id = message_id or f"<m{uid}@example.org>"
    cabeceras = [
        f"From: Cliente Ejemplo <{de}>",
        "To: ventas@example.com",
        "Cc: otro@example.org",
        f"Subject: {asunto}",
        "Date: Mon, 14 Dec 2026 10:00:00 -0300",
        f"Message-ID: {message_id}",
    ]
    if in_reply_to:
        cabeceras += [f"In-Reply-To: {in_reply_to}", f"References: {in_reply_to}"]
    if not adjunto:
        cabeceras.append("Content-Type: text/plain; charset=utf-8")
        return ("\r\n".join(cabeceras) + "\r\n\r\nHola, ¿tienen stock?\r\n").encode()
    cabeceras.append('Content-Type: multipart/mixed; boundary="B"')
    cuerpo = (
        "--B\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nVa la factura\r\n"
        '--B\r\nContent-Type: application/pdf\r\nContent-Disposition: attachment; filename="factura.pdf"\r\n'
        "Content-Transfer-Encoding: base64\r\n\r\nJVBERi0xLjQK\r\n--B--\r\n"
    )
    return ("\r\n".join(cabeceras) + "\r\n\r\n" + cuerpo).encode()


class ImapFalso:
    """What `sync.ConexionImap` answers, per folder: (uidvalidity, {uid: raw message})."""

    def __init__(self, carpetas: dict[str, tuple[int, dict[int, bytes]]], enviados: str | None = None):
        self.carpetas = carpetas
        self.enviados = enviados
        self.pedidos: list[tuple[str, list[int]]] = []
        self.rangos: list[tuple[str, int, int | None]] = []
        self.login = None
        self.vistos_servidor: set[tuple[str, int]] = set()  # (folder, uid) flagged \\Seen on the server
        self.marcados: list[tuple[str, list[int]]] = []
        self.falla_marcar = False
        self.desmarcados: list[tuple[str, list[int]]] = []
        self.atributos: dict[str, list[str]] = {}  # LIST flags per folder; a folder only here is not selectable
        self.desde: dict[str, int] = {}  # per folder: the oldest UID inside the backfill window (UID SEARCH SINCE)

    def listar(self) -> list[tuple[str, str, list[str]]]:
        nombres = list(self.carpetas) + [n for n in self.atributos if n not in self.carpetas]
        return [(n, ".", self.atributos.get(n, [])) for n in nombres]

    def buscar_message_id(self, carpeta: str, message_id: str) -> list[int]:
        cabecera = f"Message-ID: {message_id}".encode()
        return sorted(u for u, raw in self.carpetas[carpeta][1].items() if cabecera in raw)

    def primer_uid_desde(self, carpeta: str, dia) -> int | None:
        self.ventana = (carpeta, dia)
        uids = sorted(self.carpetas[carpeta][1])
        desde = self.desde.get(carpeta, uids[0] if uids else None)
        return next((u for u in uids if desde is not None and u >= desde), None)

    def vistos(self, carpeta: str, uids: list[int]) -> dict[int, bool]:
        return {u: (carpeta, u) in self.vistos_servidor for u in uids if u in self.carpetas[carpeta][1]}

    def marcar_vistos(self, carpeta: str, uids: list[int]) -> None:
        if self.falla_marcar:
            raise OSError("STORE failed")
        self.marcados.append((carpeta, list(uids)))
        self.vistos_servidor |= {(carpeta, u) for u in uids}

    def desmarcar_vistos(self, carpeta: str, uids: list[int]) -> None:
        self.desmarcados.append((carpeta, list(uids)))
        self.vistos_servidor -= {(carpeta, u) for u in uids}

    def uidvalidity(self, carpeta: str) -> int:
        return self.carpetas[carpeta][0]

    def uids(self, carpeta: str, desde: int = 1, hasta: int | None = None) -> list[int]:
        self.rangos.append((carpeta, desde, hasta))
        return sorted(u for u in self.carpetas[carpeta][1] if u >= desde and (hasta is None or u <= hasta))

    def traer(self, carpeta: str, uids: list[int]) -> list[tuple[int, bytes]]:
        self.pedidos.append((carpeta, list(uids)))
        return [(u, self.carpetas[carpeta][1][u]) for u in uids]

    def carpeta_enviados(self) -> str | None:
        return self.enviados

    def cerrar(self) -> None:
        pass


@pytest.fixture(autouse=True)
def claves(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture()
def buzon(db) -> MailBuzon:
    b = MailBuzon(
        direccion="ventas@example.com",
        nombre="Ventas",
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario="ventas@example.com",
        password_cifrada=cifrador_mail().cifrar(CLAVE),
        carpeta_enviados="INBOX.Sent",
    )
    db.add(b)
    db.commit()
    return b


def _conectar(falso: ImapFalso):
    def conectar(host, puerto, usuario, password):
        falso.login = (host, puerto, usuario, password)
        return falso

    return conectar


def _correr(db, falso, **kw):
    return sync.sincronizar(lambda: nullcontext(db), conectar=_conectar(falso), **kw)


class TestNuevos:
    def test_first_run_stores_the_newest_of_inbox_and_sent(self, db, buzon, monkeypatch):
        monkeypatch.setattr(sync, "LOTE_NUEVOS", 2)
        falso = ImapFalso(
            {
                "INBOX": (7, {1: crudo(1, "Viejo"), 2: crudo(2, "Consulta"), 3: crudo(3, "Presupuesto", adjunto=True)}),
                "INBOX.Sent": (
                    9,
                    {5: crudo(5, "Re: Consulta", de="ventas@example.com", in_reply_to="<m2@example.org>")},
                ),
            }
        )
        detalle = _correr(db, falso)
        assert falso.login == ("imap.example.com", 993, "ventas@example.com", CLAVE)
        assert falso.pedidos == [("INBOX", [3, 2]), ("INBOX.Sent", [5])]
        assert detalle["nuevos"] == 3
        mensajes = {m.uid: m for m in db.query(MailMensaje).all()}
        assert set(mensajes) == {2, 3, 5}
        consulta = mensajes[2]
        assert (consulta.carpeta, consulta.uidvalidity, consulta.entrante) == ("INBOX", 7, True)
        assert (consulta.de, consulta.de_nombre, consulta.asunto) == (
            "cliente@example.org",
            "Cliente Ejemplo",
            "Consulta",
        )
        assert consulta.para == ["ventas@example.com"] and consulta.cc == ["otro@example.org"]
        assert consulta.texto.strip() == "Hola, ¿tienen stock?"
        assert consulta.fecha.replace(tzinfo=None) == datetime(2026, 12, 14, 13, 0)  # stored in UTC
        respuesta = mensajes[5]
        assert (respuesta.entrante, respuesta.hilo_id) == (False, "<m2@example.org>")
        assert consulta.hilo_id == "<m2@example.org>"
        (adjunto,) = db.query(MailAdjunto).all()
        assert (adjunto.mensaje_id, adjunto.nombre, adjunto.tipo, adjunto.indice) == (
            mensajes[3].id,
            "factura.pdf",
            "application/pdf",
            0,
        )
        assert mensajes[3].tiene_adjuntos is True
        inbox = db.query(MailSyncEstado).filter_by(carpeta="INBOX").one()
        assert (inbox.uidvalidity, inbox.ultimo_uid, inbox.backfill_hasta_uid) == (7, 3, 2)

    def test_next_run_only_brings_what_is_new(self, db, buzon):
        mensajes = {1: crudo(1, "Uno")}
        falso = ImapFalso({"INBOX": (7, mensajes), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        mensajes[2] = crudo(2, "Dos")
        falso.pedidos.clear()
        assert _correr(db, falso)["nuevos"] == 1
        assert falso.pedidos == [("INBOX", [2])]
        assert db.query(MailMensaje).count() == 2
        assert falso.rangos[-2] == ("INBOX", 2, None)  # only the UIDs above the newest stored

    def test_a_new_uidvalidity_starts_over_without_duplicates(self, db, buzon):
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        falso.carpetas["INBOX"] = (8, {10: crudo(10, "Uno", message_id="<m1@example.org>"), 11: crudo(11, "Nuevo")})
        _correr(db, falso)
        assert sorted(m.asunto for m in db.query(MailMensaje).all()) == ["Nuevo", "Uno"]
        uno = db.query(MailMensaje).filter_by(asunto="Uno").one()
        assert (uno.uidvalidity, uno.uid) == (8, 10)  # follows the renumbering: its attachments stay reachable
        inbox = db.query(MailSyncEstado).filter_by(carpeta="INBOX").one()
        assert (inbox.uidvalidity, inbox.ultimo_uid) == (8, 11)


class TestHueco:
    def test_more_new_mail_than_one_batch_is_all_read_over_the_next_runs(self, db, buzon, monkeypatch):
        """E.g. the worker was down for an hour: nothing between the old newest and the new batch is lost."""
        monkeypatch.setattr(sync, "LOTE_NUEVOS", 2)
        mensajes = {1: crudo(1, "M1")}
        falso = ImapFalso({"INBOX": (7, mensajes), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        mensajes.update({u: crudo(u, f"M{u}") for u in range(2, 7)})
        for _ in range(3):
            _correr(db, falso)
        assert sorted(m.uid for m in db.query(MailMensaje).all()) == [1, 2, 3, 4, 5, 6]

    def test_one_message_that_cannot_be_stored_does_not_block_the_folder(self, db, buzon, monkeypatch):
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Malo"), 2: crudo(2, "Bueno")}), "INBOX.Sent": (9, {})})
        original = sync.mensaje

        def mensaje(buzon_id, carpeta, uidvalidity, uid, crudo_, entrante):
            fila = original(buzon_id, carpeta, uidvalidity, uid, crudo_, entrante)
            if uid == 1:
                fila.entrante = None  # NOT NULL: this row fails on insert
            return fila

        monkeypatch.setattr(sync, "mensaje", mensaje)
        _correr(db, falso)
        assert [m.asunto for m in db.query(MailMensaje).all()] == ["Bueno"]
        assert db.query(MailSyncEstado).filter_by(carpeta="INBOX").one().ultimo_uid == 2


class TestBuzones:
    def test_the_sent_folder_is_found_by_the_sync_when_unknown(self, db, buzon):
        buzon.carpeta_enviados = None
        db.commit()
        falso = ImapFalso({"INBOX": (7, {}), "Enviados": (3, {4: crudo(4, "Re")})}, enviados="Enviados")
        _correr(db, falso)
        assert db.get(MailBuzon, buzon.id).carpeta_enviados == "Enviados"
        assert [m.carpeta for m in db.query(MailMensaje).all()] == ["Enviados"]

    def test_inactive_mailboxes_and_unknown_sent_folders_are_skipped(self, db, buzon):
        buzon.carpeta_enviados = None
        db.commit()
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")})})
        _correr(db, falso)
        assert falso.pedidos == [("INBOX", [1])]
        buzon.activo = False
        db.commit()
        falso.pedidos.clear()
        _correr(db, falso)
        assert falso.pedidos == []

    def test_a_failing_mailbox_keeps_its_error_without_the_password(self, db, buzon):
        def conectar(host, puerto, usuario, password):
            raise RuntimeError(f"LOGIN failed with {password}")

        detalle = sync.sincronizar(lambda: nullcontext(db), conectar=conectar)
        assert detalle["errores"] == 1
        estado = db.query(MailSyncEstado).filter_by(buzon_id=buzon.id, carpeta="INBOX").one()
        assert "LOGIN failed" in estado.ultimo_error and CLAVE not in estado.ultimo_error


class TestBackfill:
    def test_at_night_the_history_is_read_downwards_in_batches_until_done(self, db, buzon, monkeypatch):
        monkeypatch.setattr(sync, "LOTE_NUEVOS", 2)
        monkeypatch.setattr(sync, "LOTE_BACKFILL", 2)
        falso = ImapFalso({"INBOX": (7, {u: crudo(u, f"M{u}") for u in range(1, 6)}), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        falso.pedidos.clear()
        _correr(db, falso)  # daytime: nothing old is read
        assert falso.pedidos == []
        _correr(db, falso, backfill=True)
        assert falso.pedidos == [("INBOX", [3, 2])]
        _correr(db, falso, backfill=True)
        assert falso.pedidos[-1] == ("INBOX", [1])
        inbox = db.query(MailSyncEstado).filter_by(carpeta="INBOX").one()
        assert (inbox.backfill_hasta_uid, inbox.backfill_terminado) == (1, True)
        falso.pedidos.clear()
        _correr(db, falso, backfill=True)
        assert falso.pedidos == []
        assert sorted(m.uid for m in db.query(MailMensaje).all()) == [1, 2, 3, 4, 5]


class TestVinculacionEnLaSync:
    def test_each_run_links_only_its_new_mail_and_the_night_sweep_links_the_rest(self, db, buzon, monkeypatch):
        llamadas = []
        monkeypatch.setattr(sync.vinculos, "vincular_pendientes", lambda db, solo=None: llamadas.append(solo) or 0)
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno", de="a@cliente.example")}), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        assert llamadas == [["a@cliente.example"]]
        _correr(db, falso)  # nothing new: nothing to link
        assert llamadas == [["a@cliente.example"]]
        _correr(db, falso, barrido_completo=True)
        assert llamadas[-1] is None  # the whole unlinked mail, once a night


def _avisos(monkeypatch) -> list:
    avisos = []
    monkeypatch.setattr(
        sync, "sse_publish_any_process", lambda canal, data=None, *, usuario_id=None: avisos.append((canal, usuario_id))
    )
    return avisos


class TestAvisoEnVivo:
    """Owner 15/12: "no actualiza sola la sección, si no refresheo yo no trae nada". A pass that stores new mail tells
    the open inboxes to reload. Only the users who see the mailbox (assigned directly or by a role, main or additional:
    the rule of the list) get the event, and it carries no mail data."""

    def test_a_pass_that_stores_new_mail_tells_the_inbox_to_reload(
        self, db, buzon, monkeypatch, active_user, admin_user
    ):
        db.add(MailBuzonAsignacion(buzon_id=buzon.id, usuario_id=active_user.id))
        db.commit()
        avisos = _avisos(monkeypatch)
        mensajes = {1: crudo(1, "Uno")}
        falso = ImapFalso({"INBOX": (7, mensajes), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        assert avisos == [("mail:nuevo", active_user.id)]  # never to admin_user: the mailbox is not theirs
        _correr(db, falso)  # nothing new: no event
        assert len(avisos) == 1
        mensajes[2] = crudo(2, "Dos")
        _correr(db, falso)
        assert len(avisos) == 2

    def test_the_users_of_a_mailbox_are_those_of_the_list(
        self, db, buzon, active_user, admin_user, rol_ventas, rol_admin
    ):
        from app.models.usuario_rol_adicional import UsuarioRolAdicional
        from app.services.mail import bandeja

        assert bandeja.usuarios_del_buzon(db, buzon.id) == set()
        db.add(MailBuzonAsignacion(buzon_id=buzon.id, rol_id=rol_ventas.id))
        db.commit()
        assert bandeja.usuarios_del_buzon(db, buzon.id) == {active_user.id}  # by their main role
        db.query(MailBuzonAsignacion).delete()
        db.add(MailBuzonAsignacion(buzon_id=buzon.id, rol_id=rol_ventas.id))
        db.add(UsuarioRolAdicional(usuario_id=admin_user.id, rol_id=rol_ventas.id))
        db.commit()
        assert bandeja.usuarios_del_buzon(db, buzon.id) == {active_user.id, admin_user.id}  # by an additional role
        for usuario in (active_user, admin_user):  # the same rule as the list
            assert buzon.id in bandeja.buzon_ids(db, usuario)

    def test_the_channel_is_one_the_browser_may_listen_to(self):
        from app.routers.sse import VALID_CHANNELS

        assert sync.CANAL_SSE in VALID_CHANNELS


class TestLeidos:
    """Owner 15/12: he could not tell read mail from unread, and wants it both ways: mail read in webmail or on the
    phone shows read in Pricing on the next pass, and mail opened in Pricing is flagged \\Seen on the server by the next
    pass (opening never waits for the server; a failed write is retried)."""

    def test_read_and_unread_follow_the_server(self, db, buzon, monkeypatch, active_user):
        db.add(MailBuzonAsignacion(buzon_id=buzon.id, usuario_id=active_user.id))
        db.commit()
        avisos = _avisos(monkeypatch)
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno"), 2: crudo(2, "Dos")}), "INBOX.Sent": (9, {})})
        falso.vistos_servidor = {("INBOX", 2)}
        _correr(db, falso)
        assert {m.uid: m.leido for m in db.query(MailMensaje)} == {1: False, 2: True}
        avisos.clear()
        falso.vistos_servidor = {("INBOX", 1)}  # read 1 and marked 2 unread in webmail
        _correr(db, falso)
        db.expire_all()
        assert {m.uid: m.leido for m in db.query(MailMensaje)} == {1: True, 2: False}
        assert avisos == [("mail:nuevo", active_user.id)]  # the open inboxes show the change
        assert falso.marcados == []  # nothing opened in Pricing: nothing written to the server

    def test_old_unread_mail_read_elsewhere_stops_counting_as_unread(self, db, buzon, monkeypatch):
        """Mail stored before the read state existed starts unread; past the newest batch it is still mirrored."""
        monkeypatch.setattr(sync, "LOTE_LEIDOS", 1)
        falso = ImapFalso({"INBOX": (7, {u: crudo(u, f"M{u}") for u in (1, 2, 3)}), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        assert not any(m.leido for m in db.query(MailMensaje))
        falso.vistos_servidor = {("INBOX", 1), ("INBOX", 2), ("INBOX", 3)}
        _correr(db, falso)
        db.expire_all()
        assert all(m.leido for m in db.query(MailMensaje))

    def test_a_failure_reading_the_flags_does_not_stop_the_mailbox(self, db, buzon):
        falso = ImapFalso(
            {"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {5: crudo(5, "Re", de="ventas@example.com")})}
        )

        def vistos(carpeta, uids):
            raise OSError("FETCH FLAGS failed")

        falso.vistos = vistos
        detalle = _correr(db, falso)
        assert detalle["errores"] == 0
        assert ("INBOX.Sent", [5]) in falso.pedidos  # the Sent folder was still read

    def test_unread_mail_gone_from_the_server_stops_counting_as_unread(self, db, buzon):
        """Spam deleted unread in webmail: the server no longer answers its flags, so it must not stay unread forever
        (nor fill the unread batch every pass). The same for unread mail left under an old UIDVALIDITY."""
        mensajes = {1: crudo(1, "Spam"), 2: crudo(2, "Consulta")}
        falso = ImapFalso({"INBOX": (7, mensajes), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        del mensajes[1]  # deleted on the server, never opened
        db.add(
            MailMensaje(
                buzon_id=buzon.id,
                carpeta="INBOX",
                uidvalidity=6,
                uid=1,
                message_id="<viejo@example.org>",
                entrante=True,
                para=[],
                cc=[],
                leido=False,
            )
        )
        db.commit()
        _correr(db, falso)
        db.expire_all()
        assert {(m.uidvalidity, m.uid): m.leido for m in db.query(MailMensaje)} == {
            (7, 1): True,
            (7, 2): False,  # still on the server and unseen: still unread
            (6, 1): True,
        }

    def test_a_uid_missing_only_from_the_flags_answer_keeps_its_read_state(self, db, buzon):
        """Verify #2718: a FETCH (FLAGS) answer that leaves a UID out does not prove it was deleted. Only a UID the
        folder's UID SEARCH no longer lists counts as gone."""
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno"), 2: crudo(2, "Dos")}), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        leer_flags = falso.vistos
        falso.vistos = lambda carpeta, uids: {u: v for u, v in leer_flags(carpeta, uids).items() if u != 1}
        _correr(db, falso)
        db.expire_all()
        assert {m.uid: m.leido for m in db.query(MailMensaje)} == {1: False, 2: False}

    def test_a_failure_in_the_read_state_step_does_not_stop_the_mailbox(self, db, buzon, monkeypatch):
        def falla(*args):
            raise OSError("server gone")

        monkeypatch.setattr(sync, "_leidos", falla)
        falso = ImapFalso(
            {"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {5: crudo(5, "Re", de="ventas@example.com")})}
        )
        detalle = _correr(db, falso)
        assert detalle["errores"] == 0
        assert ("INBOX.Sent", [5]) in falso.pedidos

    def test_mail_opened_in_pricing_is_flagged_seen_on_the_server_by_the_next_pass(self, db, buzon):
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno"), 2: crudo(2, "Dos")}), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        uno = db.query(MailMensaje).filter_by(uid=1).one()
        bandeja.marcar_leido(db, uno)
        db.commit()
        _correr(db, falso)
        assert falso.marcados == [("INBOX", [1])]
        assert ("INBOX", 1) in falso.vistos_servidor
        db.expire_all()
        uno = db.query(MailMensaje).filter_by(uid=1).one()
        assert (uno.leido, uno.leido_pendiente) == (True, False)
        _correr(db, falso)
        assert falso.marcados == [("INBOX", [1])]  # written once

    def test_mail_marked_unread_in_pricing_is_unflagged_on_the_server_by_the_next_pass(self, db, buzon):
        """Bulk "Marcar no leído" (mail-acciones-masivas S2a): the same pending path, the other way."""
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {})})
        falso.vistos_servidor = {("INBOX", 1)}
        _correr(db, falso)
        uno = db.query(MailMensaje).one()
        assert uno.leido is True
        bandeja.marcar_no_leido(db, uno)
        db.commit()
        _correr(db, falso)
        assert (falso.desmarcados, falso.marcados) == ([("INBOX", [1])], [])
        db.expire_all()
        uno = db.query(MailMensaje).one()
        assert (uno.leido, uno.leido_pendiente) == (False, False)

    def test_a_failed_write_keeps_the_mail_read_and_is_retried(self, db, buzon):
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        uno = db.query(MailMensaje).one()
        bandeja.marcar_leido(db, uno)
        db.commit()
        falso.falla_marcar = True
        detalle = _correr(db, falso)
        db.expire_all()
        uno = db.query(MailMensaje).one()
        assert (uno.leido, uno.leido_pendiente) == (True, True)  # the server still says unseen: Pricing keeps it read
        assert detalle["errores"] == 0  # the folder was still read
        falso.falla_marcar = False
        _correr(db, falso)
        assert falso.marcados == [("INBOX", [1])]
        db.expire_all()
        assert db.query(MailMensaje).one().leido_pendiente is False

    def test_a_mail_opened_while_the_pass_reads_the_flags_is_not_marked_unread(self, db, buzon):
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {})})
        falso.vistos_servidor = {("INBOX", 1)}
        _correr(db, falso)
        assert db.query(MailMensaje).one().leido is True
        falso.vistos_servidor = set()  # marked unread in webmail
        leer_flags = falso.vistos

        def vistos(carpeta, uids):
            respuesta = leer_flags(carpeta, uids)  # the server answers "unseen"...
            bandeja.marcar_leido(db, db.query(MailMensaje).one())  # ...and the user opens it right then
            db.commit()
            return respuesta

        falso.vistos = vistos
        _correr(db, falso)
        db.expire_all()
        uno = db.query(MailMensaje).one()
        assert (uno.leido, uno.leido_pendiente) == (True, True)

    def test_opening_sent_mail_writes_nothing(self, db, buzon):
        falso = ImapFalso({"INBOX": (7, {}), "INBOX.Sent": (9, {5: crudo(5, "Re", de="ventas@example.com")})})
        _correr(db, falso)
        enviado = db.query(MailMensaje).one()
        assert enviado.leido is True
        bandeja.marcar_leido(db, enviado)
        db.commit()
        _correr(db, falso)
        assert falso.marcados == []


def test_the_seen_flags_are_read_from_a_real_uid_fetch_answer():
    datos = [
        b"1 (UID 42 FLAGS (\\Seen \\Answered))",
        b"2 (FLAGS (\\Flagged) UID 43)",
        b"3 (FLAGS (\\Seen) UID 44)",
        None,
    ]
    assert sync.uids_vistos(datos) == {42: True, 43: False, 44: True}


class TestBorradosPendientes:
    """Verify #2727 (b): a deletion logged as pending whose DB step failed after the server acted is settled by the
    next pass: gone from the server means deleted (log confirmed, row removed); still there means it never happened
    (log dropped). A pending log of the last minutes is left alone: its request may still be running."""

    def _pendiente(self, db, buzon, uid, minutos):
        from datetime import UTC, timedelta

        from app.models.mail_borrado import MailBorrado

        db.add(
            MailBorrado(
                buzon_id=buzon.id,
                buzon_direccion=buzon.direccion,
                carpeta="INBOX",
                uidvalidity=7,
                uid=uid,
                message_id=f"<m{uid}@example.org>",
                para=[],
                cc=[],
                destino="papelera:INBOX.Trash",
                estado="pendiente",
                borrado_at=datetime.now(UTC) - timedelta(minutes=minutos),
            )  # fmt: skip
        )
        db.commit()

    def test_settles_old_pending_deletions_by_what_the_server_has(self, db, buzon):
        from app.models.mail_borrado import MailBorrado

        mensajes = {1: crudo(1, "Uno"), 2: crudo(2, "Dos"), 3: crudo(3, "Tres")}
        falso = ImapFalso({"INBOX": (7, mensajes), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        self._pendiente(db, buzon, 1, minutos=30)  # moved to Trash, then the DB failed
        self._pendiente(db, buzon, 2, minutos=30)  # the server never moved it
        self._pendiente(db, buzon, 3, minutos=1)  # its request may still be running
        del mensajes[1]
        _correr(db, falso)
        db.expire_all()
        assert {b.uid: b.estado for b in db.query(MailBorrado)} == {1: "confirmado", 3: "pendiente"}
        assert sorted(m.uid for m in db.query(MailMensaje)) == [2, 3]


class TestTodasLasCarpetas:
    """handoffs/mail-todas-las-carpetas-tarea.md S1, S5: every folder of the mailbox, each with its own UIDVALIDITY."""

    def _falso(self) -> ImapFalso:
        falso = ImapFalso(
            {
                "INBOX": (7, {1: crudo(1, "Consulta")}),
                "INBOX.Sent": (9, {2: crudo(2, "Re", de="ventas@example.com")}),
                "INBOX.spam": (4, {3: crudo(3, "Oferta")}),
                "INBOX.Archive": (5, {4: crudo(4, "Viejo")}),
            }
        )
        falso.atributos = {"INBOX.Sent": ["\\Sent"], "INBOX.Archive": ["\\Archive"], "Compartidas": ["\\Noselect"]}
        return falso

    def test_every_selectable_folder_is_synced_with_its_own_uidvalidity(self, db, buzon):
        falso = self._falso()
        detalle = _correr(db, falso)
        assert [c for c, _ in falso.pedidos] == ["INBOX", "INBOX.Sent", "INBOX.Archive", "INBOX.spam"]
        assert detalle["nuevos"] == 4
        filas = {m.carpeta: (m.uidvalidity, m.uid, m.entrante) for m in db.query(MailMensaje)}
        assert filas == {
            "INBOX": (7, 1, True),
            "INBOX.Sent": (9, 2, False),
            "INBOX.spam": (4, 3, True),
            "INBOX.Archive": (5, 4, True),
        }
        estados = {e.carpeta: e for e in db.query(MailSyncEstado).filter_by(buzon_id=buzon.id)}
        assert set(estados) == {"INBOX", "INBOX.Sent", "INBOX.spam", "INBOX.Archive"}  # never the \\Noselect one
        assert (estados["INBOX.Archive"].delimitador, estados["INBOX.Archive"].atributos) == (".", ["\\Archive"])
        assert all(e.en_servidor for e in estados.values())

    def test_a_folder_gone_from_the_server_is_hidden_and_its_mail_kept(self, db, buzon):
        falso = self._falso()
        _correr(db, falso)
        del falso.carpetas["INBOX.Archive"]
        del falso.atributos["INBOX.Archive"]
        _correr(db, falso)
        db.expire_all()
        archivo = db.query(MailSyncEstado).filter_by(buzon_id=buzon.id, carpeta="INBOX.Archive").one()
        assert archivo.en_servidor is False
        assert db.query(MailMensaje).filter_by(carpeta="INBOX.Archive").count() == 1
        falso.carpetas["INBOX.Archive"] = (5, {4: crudo(4, "Viejo")})
        _correr(db, falso)
        db.expire_all()
        assert db.query(MailSyncEstado).filter_by(buzon_id=buzon.id, carpeta="INBOX.Archive").one().en_servidor

    def test_the_read_state_follows_the_server_in_every_received_folder(self, db, buzon):
        falso = self._falso()
        falso.vistos_servidor = {("INBOX.spam", 3)}
        _correr(db, falso)
        _correr(db, falso)
        assert db.query(MailMensaje).filter_by(carpeta="INBOX.spam").one().leido is True
        assert db.query(MailMensaje).filter_by(carpeta="INBOX.Archive").one().leido is False

    def test_a_renumbered_folder_starts_over_without_duplicates(self, db, buzon):
        falso = self._falso()
        _correr(db, falso)
        falso.carpetas["INBOX.spam"] = (
            40,
            {30: crudo(3, "Oferta", message_id="<m3@example.org>"), 31: crudo(31, "Otra")},
        )
        _correr(db, falso)
        spam = sorted((m.uidvalidity, m.uid, m.asunto) for m in db.query(MailMensaje).filter_by(carpeta="INBOX.spam"))
        assert spam == [(40, 30, "Oferta"), (40, 31, "Otra")]

    def test_sin_leer_and_received_stay_the_inbox_only(self, db, buzon, active_user):
        db.add(MailBuzonAsignacion(buzon_id=buzon.id, usuario_id=active_user.id))
        db.commit()
        _correr(db, self._falso())
        assert bandeja.no_leidos(db, active_user) == 1  # the INBOX one, not the spam nor the archive
        _, sin_leer = bandeja.listar(
            db, active_user, offset=0, limit=50, buzon_id=None, carpeta=None, q=None, no_leidos=True
        )
        assert [m.carpeta for m in sin_leer] == ["INBOX"]
        _, recibidos = bandeja.listar(db, active_user, offset=0, limit=50, buzon_id=None, carpeta="recibidos", q=None)
        assert [m.carpeta for m in recibidos] == ["INBOX"]


class TestVentanaDeHistorial:
    """S5: the night backfill of a folder other than INBOX and Sent reads only the last `MAIL_BACKFILL_DIAS` days."""

    def test_a_new_folder_backfills_only_inside_the_window_and_inbox_keeps_its_whole_history(
        self, db, buzon, monkeypatch
    ):
        monkeypatch.setattr(sync, "LOTE_NUEVOS", 1)
        monkeypatch.setattr(settings, "MAIL_BACKFILL_DIAS", 90)
        falso = ImapFalso(
            {
                "INBOX": (7, {u: crudo(u, f"I{u}") for u in (1, 2, 3)}),
                "INBOX.Sent": (9, {}),
                "INBOX.spam": (4, {u: crudo(u, f"S{u}") for u in (1, 2, 3, 4, 5)}),
            }
        )
        falso.desde = {"INBOX.spam": 3}  # UIDs 1 and 2 are older than 90 days
        _correr(db, falso)
        _correr(db, falso, backfill=True)
        _correr(db, falso, backfill=True)
        spam = sorted(m.uid for m in db.query(MailMensaje).filter_by(carpeta="INBOX.spam"))
        inbox = sorted(m.uid for m in db.query(MailMensaje).filter_by(carpeta="INBOX"))
        assert spam == [3, 4, 5] and inbox == [1, 2, 3]
        assert db.query(MailSyncEstado).filter_by(carpeta="INBOX.spam").one().backfill_terminado is True
        carpeta, dia = falso.ventana
        assert carpeta == "INBOX.spam" and (datetime.now(UTC).date() - dia).days == 90


class TestMovimientosTrabados:
    """GGA: a request that died between "waiting in the destination" and the server's MOVE must not strand the row."""

    creados = 0

    def _esperando(self, db, buzon, minutos):
        from datetime import timedelta

        TestMovimientosTrabados.creados += 1
        m = sync.mensaje(
            buzon.id, "INBOX.Archive", sync.UIDVALIDITY_MOVIENDO, -1000 - self.creados, crudo(1, "Uno"), False
        )  # moved towards Sent, waiting there
        db.add(m)
        db.flush()
        m.movido_desde = {"carpeta": "INBOX", "uidvalidity": 7, "uid": 1, "entrante": True}
        m.movido_at = datetime.now(UTC) - timedelta(minutes=minutos)
        db.commit()
        return m.id

    def test_a_mail_still_in_its_old_folder_goes_back_there(self, db, buzon):
        fila_id = self._esperando(db, buzon, 30)
        db.add(MailSyncEstado(buzon_id=buzon.id, carpeta="INBOX", uidvalidity=7, ultimo_uid=1))  # already read
        db.commit()
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {}), "INBOX.Archive": (5, {})})
        _correr(db, falso)
        db.expire_all()
        fila = db.get(MailMensaje, fila_id)
        assert (fila.carpeta, fila.uidvalidity, fila.uid, fila.movido_desde) == ("INBOX", 7, 1, None)
        assert fila.entrante is True  # received again, as before the move (GGA)
        assert db.query(MailMensaje).count() == 1

    def test_if_the_old_folder_stored_it_again_the_two_rows_become_one_with_pricings_state(self, db, buzon):
        fila_id = self._esperando(db, buzon, 30)
        db.query(MailMensaje).filter_by(id=fila_id).update(
            {MailMensaje.leido: True, MailMensaje.cliente_cust_id: 5, MailMensaje.vinculo_por: "manual"}
        )
        db.commit()
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {}), "INBOX.Archive": (5, {})})
        _correr(db, falso)  # INBOX's first run reads UID 1 again before the sweep
        db.expire_all()
        fila = db.query(MailMensaje).one()
        assert (fila.carpeta, fila.uidvalidity, fila.uid, fila.leido, fila.cliente_cust_id) == ("INBOX", 7, 1, True, 5)

    def test_a_recent_one_keeps_waiting(self, db, buzon):
        reciente = self._esperando(db, buzon, 1)
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {}), "INBOX.Archive": (5, {})})
        _correr(db, falso)
        db.expire_all()
        assert db.get(MailMensaje, reciente).uidvalidity == sync.UIDVALIDITY_MOVIENDO  # its request may be running

    def test_one_the_server_moved_keeps_waiting_and_after_an_hour_unclaimed_it_goes(self, db, buzon):
        movido = self._esperando(db, buzon, 30)
        falso = ImapFalso({"INBOX": (7, {}), "INBOX.Sent": (9, {}), "INBOX.Archive": (5, {})})
        _correr(db, falso)  # gone from INBOX: the destination's sync will take it over
        db.expire_all()
        assert db.get(MailMensaje, movido).uidvalidity == sync.UIDVALIDITY_MOVIENDO
        viejo = self._esperando(db, buzon, 90)
        _correr(db, falso)  # an hour and nothing took it: it goes; the sync stores the server's copy
        db.expire_all()
        assert db.get(MailMensaje, viejo) is None and db.get(MailMensaje, movido) is not None

    def test_the_message_id_takeover_prefers_the_waiting_row_over_a_copy_already_there(self, db, buzon):
        en_inbox = sync.mensaje(buzon.id, "INBOX", 7, 1, crudo(1, "Uno"), True)  # the same Message-ID, already here
        db.add(en_inbox)
        db.add(MailSyncEstado(buzon_id=buzon.id, carpeta="INBOX", uidvalidity=7, ultimo_uid=1))
        db.commit()
        movido = self._esperando(db, buzon, 1)
        db.query(MailMensaje).filter_by(id=movido).update({MailMensaje.carpeta: "INBOX"})
        db.commit()
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno"), 2: crudo(1, "Uno")}), "INBOX.Sent": (9, {})})
        _correr(db, falso)
        db.expire_all()
        fila = db.get(MailMensaje, movido)
        assert (fila.uidvalidity, fila.uid) == (7, 2) and db.query(MailMensaje).count() == 2


def test_a_folder_that_fails_does_not_stop_the_mailboxs_other_folders(db, buzon):
    """GGA: every LIST folder is read now; one that does not answer keeps its error and the rest go on."""
    falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {}), "INBOX.zz": (3, {5: crudo(5, "Z")})})
    falso.atributos = {"INBOX.Compartida": []}  # listed, but the server refuses it
    _correr(db, falso)
    assert sorted(m.carpeta for m in db.query(MailMensaje)) == ["INBOX", "INBOX.zz"]
    rota = db.query(MailSyncEstado).filter_by(buzon_id=buzon.id, carpeta="INBOX.Compartida").one()
    assert rota.ultimo_error


class TestEsperandoEnElDestino:
    """Verify #2732 (b), (c): a row waiting in its destination is never marked read meanwhile, and one the regular pass
    cannot reach (below `ultimo_uid`) is fetched by its Message-ID."""

    def _esperando(self, db, buzon, *, minutos=1, leido=False):
        from datetime import timedelta

        m = sync.mensaje(buzon.id, "INBOX", sync.UIDVALIDITY_MOVIENDO, -1, crudo(9, "Movido"), True)
        m.leido = leido
        m.movido_desde = {"carpeta": "INBOX.Archive", "uidvalidity": 5, "uid": 4, "entrante": True}
        m.movido_at = datetime.now(UTC) - timedelta(minutes=minutos)
        db.add(m)
        db.add(MailSyncEstado(buzon_id=buzon.id, carpeta="INBOX", uidvalidity=7, ultimo_uid=10))
        db.commit()
        return m.id

    def test_a_waiting_row_is_not_marked_read_across_passes_bigger_than_one_batch(self, db, buzon, monkeypatch):
        monkeypatch.setattr(sync, "LOTE_NUEVOS", 1)
        fila_id = self._esperando(db, buzon)
        nuevos = {u: crudo(u, f"N{u}") for u in (11, 12, 13)}
        falso = ImapFalso({"INBOX": (7, nuevos), "INBOX.Sent": (9, {}), "INBOX.Archive": (5, {4: crudo(9, "Movido")})})
        for _ in range(3):
            _correr(db, falso)
        db.expire_all()
        fila = db.get(MailMensaje, fila_id)
        assert (fila.uidvalidity, fila.leido) == (sync.UIDVALIDITY_MOVIENDO, False)

    def test_a_moved_mail_below_ultimo_uid_is_fetched_by_its_message_id(self, db, buzon):
        fila_id = self._esperando(db, buzon, minutos=30, leido=True)
        # Gone from Archive; in INBOX under UID 5, below the 10 already read: the regular pass never reads it.
        falso = ImapFalso({"INBOX": (7, {5: crudo(9, "Movido")}), "INBOX.Sent": (9, {}), "INBOX.Archive": (5, {})})
        _correr(db, falso)
        db.expire_all()
        fila = db.get(MailMensaje, fila_id)
        assert (fila.carpeta, fila.uidvalidity, fila.uid, fila.leido, fila.movido_desde) == ("INBOX", 7, 5, True, None)
        assert db.query(MailMensaje).count() == 1

    def test_the_trash_read_state_is_not_mirrored_and_spam_s_is(self, db, buzon):
        falso = ImapFalso(
            {
                "INBOX": (7, {}),
                "INBOX.Sent": (9, {}),
                "INBOX.Trash": (3, {1: crudo(1, "Tirado")}),
                "INBOX.spam": (4, {2: crudo(2, "Oferta")}),
            }
        )
        falso.atributos = {"INBOX.Trash": ["\\Trash"]}
        _correr(db, falso)
        falso.vistos_servidor = {("INBOX.Trash", 1), ("INBOX.spam", 2)}
        _correr(db, falso)
        db.expire_all()
        leidos = {m.carpeta: m.leido for m in db.query(MailMensaje)}
        assert leidos == {"INBOX.Trash": False, "INBOX.spam": True}
