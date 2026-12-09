"""Each WhatsApp line's health, for the "Estado de WhatsApp" panel (`whatsapp.config`): lets the owner confirm the WAHA
webhook (#2563) works after deploying it, without reading a log.

Per line (the WAHA `test` session left out): active, its vendedor, WAHA's session status, the last webhook event, how
the reconcile polls it now (`webhook`: every 30 minutes because the webhook fed it in the last 30 and it was polled in
them, the worker's own rule; `cada_5_min` otherwise; `apagada`: inactive, never polled), the last poll and the last
message stored. Read-only: the one WAHA call is each session's status GET, through the read-only client. Errors say
only that WAHA did not answer, never the URL, the key or a body."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.tb_salesman import TBSalesman
from app.models.whatsapp import WhatsappMessage, WhatsappPhone
from app.services.whatsapp.waha_client import WahaClient, WahaError
from app.services.whatsapp_bandeja import SESION_PRUEBA
from app.workers.handlers.whatsapp_reconcile import WEBHOOK_FALLBACK

SIN_CONFIGURAR = "WAHA no está configurado en este servidor"
SIN_RESPUESTA = "WAHA no respondió"
# One status read per line: a WAHA that hangs must not hold the panel.
TIMEOUT_WAHA = 5.0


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
    webhook_ultimo: Optional[datetime]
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
        for p in phones:
            try:
                estados[p.id] = EstadoWaha(waha.session_status(p.session), None)
            except WahaError:
                estados[p.id] = EstadoWaha(None, SIN_RESPUESTA)
        return estados
    finally:
        close = getattr(waha, "close", None)
        if close:
            close()


def lineas(db: Session) -> List[EstadoLinea]:
    """Every line but the WAHA test session, by id. Three queries plus one WAHA GET per line."""
    ahora = _ahora()
    phones = list(
        db.scalars(
            select(WhatsappPhone).where(func.lower(WhatsappPhone.session) != SESION_PRUEBA).order_by(WhatsappPhone.id)
        )
    )
    ultimos = dict(
        db.execute(
            select(WhatsappMessage.phone_id, func.max(WhatsappMessage.ts))
            .where(WhatsappMessage.phone_id.in_([p.id for p in phones]))
            .group_by(WhatsappMessage.phone_id)
        ).all()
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
            webhook_ultimo=_utc(p.webhook_last_at),
            ultimo_sondeo=_utc(p.last_reconciled_at),
            ultimo_mensaje=_utc(ultimos.get(p.id)),
        )
        for p in phones
    ]
