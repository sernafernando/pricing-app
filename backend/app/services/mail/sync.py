"""Mail E2 (handoffs/mail-imap-plan.md §2): read INBOX and the Sent folder of every active mailbox into Pricing.

Newest first: every run reads the UIDs above the newest one stored (`ultimo_uid`), at most `LOTE_NUEVOS` per folder,
newest of them first; on a folder's first run that is its newest `LOTE_NUEVOS` messages. What is older is the night
backfill's (`backfill_hasta_uid`, `backfill`). Read-only toward the server: nothing is marked as seen, moved or
deleted.

A new UIDVALIDITY (the server renumbered the folder) starts the folder over; a message already stored under the same
Message-ID in that folder is not stored again. The password is decrypted per mailbox right before the login and no
error kept here carries it. Database work happens in short sessions, never during a server call.
"""

from __future__ import annotations

import logging
import ssl
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any, Callable, Iterable, Optional, Protocol

from imap_tools import AND, MailBox, MailMessage
from sqlalchemy.orm import Session

from app.core.secretos import cifrador_mail
from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailAdjunto, MailMensaje, MailSyncEstado

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]
INBOX = "INBOX"
LOTE_NUEVOS = 50
LOTE_BACKFILL = 100  # per folder per run at night: ~3.000 per hour, so the history never floods the database
TIMEOUT_SEGUNDOS = 30
LARGO_CUERPO = 1_000_000  # characters of text and of HTML kept per message
LARGO_ERROR = 500


class ConexionImap(Protocol):
    def uidvalidity(self, carpeta: str) -> int: ...

    def uids(self, carpeta: str, desde: int = 1, hasta: Optional[int] = None) -> list[int]: ...

    def traer(self, carpeta: str, uids: list[int]) -> list[tuple[int, Any]]: ...

    def cerrar(self) -> None: ...


class _ImapTools:
    """`ConexionImap` over imap-tools, implicit TLS (the mailbox schema only takes 993)."""

    def __init__(self, host: str, puerto: int, usuario: str, password: str) -> None:
        self._mb = MailBox(host, puerto, timeout=TIMEOUT_SEGUNDOS, ssl_context=ssl.create_default_context())
        self._mb.login(usuario, password, initial_folder=None)
        self._carpeta: Optional[str] = None

    def _abrir(self, carpeta: str) -> None:
        if self._carpeta != carpeta:
            self._mb.folder.set(carpeta, readonly=True)
            self._carpeta = carpeta

    def uidvalidity(self, carpeta: str) -> int:
        return int(self._mb.folder.status(carpeta, ["UIDVALIDITY"])["UIDVALIDITY"])

    def uids(self, carpeta: str, desde: int = 1, hasta: Optional[int] = None) -> list[int]:
        """The UIDs between `desde` and `hasta` (open when None). `n:*` also answers the newest UID when n is above
        it, hence the filter."""
        self._abrir(carpeta)
        rango = f"UID {desde}:{hasta if hasta is not None else '*'}"
        return sorted(u for u in (int(x) for x in self._mb.uids(rango)) if u >= desde and (hasta is None or u <= hasta))

    def traer(self, carpeta: str, uids: list[int]) -> list[tuple[int, MailMessage]]:
        self._abrir(carpeta)
        por_uid = {int(m.uid): m for m in self._mb.fetch(AND(uid=[str(u) for u in uids]), mark_seen=False, bulk=True)}
        return [(u, por_uid[u]) for u in uids if u in por_uid]

    def cerrar(self) -> None:
        try:
            self._mb.logout()
        except Exception:  # noqa: BLE001 - closing a dead session must not hide the run's outcome
            pass


def conectar_imap(host: str, puerto: int, usuario: str, password: str) -> ConexionImap:
    return _ImapTools(host, puerto, usuario, password)


def _sin_password(error: Exception, password: str) -> str:
    texto = str(error) or type(error).__name__
    if password:
        texto = texto.replace(password, "***")
    return texto[:LARGO_ERROR]


def _cabecera(m: MailMessage, nombre: str) -> Optional[str]:
    valores = m.headers.get(nombre) or ()
    valor = " ".join(v.strip() for v in valores).strip()
    return valor[:998] or None


def _direcciones(valores: Iterable[str]) -> list[str]:
    return [v.strip().lower() for v in valores if v and v.strip()]


def _hilo(message_id: Optional[str], in_reply_to: Optional[str], referencias: Optional[str]) -> Optional[str]:
    if referencias:
        return referencias.split()[0][:998]
    return in_reply_to or message_id


def mensaje(buzon_id: int, carpeta: str, uidvalidity: int, uid: int, crudo: Any, entrante: bool) -> MailMensaje:
    """A stored message out of what the server answered (imap-tools' MailMessage, or the raw bytes)."""
    m = MailMessage.from_bytes(crudo) if isinstance(crudo, (bytes, bytearray)) else crudo
    message_id = _cabecera(m, "message-id")
    in_reply_to = _cabecera(m, "in-reply-to")
    referencias = _cabecera(m, "references")
    remitente = m.from_values
    fecha = m.date.astimezone(UTC) if m.date_str and m.date and m.date.tzinfo else None
    fila = MailMensaje(
        buzon_id=buzon_id,
        carpeta=carpeta,
        uidvalidity=uidvalidity,
        uid=uid,
        message_id=message_id,
        in_reply_to=in_reply_to,
        referencias=referencias,
        hilo_id=_hilo(message_id, in_reply_to, referencias),
        entrante=entrante,
        de=(m.from_ or "").strip().lower()[:320] or None,
        de_nombre=(remitente.name[:255] if remitente and remitente.name else None),
        para=_direcciones(m.to),
        cc=_direcciones(m.cc),
        asunto=(m.subject or "")[:998] or None,
        fecha=fecha,
        texto=(m.text or "")[:LARGO_CUERPO] or None,
        html=(m.html or "")[:LARGO_CUERPO] or None,
        tiene_adjuntos=bool(m.attachments),
    )
    fila.adjuntos_leidos = [
        MailAdjunto(
            indice=i, nombre=(a.filename or "")[:255] or None, tipo=(a.content_type or "")[:255] or None, tamano=a.size
        )
        for i, a in enumerate(m.attachments)
    ]
    return fila


def _estado(db: Session, buzon_id: int, carpeta: str) -> MailSyncEstado:
    estado = db.query(MailSyncEstado).filter_by(buzon_id=buzon_id, carpeta=carpeta).one_or_none()
    if estado is None:
        estado = MailSyncEstado(buzon_id=buzon_id, carpeta=carpeta)
        db.add(estado)
        db.flush()
    return estado


def guardar(db: Session, filas: list[MailMensaje]) -> int:
    """Store the messages not stored yet (same UID, or same Message-ID in that folder), all of one folder and
    UIDVALIDITY. Returns how many. A message without Message-ID can only be told apart by its UID: after a UIDVALIDITY
    change it is stored again (rare: servers renumber seldom and almost every mail carries a Message-ID)."""
    if not filas:
        return 0
    base = filas[0]
    mismos = db.query(MailMensaje).filter(MailMensaje.buzon_id == base.buzon_id, MailMensaje.carpeta == base.carpeta)
    vistos_uid = {
        u
        for (u,) in mismos.filter(
            MailMensaje.uidvalidity == base.uidvalidity, MailMensaje.uid.in_([f.uid for f in filas])
        ).with_entities(MailMensaje.uid)
    }
    ids = [f.message_id for f in filas if f.message_id]
    vistos_id = (
        {m for (m,) in mismos.filter(MailMensaje.message_id.in_(ids)).with_entities(MailMensaje.message_id)}
        if ids
        else set()
    )
    nuevos = 0
    for fila in filas:
        if fila.uid in vistos_uid or (fila.message_id and fila.message_id in vistos_id):
            continue
        if fila.message_id:
            vistos_id.add(fila.message_id)
        adjuntos = fila.adjuntos_leidos
        db.add(fila)
        db.flush()
        for a in adjuntos:
            a.mensaje_id = fila.id
            db.add(a)
        nuevos += 1
    return nuevos


def _leer(
    session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int, carpeta: str, uidvalidity: int, uids: list
) -> int:
    leidos = conexion.traer(carpeta, uids) if uids else []
    filas = [mensaje(buzon_id, carpeta, uidvalidity, uid, crudo, carpeta == INBOX) for uid, crudo in leidos]
    with session_factory() as db:
        nuevos = guardar(db, filas)
        db.commit()
    return nuevos


def _backfill(session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int, carpeta: str) -> int:
    """One night batch of the folder's history: the `LOTE_BACKFILL` UIDs right below the oldest one stored."""
    with session_factory() as db:
        estado = _estado(db, buzon_id, carpeta)
        hasta, uidvalidity, terminado = estado.backfill_hasta_uid, estado.uidvalidity, estado.backfill_terminado
    if terminado or not hasta or uidvalidity is None:
        return 0
    viejos = conexion.uids(carpeta, 1, hasta - 1) if hasta > 1 else []
    lote = viejos[-LOTE_BACKFILL:][::-1]  # newest of the old first
    nuevos = _leer(session_factory, conexion, buzon_id, carpeta, uidvalidity, lote)
    with session_factory() as db:
        estado = _estado(db, buzon_id, carpeta)
        if lote:
            estado.backfill_hasta_uid = min(lote)
        estado.backfill_terminado = not lote or min(lote) == viejos[0]
        db.commit()
    return nuevos


def _carpeta(session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int, carpeta: str) -> int:
    uidvalidity = conexion.uidvalidity(carpeta)
    with session_factory() as db:
        estado = _estado(db, buzon_id, carpeta)
        if estado.uidvalidity != uidvalidity:  # first run, or the server renumbered the folder
            estado.uidvalidity, estado.ultimo_uid = uidvalidity, None
            estado.backfill_hasta_uid, estado.backfill_terminado = None, False
        ultimo = estado.ultimo_uid
        db.commit()
    todos = conexion.uids(carpeta, (ultimo or 0) + 1)
    pendientes = [u for u in todos if ultimo is None or u > ultimo][-LOTE_NUEVOS:][::-1]  # newest first
    nuevos = _leer(session_factory, conexion, buzon_id, carpeta, uidvalidity, pendientes)
    with session_factory() as db:
        estado = _estado(db, buzon_id, carpeta)
        if pendientes:
            estado.ultimo_uid = max(pendientes)
            if ultimo is None:
                estado.backfill_hasta_uid = min(pendientes)
                estado.backfill_terminado = min(pendientes) == (todos[0] if todos else None)
        elif ultimo is None:
            estado.backfill_terminado = True  # an empty folder has no history to read
        estado.ultimo_sync, estado.ultimo_error = datetime.now(UTC), None
        db.commit()
    return nuevos


def _anotar_error(session_factory: SessionFactory, buzon_id: int, carpeta: str, error: str) -> None:
    with session_factory() as db:
        db.rollback()  # whatever the failed step left pending
        _estado(db, buzon_id, carpeta).ultimo_error = error
        db.commit()


def sincronizar(
    session_factory: SessionFactory,
    *,
    conectar: Callable[[str, int, str, str], ConexionImap] = conectar_imap,
    should_stop: Callable[[], bool] = lambda: False,
    backfill: bool = False,
) -> dict:
    """One pass over every active mailbox; with `backfill` (night) each folder also reads one batch of its history.
    Never raises for one mailbox: its error is kept on its folder state."""
    with session_factory() as db:
        buzones = [
            (b.id, b.imap_host, b.imap_puerto, b.usuario, b.password_cifrada, b.carpeta_enviados)
            for b in db.query(MailBuzon).filter(MailBuzon.activo.is_(True)).order_by(MailBuzon.id).all()
        ]
    cifrador = cifrador_mail()
    detalle = {"buzones": 0, "nuevos": 0, "historial": 0, "errores": 0}
    for buzon_id, host, puerto, usuario, token, enviados in buzones:
        if should_stop():
            break
        password = ""
        carpeta = INBOX
        try:
            password = cifrador.descifrar(token)
            conexion = conectar(host, puerto, usuario, password)
            try:
                for carpeta in [INBOX] + ([enviados] if enviados else []):
                    detalle["nuevos"] += _carpeta(session_factory, conexion, buzon_id, carpeta)
                    if backfill and not should_stop():
                        detalle["historial"] += _backfill(session_factory, conexion, buzon_id, carpeta)
            finally:
                conexion.cerrar()
            detalle["buzones"] += 1
        except Exception as e:  # noqa: BLE001 - one mailbox failing must not stop the others
            detalle["errores"] += 1
            error = _sin_password(e, password)
            logger.warning("mail.sync: buzón %s carpeta %s: %s", buzon_id, carpeta, type(e).__name__)
            _anotar_error(session_factory, buzon_id, carpeta, error)
    return detalle
