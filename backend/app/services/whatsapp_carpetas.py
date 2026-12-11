"""WhatsApp folders and flags (handoffs/whatsapp-carpetas-plan.md S1-S7). Every write on a chat first checks that the
user reads it (`whatsapp_bandeja.chat_legible`, the inbox's own rule): folders and flags never widen who reads what.
Someone else's folder or personal flag does not exist for this user (404). Global flags are created, edited and
deleted only by `whatsapp.etiquetas_globales` (the router passes `puede_globales`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.usuario import Usuario
from app.models.whatsapp_carpetas import WhatsappCarpeta, WhatsappChatCarpeta, WhatsappChatEtiqueta, WhatsappEtiqueta
from app.services.cliente_contacto import ContactoError
from app.services.whatsapp_accesos import Lector
from app.services.whatsapp_bandeja import chat_legible

E = WhatsappEtiqueta
# Generous caps per user, so nobody fills the tables by mistake or by script (a 422 past them).
MAX_CARPETAS = 50
MAX_ETIQUETAS = 100
SIN_PERMISO_GLOBAL = "Solo quien tiene el permiso de etiquetas globales puede crearlas, cambiarlas o borrarlas"


@dataclass
class Etiqueta:
    id: int
    nombre: str
    color: str
    global_: bool


def _etiqueta(e: WhatsappEtiqueta) -> Etiqueta:
    return Etiqueta(id=e.id, nombre=e.nombre, color=e.color, global_=e.usuario_id is None)


def _guardar(db: Session, existe: str) -> None:
    """Commit, turning a name already taken (its unique index, ignoring case) into a 409."""
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise ContactoError(existe, status=409) from error


def _chat(db: Session, chat_id: int, lector: Lector) -> None:
    if not chat_legible(db, chat_id, lector):
        raise ContactoError("Chat no encontrado", status=404)


# --- Folders ---------------------------------------------------------------------------------------------------------


def carpetas(db: Session, usuario: Usuario) -> List[WhatsappCarpeta]:
    consulta = select(WhatsappCarpeta).where(WhatsappCarpeta.usuario_id == usuario.id)
    return list(db.scalars(consulta.order_by(WhatsappCarpeta.orden, func.lower(WhatsappCarpeta.nombre))))


def _carpeta(db: Session, usuario: Usuario, carpeta_id: int) -> WhatsappCarpeta:
    carpeta = db.get(WhatsappCarpeta, carpeta_id)
    if carpeta is None or carpeta.usuario_id != usuario.id:
        raise ContactoError("Carpeta no encontrada", status=404)
    return carpeta


def crear_carpeta(db: Session, usuario: Usuario, nombre: str) -> WhatsappCarpeta:
    propias = WhatsappCarpeta.usuario_id == usuario.id
    if db.scalar(select(func.count()).select_from(WhatsappCarpeta).where(propias)) >= MAX_CARPETAS:
        raise ContactoError(f"Podés tener hasta {MAX_CARPETAS} carpetas", status=422)
    ultimo = db.scalar(select(func.max(WhatsappCarpeta.orden)).where(propias))
    carpeta = WhatsappCarpeta(usuario_id=usuario.id, nombre=nombre, orden=(ultimo or 0) + 1)
    db.add(carpeta)
    _guardar(db, "Ya tenés una carpeta con ese nombre")
    return carpeta


def editar_carpeta(
    db: Session, usuario: Usuario, carpeta_id: int, nombre: Optional[str], orden: Optional[int]
) -> WhatsappCarpeta:
    carpeta = _carpeta(db, usuario, carpeta_id)
    if nombre is not None:
        carpeta.nombre = nombre
    if orden is not None:
        carpeta.orden = orden
    _guardar(db, "Ya tenés una carpeta con ese nombre")
    return carpeta


def borrar_carpeta(db: Session, usuario: Usuario, carpeta_id: int) -> None:
    """Its chats go back to the inbox (the folder rows cascade)."""
    carpeta = _carpeta(db, usuario, carpeta_id)
    db.execute(delete(WhatsappChatCarpeta).where(WhatsappChatCarpeta.carpeta_id == carpeta.id))
    db.delete(carpeta)
    db.commit()


def mover(db: Session, usuario: Usuario, lector: Lector, chat_id: int, carpeta_id: Optional[int]) -> None:
    """Put the chat in one of my folders (replacing the one it was in), or back in the inbox with None."""
    _chat(db, chat_id, lector)
    if carpeta_id is not None:
        _carpeta(db, usuario, carpeta_id)
    fila = db.get(WhatsappChatCarpeta, (usuario.id, chat_id))
    if carpeta_id is None:
        if fila is not None:
            db.delete(fila)
    elif fila is None:
        db.add(WhatsappChatCarpeta(usuario_id=usuario.id, chat_id=chat_id, carpeta_id=carpeta_id))
    else:
        fila.carpeta_id = carpeta_id
        fila.movido_at = func.now()
    try:
        db.commit()
    except IntegrityError:
        # A double click moved it first (the primary key), or another tab deleted the folder meanwhile (its FK).
        db.rollback()
        if carpeta_id is not None:
            _carpeta(db, usuario, carpeta_id)  # gone meanwhile: a 404
        fila = db.get(WhatsappChatCarpeta, (usuario.id, chat_id))
        if carpeta_id is None:
            if fila is not None:
                db.delete(fila)
        elif fila is None:
            db.add(WhatsappChatCarpeta(usuario_id=usuario.id, chat_id=chat_id, carpeta_id=carpeta_id))
        else:
            fila.carpeta_id = carpeta_id  # the last move wins
        db.commit()


# --- Flags -----------------------------------------------------------------------------------------------------------


def _visibles(usuario: Usuario):
    """The flags this user sees: the globals and his own."""
    return or_(E.usuario_id.is_(None), E.usuario_id == usuario.id)


def etiquetas(db: Session, usuario: Usuario) -> List[Etiqueta]:
    consulta = select(E).where(_visibles(usuario)).order_by(E.usuario_id.isnot(None), func.lower(E.nombre))
    return [_etiqueta(e) for e in db.scalars(consulta)]


def _propia_o_global(db: Session, usuario: Usuario, etiqueta_id: int) -> WhatsappEtiqueta:
    etiqueta = db.get(E, etiqueta_id)
    if etiqueta is None or etiqueta.usuario_id not in (None, usuario.id):
        raise ContactoError("Etiqueta no encontrada", status=404)
    return etiqueta


def _editable(db: Session, usuario: Usuario, etiqueta_id: int, puede_globales: bool) -> WhatsappEtiqueta:
    etiqueta = _propia_o_global(db, usuario, etiqueta_id)
    if etiqueta.usuario_id is None and not puede_globales:
        raise ContactoError(SIN_PERMISO_GLOBAL, status=403)
    return etiqueta


def _no_repite_global(db: Session, nombre: str) -> None:
    """A personal flag may not take a global flag's name (ignoring case): one chat would show two identical chips.
    The other way is allowed: refusing a global over a name someone uses privately would reveal that flag."""
    if db.scalar(select(E.id).where(E.usuario_id.is_(None), func.lower(E.nombre) == nombre.strip().lower())):
        raise ContactoError("Ya existe una etiqueta global con ese nombre", status=409)


def crear_etiqueta(
    db: Session, usuario: Usuario, nombre: str, color: str, es_global: bool, puede_globales: bool
) -> Etiqueta:
    if es_global and not puede_globales:
        raise ContactoError(SIN_PERMISO_GLOBAL, status=403)
    if not es_global:
        _no_repite_global(db, nombre)
    if not es_global and db.scalar(select(func.count()).select_from(E).where(E.usuario_id == usuario.id)) >= (
        MAX_ETIQUETAS
    ):
        raise ContactoError(f"Podés tener hasta {MAX_ETIQUETAS} etiquetas personales", status=422)
    etiqueta = E(usuario_id=None if es_global else usuario.id, nombre=nombre, color=color, creado_por=usuario.id)
    db.add(etiqueta)
    _guardar(db, "Ya existe una etiqueta con ese nombre")
    return _etiqueta(etiqueta)


def editar_etiqueta(
    db: Session,
    usuario: Usuario,
    etiqueta_id: int,
    nombre: Optional[str],
    color: Optional[str],
    puede_globales: bool,
) -> Etiqueta:
    etiqueta = _editable(db, usuario, etiqueta_id, puede_globales)
    if nombre is not None:
        if etiqueta.usuario_id is not None:
            _no_repite_global(db, nombre)
        etiqueta.nombre = nombre
    if color is not None:
        etiqueta.color = color
    _guardar(db, "Ya existe una etiqueta con ese nombre")
    return _etiqueta(etiqueta)


def borrar_etiqueta(db: Session, usuario: Usuario, etiqueta_id: int, puede_globales: bool) -> None:
    """It comes off every chat it was on."""
    etiqueta = _editable(db, usuario, etiqueta_id, puede_globales)
    db.execute(delete(WhatsappChatEtiqueta).where(WhatsappChatEtiqueta.etiqueta_id == etiqueta.id))
    db.delete(etiqueta)
    db.commit()


def marcar(db: Session, usuario: Usuario, lector: Lector, chat_id: int, etiqueta_id: int) -> None:
    """Put a flag (a global one or my own) on a chat I read; putting it twice changes nothing."""
    _chat(db, chat_id, lector)
    _propia_o_global(db, usuario, etiqueta_id)
    if db.get(WhatsappChatEtiqueta, (chat_id, etiqueta_id)) is None:
        db.add(WhatsappChatEtiqueta(chat_id=chat_id, etiqueta_id=etiqueta_id, puesto_por=usuario.id))
        try:
            db.commit()
        except IntegrityError:  # someone put it at the same time: it is on
            db.rollback()


def desmarcar(db: Session, usuario: Usuario, lector: Lector, chat_id: int, etiqueta_id: int) -> None:
    _chat(db, chat_id, lector)
    _propia_o_global(db, usuario, etiqueta_id)
    db.execute(
        delete(WhatsappChatEtiqueta).where(
            WhatsappChatEtiqueta.chat_id == chat_id, WhatsappChatEtiqueta.etiqueta_id == etiqueta_id
        )
    )
    db.commit()


def organizacion(db: Session, usuario: Usuario, lector: Lector, chat_id: int) -> tuple[Optional[int], List[Etiqueta]]:
    """The chat's folder in my view and the flags on it I see."""
    _chat(db, chat_id, lector)
    fila = db.get(WhatsappChatCarpeta, (usuario.id, chat_id))
    puestas = db.scalars(
        select(E)
        .join(WhatsappChatEtiqueta, WhatsappChatEtiqueta.etiqueta_id == E.id)
        .where(WhatsappChatEtiqueta.chat_id == chat_id, _visibles(usuario))
        .order_by(E.usuario_id.isnot(None), func.lower(E.nombre))
    )
    return (fila.carpeta_id if fila else None), [_etiqueta(e) for e in puestas]
