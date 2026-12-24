"""
SSE stream endpoint — single multiplexed connection per client.

Clients subscribe to channels via query params and receive real-time
notification events when backend mutations occur. Events are lightweight
signals ("something changed"); the client re-fetches data via REST.

Usage:
    GET /api/sse/stream?channels=etiquetas:changed,notificaciones:updated
    Authorization: Bearer <token>
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from typing import AsyncGenerator

from app.api.deps import get_current_user_transient
from app.core.logging import get_logger
from app.core.sse import SSEConnectionManager, canal_de_usuario
from app.models.usuario import Usuario

logger = get_logger(__name__)

router = APIRouter(prefix="/sse", tags=["SSE"])

# ── Valid channel registry ───────────────────────────────────────

VALID_CHANNELS = {
    "etiquetas:changed",
    "notificaciones:updated",
    "free-shipping:count",
    "ml-publications:mejores-ofertas",
    "alertas:updated",
    "claims:updated",
    "shipments:webhook",
    "tickets:badge",
    "tickets:changed",
    "ml_bot:questions",
    "producto_color:changed",
    "publicacion_color:changed",
    "proveedores:sync",
    "mail:nuevo",  # mail.sync stored mail or a read state changed: the open inboxes update (at most mail ids in it)
    "document-messages:changed",  # the chat of a document: its kind and id only (`services/document_history`)
    "whatsapp:changed",  # messages stored or their ticks raised: ids only (`services/whatsapp/live.py`)
}

# Delivered per user: a client asking for one is registered on its own `canal_de_usuario`, and the publisher names
# each user it is for (mail: the users who see the mailbox, `bandeja.usuarios_del_buzon`; WhatsApp: the users who may
# read the chat, `whatsapp_bandeja.readers_by_user`).
CANALES_POR_USUARIO = frozenset({"mail:nuevo", "whatsapp:changed"})


def canales_del_cliente(canales: list[str], usuario_id: int) -> list[str]:
    return [canal_de_usuario(c, usuario_id) if c in CANALES_POR_USUARIO else c for c in canales]


@router.get("/stream")
async def sse_stream(
    request: Request,
    channels: str = Query(
        ...,
        description="Comma-separated channel names to subscribe to",
        examples=["etiquetas:changed,alertas:updated"],
    ),
    current_user: Usuario = Depends(get_current_user_transient),
) -> StreamingResponse:
    """
    Server-Sent Events stream endpoint.

    Opens a long-lived connection that pushes events when subscribed
    channels have updates. Client should reconnect on disconnect.

    Requires authentication via Authorization header.
    """
    # Parse and validate channels
    requested_channels = [ch.strip() for ch in channels.split(",") if ch.strip()]
    if not requested_channels:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="At least one channel is required",
        )

    valid = [ch for ch in requested_channels if ch in VALID_CHANNELS]
    invalid = [ch for ch in requested_channels if ch not in VALID_CHANNELS]

    if invalid:
        logger.warning(
            "SSE: client requested invalid channels: %s (user=%s)",
            invalid,
            current_user.username,
        )

    if not valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No valid channels. Valid: {', '.join(sorted(VALID_CHANNELS))}",
        )

    manager: SSEConnectionManager | None = request.app.state.sse_manager
    if manager is None or manager.closing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SSE not available (Redis not connected, or the API is stopping)",
        )
    client_id, queue = manager.register(canales_del_cliente(valid, current_user.id))

    logger.info(
        "SSE: client %s connected (user=%s, channels=%s, total=%d)",
        client_id,
        current_user.username,
        valid,
        manager.active_connections,
    )

    async def event_generator() -> AsyncGenerator[str, None]:
        """Yields SSE events from the client's queue, with heartbeat."""
        heartbeat_seconds = request.app.state.sse_heartbeat_seconds
        try:
            # Initial connection comment
            yield ": connected\n\n"

            while True:
                if await request.is_disconnected():
                    break

                try:
                    event = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                    if event is None:
                        break  # Sentinel: connection evicted or server shutting down
                    yield event
                except asyncio.TimeoutError:
                    # No events for heartbeat_seconds → send heartbeat
                    yield ": heartbeat\n\n"
        finally:
            manager.unregister(client_id)
            logger.info(
                "SSE: client %s disconnected (total=%d)",
                client_id,
                manager.active_connections,
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )
