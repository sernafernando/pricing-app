"""
Pydantic v2 schemas for OC (purchase order) linking and ingreso confirmation.

Slice 1: VincularOCRequest, OCCandidataResponse, OrdenCompraDetalleResponse.
Slice 2 schemas will be added here when OC-S2.3 is implemented.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


# ──────────────────────────────────────────────────────────────────────────
# Slice 1 — OC link + read-only breakdown
# ──────────────────────────────────────────────────────────────────────────


class VincularOCRequest(BaseModel):
    """Request body for POST /pedidos/{id}/vincular-oc.

    All three fields are required. A partial set (e.g. only two of three)
    is semantically invalid — the validator enforces the invariant.
    """

    oc_comp_id: int | None = None
    oc_bra_id: int | None = None
    oc_poh_id: int | None = None

    @model_validator(mode="after")
    def _all_fields_present(self) -> "VincularOCRequest":
        if self.oc_comp_id is None or self.oc_bra_id is None or self.oc_poh_id is None:
            raise ValueError("oc_comp_id, oc_bra_id, and oc_poh_id must all be provided")
        return self


class OCCandidataResponse(BaseModel):
    """One OC candidate returned by GET /pedidos/{id}/oc-candidatas."""

    oc_comp_id: int
    oc_bra_id: int
    oc_poh_id: int
    poh_cd: str | None = None  # ISO datetime string from the ERP
    poh_total: Decimal | None = None
    qty_total: Decimal | None = None
    lineas_pendientes: int | None = None

    model_config = ConfigDict(from_attributes=True)


class OrdenCompraLineaResponse(BaseModel):
    """One detail line for the OC breakdown (one row per pod_id)."""

    pod_id: int
    item_id: int | None = None
    item_nombre: str | None = None  # productos_erp.descripcion
    item_code: str | None = None  # productos_erp.codigo (operator-facing "EAN"/código)
    stor_id: int | None = None
    deposito_nombre: str | None = None
    pod_qty: Decimal | None = None
    pod_confirmedqty: Decimal | None = None
    saldo_pendiente: Decimal | None = None
    pod_price: Decimal | None = None
    # GBP administrative receipt flag (distinct from pricing-app ingresos).
    pod_isprocessed: bool | None = None
    # Units received above a quantity GBP later lowered (pedido_compra_sobrantes); 0 when none.
    sobrante: Decimal = Decimal("0")
    sobrante_id: int | None = None
    oc_comp_id: int | None = None
    oc_bra_id: int | None = None
    oc_poh_id: int | None = None

    model_config = ConfigDict(from_attributes=True)


class SobranteUpdateRequest(BaseModel):
    """PATCH /pedidos/{id}/sobrantes/{sobrante_id}: the new sobrante (whole units, > 0; delete it to clear)."""

    cantidad: Decimal

    @field_validator("cantidad")
    @classmethod
    def _positiva_y_entera(cls, v: Decimal) -> Decimal:
        if v <= 0 or v != v.to_integral_value():
            raise ValueError("El sobrante es una cantidad entera mayor a 0 (para quitarlo, borralo).")
        return v


class SobranteResponse(BaseModel):
    """One sobrante of an OC line."""

    id: int
    oc_comp_id: int
    oc_bra_id: int
    oc_poh_id: int
    pod_id: int
    item_id: int | None = None
    cantidad: Decimal

    model_config = ConfigDict(from_attributes=True)


class OrdenCompraDetalleResponse(BaseModel):
    """Response for GET /pedidos/{id}/orden-compra/detalle.

    Top-level oc_* is the first linked triple (header cache / first relation row).
    `lines` includes every linked OC; each line carries its own oc_* for grouping.
    """

    oc_comp_id: int
    oc_bra_id: int
    oc_poh_id: int
    lines: List[OrdenCompraLineaResponse]

    model_config = ConfigDict(from_attributes=True)


class SyncOcRequest(BaseModel):
    """Optional triple for POST /pedidos/{id}/ocs/sync. Omit all → sync every linked OC."""

    oc_comp_id: int | None = None
    oc_bra_id: int | None = None
    oc_poh_id: int | None = None


class SyncOcCambio(BaseModel):
    """One line change of an "Actualizar OC" run: agregada, quitada, quitada_con_recepcion (deleted in GBP with
    receipts: kept at 0), cantidad_subida, cantidad_bajada, sobrante (the line's excess received units) or actualizada
    (other fields), with the changed fields before and after."""

    accion: str
    pod_id: int
    item_id: Optional[int] = None
    antes: dict[str, Any] = {}
    despues: dict[str, Any] = {}


class SyncOcTripleResult(BaseModel):
    oc_comp_id: int
    oc_bra_id: int
    oc_poh_id: int
    header: dict[str, int]
    detail: dict[str, int]
    detail_lines: int
    # pod_ids pruned from the mirror; the second list flags those that already
    # had local arribos/ingresos (orphaned by value).
    deleted_pod_ids: List[int] = []
    deleted_pod_ids_with_local_activity: List[int] = []
    # True when GBP gave no detail line with a pod_id, so stale lines were kept.
    prune_skipped: bool = False
    cambios: List[SyncOcCambio] = []


class SyncOcResponse(BaseModel):
    synced: List[SyncOcTripleResult]
