"""Market data from Nubimetrics for users with `nubimetrics.ver` (handoffs/nubimetrics-plan.md, owner L1-L3)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.nubimetrics import MercadoResponse
from app.services import nubimetrics_cliente as nc
from app.services import nubimetrics_mercado as servicio

router = APIRouter(prefix="/nubimetrics", tags=["nubimetrics"])

PERMISO = "nubimetrics.ver"


def _rechazo(error: nc.NubimetricsError) -> HTTPException:
    if isinstance(error, nc.NubimetricsNoConfigurado):
        return HTTPException(status_code=503, detail=str(error))
    if isinstance(error, (servicio.SinCupo, nc.NubimetricsLimite)):
        return HTTPException(status_code=429, detail=str(error))
    return HTTPException(status_code=502, detail=str(error))


@router.get("/mercado", response_model=MercadoResponse)
def mercado(
    titulo: str = Query(..., min_length=2, max_length=100, description="Words of the listing titles"),
    marca: Optional[str] = Query(None, max_length=60),
    categoria: Optional[str] = Query(None, max_length=20, description="Leaf category id, e.g. MLA430901"),
    actualizar: bool = Query(False, description="Fetch again if the stored answer is at least an hour old"),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> MercadoResponse:
    """How a product moves in the whole MercadoLibre market, including products we do not sell: each matching
    listing with its units over Nubimetrics' window (about the current and the previous month) and per day, its
    price and seller alias, and the same added up per model. Figures are approximate; answers are kept for a day.
    503 without a key, 429 when the daily budget or Nubimetrics' rate limit is reached, 502 if Nubimetrics fails."""
    try:
        return servicio.mercado(db, titulo, marca, categoria, actualizar)
    except nc.NubimetricsError as error:
        raise _rechazo(error) from None
