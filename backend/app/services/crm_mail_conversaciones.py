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
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Iterable, Optional

from sqlalchemy.orm import Session

from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_envio import MailEnvio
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


# S3: a reply without References/In-Reply-To answers the customer's mail with the same subject (without its Re:/Fwd:
# prefixes, case and spacing), sent to the customer's address, after it and within this time.
VENTANA_SIN_REFERENCIAS = timedelta(days=7)
_PREFIJO = re.compile(r"^\s*(re|fwd)\s*:\s*", re.IGNORECASE)


def asunto_normalizado(asunto: Optional[str]) -> str:
    texto = (asunto or "").strip()
    while (sin_prefijo := _PREFIJO.sub("", texto, count=1)) != texto:
        texto = sin_prefijo
    return " ".join(texto.lower().split())


@dataclass
class _Espera:
    """One wait of a thread: the customer's first mail after the last reply, and the reply that ended it."""

    entrante: Any
    respuesta: Any = None
    fallback: bool = False


def _esperas(eventos: list[tuple[datetime, int, Any, bool]]) -> list[_Espera]:
    """S4: walk a thread in time order. A wait starts at the first customer mail after the last reply and ends at the
    next reply (from ANY company mailbox), whatever the days in between; a second mail while waiting is the same wait.
    `eventos`: (when, id, mail, by fallback)."""
    esperas: list[_Espera] = []
    abierta: Optional[_Espera] = None
    clientes: set[str] = set()  # the addresses that wrote during the open wait
    for _, _, m, fallback in sorted(eventos, key=lambda e: (e[0], e[1])):
        if m.entrante:
            if abierta is None:
                abierta = _Espera(m)
                esperas.append(abierta)
                clientes = set()
            if m.de:
                clientes.add(m.de.lower())
        elif abierta is not None and clientes & destinatarios(m):
            # Only a mail to the customer (To or Cc) is the reply: a forward to a colleague in the thread is not.
            abierta.respuesta, abierta.fallback = m, fallback
            abierta = None
    return esperas


def destinatarios(m: Any) -> set[str]:
    return {d.lower() for d in [*(m.para or []), *(m.cc or [])] if d}


_COLUMNAS = (
    MailMensaje.id,
    MailMensaje.buzon_id,
    MailMensaje.hilo_id,
    MailMensaje.fecha,
    MailMensaje.entrante,
    MailMensaje.message_id,
    MailMensaje.cliente_cust_id,
    MailMensaje.de,
    MailMensaje.de_nombre,
    MailMensaje.asunto,
    MailMensaje.para,
    MailMensaje.cc,
)


def conversaciones(db: Session, usuario_ids: list[int], desde: date, hasta: date) -> list[Conversacion]:
    """The mail conversations that started between `desde` and `hasta` (Buenos Aires days) in the mailboxes of these
    users, one per user of the mailbox (E6). Never the bodies."""
    owners = asignados(db, usuario_ids)
    if not owners:
        return []
    inicio, fin = _limites(desde, hasta)
    del_cliente = (MailMensaje.entrante.is_(True), MailMensaje.cliente_cust_id.isnot(None))
    en_rango = (
        db.query(*_COLUMNAS)
        .filter(
            MailMensaje.buzon_id.in_(list(owners)), *del_cliente, MailMensaje.fecha >= inicio, MailMensaje.fecha < fin
        )
        .all()
    )
    if not en_rango:
        return []
    hilos = sorted({m.hilo_id for m in en_rango if m.hilo_id})
    # Every mail of those threads, from any company mailbox and any day: a wait may have started before the range,
    # and its reply may come later or from another mailbox (S3, S4).
    del_hilo = db.query(*_COLUMNAS).filter(MailMensaje.hilo_id.in_(hilos)).all() if hilos else []
    sueltos = [m for m in en_rango if not m.hilo_id]  # no thread id: a thread of its own
    eventos: dict[str, list[tuple[datetime, int, Any, bool]]] = defaultdict(list)
    vistos: set[tuple[str, str]] = set()
    for m in [*del_hilo, *sueltos]:
        if m.entrante and m.cliente_cust_id is None:
            continue  # not a customer's: neither starts nor ends a wait
        hilo = m.hilo_id or f"#{m.id}"
        # The same mail in two company mailboxes (both in To/Cc) is one mail.
        clave = (hilo, m.message_id or f"#{m.id}")
        if clave in vistos:
            continue
        vistos.add(clave)
        eventos[hilo].append((_utc(m.fecha), m.id, m, False))
    _con_respuestas_sin_referencias(db, eventos, inicio, fin)

    copias: dict[str, set[int]] = defaultdict(set)  # Message-ID -> the mailboxes holding that customer mail
    for m in [*del_hilo, *en_rango]:
        if m.entrante and m.message_id:
            copias[m.message_id].add(m.buzon_id)
    esperas = [e for evs in eventos.values() for e in _esperas(evs)]
    envios = _quien_envio(db, [e.respuesta.message_id for e in esperas if e.respuesta is not None])
    salida = []
    for e in sorted(esperas, key=lambda e: (_utc(e.entrante.fecha), e.entrante.id)):
        llegada = _utc(e.entrante.fecha)
        if not inicio <= llegada < fin:
            continue
        buzones = copias.get(e.entrante.message_id) or {e.entrante.buzon_id}
        usuarios = set().union(*(owners.get(b, set()) for b in buzones))
        if not usuarios:
            continue
        respuesta = _utc(e.respuesta.fecha) if e.respuesta is not None else None
        salida.extend(
            Conversacion(
                usuario_id=usuario_id,
                fecha=llegada.astimezone(ZONA).date(),
                whatsapp_chat_id=None,
                cust_id=e.entrante.cliente_cust_id,
                nombre=e.entrante.de_nombre or e.entrante.de,
                tuvo_respuesta=respuesta is not None,
                primer_entrante=llegada.astimezone(ZONA),
                primera_respuesta=respuesta.astimezone(ZONA) if respuesta else None,
                origen=ORIGEN,
                mail_id=e.entrante.id,
                respondio_usuario_id=envios.get(e.respuesta.message_id) if e.respuesta is not None else None,
                respuesta_fallback=e.fallback,
            )
            for usuario_id in sorted(usuarios)
        )
    return salida


def _con_respuestas_sin_referencias(
    db: Session, eventos: dict[str, list[tuple[datetime, int, Any, bool]]], inicio: datetime, fin: datetime
) -> None:
    """S3: a company mail with neither References nor In-Reply-To (a new mail, not a reply in the thread) answers the
    latest customer mail it matches: same normalized subject, sent to that customer's address, after it and within
    `VENTANA_SIN_REFERENCIAS`. Added to that mail's thread, marked as a fallback. Only the mails whose first recipient
    (`contraparte`, indexed) is one of those customers are read: a new mail with the customer only in Cc is not matched,
    the fallback stays conservative."""
    entrantes = [
        (hilo, m, asunto_normalizado(m.asunto)) for hilo, evs in eventos.items() for _, _, m, _ in evs if m.entrante
    ]
    entrantes = [(hilo, m, asunto) for hilo, m, asunto in entrantes if asunto and m.de]
    if not entrantes:
        return
    candidatos = (
        db.query(*_COLUMNAS)
        .filter(
            MailMensaje.contraparte.in_(sorted({m.de.lower() for _, m, _ in entrantes})),
            MailMensaje.entrante.is_(False),
            MailMensaje.in_reply_to.is_(None),
            MailMensaje.referencias.is_(None),
            MailMensaje.fecha >= inicio,
            MailMensaje.fecha < fin + VENTANA_SIN_REFERENCIAS,
        )
        .all()
    )
    for c in candidatos:
        asunto, enviado = asunto_normalizado(c.asunto), _utc(c.fecha)
        para = destinatarios(c)
        posibles = [
            (_utc(m.fecha), m.id, hilo)
            for hilo, m, asunto_m in entrantes
            if asunto_m == asunto
            and m.de.lower() in para
            and _utc(m.fecha) < enviado <= _utc(m.fecha) + VENTANA_SIN_REFERENCIAS
        ]
        if posibles and c.hilo_id not in eventos:  # never a mail that already sits in one of these threads
            _, _, hilo = max(posibles)
            eventos[hilo].append((enviado, c.id, c, True))


def _quien_envio(db: Session, message_ids: list[Optional[str]]) -> dict[str, int]:
    """S2: {Message-ID: user} of the replies sent from Pricing (`mail_envios`); a reply sent elsewhere has no user."""
    ids = sorted({i for i in message_ids if i})
    if not ids:
        return {}
    filas = db.query(MailEnvio.message_id, MailEnvio.usuario_id).filter(
        MailEnvio.message_id.in_(ids), MailEnvio.resultado == "ok", MailEnvio.usuario_id.isnot(None)
    )
    return {message_id: usuario_id for message_id, usuario_id in filas}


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
    K = CrmClasificacion
    cerrados = {
        (r.whatsapp_chat_id, r.fecha): r.clasificado_at
        for r in db.query(K.whatsapp_chat_id, K.fecha, K.clasificado_at).filter(
            K.whatsapp_chat_id.in_([c.whatsapp_chat_id for c in chats]), K.tipo.in_(CIERRES)
        )
    }

    def cerrado(c: Conversacion) -> bool:
        cuando = cerrados.get((c.whatsapp_chat_id, c.fecha_cierre))
        return cuando is not None and c.vale_cierre(cuando)

    return [c for c in chats if not cerrado(c)]
