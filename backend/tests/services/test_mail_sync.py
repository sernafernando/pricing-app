"""Mail E2 (handoffs/mail-imap-plan.md §2): the sync reads INBOX and the Sent folder of every active mailbox, newest
mail first, never twice; a UIDVALIDITY change starts the folder over without duplicating what was already stored.
The IMAP side is a fake connection; the parsing goes through imap-tools on a raw message. Invented data."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailAdjunto, MailMensaje, MailSyncEstado
from app.services.mail import sync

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
