"""The internal numbers list (WAHA stage 1 PR3; owner L18, L19): phones of our own staff and areas. A chat whose number
is exactly one of them is `interno` (see `whatsapp_vinculos`): never linked to a customer, never in customer metrics.
Kept as WhatsApp's full digits (549 + area code + number, as a chat's `peer_phone`). Removing one deactivates its
row, so its chats return to their own state and adding it again reuses the row. Every change from Pricing is audited
in `auditoria` (`entidad_id` = the row id). The numbers are seeded from a local file, never from git."""

from __future__ import annotations

from typing import List, Optional

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.whatsapp import WhatsappNumeroInterno
from app.services import whatsapp_vinculos
from app.services import telefonos
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp_accesos import es_familiar

I = WhatsappNumeroInterno
ETIQUETA_POR_DEFECTO = "Interno"


def telefono(valor: str) -> str:
    """WhatsApp's full digits of an Argentine phone (549 + its 10 digits with area code), else ContactoError 422. The
    digits are normalized like the Anura calls (`services.telefonos`), so an old mobile written with the 15 is kept."""
    nacional = telefonos.normalizar(valor)
    if len(nacional) != telefonos.NACIONAL:
        raise ContactoError("Escribí el número con su característica: 11 2345-6789 o +54 9 11 2345-6789")
    return f"549{nacional}"


def _etiqueta(valor: Optional[str]) -> str:
    etiqueta = (valor or "").strip()
    if not etiqueta:
        raise ContactoError("Poné una etiqueta (persona o área)")
    return etiqueta[:100]


def _auditar(db: Session, usuario_id: int, tipo: TipoAccion, fila: I, antes, despues) -> None:
    db.add(
        Auditoria(
            **de_entidad(tipo, fila.id),
            usuario_id=usuario_id,
            tipo_accion=tipo,
            valores_anteriores=antes,
            valores_nuevos=despues,
        )
    )


def listar(db: Session) -> List[I]:
    return list(db.scalars(select(I).where(I.active.is_(True)).order_by(I.label, I.id)))


def alta(db: Session, digitos: str, etiqueta: str, usuario_id: Optional[int]) -> Optional[I]:
    """Add (or reactivate) one number; None when it is already active, also when another user added it between the
    check and the insert (the phone's unique key). No commit, no audit."""
    fila = db.scalar(select(I).where(I.phone == digitos))
    if fila is not None and fila.active:
        return None
    if fila is not None:
        # Only if still inactive: another user reactivating it meanwhile is "already there".
        reactivada = db.execute(
            update(I)
            .where(I.id == fila.id, I.active.is_(False))
            .values(active=True, label=etiqueta, created_by=usuario_id)
            .execution_options(synchronize_session=False)
        ).rowcount
        if reactivada == 0:
            return None
        fila = db.get(I, fila.id)
        db.refresh(fila)
        return fila
    try:
        # A savepoint: a race undoes only this insert, never earlier work of the session.
        with db.begin_nested():
            fila = I(phone=digitos, label=etiqueta, created_by=usuario_id)
            db.add(fila)
    except IntegrityError:
        return None
    return fila


def agregar(db: Session, valor: str, etiqueta: Optional[str], usuario_id: int) -> I:
    """Add a number to the list (409 when it is there). Audited. Commits."""
    return _agregar(db, telefono(valor), etiqueta, usuario_id)


def _agregar(db: Session, digitos: str, etiqueta: Optional[str], usuario_id: int) -> I:
    etiqueta = _etiqueta(etiqueta)
    fila = alta(db, digitos, etiqueta, usuario_id)
    if fila is None:
        raise ContactoError("Ese número ya es interno", status=409)
    _auditar(
        db, usuario_id, TipoAccion.WHATSAPP_INTERNO_AGREGADO, fila, None, {"telefono": digitos, "etiqueta": etiqueta}
    )
    db.commit()
    return fila


def marcar_chat(db: Session, chat_id: int, etiqueta: Optional[str], usuario_id: int) -> I:
    """ "Marcar como interno": add the chat's own number (its exact digits, so it matches this chat), labelled with its
    WhatsApp contact name unless one is given. A familiar chat is a 404 for anyone but its line's owner and a 409 for
    the owner: the list is global and would label other lines' chats with this contact's name (familiar plan #21)."""
    chat = whatsapp_vinculos.chat_individual(db, chat_id, usuario_id)
    if es_familiar(db, chat.phone_id, chat.peer_phone):
        raise ContactoError("Es un chat familiar; no se marca como interno.", status=409)
    if chat.link_status == "vinculado":
        raise ContactoError("El chat está vinculado a un cliente: desvinculalo primero", status=409)
    return _agregar(db, chat.peer_phone, etiqueta or chat.contact_name or ETIQUETA_POR_DEFECTO, usuario_id)


def _activa(db: Session, interno_id: int) -> I:
    fila = db.get(I, interno_id)
    if fila is None or not fila.active:
        raise ContactoError("Número interno no encontrado", status=404)
    return fila


def _cambiar(db: Session, fila: I, valores: dict) -> None:
    """Only if still active with the label read (a concurrent edit or removal is a 409)."""
    cambiadas = db.execute(
        update(I)
        .where(I.id == fila.id, I.active.is_(True), I.label == fila.label)
        .values(**valores)
        .execution_options(synchronize_session=False)
    ).rowcount
    if cambiadas == 0:
        raise ContactoError("Otro usuario acaba de cambiar este número: recargá la vista", status=409)


def editar(db: Session, interno_id: int, etiqueta: Optional[str], usuario_id: int) -> I:
    fila = _activa(db, interno_id)
    nueva, anterior = _etiqueta(etiqueta), fila.label
    if nueva != anterior:
        _cambiar(db, fila, {"label": nueva})
        _auditar(db, usuario_id, TipoAccion.WHATSAPP_INTERNO_EDITADO, fila, {"etiqueta": anterior}, {"etiqueta": nueva})
        db.commit()
        db.refresh(fila)
    return fila


def quitar(db: Session, interno_id: int, usuario_id: int) -> None:
    """Deactivate it: its chats return to their own state. Audited. Commits."""
    fila = _activa(db, interno_id)
    _cambiar(db, fila, {"active": False})
    _auditar(
        db,
        usuario_id,
        TipoAccion.WHATSAPP_INTERNO_BORRADO,
        fila,
        {"telefono": fila.phone, "etiqueta": fila.label},
        None,
    )
    db.commit()
