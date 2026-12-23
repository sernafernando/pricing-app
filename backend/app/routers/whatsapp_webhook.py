"""`POST /api/whatsapp/webhook/waha`: WAHA's webhook (owner L5, handoffs/whatsapp-vendedores-tarea.md).

No user session: WAHA proves itself with `X-Webhook-Hmac`, the HMAC-SHA512 of the raw body with
`WAHA_WEBHOOK_HMAC_KEY`. Unset key -> 503; unsigned, badly signed or signed more than 10 minutes ago -> 401; nothing is
stored in any of those. A good event answers 200 at once and is stored after the answer (a background task), so WAHA
never waits on the database; an event lost there (a restart) is caught by the poll (`whatsapp.reconcile`).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.core import database
from app.core.config import settings
from app.services.whatsapp.reconcile import SessionFactory
from app.services.whatsapp.waha_client import WahaClient
from app.services.whatsapp.webhook import MAX_ANTIGUEDAD, SIN_MENSAJE, firma_valida, firmado_hace, procesar_evento

logger = logging.getLogger(__name__)

router = APIRouter(tags=["whatsapp"])

# WAHA's events are a few KB; anything far larger is not one of them.
MAX_CUERPO = 1_000_000
# WhatsApp confirms a delivery within milliseconds, often before the message itself is stored: that ack waits this long
# and is tried once more (else the tick would wait for the poll, up to 30 minutes).
ACK_RETRY_SECONDS = 2.0


@dataclass(frozen=True)
class Ingesta:
    """Where a verified event is stored: the database, the WAHA reader (LID map) and the clock."""

    session_factory: SessionFactory
    client_factory: Callable[[], Any]
    now: Callable[[], datetime]


def get_ingesta() -> Ingesta:
    return Ingesta(
        session_factory=lambda: database.get_background_db(),
        client_factory=lambda: WahaClient(settings.WAHA_URL, settings.WAHA_API_KEY),
        now=lambda: datetime.now(UTC),
    )


async def _leer_cuerpo(request: Request) -> bytes:
    """The raw body, refused (413) past `MAX_CUERPO` before it is all read: the route has no user session, so an
    unsigned sender must not make it hold an arbitrary body in memory."""
    largo = request.headers.get("content-length")
    if largo is not None and (not largo.isdigit() or int(largo) > MAX_CUERPO):
        raise HTTPException(status_code=413, detail="Evento demasiado grande")
    partes, leidos = [], 0
    async for parte in request.stream():
        leidos += len(parte)
        if leidos > MAX_CUERPO:  # no Content-Length, or a wrong one
            raise HTTPException(status_code=413, detail="Evento demasiado grande")
        partes.append(parte)
    return b"".join(partes)


async def _pause(seconds: float) -> None:
    await asyncio.sleep(seconds)


async def _procesar_con_reintento(ingesta: Ingesta, evento: dict[str, Any]) -> None:
    if await run_in_threadpool(_procesar, ingesta, evento) == SIN_MENSAJE:
        await _pause(ACK_RETRY_SECONDS)  # holds no thread and no database connection
        await run_in_threadpool(_procesar, ingesta, evento)


def _procesar(ingesta: Ingesta, evento: dict[str, Any]) -> str | None:
    try:
        resultado = procesar_evento(ingesta.session_factory, ingesta.client_factory, evento, ingesta.now())
        logger.debug("waha webhook %s: %s", evento.get("event"), resultado)
        return resultado
    except Exception as exc:  # noqa: BLE001 -- the poll catches the message; the type only, never a text or phone
        logger.warning("waha webhook %s failed: %s", evento.get("event"), type(exc).__name__)
        return None


@router.post("/whatsapp/webhook/waha")
async def webhook_waha(
    request: Request,
    background: BackgroundTasks,
    ingesta: Ingesta = Depends(get_ingesta),
) -> dict[str, bool]:
    clave = settings.WAHA_WEBHOOK_HMAC_KEY
    if not clave:
        raise HTTPException(status_code=503, detail="El webhook de WAHA no está configurado")
    cuerpo = await _leer_cuerpo(request)
    if not firma_valida(cuerpo, request.headers.get("X-Webhook-Hmac"), clave):
        raise HTTPException(status_code=401, detail="Firma inválida")
    try:
        evento = json.loads(cuerpo)
    except ValueError:
        raise HTTPException(status_code=400, detail="El evento no es JSON") from None
    if not isinstance(evento, dict):
        raise HTTPException(status_code=400, detail="El evento no es un objeto")
    edad = firmado_hace(evento, ingesta.now())
    if edad is None or abs(edad) > MAX_ANTIGUEDAD:  # too old, or dated far ahead (a clock gone wrong)
        raise HTTPException(status_code=401, detail="Evento vencido")
    background.add_task(_procesar_con_reintento, ingesta, evento)
    return {"ok": True}
