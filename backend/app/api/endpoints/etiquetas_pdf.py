"""Envíos Flex → "Generar PDF" (handoffs/etiquetas-pdf-solo-elite-tarea.md, owner correction 17/12).

- POST /etiquetas-envio/pdf                    one ML PDF with the Flex labels of a mensajería and an address type
- GET  /etiquetas-envio/pdf/{pdf_id}/archivo   its download

Both under `envios_flex.ver`, the permission of the Envíos Flex screen.
"""

import uuid
from datetime import date, datetime, timezone
from typing import List, Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.endpoints.etiquetas_shared import _check_permiso
from app.core.constants import BUSINESS_TIMEZONE
from app.core.database import get_db
from app.models.etiqueta_pdf import LISTO, EtiquetaPdf
from app.models.logistica import Logistica
from app.models.usuario import Usuario
from app.services import ml_webhook_service
from app.services.preparacion_etiquetas import pdf_comerciales
from app.services.preparacion_etiquetas.envios import DOMICILIOS

router = APIRouter()

PERMISO = "envios_flex.ver"


class GenerarPdfRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logistica_id: int
    domicilio: Literal[DOMICILIOS]  # type: ignore[valid-type]
    fecha_desde: date
    fecha_hasta: date

    @model_validator(mode="after")
    def _rango(self) -> "GenerarPdfRequest":
        if self.fecha_hasta < self.fecha_desde:
            raise ValueError("La fecha hasta no puede ser anterior a la fecha desde")
        return self


class PdfAnterior(BaseModel):
    id: uuid.UUID
    created_at: datetime
    # How many of the skipped labels it holds.
    cantidad: int


class GenerarPdfResponse(BaseModel):
    # Labels in the new PDF; already inside a stored PDF (not asked again); ML did not return.
    generados: int
    ya_tenian: int
    fallidos: int
    # None when no PDF was stored (nothing to ask, or ML returned nothing).
    pdf_id: Optional[uuid.UUID] = None
    error: Optional[str] = None
    # The stored PDFs holding the skipped labels, newest first: they can still be downloaded.
    anteriores: List[PdfAnterior] = []


@router.post("/etiquetas-envio/pdf", response_model=GenerarPdfResponse)
def generar_pdf(
    body: GenerarPdfRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
) -> dict:
    """The ML PDF of the Flex shipments of the dates assigned to the chosen mensajería with the chosen address type.
    The ones already in a stored PDF are skipped; 404 when the mensajería does not exist."""
    _check_permiso(db, current_user, PERMISO)
    if db.get(Logistica, body.logistica_id) is None:
        raise HTTPException(status_code=404, detail="Mensajería no encontrada")
    resultado = pdf_comerciales.generar(
        db,
        ml_webhook_service.fetch_shipment_labels_pdf,
        logistica_id=body.logistica_id,
        domicilio=body.domicilio,
        desde=body.fecha_desde,
        hasta=body.fecha_hasta,
        usuario_id=current_user.id,
        ahora=datetime.now(timezone.utc),
    )
    return vars(resultado)


@router.get("/etiquetas-envio/pdf/{pdf_id}/archivo")
def descargar_pdf(
    pdf_id: uuid.UUID, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
) -> FileResponse:
    """A stored PDF; 404 when it does not exist or its file is gone."""
    _check_permiso(db, current_user, PERMISO)
    pdf = db.get(EtiquetaPdf, pdf_id)
    if pdf is None or pdf.estado != LISTO:
        raise HTTPException(status_code=404, detail="PDF no encontrado")
    try:
        ruta = pdf_comerciales.ruta_de(pdf)
    except pdf_comerciales.PdfInvalido:
        raise HTTPException(status_code=404, detail="PDF no encontrado")
    if not ruta.is_file():
        raise HTTPException(status_code=404, detail="El archivo del PDF no está en el servidor")
    momento = pdf.created_at.astimezone(ZoneInfo(BUSINESS_TIMEZONE))
    return FileResponse(ruta, media_type="application/pdf", filename=f"etiquetas-{momento:%Y%m%d-%H%M}.pdf")
