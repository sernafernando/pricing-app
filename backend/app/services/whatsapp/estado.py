"""Each WhatsApp line's health, for the "Estado de WhatsApp" panel (`whatsapp.config`): lets the owner confirm the WAHA
webhook (#2563) works after deploying it, without reading a log.

Per line (the WAHA `test` session left out): active, its vendedor, WAHA's session status, whether a webhook event came in
the last 30 minutes (never its time: every event stamps the line, a familiar chat's too, and its exact time would tell
when a hidden familiar chat was active), how the reconcile polls it now (`webhook`: every 30 minutes because the
webhook fed it in the last 30 and it was polled in them, the worker's own rule; `cada_5_min` otherwise; `apagada`:
inactive, never polled), the last poll and the last message stored. Read-only: the one WAHA call is each session's status GET, through the read-only client. Errors say
only that WAHA did not answer, never the URL, the key or a body."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable, List, Optional

from sqlalchemy import func, not_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.tb_salesman import TBSalesman
from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappPhone
from app.services.whatsapp_accesos import oculto_familiar
from app.services.whatsapp.waha_client import WahaClient, WahaError
from app.services.whatsapp_bandeja import SESION_PRUEBA
from app.workers.handlers.whatsapp_reconcile import WEBHOOK_FALLBACK

SIN_CONFIGURAR = "WAHA no está configurado en este servidor"
SIN_RESPUESTA = "WAHA no respondió"
# One status read per line: a WAHA that hangs must not hold the panel (and every read together within TOTAL_WAHA).
TIMEOUT_WAHA = 5.0
TOTAL_WAHA = 15.0


@dataclass
class EstadoWaha:
    estado: Optional[str]
    error: Optional[str]


@dataclass
class EstadoLinea:
    phone_id: int
    linea: str
    sesion: str
    activa: bool
    vendedor: Optional[str]
    waha: EstadoWaha
    sondeo: str  # webhook | cada_5_min | apagada
    webhook_reciente: bool  # a webhook event in the last WEBHOOK_FALLBACK, never its time
    ultimo_sondeo: Optional[datetime]
    ultimo_mensaje: Optional[datetime]


def _ahora() -> datetime:
    return datetime.now(UTC)


def _cliente() -> Any:
    return WahaClient(settings.WAHA_URL, settings.WAHA_API_KEY, timeout=TIMEOUT_WAHA)


def _utc(momento: Optional[datetime]) -> Optional[datetime]:
    """A stored moment as aware UTC (a driver may hand a timestamptz back naive, in UTC)."""
    if momento is None:
        return None
    return momento.replace(tzinfo=UTC) if momento.tzinfo is None else momento.astimezone(UTC)


def _reciente(momento: Optional[datetime], ahora: datetime) -> bool:
    momento = _utc(momento)
    return momento is not None and momento >= ahora - WEBHOOK_FALLBACK


def sondeo(phone: WhatsappPhone, ahora: datetime) -> str:
    """How the reconcile polls this line now: the same rule as `whatsapp_reconcile._active_phones`."""
    if not phone.active:
        return "apagada"
    desde = ahora - WEBHOOK_FALLBACK
    webhook, sondeado = _utc(phone.webhook_last_at), _utc(phone.last_reconciled_at)
    return "webhook" if webhook and sondeado and webhook >= desde and sondeado >= desde else "cada_5_min"


def _estados_waha(phones: List[WhatsappPhone], cliente: Callable[[], Any]) -> dict[int, EstadoWaha]:
    if not settings.WAHA_URL or not settings.WAHA_API_KEY:
        return {p.id: EstadoWaha(None, SIN_CONFIGURAR) for p in phones}
    waha = cliente()
    try:
        estados = {}
        limite = time.monotonic() + TOTAL_WAHA
        colgado = False
        for p in phones:
            # A WAHA that does not answer at all (a network error, each after its timeout) or the total budget spent:
            # the remaining lines are not asked, so a hung WAHA costs one timeout, not one per line.
            if colgado or time.monotonic() >= limite:
                estados[p.id] = EstadoWaha(None, SIN_RESPUESTA)
                continue
            try:
                estados[p.id] = EstadoWaha(waha.session_status(p.session), None)
            except WahaError as error:
                colgado = error.status is None
                estados[p.id] = EstadoWaha(None, SIN_RESPUESTA)
        return estados
    finally:
        close = getattr(waha, "close", None)
        if close:
            close()


def lineas(db: Session) -> List[EstadoLinea]:
    """Every line but the WAHA test session, by id. Three queries plus at most one WAHA GET per line (none after the
    first network error, none past TOTAL_WAHA)."""
    ahora = _ahora()
    phones = list(
        db.scalars(
            select(WhatsappPhone).where(func.lower(WhatsappPhone.session) != SESION_PRUEBA).order_by(WhatsappPhone.id)
        )
    )
    # The line's newest message, walked newest first per line (phone_id, ts DESC LIMIT 1), never a scan of every
    # message. Familiar chats are left out for everyone (whatsapp-familiar-plan): not even when one of them wrote
    # may reach whoever reads this panel; only the line's owner learns anything of them, in his inbox.
    M = WhatsappMessage
    ultimo = (
        select(M.ts)
        .join(WhatsappChat, WhatsappChat.id == M.chat_id)
        .where(M.phone_id == WhatsappPhone.id, not_(oculto_familiar(None)))
        .order_by(M.ts.desc())
        .limit(1)
        .scalar_subquery()
    )
    ultimos = dict(
        db.execute(select(WhatsappPhone.id, ultimo).where(WhatsappPhone.id.in_([p.id for p in phones]))).all()
    )
    sm_ids = {p.sm_id for p in phones if p.sm_id is not None}
    vendedores = dict(
        db.execute(
            select(TBSalesman.sm_id, TBSalesman.sm_name).where(TBSalesman.comp_id == 1, TBSalesman.sm_id.in_(sm_ids))
        ).all()
    )
    waha = _estados_waha(phones, _cliente)
    return [
        EstadoLinea(
            phone_id=p.id,
            linea=p.label,
            sesion=p.session,
            activa=bool(p.active),
            vendedor=(vendedores.get(p.sm_id) or f"Vendedor {p.sm_id}") if p.sm_id is not None else None,
            waha=waha[p.id],
            sondeo=sondeo(p, ahora),
            webhook_reciente=_reciente(p.webhook_last_at, ahora),
            ultimo_sondeo=_utc(p.last_reconciled_at),
            ultimo_mensaje=_utc(ultimos.get(p.id)),
        )
        for p in phones
    ]
