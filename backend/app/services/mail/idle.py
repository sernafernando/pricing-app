"""Mail IDLE (owner 16/12: "Tarda en actualizar la bandeja, yo necesitaba un mail de código de verificación y no me lo
mostraba"): new mail shows in seconds instead of waiting for the 2-minute `mail.sync` pass.

Each active mailbox keeps one IMAP IDLE (RFC 2177) on its INBOX, in a thread of its own (`Vigia`, started by the
`mail.idle` handler). When the server says EXISTS, an INBOX-only pass (`sync.sincronizar_inbox`) stores the new mail
and tells the open inboxes to reload. IDLE is re-issued every `RE_IDLE_SEGUNDOS` (servers drop it after ~30 minutes);
a dropped connection reconnects with backoff.

It degrades safely: a server without IDLE, one that limits the connections, or `FALLOS_PARA_DEGRADAR` failures in a
row mark the mailbox `degradado`, logged once; the handler then gives it a quick INBOX pass every 20 seconds. The
watcher keeps trying IDLE slowly (`REINTENTO_DEGRADADO_SEGUNDOS`) and logs once when it works again. The 2-minute full
pass never changes. Nothing is written to the server: the folder is opened read-only.
"""

from __future__ import annotations

import logging
import ssl
from typing import Callable, Optional, Protocol

from imap_tools import MailBox

from app.services.mail.sync import es_limite, es_login_rechazado

logger = logging.getLogger(__name__)

RE_IDLE_SEGUNDOS = 25 * 60  # under the ~29-minute limit of RFC 2177
BACKOFF_INICIAL = 5
BACKOFF_MAXIMO = 300
FALLOS_PARA_DEGRADAR = 3
REINTENTO_DEGRADADO_SEGUNDOS = 600  # how often a degraded mailbox tries IDLE again
TIMEOUT_SEGUNDOS = 30


class SinIdle(RuntimeError):
    """The server does not offer IDLE."""

    def __init__(self) -> None:
        super().__init__("El servidor de mail no ofrece IDLE")


class ConexionIdle(Protocol):
    def esperar(self, segundos: float) -> bool: ...  # True when the server said EXISTS (new mail)

    def cerrar(self) -> None: ...


class Vigia:
    """The IDLE watcher of one mailbox. `paso()` is one turn (connect if needed, wait for the server, react); the
    thread calls it until `detener` is set. `abrir` opens a fresh IDLE connection; `al_llegar(buzon_id)` is the
    INBOX-only pass; `dormir(segundos)` waits (the stop event's wait). A stop also calls `cerrar()`, which cuts a wait
    in progress."""

    def __init__(
        self,
        buzon_id: int,
        abrir: Callable[[], ConexionIdle],
        al_llegar: Callable[[int], object],
        *,
        dormir: Callable[[float], object],
    ) -> None:
        self.buzon_id = buzon_id
        self._abrir = abrir
        self._al_llegar = al_llegar
        self._dormir = dormir
        self._conexion: Optional[ConexionIdle] = None
        self._fallos = 0
        self.degradado = False
        self._forzado = False  # the sync was refused a login: this IDLE gave its connection back
        self.sin_login = False  # the server rejects the login: no quick pass, IDLE retried slowly
        self._detenido: Callable[[], bool] = lambda: False

    def _marcar(self, motivo: str) -> None:
        if not self.degradado:
            logger.warning(
                "mail.idle: buzón %s sin IDLE (%s): pasada rápida del INBOX cada 20 s", self.buzon_id, motivo
            )
        self.degradado = True

    def _degradar(self, motivo: str) -> None:
        self._marcar(motivo)
        self._dormir(REINTENTO_DEGRADADO_SEGUNDOS)

    def marcar_sin_login(self) -> None:
        """From the supervisor: a sync pass found the password rejected. No quick passes until a login works."""
        if not self.sin_login:
            logger.warning(
                "mail.idle: buzón %s: el servidor rechaza las credenciales; queda el repaso de 2 min", self.buzon_id
            )
        self.sin_login, self.degradado = True, False

    def ceder_por_limite(self) -> None:
        """From the supervisor: the server refused a sync login for too many connections. This IDLE degrades and
        closes its connection, so the sync passes get the slot (verify #2736 c)."""
        self._forzado = True
        self._marcar("el servidor limita las conexiones")
        self.cerrar()

    def _fallo(self, error: Exception) -> None:
        self._cerrar()
        if self._detenido():
            return  # a stop closed it: no retry, no warning
        if self._forzado:
            self._forzado = False
            self._degradar("el servidor limita las conexiones")
            return
        if es_login_rechazado(error):
            # Never the 20 s pass: a wrong password that often could ban the worker's IP for every mailbox. The
            # 2-minute pass keeps trying (and reports it on the mailbox); IDLE retries at the degraded pace.
            if not self.sin_login:
                logger.warning(
                    "mail.idle: buzón %s: el servidor rechaza las credenciales; queda el repaso de 2 min",
                    self.buzon_id,
                )
            self.sin_login = True
            self.degradado = False  # never the quick pass with a rejected password, even if it was degraded
            self._dormir(REINTENTO_DEGRADADO_SEGUNDOS)
            return
        if isinstance(error, SinIdle):
            self.sin_login = False  # it said so after a login that worked
            self._degradar("el servidor no lo ofrece")
            return
        if es_limite(error):
            self._degradar("el servidor limita las conexiones")
            return
        self._fallos += 1
        logger.info("mail.idle: buzón %s: %s, reintento", self.buzon_id, type(error).__name__)
        if self._fallos >= FALLOS_PARA_DEGRADAR:
            self._degradar(f"{self._fallos} fallos seguidos")
            return
        self._dormir(min(BACKOFF_INICIAL * 2 ** (self._fallos - 1), BACKOFF_MAXIMO))

    def cerrar(self) -> None:
        """From another thread too: closing the connection cuts an IDLE wait in progress, so a stop is noticed at
        once instead of up to `RE_IDLE_SEGUNDOS` later."""
        self._cerrar()

    def _cerrar(self) -> None:
        if self._conexion is not None:
            try:
                self._conexion.cerrar()
            except Exception:  # noqa: BLE001 - a dead connection
                pass
            self._conexion = None

    def paso(self) -> None:
        if self._conexion is None:
            if self._forzado:  # gave its slot back while it slept: wait before taking one again
                self._forzado = False
                self._dormir(REINTENTO_DEGRADADO_SEGUNDOS)
                return
            try:
                self._conexion = self._abrir()
            except Exception as e:  # noqa: BLE001 - reported by type, never its text (it may hold an address)
                self._fallo(e)
                return
            self.sin_login = False
            if self._detenido():  # stopped while it connected: this connection never starts an IDLE
                self._cerrar()
                return
            if self._forzado:  # the slot was asked back while this connection opened: give it back now
                self._fallo(ConnectionAbortedError("slot given back"))
                return
        try:
            hay_nuevo = self._conexion.esperar(RE_IDLE_SEGUNDOS)
        except Exception as e:  # noqa: BLE001 - the connection dropped: reconnect
            self._fallo(e)
            return
        # Healthy only once an IDLE wait worked, not when a login did (a server may accept it and break IDLE).
        self._fallos = 0
        if self.degradado and not self._forzado:  # a slot asked back meanwhile keeps it degraded
            logger.warning("mail.idle: buzón %s con IDLE de nuevo", self.buzon_id)
            self.degradado = False
        if hay_nuevo:
            try:
                self._al_llegar(self.buzon_id)
            except Exception as e:  # noqa: BLE001 - the 2-minute pass reads it anyway; IDLE goes on
                logger.warning("mail.idle: buzón %s: pasada del INBOX: %s", self.buzon_id, type(e).__name__)

    def correr(self, detenido: Callable[[], bool]) -> None:
        self._detenido = detenido
        try:
            while not detenido():
                self.paso()
        finally:
            self._cerrar()


class _ImapIdle:
    """`ConexionIdle` over imap-tools: implicit TLS, INBOX opened read-only, IDLE checked in CAPABILITY."""

    def __init__(self, host: str, puerto: int, usuario: str, password: str) -> None:
        self._mb = MailBox(host, puerto, timeout=TIMEOUT_SEGUNDOS, ssl_context=ssl.create_default_context())
        try:
            self._mb.login(usuario, password, initial_folder=None)
            if "IDLE" not in {str(c).upper() for c in self._mb.client.capabilities}:
                raise SinIdle()
            self._mb.folder.set("INBOX", readonly=True)
        except Exception:
            self.cerrar()
            raise

    def esperar(self, segundos: float) -> bool:
        """IDLE until the server answers or `segundos` pass (then DONE: the next call re-issues IDLE)."""
        respuestas = self._mb.idle.wait(timeout=segundos)
        return any(b"EXISTS" in r for r in respuestas if isinstance(r, bytes))

    def cerrar(self) -> None:
        """Closes the socket (no LOGOUT: it may be called while IDLE is running, from another thread)."""
        try:
            self._mb.client.shutdown()
        except Exception:  # noqa: BLE001 - closing a dead session
            pass


def conectar_idle(host: str, puerto: int, usuario: str, password: str) -> ConexionIdle:
    return _ImapIdle(host, puerto, usuario, password)
