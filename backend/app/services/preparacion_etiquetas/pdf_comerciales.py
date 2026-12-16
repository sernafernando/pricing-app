"""The ML PDF of the Flex comercial labels of each print batch (handoffs/etiquetas-flex-comercial-pdf-tarea.md).

- `encolar`: called right after a print batch (an Etiquetas ML print or a ZIP uploaded to Envíos Flex) with the
  shipments it printed. Keeps the Flex ones with a business address (`comerciales`) and queues ONE `EtiquetaPdf` for
  them; when they are all inside a PDF already stored or queued (a reprint, or a ZIP of labels printed from Etiquetas
  ML), the new row only points at it (`reusa`). It never fetches anything: the print does not wait for ML.
- `procesar`: the worker's pass. Claims each due row (a lease, so a crashed pass retries later), fetches its labels
  from ML 50 per call (one by one when ML refuses a call), merges them into one file and stores it. A failure retries
  with exponential backoff; after `MAX_INTENTOS` the row is `fallo`, or `listo` with the labels ML did render and the
  rest in `faltantes`.

Storage follows the app's attachments (`tacticals_adjuntos`): a folder setting, the path relative to it in the row,
`ruta_de` refusing a path outside the folder. No attachment of the app has a retention sweep, and neither has this.
"""

from __future__ import annotations

import io
import logging
import os
import uuid
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

from pypdf import PdfReader, PdfWriter
from sqlalchemy import cast
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.etiqueta_pdf import FALLO, LISTO, PENDIENTE, REUSA, EtiquetaPdf
from app.models.ml_orders_ops import MlShipmentOps
from app.models.usuario import Usuario
from app.services.preparacion_etiquetas.envios import COMERCIAL, domicilio_de
from app.services.preparacion_etiquetas.impresiones import inicio_del_dia

logger = logging.getLogger(__name__)

FLEX_ML = "self_service"
# ML /shipment_labels takes up to 50 shipment ids per call.
LOTE_ML = 50
MAX_INTENTOS = 5
ESPERA_BASE_SEGUNDOS = 60
ESPERA_MAXIMA_SEGUNDOS = 3600
# A claimed row is due again after this long: a pass that died mid-fetch is retried.
LEASE = timedelta(minutes=10)
# Rows one worker pass handles at most.
POR_PASADA = 20

# fetch(shipment_ids) -> {"ok": True, "pdf": bytes} | {"ok": False, "error": str, "code": str}
Fetch = Callable[[list[str]], dict]
Sesiones = Callable[[], AbstractContextManager[Session]]


class PdfInvalido(ValueError):
    """A stored path that would leave the folder."""


def comerciales(db: Session, shipment_ids: Iterable[str]) -> list[str]:
    """The Flex (self_service) shipments among `shipment_ids` with a business address, in their order."""
    ids = list(dict.fromkeys(str(s) for s in shipment_ids if str(s).isdigit()))
    if not ids:
        return []
    filas = db.query(MlShipmentOps).filter(MlShipmentOps.shipment_id.in_([int(s) for s in ids])).all()
    if len(filas) < len(ids):
        # Not ingested yet: its address is unknown, so it is not in the PDF; logged so the gap is visible.
        conocidos = {str(e.shipment_id) for e in filas}
        logger.info("Etiquetas PDF: sin datos de ML, fuera del PDF: %s", [s for s in ids if s not in conocidos])
    comercial = {str(e.shipment_id) for e in filas if e.logistic_type == FLEX_ML and domicilio_de(e) == COMERCIAL}
    return [s for s in ids if s in comercial]


def _que_los_contiene(db: Session, ids: list[str]) -> Optional[EtiquetaPdf]:
    """The newest PDF stored or on its way that holds every one of `ids`, none of them among the labels ML did not
    return."""
    return (
        db.query(EtiquetaPdf)
        .filter(
            EtiquetaPdf.estado.in_((PENDIENTE, LISTO)),
            EtiquetaPdf.shipment_ids.op("@>")(cast(ids, JSONB)),
            ~EtiquetaPdf.faltantes.has_any(array(ids)),
        )
        .order_by(EtiquetaPdf.created_at.desc())
        .first()
    )


def nuevo(db: Session, shipment_ids: list[str], **campos) -> EtiquetaPdf:
    """A PDF to fetch for these (already comercial) shipments, due now."""
    pdf = EtiquetaPdf(id=uuid.uuid4(), shipment_ids=list(shipment_ids), estado=PENDIENTE, intentos=0, **campos)
    db.add(pdf)
    db.flush()
    return pdf


def encolar(
    db: Session,
    shipment_ids: Iterable[str],
    *,
    usuario_id: Optional[int],
    impresion_id: Optional[uuid.UUID] = None,
    upload_batch_id: Optional[uuid.UUID] = None,
    nombre_archivo: Optional[str] = None,
) -> Optional[EtiquetaPdf]:
    """Queue the PDF of a print batch's comercial shipments; None when it printed none. Never raises: inside a
    savepoint, a failure is logged and the print goes on without its PDF. Does not commit."""
    try:
        with db.begin_nested():
            ids = comerciales(db, shipment_ids)
            if not ids:
                return None
            campos = dict(
                usuario_id=usuario_id,
                impresion_id=impresion_id,
                upload_batch_id=upload_batch_id,
                nombre_archivo=nombre_archivo,
            )
            existente = _que_los_contiene(db, ids)
            if existente is not None:
                pdf = EtiquetaPdf(id=uuid.uuid4(), shipment_ids=ids, estado=REUSA, reusa_id=existente.id, **campos)
                db.add(pdf)
                db.flush()
                return pdf
            return nuevo(db, ids, **campos)
    except Exception:
        logger.exception("Etiquetas PDF: no se pudo encolar el PDF de %s", impresion_id or upload_batch_id)
        return None


def _raiz() -> Path:
    return Path(settings.ETIQUETAS_PDF_DIR).resolve()


def ruta_de(pdf: EtiquetaPdf) -> Path:
    """The stored file's absolute path; `PdfInvalido` when the stored path would leave the folder."""
    raiz = _raiz()
    ruta = (raiz / (pdf.path_archivo or "")).resolve()
    if not pdf.path_archivo or not ruta.is_relative_to(raiz):
        raise PdfInvalido(f"El PDF {pdf.id} tiene una ruta inválida")
    return ruta


def efectivo(db: Session, pdf: EtiquetaPdf) -> EtiquetaPdf:
    """The PDF to show and download: the one a `reusa` row points at, else itself."""
    if pdf.estado == REUSA and pdf.reusa_id is not None:
        return db.get(EtiquetaPdf, pdf.reusa_id) or pdf
    return pdf


def espera(intentos: int) -> timedelta:
    return timedelta(seconds=min(ESPERA_BASE_SEGUNDOS * 2 ** max(intentos - 1, 0), ESPERA_MAXIMA_SEGUNDOS))


@dataclass
class Descarga:
    partes: list[bytes]
    faltantes: list[str]
    error: Optional[str]
    # ML or the proxy is down (not a refused shipment): nothing is kept, the backoff waits for it.
    caido: bool = False


# Answers of `fetch_shipment_labels_pdf` that say ML is unavailable, not that a shipment cannot be printed (a transport
# error raises instead, and `procesar` retries it the same way).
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


def _liberar_reusos(db: Session, pdf_id: uuid.UUID, ahora: datetime) -> None:
    """A PDF that ended `fallo` frees the batches that reused it: each one fetches its own (they may be a subset ML
    can still render)."""
    db.query(EtiquetaPdf).filter(EtiquetaPdf.reusa_id == pdf_id, EtiquetaPdf.estado == REUSA).update(
        {"estado": PENDIENTE, "reusa_id": None, "intentos": 0, "proximo_intento_at": ahora},
        synchronize_session=False,
    )


def _fallar(db: Session, pdf: EtiquetaPdf, error: str, ahora: datetime) -> None:
    pdf.estado, pdf.error = FALLO, error
    _liberar_reusos(db, pdf.id, ahora)


def _reclamar(sesiones: Sesiones, ahora: datetime) -> Optional[tuple[uuid.UUID, list[str], int, datetime]]:
    with sesiones() as db:
        while True:
            pdf = (
                db.query(EtiquetaPdf)
                .filter(EtiquetaPdf.estado == PENDIENTE, EtiquetaPdf.proximo_intento_at <= ahora)
                .order_by(EtiquetaPdf.proximo_intento_at, EtiquetaPdf.created_at)
                .with_for_update(skip_locked=True)
                .first()
            )
            if pdf is None:
                db.rollback()
                return None
            if pdf.intentos < MAX_INTENTOS:
                break
            # Every attempt was claimed and none could close it (the close itself kept failing): it ends visible.
            _fallar(db, pdf, pdf.error or "No se pudo guardar el PDF después de varios intentos", ahora)
            db.commit()
        pdf.intentos += 1
        # From the claim, not from the pass start: a row claimed late in a long pass keeps a full lease.
        pdf.proximo_intento_at = max(ahora, datetime.now(timezone.utc)) + LEASE
        reclamo = (pdf.id, list(pdf.shipment_ids), pdf.intentos, pdf.proximo_intento_at)
        db.commit()
        return reclamo


def _cerrar(sesiones: Sesiones, reclamo, descarga: Optional[Descarga], error: Optional[str], ahora: datetime) -> None:
    pdf_id, _, intentos, lease = reclamo
    ultimo = intentos >= MAX_INTENTOS
    completo = descarga is not None and descarga.partes and not descarga.faltantes
    guardar = descarga is not None and descarga.partes and (completo or ultimo)
    relativa = None
    if guardar:
        try:
            relativa = _guardar(pdf_id, unir(descarga.partes), ahora)
        except Exception as exc:  # a broken PDF from ML, a full disk: retried, then `fallo`
            logger.warning("Etiquetas PDF %s: no se pudo guardar: %s", pdf_id, exc)
            error = f"No se pudo armar el PDF: {type(exc).__name__}: {exc}"
    with sesiones() as db:
        pdf = (
            db.query(EtiquetaPdf)
            .filter(EtiquetaPdf.id == pdf_id, EtiquetaPdf.proximo_intento_at == lease)
            .with_for_update()
            .one_or_none()
        )
        if pdf is None:  # the lease ran out and another pass took it
            db.rollback()
            return
        if relativa:
            pdf.estado, pdf.path_archivo, pdf.faltantes = LISTO, relativa, list(descarga.faltantes)
            pdf.error = None
        else:
            pdf.error = error or (descarga.error if descarga else None) or "ML no devolvió las etiquetas"
            if ultimo:
                _fallar(db, pdf, pdf.error, ahora)
            else:
                pdf.proximo_intento_at = ahora + espera(intentos)
        db.commit()


def procesar(
    sesiones: Sesiones,
    fetch: Fetch,
    ahora: datetime,
    limite: int = POR_PASADA,
    deadline: Optional[datetime] = None,
) -> int:
    """Fetch and store the due PDFs, at most `limite` and never starting one past `deadline` (the worker's: this pass
    must not delay the other jobs); returns how many rows it handled. Holds no session while ML answers."""
    hechos = 0
    while hechos < limite:
        if deadline is not None and datetime.now(timezone.utc) >= deadline:
            break
        reclamo = _reclamar(sesiones, ahora)
        if reclamo is None:
            break
        descarga: Optional[Descarga] = None
        error: Optional[str] = None
        try:
            descarga = descargar(reclamo[1], fetch)
        except Exception as exc:  # network, proxy: retried like an ML error
            logger.warning("Etiquetas PDF %s: falló la descarga: %s", reclamo[0], exc)
            error = f"{type(exc).__name__}: {exc}"
        try:
            _cerrar(sesiones, reclamo, descarga, error, ahora)
        except Exception:  # the row stays leased: claimed again when it runs out, `fallo` after the last attempt
            logger.exception("Etiquetas PDF %s: no se pudo cerrar el intento", reclamo[0])
        hechos += 1
    return hechos


def _destinos(db: Session, pdfs: Iterable[EtiquetaPdf]) -> dict[uuid.UUID, EtiquetaPdf]:
    """The PDFs the `reusa` rows among `pdfs` point at, in one query."""
    ids = {p.reusa_id for p in pdfs if p.estado == REUSA and p.reusa_id is not None}
    if not ids:
        return {}
    return {p.id: p for p in db.query(EtiquetaPdf).filter(EtiquetaPdf.id.in_(ids))}


def resumen(db: Session, pdf: EtiquetaPdf, destinos: Optional[dict[uuid.UUID, EtiquetaPdf]] = None) -> dict:
    """What the historial shows of a batch's PDF: its own shipment count, the state and file of the PDF it downloads
    (itself, or the one it reuses; `destinos` preloads those for a list)."""
    if destinos is not None and pdf.estado == REUSA and pdf.reusa_id in destinos:
        real = destinos[pdf.reusa_id]
    else:
        real = efectivo(db, pdf)
    return {
        "id": pdf.id,
        "estado": real.estado,
        "cantidad": len(pdf.shipment_ids or []),
        "faltantes": list(real.faltantes or []),
        "error": real.error if real.estado != LISTO else None,
    }


def subidas(db: Session, desde: Optional[date], hasta: Optional[date], limit: int) -> list[dict]:
    """The comercial PDFs of the ZIPs uploaded to Envíos Flex (they are not in the print log), newest first; `desde` /
    `hasta` are business days in Argentina, both included."""
    q = (
        db.query(EtiquetaPdf, Usuario.nombre)
        .outerjoin(Usuario, Usuario.id == EtiquetaPdf.usuario_id)
        .filter(EtiquetaPdf.upload_batch_id.isnot(None))
    )
    if desde is not None:
        q = q.filter(EtiquetaPdf.created_at >= inicio_del_dia(desde))
    if hasta is not None:
        q = q.filter(EtiquetaPdf.created_at < inicio_del_dia(hasta + timedelta(days=1)))
    filas = q.order_by(EtiquetaPdf.created_at.desc(), EtiquetaPdf.id).limit(limit).all()
    destinos = _destinos(db, [pdf for pdf, _ in filas])
    return [
        {
            **resumen(db, pdf, destinos),
            "usuario": {"id": pdf.usuario_id, "nombre": nombre} if pdf.usuario_id is not None else None,
            "created_at": pdf.created_at,
            "nombre_archivo": pdf.nombre_archivo,
        }
        for pdf, nombre in filas
    ]


def por_impresion(db: Session, impresion_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """The PDF summary of each print that has one."""
    ids = list(impresion_ids)
    if not ids:
        return {}
    filas = db.query(EtiquetaPdf).filter(EtiquetaPdf.impresion_id.in_(ids)).all()
    destinos = _destinos(db, filas)
    return {pdf.impresion_id: resumen(db, pdf, destinos) for pdf in filas}
