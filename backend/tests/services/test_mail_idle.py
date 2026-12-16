"""Mail IDLE (owner 16/12: "Tarda en actualizar la bandeja, yo necesitaba un mail de código de verificación y no me lo
mostraba"): each active mailbox keeps one IMAP IDLE on its INBOX; new mail (EXISTS) triggers an INBOX-only pass at
once, so a verification code shows in seconds instead of up to two minutes. IDLE is re-issued every 25 minutes
(RFC 2177) and reconnected with backoff. If the server has no IDLE, limits connections, or keeps failing, the mailbox
falls back to a quick INBOX pass every 20 seconds, logged once; the 2-minute full pass stays. IMAP is a fake.
Invented data."""

from __future__ import annotations

import logging
import threading
from contextlib import nullcontext

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailMensaje, MailSyncEstado
from app.services.mail import idle, sync
from app.workers.handlers import mail_idle
from tests.services.test_mail_sync import ImapFalso, crudo


class Conexion:
    """One IDLE connection: `respuestas` are what each wait sees (True = EXISTS, False = the timeout, an exception =
    the connection drops)."""

    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.esperas: list[float] = []
        self.cerrada = False

    def esperar(self, segundos):
        self.esperas.append(segundos)
        r = self.respuestas.pop(0) if self.respuestas else False
        if isinstance(r, Exception):
            raise r
        return r

    def cerrar(self):
        self.cerrada = True


def _vigia(aperturas, *, llegadas=None):
    """A watcher whose `abrir` answers `aperturas` in turn (a Conexion, or an exception); sleeps are recorded."""
    dormidas: list[float] = []
    llegadas = llegadas if llegadas is not None else []
    cola = list(aperturas)

    def abrir():
        r = cola.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    v = idle.Vigia(7, abrir, llegadas.append, dormir=dormidas.append)
    return v, dormidas, llegadas


class TestVigia:
    def test_new_mail_triggers_the_inbox_pass_at_once_and_idle_goes_on(self):
        con = Conexion([True, False, True])
        v, dormidas, llegadas = _vigia([con])
        for _ in range(3):
            v.paso()
        assert llegadas == [7, 7]
        assert con.esperas == [idle.RE_IDLE_SEGUNDOS] * 3 and idle.RE_IDLE_SEGUNDOS == 25 * 60  # re-IDLE per RFC 2177
        assert dormidas == [] and not v.degradado

    def test_a_dropped_connection_reconnects_with_backoff(self):
        caida = Conexion([OSError("socket closed")])
        nueva = Conexion([True])
        v, dormidas, llegadas = _vigia([caida, OSError("refused"), nueva])
        for _ in range(4):
            v.paso()
        assert caida.cerrada and llegadas == [7]
        assert dormidas == [5, 10]  # backoff doubles while it fails
        assert not v.degradado

    def test_a_server_that_logs_in_but_breaks_idle_every_time_degrades_too(self, caplog):
        """GGA: the failures count until an IDLE wait works, not until a login does; else it logs in every 5 s."""
        v, dormidas, _ = _vigia([Conexion([OSError("BAD IDLE")]) for _ in range(3)])
        with caplog.at_level(logging.WARNING, logger="app.services.mail.idle"):
            for _ in range(3):
                v.paso()
        assert v.degradado and dormidas == [5, 10, idle.REINTENTO_DEGRADADO_SEGUNDOS]
        assert not [r for r in caplog.records if "IDLE de nuevo" in r.getMessage()]

    def test_a_rejected_password_never_goes_to_the_quick_pass_and_retries_slowly(self, caplog):
        """GGA: a wrong password every 20 s would trip the server's brute-force guard and ban the worker's IP for
        every mailbox; it stays on the 2-minute pass and IDLE retries at the degraded pace."""
        from imap_tools.errors import MailboxLoginError

        rechazo = MailboxLoginError(("NO", [b"[AUTHENTICATIONFAILED] Authentication failed."]), "OK")
        v, dormidas, _ = _vigia([rechazo] * 4)
        with caplog.at_level(logging.WARNING, logger="app.services.mail.idle"):
            for _ in range(4):
                v.paso()
        assert not v.degradado and v.sin_login
        assert dormidas == [idle.REINTENTO_DEGRADADO_SEGUNDOS] * 4
        assert len([r for r in caplog.records if "credenciales" in r.getMessage()]) == 1

    def test_a_degraded_mailbox_whose_password_is_then_rejected_leaves_the_quick_pass(self):
        """GGA: degraded (no IDLE), then the password changes on the server: no login every 20 s with the old one."""
        from imap_tools.errors import MailboxLoginError

        rechazo = MailboxLoginError(("NO", [b"[AUTHENTICATIONFAILED] Authentication failed."]), "OK")
        v, _, _ = _vigia([idle.SinIdle(), rechazo])
        v.paso()
        assert v.degradado
        v.paso()
        assert v.sin_login and not v.degradado

    def test_a_slot_given_back_as_a_wait_ends_keeps_the_mailbox_degraded(self):
        """GGA: `ceder_por_limite` lands while `esperar` returns normally; the quick pass must not stop for 10 min."""
        v = None

        class Termina(Conexion):
            def esperar(self, segundos):
                v.ceder_por_limite()  # the supervisor, meanwhile
                return False

        con = Termina([])
        v = idle.Vigia(7, lambda: con, lambda b: None, dormir=lambda s: None)
        v.paso()
        assert v.degradado

    def test_a_server_without_idle_after_a_rejected_password_means_the_login_works_again(self):
        from imap_tools.errors import MailboxLoginError

        rechazo = MailboxLoginError(("NO", [b"[AUTHENTICATIONFAILED] Authentication failed."]), "OK")
        v, _, _ = _vigia([rechazo, idle.SinIdle()])
        v.paso()
        v.paso()
        assert v.degradado and not v.sin_login  # SinIdle comes after a login that worked: quick pass again

    def test_a_watcher_stopped_while_it_connects_closes_that_connection(self):
        """GGA: the stop lands inside `abrir`; the connection it returns never starts an IDLE."""
        nueva = Conexion([True])
        parado = [False]

        def abrir():
            parado[0] = True  # the main thread's stop, meanwhile
            return nueva

        v = idle.Vigia(7, abrir, lambda b: None, dormir=lambda s: None)
        v._detenido = lambda: parado[0]
        v.paso()
        assert nueva.cerrada and nueva.esperas == []

    def test_giving_the_slot_back_while_it_connects_closes_the_new_connection(self):
        """GGA: `ceder_por_limite` may land while `abrir` runs; the connection it opens is closed right away."""
        nueva = Conexion([True])
        v = None

        def abrir():
            v.ceder_por_limite()  # the supervisor, meanwhile
            return nueva

        v = idle.Vigia(7, abrir, lambda b: None, dormir=lambda s: None)
        v.paso()
        assert nueva.cerrada and nueva.esperas == [] and v.degradado

    def test_stopping_closes_a_wait_in_progress(self):
        con = Conexion([])
        v, _, _ = _vigia([con])
        v.paso()
        v.cerrar()
        assert con.cerrada

    def test_a_failure_of_the_inbox_pass_never_drops_the_idle(self):
        con = Conexion([True, True])

        def al_llegar(buzon_id):
            raise RuntimeError("database went away")

        v = idle.Vigia(7, lambda: con, al_llegar, dormir=lambda s: None)
        v.paso()
        v.paso()
        assert con.esperas == [idle.RE_IDLE_SEGUNDOS] * 2 and not con.cerrada

    @pytest.mark.parametrize(
        "error",
        [idle.SinIdle(), RuntimeError("[LIMIT] Too many open connections"), OSError("Maximum number of connections")],
    )
    def test_no_idle_or_a_connection_limit_degrades_at_once_logged_once(self, error, caplog):
        v, dormidas, _ = _vigia([error, error, error])
        with caplog.at_level(logging.WARNING, logger="app.services.mail.idle"):
            for _ in range(3):
                v.paso()
        assert v.degradado
        assert len([r for r in caplog.records if "pasada rápida" in r.getMessage()]) == 1
        assert dormidas == [idle.REINTENTO_DEGRADADO_SEGUNDOS] * 3  # it keeps trying IDLE, slowly

    def test_three_failures_in_a_row_degrade_and_a_working_idle_recovers_logged_once(self, caplog):
        con = Conexion([False])
        v, _, _ = _vigia([OSError("x"), OSError("x"), OSError("x"), con])
        with caplog.at_level(logging.WARNING, logger="app.services.mail.idle"):
            for _ in range(3):
                v.paso()
            assert v.degradado
            v.paso()
        assert not v.degradado
        mensajes = [r.getMessage() for r in caplog.records]
        assert len([m for m in mensajes if "pasada rápida" in m]) == 1
        assert len([m for m in mensajes if "IDLE de nuevo" in m]) == 1


CLAVE = "clave-inventada"


@pytest.fixture(autouse=True)
def claves(monkeypatch):
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


def _buzon(db, direccion="ventas@example.com", activo=True) -> MailBuzon:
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
        activo=activo,
    )
    db.add(b)
    db.commit()
    return b


class TestPasadaDelInbox:
    def test_reads_only_the_inbox_of_that_mailbox_and_tells_the_inbox_to_reload(self, db, monkeypatch):
        b = _buzon(db)
        avisos = []
        monkeypatch.setattr(sync, "avisar", lambda session_factory, buzones: avisos.append(sorted(buzones)))
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Código")}), "INBOX.Sent": (9, {2: crudo(2, "Re")})})
        nuevos = sync.sincronizar_inbox(lambda: nullcontext(db), b.id, conectar=lambda *a: falso)
        assert nuevos == 1 and falso.pedidos == [("INBOX", [1])]
        assert [m.asunto for m in db.query(MailMensaje)] == ["Código"]
        assert avisos == [[b.id]]

    def test_the_newest_uid_read_never_goes_back_when_two_passes_overlap(self, db):
        b = _buzon(db)
        falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno"), 2: crudo(2, "Dos")}), "INBOX.Sent": (9, {})})
        sync.sincronizar_inbox(lambda: nullcontext(db), b.id, conectar=lambda *a: falso)
        db.query(MailSyncEstado).filter_by(carpeta="INBOX").update({MailSyncEstado.ultimo_uid: 9})  # the other pass
        db.commit()
        falso.carpetas["INBOX"][1][10] = crudo(10, "Diez")
        sync.sincronizar_inbox(lambda: nullcontext(db), b.id, conectar=lambda *a: falso)
        db.expire_all()
        assert db.query(MailSyncEstado).filter_by(carpeta="INBOX").one().ultimo_uid == 10


class TestSupervisor:
    def _handler(self, db, vigias):
        def crear(buzon_id, abrir, al_llegar, detener):
            v = type("V", (), {"degradado": False, "buzon_id": buzon_id, "detener": detener, "cerrado": False})()
            v.cerrar = lambda: setattr(v, "cerrado", True)
            v.sin_login = False

            def sin_login():
                v.sin_login, v.degradado = True, False

            v.marcar_sin_login = sin_login
            vigias.append(v)
            return v, threading.Thread(target=detener.wait, daemon=True)  # alive until stopped

        return mail_idle.MailIdleHandler(session_factory=lambda: nullcontext(db), crear_vigia=crear)

    def test_one_watcher_per_active_mailbox_started_once_and_stopped_when_inactive(self, db):
        activo, otro = _buzon(db), _buzon(db, "compras@example.com")
        vigias: list = []
        h = self._handler(db, vigias)
        ctx = type("Ctx", (), {"stop_requested": lambda self: False})()
        h.run(ctx)
        h.run(ctx)
        assert sorted(v.buzon_id for v in vigias) == sorted([activo.id, otro.id])
        otro.activo = False
        db.commit()
        h.run(ctx)
        detenido = next(v for v in vigias if v.buzon_id == otro.id)
        assert detenido.detener.is_set() and detenido.cerrado  # its IDLE wait is cut, not left up to 25 min

    def test_a_degraded_mailbox_gets_the_quick_inbox_pass_each_run(self, db, monkeypatch):
        sano, degradado = _buzon(db), _buzon(db, "compras@example.com")
        pasadas: list = []
        monkeypatch.setattr(sync, "sincronizar_inbox", lambda sf, buzon_id, **kw: pasadas.append(buzon_id) or 0)
        vigias: list = []
        h = self._handler(db, vigias)
        ctx = type("Ctx", (), {"stop_requested": lambda self: False})()
        h.run(ctx)
        next(v for v in vigias if v.buzon_id == degradado.id).degradado = True
        resultado = h.run(ctx)
        h.run(ctx)
        assert pasadas == [degradado.id, degradado.id] and sano.id not in pasadas
        assert resultado.detail["degradados"] == 1
        assert mail_idle.MailIdleHandler.interval.total_seconds() == 20

    def test_the_quick_passes_never_wait_long_for_a_busy_mailbox_nor_pass_the_deadline(self, db, monkeypatch):
        """GGA: the degraded quick pass waits briefly for the full pass (it reads the INBOX anyway) and stops at the
        run's deadline, so the supervisor turns every 20 s."""
        from datetime import UTC, datetime, timedelta

        uno, dos = _buzon(db), _buzon(db, "compras@example.com")
        esperas: list = []
        monkeypatch.setattr(
            sync, "sincronizar_inbox", lambda sf, buzon_id, **kw: esperas.append((buzon_id, kw.get("espera"))) or 0
        )
        vigias: list = []
        h = self._handler(db, vigias)
        ctx = type(
            "Ctx", (), {"stop_requested": lambda self: False, "deadline": datetime.now(UTC) + timedelta(hours=1)}
        )()
        h.run(ctx)
        for v in vigias:
            v.degradado = True
        h.run(ctx)
        assert [b for b, _ in esperas] == [uno.id, dos.id] and all(
            e == mail_idle.ESPERA_PASADA_RAPIDA for _, e in esperas
        )
        esperas.clear()
        ctx.deadline = datetime.now(UTC) - timedelta(seconds=1)
        h.run(ctx)
        assert esperas == []

    def test_a_password_rejected_in_the_quick_pass_stops_the_quick_passes(self, db, monkeypatch):
        """GGA: the quick pass itself finds the wrong password; no other login every 20 s (fail2ban)."""
        b = _buzon(db)
        pasadas: list = []

        def rapida(sf, buzon_id, **kw):
            pasadas.append(buzon_id)
            sync.marcar_sin_login(buzon_id)  # what sincronizar_inbox does on a rejected login
            return 0

        monkeypatch.setattr(sync, "sincronizar_inbox", rapida)
        vigias: list = []
        h = self._handler(db, vigias)
        ctx = type("Ctx", (), {"stop_requested": lambda self: False})()
        h.run(ctx)
        vigias[0].degradado = True
        h.run(ctx)
        h.run(ctx)
        assert pasadas == [b.id] and vigias[0].sin_login and not vigias[0].degradado

    def test_without_mail_keys_nothing_runs(self, db, monkeypatch):
        monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", None)
        vigias: list = []
        r = self._handler(db, vigias).run(type("Ctx", (), {"stop_requested": lambda self: False})())
        assert vigias == [] and r.detail == {"skipped": "mail_not_configured"}


class TestConexionImap:
    """The imap-tools side: IDLE comes from CAPABILITY, EXISTS from what IDLE answered."""

    def _conexion(self, capacidades, respuestas=()):
        abiertas = []

        class Cliente:
            capabilities = capacidades

        class Carpetas:
            def set(self, nombre, readonly=True):
                abiertas.append((nombre, readonly))

        class Idle:
            def wait(self, timeout):
                self.timeout = timeout
                return list(respuestas)

        class MB:
            client, folder, idle = Cliente(), Carpetas(), Idle()

            def login(self, usuario, password, initial_folder=None):
                pass

            def logout(self):
                pass

        return MB(), abiertas

    def test_opens_the_inbox_read_only_and_sees_new_mail_in_exists(self, monkeypatch):
        mb, abiertas = self._conexion(("IMAP4REV1", "IDLE"), [b"* 4 EXISTS", b"* 1 RECENT"])
        monkeypatch.setattr(idle, "MailBox", lambda *a, **k: mb)
        con = idle.conectar_idle("imap.example.com", 993, "ventas@example.com", "x")
        assert abiertas == [("INBOX", True)]
        assert con.esperar(1500) is True and mb.idle.timeout == 1500

    def test_a_flag_change_is_no_new_mail(self, monkeypatch):
        mb, _ = self._conexion(("IMAP4REV1", "IDLE"), [b"* 3 FETCH (FLAGS (\\Seen))"])
        monkeypatch.setattr(idle, "MailBox", lambda *a, **k: mb)
        assert idle.conectar_idle("imap.example.com", 993, "u", "x").esperar(10) is False

    def test_a_server_without_idle_says_so(self, monkeypatch):
        mb, _ = self._conexion(("IMAP4REV1",))
        monkeypatch.setattr(idle, "MailBox", lambda *a, **k: mb)
        with pytest.raises(idle.SinIdle):
            idle.conectar_idle("imap.example.com", 993, "u", "x")


class Bloqueante:
    """An IDLE connection whose wait blocks until it is closed (from another thread), like a real one."""

    def __init__(self):
        self.cerrada = threading.Event()
        self.esperando = threading.Event()

    def esperar(self, segundos):
        self.esperando.set()
        self.cerrada.wait(10)
        raise OSError("socket closed")

    def cerrar(self):
        self.cerrada.set()


class TestCicloDeVida:
    """Verify #2736 (a), (b), (c)."""

    def _handler(self, db, conexiones):
        def conectar_idle(host, puerto, usuario, password):
            c = Bloqueante()
            conexiones.append((host, usuario, c))
            return c

        return mail_idle.MailIdleHandler(session_factory=lambda: nullcontext(db), conectar_idle=conectar_idle)

    def _ctx(self):
        return type("Ctx", (), {"stop_requested": lambda self: False})()

    def test_the_worker_stop_closes_every_idle_and_joins_its_thread(self, db):
        _buzon(db)
        conexiones: list = []
        h = self._handler(db, conexiones)
        h.run(self._ctx())
        assert _esperar(lambda: conexiones and conexiones[0][2].esperando.is_set())
        hilos = [entrada[1] for entrada in h._vigias.values()]
        h.on_stop(timeout=5)
        assert conexiones[0][2].cerrada.is_set()
        assert not any(hilo.is_alive() for hilo in hilos) and h._vigias == {}

    def test_after_the_stop_a_late_run_starts_no_watcher(self, db):
        """GGA: `on_stop` and a run still going in the handler's own thread never leave a watcher behind."""
        _buzon(db)
        conexiones: list = []
        h = self._handler(db, conexiones)
        h.on_stop(timeout=1)
        h.run(self._ctx())
        assert h._vigias == {} and conexiones == []

    def test_a_changed_login_restarts_the_mailboxs_watcher(self, db):
        b = _buzon(db)
        conexiones: list = []
        h = self._handler(db, conexiones)
        h.run(self._ctx())
        assert _esperar(lambda: len(conexiones) == 1)
        b.imap_host = "imap2.example.com"
        db.commit()
        h.run(self._ctx())
        assert _esperar(lambda: len(conexiones) == 2)
        assert conexiones[0][2].cerrada.is_set() and conexiones[1][0] == "imap2.example.com"
        h.run(self._ctx())  # nothing changed: no new watcher
        assert len(conexiones) == 2
        h.on_stop(timeout=5)

    def test_a_sync_login_refused_for_too_many_connections_degrades_the_idle_and_frees_its_slot(self, db, monkeypatch):
        b = _buzon(db)
        conexiones: list = []
        h = self._handler(db, conexiones)
        h.run(self._ctx())
        assert _esperar(lambda: conexiones and conexiones[0][2].esperando.is_set())

        def rechazar(*a):
            raise RuntimeError("[LIMIT] Too many open connections")

        sync.sincronizar(lambda: nullcontext(db), conectar=rechazar)
        monkeypatch.setattr(sync, "sincronizar_inbox", lambda *a, **k: 0)
        resultado = h.run(self._ctx())
        assert conexiones[0][2].cerrada.is_set()  # the IDLE connection is given back
        assert resultado.detail["degradados"] == 1 and h._vigias[b.id][0].degradado
        h.on_stop(timeout=5)


def _esperar(condicion, segundos=5.0) -> bool:
    import time

    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.01)
    return False


class TestUnLoginPorVez:
    """Verify #2736 (c): per mailbox, the INBOX pass and the 2-minute pass never log in at once (IDLE + 1 at most)."""

    def test_the_inbox_pass_waits_for_the_full_pass_of_that_mailbox(self, db):
        b = _buzon(db)
        falso = ImapFalso({"INBOX": (7, {}), "INBOX.Sent": (9, {})})
        logins = []

        def conectar(*a):
            logins.append(sync.candado(b.id).locked())
            return falso

        with sync.candado(b.id):  # the 2-minute pass is on this mailbox
            hilo = threading.Thread(
                target=lambda: sync.sincronizar_inbox(lambda: nullcontext(db), b.id, conectar=conectar)
            )
            hilo.start()
            hilo.join(0.3)
            assert hilo.is_alive() and logins == []  # waiting, not logged in
        hilo.join(5)
        assert logins == [True]  # logged in only once it held the mailbox

    def test_the_full_pass_holds_the_mailbox_while_logged_in(self, db):
        b = _buzon(db)
        falso = ImapFalso({"INBOX": (7, {}), "INBOX.Sent": (9, {})})
        dentro = []

        def conectar(*a):
            dentro.append(sync.candado(b.id).locked())
            return falso

        sync.sincronizar(lambda: nullcontext(db), conectar=conectar)
        assert dentro == [True] and not sync.candado(b.id).locked()


def test_ultimo_uid_is_read_and_advanced_under_the_folder_lock(db, monkeypatch):
    """Verify #2736 (d)."""
    b = _buzon(db)
    bloqueadas: list = []
    original_bloquear, original_estado = sync.bloquear_carpeta, sync._estado

    def bloquear(sesion, buzon_id, carpeta):
        bloqueadas.append((id(sesion), carpeta))
        return original_bloquear(sesion, buzon_id, carpeta)

    def estado(sesion, buzon_id, carpeta, *, para_actualizar=False):
        if para_actualizar:
            assert (id(sesion), carpeta) in bloqueadas, "ultimo_uid written without the folder lock"
        return original_estado(sesion, buzon_id, carpeta, para_actualizar=para_actualizar)

    monkeypatch.setattr(sync, "bloquear_carpeta", bloquear)
    monkeypatch.setattr(sync, "_estado", estado)
    falso = ImapFalso({"INBOX": (7, {1: crudo(1, "Uno")}), "INBOX.Sent": (9, {})})
    assert sync.sincronizar_inbox(lambda: nullcontext(db), b.id, conectar=lambda *a: falso) == 1


def test_the_quick_pass_marks_a_rejected_login(db):
    from imap_tools.errors import MailboxLoginError

    b = _buzon(db)
    sync.tomar_sin_login()

    def rechazar(*a):
        raise MailboxLoginError(("NO", [b"[AUTHENTICATIONFAILED] Authentication failed."]), "OK")

    assert sync.sincronizar_inbox(lambda: nullcontext(db), b.id, conectar=rechazar) == 0
    assert sync.tomar_sin_login() == {b.id}
