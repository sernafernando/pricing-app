"""Notebooks and PCs views of Tienda (catalogo-notebooks-pcs L3-L6): `GET /catalogo-equipos`.

One column per spec, rows grouped by the item base with its variants, and the per-component cascading filters with a
count per option. Needs `productos.ver_tienda`, the Tienda page's own permission. Prices and cost figures are not
here: the views ask `GET /productos/tienda?item_ids=` for the products they show. Logic in
`app.services.catalogo_equipos`.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.services import catalogo_equipos as servicio

PERMISO_VER_TIENDA = "productos.ver_tienda"

router = APIRouter(prefix="/catalogo-equipos", tags=["Catálogo de notebooks y PCs"])


def get_catalogo_db(db: Session = Depends(get_db)) -> Session:
    """The session the specs and the ERP mirror are read through: the request's own. A separate dependency only so a
    test can point it at a Postgres store."""
    return db


class Columna(BaseModel):
    nombre: str
    grupo: str
    etiqueta: str
    tipo: str  # numerico | categorico
    unidad: Optional[str]


class Miembro(BaseModel):
    item_id: int
    codigo: Optional[str]
    descripcion: Optional[str]
    marca: Optional[str]
    stock: Optional[int]
    specs: dict[str, Any]  # one value per column; None when empty
    coincide: bool  # matches the search, stock and filters (a group is listed when any member does)


class Grupo(BaseModel):
    base: Miembro
    variantes: list[Miembro]


class Opcion(BaseModel):
    valor: Any
    cantidad: int  # items matching every other selected filter with this value
    seleccionado: bool


class Faceta(BaseModel):
    campo: str
    grupo: str  # the component (Procesador, Mother, ...): its fields cascade in column order
    etiqueta: str
    opciones: list[Opcion]


class CatalogoResponse(BaseModel):
    total: int  # groups matching
    page: int
    page_size: int
    columnas: list[Columna]
    grupos: list[Grupo]
    facetas: list[Faceta]


@router.get(
    "",
    response_model=CatalogoResponse,
    dependencies=[Depends(require_permiso(PERMISO_VER_TIENDA))],
)
def listar(
    tipo: Literal["notebook", "pc"],
    q: Optional[str] = Query(None, max_length=200),
    con_stock: bool = False,
    filtro: list[str] = Query(default_factory=list, description="campo:valor, repeated; one field ORs, fields AND"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_catalogo_db),
) -> CatalogoResponse:
    """The notebooks (or PCs) as item-base groups with their spec columns and the filter facets."""
    try:
        filtros = servicio.parsear_filtros(tipo, filtro)
    except servicio.FiltroNoValido as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    consulta = servicio.Consulta(tipo=tipo, q=(q or "").strip() or None, con_stock=con_stock, filtros=filtros)
    return CatalogoResponse(**servicio.consultar(servicio.cargar(db, tipo), consulta, page, page_size))
