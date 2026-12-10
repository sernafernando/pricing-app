"""The seller's WhatsApp conversations for Actividad diaria (handoffs/crm-d4-plan.md §9, owner L3): the day is built
from the seller's calls and conversations, and the seller only classifies each one.

A conversation is one chat on one Buenos Aires day, when the chat has at least one message that day (either side) on a
line the seller owns (`whatsapp_phones.owner_usuario_id`). Shared lines and lines without an owner belong to nobody.
Chats with an active internal number (`whatsapp_numeros_internos`) and familiar chats (`whatsapp_familiares`, hidden
here even from the line's owner) are left out. Nothing of the messages is read but their time and side.

`tuvo_respuesta` says whether the seller wrote in that chat that day; 2b decides with it what is offered for
classification. Read at request time, nothing is copied.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import Date, Integer, cast, exists, func, not_, select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappNumeroInterno, WhatsappPhone
from app.services.whatsapp_accesos import oculto_familiar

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
    whatsapp_chat_id: int
    cust_id: Optional[int]
    nombre: Optional[str]
    tuvo_respuesta: bool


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
    filas = db.execute(
        select(
            P.owner_usuario_id,
            dia,
            C.id,
            C.cust_id,
            func.coalesce(C.contact_name, C.peer_phone),
            func.max(cast(M.from_me, Integer)),
        )
        .select_from(M)
        .join(C, C.id == M.chat_id)
        .join(P, P.id == C.phone_id)
        .where(
            P.owner_usuario_id.in_(ids),
            M.ts >= inicio,
            M.ts < fin,
            not_(interno),
            not_(oculto_familiar(None)),
        )
        .group_by(P.owner_usuario_id, dia, C.id, C.cust_id, C.contact_name, C.peer_phone)
        .order_by(P.owner_usuario_id, dia, C.id)
    )
    return [
        Conversacion(
            usuario_id=usuario_id,
            fecha=fecha,
            whatsapp_chat_id=chat_id,
            cust_id=cust_id,
            nombre=nombre,
            tuvo_respuesta=bool(respondio),
        )
        for usuario_id, fecha, chat_id, cust_id, nombre, respondio in filas
    ]


def conteo_por_dia(items: Iterable[Conversacion]) -> Dict[Tuple[int, date], int]:
    """Conversations per (seller, day); pairs without any are absent."""
    return dict(Counter((item.usuario_id, item.fecha) for item in items))
