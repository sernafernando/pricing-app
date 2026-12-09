"""Answers of `/api/nubimetrics` (handoffs/nubimetrics-plan.md). Market figures are Nubimetrics' estimates."""

from __future__ import annotations

from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel


class PublicacionMercado(BaseModel):
    """One market listing; units over the window (`unidades`) and since it was published (`unidades_acumuladas`)."""

    titulo: str
    unidades: Optional[int]
    unidades_por_dia: Optional[float]
    unidades_acumuladas: Optional[int]
    precio: Optional[float]
    vendedor: Optional[str]  # Nubimetrics' alias, not the seller's nickname
    catalogo: bool
    full: bool
    envio_gratis: bool
    marca: Optional[str]
    modelo: Optional[str]
    sku: Optional[str]
    gtin: Optional[str]
    categoria: Optional[str]
    categoria_path: Optional[str]
    creada: Optional[str]


class ModeloMercado(BaseModel):
    """The listings of one model, added up."""

    modelo: Optional[str]
    publicaciones: int
    vendedores: int
    unidades: int
    unidades_por_dia: Optional[float]
    precio_min: Optional[float]
    precio_max: Optional[float]
    precio_mediana: Optional[float]
    gtins: List[str]


class MercadoResponse(BaseModel):
    desde: Optional[date]
    hasta: Optional[date]
    dias: Optional[int]
    total_publicaciones: int
    publicaciones: List[PublicacionMercado]
    modelos: List[ModeloMercado]
    obtenido_en: datetime
    aproximado: bool
