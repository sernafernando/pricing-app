"""Envíos Flex → "Generar PDF" (handoffs/etiquetas-pdf-solo-elite-tarea.md, owner correction 17/12).

The user picks a mensajería and an address type; `generar` takes the Flex shipments of the screen's dates assigned to
that mensajería with that address type, skips the ones already inside a stored PDF, fetches the rest from ML
(`response_type=pdf`, 50 per call, one by one when ML refuses a call), merges them into ONE file and stores it as an
`EtiquetaPdf` row. Nothing is generated at print or at ZIP upload: the automatic per-batch PDF lives on the branch
`archive/etiquetas-pdf-zip`.

Storage follows the app's attachments (`tacticals_adjuntos`): a folder setting, the path relative to it in the row,
`ruta_de` refusing a path outside the folder.
"""

from __future__ import annotations

import io
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional

from pypdf import PdfReader, PdfWriter
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_pdf import LISTO, EtiquetaPdf
from app.models.ml_orders_ops import MlShipmentOps
from app.services.preparacion_etiquetas.envios import domicilio_de

logger = logging.getLogger(__name__)

FLEX_ML = "self_service"
# ML /shipment_labels takes up to 50 shipment ids per call.
LOTE_ML = 50

# fetch(shipment_ids) -> {"ok": True, "pdf": bytes} | {"ok": False, "error": str, "code": str}
Fetch = Callable[[list[str]], dict]


class PdfInvalido(ValueError):
    """A stored path that would leave the folder."""


@dataclass
class Resultado:
    generados: int
    ya_tenian: int
    fallidos: int
    pdf_id: Optional[uuid.UUID] = None
    error: Optional[str] = None


def elegidos(db: Session, logistica_id: int, domicilio: str, desde: date, hasta: date) -> list[str]:
    """The Flex shipments with a date in [desde, hasta] assigned to `logistica_id` whose address type is `domicilio`,
    in shipment order. A shipment ML data was not ingested for has no known address: it is left out and logged."""
    ids = [
        sid
        for (sid,) in db.query(EtiquetaEnvio.shipping_id).filter(
            EtiquetaEnvio.logistica_id == logistica_id,
            EtiquetaEnvio.fecha_envio >= desde,
            EtiquetaEnvio.fecha_envio <= hasta,
        )
        if str(sid).isdigit()
    ]
    if not ids:
        return []
    filas = db.query(MlShipmentOps).filter(MlShipmentOps.shipment_id.in_([int(s) for s in ids])).all()
    if len(filas) < len(ids):
        conocidos = {str(e.shipment_id) for e in filas}
        logger.info("Etiquetas PDF: sin datos de ML, fuera del PDF: %s", [s for s in ids if s not in conocidos])
    return sorted(
        (str(e.shipment_id) for e in filas if e.logistic_type == FLEX_ML and domicilio_de(e) == domicilio), key=int
    )


def ya_guardados(db: Session, ids: list[str]) -> set[str]:
    """The ones among `ids` already inside a stored PDF (not among the labels ML did not render there)."""
    if not ids:
        return set()
    filas = (
        db.query(EtiquetaPdf).filter(EtiquetaPdf.estado == LISTO, EtiquetaPdf.shipment_ids.has_any(array(ids))).all()
    )
    dentro: set[str] = set()
    for pdf in filas:
        dentro |= set(pdf.shipment_ids or []) - set(pdf.faltantes or [])
    return dentro & set(ids)


def _raiz() -> Path:
    return Path(settings.ETIQUETAS_PDF_DIR).resolve()


def ruta_de(pdf: EtiquetaPdf) -> Path:
    """The stored file's absolute path; `PdfInvalido` when the stored path would leave the folder."""
    raiz = _raiz()
    ruta = (raiz / (pdf.path_archivo or "")).resolve()
    if not pdf.path_archivo or not ruta.is_relative_to(raiz):
        raise PdfInvalido(f"El PDF {pdf.id} tiene una ruta inválida")
    return ruta


@dataclass
class Descarga:
    partes: list[bytes]
    faltantes: list[str]
    error: Optional[str]
    # ML or the proxy is down (not a refused shipment): nothing is kept.
    caido: bool = False


# Answers of `fetch_shipment_labels_pdf` that say ML is unavailable, not that a shipment cannot be printed (a transport
# error raises instead).
CAIDO = {"ML_SERVER_ERROR", "AUTH_ERROR", "UNKNOWN_RESPONSE"}


def descargar(ids: list[str], fetch: Fetch) -> Descarga:
    """The label PDFs of `ids`, `LOTE_ML` per ML call. A call ML refuses is retried one shipment at a time (ML fails the
    whole call when any one of them cannot be printed); when ML is down it stops right there."""
    partes: list[bytes] = []
    faltantes: list[str] = []
    error: Optional[str] = None
    for i in range(0, len(ids), LOTE_ML):
        lote = ids[i : i + LOTE_ML]
        respuesta = fetch(lote)
        if respuesta.get("ok"):
            partes.append(respuesta["pdf"])
            continue
        error = respuesta.get("error")
        if respuesta.get("code") in CAIDO:
            return Descarga([], list(ids), error, caido=True)
        if len(lote) == 1:
            faltantes += lote
            continue
        for sid in lote:
            uno = fetch([sid])
            if uno.get("ok"):
                partes.append(uno["pdf"])
            else:
                error = uno.get("error")
                if uno.get("code") in CAIDO:
                    return Descarga([], list(ids), error, caido=True)
                faltantes.append(sid)
    return Descarga(partes, faltantes, error)


def unir(partes: list[bytes]) -> bytes:
    writer = PdfWriter()
    for parte in partes:
        writer.append(PdfReader(io.BytesIO(parte)))
    salida = io.BytesIO()
    writer.write(salida)
    return salida.getvalue()


def _guardar(pdf_id: uuid.UUID, contenido: bytes, ahora: datetime) -> str:
    relativa = f"{ahora:%Y-%m}/{pdf_id}.pdf"
    ruta = _raiz() / relativa
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".part")
    temporal.write_bytes(contenido)
    os.replace(temporal, ruta)
    return relativa


def generar(
    db: Session,
    fetch: Fetch,
    *,
    logistica_id: int,
    domicilio: str,
    desde: date,
    hasta: date,
    usuario_id: Optional[int],
    ahora: datetime,
) -> Resultado:
    """One PDF with the chosen shipments not yet in a stored one. Fetches while the request waits (the user clicked
    and is looking at the result). Commits the row it stores."""
    ids = elegidos(db, logistica_id, domicilio, desde, hasta)
    dentro = ya_guardados(db, ids)
    pedir = [s for s in ids if s not in dentro]
    if not pedir:
        return Resultado(0, len(dentro), 0)
    # Only reads so far: the connection goes back to the pool while ML answers (the pool-exhaustion incidents).
    db.rollback()
    try:
        descarga = descargar(pedir, fetch)
    except Exception as exc:  # network, proxy
        logger.warning("Etiquetas PDF: falló la descarga: %s", exc)
        return Resultado(0, len(dentro), len(pedir), error="No se pudo pedir las etiquetas a Mercado Libre")
    if not descarga.partes:
        return Resultado(0, len(dentro), len(pedir), error=descarga.error or "ML no devolvió las etiquetas")
    if set(pedir) <= ya_guardados(db, pedir):
        # Another click stored them while ML answered: no second PDF with the same labels.
        return Resultado(0, len(dentro) + len(pedir), 0)
    pdf_id = uuid.uuid4()
    relativa = _guardar(pdf_id, unir(descarga.partes), ahora)
    db.add(
        EtiquetaPdf(
            id=pdf_id,
            usuario_id=usuario_id,
            shipment_ids=pedir,
            estado=LISTO,
            path_archivo=relativa,
            faltantes=list(descarga.faltantes),
            intentos=1,
            error=descarga.error if descarga.faltantes else None,
        )
    )
    try:
        db.commit()
    except Exception:
        db.rollback()
        (_raiz() / relativa).unlink(missing_ok=True)  # no row points at it
        raise
    fallidos = len(descarga.faltantes)
    return Resultado(len(pedir) - fallidos, len(dentro), fallidos, pdf_id, descarga.error if fallidos else None)
