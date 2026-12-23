"""WhatsApp "Crear cliente" (owner 23/12): what a chat offers to preload the customer form with, and the link of the
chat to the customer once created ("y si se carga se auto vincule").

`sugerencias` only suggests: a person accepts each one. It reads the customer's own messages (never ours nor deleted
ones) among the chat's latest `ULTIMOS`:
- a CUIT/CUIL with a right check digit;
- a DNI when the text says so ("DNI 30.111.222") or the whole message is one: any other 7-8 digits may be an order, a
  price or a phone;
- an email.
It also answers the customers that already have the chat's phone, to link one instead of creating a duplicate.

A number has one create at a time (`bloquear_numero`, `reclamo_del_numero`): the link covers its chats on every line of
ours, and GBP cannot undo a second customer.

`vincular_chat` runs in the transaction that saves the customer, whoever ends the create (the request, the
`odoo.clientes` worker or a person resolving it), with the permission and the rules of the manual link
(`whatsapp_vinculos.vincular`): both are saved or, if the process dies, neither, and the claim that keeps the chat is
still there. It works in a savepoint and never raises: a link that fails leaves the customer to be saved and the chat
as it was.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Optional

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session, aliased

from app.core.database import release_connection
from app.models.odoo_cliente import AltaClienteEnCurso
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappChat, WhatsappMessage
from app.services import telefonos, whatsapp_vinculos
from app.services.afip_service import validar_cuit
from app.services.anura.registro import clientes_de
from app.services.cliente_contacto import ContactoError
from app.services.permisos_service import verificar_permiso
from app.services.whatsapp import live

logger = logging.getLogger(__name__)

PERMISO_VINCULAR = "whatsapp.vincular"
# Where a create's claim (`AltaClienteEnCurso.datos`) keeps the chat it started from.
CLAVE_CHAT = "whatsapp_chat_id"
ULTIMOS = 200
MAX_POR_TIPO = 3

_NUMERO_DNI = r"[0-9]{1,2}\.?[0-9]{3}\.?[0-9]{3}"
_CUIT = re.compile(
    r"(?<![0-9])(?:20|23|24|27|30|33|34)[-. ]?[0-9]{2}\.?[0-9]{3}\.?[0-9]{3}[-. ]?[0-9](?![0-9])", re.ASCII
)
_DNI = re.compile(rf"\bdni\b[^0-9]{{0,15}}({_NUMERO_DNI})(?![0-9])", re.IGNORECASE)
_SOLO_DNI = re.compile(rf"\s*({_NUMERO_DNI})\s*\.?\s*")
# Bounded and tried only where a word starts: a customer can send a huge text without spaces.
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}", re.ASCII)


def _digitos(texto: str) -> str:
    return re.sub(r"[^0-9]", "", texto)


def _documentos(texto: str) -> Iterable[tuple[str, str]]:
    for encontrado in _CUIT.findall(texto):
        if validar_cuit(_digitos(encontrado)):
            yield "CUIT", _digitos(encontrado)
    solo = _SOLO_DNI.fullmatch(texto)
    for encontrado in [solo.group(1)] if solo else _DNI.findall(texto):
        yield "DNI", _digitos(encontrado)


def sugerencias(db: Session, chat_id: int, telefono: str) -> dict[str, Any]:
    """`{clientes, documentos, emails}` of a chat the caller checked the user may read, the newest first."""
    mensajes = (
        db.query(WhatsappMessage.body)
        .filter(
            WhatsappMessage.chat_id == chat_id,
            WhatsappMessage.from_me.is_(False),
            WhatsappMessage.body.isnot(None),
            WhatsappMessage.revoked_at.is_(None),
        )
        .order_by(WhatsappMessage.ts.desc(), WhatsappMessage.id.desc())
        .limit(ULTIMOS)
    )
    # Dicts keep the first time each one is seen: the newest message that says it.
    documentos: dict[tuple[str, str], None] = {}
    emails: dict[str, None] = {}
    for (texto,) in mensajes:
        documentos.update(dict.fromkeys(_documentos(texto)))
        emails.update(dict.fromkeys(e.lower() for e in _EMAIL.findall(texto)))
    numero = telefonos.externo(telefono)
    return {
        "clientes": clientes_de(db, [numero]).get(numero, []) if numero else [],
        "documentos": [{"tipo": tipo, "numero": n} for tipo, n in list(documentos)[:MAX_POR_TIPO]],
        "emails": list(emails)[:MAX_POR_TIPO],
    }


def _telefono(db: Session, chat_id: int) -> Optional[str]:
    return db.scalar(select(WhatsappChat.peer_phone).where(WhatsappChat.id == chat_id))


def cliente_del_chat(db: Session, chat_id: int) -> Optional[int]:
    return db.scalar(select(WhatsappChat.cust_id).where(WhatsappChat.id == chat_id))


def bloquear_numero(db: Session, chat_id: int) -> None:
    """Hold the chat's number until this transaction ends: two creates of it, from any line, never check at once.
    PostgreSQL only (the unit tests' SQLite has a single writer)."""
    if db.get_bind().dialect.name == "postgresql":
        numero = _telefono(db, chat_id) or f"chat:{chat_id}"
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('whatsapp_alta:' || :n, 0))"), {"n": numero})


def reclamo_del_numero(
    db: Session, chat_id: int, salvo_documento: Optional[str] = None
) -> Optional[AltaClienteEnCurso]:
    """The claim of the create started from this chat or from another chat of its number, the oldest one."""
    chat_del_reclamo = AltaClienteEnCurso.datos[CLAVE_CHAT].as_integer()
    telefono = _telefono(db, chat_id)
    del_numero = select(WhatsappChat.id).where(
        WhatsappChat.id == chat_id if telefono is None else WhatsappChat.peer_phone == telefono
    )
    consulta = select(AltaClienteEnCurso).where(chat_del_reclamo.in_(del_numero))
    if salvo_documento is not None:
        consulta = consulta.where(AltaClienteEnCurso.documento != salvo_documento)
    return db.scalars(consulta.order_by(AltaClienteEnCurso.creado_el).limit(1)).first()


def vincular_chat(db: Session, chat_id: Optional[int], cust_id: int, usuario_id: Optional[int]) -> Optional[int]:
    """Link the chat a create started from to its customer, on behalf of `usuario_id`; the chat id when it is linked to
    that customer, else None. The caller commits."""
    if chat_id is None or usuario_id is None:
        return None
    db.flush()  # outside the savepoint: a customer that cannot be saved is the caller's error, not a failed link
    try:
        usuario = db.get(Usuario, usuario_id)
        if usuario is None or not usuario.activo or not verificar_permiso(db, usuario, PERMISO_VINCULAR):
            return None
        chat = db.get(WhatsappChat, chat_id)
        if chat is not None and chat.cust_id == cust_id:
            return chat_id
        with db.begin_nested():
            whatsapp_vinculos.vincular(db, chat_id, cust_id, usuario_id, commit=False)
        return chat_id
    except ContactoError as error:
        logger.warning("whatsapp.alta: chat %s not linked to new cust_id %s (%s)", chat_id, cust_id, error.status)
    except Exception as error:  # noqa: BLE001 - the customer is created: a failed link never fails the create
        logger.error("whatsapp.alta: chat %s not linked to new cust_id %s (%s)", chat_id, cust_id, type(error).__name__)
    return None


def avisar_vinculo(db: Session, chat_id: Optional[int]) -> None:
    """Tell the open inboxes and top bars that a create linked this chat (`vincular_chat`'s answer) and its number's
    chats on our other lines. Call it after the commit; best-effort, and it leaves no transaction open."""
    if chat_id is None:
        return
    try:
        otro = aliased(WhatsappChat)
        mismo_numero = or_(otro.id == WhatsappChat.id, otro.peer_phone == WhatsappChat.peer_phone)
        vinculados = db.scalars(
            select(otro.id)
            .join(WhatsappChat, mismo_numero)
            .where(WhatsappChat.id == chat_id, otro.cust_id == WhatsappChat.cust_id, otro.is_group.is_(False))
        ).all()
        live.publish_assigned(db, vinculados)
        release_connection(db)
    except Exception as error:  # noqa: BLE001 - the link is saved: the notice never fails the create
        db.rollback()
        logger.warning("whatsapp.alta: link of chat %s not told to the inboxes (%s)", chat_id, type(error).__name__)
