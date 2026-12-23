"""Mail bulk actions (handoffs/mail-acciones-masivas-tarea.md S1-S5). On the mail selected in the inbox:
- mark read or unread, which goes to the server through the #2718 pending path;
- delete: MOVE to the server's Trash, or, without a Trash, \\Deleted plus a UID EXPUNGE of exactly those UIDs (never a
  plain EXPUNGE, and refused without UIDPLUS); deleting from inside Trash is permanent and needs an explicit
  confirmation;
- move to another server folder;
- link to one customer.
Who can send from a mailbox can delete and move ("si puede escribir puede borrar, pero queda un log con lo borrado");
read/unread follows the view rule. Every deleted mail is logged. Server work runs per batch; a failed batch is retried
per mail, failures are reported and their local rows kept. IMAP is a fake. Invented data."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.mail_borrado import MailBorrado
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailAdjunto, MailMensaje
from app.services.mail import acciones, vinculos
from app.services.mail.sync import UIDVALIDITY_LOCAL, UIDVALIDITY_MOVIENDO

CLAVE = "clave-inventada"
BASE = "/api/mail/acciones"


@pytest.fixture(autouse=True)
def claves(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "mail.ver")


@pytest.fixture()
def escribir(ver, rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "mail.escribir")


def _buzon(db, direccion: str) -> MailBuzon:
    b = MailBuzon(
        direccion=direccion,
        nombre=direccion.split("@")[0],
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario=direccion,
        password_cifrada=cifrador_mail().cifrar(CLAVE),
        carpeta_enviados="INBOX.Sent",
    )
    db.add(b)
    db.flush()
    return b


@pytest.fixture()
def buzon(db, active_user) -> MailBuzon:
    b = _buzon(db, "ventas@example.com")
    db.add(MailBuzonAsignacion(buzon_id=b.id, usuario_id=active_user.id))
    db.commit()
    return b


def _mail(db, buzon, uid, *, carpeta="INBOX", uidvalidity=7, leido=False, entrante=True) -> MailMensaje:
    """The row, with its id already loaded: a test reads `.id` after the action deleted the row."""
    m = MailMensaje(
        buzon_id=buzon.id,
        carpeta=carpeta,
        uidvalidity=uidvalidity,
        uid=uid,
        message_id=f"<m{uid}@example.org>",
        hilo_id=f"<m{uid}@example.org>",
        entrante=entrante,
        de="cliente@example.org",
        de_nombre="Cliente Ejemplo",
        para=[buzon.direccion],
        cc=["otro@example.org"],
        bcc=["oculto@example.org"],
        contraparte="cliente@example.org",
        asunto=f"Asunto {uid}",
        fecha=datetime(2026, 12, 14, 10, abs(uid) % 60, tzinfo=UTC),
        texto="Hola",
        leido=leido,
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    db.expunge(m)  # detached: its attributes stay readable after the row is gone
    return m


CARPETAS = [
    ("INBOX", []),
    ("INBOX.Sent", ["\\Sent"]),
    ("INBOX.Trash", ["\\Trash"]),
    ("INBOX.Archive", ["\\Archive"]),
    ("INBOX.spam", []),
]


class ServidorFalso:
    """What `acciones.ConexionAcciones` answers. `falla` = UIDs whose server action fails (a batch holding one fails)."""

    def __init__(self, carpetas=CARPETAS, uidvalidity=7, uidplus=True):
        self.lista = carpetas
        self.validez = uidvalidity
        self.uidplus = uidplus
        self.falla: set[int] = set()  # the server answers NO: nothing moved
        self.caida: set[int] = set()  # the connection drops: nobody knows whether it moved
        self.idos: set[tuple[str, int]] = set()  # (folder, uid) no longer there: a NO after a partial move
        self.movidos: list[tuple[str, list[int], str]] = []
        self.borrados: list[tuple[str, list[int]]] = []
        self.login = None
        self.copyuid = True  # UIDPLUS: the move answers each mail's new UID in the destination
        self.validez_destino = {"INBOX.Sent": 9, "INBOX.Archive": 5, "INBOX.spam": 4}  # INBOX and the rest: uidvalidity
        self.siguiente = 100

    def carpetas(self):
        return self.lista

    def mover(self, carpeta, uids, destino, uidvalidity):
        if uidvalidity != self.validez_destino.get(carpeta, self.validez):  # what the read-write SELECT answers
            raise acciones.CarpetaRenumerada()
        if self.falla & set(uids):
            raise acciones.sync.Rechazado("MOVE NO [SERVERBUG] move failed")
        if self.caida & set(uids):
            raise OSError("connection reset by peer")
        self.movidos.append((carpeta, list(uids), destino))
        if not self.copyuid:
            return None
        nuevos = list(range(self.siguiente, self.siguiente + len(uids)))
        self.siguiente += len(uids)
        return self.validez_destino.get(destino, self.validez), dict(zip(uids, nuevos))

    def borrar(self, carpeta, uids, uidvalidity):
        if uidvalidity != self.validez:
            raise acciones.CarpetaRenumerada()
        if not self.uidplus:
            raise acciones.SinUidplus()
        if self.falla & set(uids):
            raise OSError("NO expunge failed")
        self.borrados.append((carpeta, list(uids)))

    def uids(self, carpeta, desde=1, hasta=None):
        return [] if (carpeta, desde) in self.idos else [desde]

    def cerrar(self):
        pass


@pytest.fixture()
def servidor(monkeypatch) -> ServidorFalso:
    falso = ServidorFalso()

    def conectar(host, puerto, usuario, password):
        falso.login = (host, usuario, password)
        return falso

    monkeypatch.setattr(acciones, "conectar", conectar)
    return falso


@pytest.fixture()
def avisos(monkeypatch) -> list:
    hechos = []
    monkeypatch.setattr(acciones.sync, "avisar", lambda session_factory, buzones: hechos.append(sorted(buzones)))
    return hechos


def _crudo(asunto: str, message_id: str | None) -> bytes:
    cabeceras = ["From: Cliente Ejemplo <cliente@example.org>", "To: ventas@example.com", f"Subject: {asunto}"]
    cabeceras += ["Date: Mon, 14 Dec 2026 10:00:00 -0300", "Content-Type: text/plain; charset=utf-8"]
    if message_id:
        cabeceras.append(f"Message-ID: {message_id}")
    return ("\r\n".join(cabeceras) + "\r\n\r\nHola\r\n").encode()


def _sincronizar_inbox(db, inbox: dict) -> None:
    """One real `mail.sync` pass over a fake server whose INBOX (UIDVALIDITY 7) holds `inbox` ({uid: raw})."""
    from contextlib import nullcontext

    class Imap:
        def uidvalidity(self, carpeta):
            return 7

        def uids(self, carpeta, desde=1, hasta=None):
            return sorted(
                u for u in (inbox if carpeta == "INBOX" else {}) if u >= desde and (hasta is None or u <= hasta)
            )

        def traer(self, carpeta, uids):
            return [(u, inbox[u]) for u in uids if carpeta == "INBOX"]

        def carpeta_enviados(self):
            return "INBOX.Sent"

        def listar(self):
            return [("INBOX", ".", []), ("INBOX.Sent", ".", ["\\Sent"])]

        def vistos(self, carpeta, uids):
            return {}

        def marcar_vistos(self, carpeta, uids):
            pass

        def desmarcar_vistos(self, carpeta, uids):
            pass

        def cerrar(self):
            pass

    acciones.sync.sincronizar(lambda: nullcontext(db), conectar=lambda *a: Imap())


def _sesion(db):
    from contextlib import nullcontext

    return nullcontext(db)


def _post(client, auth_headers, accion, cuerpo):
    return client.post(f"{BASE}/{accion}", json=cuerpo, headers=auth_headers)


class TestLeido:
    def test_marks_read_and_unread_pending_for_the_server(self, client, db, auth_headers, ver, buzon, avisos):
        uno, dos = _mail(db, buzon, 1), _mail(db, buzon, 2, leido=True)
        r = _post(client, auth_headers, "leido", {"ids": [uno.id, dos.id], "leido": True})
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": [uno.id, dos.id], "fallidos": []}
        db.expire_all()
        assert (db.get(MailMensaje, uno.id).leido, db.get(MailMensaje, uno.id).leido_pendiente) == (True, True)
        r = _post(client, auth_headers, "leido", {"ids": [uno.id, dos.id], "leido": False})
        db.expire_all()
        assert all(
            not db.get(MailMensaje, i).leido and db.get(MailMensaje, i).leido_pendiente for i in (uno.id, dos.id)
        )
        assert avisos and avisos[-1] == [buzon.id]

    def test_needs_only_mail_ver_and_never_touches_mail_of_another_mailbox(
        self, client, db, auth_headers, ver, buzon, avisos
    ):
        ajeno = _mail(db, _buzon(db, "gerencia@example.com"), 9)
        r = _post(client, auth_headers, "leido", {"ids": [ajeno.id], "leido": True})
        assert r.status_code == 200
        assert r.json()["ok"] == [] and r.json()["fallidos"] == [{"id": ajeno.id, "error": "Mail no encontrado"}]
        db.expire_all()
        assert db.get(MailMensaje, ajeno.id).leido is False

    def test_sent_mail_stays_read(self, client, db, auth_headers, ver, buzon, avisos):
        enviado = _mail(db, buzon, 5, carpeta="INBOX.Sent", entrante=False, leido=True)
        _post(client, auth_headers, "leido", {"ids": [enviado.id], "leido": False})
        db.expire_all()
        assert (db.get(MailMensaje, enviado.id).leido, db.get(MailMensaje, enviado.id).leido_pendiente) == (True, False)


class TestBorrar:
    def test_moves_to_the_trash_and_logs_every_deleted_mail(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, active_user
    ):
        uno, dos = _mail(db, buzon, 1), _mail(db, buzon, 2)
        db.add(MailAdjunto(mensaje_id=uno.id, indice=0, nombre="a.pdf", tipo="application/pdf", tamano=3))
        db.commit()
        ids = [uno.id, dos.id]
        r = _post(client, auth_headers, "borrar", {"ids": ids})
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": ids, "fallidos": []}
        assert servidor.movidos == [("INBOX", [1, 2], "INBOX.Trash")]
        assert servidor.borrados == []  # Trash is never purged
        assert db.query(MailMensaje).count() == 0 and db.query(MailAdjunto).count() == 0
        logs = {b.uid: b for b in db.query(MailBorrado)}
        assert set(logs) == {1, 2}
        log = logs[1]
        assert (log.usuario_id, log.buzon_id, log.buzon_direccion, log.carpeta, log.destino) == (
            active_user.id,
            buzon.id,
            "ventas@example.com",
            "INBOX",
            "papelera:INBOX.Trash",
        )
        assert (log.message_id, log.de, log.para, log.cc, log.bcc, log.asunto) == (
            "<m1@example.org>",
            "cliente@example.org",
            ["ventas@example.com"],
            ["otro@example.org"],
            ["oculto@example.org"],
            "Asunto 1",
        )
        assert log.fecha.replace(tzinfo=None) == datetime(2026, 12, 14, 10, 1) and log.borrado_at is not None
        assert avisos == [[buzon.id]]

    def test_without_mail_escribir_it_is_403_and_nothing_moves(self, client, db, auth_headers, ver, buzon, servidor):
        uno = _mail(db, buzon, 1)
        assert _post(client, auth_headers, "borrar", {"ids": [uno.id]}).status_code == 403
        assert servidor.movidos == [] and db.query(MailMensaje).count() == 1

    def test_a_failure_is_reported_per_mail_and_keeps_its_local_row(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        filas = [_mail(db, buzon, u) for u in (1, 2, 3)]
        servidor.falla = {2}
        r = _post(client, auth_headers, "borrar", {"ids": [f.id for f in filas]})
        cuerpo = r.json()
        assert cuerpo["ok"] == [filas[0].id, filas[2].id]
        assert [f["id"] for f in cuerpo["fallidos"]] == [filas[1].id]
        assert CLAVE not in r.text
        # The batch failed, then each mail was tried alone.
        assert servidor.movidos == [("INBOX", [1], "INBOX.Trash"), ("INBOX", [3], "INBOX.Trash")]
        assert [m.uid for m in db.query(MailMensaje)] == [2]
        assert sorted(b.uid for b in db.query(MailBorrado)) == [1, 3]

    def test_a_batch_copied_but_not_removed_is_not_retried_mail_by_mail(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        """A server without MOVE copied the batch and then failed: retrying each mail would copy it again."""
        llamadas = []

        def mover(carpeta, uids, destino, uidvalidity):
            llamadas.append(list(uids))
            raise acciones.CopiadoSinQuitar(destino)

        monkeypatch.setattr(servidor, "mover", mover)
        filas = [_mail(db, buzon, u) for u in (1, 2)]
        r = _post(client, auth_headers, "borrar", {"ids": [f.id for f in filas]})
        assert llamadas == [[1, 2]]
        assert r.json()["ok"] == [] and len(r.json()["fallidos"]) == 2
        assert "INBOX.Trash" in r.json()["fallidos"][0]["error"]
        assert db.query(MailMensaje).count() == 2 and db.query(MailBorrado).count() == 0

    def test_the_log_is_written_before_the_server_moves_and_survives_a_db_failure_after(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        claves_vigentes = settings.MAIL_CREDENTIALS_KEYS
        """Verify #2727 (b): the log row exists, pending, before the server acts; if the DB fails after the move, it
        stays pending (the next sync pass reconciles it) instead of being lost."""
        uno = _mail(db, buzon, 1)
        visto_antes = []

        def mover(carpeta, uids, destino, uidvalidity):
            visto_antes.extend((b.uid, b.estado) for b in db.query(MailBorrado))
            servidor.movidos.append((carpeta, list(uids), destino))

        def falla(*args, **kwargs):
            raise RuntimeError("database went away")

        monkeypatch.setattr(servidor, "mover", mover)
        monkeypatch.setattr(acciones, "_quitar", falla)
        r = _post(client, auth_headers, "borrar", {"ids": [uno.id]})
        assert visto_antes == [(1, "pendiente")]
        assert r.json()["ok"] == [] and "próximo repaso" in r.json()["fallidos"][0]["error"]
        db.expire_all()
        assert [(b.uid, b.estado) for b in db.query(MailBorrado)] == [(1, "pendiente")]
        assert db.query(MailMensaje).count() == 1  # the local row is still there: nothing lost

        # The next sync pass, once the request is surely over, finds uid 1 gone from INBOX and settles both.
        monkeypatch.undo()
        monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", claves_vigentes)
        db.query(MailBorrado).update({MailBorrado.borrado_at: datetime(2026, 12, 1, tzinfo=UTC)})
        db.commit()
        _sincronizar_inbox(db, {})
        db.expire_all()
        assert [(b.uid, b.estado) for b in db.query(MailBorrado)] == [(1, "confirmado")]
        assert db.query(MailMensaje).count() == 0

    def test_the_db_session_is_released_while_the_server_answers(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        """GGA #2727: reading the pending log's ids after the commit must not reopen a transaction that holds a pool
        connection while IMAP answers."""
        uno = _mail(db, buzon, 1)
        abierta = []

        def mover(carpeta, uids, destino, uidvalidity):
            abierta.append(db.in_transaction())
            servidor.movidos.append((carpeta, list(uids), destino))

        monkeypatch.setattr(servidor, "mover", mover)
        r = _post(client, auth_headers, "borrar", {"ids": [uno.id]})
        assert r.json()["ok"] == [uno.id]
        assert abierta == [False]

    def test_a_confirmed_delete_leaves_the_log_confirmed(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        uno = _mail(db, buzon, 1)
        _post(client, auth_headers, "borrar", {"ids": [uno.id]})
        assert [b.estado for b in db.query(MailBorrado)] == ["confirmado"]

    def test_big_selections_go_in_batches(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        monkeypatch.setattr(acciones, "LOTE", 2)
        filas = [_mail(db, buzon, u) for u in (1, 2, 3)]
        _post(client, auth_headers, "borrar", {"ids": [f.id for f in filas]})
        assert servidor.movidos == [("INBOX", [1, 2], "INBOX.Trash"), ("INBOX", [3], "INBOX.Trash")]

    def test_without_a_trash_it_expunges_exactly_those_uids_only_once_confirmed_for_good(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        """GGA #2727: with no Trash the delete is irreversible, so it takes the same second confirmation."""
        servidor.lista = [("INBOX", []), ("INBOX.Sent", ["\\Sent"])]
        uno = _mail(db, buzon, 1)
        r = _post(client, auth_headers, "borrar", {"ids": [uno.id]})
        assert r.json()["ok"] == []
        (fallido,) = r.json()["fallidos"]
        assert "no tiene Papelera" in fallido["error"] and "para siempre" in fallido["error"]
        assert servidor.borrados == [] and db.query(MailBorrado).count() == 0
        r = _post(client, auth_headers, "borrar", {"ids": [uno.id], "para_siempre": True})
        assert r.json()["ok"] == [uno.id]
        assert servidor.borrados == [("INBOX", [1])] and servidor.movidos == []
        assert db.query(MailBorrado).one().destino == "expunge"

    def test_without_uidplus_nothing_is_deleted_and_it_says_why(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        servidor.lista = [("INBOX", [])]
        servidor.uidplus = False
        uno = _mail(db, buzon, 1)
        r = _post(client, auth_headers, "borrar", {"ids": [uno.id], "para_siempre": True})
        assert r.json()["ok"] == []
        (fallido,) = r.json()["fallidos"]
        assert "UIDPLUS" in fallido["error"]
        assert db.query(MailMensaje).count() == 1 and db.query(MailBorrado).count() == 0

    def test_deleting_from_the_trash_is_forever_and_needs_confirmation(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        en_papelera = _mail(db, buzon, 4, carpeta="INBOX.Trash")
        r = _post(client, auth_headers, "borrar", {"ids": [en_papelera.id]})
        assert r.json()["ok"] == []
        assert "para siempre" in r.json()["fallidos"][0]["error"]
        assert servidor.borrados == [] and servidor.movidos == []
        r = _post(client, auth_headers, "borrar", {"ids": [en_papelera.id], "para_siempre": True})
        assert r.json()["ok"] == [en_papelera.id]
        assert servidor.borrados == [("INBOX.Trash", [4])]
        assert db.query(MailBorrado).one().destino == "expunge"

    def test_a_copy_not_numbered_by_the_server_yet_or_a_renumbered_folder_is_refused(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        local = _mail(db, buzon, -3, carpeta="INBOX.Sent", uidvalidity=UIDVALIDITY_LOCAL, entrante=False)
        vieja = _mail(db, buzon, 8, uidvalidity=6)
        r = _post(client, auth_headers, "borrar", {"ids": [local.id, vieja.id]})
        assert r.json()["ok"] == [] and len(r.json()["fallidos"]) == 2
        assert "renumer" in r.json()["fallidos"][1]["error"] or "cambió" in r.json()["fallidos"][1]["error"]
        assert servidor.movidos == [] and db.query(MailMensaje).count() == 2
        assert db.query(MailBorrado).count() == 0  # a pending log row of a mail not deleted is dropped

    def test_a_mailbox_that_is_not_mine_is_never_touched(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        ajeno = _mail(db, _buzon(db, "gerencia@example.com"), 9)
        r = _post(client, auth_headers, "borrar", {"ids": [ajeno.id]})
        assert r.json()["fallidos"] == [{"id": ajeno.id, "error": "Mail no encontrado"}]
        assert servidor.login is None and db.query(MailMensaje).count() == 1


class TestMover:
    def test_a_whole_conversation_leaves_our_sent_mail_in_enviados(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        """mail-conversaciones: out of Enviados it would become received mail and break the CRM's "sin responder"."""
        recibido, enviado = _mail(db, buzon, 1), _mail(db, buzon, 2, carpeta="INBOX.Sent", entrante=False)
        pedido = {"ids": [recibido.id, enviado.id], "carpeta": "INBOX.Archive", "dejar_enviados": True}
        r = _post(client, auth_headers, "mover", pedido)
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": [recibido.id], "fallidos": []}
        assert servidor.movidos == [("INBOX", [1], "INBOX.Archive")]
        db.expire_all()
        assert (enviado.carpeta, enviado.entrante) == ("INBOX.Sent", False)
        # Sent mail of a mailbox that is not theirs: not found, as with everything else.
        ajeno = _mail(db, _buzon(db, "gerencia@example.com"), 9, carpeta="INBOX.Sent", entrante=False)
        r = _post(client, auth_headers, "mover", {**pedido, "ids": [ajeno.id]})
        assert r.json()["fallidos"] == [{"id": ajeno.id, "error": "Mail no encontrado"}]

    def test_moves_to_a_server_folder_and_the_row_follows_it_under_its_new_uid(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        """mail-todas-las-carpetas S3: Pricing shows every folder, so the row moves with the mail (UIDPLUS COPYUID)."""
        uno = _mail(db, buzon, 1)
        r = _post(client, auth_headers, "mover", {"ids": [uno.id], "carpeta": "INBOX.Archive"})
        assert r.json() == {"ok": [uno.id], "fallidos": []}
        assert servidor.movidos == [("INBOX", [1], "INBOX.Archive")]
        fila = db.query(MailMensaje).one()
        assert (fila.id, fila.carpeta, fila.uidvalidity, fila.uid) == (uno.id, "INBOX.Archive", 5, 100)
        assert fila.movido_desde is None
        assert db.query(MailBorrado).count() == 0

    def test_a_move_back_to_inbox_keeps_the_read_state_and_the_next_sync_stores_nothing_twice(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        spam = _mail(db, buzon, 3, carpeta="INBOX.spam", uidvalidity=4, leido=True)
        db.query(MailMensaje).filter_by(id=spam.id).update({MailMensaje.leido_pendiente: True})
        db.commit()
        r = _post(client, auth_headers, "mover", {"ids": [spam.id], "carpeta": "INBOX"})
        assert r.json()["ok"] == [spam.id]
        _sincronizar_inbox(db, {100: _crudo("Asunto 3", "<m3@example.org>")})
        db.expire_all()
        fila = db.query(MailMensaje).one()
        assert (fila.carpeta, fila.uidvalidity, fila.uid, fila.leido) == ("INBOX", 7, 100, True)

    def test_without_copyuid_the_destination_sync_takes_it_over_by_message_id(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        servidor.copyuid = False
        archivado = _mail(db, buzon, 4, carpeta="INBOX.Archive", uidvalidity=5, leido=True)
        r = _post(client, auth_headers, "mover", {"ids": [archivado.id], "carpeta": "INBOX"})
        assert r.json()["ok"] == [archivado.id]
        esperando = db.query(MailMensaje).one()
        assert (esperando.carpeta, esperando.uidvalidity) == ("INBOX", UIDVALIDITY_MOVIENDO)  # waits for its new UID
        _sincronizar_inbox(db, {57: _crudo("Asunto 4", "<m4@example.org>")})
        db.expire_all()
        fila = db.query(MailMensaje).one()
        assert (fila.id, fila.uidvalidity, fila.uid, fila.leido) == (archivado.id, 7, 57, True)

    def test_without_copyuid_nor_message_id_the_takeover_goes_by_the_header_hash(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        from app.services.mail import sync

        servidor.copyuid = False
        crudo = _crudo("Sin id", None)
        fila = sync.mensaje(buzon.id, "INBOX.Archive", 5, 4, crudo, True)
        fila.leido = True
        db.add(fila)
        db.commit()
        r = _post(client, auth_headers, "mover", {"ids": [fila.id], "carpeta": "INBOX"})
        assert r.json()["ok"] == [fila.id]
        _sincronizar_inbox(db, {58: crudo, 59: _crudo("Otro sin id", None)})
        db.expire_all()
        filas = sorted((m.asunto, m.uidvalidity, m.uid, m.leido) for m in db.query(MailMensaje))
        assert filas == [("Otro sin id", 7, 59, False), ("Sin id", 7, 58, True)]

    def test_when_the_destination_sync_stored_it_first_the_rows_merge_keeping_pricings_state(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        archivado = _mail(db, buzon, 4, carpeta="INBOX.Archive", uidvalidity=5, leido=True)
        db.query(MailMensaje).filter_by(id=archivado.id).update(
            {MailMensaje.cliente_cust_id: 5, MailMensaje.vinculo_por: "manual"}
        )
        ya_leido = _mail(db, buzon, 100)  # the destination's sync read the moved mail before the move was registered
        db.query(MailMensaje).filter_by(id=ya_leido.id).update({MailMensaje.message_id: "<m4@example.org>"})
        db.commit()
        r = _post(client, auth_headers, "mover", {"ids": [archivado.id], "carpeta": "INBOX"})
        assert r.json()["ok"] == [archivado.id]
        db.expire_all()
        fila = db.query(MailMensaje).one()
        assert (fila.carpeta, fila.uidvalidity, fila.uid) == ("INBOX", 7, 100)
        assert (fila.leido, fila.cliente_cust_id, fila.vinculo_por) == (True, 5, "manual")

    def test_a_received_mail_moved_to_sent_is_sent_mail_there(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        uno = _mail(db, buzon, 1)
        assert _post(client, auth_headers, "mover", {"ids": [uno.id], "carpeta": "INBOX.Sent"}).json()["ok"] == [uno.id]
        fila = db.query(MailMensaje).one()
        assert (fila.carpeta, fila.entrante) == ("INBOX.Sent", False)

    def test_a_move_pricing_could_not_register_is_finished_by_the_destinations_next_sync(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        """The row waits in the destination BEFORE the server moves (like #2727's pending log): a DB failure after the
        move leaves it there, and the destination's next pass takes it over (GGA #2727's concern, now settled)."""
        archivado = _mail(db, buzon, 4, carpeta="INBOX.Archive", uidvalidity=5, leido=True)
        visto_antes = []

        def mover(carpeta, uids, destino, uidvalidity):
            visto_antes.extend((m.carpeta, m.uidvalidity) for m in db.query(MailMensaje))
            servidor.movidos.append((carpeta, list(uids), destino))
            return None

        def falla(*args, **kwargs):
            raise RuntimeError("database went away")

        monkeypatch.setattr(servidor, "mover", mover)
        monkeypatch.setattr(acciones, "_reubicar", falla)
        r = _post(client, auth_headers, "mover", {"ids": [archivado.id], "carpeta": "INBOX"})
        (fallido,) = r.json()["fallidos"]
        assert "próximo repaso" in fallido["error"]
        assert visto_antes == [("INBOX", UIDVALIDITY_MOVIENDO)]
        assert db.query(MailMensaje).one().movido_desde["carpeta"] == "INBOX.Archive"  # where a sweep sends it back
        _sincronizar_inbox(db, {57: _crudo("Asunto 4", "<m4@example.org>")})
        db.expire_all()
        fila = db.query(MailMensaje).one()
        assert (fila.id, fila.carpeta, fila.uidvalidity, fila.uid, fila.leido) == (archivado.id, "INBOX", 7, 57, True)

    def test_a_refused_move_never_reverts_a_row_taken_over_meanwhile(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        """Verify #2732 (b): the revert is a compare-and-set on the waiting row this move owns."""
        archivado = _mail(db, buzon, 4, carpeta="INBOX.Archive", uidvalidity=5)

        def mover(carpeta, uids, destino, uidvalidity):
            # Meanwhile the destination's sync took the row over (another request's move of the same mail, say).
            db.query(MailMensaje).filter_by(id=archivado.id).update(
                {MailMensaje.carpeta: "INBOX", MailMensaje.uidvalidity: 7, MailMensaje.uid: 57}
            )
            db.commit()
            raise acciones.sync.Rechazado("MOVE NO")

        monkeypatch.setattr(servidor, "mover", mover)
        r = _post(client, auth_headers, "mover", {"ids": [archivado.id], "carpeta": "INBOX"})
        assert r.json()["ok"] == []
        db.expire_all()
        fila = db.query(MailMensaje).one()
        assert (fila.carpeta, fila.uidvalidity, fila.uid) == ("INBOX", 7, 57)  # never reset to UID 4 of Archive

    def test_a_move_cut_by_the_connection_is_never_reverted_and_waits_for_the_sweep(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        """Verify #2732 (b): the server may have moved it; going back could point at a UID that no longer exists."""
        uno = _mail(db, buzon, 1)
        servidor.caida = {1}
        r = _post(client, auth_headers, "mover", {"ids": [uno.id], "carpeta": "INBOX.Archive"})
        assert r.json()["ok"] == [] and "próximo repaso" in r.json()["fallidos"][0]["error"]
        fila = db.query(MailMensaje).one()
        assert (fila.carpeta, fila.uidvalidity) == ("INBOX.Archive", UIDVALIDITY_MOVIENDO)
        assert fila.movido_desde["uid"] == 1

    def test_a_copy_the_server_could_not_remove_says_so_and_points_to_the_webmail(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        """GGA: not a dropped connection; the original is still in its folder, flagged \\Deleted: the user must look."""
        uno = _mail(db, buzon, 1)

        def mover(carpeta, uids, destino, uidvalidity):
            raise acciones.CopiadoSinQuitar(destino)

        monkeypatch.setattr(servidor, "mover", mover)
        r = _post(client, auth_headers, "mover", {"ids": [uno.id], "carpeta": "INBOX.Archive"})
        (fallido,) = r.json()["fallidos"]
        assert "INBOX.Archive" in fallido["error"] and "Se cortó" not in fallido["error"]

    def test_the_claim_is_refreshed_before_each_server_call_so_the_sweep_leaves_an_in_flight_move_alone(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        """Verify #2732 (d): a slow request (a batch retried mail by mail) keeps its claim; the sweep only takes moves
        whose request is over."""
        from datetime import timedelta

        from app.services.mail import sync

        uno, dos = _mail(db, buzon, 1), _mail(db, buzon, 2)
        servidor.falla = {1}  # the batch fails, then each mail is retried
        intactas = []

        class Origen:  # what the sweep asks the server: both UIDs are still in INBOX
            def uidvalidity(self, carpeta):
                return 7

            def uids(self, carpeta, desde=1, hasta=None):
                return [1, 2]

            def buscar_message_id(self, carpeta, message_id):
                return []

        original = servidor.mover

        def mover(carpeta, uids, destino, uidvalidity):
            if uids == [1]:  # a slow retry: an hour goes by
                hace_una_hora = datetime.now(UTC) - timedelta(hours=1)
                db.query(MailMensaje).update({MailMensaje.movido_at: hace_una_hora})
                db.commit()
            if uids == [2]:  # its own claim was just refreshed: the sweep must leave it alone
                sync._movimientos_trabados(lambda: _sesion(db), Origen(), buzon.id)
                db.expire_all()
                intactas.append(db.get(MailMensaje, dos.id).uidvalidity)
            return original(carpeta, uids, destino, uidvalidity)

        monkeypatch.setattr(servidor, "mover", mover)
        r = _post(client, auth_headers, "mover", {"ids": [uno.id, dos.id], "carpeta": "INBOX.Archive"})
        assert r.json()["ok"] == [dos.id]
        assert intactas == [UIDVALIDITY_MOVIENDO]
        db.expire_all()
        assert (db.get(MailMensaje, dos.id).carpeta, db.get(MailMensaje, dos.id).uid) == ("INBOX.Archive", 100)

    def test_a_no_after_a_partial_move_reverts_only_what_is_still_in_the_old_folder(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, monkeypatch
    ):
        """Re-verify #2732 (1): a NO for a batch the server partly moved; a UID gone from the old folder is never
        reverted to, its row waits for the sweep."""
        uno, dos = _mail(db, buzon, 1), _mail(db, buzon, 2)

        def mover(carpeta, uids, destino, uidvalidity):
            servidor.idos.add(("INBOX", 2))  # UID 2 got moved before the server said NO
            raise acciones.sync.Rechazado("MOVE NO")

        monkeypatch.setattr(servidor, "mover", mover)
        r = _post(client, auth_headers, "mover", {"ids": [uno.id, dos.id], "carpeta": "INBOX.Archive"})
        assert r.json()["ok"] == []
        db.expire_all()
        assert (db.get(MailMensaje, uno.id).carpeta, db.get(MailMensaje, uno.id).uid) == ("INBOX", 1)
        esperando = db.get(MailMensaje, dos.id)
        assert (esperando.carpeta, esperando.uidvalidity) == ("INBOX.Archive", UIDVALIDITY_MOVIENDO)

    def test_a_row_nothing_can_match_goes_at_once_so_the_mail_never_shows_twice(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        """Re-verify #2732 (2): no COPYUID, no Message-ID and no huella (mail stored before the huella existed): the
        destination's sync can never take it over and would store the server's copy as a second row, so the row goes
        now and that copy is the one Pricing shows."""
        servidor.copyuid = False
        viejo = _mail(db, buzon, 4, carpeta="INBOX.Archive", uidvalidity=5)
        db.query(MailMensaje).filter_by(id=viejo.id).update({MailMensaje.message_id: None, MailMensaje.huella: None})
        db.commit()
        r = _post(client, auth_headers, "mover", {"ids": [viejo.id], "carpeta": "INBOX"})
        assert r.json()["ok"] == [viejo.id]
        assert db.query(MailMensaje).count() == 0
        _sincronizar_inbox(db, {57: _crudo("Asunto 4", None)})
        assert [(m.carpeta, m.uid) for m in db.query(MailMensaje)] == [("INBOX", 57)]

    def test_a_mail_the_server_does_not_move_goes_back_to_its_folder(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        uno = _mail(db, buzon, 1)
        servidor.falla = {1}
        r = _post(client, auth_headers, "mover", {"ids": [uno.id], "carpeta": "INBOX.Archive"})
        assert r.json()["ok"] == [] and "move failed" in r.json()["fallidos"][0]["error"]
        db.expire_all()
        fila = db.query(MailMensaje).one()
        assert (fila.carpeta, fila.uidvalidity, fila.uid, fila.entrante) == ("INBOX", 7, 1, True)

    def test_a_folder_the_server_does_not_have_is_refused(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos
    ):
        uno = _mail(db, buzon, 1)
        r = _post(client, auth_headers, "mover", {"ids": [uno.id], "carpeta": "Inventada"})
        assert r.json()["ok"] == [] and "Inventada" in r.json()["fallidos"][0]["error"]
        assert servidor.movidos == []

    def test_without_mail_escribir_it_is_403(self, client, db, auth_headers, ver, buzon, servidor):
        uno = _mail(db, buzon, 1)
        assert _post(client, auth_headers, "mover", {"ids": [uno.id], "carpeta": "INBOX.spam"}).status_code == 403

    @pytest.mark.parametrize(
        "origen, carpeta, error",
        [
            ("INBOX", "INBOX.Trash", "usá Borrar"),  # Delete is the way to the Trash: it keeps the log
            ("INBOX", "INBOX", "Ya está en INBOX"),
            ("INBOX.Trash", "INBOX", "Papelera"),  # the Trash is read-only but for the #2727 delete
        ],
    )
    def test_the_trash_and_the_mails_own_folder_are_not_destinations_and_the_trash_is_read_only(
        self, client, db, auth_headers, escribir, buzon, servidor, avisos, origen, carpeta, error
    ):
        uno = _mail(db, buzon, 1, carpeta=origen)
        r = _post(client, auth_headers, "mover", {"ids": [uno.id], "carpeta": carpeta})
        assert r.json()["ok"] == [] and error in r.json()["fallidos"][0]["error"]
        assert servidor.movidos == [] and db.query(MailMensaje).count() == 1 and db.query(MailBorrado).count() == 0

    def test_the_folders_of_a_mailbox_to_choose_from(self, client, auth_headers, escribir, buzon, servidor):
        r = client.get(f"/api/mail/buzones/{buzon.id}/carpetas", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json() == [
            {"nombre": "INBOX", "papelera": False, "destino": True},
            {"nombre": "INBOX.Sent", "papelera": False, "destino": True},
            {"nombre": "INBOX.Trash", "papelera": True, "destino": False},
            {"nombre": "INBOX.Archive", "papelera": False, "destino": True},
            {"nombre": "INBOX.spam", "papelera": False, "destino": True},
        ]


class TestVincular:
    def test_links_every_selected_mail_to_one_customer(
        self, client, db, auth_headers, ver, buzon, rol_ventas, grant_permiso, monkeypatch, avisos
    ):
        grant_permiso(rol_ventas, "clientes.editar_contacto")
        hechos = []

        def vincular(db_, m, cust_id, usuario_id):
            if m.uid == 2:
                raise vinculos.VinculoError("El mail no tiene una dirección para vincular")
            hechos.append((m.uid, cust_id))

        monkeypatch.setattr(acciones.vinculos, "vincular_a_cliente", vincular)
        uno, dos = _mail(db, buzon, 1), _mail(db, buzon, 2)
        r = _post(client, auth_headers, "vincular", {"ids": [uno.id, dos.id], "cliente_cust_id": 100})
        assert r.json() == {
            "ok": [uno.id],
            "fallidos": [{"id": dos.id, "error": "El mail no tiene una dirección para vincular"}],
        }
        assert hechos == [(1, 100)]

    def test_the_addresses_a_conversation_would_link_suggesting_only_outside_senders(
        self, client, db, auth_headers, ver, buzon, rol_ventas, grant_permiso
    ):
        """Review A1: a conversation brings mail the user has not seen. Suggested: who wrote from outside, unlinked."""
        grant_permiso(rol_ventas, "clientes.editar_contacto")
        _buzon(db, "compras@example.com")
        casos = [
            ("ana@cliente.example", True, None),  # wrote: suggested
            ("ana@cliente.example", True, None),
            ("transporte@otro.example", False, None),  # we wrote to them, they never did
            ("compras@example.com", True, None),  # another mailbox of ours
            ("bruno@example.com", True, None),  # a colleague
            ("ya@cliente.example", True, 77),  # already somebody's
            (None, True, None),
        ]
        ids = []
        for uid, (contraparte, entrante, cliente) in enumerate(casos, start=1):
            m = _mail(db, buzon, uid, entrante=entrante)
            ids.append(m.id)
            m.contraparte, m.cliente_cust_id = contraparte, cliente
            db.add(m)
        ajeno = _mail(db, _buzon(db, "gerencia@example.com"), 9)
        id_ajeno = ajeno.id
        ajeno.contraparte = "secreto@otro.example"
        db.add(ajeno)
        db.commit()
        r = _post(client, auth_headers, "direcciones", {"ids": [*ids, id_ajeno]})
        assert r.status_code == 200, r.text
        assert [(d["direccion"], d["mails"], d["propia"], d["sugerida"]) for d in r.json()] == [
            ("ana@cliente.example", 2, False, True),
            ("transporte@otro.example", 1, False, False),
            ("compras@example.com", 1, True, False),
            ("bruno@example.com", 1, False, False),
            ("ya@cliente.example", 1, False, False),
        ]
        assert r.json()[4]["vinculo"]["id"] == 77

    def test_links_only_the_addresses_ticked_and_never_a_mailbox_of_ours(
        self, client, db, auth_headers, ver, buzon, rol_ventas, grant_permiso, monkeypatch, avisos
    ):
        grant_permiso(rol_ventas, "clientes.editar_contacto")
        hechos = []
        monkeypatch.setattr(
            acciones.vinculos, "vincular_a_cliente", lambda db_, m, cust, u: hechos.append(m.contraparte)
        )
        _buzon(db, "compras@example.com")
        ids = []
        for uid, contraparte in enumerate(["ana@cliente.example", "transporte@otro.example", "compras@example.com"], 1):
            m = _mail(db, buzon, uid)
            ids.append(m.id)
            m.contraparte = contraparte
            db.add(m)
        db.commit()
        pedido = {"ids": ids, "cliente_cust_id": 100, "direcciones": ["ana@cliente.example", "compras@example.com"]}
        r = _post(client, auth_headers, "vincular", pedido)
        assert r.json() == {"ok": [ids[0]], "fallidos": []}
        assert hechos == ["ana@cliente.example"]
        assert _post(client, auth_headers, "vincular", {**pedido, "direcciones": []}).status_code == 422

    def test_the_addresses_need_the_contact_permission(self, client, db, auth_headers, ver, buzon):
        uno = _mail(db, buzon, 1)
        assert _post(client, auth_headers, "direcciones", {"ids": [uno.id]}).status_code == 403

    def test_needs_the_contact_permission(self, client, db, auth_headers, ver, buzon):
        uno = _mail(db, buzon, 1)
        assert _post(client, auth_headers, "vincular", {"ids": [uno.id], "cliente_cust_id": 100}).status_code == 403


class TestSeleccion:
    def test_selects_every_mail_of_the_filter_only_in_my_mailboxes(self, client, db, auth_headers, ver, buzon):
        uno, dos = _mail(db, buzon, 1), _mail(db, buzon, 2, leido=True)
        _mail(db, _buzon(db, "gerencia@example.com"), 9)
        r = client.get("/api/mail/seleccion", params={"no_leidos": "true"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"ids": [uno.id], "total": 1}
        r = client.get("/api/mail/seleccion", headers=auth_headers)
        assert r.json() == {"ids": [dos.id, uno.id], "total": 2}  # newest first, like the list

    def test_a_body_of_more_than_the_cap_is_refused(self, client, auth_headers, ver, buzon):
        ids = list(range(1, acciones.MAX_SELECCION + 2))
        assert _post(client, auth_headers, "leido", {"ids": ids, "leido": True}).status_code == 422


def test_the_trash_is_found_by_its_flag_or_a_usual_name():
    assert acciones.papelera([("INBOX", []), ("Basura", ["\\HasNoChildren", "\\Trash"])]) == "Basura"
    assert acciones.papelera([("INBOX", []), ("INBOX.Papelera", [])]) == "INBOX.Papelera"
    assert acciones.papelera([("INBOX", []), ("INBOX.Sent", ["\\Sent"])]) is None
