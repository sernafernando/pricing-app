"""Mail in the CRM day (handoffs/mail-imap-plan.md E6, owner 14/12: "sin responder" as soon as a customer's mail
arrives without reply, like WhatsApp).

A mail conversation is one thread (`hilo_id`) of one mailbox on one Buenos Aires day with a received mail from a
linked customer. It is answered by the first mail the same mailbox sends in that thread after it (any later day).
It is in the day of EVERY seller the mailbox is assigned to (owner 14/12), directly or through a role (main or
additional); since the reply goes out from that same mailbox, one seller's answer clears it for all. Its close
("Listo", `crm_clasificaciones` origen mail) is shared the same way.

`chats_sin_responder`: after a seller mails a customer, the unanswered WhatsApp chats of that customer in the
seller's days, so the app can OFFER to mark them "Contactado por mail" (never automatic, owner 14/12).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje
from app.models.crm_clasificacion import CIERRES, CrmClasificacion
from app.models.usuario import Usuario
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.services import crm_whatsapp_conversaciones as whatsapp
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


def asignados(db: Session, usuario_ids: Iterable[int]) -> dict[int, set[int]]:
    """{mailbox id: users among `usuario_ids`} of the active mailboxes: assigned directly or through a role."""
    ids = set(usuario_ids)
    if not ids:
        return {}
    roles: dict[int, set[int]] = defaultdict(set)
    for u, r in db.query(Usuario.id, Usuario.rol_id).filter(Usuario.id.in_(ids), Usuario.rol_id.isnot(None)):
        roles[r].add(u)
    for u, r in db.query(UsuarioRolAdicional.usuario_id, UsuarioRolAdicional.rol_id).filter(
        UsuarioRolAdicional.usuario_id.in_(ids)
    ):
        roles[r].add(u)
    salida: dict[int, set[int]] = defaultdict(set)
    for b, u, r in (
        db.query(MailBuzonAsignacion.buzon_id, MailBuzonAsignacion.usuario_id, MailBuzonAsignacion.rol_id)
        .join(MailBuzon, MailBuzon.id == MailBuzonAsignacion.buzon_id)
        .filter(MailBuzon.activo.is_(True))
    ):
        if u in ids:
            salida[b].add(u)
        if r is not None:
            salida[b] |= roles.get(r, set())
    return {b: us for b, us in salida.items() if us}


def conversaciones(db: Session, usuario_ids: list[int], desde: date, hasta: date) -> list[Conversacion]:
    owners = asignados(db, usuario_ids)
    if not owners:
        return []
    inicio, fin = _limites(desde, hasta)
    recibidos = (
        db.query(MailMensaje)
        .with_entities(  # only what a CRM item needs: never the bodies
            MailMensaje.id,
            MailMensaje.buzon_id,
            MailMensaje.hilo_id,
            MailMensaje.fecha,
            MailMensaje.cliente_cust_id,
            MailMensaje.de,
            MailMensaje.de_nombre,
        )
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
        salida.extend(
            Conversacion(
                usuario_id=usuario_id,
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
            for usuario_id in sorted(owners[buzon_id])
        )
    return salida


def chats_sin_responder(db: Session, usuario_id: int, cust_ids: Iterable[int], desde: date, hasta: date) -> list:
    """The seller's unanswered, not closed WhatsApp chats of these customers between `desde` and `hasta`."""
    custs = set(cust_ids)
    if not custs:
        return []
    chats = [
        c
        for c in whatsapp.conversaciones(db, [usuario_id], desde, hasta)
        if c.cust_id in custs and not c.tuvo_respuesta and c.primer_entrante is not None
    ]
    if not chats:
        return []
    cerrados = {
        (r.whatsapp_chat_id, r.fecha)
        for r in db.query(CrmClasificacion.whatsapp_chat_id, CrmClasificacion.fecha).filter(
            CrmClasificacion.whatsapp_chat_id.in_([c.whatsapp_chat_id for c in chats]),
            CrmClasificacion.tipo.in_(CIERRES),
        )
    }
    return [c for c in chats if (c.whatsapp_chat_id, c.fecha) not in cerrados]
