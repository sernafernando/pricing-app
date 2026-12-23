"""Mail grouped by conversation, as Thunderbird does (handoffs/mail-conversaciones-tarea.md).

A conversation is the mail of ONE mailbox joined by its Message-ID, In-Reply-To and whole References chain, never by
subject. Its key is `MailMensaje.conversacion`, else the thread the mail was stored with (`hilo_id`), else the mail
itself. `enlazar` runs when mail is stored: any mail of the mailbox naming one of the same ids joins, so replies whose
parent is missing stay together and a parent that arrives late (the night backfill reads old mail) merges them.

The grouped list pages conversations: one shows when any of its mail matches the filters, with all of its mail (sent
and other folders included). Trash and Spam stay out of it, as in the plain list; inside one of those folders a
conversation is only that folder's mail, so an action there never reaches the mail of the inbox."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Optional

from sqlalchemy import String, Text, and_, bindparam, cast, func, literal, or_, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Query, Session

from app.models.mail_mensaje import MailMensaje
from app.models.usuario import Usuario
from app.services.mail import bandeja

LARGO_EXTRACTO_CRUDO = 4000  # characters of a body read for its excerpt: never whole bodies for a list
_SEPARADORES = re.compile(r"[\s,]+")
# Every Message-ID a stored mail names, split as `_ids` does.
_IDS_SQL = (
    "regexp_split_to_array(replace(coalesce(referencias, '') || ' ' || coalesce(in_reply_to, '') || ' '"
    " || coalesce(message_id, ''), '><', '> <'), '[[:space:],]+')"
)

# Every column a row of the list or the tree needs, never the bodies.
_COLUMNAS = (
    MailMensaje.id,
    MailMensaje.buzon_id,
    MailMensaje.carpeta,
    MailMensaje.entrante,
    MailMensaje.leido,
    MailMensaje.de,
    MailMensaje.de_nombre,
    MailMensaje.para,
    MailMensaje.contraparte,
    MailMensaje.asunto,
    MailMensaje.fecha,
    MailMensaje.tiene_adjuntos,
    MailMensaje.hilo_id,
    MailMensaje.cliente_cust_id,
    MailMensaje.proveedor_id,
)
# What `fusiones` reads of each mail.
COLUMNAS_FUSION = (
    MailMensaje.id,
    MailMensaje.conversacion,
    MailMensaje.hilo_id,
    MailMensaje.message_id,
    MailMensaje.in_reply_to,
    MailMensaje.referencias,
)
CLAVE = func.coalesce(MailMensaje.conversacion, MailMensaje.hilo_id, literal("#") + cast(MailMensaje.id, String))


def _ids(texto: Optional[str]) -> list[str]:
    """The Message-IDs of a header, in order. Only `<...>` counts: old In-Reply-To headers carry prose too."""
    partes = _SEPARADORES.split((texto or "").replace("><", "> <"))
    return [p for p in partes if len(p) > 2 and p[0] == "<" and p[-1] == ">"]


def _nombra(m: Any) -> set[str]:
    return {*_ids(m.referencias), *_ids(m.in_reply_to), *_ids(m.message_id)}


def clave(m: Any) -> str:
    """`CLAVE` of a loaded mail."""
    return m.conversacion or m.hilo_id or f"#{m.id}"


def _con_clave(claves: Iterable[str]):
    """The mail of these keys: `CLAVE IN (...)`, without casting the id of every mail."""
    claves = list(claves)
    sueltos = [int(c[1:]) for c in claves if re.fullmatch(r"#\d+", c)]
    return or_(
        MailMensaje.conversacion.in_(claves),
        and_(MailMensaje.conversacion.is_(None), MailMensaje.hilo_id.in_(claves)),
        and_(MailMensaje.conversacion.is_(None), MailMensaje.hilo_id.is_(None), MailMensaje.id.in_(sueltos)),
    )


# ---------- Threading ----------


class _Grupos:
    """Union-find over keys and Message-IDs."""

    def __init__(self) -> None:
        self._padre: dict[tuple[str, str], tuple[str, str]] = {}

    def raiz(self, x: tuple[str, str]) -> tuple[str, str]:
        self._padre.setdefault(x, x)
        while self._padre[x] != x:
            self._padre[x] = self._padre[self._padre[x]]
            x = self._padre[x]
        return x

    def unir(self, a: tuple[str, str], b: tuple[str, str]) -> None:
        self._padre[self.raiz(a)] = self.raiz(b)


def fusiones(filas: Iterable[Any]) -> dict[str, str]:
    """{key: the key it joins} for the mail (`COLUMNAS_FUSION`, in id order) whose ids say it is one conversation under several keys. The
    oldest mail's key stays, so a conversation keeps its key when a new mail joins it."""
    grupos, claves = _Grupos(), []
    for m in filas:
        propia = clave(m)
        claves.append(propia)
        for i in _nombra(m):
            grupos.unir(("clave", propia), ("id", i))
    queda: dict[tuple[str, str], str] = {}
    salida = {}
    for c in dict.fromkeys(claves):
        ganadora = queda.setdefault(grupos.raiz(("clave", c)), c)
        if ganadora != c:
            salida[c] = ganadora
    return salida


def _nombran(db: Session, ids: list[str]):
    """The mail naming any of these ids. shortcut: it reads the mailbox's ids once per stored batch (136 ms with 35,000
    mails, the biggest has 2,904); a GIN index on the expression takes it to 29 ms if mailboxes grow past that."""
    if db.get_bind().dialect.name == "postgresql":
        return text(f"{_IDS_SQL} && :ids_mail").bindparams(bindparam("ids_mail", ids, type_=ARRAY(Text)))
    campos = (MailMensaje.referencias, MailMensaje.in_reply_to, MailMensaje.message_id)  # tests on SQLite
    return or_(*(c.contains(i, autoescape=True) for i in ids for c in campos))


def aplicar(db: Session, buzon_id: int, cambios: dict[str, str]) -> int:
    """Rewrite the key of the joined conversations. Returns how many mails changed."""
    por_ganadora: dict[str, list[str]] = defaultdict(list)
    for perdedora, ganadora in cambios.items():
        por_ganadora[ganadora].append(perdedora)
    return sum(
        db.query(MailMensaje)
        .filter(MailMensaje.buzon_id == buzon_id, _con_clave(perdedoras))
        .update({MailMensaje.conversacion: ganadora}, synchronize_session=False)
        for ganadora, perdedoras in por_ganadora.items()
    )


def enlazar(db: Session, buzon_id: int, nuevas: list[MailMensaje]) -> None:
    """Join the mail just stored (flushed) with the conversations of its mailbox. The caller holds the mailbox's
    conversations lock (`sync.guardar`), so two folders storing at once never miss each other."""
    ids = sorted(set().union(*(_nombra(m) for m in nuevas)))
    if not ids:
        return
    relacionadas = (
        db.query(*COLUMNAS_FUSION)
        .filter(MailMensaje.buzon_id == buzon_id, _nombran(db, ids))
        .order_by(MailMensaje.id)
        .all()
    )
    aplicar(db, buzon_id, fusiones(relacionadas))


# ---------- The grouped list ----------


@dataclass
class Conversacion:
    clave: str
    buzon_id: int
    mensajes: list[Any] = field(default_factory=list)  # oldest first
    coincidencias: list[int] = field(default_factory=list)  # the mail the search or filter matched
    extracto: str = ""


def _alcance(db: Session, buzones: list[int], carpeta_servidor: Optional[str] = None) -> Query:
    """The mail a conversation of these mailboxes may show: never Trash nor Spam, or only that folder when it is the
    one open."""
    consulta = db.query(MailMensaje).filter(MailMensaje.buzon_id.in_(buzones or [-1]))
    for buzon_id, nombres in bandeja._apartadas(db, buzones).items():
        if carpeta_servidor in nombres:
            consulta = consulta.filter(or_(MailMensaje.buzon_id != buzon_id, MailMensaje.carpeta == carpeta_servidor))
        else:
            consulta = consulta.filter(~and_(MailMensaje.buzon_id == buzon_id, MailMensaje.carpeta.in_(nombres)))
    return consulta


_ULTIMA, _ULTIMO_ID = func.max(MailMensaje.fecha), func.max(MailMensaje.id)
_ORDEN = (_ULTIMA.desc().nulls_last(), _ULTIMO_ID.desc())


def _agrupadas(db: Session, usuario: Usuario, filtros: dict) -> Optional[tuple[Query, Query]]:
    """(the filtered mail, the conversations with a match as (buzon_id, clave, newest date, newest id, mails)); None
    when `buzon_id` is not one of the user's mailboxes."""
    filtradas = bandeja._filtrada(db, usuario, **filtros)
    if filtradas is None:
        return None
    buzones = [filtros["buzon_id"]] if filtros.get("buzon_id") is not None else bandeja.buzon_ids(db, usuario)
    grupos = _alcance(db, buzones, filtros.get("carpeta_servidor"))
    if any(v for k, v in filtros.items() if k != "buzon_id"):  # "Todos" matches every mail: nothing to intersect
        con_match = filtradas.with_entities(MailMensaje.buzon_id.label("b"), CLAVE.label("c")).distinct().subquery()
        grupos = grupos.join(con_match, and_(con_match.c.b == MailMensaje.buzon_id, con_match.c.c == CLAVE))
    grupos = grupos.group_by(MailMensaje.buzon_id, CLAVE).with_entities(
        MailMensaje.buzon_id.label("buzon_id"),
        CLAVE.label("clave"),
        _ULTIMA.label("ultima"),
        _ULTIMO_ID.label("ultimo_id"),
        func.count(MailMensaje.id).label("mails"),
    )
    return filtradas, grupos


def _con_extracto(db: Session, ids: list[int]) -> dict[int, str]:
    filas = db.query(MailMensaje.id, func.substr(MailMensaje.texto, 1, LARGO_EXTRACTO_CRUDO)).filter(
        MailMensaje.id.in_(ids)
    )
    return {i: bandeja.extracto(t) for i, t in filas}


def _cronologico(m: Any) -> tuple:
    return (m.fecha is not None, m.fecha or datetime.min, m.id)


def listar(
    db: Session, usuario: Usuario, *, offset: int, limit: int, **filtros: Any
) -> Optional[tuple[int, list[Conversacion]]]:
    """(conversations, page) newest mail first; None when `buzon_id` is not one of the user's mailboxes."""
    r = _agrupadas(db, usuario, filtros)
    if r is None:
        return None
    filtradas, grupos = r
    filas = grupos.add_columns(func.count().over().label("total")).order_by(*_ORDEN).offset(offset).limit(limit).all()
    if not filas:
        return (grupos.count() if offset else 0), []
    pagina = {(f.buzon_id, f.clave): Conversacion(f.clave, f.buzon_id) for f in filas}
    claves = [f.clave for f in filas]
    buzones = sorted({f.buzon_id for f in filas})
    del_alcance = _alcance(db, buzones, filtros.get("carpeta_servidor")).filter(_con_clave(claves))
    for m in del_alcance.with_entities(*_COLUMNAS, CLAVE.label("clave")):
        if (m.buzon_id, m.clave) in pagina:  # the same thread in another of my mailboxes is another conversation
            pagina[(m.buzon_id, m.clave)].mensajes.append(m)
    for c in pagina.values():
        c.mensajes.sort(key=_cronologico)
    if filtros.get("q") or filtros.get("no_leidos") or filtros.get("vinculo"):
        coinciden = filtradas.filter(MailMensaje.buzon_id.in_(buzones), _con_clave(claves))
        for buzon_id, clave_, i in coinciden.with_entities(MailMensaje.buzon_id, CLAVE, MailMensaje.id):
            if (buzon_id, clave_) in pagina:
                pagina[(buzon_id, clave_)].coincidencias.append(i)
    # A mail deleted between the two reads may leave a conversation with none.
    conversaciones = [c for c in pagina.values() if c.mensajes]
    extractos = _con_extracto(db, [c.mensajes[-1].id for c in conversaciones])
    for c in conversaciones:
        c.extracto = extractos.get(c.mensajes[-1].id, "")
        c.coincidencias.sort()
    return filas[0].total, conversaciones


def seleccion(db: Session, usuario: Usuario, *, tope: int, **filtros: Any) -> Optional[tuple[int, int, list[Any]]]:
    """(conversations of the filter, conversations taken, their mail as (id, entrante)): the newest whole
    conversations that fit in `tope` mails; one is never cut in half."""
    r = _agrupadas(db, usuario, filtros)
    if r is None:
        return None
    grupos = r[1]
    elegidas, mails = set(), 0
    for f in grupos.order_by(*_ORDEN).limit(tope):
        if mails + f.mails > tope:
            break
        mails += f.mails
        elegidas.add((f.buzon_id, f.clave))
    if not elegidas:
        return grupos.count(), 0, []
    filas = (
        _alcance(db, sorted({b for b, _ in elegidas}), filtros.get("carpeta_servidor"))
        .filter(_con_clave(c for _, c in elegidas))
        .with_entities(MailMensaje.id, MailMensaje.entrante, MailMensaje.buzon_id, CLAVE.label("clave"))
        .order_by(*bandeja.NUEVOS_PRIMERO)
    )
    return grupos.count(), len(elegidas), [m for m in filas if (m.buzon_id, m.clave) in elegidas]


def posicion(db: Session, usuario: Usuario, mensaje_id: int, *, agrupar: bool, **filtros: Any) -> Optional[int]:
    """How many rows go before this mail in the list (or before its conversation in the grouped one), so switching
    views stays at the same mail; None when the mail is not in that list."""
    m = bandeja.mensaje_visible(db, usuario, mensaje_id)
    if m is None:
        return None
    if not agrupar:
        consulta = bandeja._filtrada(db, usuario, **filtros)
        if consulta is None or consulta.filter(MailMensaje.id == m.id).first() is None:
            return None
        return consulta.filter(_antes(MailMensaje.fecha, MailMensaje.id, m.fecha, m.id)).count()
    r = _agrupadas(db, usuario, filtros)
    if r is None:
        return None
    grupos = r[1].subquery()
    propia = db.query(grupos).filter(grupos.c.buzon_id == m.buzon_id, grupos.c.clave == clave(m)).first()
    if propia is None:
        return None
    return db.query(grupos).filter(_antes(grupos.c.ultima, grupos.c.ultimo_id, propia.ultima, propia.ultimo_id)).count()


def _antes(fecha, id_, de_fecha: Optional[datetime], de_id: int):
    """Rows before (de_fecha, de_id) in "newest first, without a date last"."""
    if de_fecha is None:
        return or_(fecha.isnot(None), id_ > de_id)
    return or_(fecha > de_fecha, and_(fecha == de_fecha, id_ > de_id))


# ---------- The tree ----------


def arbol(db: Session, m: MailMensaje) -> list[tuple[Any, int, str]]:
    """The conversation of a mail as (mail, level, excerpt): the first mail, then each reply under the one it answers.
    A mail whose parent is not here hangs from its nearest ancestor that is, else from the first mail."""
    apartadas = bandeja._apartadas(db, [m.buzon_id]).get(m.buzon_id, [])
    filas = (
        _alcance(db, [m.buzon_id], m.carpeta if m.carpeta in apartadas else None)
        .filter(_con_clave([clave(m)]))
        .with_entities(
            *_COLUMNAS,
            MailMensaje.message_id,
            MailMensaje.in_reply_to,
            MailMensaje.referencias,
            func.substr(MailMensaje.texto, 1, LARGO_EXTRACTO_CRUDO).label("inicio"),
        )
        .all()
    )
    filas.sort(key=_cronologico)
    por_message_id: dict[str, int] = {}
    for f in filas:
        for i in _ids(f.message_id):
            por_message_id.setdefault(i, f.id)
    padre: dict[int, int] = {}
    for f in filas:
        for i in [*reversed(_ids(f.referencias)), *reversed(_ids(f.in_reply_to))]:
            candidato = por_message_id.get(i)
            if candidato is not None and candidato != f.id and not _desciende(padre, candidato, f.id):
                padre[f.id] = candidato
                break
    hijos: dict[Optional[int], list[Any]] = defaultdict(list)
    for f in filas:
        hijos[padre.get(f.id)].append(f)
    salida: list[tuple[Any, int, str]] = []
    pendientes = [(f, min(n, 1)) for n, f in enumerate(hijos[None])][::-1]
    while pendientes:
        f, nivel = pendientes.pop()
        salida.append((f, nivel, bandeja.extracto(f.inicio)))
        pendientes += [(h, nivel + 1) for h in reversed(hijos[f.id])]
    return salida


def _desciende(padre: dict[int, int], de: int, ancestro: int) -> bool:
    """Whether `de` hangs from `ancestro`: broken headers may name each other in a loop."""
    actual: Optional[int] = de
    while actual is not None:
        if actual == ancestro:
            return True
        actual = padre.get(actual)
    return False
