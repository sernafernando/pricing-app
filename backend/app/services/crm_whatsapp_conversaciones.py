"""The seller's WhatsApp conversations for Actividad diaria (handoffs/crm-d4-plan.md §9, owner L3): the day is built
from the seller's calls and conversations, and the seller only classifies each one.

A conversation is one chat on one Buenos Aires day, when the chat has at least one message that day (either side) on a
line the seller owns (`whatsapp_phones.owner_usuario_id`). Shared lines and lines without an owner belong to nobody.
Same reach as the inbox: 1:1 chats with a number, on active lines, never the WAHA test session.
Chats with an active internal number (`whatsapp_numeros_internos`) and familiar chats (`whatsapp_familiares`, hidden
here even from the line's owner) are left out. Nothing of the messages is read but their time and side.

Owner L5: every chat the customer wrote in that day is in the seller's list, answered or not, so the seller marks the
unanswered ones (still pending, or nothing to answer) and the response time can be measured. For that each item carries
the customer's first message of the day (`primer_entrante`) and the seller's first message after it
(`primera_respuesta`, any later day included; None while unanswered). A chat where only the seller wrote that day has
no `primer_entrante`: there was nothing to answer. Read at request time, nothing is copied.

A lent line or customer (owner 30/12: "no debería computarse durante ese periodo"): each message belongs to who
answered for the chat at that moment (`whatsapp_covers`), so while the loan lasts it is in the day of whoever covers and
never in the seller's; what came before stays the seller's. What is still unanswered when the loan ends goes back to the
seller as an item of that day, counted from that moment, and leaves the day of who covered. An answer that left by
another line counts as this chat's.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import Date, DateTime, and_, case, cast, exists, func, literal, not_, null, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.constants import BUSINESS_TIMEZONE
from app.models.crm_clasificacion import CIERRES, CrmClasificacion
from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappNumeroInterno, WhatsappPhone
from app.services.whatsapp_accesos import oculto_familiar
from app.services.whatsapp_bandeja import _linea_util
from app.services.whatsapp_covers import Span, spans

C = WhatsappChat
E = WhatsappEnvio
K = CrmClasificacion
I = WhatsappNumeroInterno
M = WhatsappMessage
P = WhatsappPhone
ZONA = ZoneInfo(BUSINESS_TIMEZONE)


@dataclass(frozen=True)
class Conversacion:
    """One chat on one Buenos Aires day of a seller. `nombre` is the WhatsApp contact name, or its number."""

    usuario_id: int
    fecha: date
    whatsapp_chat_id: Optional[int]  # None for a mail thread (`crm_mail_conversaciones`)
    cust_id: Optional[int]
    nombre: Optional[str]
    tuvo_respuesta: bool  # the customer's first message got a reply, or only the seller wrote that day
    primer_entrante: Optional[datetime] = None  # Buenos Aires time
    primera_respuesta: Optional[datetime] = None  # Buenos Aires time
    origen: str = "whatsapp"  # or "mail": a thread of the seller's mailbox (mail-imap E6)
    mail_id: Optional[int] = None  # a mail conversation's first received mail (crm-mail-tiempo-respuesta S4)
    # Mail only: who sent the reply from Pricing (`mail_envios`), None when it went out elsewhere (S2); and whether the
    # reply was matched without References/In-Reply-To, by subject and address (S3), so it can be audited.
    respondio_usuario_id: Optional[int] = None
    respuesta_fallback: bool = False
    # A lent chat (`whatsapp_covers`). `dia_cierre`: the day its closing mark is kept under when it is not `fecha`: one
    # that came back unanswered is closed on the day of the customer's last message, as the inbox does.
    # `prestamo_terminado`: its loan ended, so who covered it no longer changes its mark.
    dia_cierre: Optional[date] = None
    prestamo_terminado: bool = False

    @property
    def fecha_cierre(self) -> date:
        return self.dia_cierre or self.fecha

    def vale_cierre(self, cuando: datetime) -> bool:
        """Whether a mark of `fecha_cierre` set at `cuando` closes this item: one from before it came back does not."""
        if self.dia_cierre is None or self.primer_entrante is None:
            return True
        return (cuando.replace(tzinfo=UTC) if cuando.tzinfo is None else cuando) >= self.primer_entrante

    @property
    def minutos_respuesta(self) -> Optional[int]:
        """Whole minutes from the customer's first message to the reply; None while unanswered or with nothing to
        answer."""
        if self.primer_entrante is None or self.primera_respuesta is None:
            return None
        return int((self.primera_respuesta - self.primer_entrante).total_seconds() // 60)


def _primera_respuesta(chat_id, desde, hasta):
    """SQL: our first message to this chat after `desde` and before `hasta` (NULL = no limit), from its own line or,
    lent, by another one."""
    R = aliased(WhatsappMessage)
    propia = select(func.min(R.ts)).where(
        R.chat_id == chat_id, R.from_me.is_(True), R.ts > desde, or_(hasta.is_(None), R.ts < hasta)
    )
    V = aliased(WhatsappMessage)
    salio = func.coalesce(V.ts, E.created_at)
    por_otra = (
        select(func.min(salio))
        .select_from(E)
        .outerjoin(V, V.id == E.mensaje_id)
        .where(
            E.chat_id == chat_id,
            E.via_phone_id.isnot(None),
            E.estado == "enviado",
            salio > desde,
            or_(hasta.is_(None), salio < hasta),
        )
    )
    return func.least(propia.scalar_subquery(), por_otra.scalar_subquery())


def _es_de_vendedores():
    """The chats that may be a conversation: the inbox's reach, without internal numbers nor familiar chats."""
    interno = exists().where(I.active.is_(True), I.phone == C.peer_phone)
    return and_(
        _linea_util(), C.is_group.is_(False), C.peer_phone.isnot(None), not_(interno), not_(oculto_familiar(None))
    )


def _del_tramo(t: Span):
    """The chats a span is about."""
    if t.chat_id is not None:
        return C.id == t.chat_id
    cust = func.coalesce(C.cust_id, 0)
    cuales = cust == t.cust_id if t.cust_id is not None else cust.notin_(t.except_custs)
    return and_(C.phone_id == t.phone_id, cuales, C.id.notin_(t.except_chats))


def _en_tramo(t: Span):
    """The messages a span is about."""
    return and_(_del_tramo(t), M.ts >= t.start, *([M.ts < t.end] if t.end is not None else []))


def _items(db: Session, de_quien, condiciones: list, inicio: datetime, fin: datetime, limite=None) -> list:
    """(whose, day, chat, customer, name, first customer message, reply) of the chats with a message in the range.
    `de_quien`: an integer in SQL, per message. `limite`: from it, in SQL, when their replies stop counting."""
    dia = cast(func.timezone(BUSINESS_TIMEZONE, M.ts), Date).label("dia")
    del_dia = (
        select(
            de_quien.label("de_quien"),
            dia,
            C.id.label("chat_id"),
            C.cust_id.label("cust_id"),
            func.coalesce(C.contact_name, C.peer_phone).label("nombre"),
            func.min(M.ts).filter(M.from_me.is_(False)).label("primer_entrante"),
        )
        .select_from(M)
        .join(C, C.id == M.chat_id)
        .join(P, P.id == C.phone_id)
        .where(M.ts >= inicio, M.ts < fin, _es_de_vendedores(), *condiciones)
        .group_by("de_quien", dia, C.id, C.cust_id, C.contact_name, C.peer_phone)
        .subquery()
    )
    hasta = limite(del_dia.c.de_quien) if limite else cast(null(), DateTime(timezone=True))
    respuesta = _primera_respuesta(del_dia.c.chat_id, del_dia.c.primer_entrante, hasta)
    return db.execute(select(del_dia, respuesta)).all()


def conversaciones(
    db: Session, usuario_ids: Iterable[int], desde: date, hasta: date, *, ahora: Optional[datetime] = None
) -> List[Conversacion]:
    """The conversations of `usuario_ids` between `desde` and `hasta` (Buenos Aires days, both included), ordered by
    seller, day and chat. One query for the whole range, plus the loans; only when there are some, those of the lent
    chats (one, and one per loan that ended)."""
    ids = sorted(set(usuario_ids))
    if not ids:
        return []
    inicio = datetime.combine(desde, time.min, tzinfo=ZONA)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=ZONA)
    ahora = ahora or datetime.now(UTC)
    prestamos = spans(db, inicio, fin, ahora)
    propios = [P.owner_usuario_id.in_(ids)]
    if prestamos:
        propios.append(not_(or_(*(_en_tramo(t) for t in prestamos))))
    encontrados = {
        (usuario_id, fecha, chat_id): _conversacion(usuario_id, fecha, chat_id, cust_id, nombre, entrante, contestado)
        for usuario_id, fecha, chat_id, cust_id, nombre, entrante, contestado in _items(
            db, P.owner_usuario_id, propios, inicio, fin
        )
    }
    if prestamos:
        for c in _prestadas(db, ids, prestamos, inicio, fin, ahora):
            clave = (c.usuario_id, c.fecha, c.whatsapp_chat_id)
            encontrados[clave] = _juntar(encontrados[clave], c) if clave in encontrados else c
    return [encontrados[clave] for clave in sorted(encontrados)]


def _conversacion(
    usuario_id: int,
    fecha: date,
    chat_id: int,
    cust_id: Optional[int],
    nombre: Optional[str],
    entrante: Optional[datetime],
    contestado: Optional[datetime],
    **prestamo,
) -> Conversacion:
    return Conversacion(
        usuario_id=usuario_id,
        fecha=fecha,
        whatsapp_chat_id=chat_id,
        cust_id=cust_id,
        nombre=nombre,
        tuvo_respuesta=entrante is None or contestado is not None,
        primer_entrante=_hora(entrante),
        primera_respuesta=_hora(contestado),
        **prestamo,
    )


def _juntar(a: Conversacion, b: Conversacion) -> Conversacion:
    """One item of the two a person may have for the same chat and day (e.g. their own from before lending it, and what
    came back). The one that still waits for an answer wins; then the first."""
    con_entrante = [c for c in (a, b) if c.primer_entrante is not None]
    if len(con_entrante) < 2:
        return con_entrante[0] if con_entrante else a
    antes, despues = sorted(con_entrante, key=lambda c: c.primer_entrante)
    elegida = despues if antes.tuvo_respuesta and not despues.tuvo_respuesta else antes
    # The customer wrote again that very day: the mark is kept under it, like the inbox's.
    return replace(elegida, dia_cierre=None) if elegida.dia_cierre and despues.dia_cierre is None else elegida


def _prestadas(
    db: Session, ids: List[int], tramos: List[Span], inicio: datetime, fin: datetime, ahora: datetime
) -> List[Conversacion]:
    """What `ids` covered for a colleague, and what came back to them unanswered."""
    salida: List[Conversacion] = []
    suyos = [t for t in tramos if t.user_id in ids]
    terminados = {n for n, t in enumerate(tramos) if t.end is not None and t.end <= ahora}
    # Only what the days asked for show: theirs, or what came back to somebody on one of those days.
    abiertos = {
        n: _sin_contestar_al_terminar(db, tramos[n])
        for n in terminados
        if tramos[n].user_id in ids or inicio <= tramos[n].handed_at < fin
    }
    if suyos:
        de_quien = case(*((_en_tramo(t), literal(n)) for n, t in enumerate(tramos) if t.user_id in ids), else_=null())
        cierres = _cierres(db, [f for n in abiertos for f in abiertos[n]])

        def limite(columna):
            con_fin = [(columna == n, literal(t.handed_at)) for n, t in enumerate(tramos) if t.end is not None]
            nunca = cast(null(), DateTime(timezone=True))
            return case(*con_fin, else_=nunca) if con_fin else nunca

        filas = _items(db, de_quien, [or_(*(_en_tramo(t) for t in suyos))], inicio, fin, limite)
        for n, fecha, chat_id, cust_id, nombre, entrante, contestado in filas:
            pasa = n in abiertos and any(f.chat_id == chat_id for f in abiertos[n])
            cerrada = any(cuando < tramos[n].end for cuando in cierres.get((chat_id, fecha), ())) if pasa else False
            if pasa and entrante is not None and contestado is None and not cerrada:
                continue  # it counts for the one it passed to
            salida.append(
                _conversacion(
                    tramos[n].user_id,
                    fecha,
                    chat_id,
                    cust_id,
                    nombre,
                    entrante,
                    contestado,
                    prestamo_terminado=n in terminados,
                )
            )
    for n, filas in abiertos.items():
        t, siguiente = tramos[n], tramos[n].next
        if not inicio <= t.handed_at < fin:
            continue
        fecha = _hora(t.handed_at).date()
        m = tramos.index(siguiente) if siguiente is not None else None
        siguieron = set()  # the ones the next span did not answer either
        if m in terminados:
            siguieron = {
                x.chat_id for x in (abiertos[m] if m in abiertos else _sin_contestar_al_terminar(db, siguiente))
            }
        for f in filas:
            quien = siguiente.user_id if siguiente is not None else f.dueno
            if quien not in ids:
                continue
            if f.chat_id in siguieron:
                continue  # it passed on again
            salida.append(
                _conversacion(
                    quien,
                    fecha,
                    f.chat_id,
                    f.cust_id,
                    f.nombre,
                    t.handed_at,
                    f.contestado,
                    dia_cierre=_hora(f.ultimo_entrante).date(),
                    prestamo_terminado=m in terminados,
                )
            )
    return salida


def _sin_contestar_al_terminar(db: Session, t: Span) -> list:
    """The chats still waiting for an answer when a span ended, as the inbox saw them: the customer's last message of
    the time it was covered, with no reply nor closing mark by then. With the line's owner and the first reply since."""
    dentro = and_(M.chat_id == C.id, M.from_me.is_(False), M.ts >= t.since, M.ts < t.end)
    ultimo = select(M.ts).where(dentro).order_by(M.ts.desc()).limit(1).correlate(C).scalar_subquery()
    chats = (
        select(
            C.id.label("chat_id"),
            C.cust_id,
            func.coalesce(C.contact_name, C.peer_phone).label("nombre"),
            P.owner_usuario_id.label("dueno"),
            ultimo.label("ultimo_entrante"),
        )
        .join(P, P.id == C.phone_id)
        .where(_del_tramo(t), C.last_inbound_at >= t.since, _es_de_vendedores())
        .subquery()
    )
    pasa = cast(literal(t.handed_at), DateTime(timezone=True))
    hasta = cast(literal(t.next.end if t.next is not None else None), DateTime(timezone=True))
    cerrado = exists().where(
        K.whatsapp_chat_id == chats.c.chat_id,
        K.tipo.in_(CIERRES),
        K.fecha == cast(func.timezone(BUSINESS_TIMEZONE, chats.c.ultimo_entrante), Date),
        K.clasificado_at >= chats.c.ultimo_entrante,
        K.clasificado_at < t.end,
    )
    return db.execute(
        select(
            chats,
            _primera_respuesta(chats.c.chat_id, pasa, hasta).label("contestado"),
        ).where(
            chats.c.ultimo_entrante.isnot(None),
            _primera_respuesta(chats.c.chat_id, chats.c.ultimo_entrante, pasa).is_(None),
            not_(cerrado),
        )
    ).all()


def _cierres(db: Session, filas: list) -> Dict[Tuple[int, date], List[datetime]]:
    """When each of these chats was closed, per day."""
    ids = {f.chat_id for f in filas}
    salida: Dict[Tuple[int, date], List[datetime]] = {}
    if ids:
        consulta = select(K.whatsapp_chat_id, K.fecha, K.clasificado_at).where(
            K.whatsapp_chat_id.in_(ids), K.tipo.in_(CIERRES)
        )
        for chat_id, fecha, cuando in db.execute(consulta):
            salida.setdefault((chat_id, fecha), []).append(cuando)
    return salida


def _hora(cuando: Optional[datetime]) -> Optional[datetime]:
    return cuando.astimezone(ZONA) if cuando is not None else None


def conteo_por_dia(items: Iterable[Conversacion]) -> Dict[Tuple[int, date], int]:
    """Conversations per (seller, day); pairs without any are absent."""
    return dict(Counter((item.usuario_id, item.fecha) for item in items))
