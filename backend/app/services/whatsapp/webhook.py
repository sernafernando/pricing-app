"""WAHA's webhook (owner L5, handoffs/whatsapp-vendedores-tarea.md): WAHA tells Pricing about each message instead of
Pricing asking every 5 minutes; the poll (`whatsapp.reconcile`) stays as the slower fallback.

WAHA signs every body with HMAC-SHA512 and the session's `hmac.key` (`X-Webhook-Hmac`, hex). Only `message`,
`message.any`, `message.ack` and `message.edited` are read; a message is stored with the poller's own upsert (`store_messages`,
idempotent on the message id), so the webhook, its retries and the poll never store a message twice. WhatsApp is only
read here: the one WAHA call is the GET of the LID map, and only for a chat whose LID no stored chat knows yet.
Nothing here logs a message text, a phone or the key.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Mapping, Optional

from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappPhone
from app.services.whatsapp import auto_done, edicion
from app.services.whatsapp.live import Changes, publish_changes
from app.services.whatsapp.messages import chat_jid, map_message
from app.services.whatsapp.numero import numero_de, rechazo
from app.services.whatsapp.reconcile import SessionFactory, store_messages
from app.services.whatsapp_accesos import es_familiar

EVENTOS_MENSAJE = frozenset({"message", "message.any"})
EVENTO_ACK = "message.ack"
EVENTO_EDICION = "message.edited"
ENTREGADO, LEIDO = 2, 3  # WAHA's ack: DEVICE, READ
SIN_MENSAJE = "sin_mensaje"  # an ack or an edit whose message is not stored (yet)
_RELOJ = timedelta(minutes=1)  # slack between WhatsApp's clock and WAHA's
# A signed event older than this is refused (a replay); the timestamp read is the body's, which the HMAC covers.
MAX_ANTIGUEDAD = timedelta(minutes=10)


def firma_valida(cuerpo: bytes, firma: Optional[str], clave: str) -> bool:
    """`firma` is the hex HMAC-SHA512 of the raw `cuerpo` with `clave`, compared in constant time."""
    if not clave or not firma:
        return False
    esperada = hmac.new(clave.encode(), cuerpo, hashlib.sha512).hexdigest().encode()
    # as bytes: a non-ASCII header is a wrong signature (401), not a TypeError (500)
    return hmac.compare_digest(esperada, firma.strip().lower().encode("utf-8", "replace"))


def firmado_hace(evento: Mapping[str, Any], ahora: datetime) -> Optional[timedelta]:
    """How long ago WAHA built the event (its `timestamp`, in milliseconds); None when it has none."""
    ms = evento.get("timestamp")
    if not isinstance(ms, (int, float)) or isinstance(ms, bool):
        return None
    try:
        return ahora - datetime.fromtimestamp(ms / 1000, UTC)
    except (ValueError, OverflowError, OSError):  # NaN, or a date no clock gives
        return None


def _lid_conocido(db: Any, phone_id: int, jid: str) -> Optional[dict[str, str]]:
    """The LID -> phone map for `jid` from a chat already stored under that LID with its phone, else None."""
    telefono = (
        db.query(WhatsappChat.peer_phone)
        .filter(WhatsappChat.phone_id == phone_id, WhatsappChat.jid == jid, WhatsappChat.peer_phone.isnot(None))
        .scalar()
    )
    return {jid: telefono} if telefono else None


def _guardar_mensaje(
    db: Any, phone: WhatsappPhone, raw: Mapping[str, Any], client_factory: Callable[[], Any], changes: Changes
) -> str:
    jid = chat_jid(raw)
    lids: Mapping[str, str] = {}
    if jid and jid.endswith("@lid"):
        lids = _lid_conocido(db, phone.id, jid) or {}
        if not lids:  # a LID no stored chat knows: WAHA's map, as the poller reads it once per pass
            client = client_factory()
            try:
                lids = client.lids(phone.session)
            finally:
                close = getattr(client, "close", None)
                if close:
                    close()
    mensaje = map_message(raw, lids)
    if mensaje is None:
        return "sin_datos"
    return "nuevo" if store_messages(db, phone.id, [mensaje], changes) else "repetido"


def _de_familiar(db: Any, phone_id: int, waha_id: Any) -> bool:
    """Whether the event's message (stored by now, or already there for an ack) belongs to a familiar chat of the line.
    An ack of a message not stored yet is not known to be one: it stamps the line, as before."""
    if not isinstance(waha_id, str) or not waha_id:
        return False
    numero = (
        db.query(WhatsappChat.peer_phone)
        .join(WhatsappMessage, WhatsappMessage.chat_id == WhatsappChat.id)
        .filter(WhatsappMessage.phone_id == phone_id, WhatsappMessage.waha_id == waha_id)
        .scalar()
    )
    return es_familiar(db, phone_id, numero)


def _hora_evento(evento: Mapping[str, Any], ahora: datetime) -> datetime:
    """When WAHA built the event; the time we got it when it does not say."""
    hace = firmado_hace(evento, ahora)
    return ahora if hace is None else ahora - hace


def _hora_acuse(payload: Mapping[str, Any], enviado: datetime, evento_at: datetime) -> datetime:
    """When the customer's phone received or read the message: the receipt's own time when the engine passes it
    (`_data.Timestamp`; undocumented, so only one between the message and the event is believed), else the event's."""
    datos = payload.get("_data")
    propia = datos.get("Timestamp") if isinstance(datos, Mapping) else None
    try:
        hora = datetime.fromisoformat(propia) if isinstance(propia, str) else None
    except ValueError:
        hora = None
    if hora is None or hora.tzinfo is None or not enviado - _RELOJ <= hora <= evento_at + _RELOJ:
        return evento_at
    return hora


def _subir_ack(db: Any, phone: WhatsappPhone, payload: Mapping[str, Any], evento_at: datetime, changes: Changes) -> str:
    """Raise the message's ack (never lower it: a late DEVICE after READ, as the poller's upsert) and keep when it was
    first delivered and read. Only the event that raises the tick gives the time: a repeat may be another device of the
    customer coming online the next day. The one exception is a delivery that arrives after its read and is older than
    it. A stored time never moves, and one the events do not give stays empty: a message already delivered or read
    before the times were kept, a tick the poll raised first, a read without a delivery, a played audio."""
    waha_id, ack = payload.get("id"), payload.get("ack")
    if not waha_id or not isinstance(ack, int) or isinstance(ack, bool):
        return "sin_datos"
    m = (
        db.query(WhatsappMessage)
        .filter(WhatsappMessage.phone_id == phone.id, WhatsappMessage.waha_id == waha_id)
        .with_for_update()
        .one_or_none()
    )
    if m is None:
        return SIN_MENSAJE
    sube = m.ack is None or m.ack < ack
    if sube:
        m.ack = ack
    hora = _hora_acuse(payload, m.ts, evento_at)
    entrega_atrasada = m.read_at is not None and hora <= m.read_at
    if m.from_me and ack == LEIDO and sube:
        m.read_at = hora
    elif m.from_me and ack == ENTREGADO and m.delivered_at is None and (sube or entrega_atrasada):
        m.delivered_at = hora
    elif not sube:
        return "sin_cambio"
    changes.add(m.chat_id, m.id, new=False)
    return "ack"


def procesar_evento(
    session_factory: SessionFactory,
    client_factory: Callable[[], Any],
    evento: Mapping[str, Any],
    ahora: datetime,
) -> str:
    """Store one verified event; returns what happened (for the log: never a text or a phone)."""
    tipo, payload = evento.get("event"), evento.get("payload")
    if tipo not in EVENTOS_MENSAJE and tipo not in (EVENTO_ACK, EVENTO_EDICION):
        return "ignorado"
    if not isinstance(payload, Mapping):
        return "sin_datos"
    with session_factory() as db:
        phone = (
            db.query(WhatsappPhone)
            .filter(WhatsappPhone.session == evento.get("session"), WhatsappPhone.active.is_(True))
            .one_or_none()
        )
        if phone is None:
            return "sesion_desconocida"
        # Before anything is read or stamped: another phone linked to this line leaves nothing here.
        motivo = rechazo(phone, numero_de(evento.get("me")))
        if motivo is not None:
            return motivo
        changes = Changes()
        waha_id = payload.get("id")
        if tipo in EVENTOS_MENSAJE:
            resultado = _guardar_mensaje(db, phone, payload, client_factory, changes)
        elif tipo == EVENTO_ACK:
            resultado = _subir_ack(db, phone, payload, _hora_evento(evento, ahora), changes)
        else:
            waha_id = edicion.id_guardado(
                db, phone, payload
            )  # the edited message: the edit has an id of its own, never stored
            resultado = edicion.recibir(db, phone, waha_id, payload, changes) or SIN_MENSAJE
        # The poll reads this: a line fed by the webhook is polled every 30 minutes instead of 5. Not for a familiar
        # chat's event: the line's webhook time (and so its poll mode) must never tell anyone a familiar was active.
        if not _de_familiar(db, phone.id, waha_id):
            phone.webhook_last_at = ahora
        db.commit()
        if tipo != EVENTO_ACK:  # before telling the open inboxes, so they read the chat already closed
            auto_done.review(db, changes, edited=tipo == EVENTO_EDICION, now=ahora)
        publish_changes(db, changes)
        return resultado
