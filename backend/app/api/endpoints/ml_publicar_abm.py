"""ML-Publicar integration: ABM refresh (GBP) + padrón mirror (`tb_item`)."""

from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_async_db
from app.core.exceptions import ErrorCode, api_error
from app.core.rate_limit import limiter
from app.models.usuario import Usuario
from app.services.ml_publicar_abm_refresh import (
    AbmNotFoundError,
    GbpUpstreamError,
    refresh_abm_from_gbp,
)
from app.services.ml_publicar_padron import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    list_padron_page,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integraciones/ml-publicar", tags=["ML-Publicar integrations"])

# Gate for the Coolify service user (JWT via POST /api/auth/login). Seeded for ADMIN; assign via override.
PERMISO_ABM_REFRESH = "integrations.ml_publicar_abm_refresh"
# Same permiso gates padrón mirror reads (no SOAP); one Coolify grant covers both.
PERMISO_PADRON = PERMISO_ABM_REFRESH

# Protect GBP: ~10–12 SOAP calls per request; Publicar retries must not stampede.
ABM_REFRESH_RATE_LIMIT = "30/minute"
# Mirror-only reads; higher than ABM refresh (no GBP).
PADRON_RATE_LIMIT = "60/minute"


class AbmRefreshRequest(BaseModel):
    item_code: Optional[str] = Field(
        None,
        max_length=64,
        description="ABM / item_code (secondary; used to resolve item_id from mirror)",
    )
    item_id: Optional[int] = Field(
        None,
        gt=0,
        description="GBP item_id (main key; prefer this when Publicar has gbp_item_id)",
    )
    include_stock: bool = False
    include_tax: bool = False

    model_config = ConfigDict(extra="forbid")

    @field_validator("item_code")
    @classmethod
    def item_code_printable(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        if any(ord(ch) < 32 for ch in stripped):
            raise ValueError("item_code contains control characters")
        return stripped

    @model_validator(mode="after")
    def require_key(self) -> AbmRefreshRequest:
        if self.item_id is None and not self.item_code:
            raise ValueError("item_code or item_id is required")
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
    soft_errors: list[str] = Field(default_factory=list)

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
    usd_rate_by_list: dict[str, Optional[float]]
    tax_percentage: Optional[float] = None
    stock: Optional[int] = None
    raw: dict[str, Any]
    meta: AbmRefreshMeta

    model_config = ConfigDict(extra="forbid")


@router.post("/abm/refresh", response_model=AbmRefreshResponse)
@limiter.limit(ABM_REFRESH_RATE_LIMIT)
async def refresh_abm(
    request: Request,
    body: AbmRefreshRequest,
    db: Session = Depends(get_async_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_ABM_REFRESH)),
) -> AbmRefreshResponse:
    """Pull one ABM from GBP (scriptItem + Final_Pesos for web+PVP lists) for ML-Publicar.

    Does not write PVP rows into `precios_ml` (UI override). Upserts `tb_item` only.
    """
    _ = current_user
    _ = request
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
        logger.warning("ABM refresh GBP upstream failure: %s", exc)
        if exc.timeout:
            raise api_error(504, "GBP_UPSTREAM_TIMEOUT", "GBP upstream timeout") from exc
        raise api_error(502, "GBP_UPSTREAM_ERROR", "GBP upstream error") from exc

    meta = dict(result.meta)
    meta.setdefault("soft_errors", [])

    return AbmRefreshResponse(
        item_id=result.item_id,
        item_code=result.item_code,
        item_desc=result.item_desc,
        brand_id=result.brand_id,
        brand_desc=result.brand_desc,
        dimensions=AbmDimensions(**result.dimensions),
        images=result.images,
        prices_final_pesos=result.prices_final_pesos,
        usd_rate_by_list=result.usd_rate_by_list,
        tax_percentage=result.tax_percentage,
        stock=result.stock,
        raw=result.raw,
        meta=AbmRefreshMeta(**meta),
    )


class PadronItemResponse(BaseModel):
    item_id: int
    item_code: str
    item_desc: Optional[str] = None
    item_disabled: bool
    item_not4sale: bool
    stock: Optional[float] = None
    item_LastUpdate: Optional[str] = None
    item_lastUpdate_byProcess: Optional[str] = None
    updated_at: Optional[str] = Field(
        None,
        description="Watermark: coalesce(item_lastUpdate_byProcess, item_LastUpdate)",
    )
    raw: dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(extra="forbid")


class PadronPageResponse(BaseModel):
    items: list[PadronItemResponse]
    page: int
    page_size: int
    total: int
    has_more: bool

    model_config = ConfigDict(extra="forbid")


@router.get("/padron", response_model=PadronPageResponse)
@limiter.limit(PADRON_RATE_LIMIT)
async def get_padron(
    request: Request,
    updated_since: Optional[datetime] = Query(
        None,
        description="ISO datetime; return rows with watermark strictly after this value",
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_async_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_PADRON)),
) -> PadronPageResponse:
    """Paginated `tb_item` mirror for ML-Publicar padrón sync.

    Does **not** call SOAP `Item_funGetXMLData`. Flags/stock come from `raw` when
    present; there is no `tb_item_storage` join (Publicar may keep stock null here).
    """
    _ = current_user
    _ = request
    try:
        result = list_padron_page(
            db,
            updated_since=updated_since,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise api_error(422, ErrorCode.VALIDATION_ERROR, str(exc)) from exc

    return PadronPageResponse(
        items=[PadronItemResponse(**asdict(item)) for item in result.items],
        page=result.page,
        page_size=result.page_size,
        total=result.total,
        has_more=result.has_more,
    )
