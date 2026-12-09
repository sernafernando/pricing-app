"""Market data from Nubimetrics for users with `nubimetrics.ver` (handoffs/nubimetrics-plan.md, owner L1-L3)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.core.config import settings
from app.schemas.nubimetrics import EstadoNubimetrics, EstadoNubimetricsUpdate, MercadoResponse
from app.services import nubimetrics_cliente as nc
from app.services import nubimetrics_estado
from app.services import nubimetrics_mercado as servicio

router = APIRouter(prefix="/nubimetrics", tags=["nubimetrics"])

PERMISO = "nubimetrics.ver"
PERMISO_CONFIG = "nubimetrics.config"  # the on/off switch, the daily budget and the usage


def _rechazo(error: nc.NubimetricsError) -> HTTPException:
    if isinstance(error, (nc.NubimetricsNoConfigurado, servicio.Apagado)):
        return HTTPException(status_code=503, detail=str(error))
    if isinstance(error, (servicio.SinCupo, nc.NubimetricsLimite)):
        return HTTPException(status_code=429, detail=str(error))
    return HTTPException(status_code=502, detail=str(error))


@router.get("/mercado", response_model=MercadoResponse)
def mercado(
    titulo: str = Query(..., min_length=2, max_length=100, description="Words of the listing titles"),
    marca: Optional[str] = Query(None, max_length=60),
    categoria: Optional[str] = Query(
        None, pattern=r"^\s*[Mm][Ll][Aa][0-9]{1,12}\s*$", description="Leaf category id, e.g. MLA430901"
    ),
    actualizar: bool = Query(False, description="Fetch again if the stored answer is at least an hour old"),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> MercadoResponse:
    """How a product moves in the whole MercadoLibre market, including products we do not sell: each matching
    listing with its units over Nubimetrics' window (about the current and the previous month) and per day, its
    price and seller alias, and the same added up per model. Figures are approximate; answers are kept 3 days.
    422 for a title of fewer than 2 characters once trimmed; 503 without a key or while it is off; 429 when the
    day's or the hour's budget or Nubimetrics' rate limit is reached; 502 if Nubimetrics fails or answers with an
    unexpected shape (a refused key or a rate limit also turns the integration off)."""
    titulo = titulo.strip()
    if len(titulo) < 2:
        raise HTTPException(status_code=422, detail="El título tiene que tener al menos 2 caracteres")
    try:
        return servicio.mercado(db, titulo, marca, categoria, actualizar)
    except nc.NubimetricsError as error:
        raise _rechazo(error) from None


def _estado(db: Session) -> EstadoNubimetrics:
    ahora = datetime.now(timezone.utc)
    return EstadoNubimetrics(
        **nubimetrics_estado.leer(db),
        configurado=bool(settings.NUBIMETRICS_API_KEY),
        **dict(zip(("usadas_hoy", "usadas_esta_hora"), nubimetrics_estado.usadas(db, ahora))),
        uso=nubimetrics_estado.uso(db, ahora),
    )


@router.get("/estado", response_model=EstadoNubimetrics)
def estado(
    usuario: Usuario = Depends(require_permiso(PERMISO_CONFIG)),
    db: Session = Depends(get_db),
) -> EstadoNubimetrics:
    """The integration for an admin: whether it is on (and why it turned itself off), whether the key is set, the
    budgets per day and per hour, the limit Nubimetrics stated when it refused (if any), the requests sent today and
    this hour, and the requests (and failed calls) of each of the last 7 days. The owner's own Claude uses the same
    Nubimetrics account; its requests do not show here."""
    return _estado(db)


@router.put("/estado", response_model=EstadoNubimetrics)
def configurar(
    cambio: EstadoNubimetricsUpdate,
    usuario: Usuario = Depends(require_permiso(PERMISO_CONFIG)),
    db: Session = Depends(get_db),
) -> EstadoNubimetrics:
    """Turn the integration on or off without a deploy, and set its budgets (1-10000 requests a day, 1-1000 an
    hour). Turning it on clears the reason it turned itself off."""
    nubimetrics_estado.configurar(db, cambio.activo, cambio.llamadas_por_dia, cambio.llamadas_por_hora)
    return _estado(db)
