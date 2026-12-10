"""Market data from Nubimetrics for users with `nubimetrics.ver` (handoffs/nubimetrics-plan.md, owner L1-L3)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.core.config import settings
from app.schemas.nubimetrics import (
    CategoriasResponse,
    EstadoNubimetrics,
    EstadoNubimetricsUpdate,
    MercadoResponse,
    RankingResponse,
)
from app.services import nubimetrics_categorias as categorias
from app.services import nubimetrics_cliente as nc
from app.services import nubimetrics_estado
from app.services import nubimetrics_mercado as servicio

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/nubimetrics", tags=["nubimetrics"])

PERMISO = "nubimetrics.ver"
PERMISO_CONFIG = "nubimetrics.config"  # the on/off switch, the daily budget and the usage


# What a user reads when Nubimetrics refuses or fails: never its raw text nor an exception name. The detail (key
# scrubbed) goes to the log, and to the admins' alert and panel when it turns the integration off.
FALLA = (
    "Nubimetrics no pudo responder la consulta. Probá de nuevo más tarde; las búsquedas ya hechas siguen disponibles"
)
LIMITE = (
    "Nubimetrics limitó las consultas: se apagó la integración y se avisó a los administradores. "
    "Las búsquedas ya hechas siguen disponibles"
)
CREDENCIALES = (
    "Nubimetrics rechazó la clave de la empresa: se apagó la integración y se avisó a los administradores. "
    "Las búsquedas ya hechas siguen disponibles"
)


def _rechazo(error: nc.NubimetricsError) -> HTTPException:
    # Ours, already plain Spanish: not configured, off, out of budget.
    if isinstance(error, (nc.NubimetricsNoConfigurado, servicio.Apagado)):
        return HTTPException(status_code=503, detail=str(error))
    if isinstance(error, servicio.SinCupo):
        return HTTPException(status_code=429, detail=str(error))
    logger.warning("Nubimetrics: %s", error)
    if isinstance(error, nc.NubimetricsLimite):
        return HTTPException(status_code=429, detail=LIMITE)
    if isinstance(error, nc.NubimetricsCredenciales):
        return HTTPException(status_code=502, detail=CREDENCIALES)
    return HTTPException(status_code=502, detail=FALLA)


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
    day's or the hour's budget, the user's new searches this hour (a cached search is free) or Nubimetrics' rate limit
    is reached; 502 if Nubimetrics fails or answers with an
    unexpected shape (a refused key or a rate limit also turns the integration off)."""
    titulo = titulo.strip()
    if len(titulo) < 2:
        raise HTTPException(status_code=422, detail="El título tiene que tener al menos 2 caracteres")
    try:
        return servicio.mercado(db, titulo, marca, categoria, actualizar, usuario_id=usuario.id)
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
    hour) and, when given, each user's new searches an hour (1-1000). Turning it on clears the reason it turned
    itself off."""
    nubimetrics_estado.configurar(
        db, cambio.activo, cambio.llamadas_por_dia, cambio.llamadas_por_hora, cambio.consultas_por_usuario_hora
    )
    return _estado(db)


# --- Categories (plan PR5, owner L3 (c)) ---------------------------------------------------------------------------

CATEGORIA = Path(
    ...,
    pattern=r"^MLA[0-9]{1,12}(-MLA[0-9]{1,12}){0,9}$",
    description="The category path the search gives, e.g. MLA1648-MLA1700-MLA430901",
)
MES = r"^[0-9]{4}-(0[1-9]|1[0-2])$"
ACTUALIZAR = Query(False, description="Fetch again if the stored answer is at least an hour old")


def _mes(texto: Optional[str], campo: str) -> Optional[date]:
    """`YYYY-MM` as its first day; a month after the current one is refused."""
    if texto is None:
        return None
    mes = date(int(texto[:4]), int(texto[5:7]), 1)
    if mes > categorias._ahora_local().date().replace(day=1):
        raise HTTPException(status_code=422, detail=f"{campo} no puede ser un mes que todavía no empezó")
    return mes


@router.get("/categorias", response_model=CategoriasResponse)
def buscar_categorias(
    buscar: str = Query(..., min_length=2, max_length=60, description="Words of the category name, e.g. router"),
    actualizar: bool = ACTUALIZAR,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> CategoriasResponse:
    """MercadoLibre leaf categories whose name contains `buscar`, most units first (at most 20), with sellers,
    units and average ticket (monthly averages over the last 12 closed months) and their unit growth. Each `id` is
    what the ranking, forecast and size take. Kept 7 days. 422 under 2 characters once trimmed; otherwise errors as /mercado
    (503 off or without key, 429 out of budget, 502 refused or failed, a category this account may not query included)."""
    buscar = buscar.strip()
    if len(buscar) < 2:
        raise HTTPException(status_code=422, detail="La búsqueda tiene que tener al menos 2 caracteres")
    try:
        return categorias.buscar(db, buscar, actualizar, usuario_id=usuario.id)
    except nc.NubimetricsError as error:
        raise _rechazo(error) from None


@router.get("/categorias/{categoria}/ranking", response_model=RankingResponse)
def ranking_categoria(
    categoria: str = CATEGORIA,
    tema: Literal["catalog", "items", "brands", "seller", "official_store"] = Query("catalog"),
    tipo: Literal["si", "gmv"] = Query("si", description="si = units, gmv = revenue"),
    mes: Optional[str] = Query(None, pattern=MES, description="YYYY-MM; the last closed month by default"),
    actualizar: bool = ACTUALIZAR,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> RankingResponse:
    """The category's top 100 for a month in one dimension (catalog products, listings, brands, sellers or official
    stores) by units or revenue, with each row's growth against the previous month and its position's trend. When
    the month has no data yet Nubimetrics gives the previous one (`mes` differs from `mes_pedido`); an empty ranking
    is `sin_datos`, not an error. Kept until the 3rd of next month (at most 7 days). 422 for a bad path or month; otherwise errors as /mercado
    (503 off or without key, 429 out of budget, 502 refused or failed, a category this account may not query included)."""
    try:
        return categorias.ranking(db, categoria, tema, tipo, _mes(mes, "El mes"), actualizar, usuario_id=usuario.id)
    except nc.NubimetricsError as error:
        raise _rechazo(error) from None
