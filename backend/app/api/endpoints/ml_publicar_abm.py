"""ML-Publicar integration: on-demand ABM refresh (scriptItem + 10 live price lists)."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_async_db
from app.core.exceptions import ErrorCode, api_error
from app.models.usuario import Usuario
from app.services.ml_publicar_abm_refresh import (
    AbmNotFoundError,
    GbpUpstreamError,
    refresh_abm_from_gbp,
)

router = APIRouter(prefix="/integraciones/ml-publicar", tags=["ML-Publicar integrations"])

# Gate for the Coolify service user (JWT via POST /api/auth/login). Seeded for ADMIN; assign via override.
PERMISO_ABM_REFRESH = "integrations.ml_publicar_abm_refresh"


class AbmRefreshRequest(BaseModel):
    item_code: Optional[str] = Field(None, description="ABM / item_code (preferred)")
    item_id: Optional[int] = Field(None, description="GBP item_id when already known")
    include_stock: bool = False
    include_tax: bool = False

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def require_key(self) -> AbmRefreshRequest:
        if self.item_id is None and not (self.item_code and self.item_code.strip()):
            raise ValueError("item_code or item_id is required")
        if self.item_code is not None:
            self.item_code = self.item_code.strip() or None
        return self


class AbmDimensions(BaseModel):
    weight: Optional[float] = None
    volume: Optional[float] = None
    wide: Optional[float] = None
    large: Optional[float] = None
    higth: Optional[float] = None

    model_config = ConfigDict(extra="forbid")


class AbmRefreshMeta(BaseModel):
    gbp_item_refreshed: bool
    lists_ok: list[int]
    lists_missing: list[int]
    lists_error: list[int] = Field(default_factory=list)
    source: str
    include_stock: bool
    include_tax: bool

    model_config = ConfigDict(extra="forbid")


class AbmRefreshResponse(BaseModel):
    item_id: int
    item_code: str
    item_desc: Optional[str] = None
    brand_id: Optional[int] = None
    brand_desc: Optional[str] = None
    dimensions: AbmDimensions
    images: dict[str, Optional[str]]
    prices_final_pesos: dict[str, Optional[float]]
    cotizacion_dolar_by_list: dict[str, Optional[float]]
    tax_percentage: Optional[float] = None
    stock: Optional[int] = None
    raw: dict[str, Any]
    meta: AbmRefreshMeta

    model_config = ConfigDict(extra="forbid")


@router.post("/abm/refresh", response_model=AbmRefreshResponse)
async def refresh_abm(
    body: AbmRefreshRequest,
    db: Session = Depends(get_async_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_ABM_REFRESH)),
) -> AbmRefreshResponse:
    """Pull one ABM from GBP (scriptItem + Final_Pesos for web+PVP lists) for ML-Publicar.

    Does not write PVP rows into `precios_ml` (UI override). Upserts `tb_item` only.
    """
    _ = current_user
    try:
        result = await refresh_abm_from_gbp(
            db,
            item_code=body.item_code,
            item_id=body.item_id,
            include_stock=body.include_stock,
            include_tax=body.include_tax,
        )
    except AbmNotFoundError:
        raise api_error(404, "ABM_NOT_FOUND", "ABM not found in GBP") from None
    except ValueError as exc:
        if "mismatch" in str(exc).lower():
            raise api_error(409, ErrorCode.CONFLICT, "item_id and item_code mismatch") from exc
        raise api_error(422, ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    except GbpUpstreamError as exc:
        if exc.timeout:
            raise api_error(504, "GBP_UPSTREAM_TIMEOUT", str(exc)) from exc
        raise api_error(502, "GBP_UPSTREAM_ERROR", str(exc)) from exc

    return AbmRefreshResponse(
        item_id=result.item_id,
        item_code=result.item_code,
        item_desc=result.item_desc,
        brand_id=result.brand_id,
        brand_desc=result.brand_desc,
        dimensions=AbmDimensions(**result.dimensions),
        images=result.images,
        prices_final_pesos=result.prices_final_pesos,
        cotizacion_dolar_by_list=result.cotizacion_dolar_by_list,
        tax_percentage=result.tax_percentage,
        stock=result.stock,
        raw=result.raw,
        meta=AbmRefreshMeta(**result.meta),
    )
