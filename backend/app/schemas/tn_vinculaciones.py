"""Schemas of the "Vinculaciones TN" API (tn-vinculaciones T2)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

EstadoVinculo = Literal["ok", "duda", "falla_gbp", "sin_vincular", "no_vincular"]


class ItemRef(BaseModel):
    item_id: int
    codigo: str | None = None
    descripcion: str | None = None


class ResumenOut(BaseModel):
    por_estado: dict[str, int]
    en_piloto: int
    gbp_leido_el: datetime | None = None


class EnvioError(BaseModel):
    """The TN push of this variant's item was given up after its capped retries."""

    intentos: int
    error: str | None = None


class VinculoOut(BaseModel):
    """One TN variant: TN's data from our mirror, the chosen item and every source's item."""

    tn_variant_id: int
    tn_product_id: int
    producto_nombre: str | None = None
    variant_sku: str | None = None
    published: bool | None = None
    activo: bool | None = None
    precio_tn: Decimal | None = None
    precio_promocional_tn: Decimal | None = None
    item: ItemRef | None = None
    origen: str
    estado: str
    motivo_estado: str | None = None
    gbp_item: ItemRef | None = None
    sku_item: ItemRef | None = None
    candidatos_ean: list[ItemRef] = Field(default_factory=list)
    en_piloto: bool
    envio_error: EnvioError | None = None
    gbp_last_price: Decimal | None = None
    gbp_last_promo: Decimal | None = None
    gbp_last_stock: Decimal | None = None
    gbp_last_update: datetime | None = None
    motivo: str | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None


class VinculosPagina(BaseModel):
    filas: list[VinculoOut]
    total: int
    page: int
    page_size: int


class HistorialOut(BaseModel):
    id: int
    fecha: datetime
    tipo_accion: str
    usuario: str | None = None
    item_id: int | None = None
    valores_anteriores: dict[str, Any] | None = None
    valores_nuevos: dict[str, Any] | None = None
    comentario: str | None = None


class MotivoIn(BaseModel):
    motivo: str | None = Field(default=None, max_length=500)


class CambiarIn(MotivoIn):
    item_id: int


class ReleerOut(BaseModel):
    por_estado: dict[str, int]
    relaciones: int


class TnEnVivoOut(BaseModel):
    """TN's live values of a variant. TN's `null` stock is "infinite": `stock` None with `stock_ilimitado`."""

    tn_variant_id: int
    precio: Decimal | None = None
    precio_promocional: Decimal | None = None
    stock: int | None = None
    stock_ilimitado: bool


class PilotoIn(BaseModel):
    tn_variant_ids: list[int] = Field(min_length=1, max_length=200)
    incluir: bool
    motivo: str | None = Field(default=None, max_length=500)


class Rechazada(BaseModel):
    tn_variant_id: int
    motivo: str


class PilotoOut(BaseModel):
    actualizadas: list[int]
    rechazadas: list[Rechazada]


class EmpujarIn(BaseModel):
    motivo: str = Field(max_length=500)


class EmpujarVariosIn(BaseModel):
    """The bulk "Empujar ahora": the ticked variants (1 to 200) or `todos` (every pilot row), one reason for all."""

    tn_variant_ids: list[int] | None = Field(default=None, min_length=1, max_length=200)
    todos: bool = False
    motivo: str = Field(max_length=500)

    @model_validator(mode="after")
    def _filas_o_todos(self) -> "EmpujarVariosIn":
        if (self.tn_variant_ids is not None) == self.todos:
            raise ValueError("Elegí las variantes o todas las del piloto.")
        return self


class EmpujarVariosOut(BaseModel):
    enviadas: list[int]
    fallidas: list[Rechazada]


class CampoEmpujado(BaseModel):
    """One field sent to TN: `ok` None when TN's outcome is unknown (5xx, timeout)."""

    tn_variant_id: int
    campo: str
    valor_tn: str | None = None
    valor_nuevo: str
    ok: bool | None = None
    status_code: int | None = None
    detalle: str | None = None
