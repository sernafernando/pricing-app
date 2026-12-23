"""Play a recorded Anura call through Pricing (anura stage 2, S7-S9), shared by the customer panel and the "Llamadas"
screen. Each caller checks who may hear which call; here Anura is asked for the recording's short-lived URL and the
audio is streamed through: GET only, nothing stored, `Cache-Control: no-store`, and the URL never reaches the answer or
a log. Every play is audited (who, when, call, customer) before the audio starts."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.services.anura import acceso
from app.services.anura.client import AnuraError, abrir_audio

logger = logging.getLogger(__name__)

PERMISO_ESCUCHAR = "clientes.escuchar_llamadas"
# The audited entity of a call no customer owns: the call itself (`entidad_id` is Anura's call id).
ENTIDAD_LLAMADA = "anura_llamada"


def entidad(anura_id: int, cust_ids: list[int]) -> dict[str, Any]:
    """The audited entity of a play: the call's customer (the first one when several share the number), so it shows in
    that customer's history, else the call."""
    if cust_ids:
        return de_entidad(TipoAccion.LLAMADA_ESCUCHADA, cust_ids[0])
    return {"item_id": None, "entidad_tipo": ENTIDAD_LLAMADA, "entidad_id": anura_id}


def reproducir(
    db: Session, anura_id: int, *, usuario_id: int, entidad: dict[str, Any], valores: dict[str, Any]
) -> StreamingResponse:
    """The recording's audio, streamed; the play is audited with `entidad` and `valores` plus the call id. 404 when
    Anura has no recording, 502 when Anura fails, 503 when it is not configured (none of them audited). Closes `db`
    before the audio starts."""
    if not acceso.configurado():
        raise HTTPException(status_code=503, detail="Anura no está configurado")
    try:
        anura = acceso.cliente_web()
    except AnuraError as exc:  # the stored token could not be read, or the token was refused earlier
        logger.warning("anura recording of call %s: %s", anura_id, exc)
        raise HTTPException(status_code=502, detail="Anura no devolvió la grabación") from None
    try:
        grabacion = anura.grabacion(anura_id)
        audio = abrir_audio(grabacion) if grabacion is not None else None
    except AnuraError as exc:  # its text is the call and the status or exception type: never the URL
        logger.warning("anura recording of call %s: %s", anura_id, exc)
        raise HTTPException(status_code=502, detail="Anura no devolvió la grabación") from None
    finally:
        anura.close()
    if audio is None:
        raise HTTPException(status_code=404, detail="Grabación no encontrada")
    try:
        db.add(
            Auditoria(
                **entidad,
                usuario_id=usuario_id,
                tipo_accion=TipoAccion.LLAMADA_ESCUCHADA,
                valores_nuevos={"anura_id": anura_id, **valores},
                fecha=datetime.now(UTC).replace(tzinfo=None),  # naive UTC, like the column's default
            )
        )
        db.commit()
    except Exception:
        audio.close()
        raise
    db.close()  # the audio streams for minutes: no database connection held meanwhile
    return StreamingResponse(
        audio.chunks(), media_type=audio.mime, headers={"Cache-Control": "no-store", "Content-Disposition": "inline"}
    )
