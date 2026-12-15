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
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import Date, cast, exists, func, not_, select
from sqlalchemy.orm import Session, aliased

from app.core.constants import BUSINESS_TIMEZONE
from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappNumeroInterno, WhatsappPhone
from app.services.whatsapp_accesos import oculto_familiar
from app.services.whatsapp_bandeja import _linea_util

C = WhatsappChat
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

    @property
    def minutos_respuesta(self) -> Optional[int]:
        """Whole minutes from the customer's first message to the reply; None while unanswered or with nothing to
        answer."""
        if self.primer_entrante is None or self.primera_respuesta is None:
            return None
        return int((self.primera_respuesta - self.primer_entrante).total_seconds() // 60)


def conversaciones(db: Session, usuario_ids: Iterable[int], desde: date, hasta: date) -> List[Conversacion]:
    """The conversations of `usuario_ids` between `desde` and `hasta` (Buenos Aires days, both included), ordered by
    seller, day and chat. One query for the whole range."""
    ids = sorted(set(usuario_ids))
    if not ids:
        return []
    inicio = datetime.combine(desde, time.min, tzinfo=ZONA)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=ZONA)
    dia = cast(func.timezone(BUSINESS_TIMEZONE, M.ts), Date).label("dia")
    interno = exists().where(I.active.is_(True), I.phone == C.peer_phone)
    del_dia = (
        select(
            P.owner_usuario_id.label("usuario_id"),
            dia,
            C.id.label("chat_id"),
            C.cust_id.label("cust_id"),
            func.coalesce(C.contact_name, C.peer_phone).label("nombre"),
            func.min(M.ts).filter(M.from_me.is_(False)).label("primer_entrante"),
        )
        .select_from(M)
        .join(C, C.id == M.chat_id)
        .join(P, P.id == C.phone_id)
        .where(
            P.owner_usuario_id.in_(ids),
            _linea_util(),
            C.is_group.is_(False),
            C.peer_phone.isnot(None),
            M.ts >= inicio,
            M.ts < fin,
            not_(interno),
            not_(oculto_familiar(None)),
        )
        .group_by(P.owner_usuario_id, dia, C.id, C.cust_id, C.contact_name, C.peer_phone)
        .subquery()
    )
    R = aliased(WhatsappMessage)
    respuesta = (
        select(func.min(R.ts))
        .where(R.chat_id == del_dia.c.chat_id, R.from_me.is_(True), R.ts > del_dia.c.primer_entrante)
        .scalar_subquery()
    )
    filas = db.execute(select(del_dia, respuesta).order_by(del_dia.c.usuario_id, del_dia.c.dia, del_dia.c.chat_id))
    return [
        Conversacion(
            usuario_id=usuario_id,
            fecha=fecha,
            whatsapp_chat_id=chat_id,
            cust_id=cust_id,
            nombre=nombre,
            tuvo_respuesta=entrante is None or contestado is not None,
            primer_entrante=_hora(entrante),
            primera_respuesta=_hora(contestado),
        )
        for usuario_id, fecha, chat_id, cust_id, nombre, entrante, contestado in filas
    ]


def _hora(cuando: Optional[datetime]) -> Optional[datetime]:
    return cuando.astimezone(ZONA) if cuando is not None else None


def conteo_por_dia(items: Iterable[Conversacion]) -> Dict[Tuple[int, date], int]:
    """Conversations per (seller, day); pairs without any are absent."""
    return dict(Counter((item.usuario_id, item.fecha) for item in items))
