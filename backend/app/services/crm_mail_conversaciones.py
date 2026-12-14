"""Mail in the CRM day (handoffs/mail-imap-plan.md E6, owner 14/12: "sin responder" as soon as a customer's mail
arrives without reply, like WhatsApp).

A mail conversation is one thread (`hilo_id`) of one mailbox on one Buenos Aires day with a received mail from a
linked customer. It is answered by the first mail the same mailbox sends in that thread after it (any later day). It
belongs to the mailbox's single assigned user, like a WhatsApp line to its owner: a mailbox assigned to a role or to
several users is nobody's.

Also: an unanswered WhatsApp chat whose customer got a mail from any company mailbox after the chat's first message
is "Contactado por mail" by itself (`contactados_por_mail`).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from typing import Iterable, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje
from app.services.crm_whatsapp_conversaciones import ZONA, Conversacion

ORIGEN = "mail"


def _utc(cuando: Optional[datetime]) -> Optional[datetime]:
    if cuando is None:
        return None
    return cuando.replace(tzinfo=UTC) if cuando.tzinfo is None else cuando.astimezone(UTC)


def _limites(desde: date, hasta: date) -> tuple[datetime, datetime]:
    inicio = datetime.combine(desde, time.min, ZONA)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, ZONA)
    return inicio.astimezone(UTC), fin.astimezone(UTC)


def duenios(db: Session, usuario_ids: Iterable[int]) -> dict[int, int]:
    """{mailbox id: user} of the active mailboxes assigned to exactly one user and no role, among `usuario_ids`."""
    ids = set(usuario_ids)
    if not ids:
        return {}
    filas = (
        db.query(MailBuzonAsignacion.buzon_id, func.count(), func.max(MailBuzonAsignacion.usuario_id))
        .join(MailBuzon, MailBuzon.id == MailBuzonAsignacion.buzon_id)
        .filter(MailBuzon.activo.is_(True))
        .group_by(MailBuzonAsignacion.buzon_id)
        .having(func.count(MailBuzonAsignacion.rol_id) == 0)
        .all()
    )
    return {b: u for b, n, u in filas if n == 1 and u in ids}


def conversaciones(db: Session, usuario_ids: list[int], desde: date, hasta: date) -> list[Conversacion]:
    owners = duenios(db, usuario_ids)
    if not owners:
        return []
    inicio, fin = _limites(desde, hasta)
    recibidos = (
        db.query(MailMensaje)
        .filter(
            MailMensaje.buzon_id.in_(list(owners)),
            MailMensaje.entrante.is_(True),
            MailMensaje.cliente_cust_id.isnot(None),
            MailMensaje.fecha >= inicio,
            MailMensaje.fecha < fin,
        )
        .order_by(MailMensaje.fecha, MailMensaje.id)
        .all()
    )
    # The first received mail of each thread and day.
    primeros: dict[tuple[int, str, date], MailMensaje] = {}
    for m in recibidos:
        dia = _utc(m.fecha).astimezone(ZONA).date()
        primeros.setdefault((m.buzon_id, m.hilo_id or f"#{m.id}", dia), m)
    if not primeros:
        return []
    hilos = {h for _, h, _ in primeros if not h.startswith("#")}
    respuestas: dict[tuple[int, str], list[datetime]] = defaultdict(list)
    if hilos:
        for b, h, f in db.query(MailMensaje.buzon_id, MailMensaje.hilo_id, MailMensaje.fecha).filter(
            MailMensaje.buzon_id.in_(list(owners)),
            MailMensaje.entrante.is_(False),
            MailMensaje.hilo_id.in_(sorted(hilos)),
            MailMensaje.fecha >= inicio,
        ):
            respuestas[(b, h)].append(_utc(f))
    salida = []
    for (buzon_id, hilo, dia), m in sorted(primeros.items(), key=lambda kv: (kv[1].fecha, kv[1].id)):
        llegada = _utc(m.fecha)
        respuesta = min((f for f in respuestas.get((buzon_id, hilo), []) if f > llegada), default=None)
        salida.append(
            Conversacion(
                usuario_id=owners[buzon_id],
                fecha=dia,
                whatsapp_chat_id=None,
                cust_id=m.cliente_cust_id,
                nombre=m.de_nombre or m.de,
                tuvo_respuesta=respuesta is not None,
                primer_entrante=llegada.astimezone(ZONA),
                primera_respuesta=respuesta.astimezone(ZONA) if respuesta else None,
                origen=ORIGEN,
                mail_id=m.id,
            )
        )
    return salida


def contactados_por_mail(db: Session, chats: list[Conversacion]) -> set[tuple[int, date]]:
    """(chat, day) of the unanswered WhatsApp chats whose customer got a mail after the chat's first message."""
    abiertos = [c for c in chats if not c.tuvo_respuesta and c.cust_id and c.primer_entrante is not None]
    if not abiertos:
        return set()
    desde = min(_utc(c.primer_entrante) for c in abiertos)
    enviados: dict[int, list[datetime]] = defaultdict(list)
    for cust, f in db.query(MailMensaje.cliente_cust_id, MailMensaje.fecha).filter(
        MailMensaje.entrante.is_(False),
        MailMensaje.cliente_cust_id.in_(sorted({c.cust_id for c in abiertos})),
        MailMensaje.fecha > desde,
    ):
        enviados[cust].append(_utc(f))
    return {
        (c.whatsapp_chat_id, c.fecha)
        for c in abiertos
        if any(f > _utc(c.primer_entrante) for f in enviados.get(c.cust_id, []))
    }
