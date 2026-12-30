"""Send a text from the inbox (W1; handoffs/whatsapp-vendedores-plan.md Design §1, B6 of waha-bandeja-plan.md).

Owner (09/12): "Por default debería responder con el número al cuál le llegó el mensaje". The line is never chosen by
the browser: the session is the chat's own phone and the recipient is the chat's `jid`.

Who may send (`route`, the one write rule): `whatsapp.responder` (checked by the router) on the shared line, the user's
own line, or a chat of a colleague he covers with a live loan that answers (owner 30/12). Such a loan may answer by
another line, one the user already writes on: the message leaves from it, is stored in its own chat with that number,
and the lent chat shows it too (`WhatsappEnvio.via_phone_id`). When that line is no good any more nothing is sent; the
line never changes by itself. Never through a read-only loan nor `whatsapp.ver_todas_lineas`, never the WAHA `test`
session, never an inactive phone.
Idempotent by `client_id` (`whatsapp_envios`): a sent one returns its first result; one that surely never left
(WAHA unreachable or a 4xx) may send again, claimed by a conditional UPDATE so two retries at once send once; any
other failure may have gone out, so it is `incierto` and never resent by itself (the user checks the chat and sends
anew). A `pendiente` older than two minutes (the process died mid-send) counts as `incierto`.
The sent message is stored right away from WAHA's answer; the reconcile later matches it by `waha_id`.

A send may carry a file (owner 22/12: "no se pueden adjuntar ni archivos ni documentos"): the same rules, the file's
SHA-256 joins the replay identity, and the file is cached at once so the thread shows it without asking WAHA.
A forward ("no se puede reenviar msj") re-sends a message the user reads to chats he may write to, one send each:
WAHA GOWS has no `forwardMessage`, so a text goes through `sendText` and media is re-sent from our cache."""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from functools import cached_property
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Optional, Protocol, Sequence

import httpx
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import release_connection
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.whatsapp import WhatsappAccesoCliente, WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappPhone
from app.models.usuario import Usuario
from app.services.cliente_contacto import ContactoError, DatosCliente, datos_clientes
from app.services import whatsapp_media
from app.services.whatsapp_accesos import Lector, es_familiar, loan_for, loans_of, usable, visible, writes_on
from app.services.whatsapp_bandeja import Mensaje, _citados, _mensaje, mensaje_legible
from app.services.whatsapp.live import Changes, publish_changes
from app.services.whatsapp.numero import rechazo
from app.services.whatsapp.tarjetas import TIPO_UNA, TIPO_VARIAS
from app.services.whatsapp.waha_client import SesionWaha, WahaError
from app.services.whatsapp.waha_sender import IMAGENES_EN_LINEA, WahaSender

_INCIERTO = "El mensaje puede haberse enviado: mirá el chat en unos minutos antes de enviarlo de nuevo"
# Failures where the request surely never reached WhatsApp: only these may be resent with the same client_id.
_NO_SALIO = ("ConnectError", "ConnectTimeout", "PoolTimeout", "NotAllowed")
_PENDIENTE_VENCIDO = timedelta(minutes=2)
_RECHAZOS = {
    "otro_numero": "El celular conectado a esta línea tiene otro número: no se envió nada",
    "falta_numero": "No se envió nada: falta el número de esta línea. Escribilo en Vincular celular, en el aviso de la Bandeja o en Estado de WhatsApp",
    "sin_conectado": "WhatsApp todavía no confirmó qué celular está conectado: no se envió nada, probá de nuevo",
    "desconectada": "La línea está desconectada; el mensaje no se envió.",
    "sin_respuesta": "No se pudo consultar la línea de WhatsApp; probá de nuevo",
}
# No answer at all: answered 504 (any other uncertain failure is 502).
_TIMEOUTS = ("ReadTimeout", "WriteTimeout")

logger = logging.getLogger(__name__)


class Sender(Protocol):
    def session_info(self, session: str) -> SesionWaha: ...

    def send_text(self, session: str, chat_id: str, text: str, reply_to: Optional[str] = None) -> dict[str, Any]: ...

    def send_file(
        self,
        session: str,
        chat_id: str,
        datos: bytes,
        mimetype: str,
        nombre: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> dict[str, Any]: ...

    def send_contacts(
        self, session: str, chat_id: str, contactos: Sequence[tuple[str, str]], reply_to: Optional[str] = None
    ) -> dict[str, Any]: ...

    def edit_text(self, session: str, chat_id: str, message_id: str, text: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Adjunto:
    """A file to send: its bytes, mimetype and file name."""

    datos: bytes
    mimetype: str
    nombre: str

    @cached_property  # a forward sends one file to up to 20 chats: hashed once
    def sha256(self) -> str:
        return hashlib.sha256(self.datos).hexdigest()

    @property
    def kind(self) -> str:
        """The stored message's kind, as GOWS names a photo or a document."""
        return "imageMessage" if self.mimetype in IMAGENES_EN_LINEA else "documentMessage"


@dataclass(frozen=True)
class Tarjetas:
    """Contacts to send as cards, by phone. `buscar(linea)` brings their `(name, phone)` from the line's phone right
    before the send, so a replay asks nothing; it raises `ContactoError` and then nothing is recorded nor sent."""

    telefonos: tuple[str, ...]
    buscar: Callable[[WhatsappPhone], list[tuple[str, str]]]

    @property
    def sha256(self) -> str:
        """The replay identity: the same contacts in the same order."""
        return hashlib.sha256(f"contactos:{','.join(self.telefonos)}".encode()).hexdigest()


@dataclass(frozen=True)
class Resultado:
    envio_id: int
    client_id: str
    estado: str
    waha_id: Optional[str]
    mensaje_id: Optional[int]
    repetido: bool = False  # True when an already sent `client_id` was replayed: nothing was sent now


def _transporte() -> Optional[httpx.BaseTransport]:
    """The HTTP transport for WAHA (tests swap it for a fake)."""
    return None


def _sender(timeout: float = 30.0) -> WahaSender:
    if not settings.WAHA_URL or not settings.WAHA_API_KEY:
        raise ContactoError("WhatsApp no está configurado en este servidor", status=503)
    return WahaSender(settings.WAHA_URL, settings.WAHA_API_KEY, transport=_transporte(), timeout=timeout)


def _resultado(envio: WhatsappEnvio, repetido: bool = False) -> Resultado:
    return Resultado(envio.id, envio.client_id, envio.estado, envio.waha_id, envio.mensaje_id, repetido)


def motivo_sin_escritura(phone: WhatsappPhone, sm_id: Optional[int]) -> Optional[ContactoError]:
    """Why a user (GBP vendedor `sm_id`) may not send on line `phone` by himself, with no loan; None when he may.
    409: the line is inactive or the WAHA test session (any case). 403: another seller's own line; reading it (a loan,
    `whatsapp.ver_todas_lineas`) does not let anyone write by itself."""
    if not usable(phone):
        return ContactoError("Esta línea de WhatsApp no está activa para enviar mensajes", status=409)
    if not writes_on(phone, sm_id):
        return ContactoError("Solo podés responder desde la línea compartida o desde tu línea", status=403)
    return None


@dataclass(frozen=True)
class Route:
    """How this user writes to a chat: the line it leaves by, and the loan that lets him when the chat's own line is
    not his. `refusal`: why he may not (then nothing is sent). With a loan and a refusal, the loan is an answering one
    whose other line is no good now: the chat is still his to cover."""

    phone: WhatsappPhone
    loan: Optional[WhatsappAccesoCliente] = None
    refusal: Optional[ContactoError] = None


def route(db: Session, usuario: Any, chat: WhatsappChat, received: WhatsappPhone) -> Route:
    """The one write rule: of every send, the edit, "Listo" and the chat detail's `puede_responder`, so they never
    disagree (`whatsapp.responder` apart). `chat`: one this user reads (checked by the caller); `received`: its line."""
    refusal = motivo_sin_escritura(received, usuario.sm_id)
    # A loan opens somebody else's line, never one that is off.
    if refusal is None or not usable(received):
        return Route(received, refusal=refusal)
    loan = loan_for(loans_of(db, usuario.id, usuario.sm_id, [received.id]), received.id, chat.cust_id)
    if loan is None or not loan.puede_responder:
        return Route(received, refusal=refusal)
    if loan.responder_phone_id is None:
        return Route(received, loan)
    other = db.get(WhatsappPhone, loan.responder_phone_id)
    # A familiar of that line is a chat nobody but its owner knows of: refused like any other reason, never named.
    if motivo_sin_escritura(other, usuario.sm_id) is not None or es_familiar(db, other.id, chat.peer_phone):
        why = (
            f"Este chat se responde con la línea {other.label}, que ahora no podés usar: no se envía nada. "
            "Pedile a quien te lo prestó que elija otra"
        )
        return Route(other, loan, ContactoError(why, status=409))
    return Route(other, loan)


def _leer_chat(db: Session, lector: Lector, chat_id: int) -> tuple[WhatsappChat, WhatsappPhone]:
    """The chat and its line. 404: no such chat, not an inbox chat (a group or a chat without a number) or not one
    this user reads."""
    fila = (
        db.query(WhatsappChat, WhatsappPhone)
        .join(WhatsappPhone, WhatsappPhone.id == WhatsappChat.phone_id)
        .filter(
            WhatsappChat.id == chat_id,
            WhatsappChat.is_group.is_(False),
            WhatsappChat.peer_phone.isnot(None),
            visible(lector),
        )
        .first()
    )
    if fila is None:
        raise ContactoError("Chat no encontrado", status=404)
    return tuple(fila)


def _chat_y_linea(db: Session, usuario: Any, lector: Lector, chat_id: int) -> tuple[WhatsappChat, WhatsappPhone]:
    """The chat and its line, if this user writes there by himself, with no loan (404/403/409)."""
    chat, phone = _leer_chat(db, lector, chat_id)
    motivo = motivo_sin_escritura(phone, usuario.sm_id)
    if motivo is not None:
        raise motivo
    return chat, phone


def chat_and_route(
    db: Session, usuario: Any, lector: Lector, chat_id: int
) -> tuple[WhatsappChat, WhatsappPhone, Route]:
    """The chat, the line it is on and how this user writes to it. 404 as `_leer_chat`, 403/409 as `route`."""
    chat, received = _leer_chat(db, lector, chat_id)
    way = route(db, usuario, chat, received)
    if way.refusal is not None:
        raise way.refusal
    return chat, received, way


def _chat_on(db: Session, phone_id: int, numero: str) -> Optional[WhatsappChat]:
    """The 1:1 chat with this number on a line, if there is one."""
    return (
        db.query(WhatsappChat)
        .filter(WhatsappChat.phone_id == phone_id, WhatsappChat.peer_phone == numero, WhatsappChat.is_group.is_(False))
        .order_by(WhatsappChat.id)
        .first()
    )


def _get_chat_on(db: Session, phone_id: int, chat: WhatsappChat) -> WhatsappChat:
    """`_chat_on` for the number of `chat`, created when that line had never talked to it (keyed as the reconcile
    does, by the number)."""
    existing = _chat_on(db, phone_id, chat.peer_phone)
    if existing is not None:
        return existing
    new = WhatsappChat(
        phone_id=phone_id,
        chat_key=chat.peer_phone,
        jid=f"{chat.peer_phone}@c.us",
        peer_phone=chat.peer_phone,
        contact_name=chat.contact_name,
        is_group=False,
    )
    try:
        with db.begin_nested():  # the webhook may bring the same chat meanwhile
            db.add(new)
    except IntegrityError:
        return db.query(WhatsappChat).filter_by(phone_id=phone_id, chat_key=chat.peer_phone).one()
    return new


def _waha_id(answer: dict[str, Any]) -> Optional[str]:
    raw = answer.get("id")
    if isinstance(raw, dict):  # some engines answer {"id": {"_serialized": "..."}}
        raw = raw.get("_serialized")
    return raw if isinstance(raw, str) and raw else None


def _guardar_mensaje(
    db: Session,
    chat: WhatsappChat,
    texto: str,
    waha_id: str,
    answer: dict[str, Any],
    reply_to: Optional[str],
    adjunto: Optional[Adjunto] = None,
    contactos: Optional[list[tuple[str, str]]] = None,
) -> int:
    existente = db.query(WhatsappMessage.id).filter(WhatsappMessage.waha_id == waha_id).scalar()
    if existente is not None:  # the reconcile got there first
        return existente
    cuando = _sent_at(answer)
    ack = answer.get("ack")
    kind = adjunto.kind if adjunto else "conversation"
    if contactos:
        kind = TIPO_UNA if len(contactos) == 1 else TIPO_VARIAS
    mensaje = WhatsappMessage(
        waha_id=waha_id,
        phone_id=chat.phone_id,
        chat_id=chat.id,
        from_me=True,
        ts=cuando,
        kind=kind,
        contactos=[{"nombre": n, "telefonos": [t]} for n, t in contactos] if contactos else None,
        body=texto or None,
        ack=ack if isinstance(ack, int) else None,
        has_media=adjunto is not None,
        media_mimetype=adjunto.mimetype if adjunto else None,
        media_size=len(adjunto.datos) if adjunto else None,
        reply_to_waha_id=reply_to,
    )
    try:
        with db.begin_nested():  # the reconcile may store the same waha_id meanwhile: then that row is the message
            db.add(mensaje)
    except IntegrityError:
        return db.query(WhatsappMessage.id).filter(WhatsappMessage.waha_id == waha_id).scalar()
    for campo in ("last_message_at", "last_outbound_at"):
        actual = getattr(chat, campo)
        if actual is None or actual.replace(tzinfo=actual.tzinfo or UTC) < cuando:
            setattr(chat, campo, cuando)
    return mensaje.id


def answered(chat: WhatsappChat, cuando: datetime) -> None:
    """Our last message to this chat: also a lent one's that left by another line (owner 30/12: it leaves "Sin responder"
    by itself, and comes back when the customer writes there again)."""
    actual = _aware(chat.last_outbound_at)
    if actual is None or actual < cuando:
        chat.last_outbound_at = cuando


def _sent_at(answer: dict[str, Any]) -> datetime:
    """WhatsApp's own time of a send, the one the customer's messages come with; now when it did not say."""
    ts = answer.get("timestamp")
    return datetime.fromtimestamp(int(ts), UTC) if isinstance(ts, (int, float)) and ts > 0 else datetime.now(UTC)


def _no_salio(error: WahaError) -> bool:
    return error.kind in _NO_SALIO or (error.status is not None and 400 <= error.status < 500)


def _aware(cuando: Optional[datetime]) -> Optional[datetime]:
    return cuando.replace(tzinfo=UTC) if cuando is not None and cuando.tzinfo is None else cuando


def _reclamar(db: Session, envio: WhatsappEnvio, texto: str, via_phone_id: Optional[int] = None) -> bool:
    """Move an `error` send back to `pendiente` with one conditional UPDATE: True only for the request that did it.
    It leaves by the line of now, which may not be the one of the first try."""
    filas = (
        db.query(WhatsappEnvio)
        .filter(WhatsappEnvio.id == envio.id, WhatsappEnvio.estado == "error")
        .update(
            {
                "estado": "pendiente",
                "texto": texto,
                "error": None,
                "via_phone_id": via_phone_id,
                "updated_at": datetime.now(UTC),
            },
            synchronize_session=False,
        )
    )
    db.commit()
    db.refresh(envio)
    return filas == 1


class LineaNoLista(Exception):
    """The line cannot write now. `codigo`: a key of `_RECHAZOS`; `registro`: what a failed send keeps."""

    def __init__(self, codigo: str, registro: str, status: int = 409) -> None:
        super().__init__(codigo)
        self.codigo, self.registro, self.status = codigo, registro, status


def copia_de_linea(phone: WhatsappPhone) -> WhatsappPhone:
    """What `comprobar_linea` reads of the line, never added to the session."""
    return WhatsappPhone(session=phone.session, numero=phone.numero)


def comprobar_linea(waha: Sender, linea: WhatsappPhone) -> None:
    """Read the line's WAHA session status before writing to a customer. `LineaNoLista` when it is not WORKING
    (stopped, failed, waiting for its QR...), when the read itself fails, or when the phone connected is not known to
    be the line's: the customer must not get it from somebody else's WhatsApp.
    `linea`: a copy of the line's row, so no connection is taken while WAHA answers."""
    try:
        sesion = waha.session_info(linea.session)
    except WahaError as error:
        raise LineaNoLista("sin_respuesta", str(error), 504 if error.kind in _TIMEOUTS else 502) from error
    if sesion.estado != "WORKING":
        raise LineaNoLista("desconectada", f"session {sesion.estado}")
    motivo = rechazo(linea, sesion.numero)
    if motivo is not None:
        raise LineaNoLista(motivo, motivo)


def _linea_conectada(db: Session, waha: Sender, linea: WhatsappPhone, envio: WhatsappEnvio) -> None:
    """`comprobar_linea` for a send: refused, nothing is sent and the send is marked `error`, so the same `client_id`
    retries."""
    try:
        comprobar_linea(waha, linea)
    except LineaNoLista as error:
        envio.estado, envio.error, envio.updated_at = "error", error.registro[:200], datetime.now(UTC)
        db.commit()
        raise ContactoError(_RECHAZOS[error.codigo], status=error.status) from error


class EnvioIncierto(ContactoError):
    """The text may have gone out (WAHA failed after taking the request, or a retry of such a send): answered with
    `codigo` envio_incierto so the composer says "maybe sent", never "not sent". Never resent by itself."""

    mensaje = _INCIERTO

    def __init__(self, status: int) -> None:
        super().__init__(self.mensaje, status=status)


class ClienteAjeno(ContactoError):
    """The customer is another seller's: the user must confirm before writing (owner L3)."""

    def __init__(self, vendedor: str) -> None:
        super().__init__(f"Este cliente es de {vendedor}.", status=409)
        self.vendedor = vendedor


def cliente_de_otro_vendedor(
    db: Session,
    sm_id_usuario: Optional[int],
    cust_id: Optional[int],
    phone: WhatsappPhone,
    datos: Optional[DatosCliente] = None,
) -> Optional[str]:
    """The name of the seller whose customer this is, when it is not the user's (owner L3: warn before writing on
    the shared line); None otherwise. The seller is the customer's effective vendedor (`datos_clientes`: GBP's, else
    the one assigned in Pricing). Only on a shared line (a seller's own line has its own rule), and only when that
    seller has an active Pricing user: a seller nobody logs in as owns nobody (no one could answer otherwise).
    `whatsapp.ver_todas_lineas` does not skip it. The one check of the send and of the chat detail.
    `datos`: the customer's `datos_clientes` when the caller already has them (one cross-DB read less)."""
    if phone.sm_id is not None or cust_id is None:
        return None
    if datos is None:
        datos = datos_clientes(db, [cust_id]).get(cust_id)
    vendedor = datos.vendedor if datos else None
    if vendedor is None or vendedor.sm_id is None or vendedor.sm_id == sm_id_usuario:
        return None
    activo = db.query(Usuario.id).filter(Usuario.sm_id == vendedor.sm_id, Usuario.activo.is_(True)).first()
    return (vendedor.nombre or f"Vendedor {vendedor.sm_id}") if activo else None


def _cita(db: Session, chat: Optional[WhatsappChat], cita_id: Optional[int], *, other_line: bool) -> Optional[str]:
    """The WhatsApp id of the quoted message (sent as WAHA's `reply_to`): only a stored message of the chat it is
    written to. `other_line`: the lent chat's own messages do not exist on the line it leaves by."""
    if cita_id is None:
        return None
    waha_id = (
        db.query(WhatsappMessage.waha_id)
        .filter(WhatsappMessage.id == cita_id, WhatsappMessage.chat_id == chat.id)
        .scalar()
        if chat is not None
        else None
    )
    if not waha_id and other_line:
        raise ContactoError("Respondés desde otra línea: ahí no se puede citar un mensaje de este chat", status=422)
    if not waha_id:
        raise ContactoError("El mensaje citado no es de este chat", status=422)
    return waha_id


def _huella(adjunto: Optional[Adjunto], tarjetas: Optional[Tarjetas]) -> Optional[str]:
    """What goes besides the text, for the replay identity."""
    contenido = adjunto or tarjetas
    return contenido.sha256 if contenido else None


def _registrar(
    db: Session,
    envio: Optional[WhatsappEnvio],
    usuario: Any,
    chat: WhatsappChat,
    texto: str,
    client_id: str,
    reply_to: Optional[str],
    adjunto: Optional[Adjunto] = None,
    reenvio_de: Optional[int] = None,
    tarjetas: Optional[Tarjetas] = None,
    via_phone_id: Optional[int] = None,
):
    """Record the send as `pendiente` before WAHA is called; None when another request holds it (409)."""
    if envio is not None:
        return envio if _reclamar(db, envio, texto, via_phone_id) else None
    envio = WhatsappEnvio(
        client_id=client_id,
        chat_id=chat.id,
        usuario_id=usuario.id,
        texto=texto,
        reply_to_waha_id=reply_to,
        media_sha256=_huella(adjunto, tarjetas),
        media_mimetype=adjunto.mimetype if adjunto else "text/vcard" if tarjetas else None,
        media_nombre=adjunto.nombre[:255] if adjunto else None,
        reenvio_de_mensaje_id=reenvio_de,
        via_phone_id=via_phone_id,
        estado="pendiente",
        updated_at=datetime.now(UTC),
    )
    db.add(envio)
    try:
        db.commit()
    except IntegrityError:  # the same client_id inserted at once by another request
        db.rollback()
        return None
    return envio


def enviar_texto(
    db: Session,
    usuario: Any,
    lector: Lector,
    chat_id: int,
    texto: str,
    client_id: str,
    *,
    sender: Optional[Sender] = None,
    cita_id: Optional[int] = None,
    confirmar_cliente_ajeno: bool = False,
    al_enviar: Optional[Callable[[WhatsappEnvio], None]] = None,
    adjunto: Optional[Adjunto] = None,
    reenvio_de: Optional[int] = None,
    tarjetas: Optional[Tarjetas] = None,
) -> Resultado:
    """Send `texto` to chat `chat_id` from its own line, or by the other line of the loan that covers it (`route`);
    with `adjunto`, the file with `texto` as its caption (may
    be empty); with `tarjetas`, those contact cards and no text (`services/whatsapp/contactos`). `reenvio_de`: the
    message a forward re-sends (recorded and audited). Raises `ContactoError` (404/403/409/502/503/504). Commits.
    A `client_id` replays only for the same user, chat, text, quote and file; any other reuse is 409 and sends nothing.
    Another seller's customer on the shared line raises `ClienteAjeno` (409, nothing recorded) unless confirmed.
    `al_enviar(envio)`: runs once the text went out, in the same transaction as the envío turning `enviado` (W4
    records its hand-off there); never on a replay nor a failure."""
    chat, received, way = chat_and_route(db, usuario, lector, chat_id)
    phone = way.phone
    via_phone_id = phone.id if phone.id != received.id else None
    # The chat it is written to: this one, or the same number's on the other line (None: they never talked there).
    target = chat if via_phone_id is None else _chat_on(db, phone.id, chat.peer_phone)
    reply_to = _cita(db, target, cita_id, other_line=via_phone_id is not None)

    envio = db.query(WhatsappEnvio).filter(WhatsappEnvio.client_id == client_id).first()
    otro = (chat.id, usuario.id, texto, reply_to, _huella(adjunto, tarjetas))
    previo = (
        (envio.chat_id, envio.usuario_id, envio.texto, envio.reply_to_waha_id, envio.media_sha256) if envio else None
    )
    if envio is not None and previo != otro:
        raise ContactoError("Ese identificador de envío ya se usó para otro mensaje", status=409)
    if envio is not None and envio.estado == "enviado":
        if envio.mensaje_id is None and envio.waha_id:  # the copy failed at send time; the reconcile stored it since
            envio.mensaje_id = db.query(WhatsappMessage.id).filter(WhatsappMessage.waha_id == envio.waha_id).scalar()
            db.commit()
        return _resultado(envio, repetido=True)
    if envio is not None and envio.estado == "pendiente":
        if _aware(envio.updated_at) and datetime.now(UTC) - _aware(envio.updated_at) < _PENDIENTE_VENCIDO:
            raise ContactoError("Ese mensaje se está enviando", status=409)
        envio.estado = "incierto"
        db.commit()
    if envio is not None and envio.estado == "incierto":
        raise EnvioIncierto(409)
    ajeno = cliente_de_otro_vendedor(db, usuario.sm_id, chat.cust_id, received)
    if ajeno and not confirmar_cliente_ajeno:
        raise ClienteAjeno(ajeno)  # before the client_id is claimed: the same one + the flag sends

    loan_id = way.loan.id if way.loan is not None else None
    # read now: no query (nor pooled connection) while WAHA answers
    session, jid = phone.session, target.jid if target else f"{chat.peer_phone}@c.us"
    linea = copia_de_linea(phone)
    contactos = None
    if tarjetas is not None:
        release_connection(db)  # it asks WAHA
        contactos = tarjetas.buscar(linea)
    propio = sender is None
    # before anything is recorded: an unconfigured WAHA leaves nothing behind. A file may take a while to upload.
    waha = sender or (_sender(timeout=120.0) if adjunto else _sender())
    try:
        envio = _registrar(
            db, envio, usuario, chat, texto, client_id, reply_to, adjunto, reenvio_de, tarjetas, via_phone_id
        )
        if envio is None:
            raise ContactoError("Ese mensaje se está enviando", status=409)
        envio.cliente_ajeno_confirmado_por = usuario.id if ajeno else None
        # The connection goes back to the pool while WAHA works (up to 120 s for a file; pool incidents 09-25, 11-18).
        release_connection(db)
        _linea_conectada(db, waha, linea, envio)
        try:
            if adjunto is not None:
                answer = waha.send_file(
                    session,
                    jid,
                    adjunto.datos,
                    adjunto.mimetype,
                    adjunto.nombre,
                    caption=texto or None,
                    reply_to=reply_to,
                )
            elif contactos:
                answer = waha.send_contacts(session, jid, contactos, reply_to=reply_to)
            else:
                answer = waha.send_text(session, jid, texto, reply_to=reply_to)
        except WahaError as error:
            no_salio = _no_salio(error)
            envio.estado = "error" if no_salio else "incierto"
            envio.error, envio.updated_at = str(error)[:200], datetime.now(UTC)
            db.commit()
            if no_salio:
                raise ContactoError("WhatsApp no pudo enviar el mensaje; probá de nuevo", status=502) from error
            raise EnvioIncierto(504 if error.kind in _TIMEOUTS else 502) from error
    finally:
        if propio:
            waha.close()

    # The text went out: from here on the send ends `enviado` whatever happens to the stored copy.
    envio.waha_id = _waha_id(answer)
    if envio.waha_id and adjunto is not None:
        try:  # the thread shows it at once; a failed cache write only means WAHA is asked when it is opened
            whatsapp_media.guardar(envio.waha_id, adjunto.datos, adjunto.mimetype)
        except OSError as error:
            logger.error("whatsapp envio %s: sent, but caching its file failed (%s)", envio.id, type(error).__name__)
    if envio.waha_id:
        try:
            guardado_en = chat if via_phone_id is None else _get_chat_on(db, via_phone_id, chat)
            envio.mensaje_id = _guardar_mensaje(
                db, guardado_en, texto, envio.waha_id, answer, reply_to, adjunto, contactos
            )
        except Exception as error:  # noqa: BLE001 - the reconcile stores the message within 5 minutes anyway
            # the error type only: a database error's text may carry the INSERT's parameters (the customer's text)
            logger.error("whatsapp envio %s: sent, but storing its copy failed (%s)", envio.id, type(error).__name__)
            db.rollback()
            envio = db.get(WhatsappEnvio, envio.id)
            envio.waha_id = _waha_id(answer)
            envio.cliente_ajeno_confirmado_por = usuario.id if ajeno else None
    envio.estado, envio.updated_at = "enviado", datetime.now(UTC)
    if via_phone_id is not None:
        answered(chat, _sent_at(answer))
    if al_enviar is not None:
        al_enviar(envio)
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.WHATSAPP_MENSAJE_ENVIADO, chat.id),
            usuario_id=usuario.id,
            tipo_accion=TipoAccion.WHATSAPP_MENSAJE_ENVIADO,
            valores_anteriores=None,
            valores_nuevos={
                "envio_id": envio.id,
                "phone_id": phone.id,
                "linea": phone.label,
                "waha_id": envio.waha_id,
                "caracteres": len(texto),
                **({"cliente_ajeno": True, "vendedor": ajeno} if ajeno else {}),
                **({"adjunto": {"mimetype": adjunto.mimetype, "bytes": len(adjunto.datos)}} if adjunto else {}),
                **({"contactos": len(contactos)} if contactos else {}),  # how many: never whose
                **({"reenvio_de": reenvio_de} if reenvio_de else {}),
                **({"prestamo_id": loan_id} if loan_id else {}),
                **({"via_otra_linea": True} if via_phone_id else {}),
            },
        )
    )
    db.commit()
    resultado = _resultado(envio)
    if resultado.mensaje_id is not None:
        changes = Changes()  # by the chat it is stored in: a lent chat that shows it is told by `publish_changes`
        en = db.query(WhatsappMessage.chat_id).filter(WhatsappMessage.id == resultado.mensaje_id).scalar()
        changes.add(en, resultado.mensaje_id, new=True)
        publish_changes(db, changes)
    return resultado


def mensaje(db: Session, mensaje_id: int) -> Mensaje:
    """The stored sent message as the chat's message list shows it (same mapping, quote included)."""
    m = db.get(WhatsappMessage, mensaje_id)
    return _mensaje(m, _citados(db, m.chat_id, {m.reply_to_waha_id} if m.reply_to_waha_id else set()))


def enviados_por(db: Session, chat_id: int, mensaje_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Who sent each of these messages from Pricing (owner L4: "el nombre de quién lo mandó"), by message id, in ONE
    query for the whole page: a sent envío pointing at the message, or carrying its WhatsApp id (a copy the
    reconcile stored after a 202). Messages sent from the phone and the customer's are absent. `chat_id`: the chat
    that shows them, a lent one included for what left by another line."""
    if not mensaje_ids:
        return {}
    E, M = WhatsappEnvio, WhatsappMessage
    filas = (
        db.query(M.id, Usuario.id, Usuario.nombre, Usuario.username)
        .join(E, and_(E.estado == "enviado", or_(E.mensaje_id == M.id, E.waha_id == M.waha_id)))
        .join(Usuario, Usuario.id == E.usuario_id)
        .filter(or_(M.chat_id == chat_id, E.chat_id == chat_id), M.id.in_(mensaje_ids), M.from_me.is_(True))
    )
    return {
        mid: {"usuario_id": uid, "nombre": nombre or username or f"Usuario {uid}"}
        for mid, uid, nombre, username in filas
    }


# A forward stops starting new sends after this many seconds; the chats left get a 504 (nothing sent: safe to retry).
PLAZO_REENVIO = 120.0
_SIN_TIEMPO = "No se llegó a reenviar a este chat; probá de nuevo con él"


@dataclass(frozen=True)
class ResultadoReenvio:
    """One target chat of a forward: `resultado` when it went out, else the refusal (`error`)."""

    chat_id: int
    resultado: Optional[Resultado] = None
    error: Optional[ContactoError] = None


def origen_reenvio(db: Session, lector: Lector, mensaje_id: int) -> tuple[str, Optional[Adjunto]]:
    """What a forward of message `mensaje_id` re-sends: its text (the caption, for media) and its file, from our
    cache or downloaded once. 404: not a message this user reads. 422: deleted, or nothing to send.
    410/413/503: the file (WhatsApp no longer has it, too large, WAHA failed), before anything is sent."""
    fila = mensaje_legible(db, mensaje_id, lector)
    if fila is None:
        raise ContactoError("Mensaje no encontrado", status=404)
    mensaje, session, jid = fila
    if mensaje.revoked_at is not None:
        raise ContactoError("Ese mensaje fue eliminado", status=422)
    texto = mensaje.body or ""
    if not mensaje.has_media:
        if not texto.strip():
            raise ContactoError("Ese mensaje no tiene nada para reenviar", status=422)
        return texto, None
    waha_id, mensaje_id = mensaje.waha_id, mensaje.id
    release_connection(db)  # a download may take up to its timeout: no pooled connection held meanwhile
    datos, mimetype = whatsapp_media.contenido(session, jid, waha_id)
    base = whatsapp_media.tipo_base(mimetype)
    # Its own name when it went out from Pricing (we keep it); a received one has none stored.
    nombre = (
        db.query(WhatsappEnvio.media_nombre)
        .filter(WhatsappEnvio.mensaje_id == mensaje_id, WhatsappEnvio.media_nombre.isnot(None))
        .limit(1)
        .scalar()
        or f"whatsapp-{mensaje_id}.{whatsapp_media.EXTENSIONES.get(base, 'bin')}"
    )
    release_connection(db)
    return texto, Adjunto(datos=datos, mimetype=base or "application/octet-stream", nombre=nombre)


def reenviar(
    db: Session,
    usuario: Any,
    lector: Lector,
    mensaje_id: int,
    chat_ids: list[int],
    client_id: str,
    *,
    confirmar_cliente_ajeno: frozenset[int] = frozenset(),
    sender: Optional[Sender] = None,
) -> list[ResultadoReenvio]:
    """Forward message `mensaje_id` to each chat of `chat_ids` (in order, once each): one send per chat through
    `enviar_texto`, with its own rules, replay (`{client_id}-{chat_id}`) and refusals, so one chat failing never
    stops the others. Another seller's customer is asked first (`ClienteAjeno`) unless its chat is confirmed.
    After `PLAZO_REENVIO` seconds no new send starts: the chats left answer 504 and nothing went to them."""
    texto, adjunto = origen_reenvio(db, lector, mensaje_id)
    resultados = []
    limite = time.monotonic() + PLAZO_REENVIO
    for i, chat_id in enumerate(dict.fromkeys(chat_ids)):
        if i and time.monotonic() >= limite:
            resultados.append(ResultadoReenvio(chat_id, error=ContactoError(_SIN_TIEMPO, status=504)))
            continue
        try:
            r = enviar_texto(
                db,
                usuario,
                lector,
                chat_id,
                texto,
                f"{client_id}-{chat_id}",
                sender=sender,
                confirmar_cliente_ajeno=chat_id in confirmar_cliente_ajeno,
                adjunto=adjunto,
                reenvio_de=mensaje_id,
            )
            resultados.append(ResultadoReenvio(chat_id, resultado=r))
        except ContactoError as error:
            db.rollback()
            resultados.append(ResultadoReenvio(chat_id, error=error))
    return resultados
