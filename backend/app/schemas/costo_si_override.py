"""Costo SI override of a product (owner L69-L74): the bodies the ABM sends and what it reads back.

The load body is loose on purpose (optional, plain lists): the service checks it and answers 422 with a Spanish
message the ficha shows as is (`app.services.costo_si.overrides`).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, ConfigDict


class OverrideCrear(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fecha_desde: Optional[date] = None
    costo: Optional[Decimal] = None
    se_actualiza: bool = True
    sell_in_alcances_excluidos: List[str] = []
    sell_in_bonos_excluidos: List[int] = []
    sell_in_compras_excluidas: List[int] = []
    sell_out_tipos_excluidos: List[str] = []
    sell_out_campanas_excluidas: List[int] = []
    motivo: Optional[str] = None


class OverrideAnular(BaseModel):
    model_config = ConfigDict(extra="forbid")

    motivo: Optional[str] = None


class UsuarioRef(BaseModel):
    id: int
    nombre: Optional[str]


class Anulado(BaseModel):
    por: Optional[UsuarioRef]
    at: datetime
    motivo: str


class OverrideFila(BaseModel):
    id: int
    fecha_desde: date
    costo: float
    moneda: str
    se_actualiza: bool
    sell_in_alcances_excluidos: List[str]
    sell_in_bonos_excluidos: List[int]
    sell_in_compras_excluidas: List[int]
    sell_out_tipos_excluidos: List[str]
    sell_out_campanas_excluidas: List[int]
    motivo: str
    costo_si_anterior: Optional[float]
    usuario: Optional[UsuarioRef]
    created_at: datetime
    anulado: Optional[Anulado]


class Opcion(BaseModel):
    valor: str
    label: str


class LineaSellIn(BaseModel):
    tipo: str  # 'bono' | 'compra'
    id: int
    label: str
    alcance: str


class CampanaSellOut(BaseModel):
    id: int
    label: str
    tipo: str
    fecha_desde: date
    fecha_hasta: date


class Opciones(BaseModel):
    sell_in_alcances: List[Opcion]
    sell_in_lineas: List[LineaSellIn]
    sell_out_tipos: List[Opcion]
    sell_out_campanas: List[CampanaSellOut]


class OverridesProducto(BaseModel):
    item_id: int
    moneda: Optional[str]
    inicio: Optional[date]
    costo_si_actual: Optional[float]
    puede_editar: bool
    vigente_id: Optional[int]
    overrides: List[OverrideFila]
    opciones: Opciones
