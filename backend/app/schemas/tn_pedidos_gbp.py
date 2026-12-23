"""Contracts of the "Envío a GBP" API (`app/api/endpoints/tn_pedidos_gbp.py`, tn-pedidos-gbp). TN order ids and
numbers, GBP ids and user names only: never buyer data."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.services.tn_pedidos_gbp.config import MAX_ONLY_ORDERS


class ConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    only_orders: list[int] = Field(default_factory=list, max_length=MAX_ONLY_ORDERS)
    send_from: Optional[datetime] = None


class ConfigOut(BaseModel):
    enabled: bool
    only_orders: list[int]
    send_from: Optional[datetime]
    updated_at: Optional[datetime]
    updated_by: Optional[str]


class EnvioCounts(BaseModel):
    sending: int
    created: int
    uncertain: int
    failed: int
    gbp_exists: int


class EnvioFila(BaseModel):
    tn_order_id: int
    number: Optional[int]
    state: str
    soh_id: Optional[int]
    ssos_id: Optional[int]
    annotation_done: bool
    attempts: int
    claimed_at: Optional[datetime]
    sent_at: Optional[datetime]
    next_attempt_at: Optional[datetime]
    error: Optional[str]


class EstadoOut(BaseModel):
    config: ConfigOut
    puede_cambiar: bool
    canal_configurado: bool
    counts: EnvioCounts
    filas: list[EnvioFila]


class CambioOut(BaseModel):
    id: int
    usuario: Optional[str]
    cambiado_at: Optional[datetime]
    antes: dict[str, Any]
    despues: dict[str, Any]


class PeriodoBacklog(BaseModel):
    nombre: str
    desde: datetime
    hasta: Optional[datetime]
    total: int
    por_estado: dict[str, int]


class CampoOut(BaseModel):
    campo: str
    iguales: int
    explicadas: int
    sin_explicar: int


class SinExplicarOut(BaseModel):
    tn_order_id: int
    number: Optional[int]
    tn_created_at: Optional[datetime]
    campos: list[str]


class ComparacionOut(BaseModel):
    desde: datetime
    total: int
    por_estado: dict[str, int]
    periodos: list[PeriodoBacklog]
    campos: list[CampoOut]
    sin_explicar: list[SinExplicarOut]
