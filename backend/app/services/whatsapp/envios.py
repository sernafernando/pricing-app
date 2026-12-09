"""Send a text from the inbox (W1; handoffs/whatsapp-vendedores-plan.md Design §1, B6 of waha-bandeja-plan.md).

Owner (09/12): "Por default debería responder con el número al cuál le llegó el mensaje". The line is never chosen:
the session is the chat's own phone and the recipient is the chat's `jid`.

Who may send: `whatsapp.responder` (checked by the router) on the shared line or the user's own line. Never through a
read-only grant nor `whatsapp.ver_todas_lineas`, never the WAHA `test` session, never an inactive phone.
Idempotent by `client_id` (`whatsapp_envios`): a sent one returns its first result; one WAHA refused may send
again; one whose answer never came (a read/write timeout: it may have gone out) is `incierto` and never resent by
itself, the user checks the chat and sends anew.
The sent message is stored right away from WAHA's answer; the reconcile later matches it by `waha_id`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Optional, Protocol

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappPhone
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp.waha_client import WahaError
from app.services.whatsapp.waha_sender import WahaSender

SESION_PRUEBA = "test"
_INCIERTO = "No sabemos si el mensaje salió: mirá el chat en unos minutos antes de enviarlo de nuevo"
# The request may have reached WhatsApp: a retry could send the text twice.
_SIN_RESPUESTA = ("ReadTimeout", "WriteTimeout")


class Sender(Protocol):
    def send_text(self, session: str, chat_id: str, text: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Resultado:
    envio_id: int
    client_id: str
    estado: str
    waha_id: Optional[str]
    mensaje_id: Optional[int]


def _transporte() -> Optional[httpx.BaseTransport]:
    """The HTTP transport for WAHA (tests swap it for a fake)."""
    return None


def _sender() -> WahaSender:
    if not settings.WAHA_URL or not settings.WAHA_API_KEY:
        raise ContactoError("WhatsApp no está configurado en este servidor", status=503)
    return WahaSender(settings.WAHA_URL, settings.WAHA_API_KEY, transport=_transporte())


def _resultado(envio: WhatsappEnvio) -> Resultado:
    return Resultado(envio.id, envio.client_id, envio.estado, envio.waha_id, envio.mensaje_id)


def _linea_para_enviar(db: Session, usuario: Any, chat: WhatsappChat) -> WhatsappPhone:
    phone = db.get(WhatsappPhone, chat.phone_id)
    if phone.session == SESION_PRUEBA or not phone.active:
        raise ContactoError("Desde esta línea no se envían mensajes", status=403)
    propia = phone.sm_id is not None and usuario.sm_id is not None and phone.sm_id == usuario.sm_id
    if phone.sm_id is not None and not propia:
        raise ContactoError("Solo podés responder desde la línea compartida o desde tu línea", status=403)
    return phone


def _waha_id(answer: dict[str, Any]) -> Optional[str]:
    raw = answer.get("id")
    if isinstance(raw, dict):  # some engines answer {"id": {"_serialized": "..."}}
        raw = raw.get("_serialized")
    return raw if isinstance(raw, str) and raw else None


def _guardar_mensaje(db: Session, chat: WhatsappChat, texto: str, waha_id: str, answer: dict[str, Any]) -> int:
    existente = db.query(WhatsappMessage.id).filter(WhatsappMessage.waha_id == waha_id).scalar()
    if existente is not None:  # the reconcile got there first
        return existente
    ts = answer.get("timestamp")
    cuando = datetime.fromtimestamp(int(ts), UTC) if isinstance(ts, (int, float)) and ts > 0 else datetime.now(UTC)
    ack = answer.get("ack")
    mensaje = WhatsappMessage(
        waha_id=waha_id,
        phone_id=chat.phone_id,
        chat_id=chat.id,
        from_me=True,
        ts=cuando,
        kind="conversation",
        body=texto,
        ack=ack if isinstance(ack, int) else None,
        has_media=False,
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


def enviar_texto(
    db: Session, usuario: Any, chat_id: int, texto: str, client_id: str, *, sender: Optional[Sender] = None
) -> Resultado:
    """Send `texto` to chat `chat_id` from its own line. Raises `ContactoError` (404/403/409/502/503). Commits."""
    chat = db.get(WhatsappChat, chat_id)
    if chat is None:
        raise ContactoError("Chat no encontrado", status=404)
    phone = _linea_para_enviar(db, usuario, chat)

    envio = db.query(WhatsappEnvio).filter(WhatsappEnvio.client_id == client_id).first()
    if envio is not None and (envio.chat_id != chat.id or envio.usuario_id != usuario.id):
        raise ContactoError("Ese identificador de envío ya se usó para otro mensaje", status=409)
    if envio is not None and envio.estado == "enviado":
        return _resultado(envio)
    if envio is not None and envio.estado == "pendiente":
        raise ContactoError("Ese mensaje se está enviando", status=409)
    if envio is not None and envio.estado == "incierto":
        raise ContactoError(_INCIERTO, status=409)
    waha = sender or _sender()  # before anything is recorded: an unconfigured WAHA leaves nothing behind
    if envio is None:
        envio = WhatsappEnvio(client_id=client_id, chat_id=chat.id, usuario_id=usuario.id, texto=texto)
        db.add(envio)
    envio.texto, envio.estado, envio.error, envio.updated_at = texto, "pendiente", None, datetime.now(UTC)
    try:
        db.commit()  # recorded before WAHA is called: a concurrent retry finds it and never sends twice
    except IntegrityError as error:
        db.rollback()
        raise ContactoError("Ese mensaje se está enviando", status=409) from error

    try:
        answer = waha.send_text(phone.session, chat.jid, texto)
    except WahaError as error:
        incierto = error.kind in _SIN_RESPUESTA
        envio.estado = "incierto" if incierto else "error"
        envio.error, envio.updated_at = str(error)[:200], datetime.now(UTC)
        db.commit()
        mensaje = _INCIERTO if incierto else "WhatsApp no pudo enviar el mensaje; probá de nuevo"
        raise ContactoError(mensaje, status=502) from error

    # The text went out: from here on the send ends `enviado` whatever happens to the stored copy.
    envio.waha_id = _waha_id(answer)
    if envio.waha_id:
        try:
            envio.mensaje_id = _guardar_mensaje(db, chat, texto, envio.waha_id, answer)
        except Exception:  # noqa: BLE001 - the reconcile stores the message within 5 minutes anyway
            db.rollback()
            envio = db.get(WhatsappEnvio, envio.id)
            envio.waha_id = _waha_id(answer)
    envio.estado, envio.updated_at = "enviado", datetime.now(UTC)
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
            },
        )
    )
    db.commit()
    return _resultado(envio)
