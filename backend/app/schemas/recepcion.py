"""
Pydantic v2 schemas for the reception flow (recepcion de mercaderia por deposito).

Slice A — all request/response models for:
  - GET  /pedidos/{id}/recepcion/saldos
  - POST /pedidos/{id}/recepcion/ingresos
  - POST /pedidos/{id}/recepcion/confirmar-pedido
  - GET  /pedidos/{id}/recepcion/eventos
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# ──────────────────────────────────────────────────────────────────────────
# GET /recepcion/saldos
# ──────────────────────────────────────────────────────────────────────────


class SaldoLineaResponse(BaseModel):
    """Balance for one OC line (one pod_id)."""

    pod_id: int
    item_id: int | None = None
    item_code: str | None = None
    item_nombre: str | None = None
    stor_id: int | None = None
    deposito_nombre: str | None = None
    pod_qty: Decimal
    cantidad_recibida_total: Decimal
    saldo_pendiente: Decimal
    # Units received above a quantity GBP later lowered (read-only for Depósito).
    sobrante: Decimal = Decimal("0")
    oc_comp_id: int | None = None
    oc_bra_id: int | None = None
    oc_poh_id: int | None = None
    # Its units with serial, all of them in stock; None: the product needs none, or its serials aren't loaded here.
    serials: int | None = None

    model_config = ConfigDict(from_attributes=True)


class SerialsSummary(BaseModel):
    """The serials of a purchase (`services/serial_loading`)."""

    # Its serials are loaded here: the reception asks for them.
    on: bool
    loaded: int
    products: int


class SaldosResponse(BaseModel):
    """Response for GET /pedidos/{id}/recepcion/saldos."""

    pedido_id: int
    tiene_oc: bool
    estado: str
    requiere_envio: bool
    lineas: list[SaldoLineaResponse]
    # None: it is off and the purchase has none.
    serials: SerialsSummary | None = None

    model_config = ConfigDict(from_attributes=True)


# ──────────────────────────────────────────────────────────────────────────
# POST /recepcion/ingresos
# ──────────────────────────────────────────────────────────────────────────


class IngresoLinea(BaseModel):
    """One line in a receipt batch request."""

    pod_id: int
    cantidad_recibida: Decimal

    model_config = ConfigDict(from_attributes=True)

    @field_validator("cantidad_recibida")
    @classmethod
    def _cantidad_entera(cls, v: Decimal) -> Decimal:
        """Las unidades no tienen decimales (no existen '1.3 memorias')."""
        if v != v.to_integral_value():
            raise ValueError("cantidad_recibida debe ser un número entero (sin decimales).")
        return v


class RegistrarIngresosRequest(BaseModel):
    """Request body for POST /pedidos/{id}/recepcion/ingresos."""

    lineas: list[IngresoLinea]
    observaciones: str | None = None
    faltantes_texto: str | None = None
    responsable_id: int | None = None
    # "Guardar y seguir después": what was counted stays, and nothing is said to be missing.
    keep_open: bool = False

    model_config = ConfigDict(from_attributes=True)


class IngresoCreadoResponse(BaseModel):
    """Summary of one created PedidoCompraIngreso row."""

    id: int
    pod_id: int
    cantidad_recibida: Decimal

    model_config = ConfigDict(from_attributes=True)


class SaldoPostIngreso(BaseModel):
    """Per-line balance after a receipt batch."""

    pod_id: int
    saldo_pendiente: Decimal

    model_config = ConfigDict(from_attributes=True)


class RegistrarIngresosResponse(BaseModel):
    """Response for POST /pedidos/{id}/recepcion/ingresos (HTTP 201)."""

    pedido_id: int
    estado_nuevo: str
    ingresos_creados: list[IngresoCreadoResponse]
    saldos: list[SaldoPostIngreso]

    model_config = ConfigDict(from_attributes=True)


# ──────────────────────────────────────────────────────────────────────────
# POST /recepcion/confirmar-pedido
# ──────────────────────────────────────────────────────────────────────────


class ConfirmarPedidoRequest(BaseModel):
    """Request body for POST /pedidos/{id}/recepcion/confirmar-pedido.

    Observation text is optional. When completo=False (marking faltantes),
    `faltantes_texto` is required (D-SINOC / compras-pipeline-alerts).
    """

    completo: bool
    observaciones: str | None = None
    faltantes_texto: str | None = None
    responsable_id: int | None = None

    @model_validator(mode="after")
    def _faltantes_texto_requerido_si_incompleto(self) -> "ConfirmarPedidoRequest":
        if not self.completo and (self.faltantes_texto is None or self.faltantes_texto.strip() == ""):
            raise ValueError("faltantes_texto is required when completo=False")
        return self

    model_config = ConfigDict(from_attributes=True)


class ConfirmarPedidoResponse(BaseModel):
    """Response for POST /pedidos/{id}/recepcion/confirmar-pedido (HTTP 200)."""

    pedido_id: int
    estado_nuevo: str

    model_config = ConfigDict(from_attributes=True)


class DeshacerRecibidoResponse(BaseModel):
    """Response for POST /pedidos/{id}/recepcion/deshacer-recibido."""

    pedido_id: int
    estado_nuevo: str

    model_config = ConfigDict(from_attributes=True)


class UndoWithSerialsRequest(BaseModel):
    """How many serials the person was told would come out: if there are others by now, nothing is touched."""

    serials: int = Field(ge=1)


class RevertirControlResponse(BaseModel):
    """Response for POST /pedidos/{id}/recepcion/revertir-control."""

    pedido_id: int
    estado_nuevo: str
    ingresos_eliminados: int
    serials_taken_out: int = 0

    model_config = ConfigDict(from_attributes=True)


class ResolverFaltantesRequest(BaseModel):
    """Required note when marking faltantes as resolved (G31)."""

    texto: str

    model_config = ConfigDict(from_attributes=True)

    @field_validator("texto")
    @classmethod
    def _texto_nonempty(cls, v: str) -> str:
        texto = (v or "").strip()
        if not texto:
            raise ValueError("texto no puede estar vacío.")
        return texto


class ResolverFaltantesResponse(BaseModel):
    """Response for POST /pedidos/{id}/faltantes/resolver."""

    pedido_id: int
    faltantes_resuelto_en: datetime

    model_config = ConfigDict(from_attributes=True)


# ──────────────────────────────────────────────────────────────────────────
# GET /recepcion/eventos
# ──────────────────────────────────────────────────────────────────────────


class EventoRecepcionItem(BaseModel):
    """One event entry from compras_eventos."""

    id: int
    tipo: str
    created_at: datetime
    usuario_nombre: str | None = None
    payload: dict[str, Any] | None = None

    model_config = ConfigDict(from_attributes=True)


class EventosRecepcionResponse(BaseModel):
    """Response for GET /pedidos/{id}/recepcion/eventos."""

    pedido_id: int
    eventos: list[EventoRecepcionItem]

    model_config = ConfigDict(from_attributes=True)


class UsuarioResponsableFaltantesItem(BaseModel):
    """One holder of administracion.gestionar_ordenes_compra for the picker."""

    id: int
    nombre: str

    model_config = ConfigDict(from_attributes=True)


class DespacharRetiroResponse(BaseModel):
    """Compact etiqueta payload for despachar-retiro / generar-etiqueta-envio."""

    id: int
    shipping_id: str | None = None
    tipo_envio: str | None = None
    pedido_compra_id: int | None = None
    proveedor_id: int | None = None
    proveedor_direccion_id: int | None = None
    fecha_envio: str | None = None
    manual_receiver_name: str | None = None
    manual_street_name: str | None = None
    manual_zip_code: str | None = None
    manual_city_name: str | None = None
    manual_phone: str | None = None

    model_config = ConfigDict(from_attributes=True)


# ──────────────────────────────────────────────────────────────────────────
# GET/POST /recepcion/arribo-progreso (pre-control partial arribo/retiro)
# ──────────────────────────────────────────────────────────────────────────


class ArriboProgresoLineaResponse(BaseModel):
    """One OC line with ordered qty vs accumulated arribo/retiro progress."""

    pod_id: int
    item_id: int | None = None
    item_code: str | None = None
    item_nombre: str | None = None
    deposito_nombre: str | None = None
    pod_qty: Decimal
    cantidad_arribada: Decimal
    pendiente_arribo: Decimal
    oc_comp_id: int | None = None
    oc_bra_id: int | None = None
    oc_poh_id: int | None = None

    model_config = ConfigDict(from_attributes=True)


class ArriboProgresoResponse(BaseModel):
    """Response for GET /pedidos/{id}/recepcion/arribo-progreso."""

    pedido_id: int
    estado: str
    requiere_envio: bool
    arribo_en_curso: bool
    lineas: list[ArriboProgresoLineaResponse]

    model_config = ConfigDict(from_attributes=True)


class ArriboProgresoLineaRequest(BaseModel):
    """One line in a partial arribo/retiro batch."""

    pod_id: int
    cantidad: Decimal

    model_config = ConfigDict(from_attributes=True)

    @field_validator("cantidad")
    @classmethod
    def _cantidad_entera_positiva(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("cantidad debe ser mayor a 0.")
        if v != v.to_integral_value():
            raise ValueError("cantidad debe ser un número entero (sin decimales).")
        return v


class RegistrarArriboProgresoRequest(BaseModel):
    """Request body for POST /pedidos/{id}/recepcion/arribo-progreso."""

    lineas: list[ArriboProgresoLineaRequest]
    observaciones: str | None = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _lineas_nonempty(self) -> "RegistrarArriboProgresoRequest":
        if not self.lineas:
            raise ValueError("lineas no puede estar vacío.")
        return self


class ArriboProgresoCreadoResponse(BaseModel):
    """Summary of one created arribo progress row."""

    id: int
    pod_id: int
    cantidad: Decimal

    model_config = ConfigDict(from_attributes=True)


class RegistrarArriboProgresoResponse(BaseModel):
    """Response for POST /pedidos/{id}/recepcion/arribo-progreso."""

    pedido_id: int
    estado_nuevo: str
    cerrado: bool
    arribo_en_curso: bool
    creados: list[ArriboProgresoCreadoResponse]
    lineas: list[ArriboProgresoLineaResponse]

    model_config = ConfigDict(from_attributes=True)
