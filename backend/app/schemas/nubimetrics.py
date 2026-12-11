"""Answers of `/api/nubimetrics` (handoffs/nubimetrics-plan.md). Market figures are Nubimetrics' estimates."""

from __future__ import annotations

from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, Field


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


class ProductoNuestro(BaseModel):
    """Our product that is this market model: same EAN or same model as its ficha (never by title)."""

    item_id: int
    codigo: Optional[str]
    descripcion: Optional[str]


class ModeloMercado(BaseModel):
    """The listings of one model, added up; `nuestro` when we sell it, None when we do not."""

    modelo: Optional[str]
    publicaciones: int
    vendedores: int
    unidades: int
    unidades_por_dia: Optional[float]
    precio_min: Optional[float]
    precio_max: Optional[float]
    precio_mediana: Optional[float]
    gtins: List[str]
    nuestro: Optional[ProductoNuestro] = None


class MercadoResponse(BaseModel):
    desde: Optional[date]
    hasta: Optional[date]
    dias: Optional[int]
    total_publicaciones: int
    publicaciones: List[PublicacionMercado]
    modelos: List[ModeloMercado]
    obtenido_en: datetime
    aproximado: bool


class UsoDia(BaseModel):
    fecha: date
    llamadas: int
    fallidas: int


class EstadoNubimetrics(BaseModel):
    """The integration as an admin sees it."""

    activo: bool
    motivo_apagado: Optional[str]
    configurado: bool  # the key is set on the server
    llamadas_por_dia: int
    llamadas_por_hora: int
    consultas_por_usuario_hora: int  # new searches (not cached) each user may make an hour
    limite_aprendido: Optional[str]  # "N/hour" or "N/minute", as Nubimetrics stated it when it refused
    usadas_hoy: int
    usadas_esta_hora: int
    uso: List[UsoDia]  # today first, 7 days


class EstadoNubimetricsUpdate(BaseModel):
    activo: bool
    llamadas_por_dia: int = Field(..., ge=1, le=10000)
    llamadas_por_hora: int = Field(..., ge=1, le=1000)
    consultas_por_usuario_hora: Optional[int] = Field(None, ge=1, le=1000)  # left out: unchanged


# --- Categories (PR5, owner L3 (c)): every figure is Nubimetrics' estimate; growths are fractions (0.12 = +12 %). ---


class ConsultaCategoria(BaseModel):
    """What every category answer carries."""

    consultado_at: datetime  # when Nubimetrics was asked
    desde_cache: bool
    aproximado: bool = True


class CategoriaMercado(BaseModel):
    id: str  # the category path the ranking takes, e.g. MLA1648-MLA1700-MLA430901
    nombre: str  # the leaf, e.g. Routers
    ruta: str  # the branch, e.g. Computación > Conectividad y Redes > Routers
    vendedores: Optional[int]
    unidades: Optional[int]  # monthly average over the last 12 closed months
    ticket_promedio: Optional[float]
    crecimiento_interanual: Optional[float]  # units, last closed month vs a year before
    crecimiento_anio: Optional[float]  # units, January to the last closed month vs the same months a year before


class CategoriasResponse(ConsultaCategoria):
    categorias: List[CategoriaMercado]


class FilaRanking(BaseModel):
    posicion: int
    nombre: str
    unidades: Optional[int]
    facturacion: Optional[float]
    es_catalogo: bool
    full: bool
    tendencia: Optional[str]  # the position's trend: sube | baja | igual
    crecimiento_unidades: Optional[float]  # vs the previous month
    crecimiento_facturacion: Optional[float]
    vendedores: Optional[int]
    publicaciones: Optional[int]
    porcentaje_catalogo: Optional[float]
    participacion: Optional[float]


class RankingResponse(ConsultaCategoria):
    mes: str  # YYYY-MM the ranking holds (the previous one when the asked month had no data yet)
    mes_pedido: str
    tema: str
    tipo: str
    moneda: Optional[str]
    total: int
    sin_datos: Optional[str]
    filas: List[FilaRanking]
