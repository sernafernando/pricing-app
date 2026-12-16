"""`mail.idle`: every 20 seconds, keep one IMAP IDLE watcher per active mailbox (owner 16/12: new mail, a verification
code, must show at once) and give a quick INBOX pass to each mailbox whose IDLE is degraded (`idle.Vigia.degradado`:
no IDLE, a connection limit, or failing). See `app.services.mail.idle`.

A schedule-only handler in its own thread of the main worker, next to `mail.sync` (which keeps its 2-minute full pass
as the fallback). Each watcher runs in a daemon thread it starts; a watcher whose thread died is started again on the
next run, a mailbox no longer active (or whose login changed) has its watcher stopped and closed, and the worker's
shutdown stops them all (`on_stop`). Logins per mailbox: IDLE + 1 sync pass at most (`sync.candado`); a sync login
refused for too many connections makes the IDLE give its slot back. Without `MAIL_CREDENTIALS_KEYS` nothing runs.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Callable, Optional

from app.core import database
from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.mail_buzon import MailBuzon
from app.services.mail import idle, sync
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "mail.idle"
ESPERA_PASADA_RAPIDA = 2.0  # seconds a degraded mailbox's quick pass waits for its full pass (which reads the INBOX)


def _vigia_en_hilo(buzon_id: int, abrir, al_llegar, detener: threading.Event):
    vigia = idle.Vigia(buzon_id, abrir, al_llegar, dormir=detener.wait)
    hilo = threading.Thread(target=vigia.correr, args=(detener.is_set,), name=f"mail.idle:{buzon_id}", daemon=True)
    return vigia, hilo


class MailIdleHandler:
    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(seconds=20)  # also the quick INBOX pass of a degraded mailbox
    run_at_local = None
    own_thread = True
    deadline_seconds = 60

    def __init__(
        self,
        *,
        session_factory: Optional[sync.SessionFactory] = None,
        conectar_idle: Optional[Callable[..., idle.ConexionIdle]] = None,
        crear_vigia: Optional[Callable] = None,
    ) -> None:
        self._session_factory = session_factory or (lambda: database.get_background_db())
        self._conectar_idle = conectar_idle or idle.conectar_idle
        self._crear_vigia = crear_vigia or _vigia_en_hilo
        # Per mailbox: (watcher, its thread, its stop event, the login it started with).
        self._vigias: dict[int, tuple[object, threading.Thread, threading.Event, tuple]] = {}
        self._guardia = threading.Lock()  # `run` (its own thread) and `on_stop` (the main one) touch `_vigias`
        self._parado = False

    def _abrir(self, buzon_id: int) -> Callable[[], idle.ConexionIdle]:
        def abrir() -> idle.ConexionIdle:
            with self._session_factory() as db:  # the mailbox's current login, read on every reconnect
                b = db.get(MailBuzon, buzon_id)
                if b is None:  # deleted: the next run stops its watcher
                    db.commit()
                    raise LookupError("el buzón ya no existe")
                host, puerto, usuario, token = b.imap_host, b.imap_puerto, b.usuario, b.password_cifrada
                db.commit()
            return self._conectar_idle(host, puerto, usuario, cifrador_mail().descifrar(token))

        return abrir

    def _al_llegar(self, buzon_id: int) -> int:
        return sync.sincronizar_inbox(self._session_factory, buzon_id)

    def _detener(self, buzon_id: int) -> threading.Thread:
        vigia, hilo, detener, _ = self._vigias.pop(buzon_id)
        detener.set()
        vigia.cerrar()  # cuts its IDLE wait: never two connections for one mailbox
        return hilo

    def on_stop(self, timeout: float = 10.0) -> None:
        """Worker shutdown (verify #2736 a): every watcher stopped, its connection closed, its thread joined."""
        with self._guardia:
            self._parado = True  # a run still going starts no watcher after this
            hilos = [self._detener(buzon_id) for buzon_id in list(self._vigias)]
        fin = time.monotonic() + timeout
        for hilo in hilos:
            if hilo.ident is not None:
                hilo.join(max(0.0, fin - time.monotonic()))

    def run(self, ctx: WorkerContext) -> JobResult:
        if not settings.MAIL_CREDENTIALS_KEYS:
            return JobResult(success=True, detail={"skipped": "mail_not_configured"})
        with self._session_factory() as db:
            # The login of each active mailbox: a change (host, port, user, password) restarts its watcher.
            activos = {
                i: (h, p, u, t)
                for i, h, p, u, t in db.query(
                    MailBuzon.id,
                    MailBuzon.imap_host,
                    MailBuzon.imap_puerto,
                    MailBuzon.usuario,
                    MailBuzon.password_cifrada,
                ).filter(MailBuzon.activo.is_(True))
            }
            db.commit()
        with self._guardia:
            if self._parado or ctx.stop_requested():
                return JobResult(success=True, detail={"skipped": "stopping"})
            for buzon_id, (_, _, _, login) in list(self._vigias.items()):
                if activos.get(buzon_id) != login:
                    self._detener(buzon_id)
            for buzon_id in sync.tomar_limitados():  # a sync login was refused: the IDLE gives its slot back
                if buzon_id in self._vigias:
                    self._vigias[buzon_id][0].ceder_por_limite()
            for buzon_id in sync.tomar_sin_login():  # a sync pass found the password rejected: no quick passes
                if buzon_id in self._vigias:
                    self._vigias[buzon_id][0].marcar_sin_login()
            for buzon_id in sorted(activos):
                actual = self._vigias.get(buzon_id)
                if actual is not None and actual[1].is_alive():
                    continue  # a watcher whose thread died is started again
                detener = threading.Event()
                vigia, hilo = self._crear_vigia(buzon_id, self._abrir(buzon_id), self._al_llegar, detener)
                self._vigias[buzon_id] = (vigia, hilo, detener, activos[buzon_id])
                hilo.start()
            degradados = [
                b
                for b, (v, _, _, _) in self._vigias.items()
                if getattr(v, "degradado", False) and not getattr(v, "sin_login", False)
            ]
        nuevos = 0
        limite = getattr(ctx, "deadline", None)
        for buzon_id in degradados:
            if ctx.stop_requested() or (limite is not None and datetime.now(UTC) >= limite):
                break  # the next run, in 20 s, goes on
            nuevos += sync.sincronizar_inbox(self._session_factory, buzon_id, espera=ESPERA_PASADA_RAPIDA)
        return JobResult(
            success=True, detail={"vigias": len(self._vigias), "degradados": len(degradados), "nuevos": nuevos}
        )


idle_handler = MailIdleHandler()
