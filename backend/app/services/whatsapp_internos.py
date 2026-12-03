"""The internal numbers list (WAHA stage 1 PR3; owner L18, L19): phones of our own staff and areas. A chat whose number
ends with one of them is `interno` (see `whatsapp_vinculos`): never linked to a customer, never in customer metrics.
Kept as comparable digits (Argentine prefixes dropped, as `cliente_contacto.normalizar`). Removing one deactivates its
row, so its chats return to their own state and adding it again reuses the row. Every change from Pricing is audited
in `auditoria` (`item_id` = the row id). The numbers are seeded from a local file, never from git."""

from __future__ import annotations

from typing import List, Optional

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion
from app.models.whatsapp import WhatsappNumeroInterno
from app.services import whatsapp_vinculos
from app.services.cliente_contacto import ContactoError, normalizar

I = WhatsappNumeroInterno
ETIQUETA_POR_DEFECTO = "Interno"


def telefono(valor: str) -> str:
    """The comparable digits of a phone, else ContactoError 422."""
    digitos = normalizar("telefono", valor or "")
    if len(digitos) < 8:
        raise ContactoError("El teléfono necesita al menos 8 dígitos")
    return digitos


def _etiqueta(valor: Optional[str]) -> str:
    etiqueta = (valor or "").strip()
    if not etiqueta:
        raise ContactoError("Poné una etiqueta (persona o área)")
    return etiqueta[:100]


def _auditar(db: Session, usuario_id: int, tipo: TipoAccion, fila: I, antes, despues) -> None:
    db.add(
        Auditoria(
            item_id=fila.id, usuario_id=usuario_id, tipo_accion=tipo, valores_anteriores=antes, valores_nuevos=despues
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
    try:
        # A savepoint: a race undoes only this insert, never earlier work of the session.
        with db.begin_nested():
            if fila is None:
                fila = I(phone=digitos, label=etiqueta, created_by=usuario_id)
                db.add(fila)
            else:
                fila.active, fila.label, fila.created_by = True, etiqueta, usuario_id
    except IntegrityError:
        return None
    return fila


def agregar(db: Session, valor: str, etiqueta: Optional[str], usuario_id: int) -> I:
    """Add a number to the list (409 when it is there). Audited. Commits."""
    digitos, etiqueta = telefono(valor), _etiqueta(etiqueta)
    fila = alta(db, digitos, etiqueta, usuario_id)
    if fila is None:
        raise ContactoError("Ese número ya es interno", status=409)
    _auditar(
        db, usuario_id, TipoAccion.WHATSAPP_INTERNO_AGREGADO, fila, None, {"telefono": digitos, "etiqueta": etiqueta}
    )
    db.commit()
    return fila


def marcar_chat(db: Session, chat_id: int, etiqueta: Optional[str], usuario_id: int) -> I:
    """ "Marcar como interno": add the chat's number, labelled with its WhatsApp contact name unless one is given."""
    chat = whatsapp_vinculos.chat_individual(db, chat_id)
    return agregar(db, chat.peer_phone, etiqueta or chat.contact_name or ETIQUETA_POR_DEFECTO, usuario_id)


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
