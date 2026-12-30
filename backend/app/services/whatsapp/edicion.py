"""Edits of a WhatsApp text (owner 28/12: "se puede agregar el botón de editar un mensaje enviado?").

From the inbox: a text of ours, up to 15 minutes after it was sent, by whoever may answer on that line, with the same
checks as a send (the line working and its own phone connected; another seller's customer asked first).
From elsewhere (the phone, the customer, or our own edit coming back): WAHA's `message.edited`, through the webhook.
Both end in `aplicar`: the message shows the new text, the one it had goes to `edit_history`. An edit made here is also
audited with the text before and after, and so is one WhatsApp did not confirm (`incierto`): if it was made, the
webhook brings it without saying who asked."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.database import release_connection
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.whatsapp import WhatsappMessage, WhatsappPhone
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp import envios
from app.services.whatsapp.live import Changes, publish_changes
from app.services.whatsapp.waha_client import WahaError
from app.services.whatsapp_accesos import Lector
from app.services.whatsapp_bandeja import PLAZO_EDICION, editable_hasta, mensaje_legible

# How far back an edited message is looked for by its bare id: WhatsApp's 15 minutes, and room for a late event.
_BUSCAR_HASTA = timedelta(days=1)
# WhatsApp names a one-to-one chat by its phone or by its LID, and may store a message under one and tell its edit
# under the other.
_OTRA_DIRECCION = {"@lid": "@c.us", "@c.us": "@lid"}
_NO_LISTA = {
    "sin_respuesta": "No se pudo consultar la línea de WhatsApp; probá de nuevo",
    "desconectada": "La línea está desconectada",
    "otro_numero": "El celular conectado a esta línea tiene otro número",
    "falta_numero": "Falta el número de esta línea: escribilo en Vincular celular, en el aviso de la Bandeja o en Estado de WhatsApp",
    "sin_conectado": "WhatsApp todavía no confirmó qué celular está conectado; probá de nuevo",
}
_VENCIDO = f"Pasaron más de {PLAZO_EDICION.seconds // 60} minutos: WhatsApp ya no deja editarlo"


class EdicionIncierta(envios.EnvioIncierto):
    """WAHA failed after taking the edit: it may have been made. If it was, the webhook brings it."""

    mensaje = "El mensaje puede haberse editado: mirá el chat en unos minutos antes de editarlo de nuevo"


def _momento(respuesta: dict[str, Any]) -> datetime:
    ts = respuesta.get("timestamp")
    return datetime.fromtimestamp(int(ts), UTC) if isinstance(ts, (int, float)) and ts > 0 else datetime.now(UTC)


def aplicar(m: WhatsappMessage, texto: str, cuando: datetime) -> bool:
    """Put `texto`, written at `cuando`, on the stored message (its row locked by the caller). False when nothing
    to show changes: it already says so (an event told twice, our own edit coming back), or a later edit is already there."""
    ultima = envios._aware(m.edited_at)
    if ultima is not None and cuando < ultima:
        return False
    if m.body == texto:  # its time is kept all the same: an older edit that arrives later must not win
        m.edited_at = cuando
        return ultima is None
    m.edit_history = [*(m.edit_history or []), {"texto": m.body, "hasta": cuando.isoformat()}]
    m.body, m.edited_at = texto, cuando
    return True


def _editable(db: Session, lector: Lector, mensaje_id: int) -> WhatsappMessage:
    """The message, if it is one this user reads (404) and a text of ours (422) still in time (409)."""
    fila = mensaje_legible(db, mensaje_id, lector)
    if fila is None:
        raise ContactoError("Mensaje no encontrado", status=404)
    m = fila[0]
    hasta = editable_hasta(m)
    if hasta is None:
        raise ContactoError("Solo se pueden editar los mensajes de texto que enviamos", status=422)
    if datetime.now(UTC) > envios._aware(hasta):
        raise ContactoError(_VENCIDO, status=409)
    return m


def editar_texto(
    db: Session,
    usuario: Any,
    lector: Lector,
    mensaje_id: int,
    texto: str,
    *,
    confirmar_cliente_ajeno: bool = False,
    sender: Optional[envios.Sender] = None,
) -> int:
    """Change the text of message `mensaje_id` in WhatsApp and here; returns its chat's id. Commits.
    Raises `ContactoError`: see `_editable`, `chat_and_route` (403/404/409) and `ClienteAjeno` (409); 409 when the line
    is not ready; 502 when WhatsApp refused (the message stays as it was); `EdicionIncierta` (502/504) when it did not
    say. The same text again changes nothing and asks WhatsApp nothing."""
    m = _editable(db, lector, mensaje_id)
    chat, phone, way = envios.chat_and_route(db, usuario, lector, m.chat_id)
    if way.phone.id != phone.id:  # he covers this chat by another line: this one is not his to write on
        raise ContactoError("Respondés este chat desde otra línea: los mensajes de esta no se editan", status=403)
    ajeno = envios.cliente_de_otro_vendedor(db, usuario.sm_id, chat.cust_id, phone)
    if ajeno and not confirmar_cliente_ajeno:
        raise envios.ClienteAjeno(ajeno)
    if m.body == texto:
        return chat.id

    # read now: no query (nor pooled connection) while WAHA answers
    chat_id, jid, waha_id, linea = chat.id, chat.jid, m.waha_id, envios.copia_de_linea(phone)
    registro = Auditoria(
        **de_entidad(TipoAccion.WHATSAPP_MENSAJE_EDITADO, chat_id),
        usuario_id=usuario.id,
        tipo_accion=TipoAccion.WHATSAPP_MENSAJE_EDITADO,
        valores_anteriores={"texto": m.body},
        valores_nuevos={
            "mensaje_id": mensaje_id,
            "phone_id": phone.id,
            "linea": phone.label,
            "texto": texto,
            **({"prestamo_id": way.loan.id} if way.loan else {}),
            **({"cliente_ajeno": True, "vendedor": ajeno} if ajeno else {}),
        },
    )
    waha = sender or envios._sender()
    try:
        release_connection(db)
        try:
            envios.comprobar_linea(waha, linea)
        except envios.LineaNoLista as error:
            raise ContactoError(_NO_LISTA[error.codigo], status=error.status) from error
        try:
            respuesta = waha.edit_text(linea.session, jid, waha_id, texto)
        except WahaError as error:
            if envios._no_salio(error):
                raise ContactoError("WhatsApp no aceptó el cambio; el mensaje quedó como estaba", status=502) from error
            registro.valores_nuevos = {**registro.valores_nuevos, "incierto": True}
            db.add(registro)
            db.commit()
            raise EdicionIncierta(504 if error.kind in envios._TIMEOUTS else 502) from error
    finally:
        if sender is None:
            waha.close()

    m = (
        db.query(WhatsappMessage)
        .filter(WhatsappMessage.id == mensaje_id)
        .populate_existing()  # the webhook may have written this same edit meanwhile
        .with_for_update()
        .one()
    )
    aplicar(m, texto, _momento(respuesta))
    db.add(registro)
    db.commit()
    avisar(db, chat_id, mensaje_id)
    return chat_id


def avisar(db: Session, chat_id: int, mensaje_id: int) -> None:
    changes = Changes()
    anotar(changes, chat_id, mensaje_id)
    publish_changes(db, changes)


def anotar(changes: Changes, chat_id: int, mensaje_id: int) -> None:
    """An edit is told as `new`: the chat list shows the last message's text, so its row is asked again."""
    changes.add(chat_id, mensaje_id, new=True)


def id_editado(payload: dict[str, Any]) -> Optional[str]:
    """The stored id of the message a `message.edited` names. The event is a message of its own
    (`{fromMe}_{chat}_{its id}[_{participant}]`) that carries the edited one's bare id: the same id with that one in
    place, so an edit only ever reaches a message of the same author in the same chat."""
    propio, editado = payload.get("id"), payload.get("editedMessageId")
    if not isinstance(propio, str) or not isinstance(editado, str) or not editado:
        return None
    partes = propio.split("_")
    if len(partes) < 3:
        return None
    participante = partes[-1:] if len(partes) > 3 and "@" in partes[-1] else []
    return "_".join([*partes[:2], editado, *participante])


def id_guardado(db: Session, phone: WhatsappPhone, payload: dict[str, Any]) -> Optional[str]:
    """`id_editado` as the message is stored: when it is not there, the only recent message of the same line, author
    and bare id under the chat's other kind of address. Still `id_editado` when none, or more than one, matches."""
    waha_id, ts = id_editado(payload), payload.get("timestamp")
    M = WhatsappMessage
    if waha_id is None or not isinstance(ts, (int, float)):
        return waha_id
    if db.query(M.id).filter(M.phone_id == phone.id, M.waha_id == waha_id).first() is not None:
        return waha_id
    autor, chat, editado = waha_id.split("_", 2)
    otra = _OTRA_DIRECCION.get(chat[chat.find("@") :])
    if otra is None:  # a group: it has one address
        return waha_id
    cuando = datetime.fromtimestamp(int(ts), UTC)
    encontrados = (
        db.query(M.waha_id)
        .filter(
            M.phone_id == phone.id,
            M.ts.between(cuando - _BUSCAR_HASTA, cuando + timedelta(minutes=1)),
            M.from_me.is_(autor == "true"),
            M.waha_id.endswith(f"{otra}_{editado}", autoescape=True),
        )
        .limit(2)
        .all()
    )
    return encontrados[0][0] if len(encontrados) == 1 else waha_id


def recibir(
    db: Session, phone: WhatsappPhone, waha_id: Optional[str], payload: dict[str, Any], changes: Changes
) -> Optional[str]:
    """Store an edit WAHA tells about on message `waha_id` (`id_guardado`). Returns what happened, None when its
    message is not stored (yet)."""
    texto, ts = payload.get("body"), payload.get("timestamp")
    if waha_id is None or not isinstance(texto, str) or not texto or not isinstance(ts, (int, float)):
        return "sin_datos"
    m = (
        db.query(WhatsappMessage)
        .filter(WhatsappMessage.phone_id == phone.id, WhatsappMessage.waha_id == waha_id)
        .with_for_update()
        .one_or_none()
    )
    if m is None:
        return None
    if not aplicar(m, texto, datetime.fromtimestamp(int(ts), UTC)):
        return "sin_cambio"
    anotar(changes, m.chat_id, m.id)
    return "editado"
