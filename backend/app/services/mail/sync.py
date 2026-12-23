"""Mail E2 (handoffs/mail-imap-plan.md §2): read every folder of every active mailbox into Pricing.

Every folder LIST answers is read (mail-todas-las-carpetas S1), INBOX first, then Sent, then the rest by name; a
folder flagged \\Noselect has no mail. Each folder keeps its own UIDVALIDITY and progress in `mail_sync_estado`, with
what LIST says of it (delimiter, flags, still on the server). The Sent folder holds sent mail; every other folder
holds received mail, with its read state mirrored both ways, except the Trash (deleted mail needs none). The night
backfill of a folder other than INBOX and Sent reads only the last `MAIL_BACKFILL_DIAS` days (S5). A mail moved in
Pricing waits in its destination (`UIDVALIDITY_MOVIENDO`) until its new UID is known; `_movimientos_trabados` finishes
what a request left (verify #2732).

Newest first: a folder's first run reads its newest `LOTE_NUEVOS` messages; what is older is the night backfill's
(`backfill_hasta_uid`, `backfill`). Every later run reads the UIDs above the newest one stored (`ultimo_uid`), oldest
of them first and at most `LOTE_NUEVOS`, so a burst bigger than one batch is read over the next runs and nothing in
between is skipped. The sync moves and deletes nothing on the server (the bulk actions do, `acciones`); its only write is
the read state (owner 15/12, both ways): each pass first flags \\Seen the mail opened in Pricing (`leido_pendiente`; a
failed write stays pending and is retried next pass), then mirrors the server's \\Seen on the newest `LOTE_LEIDOS` mail
of the folder, leaving alone the mail still pending, so a mail opened during the pass is never marked unread again.

The send stores its own copy of a sent mail (`envio.guardar_en_enviados`) through `guardar`, which takes a per-folder
lock: whichever of the send and the sync stores the message second finds it by UID or Message-ID. A pass that stores
new mail or changes a read state tells the open inboxes to reload (SSE `CANAL_SSE`, no mail data in the event;
`avisos` sends the id of a mail just read).

A new UIDVALIDITY (the server renumbered the folder) starts the folder over; a message already stored under the same
Message-ID in that folder is not stored again. The password is decrypted per mailbox right before the login and no
error kept here carries it. Database work happens in short sessions, never during a server call.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import ssl
import threading
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, timedelta
from typing import Any, Callable, Iterable, Iterator, Optional, Protocol

from imap_tools import AND, H, MailBox, MailMessage, MailMessageFlags
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.core.sse import sse_publish_any_process
from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailAdjunto, MailMensaje, MailSyncEstado
from app.services.mail import bandeja, conversaciones, vinculos
from app.services.mail.buzones import CARPETAS_ENVIADOS

logger = logging.getLogger(__name__)

CARPETA_SIN_SERVIDOR = "Enviados"  # a sent mail's copy when the mailbox has no known Sent folder yet
UIDVALIDITY_LOCAL = 0  # a sent mail's own copy before the server numbers it: no real folder has UIDVALIDITY 0
UIDVALIDITY_MOVIENDO = -1  # a mail moved in Pricing, waiting in its destination for its new UID: no real folder has it
SessionFactory = Callable[[], AbstractContextManager[Session]]
INBOX = "INBOX"
LOTE_NUEVOS = 50
LOTE_BACKFILL = 100  # per folder per run at night: ~3.000 per hour, so the history never floods the database
TIMEOUT_SEGUNDOS = 30
LARGO_CUERPO = 1_000_000  # characters of text and of HTML kept per message
LARGO_ERROR = 500
# Messages per IMAP FETCH: a batch of mail with big attachments is never held in the worker's memory all at once.
TANDA_FETCH = 5
LARGO_ID = 255  # Message-ID, In-Reply-To and the thread id are indexed: long enough for real ids, short for btree
LOTE_LEIDOS = 500  # newest INBOX mail whose \Seen is mirrored every pass: one UID FETCH (FLAGS), no bodies
LOTE_NO_LEIDOS = 5000  # plus every unread one (newest first), so old mail read elsewhere stops counting as unread
TANDA_FLAGS = 200  # UIDs per FETCH / STORE command line
CANAL_SSE = "mail:nuevo"
ESPERA_BORRADO = timedelta(minutes=10)  # a pending deletion younger than this may still be in its request
ESPERA_MOVIMIENTO = timedelta(minutes=10)  # a mail waiting in its destination this long: its request is over
ESPERA_MOVIDO = timedelta(hours=1)  # unclaimed this long, a moved row goes: the sync stores the server's copy
# pg_advisory_xact_lock(ns, key): the send's copy and the sync storing the same folder never interleave.
LOCK_NS_CARPETA = 0x6D61696C  # "mail"


class ConexionImap(Protocol):
    def uidvalidity(self, carpeta: str) -> int: ...

    def uids(self, carpeta: str, desde: int = 1, hasta: Optional[int] = None) -> list[int]: ...

    def traer(self, carpeta: str, uids: list[int]) -> Iterable[tuple[int, Any]]: ...

    def carpeta_enviados(self) -> Optional[str]: ...

    def listar(self) -> list[tuple[str, str, list[str]]]: ...  # LIST: (name, delimiter, flags) per folder

    def primer_uid_desde(self, carpeta: str, dia: date) -> Optional[int]: ...  # oldest UID with mail since `dia`

    def buscar_message_id(self, carpeta: str, message_id: str) -> list[int]: ...  # UID SEARCH HEADER Message-ID

    def vistos(self, carpeta: str, uids: list[int]) -> dict[int, bool]: ...

    def marcar_vistos(self, carpeta: str, uids: list[int]) -> None: ...

    def desmarcar_vistos(self, carpeta: str, uids: list[int]) -> None: ...

    def cerrar(self) -> None: ...


class SinUidplus(RuntimeError):
    """The server cannot expunge only some UIDs: nothing is expunged (a plain EXPUNGE purges every \\Deleted mail)."""

    def __init__(self) -> None:
        super().__init__("El servidor de mail no permite borrar solo estos mails (no tiene UIDPLUS): no se borró nada")


class CarpetaRenumerada(RuntimeError):
    """The folder's UIDVALIDITY in the read-write SELECT is not the one the mail was read under: its UIDs may now be
    other mail, so nothing is touched."""

    def __init__(self) -> None:
        super().__init__("La carpeta cambió en el servidor: esperá la próxima sincronización")


class CopiadoSinQuitar(RuntimeError):
    """Without MOVE: the COPY went through but the mail could not be removed from its folder. Retrying would copy it
    again, so the batch fails as is and says where the copy is."""

    def __init__(self, destino: str) -> None:
        super().__init__(
            f"Se copió a {destino} pero no se pudo quitar de su carpeta: revisalo en la web del servidor de mail"
        )


def _utf7_imap(nombre: str) -> str:
    """RFC 3501 §5.1.3 modified UTF-7: printable ASCII as is (`&` as `&-`), the rest as `&<base64 of UTF-16BE>-`."""
    salida, pendiente = [], []

    def volcar() -> None:
        if pendiente:
            crudo = "".join(pendiente).encode("utf-16-be")
            salida.append("&" + base64.b64encode(crudo).decode().rstrip("=").replace("/", ",") + "-")
            pendiente.clear()

    for ch in nombre:
        if 0x20 <= ord(ch) <= 0x7E:
            volcar()
            salida.append("&-" if ch == "&" else ch)
        else:
            pendiente.append(ch)
    volcar()
    return "".join(salida)


def nombre_imap(nombre: str) -> str:
    """A folder name as an IMAP quoted string (imap-tools hands names decoded; raw commands need them encoded)."""
    return '"' + _utf7_imap(nombre).replace("\\", "\\\\").replace('"', '\\"') + '"'


class Rechazado(RuntimeError):
    """The server answered NO or BAD: it did not do the command (unlike a dropped connection, which may have)."""


def _ok(respuesta: tuple, comando: str) -> None:
    estado = respuesta[0]
    if estado != "OK":
        raise Rechazado(f"{comando} {estado}")


_UID = re.compile(rb"UID (\d+)")
_COPYUID = re.compile(rb"COPYUID (\d+) ([\d:,]+) ([\d:,]+)")


def _conjunto(texto: bytes) -> list[int]:
    """An IMAP UID set ("4,7:9") in its order."""
    uids: list[int] = []
    for parte in texto.split(b","):
        desde, _, hasta = parte.partition(b":")
        a, b = int(desde), int(hasta or desde)
        uids.extend(range(a, b + 1) if a <= b else range(a, b - 1, -1))
    return uids


def copyuid(datos: Iterable[Any]) -> Optional[tuple[int, dict[int, int]]]:
    """UIDPLUS COPYUID out of a server answer: (the destination's UIDVALIDITY, {old UID: new UID}), or None."""
    for dato in datos or []:
        encontrado = _COPYUID.search(dato if isinstance(dato, bytes) else str(dato).encode())
        if encontrado:
            viejos, nuevos = _conjunto(encontrado.group(2)), _conjunto(encontrado.group(3))
            if len(viejos) == len(nuevos):
                return int(encontrado.group(1)), dict(zip(viejos, nuevos))
    return None


_FLAGS = re.compile(rb"FLAGS \(([^)]*)\)")


def uids_vistos(datos: Iterable[Any]) -> dict[int, bool]:
    """{uid: flagged \\Seen} out of a UID FETCH (FLAGS) answer: lines like `b'3 (UID 42 FLAGS (\\Seen))'`, either order."""
    vistos: dict[int, bool] = {}
    for linea in datos:
        if isinstance(linea, tuple):
            linea = linea[0]
        if not isinstance(linea, (bytes, bytearray)):
            continue
        uid, flags = _UID.search(linea), _FLAGS.search(linea)
        if uid and flags:
            vistos[int(uid.group(1))] = b"\\seen" in flags.group(1).lower().split()
    return vistos


class _ImapTools:
    """`ConexionImap` over imap-tools, implicit TLS (the mailbox schema only takes 993)."""

    def __init__(self, host: str, puerto: int, usuario: str, password: str) -> None:
        self._mb = MailBox(host, puerto, timeout=TIMEOUT_SEGUNDOS, ssl_context=ssl.create_default_context())
        try:
            self._mb.login(usuario, password, initial_folder=None)
        except Exception:
            self.cerrar()  # a wrong password must not leave a socket open every run
            raise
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

    def traer(self, carpeta: str, uids: list[int]) -> Iterator[tuple[int, MailMessage]]:
        """Yields as they arrive, `TANDA_FETCH` per FETCH: the caller keeps only the trimmed row of each one."""
        self._abrir(carpeta)
        pedidos = set(uids)
        for m in self._mb.fetch(AND(uid=[str(u) for u in uids]), mark_seen=False, bulk=TANDA_FETCH):
            if int(m.uid) in pedidos:
                yield int(m.uid), m

    def vistos(self, carpeta: str, uids: list[int]) -> dict[int, bool]:
        """{uid: flagged \\Seen} for the `uids` still on the server: one UID FETCH (FLAGS) per batch, no body."""
        self._abrir(carpeta)
        vistos: dict[int, bool] = {}
        for i in range(0, len(uids), TANDA_FLAGS):
            estado, datos = self._mb.client.uid("FETCH", ",".join(str(u) for u in uids[i : i + TANDA_FLAGS]), "(FLAGS)")
            if estado != "OK":
                raise RuntimeError(f"FETCH FLAGS {estado}")
            vistos.update(uids_vistos(datos))
        return vistos

    def _escribir(self, carpeta: str, uidvalidity: Optional[int] = None):
        """The folder opened read-write for one command; the next read opens it read-only again. With `uidvalidity`,
        the SELECT's own answer must carry it (no separate STATUS: nothing can renumber the folder in between)."""
        self._mb.folder.set(carpeta, readonly=False)
        self._carpeta = None
        cliente = self._mb.client
        if uidvalidity is not None:
            _, datos = cliente.response("UIDVALIDITY")
            valor = datos[0] if datos else None
            if valor is None or int(valor) != uidvalidity:
                raise CarpetaRenumerada()
        return cliente

    def _flags(self, carpeta: str, uids: list[int], cambio: str) -> None:
        cliente = self._escribir(carpeta)
        for i in range(0, len(uids), TANDA_FLAGS):
            tanda = ",".join(str(u) for u in uids[i : i + TANDA_FLAGS])
            _ok(cliente.uid("STORE", tanda, cambio, "(\\Seen)"), "STORE")

    def marcar_vistos(self, carpeta: str, uids: list[int]) -> None:
        """UID STORE +FLAGS.SILENT (\\Seen)."""
        self._flags(carpeta, uids, "+FLAGS.SILENT")

    def desmarcar_vistos(self, carpeta: str, uids: list[int]) -> None:
        """UID STORE -FLAGS.SILENT (\\Seen): marked unread in Pricing."""
        self._flags(carpeta, uids, "-FLAGS.SILENT")

    def carpetas(self) -> list[tuple[str, list[str]]]:
        return [(c.name, list(c.flags)) for c in self._mb.folder.list()]

    def listar(self) -> list[tuple[str, str, list[str]]]:
        return [(c.name, c.delim, list(c.flags)) for c in self._mb.folder.list()]

    def buscar_message_id(self, carpeta: str, message_id: str) -> list[int]:
        """UID SEARCH HEADER Message-ID: where a moved mail landed, when the regular pass cannot reach it."""
        self._abrir(carpeta)
        return sorted(int(x) for x in self._mb.uids(AND(header=H("Message-ID", message_id))))

    def primer_uid_desde(self, carpeta: str, dia: date) -> Optional[int]:
        """UID SEARCH SINCE: the oldest UID of the mail the server received from `dia` on."""
        self._abrir(carpeta)
        uids = [int(x) for x in self._mb.uids(AND(date_gte=dia))]
        return min(uids) if uids else None

    def _capacidades(self) -> set[str]:
        return {str(c).upper() for c in self._mb.client.capabilities}

    def mover(
        self, carpeta: str, uids: list[int], destino: str, uidvalidity: int
    ) -> Optional[tuple[int, dict[int, int]]]:
        """UID MOVE; without MOVE, UID COPY + \\Deleted + UID EXPUNGE of exactly these UIDs (needs UIDPLUS). Answers
        UIDPLUS COPYUID (the destination's UIDVALIDITY and each mail's new UID), None when the server does not say."""
        capacidades = self._capacidades()
        if "MOVE" not in capacidades and "UIDPLUS" not in capacidades:
            raise SinUidplus()
        cliente = self._escribir(carpeta, uidvalidity)
        cliente.response("COPYUID")  # drop an older answer's code
        tanda = ",".join(str(u) for u in uids)
        if "MOVE" in capacidades:
            _ok(cliente.uid("MOVE", tanda, nombre_imap(destino)), "MOVE")
            return self._copyuid(cliente)
        _ok(cliente.uid("COPY", tanda, nombre_imap(destino)), "COPY")
        copias = self._copyuid(cliente)
        try:
            _ok(cliente.uid("STORE", tanda, "+FLAGS.SILENT", "(\\Deleted)"), "STORE")
            _ok(cliente.uid("EXPUNGE", tanda), "EXPUNGE")
        except Exception:  # noqa: BLE001 - the copy exists: never retried as a new COPY
            raise CopiadoSinQuitar(destino) from None
        return copias

    @staticmethod
    def _copyuid(cliente: Any) -> Optional[tuple[int, dict[int, int]]]:
        """imaplib keeps a bracketed [COPYUID ...] code, untagged (MOVE, RFC 6851) or tagged (COPY), for
        response(); uid() itself answers only FETCH data."""
        _, codigos = cliente.response("COPYUID")
        return copyuid([b"COPYUID " + c for c in codigos or [] if isinstance(c, bytes)])

    def borrar(self, carpeta: str, uids: list[int], uidvalidity: int) -> None:
        """Gone for good: \\Deleted + UID EXPUNGE of exactly these UIDs. Never a plain EXPUNGE (needs UIDPLUS)."""
        if "UIDPLUS" not in self._capacidades():
            raise SinUidplus()
        cliente = self._escribir(carpeta, uidvalidity)
        tanda = ",".join(str(u) for u in uids)
        _ok(cliente.uid("STORE", tanda, "+FLAGS.SILENT", "(\\Deleted)"), "STORE")
        _ok(cliente.uid("EXPUNGE", tanda), "EXPUNGE")

    def carpeta_enviados(self) -> Optional[str]:
        """The Sent folder: the one flagged special-use \\Sent, else a usual name (`buzones.CARPETAS_ENVIADOS`)."""
        carpetas = list(self._mb.folder.list())
        for c in carpetas:
            if any(f.lower() == "\\sent" for f in c.flags):
                return c.name
        nombres = {c.name for c in carpetas}
        return next((n for n in CARPETAS_ENVIADOS if n in nombres), None)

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
    return valor or None


def _direcciones(valores: Iterable[str]) -> list[str]:
    return [v.strip().lower() for v in valores if v and v.strip()]


def _hilo(message_id: Optional[str], in_reply_to: Optional[str], referencias: Optional[str]) -> Optional[str]:
    if referencias:
        return referencias.split()[0][:LARGO_ID]
    return in_reply_to or message_id


def huella(m: MailMessage, tamano: int) -> Optional[str]:
    """What tells a mail without Message-ID apart once it moved under a new UID: its From, To, Cc, Date and Subject
    headers and its size, the same wherever the server keeps it. None when the headers cannot be read."""
    try:
        partes = [_cabecera(m, h) or "" for h in ("from", "to", "cc", "date", "subject")]
    except Exception:  # noqa: BLE001 - a malformed mail is stored without it, never blocks its folder
        return None
    partes.append(str(tamano))
    return hashlib.sha256("\x00".join(partes).encode("utf-8", "replace")).hexdigest()


def mensaje(buzon_id: int, carpeta: str, uidvalidity: int, uid: int, crudo: Any, entrante: bool) -> MailMensaje:
    """A stored message out of what the server answered (imap-tools' MailMessage, or the raw bytes)."""
    m = MailMessage.from_bytes(crudo) if isinstance(crudo, (bytes, bytearray)) else crudo
    # The server's RFC822.SIZE (what imap-tools fetched), or the raw bytes' length: never the mail rebuilt.
    tamano = len(crudo) if isinstance(crudo, (bytes, bytearray)) else (getattr(m, "size_rfc822", 0) or 0)
    message_id = (_cabecera(m, "message-id") or "")[:LARGO_ID] or None
    in_reply_to = (_cabecera(m, "in-reply-to") or "")[:LARGO_ID] or None
    referencias = _cabecera(m, "references")
    remitente = m.from_values
    fecha = m.date.astimezone(UTC) if m.date_str and m.date and m.date.tzinfo else None
    de = (m.from_ or "").strip().lower()[:320] or None
    para, cc = _direcciones(m.to), _direcciones(m.cc)
    fila = MailMensaje(
        huella=huella(m, tamano),
        buzon_id=buzon_id,
        carpeta=carpeta,
        uidvalidity=uidvalidity,
        uid=uid,
        message_id=message_id,
        in_reply_to=in_reply_to,
        referencias=referencias,
        hilo_id=_hilo(message_id, in_reply_to, referencias),
        entrante=entrante,
        de=de,
        contraparte=(de if entrante else next(iter(para + cc), None)),
        de_nombre=(remitente.name[:255] if remitente and remitente.name else None),
        para=para,
        cc=cc,
        bcc=(None if entrante else _direcciones(m.bcc) or None),
        asunto=(m.subject or "")[:998] or None,
        fecha=fecha,
        texto=(m.text or "")[:LARGO_CUERPO] or None,
        html=(m.html or "")[:LARGO_CUERPO] or None,
        tiene_adjuntos=bool(m.attachments),
        leido=(not entrante) or MailMessageFlags.SEEN in (m.flags or ()),
    )
    fila.adjuntos_leidos = [
        MailAdjunto(
            indice=i, nombre=(a.filename or "")[:255] or None, tipo=(a.content_type or "")[:255] or None, tamano=a.size
        )
        for i, a in enumerate(m.attachments)
    ]
    return fila


# Logins per mailbox (verify #2736 c): the `mail.idle` watcher keeps one IDLE connection; every sync pass of the
# worker (the 2-minute one, the IDLE-triggered or 20-second INBOX one) holds `candado(buzon_id)` while logged in, so
# the worker never has more than IDLE + 1. Bulk actions, attachments and the Sent copy log in from the API, briefly.
ESPERA_CANDADO = 120  # seconds the INBOX pass waits for the mailbox's full pass to end
_candados: dict[int, threading.Lock] = {}
_candados_guardia = threading.Lock()
# What servers answer when there are too many connections (Dovecot "[LIMIT]", others' wording).
LIMITES = ("[limit]", "too many", "maximum number of connections", "connection limit")
_limitados: set[int] = set()
_sin_login: set[int] = set()


def candado(buzon_id: int) -> threading.Lock:
    """The mailbox's sync lock in this process."""
    with _candados_guardia:
        return _candados.setdefault(buzon_id, threading.Lock())


def es_limite(error: Exception) -> bool:
    texto = str(error).lower()
    return any(marca in texto for marca in LIMITES)


def marcar_limite(buzon_id: int) -> None:
    """A sync login refused for too many connections: `mail.idle` degrades that mailbox's IDLE and frees its slot."""
    with _candados_guardia:
        _limitados.add(buzon_id)


def es_login_rechazado(error: Exception) -> bool:
    """Wrong password or blocked account: retrying fast would trip the server's brute-force guard."""
    from imap_tools.errors import MailboxLoginError

    texto = str(error).lower()
    return isinstance(error, MailboxLoginError) or "authenticationfailed" in texto or "[auth" in texto


def marcar_sin_login(buzon_id: int) -> None:
    """A sync login rejected (password): `mail.idle` stops that mailbox's 20-second passes (fail2ban)."""
    with _candados_guardia:
        _sin_login.add(buzon_id)


def tomar_sin_login() -> set[int]:
    with _candados_guardia:
        rechazados = set(_sin_login)
        _sin_login.clear()
    return rechazados


def tomar_limitados() -> set[int]:
    with _candados_guardia:
        limitados = set(_limitados)
        _limitados.clear()
    return limitados


def _estado(db: Session, buzon_id: int, carpeta: str, *, para_actualizar: bool = False) -> MailSyncEstado:
    """The folder's state row (created when missing); `para_actualizar` locks it (FOR UPDATE) to advance it."""
    consulta = db.query(MailSyncEstado).filter_by(buzon_id=buzon_id, carpeta=carpeta)
    estado = (consulta.with_for_update() if para_actualizar else consulta).one_or_none()
    if estado is None:
        estado = MailSyncEstado(buzon_id=buzon_id, carpeta=carpeta)
        db.add(estado)
        db.flush()
    return estado


PAPELERAS = (
    "INBOX.Trash",
    "Trash",
    "INBOX.Papelera",
    "Papelera",
    "INBOX.Deleted Items",
    "Deleted Items",
    "INBOX.Deleted Messages",
    "Deleted Messages",
)


def papelera(carpetas: list[tuple[str, list[str]]]) -> Optional[str]:
    """The Trash: the folder flagged special-use \\Trash, else a usual name."""
    for nombre, flags in carpetas:
        if any(f.lower() == "\\trash" for f in flags):
            return nombre
    nombres = {nombre for nombre, _ in carpetas}
    return next((n for n in PAPELERAS if n in nombres), None)


def bloquear_carpeta(db: Session, buzon_id: int, carpeta: str) -> None:
    """Until the transaction ends, only this session stores into the folder (Postgres; a no-op elsewhere)."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:ns, hashtext(:clave))"),
            {"ns": LOCK_NS_CARPETA, "clave": f"{buzon_id}:{carpeta}"},
        )


def bloquear_carpetas(db: Session, buzon_id: int, *carpetas: str) -> None:
    """The locks of several folders, always in the same order (by name), so two sessions never wait on each other."""
    for carpeta in sorted(set(carpetas)):
        bloquear_carpeta(db, buzon_id, carpeta)


def guardar(db: Session, filas: list[MailMensaje]) -> int:
    """Store the messages not stored yet (same UID, or same Message-ID in that folder), all of one folder and
    UIDVALIDITY. Returns how many. A message without Message-ID can only be told apart by its UID: after a UIDVALIDITY
    change it is stored again (rare: servers renumber seldom and almost every mail carries a Message-ID)."""
    if not filas:
        return 0
    base = filas[0]
    # Sent mail: a copy the send kept under CARPETA_SIN_SERVIDOR (no Sent folder known then) is taken over too.
    carpetas = [base.carpeta]
    if not base.entrante and base.carpeta != CARPETA_SIN_SERVIDOR:
        carpetas.append(CARPETA_SIN_SERVIDOR)
    bloquear_carpetas(db, base.buzon_id, *carpetas)
    mismos = db.query(MailMensaje).filter(MailMensaje.buzon_id == base.buzon_id, MailMensaje.carpeta == base.carpeta)
    vistos_uid = {
        u
        for (u,) in mismos.filter(
            MailMensaje.uidvalidity == base.uidvalidity, MailMensaje.uid.in_([f.uid for f in filas])
        ).with_entities(MailMensaje.uid)
    }
    ids = [f.message_id for f in filas if f.message_id]
    # Already stored under its Message-ID: {message_id: (row id, its uidvalidity, its folder)}.
    vistos_id = (
        {
            m: (i, v, c)
            for (i, m, v, c) in db.query(
                MailMensaje.id, MailMensaje.message_id, MailMensaje.uidvalidity, MailMensaje.carpeta
            )
            .filter(
                MailMensaje.buzon_id == base.buzon_id,
                MailMensaje.carpeta.in_(carpetas),
                MailMensaje.message_id.in_(ids),
            )
            # Last wins: this folder's row over a send's waiting copy, and a row moved here waiting for its UID over a
            # copy already here, so the moved one is always taken over (GGA).
            .order_by(MailMensaje.carpeta == base.carpeta, MailMensaje.uidvalidity == UIDVALIDITY_MOVIENDO)
        }
        if ids
        else {}
    )
    # Moved in Pricing without a known new UID and without Message-ID: waiting here, told apart by `huella`.
    huellas = [f.huella for f in filas if not f.message_id and f.huella]
    esperando = (
        {
            h: i
            for (i, h) in mismos.filter(
                MailMensaje.uidvalidity == UIDVALIDITY_MOVIENDO,
                MailMensaje.message_id.is_(None),
                MailMensaje.huella.in_(huellas),
            ).with_entities(MailMensaje.id, MailMensaje.huella)
        }
        if huellas
        else {}
    )
    nuevos: list[MailMensaje] = []
    for fila in filas:
        if fila.uid in vistos_uid:
            continue
        if not fila.message_id and fila.huella in esperando:
            db.query(MailMensaje).filter(MailMensaje.id == esperando.pop(fila.huella)).update(
                {
                    MailMensaje.uidvalidity: fila.uidvalidity,
                    MailMensaje.uid: fila.uid,
                    MailMensaje.movido_desde: None,
                    MailMensaje.movido_at: None,
                }
            )
            continue
        if fila.message_id and fila.message_id in vistos_id:
            fila_id, uidvalidity, carpeta = vistos_id[fila.message_id]
            # The server renumbered the folder, or this is the send's own copy (`envio.UIDVALIDITY_LOCAL`): follow the
            # server, so attachments still load. The send's copy never replaces the server's numbers.
            if fila.uidvalidity != UIDVALIDITY_LOCAL and (uidvalidity != fila.uidvalidity or carpeta != fila.carpeta):
                db.query(MailMensaje).filter(MailMensaje.id == fila_id).update(
                    {
                        MailMensaje.carpeta: fila.carpeta,
                        MailMensaje.uidvalidity: fila.uidvalidity,
                        MailMensaje.uid: fila.uid,
                        MailMensaje.movido_desde: None,
                        MailMensaje.movido_at: None,
                    }
                )
                vistos_id[fila.message_id] = (fila_id, fila.uidvalidity, fila.carpeta)
            continue
        adjuntos = fila.adjuntos_leidos
        try:
            with db.begin_nested():  # one message that cannot be stored must not block its whole folder
                db.add(fila)
                db.flush()
                for a in adjuntos:
                    a.mensaje_id = fila.id
                    db.add(a)
                db.flush()
        except Exception as e:  # noqa: BLE001 - skipped and logged by type; the folder keeps advancing
            logger.warning("mail.sync: buzón %s uid %s no se guardó: %s", fila.buzon_id, fila.uid, type(e).__name__)
            continue
        if fila.message_id:
            vistos_id[fila.message_id] = (fila.id, fila.uidvalidity, fila.carpeta)
        nuevos.append(fila)
    if nuevos:
        _enlazar(db, base.buzon_id, nuevos)
    return len(nuevos)


def bloquear_conversaciones(db: Session, buzon_id: int) -> None:
    """The mailbox's conversations: taken after its folders' locks, always last."""
    bloquear_carpeta(db, buzon_id, "//conversaciones")  # no server folder is named so


def _enlazar(db: Session, buzon_id: int, nuevos: list[MailMensaje]) -> None:
    """Join the new mail to its conversations. A failure never loses the mail: it stays in the conversation of its
    `hilo_id`."""
    try:
        with db.begin_nested():
            bloquear_conversaciones(db, buzon_id)
            conversaciones.enlazar(db, buzon_id, nuevos)
    except Exception as e:  # noqa: BLE001 - logged by type; `mail_conversaciones_recalcular` joins it later
        logger.warning("mail.sync: buzón %s, %s mails sin conversación: %s", buzon_id, len(nuevos), type(e).__name__)


def _leer(
    session_factory: SessionFactory,
    conexion: ConexionImap,
    buzon_id: int,
    carpeta: str,
    uidvalidity: int,
    uids: list,
    entrante: bool,
) -> int:
    leidos = conexion.traer(carpeta, uids) if uids else []
    filas = [mensaje(buzon_id, carpeta, uidvalidity, uid, crudo, entrante) for uid, crudo in leidos]
    with session_factory() as db:
        nuevos = guardar(db, filas)
        db.commit()
    return nuevos


def _backfill(
    session_factory: SessionFactory,
    conexion: ConexionImap,
    buzon_id: int,
    carpeta: str,
    entrante: bool,
    *,
    ventana: bool,
) -> int:
    """One night batch of the folder's history: the `LOTE_BACKFILL` UIDs right below the oldest one stored. With
    `ventana` (a folder other than INBOX and Sent) only the mail of the last `MAIL_BACKFILL_DIAS` days."""
    with session_factory() as db:
        estado = _estado(db, buzon_id, carpeta)
        hasta, uidvalidity, terminado = estado.backfill_hasta_uid, estado.uidvalidity, estado.backfill_terminado
        db.commit()
    if terminado or not hasta or uidvalidity is None:
        return 0
    desde = 1
    if ventana:
        dia = datetime.now(UTC).date() - timedelta(days=settings.MAIL_BACKFILL_DIAS)
        desde = conexion.primer_uid_desde(carpeta, dia) or hasta  # nothing since then: the history is done
    viejos = conexion.uids(carpeta, desde, hasta - 1) if hasta > desde else []
    lote = viejos[-LOTE_BACKFILL:][::-1]  # newest of the old first
    nuevos = _leer(session_factory, conexion, buzon_id, carpeta, uidvalidity, lote, entrante)
    with session_factory() as db:
        estado = _estado(db, buzon_id, carpeta)
        if lote:
            estado.backfill_hasta_uid = min(lote)
        estado.backfill_terminado = not lote or min(lote) == viejos[0]
        db.commit()
    return nuevos


def _carpeta(
    session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int, carpeta: str, entrante: bool
) -> int:
    uidvalidity = conexion.uidvalidity(carpeta)
    with session_factory() as db:
        estado = _estado(db, buzon_id, carpeta)
        if estado.uidvalidity != uidvalidity:  # first run, or the server renumbered the folder
            estado.uidvalidity, estado.ultimo_uid = uidvalidity, None
            estado.backfill_hasta_uid, estado.backfill_terminado = None, False
        ultimo = estado.ultimo_uid
        db.commit()
    todos = conexion.uids(carpeta, (ultimo or 0) + 1)
    if ultimo is None:
        pendientes = todos[-LOTE_NUEVOS:][::-1]  # first run: the newest, newest first; the rest is the backfill's
    else:
        pendientes = [u for u in todos if u > ultimo][:LOTE_NUEVOS]  # oldest first: a burst is never skipped
    nuevos = _leer(session_factory, conexion, buzon_id, carpeta, uidvalidity, pendientes, entrante)
    with session_factory() as db:
        # Read and advanced under the folder's lock and the row's: two passes never step it back (verify #2736 d).
        bloquear_carpeta(db, buzon_id, carpeta)
        estado = _estado(db, buzon_id, carpeta, para_actualizar=True)
        if pendientes:
            # Never backwards: the IDLE pass and the 2-minute pass may read the same folder at once.
            igual = estado.uidvalidity == uidvalidity and estado.ultimo_uid is not None
            estado.ultimo_uid = max(max(pendientes), estado.ultimo_uid) if igual else max(pendientes)
            if ultimo is None:
                estado.backfill_hasta_uid = min(pendientes)
                estado.backfill_terminado = min(pendientes) == (todos[0] if todos else None)
        elif ultimo is None:
            estado.backfill_terminado = True  # an empty folder has no history to read
        estado.ultimo_sync, estado.ultimo_error = datetime.now(UTC), None
        db.commit()
    return nuevos


def _leidos(session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int, carpeta: str) -> int:
    """The read state, both ways. First what Pricing changed (opened, or marked read / unread in bulk) is written to the
    server: \\Seen set or cleared (a failure is logged and retried next pass). Then the server's \\Seen is copied for the newest `LOTE_LEIDOS` mail and for every mail
    still unread here (up to `LOTE_NO_LEIDOS`), never over a mail still pending: one opened while this pass runs stays
    read. Unread mail the server no longer has (deleted, or under an older UIDVALIDITY) stops counting as unread.
    `sincronizar` keeps a failure here from stopping the mailbox's other folders. Returns how many changed."""
    uidvalidity = conexion.uidvalidity(carpeta)
    de_la_carpeta = (
        MailMensaje.buzon_id == buzon_id,
        MailMensaje.carpeta == carpeta,
        MailMensaje.uidvalidity == uidvalidity,
    )
    with session_factory() as db:
        pendientes = (
            db.query(MailMensaje.id, MailMensaje.uid, MailMensaje.leido)
            .filter(*de_la_carpeta, MailMensaje.leido_pendiente)
            .all()
        )
        db.commit()
    for valor, escribir in ((True, conexion.marcar_vistos), (False, conexion.desmarcar_vistos)):
        lote = [(i, u) for i, u, leido in pendientes if leido is valor]
        if not lote:
            continue
        try:
            escribir(carpeta, sorted(u for _, u in lote))
        except Exception as e:  # noqa: BLE001 - Pricing keeps the state and the mail pending: retried next pass
            logger.warning(
                "mail.sync: buzón %s: no se escribieron %d leídos: %s", buzon_id, len(lote), type(e).__name__
            )
            continue
        with session_factory() as db:
            # Only if it still holds what was written: a mail flipped meanwhile stays pending for the next pass.
            db.execute(
                update(MailMensaje)
                .where(MailMensaje.id.in_([i for i, _ in lote]), MailMensaje.leido.is_(valor))
                .values(leido_pendiente=False)
                .execution_options(synchronize_session=False)
            )
            db.commit()
    with session_factory() as db:
        base = db.query(MailMensaje.id, MailMensaje.uid, MailMensaje.leido).filter(
            *de_la_carpeta, MailMensaje.leido_pendiente.is_(False)
        )
        nuevos = base.order_by(MailMensaje.uid.desc()).limit(LOTE_LEIDOS).all()
        no_leidos = (
            base.filter(MailMensaje.leido.is_(False)).order_by(MailMensaje.uid.desc()).limit(LOTE_NO_LEIDOS).all()
        )
        db.commit()
    filas = list({f.id: f for f in nuevos + no_leidos}.values())
    if not filas:
        return 0
    try:
        vistos = conexion.vistos(carpeta, sorted(u for _, u, _ in filas))
        faltan = {u for _, u, _ in filas if u not in vistos}
        # Missing from FETCH (FLAGS) proves nothing: gone only when the folder's UID SEARCH (same UIDVALIDITY, same
        # session) no longer lists it.
        borrados = faltan - set(conexion.uids(carpeta)) if faltan else set()
    except Exception as e:  # noqa: BLE001 - the read state waits for the next pass; the other folders are read
        logger.warning("mail.sync: buzón %s: no se leyeron los leídos: %s", buzon_id, type(e).__name__)
        return 0
    cambios = {True: [], False: []}
    for fila_id, uid, leido in filas:
        if uid in vistos:
            seen = vistos[uid]
        elif uid in borrados:  # deleted on the server (often spam never opened): stops counting as unread
            seen = True
        else:
            continue  # not confirmed gone: the read state stays as it is
        if seen != leido:
            cambios[seen].append(fila_id)
    cambiados = 0
    with session_factory() as db:
        # Unread mail left under an older UIDVALIDITY cannot be asked about any more: it stops counting as unread.
        # Never a row with no server UID yet (a moved one waiting here, a send's copy): verify #2732 (c).
        cambiados += db.execute(
            update(MailMensaje)
            .where(
                MailMensaje.buzon_id == buzon_id,
                MailMensaje.carpeta == carpeta,
                MailMensaje.uidvalidity > 0,
                MailMensaje.uidvalidity != uidvalidity,
                MailMensaje.leido.is_(False),
                MailMensaje.leido_pendiente.is_(False),
            )
            .values(leido=True)
            .execution_options(synchronize_session=False)
        ).rowcount
        for leido, ids in cambios.items():
            if ids:
                cambiados += db.execute(
                    update(MailMensaje)
                    .where(MailMensaje.id.in_(ids), MailMensaje.leido_pendiente.is_(False))
                    .values(leido=leido)
                    .execution_options(synchronize_session=False)
                ).rowcount
        db.commit()
    return cambiados


def _borrados_pendientes(session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int, carpeta: str) -> int:
    """Deletions logged "pendiente" whose request failed after the server acted (verify #2727): older than
    `ESPERA_BORRADO`, so a running request is left alone. Gone from the folder (same UIDVALIDITY, UID SEARCH): the log
    is confirmed and the row removed. Still there: it never happened, the log is dropped. Returns rows removed."""
    from app.models.mail_borrado import MailBorrado  # the module imports this one

    uidvalidity = conexion.uidvalidity(carpeta)
    limite = datetime.now(UTC) - ESPERA_BORRADO
    with session_factory() as db:
        pendientes = (
            db.query(MailBorrado.id, MailBorrado.uid)
            .filter(
                MailBorrado.buzon_id == buzon_id,
                MailBorrado.carpeta == carpeta,
                MailBorrado.uidvalidity == uidvalidity,
                MailBorrado.estado == "pendiente",
                MailBorrado.borrado_at < limite,
            )
            .all()
        )
        db.commit()
    if not pendientes:
        return 0
    presentes = set(conexion.uids(carpeta))
    borrados = [(i, u) for i, u in pendientes if u not in presentes]
    nunca = [i for i, u in pendientes if u in presentes]
    with session_factory() as db:
        bloquear_carpeta(db, buzon_id, carpeta)
        if nunca:
            db.query(MailBorrado).filter(MailBorrado.id.in_(nunca)).delete(synchronize_session=False)
        quitados = 0
        if borrados:
            db.query(MailBorrado).filter(MailBorrado.id.in_([i for i, _ in borrados])).update(
                {MailBorrado.estado: "confirmado"}, synchronize_session=False
            )
            filas = db.query(MailMensaje.id).filter(
                MailMensaje.buzon_id == buzon_id,
                MailMensaje.carpeta == carpeta,
                MailMensaje.uidvalidity == uidvalidity,
                MailMensaje.uid.in_([u for _, u in borrados]),
            )
            ids = [i for (i,) in filas]
            if ids:
                db.query(MailAdjunto).filter(MailAdjunto.mensaje_id.in_(ids)).delete(synchronize_session=False)
                quitados = db.query(MailMensaje).filter(MailMensaje.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
    return quitados


def _anotar_error(session_factory: SessionFactory, buzon_id: int, carpeta: str, error: str) -> None:
    try:
        with session_factory() as db:
            db.rollback()  # whatever the failed step left pending
            _estado(db, buzon_id, carpeta).ultimo_error = error
            db.commit()
    except Exception as e:  # noqa: BLE001 - failing to note an error must not stop the other mailboxes
        logger.warning("mail.sync: no se pudo anotar el error del buzón %s: %s", buzon_id, type(e).__name__)


def fusionar(db: Session, fila: MailMensaje, otra: MailMensaje) -> None:
    """Two rows of one mail (a moved one and the one a sync stored meanwhile): `otra` stays with Pricing's read state
    and links of `fila`, and `fila` goes, so the mail is never there twice."""
    otra.leido, otra.leido_pendiente = fila.leido, fila.leido_pendiente
    if fila.vinculo_por and (otra.vinculo_por is None or fila.vinculo_por == "manual"):
        otra.cliente_cust_id, otra.proveedor_id, otra.vinculo_por = (
            fila.cliente_cust_id, fila.proveedor_id, fila.vinculo_por,
        )  # fmt: skip
    db.query(MailAdjunto).filter(MailAdjunto.mensaje_id == fila.id).delete(synchronize_session=False)
    db.delete(fila)


def _tomar(db: Session, fila_id: int, reclamo: datetime) -> Optional[MailMensaje]:
    """The waiting row, only if no request refreshed its claim since the sweep read it (compare-and-set)."""
    return (
        db.query(MailMensaje)
        .filter(
            MailMensaje.id == fila_id,
            MailMensaje.uidvalidity == UIDVALIDITY_MOVIENDO,
            MailMensaje.movido_at == reclamo,
        )
        .with_for_update()
        .one_or_none()
    )


def _volver(session_factory: SessionFactory, buzon_id: int, fila_id: int, reclamo: datetime) -> bool:
    """A move the server never did: the row goes back to its old folder and UID (still there), received again if it
    was. If that folder's sync stored the mail again meanwhile, the two rows become one."""
    with session_factory() as db:
        vista = db.get(MailMensaje, fila_id)
        if vista is None or not vista.movido_desde:
            db.commit()
            return False
        d, destino = vista.movido_desde, vista.carpeta
        bloquear_carpetas(db, buzon_id, d["carpeta"], destino)
        fila = _tomar(db, fila_id, reclamo)
        if fila is None:
            db.commit()
            return False
        otra = (
            db.query(MailMensaje)
            .filter(
                MailMensaje.buzon_id == buzon_id,
                MailMensaje.carpeta == d["carpeta"],
                MailMensaje.uidvalidity == d["uidvalidity"],
                MailMensaje.uid == d["uid"],
            )
            .first()
        )
        if otra is not None:
            fusionar(db, fila, otra)
        else:
            fila.carpeta, fila.uidvalidity, fila.uid = d["carpeta"], d["uidvalidity"], d["uid"]
            fila.entrante = d.get("entrante", fila.entrante)
            fila.movido_desde, fila.movido_at = None, None
        db.commit()
    return True


def _alcanzar(
    session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int, fila_id: int, reclamo: datetime
) -> bool:
    """A move the server did, whose mail the destination's regular pass cannot reach (below `ultimo_uid`): found by
    its Message-ID (UID SEARCH) and fetched, so `guardar` takes the waiting row over; if another row already holds
    it, the two become one. False when the destination does not have it (yet)."""
    with session_factory() as db:
        vista = db.get(MailMensaje, fila_id)
        destino, message_id, entrante = vista.carpeta, vista.message_id, vista.entrante
        db.commit()
    if not message_id:
        return False
    uids = conexion.buscar_message_id(destino, message_id)
    if not uids:
        return False
    validez = conexion.uidvalidity(destino)
    with session_factory() as db:
        guardados = {
            u
            for (u,) in db.query(MailMensaje.uid).filter(
                MailMensaje.buzon_id == buzon_id,
                MailMensaje.carpeta == destino,
                MailMensaje.uidvalidity == validez,
                MailMensaje.uid.in_(uids),
            )
        }
        db.commit()
    faltan = [u for u in uids if u not in guardados]
    if faltan:
        _leer(session_factory, conexion, buzon_id, destino, validez, faltan, entrante)  # takes the waiting row over
    with session_factory() as db:
        bloquear_carpetas(db, buzon_id, destino)
        fila = _tomar(db, fila_id, reclamo)
        if fila is not None:  # every copy was already stored under another row
            otra = (
                db.query(MailMensaje)
                .filter(
                    MailMensaje.buzon_id == buzon_id,
                    MailMensaje.carpeta == destino,
                    MailMensaje.uidvalidity == validez,
                    MailMensaje.uid.in_(uids),
                )
                .first()
            )
            if otra is not None:
                fusionar(db, fila, otra)
        db.commit()
    return True


def _movimientos_trabados(session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int) -> int:
    """Mail waiting in a destination (`UIDVALIDITY_MOVIENDO`) whose request is over: its claim (`movido_at`, refreshed
    before each server call) is older than `ESPERA_MOVIMIENTO`. Every step is a compare-and-set on that claim, so an
    in-flight move is never touched (verify #2732 d).
    - Its UID still in the old folder (same UIDVALIDITY): the server never moved it, it goes back.
    - Gone from there: the server moved it; found in the destination by Message-ID it is fetched and taken over.
    - Neither, after `ESPERA_MOVIDO`: the row goes and the destination's sync stores the server's copy.
    A row is never reset to a UID the server no longer has. Returns how many changed."""
    ahora = datetime.now(UTC)
    with session_factory() as db:
        esperando = (
            db.query(MailMensaje.id, MailMensaje.movido_desde, MailMensaje.movido_at)
            .filter(
                MailMensaje.buzon_id == buzon_id,
                MailMensaje.uidvalidity == UIDVALIDITY_MOVIENDO,
                MailMensaje.movido_at.isnot(None),
                MailMensaje.movido_at < ahora - ESPERA_MOVIMIENTO,
            )
            .all()
        )
        db.commit()
    cambios = 0
    for fila_id, d, reclamo in esperando:
        try:
            d = d or {}
            en_origen = bool(d) and conexion.uidvalidity(d["carpeta"]) == d["uidvalidity"]
            en_origen = en_origen and d["uid"] in conexion.uids(d["carpeta"], d["uid"], d["uid"])
        except Exception as e:  # noqa: BLE001 - the old folder is gone or does not answer: nothing goes back there
            logger.warning("mail.sync: buzón %s: movimiento trabado: %s", buzon_id, type(e).__name__)
            en_origen = False
        try:
            if en_origen:
                cambios += _volver(session_factory, buzon_id, fila_id, reclamo)
                continue
            if _alcanzar(session_factory, conexion, buzon_id, fila_id, reclamo):
                cambios += 1
                continue
        except Exception as e:  # noqa: BLE001 - retried next pass
            logger.warning("mail.sync: buzón %s: movimiento trabado: %s", buzon_id, type(e).__name__)
            continue
        if (reclamo if reclamo.tzinfo else reclamo.replace(tzinfo=UTC)) < ahora - ESPERA_MOVIDO:  # SQLite: naive
            with session_factory() as db:
                fila = _tomar(db, fila_id, reclamo)
                if fila is not None:
                    db.query(MailAdjunto).filter(MailAdjunto.mensaje_id == fila.id).delete(synchronize_session=False)
                    db.delete(fila)
                    cambios += 1
                db.commit()
    return cambios


SIN_CORREO = {"\\noselect", "\\nonexistent"}  # LIST flags of a folder that holds no mail


def _carpetas(
    session_factory: SessionFactory, conexion: ConexionImap, buzon_id: int, enviados: Optional[str]
) -> tuple[list[str], Optional[str]]:
    """The folders to read, INBOX first, then Sent, then the rest by name, and the Trash. What LIST says of each one is
    kept on its state row; a folder no longer listed stays with its mail, hidden (`en_servidor` false)."""
    lista = [(n, d, f) for n, d, f in conexion.listar() if not {x.lower() for x in f} & SIN_CORREO]
    with session_factory() as db:
        for nombre, delimitador, atributos in lista:
            estado = _estado(db, buzon_id, nombre)
            estado.delimitador, estado.atributos, estado.en_servidor = delimitador, list(atributos), True
        listadas = [n for n, _, _ in lista]
        db.query(MailSyncEstado).filter(
            MailSyncEstado.buzon_id == buzon_id, MailSyncEstado.carpeta.notin_(listadas)
        ).update({MailSyncEstado.en_servidor: False}, synchronize_session=False)
        db.commit()
    primeras = [INBOX] + ([enviados] if enviados and enviados != INBOX else [])
    orden = [c for c in primeras if c in listadas] + sorted(n for n in listadas if n not in primeras)
    return orden, papelera([(n, f) for n, _, f in lista])


def _guardar_enviados(session_factory: SessionFactory, buzon_id: int, carpeta: str) -> None:
    with session_factory() as db:
        buzon = db.get(MailBuzon, buzon_id)
        if buzon is not None and not buzon.carpeta_enviados:
            buzon.carpeta_enviados = carpeta
            db.commit()


def _una_carpeta(
    session_factory: SessionFactory,
    conexion: ConexionImap,
    buzon_id: int,
    carpeta: str,
    enviados: Optional[str],
    backfill: bool,
    detalle: dict,
    tacho: Optional[str] = None,
) -> int:
    """One folder's pass: its new mail, its pending deletions, its read state and, at night, a batch of its history.
    Returns what changed in it (new mail and read states)."""
    entrante = carpeta != enviados  # the Sent folder holds sent mail; every other, received
    cambios = _carpeta(session_factory, conexion, buzon_id, carpeta, entrante)
    detalle["nuevos"] += cambios
    try:
        cambios += _borrados_pendientes(session_factory, conexion, buzon_id, carpeta)
    except Exception as e:  # noqa: BLE001 - settled on a later pass
        logger.warning("mail.sync: buzón %s: borrados pendientes: %s", buzon_id, type(e).__name__)
    if entrante and carpeta != tacho:  # sent mail is read; deleted mail needs no read state (verify #2732 c)
        try:
            leidos = _leidos(session_factory, conexion, buzon_id, carpeta)
        except Exception as e:  # noqa: BLE001 - the read state waits for the next pass
            logger.warning("mail.sync: buzón %s: leídos: %s", buzon_id, type(e).__name__)
            leidos = 0
        detalle["leidos"] += leidos
        cambios += leidos
    if backfill:
        detalle["historial"] += _backfill(
            session_factory, conexion, buzon_id, carpeta, entrante, ventana=carpeta not in (INBOX, enviados)
        )
    return cambios


def sincronizar(
    session_factory: SessionFactory,
    *,
    conectar: Callable[[str, int, str, str], ConexionImap] = conectar_imap,
    should_stop: Callable[[], bool] = lambda: False,
    backfill: bool = False,
    barrido_completo: bool = False,
) -> dict:
    """One pass over every active mailbox; with `backfill` (night) each folder also reads one batch of its history.
    Never raises for one mailbox: its error is kept on its folder state."""
    with session_factory() as db:
        inicio = db.scalar(select(func.max(MailMensaje.id))) or 0  # what this pass stores has a bigger id
        buzones = [
            (b.id, b.imap_host, b.imap_puerto, b.usuario, b.password_cifrada, b.carpeta_enviados)
            for b in db.query(MailBuzon).filter(MailBuzon.activo.is_(True)).order_by(MailBuzon.id).all()
        ]
    cifrador = cifrador_mail()
    detalle = {"buzones": 0, "nuevos": 0, "historial": 0, "errores": 0, "leidos": 0}
    cambiados: set[int] = set()  # mailboxes with new mail or a changed read state: their users reload
    for buzon_id, host, puerto, usuario, token, enviados in buzones:
        if should_stop():
            break
        password = ""
        carpeta = INBOX
        with candado(buzon_id):  # one sync login per mailbox at a time (IDLE + 1 at most, verify #2736)
            try:
                password = cifrador.descifrar(token)
                conexion = conectar(host, puerto, usuario, password)
                try:
                    if not enviados:
                        enviados = conexion.carpeta_enviados()
                        if enviados:
                            _guardar_enviados(session_factory, buzon_id, enviados)
                    carpetas, tacho = _carpetas(session_factory, conexion, buzon_id, enviados)
                    for carpeta in carpetas:
                        if should_stop():
                            break
                        try:
                            historial = backfill and not should_stop()
                            if _una_carpeta(
                                session_factory, conexion, buzon_id, carpeta, enviados, historial, detalle, tacho
                            ):
                                cambiados.add(buzon_id)
                        except Exception as e:  # noqa: BLE001 - one folder failing must not stop the mailbox's others
                            logger.warning("mail.sync: buzón %s carpeta %s: %s", buzon_id, carpeta, type(e).__name__)
                            _anotar_error(session_factory, buzon_id, carpeta, _sin_password(e, password))
                    try:
                        if _movimientos_trabados(session_factory, conexion, buzon_id):
                            cambiados.add(buzon_id)
                    except Exception as e:  # noqa: BLE001 - retried next pass
                        logger.warning("mail.sync: buzón %s: movimientos trabados: %s", buzon_id, type(e).__name__)
                finally:
                    conexion.cerrar()
                detalle["buzones"] += 1
            except Exception as e:  # noqa: BLE001 - one mailbox failing must not stop the others
                detalle["errores"] += 1
                error = _sin_password(e, password)
                logger.warning("mail.sync: buzón %s carpeta %s: %s", buzon_id, carpeta, type(e).__name__)
                _anotar_error(session_factory, buzon_id, carpeta, error)
                if es_limite(e):  # the server refuses one more login: the IDLE gives its own back (`mail.idle`)
                    marcar_limite(buzon_id)
                if es_login_rechazado(e):  # no quick passes with that password (`mail.idle`)
                    marcar_sin_login(buzon_id)
    if not should_stop():
        detalle["vinculados"] = _vincular(session_factory, inicio, todo=barrido_completo)
    avisar(session_factory, cambiados)
    return detalle


def _vincular(session_factory: SessionFactory, inicio: int, *, todo: bool = False) -> int:
    """Link to customers and suppliers the mail stored after `inicio` (every pending one with `todo`). Best-effort."""
    try:
        with session_factory() as db:
            if todo:
                vinculados = vinculos.vincular_pendientes(db)
            else:
                nuevas = sorted(
                    {
                        c
                        for (c,) in db.query(MailMensaje.contraparte).filter(
                            MailMensaje.id > inicio, MailMensaje.contraparte.isnot(None)
                        )
                    }
                )
                vinculados = vinculos.vincular_pendientes(db, solo=nuevas) if nuevas else 0
            db.commit()
        return vinculados
    except Exception as e:  # noqa: BLE001 - linking is retried next run
        logger.warning("mail.sync: vinculación: %s", type(e).__name__)
        return 0


def sincronizar_inbox(
    session_factory: SessionFactory,
    buzon_id: int,
    *,
    conectar: Callable[[str, int, str, str], ConexionImap] = conectar_imap,
    espera: float = ESPERA_CANDADO,
) -> int:
    """The INBOX only, of one mailbox (owner 16/12: a verification code must show at once): what IMAP IDLE signals,
    or the 20-second quick pass of a mailbox without IDLE (`idle`). New mail only, linked and told to the open
    inboxes; the read state and the other folders stay the 2-minute pass's. Never raises: an error is kept on the
    INBOX state. Returns how many were stored."""
    with session_factory() as db:
        inicio = db.scalar(select(func.max(MailMensaje.id))) or 0
        b = db.get(MailBuzon, buzon_id)
        datos = (b.imap_host, b.imap_puerto, b.usuario, b.password_cifrada) if b is not None and b.activo else None
        db.commit()
    if datos is None:
        return 0
    host, puerto, usuario, token = datos
    password = ""
    mio = candado(buzon_id)
    if not mio.acquire(timeout=espera):  # the full pass is on it: it reads the INBOX anyway
        logger.warning("mail.sync: buzón %s INBOX rápido: el repaso completo sigue", buzon_id)
        return 0
    try:
        password = cifrador_mail().descifrar(token)
        conexion = conectar(host, puerto, usuario, password)
        try:
            nuevos = _carpeta(session_factory, conexion, buzon_id, INBOX, True)
        finally:
            conexion.cerrar()
    except Exception as e:  # noqa: BLE001 - the 2-minute pass is still there
        logger.warning("mail.sync: buzón %s INBOX rápido: %s", buzon_id, type(e).__name__)
        _anotar_error(session_factory, buzon_id, INBOX, _sin_password(e, password))
        if es_limite(e):
            marcar_limite(buzon_id)
        if es_login_rechazado(e):
            marcar_sin_login(buzon_id)
        return 0
    finally:
        mio.release()
    if nuevos:
        _vincular(session_factory, inicio)
        avisar(session_factory, [buzon_id])
    return nuevos


def avisar(session_factory: SessionFactory, buzones: Iterable[int]) -> None:
    """Tell the users who see these mailboxes (and only them) to reload their open inbox. Best-effort."""
    buzones = sorted(set(buzones))
    if not buzones:
        return
    try:
        with session_factory() as db:
            usuarios = set().union(*(bandeja.usuarios_del_buzon(db, b) for b in buzones))
            db.commit()
    except Exception as e:  # noqa: BLE001 - the inbox reloads on the next change or a manual refresh
        logger.warning("mail.sync: no se pudo avisar a la bandeja: %s", type(e).__name__)
        return
    for usuario_id in sorted(usuarios):
        sse_publish_any_process(CANAL_SSE, {"hint": "reload"}, usuario_id=usuario_id)  # never raises
