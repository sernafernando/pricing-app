"""WhatsApp chat numbers linked to GBP customers, and each chat's state (WAHA stage 1 PR3; owner L13, L15, L17-L19;
handoffs/waha-etapa1-diseno.md section c and "Chat states").

A 1:1 chat with a known number has one effective state, computed at query time:
- `interno`: its number is in the active internal numbers list (our staff and areas). It wins over the stored state,
  and removing the number returns the chat to its own state.
- `pendiente` with `volvio_a_escribir`: it was discarded (`no_cliente`) and an inbound message arrived after that
  (owner L17).
- else the stored `link_status`: pendiente, vinculado (it has a customer), prospecto or no_cliente.

Linker A searches the pending and prospect numbers by digits or WhatsApp contact name; linker B lists them per state.
Both list one row per number: a number that wrote to several of our lines is its latest chat there, with the count of
its lines, and linking, unlinking or changing its state applies to all its chats the user may see (a familiar chat the
user may not see is never listed nor touched).
Linking keeps the chat's phone as the customer's contact (source whatsapp) when the customer lacks it. Every change
is audited in `auditoria` (`entidad_id` = the chat id) and conditioned on the state read, so a concurrent change of the
same chat is a 409, never a silent overwrite."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy import and_, case, exists, func, not_, or_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql import util as sql_util

from app.models.auditoria import ENTIDAD_WHATSAPP_CHAT, Auditoria, TipoAccion, de_entidad
from app.models.tb_customer import TBCustomer
from app.models.whatsapp import WhatsappChat, WhatsappNumeroInterno, WhatsappPhone
from app.services import cliente_contacto
from app.services.cliente_contacto import COMP_ID, ContactoError
from app.services import telefonos
from app.services.clientes_busqueda import condicion_busqueda
from app.services.whatsapp_accesos import es_familiar, oculto_familiar

ESTADOS = ("pendiente", "prospecto", "no_cliente", "interno")  # linker B's tabs
ESTADOS_ELEGIBLES = ("pendiente", "prospecto", "no_cliente")  # what a user sets by hand
LINKER_A = ("pendiente", "prospecto")
SUGERIR_INTERNO = "gauss"  # a contact name with it is offered as "¿interno?" (owner L18), never marked automatically
_ACENTOS = {"á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ü": "u", "ñ": "n"}

C = WhatsappChat
I = WhatsappNumeroInterno


@dataclass
class Numero:
    chat_id: int
    telefono: str
    nombre: Optional[str]
    telefono_whatsapp: str
    estado: str
    volvio_a_escribir: bool
    nota: Optional[str]
    ultimo_mensaje: Optional[datetime]
    interno: Optional[str]
    sugerido_interno: bool
    lineas: int = 1  # our lines this number wrote to (its chats the user may see)


def _fold_sql(column):
    """`column` lowercased with Spanish accents folded, in SQL (both cases: SQLite's lower() is ASCII-only)."""
    out = func.lower(column)
    for acentuada, simple in _ACENTOS.items():
        out = func.replace(func.replace(out, acentuada, simple), acentuada.upper(), simple)
    return out


def _fold(texto: str) -> str:
    sin_marcas = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in sin_marcas if not unicodedata.combining(c))


def _interno():
    """The active internal number of a chat: exactly its full digits (country + area + number), never a suffix."""
    return and_(I.active.is_(True), I.phone == C.peer_phone)


def columnas_estado():
    es_interno = exists().where(_interno())
    volvio = and_(C.link_status == "no_cliente", C.last_inbound_at > C.link_status_at)
    estado = case((es_interno, "interno"), (volvio, "pendiente"), else_=C.link_status)
    etiqueta = select(I.label).where(_interno()).order_by(I.id).limit(1).scalar_subquery()
    sugerido = and_(estado.in_(LINKER_A), _fold_sql(C.contact_name).like(f"%{SUGERIR_INTERNO}%"))
    return estado, volvio, etiqueta, sugerido


class ChatFamiliar(ContactoError):
    """409 `chat_familiar`: a familiar chat is never linked to a customer (its number would reach the customer's
    contacts, which everyone reads)."""

    codigo = "chat_familiar"

    def __init__(self) -> None:
        super().__init__("Es un chat familiar; no se vincula a clientes.", status=409)


def _base(estado, volvio, etiqueta, sugerido, usuario_id: Optional[int]):
    """1:1 chats with a known number, as linker rows; familiar chats only for their line's owner (None = for no one)."""
    return (
        select(
            C.id,
            C.peer_phone,
            C.contact_name,
            WhatsappPhone.label.label("telefono_whatsapp"),
            estado.label("estado"),
            and_(volvio, estado == "pendiente").label("volvio"),
            C.link_status_note,
            C.last_message_at,
            etiqueta.label("interno"),
            sugerido.label("sugerido"),
        )
        .join(WhatsappPhone, WhatsappPhone.id == C.phone_id)
        .where(C.is_group.is_(False), C.peer_phone.isnot(None), not_(oculto_familiar(usuario_id)))
    )


def _por_numero(estado, volvio, etiqueta, sugerido, usuario_id: Optional[int]):
    """`_base` with, per row, its place among the chats of its number (`orden`: 1 = the latest) and how many they
    are (`lineas`); a number's row is its `orden` 1."""
    return _base(estado, volvio, etiqueta, sugerido, usuario_id).add_columns(
        func.row_number().over(partition_by=C.peer_phone, order_by=_orden()).label("orden"),
        func.count().over(partition_by=C.peer_phone).label("lineas"),
    )


def _numeros(usuario_id: Optional[int]):
    """One row per number (subquery): its latest chat the user may see."""
    filas = _por_numero(*columnas_estado(), usuario_id).subquery()
    return select(filas).where(filas.c.orden == 1).subquery()


def busqueda_chat(q: Optional[str]):
    """A query with letters matches the WhatsApp contact name (accents folded); otherwise its digits match the
    number, normalized like the Anura calls (`services.telefonos`: prefixes and an old `15` dropped, so `11 2345-6789`
    and `11 15 2345-6789` find 5491123456789). `%` and `_` are literal. None = no filter."""
    q = (q or "").strip()
    if not q:
        return None
    if re.search(r"[^\W\d_]", q):
        literal = re.sub(r"([\\%_])", r"\\\1", _fold(q))
        return _fold_sql(C.contact_name).like(f"%{literal}%", escape="\\")
    digitos = telefonos.normalizar(q)
    return C.peer_phone.like(f"%{digitos}%") if digitos else None


def _busqueda_numero(q: Optional[str], filas):
    """`busqueda_chat` on a `_numeros` row (its latest chat's name and its number)."""
    filtro = busqueda_chat(q)
    if filtro is None:
        return None
    return _sobre(filtro, filas)


def _sobre(expresion, filas):
    """`expresion`, written on the chat columns, on the same columns of `filas`."""
    return sql_util.ClauseAdapter(filas).traverse(expresion)


def _numero(row) -> Numero:
    return Numero(
        chat_id=row.id,
        telefono=row.peer_phone,
        nombre=row.contact_name,
        telefono_whatsapp=row.telefono_whatsapp,
        estado=row.estado,
        volvio_a_escribir=bool(row.volvio),
        nota=row.link_status_note,
        ultimo_mensaje=row.last_message_at,
        interno=row.interno,
        sugerido_interno=bool(row.sugerido),
        lineas=getattr(row, "lineas", 1),
    )


def _orden(tabla=C):
    return (tabla.last_message_at.desc().nulls_last(), tabla.id.desc())


def buscar_numeros(db: Session, q: Optional[str], limit: int = 20, *, usuario_id: Optional[int] = None) -> List[Numero]:
    """Linker A (owner L13, L19): the pending and prospect numbers, newest first; linked, discarded and internal
    ones never appear."""
    filas = _numeros(usuario_id)
    query = select(filas).where(filas.c.estado.in_(LINKER_A))
    filtro = _busqueda_numero(q, filas)
    if filtro is not None:
        query = query.where(filtro)
    return [_numero(r) for r in db.execute(query.order_by(*_orden(filas.c)).limit(limit))]


def listar_numeros(
    db: Session, estado_pedido: str, q: Optional[str], limit: int, offset: int, *, usuario_id: Optional[int] = None
) -> tuple[List[Numero], int, Dict[str, int]]:
    """Linker B: one tab per state (the Internos tab also lists the "¿interno?" name suggestions), its total and the
    count of every tab, each one what its tab lists without the search (a suggestion counts in Pendientes and in
    Internos)."""
    filas = _numeros(usuario_id)
    tab_interno = or_(filas.c.estado == "interno", filas.c.sugerido)
    condicion = tab_interno if estado_pedido == "interno" else filas.c.estado == estado_pedido
    query = select(filas).where(condicion)
    filtro = _busqueda_numero(q, filas)
    if filtro is not None:
        query = query.where(filtro)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    items = [_numero(r) for r in db.execute(query.order_by(*_orden(filas.c)).limit(limit).offset(offset))]
    conteos = {e: 0 for e in ESTADOS}
    for estado, n in db.execute(select(filas.c.estado, func.count()).group_by(filas.c.estado)):
        if estado in conteos:
            conteos[estado] = n
    conteos["interno"] = db.scalar(select(func.count()).select_from(filas).where(tab_interno))
    return items, total, conteos


def numero(db: Session, chat_id: int, *, usuario_id: Optional[int] = None) -> Numero:
    filas = _por_numero(*columnas_estado(), usuario_id).subquery()
    row = db.execute(select(filas).where(filas.c.id == chat_id)).one_or_none()
    if row is None:
        raise ContactoError("Chat no encontrado", status=404)
    return _numero(row)


def chat_individual(db: Session, chat_id: int, usuario_id: Optional[int] = None) -> WhatsappChat:
    """A 1:1 chat with a number that user `usuario_id` may act on (a familiar chat only for its line's owner; None =
    no user, never a familiar chat), else 404."""
    chat = db.scalar(
        select(C)
        .join(WhatsappPhone, WhatsappPhone.id == C.phone_id)
        .where(C.id == chat_id, C.is_group.is_(False), C.peer_phone.isnot(None), not_(oculto_familiar(usuario_id)))
    )
    if chat is None:
        raise ContactoError("Chat no encontrado", status=404)
    return chat


def _chats_del_numero(db: Session, chat: WhatsappChat, usuario_id: Optional[int]) -> List[WhatsappChat]:
    """`chat` first, then the other chats of its number that user `usuario_id` may see (the same number on our other
    lines), by id. A familiar chat the user may not see is never among them."""
    otros = db.scalars(
        select(C)
        .join(WhatsappPhone, WhatsappPhone.id == C.phone_id)
        .where(
            C.peer_phone == chat.peer_phone,
            C.id != chat.id,
            C.is_group.is_(False),
            not_(oculto_familiar(usuario_id)),
        )
        .order_by(C.id)
    )
    return [chat, *otros]


def _por_id(chats: List[WhatsappChat]) -> List[WhatsappChat]:
    """The chats in id order: every write over several chats locks them in the same order, so two users acting on the
    same number at once get a 409, never a deadlock."""
    return sorted(chats, key=lambda c: c.id)


def _es_interno(db: Session, chat: WhatsappChat) -> bool:
    """The same exact match as `_interno()` (the lists), for the writes."""
    return bool(db.scalar(select(I.id).where(I.active.is_(True), I.phone == chat.peer_phone).limit(1)))


def _volvio(chat: WhatsappChat) -> bool:
    return bool(
        chat.link_status == "no_cliente"
        and chat.last_inbound_at is not None
        and chat.link_status_at is not None
        and chat.last_inbound_at > chat.link_status_at
    )


def _cambiar(db: Session, chat: WhatsappChat, valores: dict) -> None:
    """Write `valores` only if the chat is still as it was read (state, its time and customer): else 409."""
    cambiadas = db.execute(
        update(WhatsappChat)
        .where(
            WhatsappChat.id == chat.id,
            WhatsappChat.link_status == chat.link_status,
            WhatsappChat.link_status_at.is_not_distinct_from(chat.link_status_at),
            WhatsappChat.cust_id.is_not_distinct_from(chat.cust_id),
        )
        .values(**valores)
        .execution_options(synchronize_session=False)
    ).rowcount
    if cambiadas == 0:
        raise ContactoError("Otro usuario acaba de cambiar este chat: recargá la vista", status=409)


def _auditar(db: Session, usuario_id: int, chat_id: int, antes: dict, despues: dict) -> None:
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.WHATSAPP_CHAT_ESTADO, chat_id),
            usuario_id=usuario_id,
            tipo_accion=TipoAccion.WHATSAPP_CHAT_ESTADO,
            valores_anteriores=antes,
            valores_nuevos=despues,
        )
    )


def vincular(db: Session, chat_id: int, cust_id: int, usuario_id: int) -> "cliente_contacto.DatosCliente":
    """Link a chat's number to a GBP customer (a pending or prospect chat, or a discarded one). The phone is kept as
    the customer's contact (source whatsapp) when the customer lacks it. Audited. Commits and answers the customer's
    effective contact data, read before the commit: a customer gone meanwhile is a 404 with nothing linked."""
    chat = chat_individual(db, chat_id, usuario_id)
    if es_familiar(db, chat.phone_id, chat.peer_phone):
        raise ChatFamiliar()
    if _es_interno(db, chat):
        raise ContactoError("Es un número interno: no se vincula a clientes", status=409)
    if chat.link_status == "vinculado":
        raise ContactoError("El chat ya está vinculado: desvinculalo primero", status=409)
    cliente_contacto.cliente_existente(db, cust_id)
    # The number on our other lines too, except a chat already linked or familiar there (never linked to customers).
    chats = _por_id(
        [
            c
            for c in _chats_del_numero(db, chat, usuario_id)
            if c is chat or (c.link_status != "vinculado" and not es_familiar(db, c.phone_id, c.peer_phone))
        ]
    )
    antes = {c.id: {"estado": c.link_status, "cust_id": None} for c in chats}
    ahora = datetime.now(timezone.utc)
    for c in chats:
        _cambiar(
            db,
            c,
            {
                "cust_id": cust_id,
                "link_source": "manual",
                "linked_by": usuario_id,
                "linked_at": ahora,
                "link_status": "vinculado",
                "link_status_by": usuario_id,
                "link_status_at": ahora,
                "link_status_note": None,
            },
        )
    despues = {"estado": "vinculado", "cust_id": cust_id}
    try:
        contacto = cliente_contacto.agregar_contacto(
            db, cust_id, "telefono", f"+{chat.peer_phone}", usuario_id, fuente="whatsapp", commit=False
        )
        # Which contact this link added, so undoing the link can remove exactly that one (never an older one).
        despues["contacto_id"] = contacto.id
    except ContactoError as error:
        # 409: the customer already has it; 422: not a phone a contact can keep (too short). The link stands.
        if error.status not in (409, 422):
            raise
    for c in chats:
        _auditar(db, usuario_id, c.id, antes[c.id], despues)
    db.flush()
    datos = cliente_contacto.datos_clientes(db, [cust_id]).get(cust_id)
    if datos is None:  # gone from the company 1 mirror since it was checked
        db.rollback()
        raise ContactoError("Cliente no encontrado", status=404)
    db.commit()
    return datos


def _contacto_del_vinculo(db: Session, chat: WhatsappChat) -> Optional[int]:
    """The contact the chat's current link added to its customer (`vincular` audits its id), or None when that link
    added none (the customer already had the phone)."""
    ultimo = db.scalar(
        select(Auditoria)
        .where(
            Auditoria.tipo_accion == TipoAccion.WHATSAPP_CHAT_ESTADO,
            or_(
                and_(Auditoria.entidad_tipo == ENTIDAD_WHATSAPP_CHAT, Auditoria.entidad_id == chat.id),
                # written before the entity columns and not backfilled yet: the chat id sits in `item_id`
                and_(Auditoria.entidad_id.is_(None), Auditoria.item_id == chat.id),
            ),
        )
        .order_by(Auditoria.id.desc())
        .limit(1)
    )
    nuevos = (ultimo.valores_nuevos or {}) if ultimo is not None else {}
    if nuevos.get("estado") != "vinculado" or nuevos.get("cust_id") != chat.cust_id:
        return None
    return nuevos.get("contacto_id")


def desvincular(db: Session, chat_id: int, usuario_id: int, quitar_contacto: bool = False) -> None:
    """Unlink a chat: back to pending. The phone stays as the customer's contact (removed from there if wrong),
    unless `quitar_contacto` (the "Deshacer" right after a link): then the contact that this link added is removed too,
    never one the customer already had. Audited. Commits."""
    chat = chat_individual(db, chat_id, usuario_id)
    if chat.link_status != "vinculado":
        raise ContactoError("El chat no está vinculado", status=409)
    # The number's linked chats on our other lines too. Deshacer undoes only that link: the chats it linked together
    # (same customer and time), never an older link of another line, and the contact it added, once.
    chats = [c for c in _chats_del_numero(db, chat, usuario_id) if c.link_status == "vinculado"]
    if quitar_contacto:
        chats = [c for c in chats if c.cust_id == chat.cust_id and c.linked_at == chat.linked_at]
    contacto_id = _contacto_del_vinculo(db, chat) if quitar_contacto else None
    if contacto_id is not None:
        try:
            cliente_contacto.borrar_contacto(db, chat.cust_id, contacto_id, usuario_id, commit=False)
        except ContactoError as error:
            # 404: someone already removed it (or the customer is gone from the mirror). The unlink stands.
            if error.status != 404:
                raise
    ahora = datetime.now(timezone.utc)
    for c in _por_id(chats):
        antes = {"estado": "vinculado", "cust_id": c.cust_id}
        _cambiar(
            db,
            c,
            {
                "cust_id": None,
                "link_source": None,
                "linked_by": None,
                "linked_at": None,
                "link_status": "pendiente",
                "link_status_by": usuario_id,
                "link_status_at": ahora,
                "link_status_note": None,
            },
        )
        _auditar(db, usuario_id, c.id, antes, {"estado": "pendiente", "cust_id": None})
    db.commit()


def cambiar_estado(db: Session, chat_id: int, estado: str, nota: Optional[str], usuario_id: int) -> None:
    """Mark a chat pending, prospect or not a customer (with an optional note). A linked chat is unlinked first and an
    internal one is removed from the internal list instead. A discarded chat that wrote again can be discarded again.
    Audited. Commits."""
    if estado not in ESTADOS_ELEGIBLES:
        raise ContactoError("Estado inválido")
    chat = chat_individual(db, chat_id, usuario_id)
    if _es_interno(db, chat):
        raise ContactoError("Es un número interno: se quita desde Internos", status=409)
    if chat.link_status == "vinculado":
        raise ContactoError("El chat está vinculado: desvinculalo primero", status=409)
    if chat.link_status == estado and not _volvio(chat):
        raise ContactoError("El chat ya está en ese estado", status=409)
    # The number on our other lines too, except a linked chat there or one already in that state.
    chats = _por_id(
        [
            c
            for c in _chats_del_numero(db, chat, usuario_id)
            if c is chat or (c.link_status != "vinculado" and (c.link_status != estado or _volvio(c)))
        ]
    )
    nota = (nota or "").strip() or None
    despues = {"estado": estado, "cust_id": None}
    if nota:
        despues["nota"] = nota
    ahora = datetime.now(timezone.utc)
    for c in chats:
        # The state the user saw: a discarded chat that wrote again is pending.
        antes = {"estado": "pendiente" if _volvio(c) else c.link_status, "cust_id": None}
        _cambiar(
            db,
            c,
            {
                "link_status": estado,
                "link_status_by": usuario_id,
                "link_status_at": ahora,
                "link_status_note": nota,
            },
        )
        _auditar(db, usuario_id, c.id, antes, despues)
    db.commit()


def buscar_clientes(db: Session, q: str, limit: int) -> list[TBCustomer]:
    """Linker B: the company's customers matching `q` with the Clientes list search (any field), by name."""
    return list(
        db.scalars(
            select(TBCustomer)
            .where(TBCustomer.comp_id == COMP_ID, condicion_busqueda(q))
            .order_by(TBCustomer.cust_name, TBCustomer.cust_id)
            .limit(limit)
        )
    )
