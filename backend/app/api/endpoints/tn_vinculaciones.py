"""The "Vinculaciones TN" window's API (tn-vinculaciones T2: S3, S4, S5, S6).

Reads need `tn.vinculaciones.ver`; corrections and "Releer GBP" need `tn.vinculaciones.corregir`. Every correction
is audited (entity `tn_vinculo`) and resets the variant's baseline in the same transaction. Nothing here writes to
Tienda Nube, `tienda_nube_productos.item_id` or `producto_tn_vinculos` (L3, L4).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_async_db, get_db, release_connection
from app.models.tn_vinculaciones import ESTADOS
from app.models.usuario import Usuario
from app.schemas.tn_vinculaciones import (
    CambiarIn,
    EstadoVinculo,
    HistorialOut,
    ItemRef,
    MotivoIn,
    ReleerOut,
    ResumenOut,
    VinculoOut,
    VinculosPagina,
)
from app.services.tn_vinculaciones import consultas, correcciones, gbp
from app.services.tn_vinculaciones.importar import importar_desde_gbp

logger = logging.getLogger(__name__)

VER = "tn.vinculaciones.ver"
CORREGIR = "tn.vinculaciones.corregir"
MAX_PAGE_SIZE = 200
ERROR_GBP = "No se pudo leer GBP. Probá de nuevo en un rato."

router = APIRouter(prefix="/tn-vinculaciones", tags=["tn-vinculaciones"])


def _corregir(db: Session, accion, *args) -> list[dict]:
    """Run one correction and commit it; return its rows as the window shows them (read before the commit, so no
    reload per row). A refused correction changed nothing: the session's close discards it."""
    try:
        resultado = accion(db, *args)
    except correcciones.CorreccionError as error:
        raise HTTPException(status_code=error.status, detail=error.mensaje) from error
    salida = consultas.describir(db, resultado if isinstance(resultado, list) else [resultado])
    db.commit()
    return salida


@router.get("/resumen", response_model=ResumenOut)
def resumen(_user: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)) -> dict:
    """Rows per tab (state), rows in the pilot and when GBP was last read."""
    return consultas.resumen(db)


@router.get("/items", response_model=list[ItemRef])
def buscar_items(
    q: str | None = Query(None, max_length=100),
    _user: Usuario = Depends(require_permiso(VER)),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Up to 20 ERP items by code or description, for "Cambiar a…" and "Vincular a…". Empty without `q`."""
    return consultas.buscar_items(db, q)


@router.get("", response_model=VinculosPagina)
def listar(
    estado: EstadoVinculo,
    q: str | None = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    _user: Usuario = Depends(require_permiso(VER)),
    db: Session = Depends(get_db),
) -> dict:
    """One tab's rows, by TN product then variant. `q` matches the TN product name, SKU, item code or variant id."""
    filas, total = consultas.listar(db, estado, q, page, page_size)
    return {"filas": filas, "total": total, "page": page, "page_size": page_size}


@router.get("/{tn_variant_id}/historial", response_model=list[HistorialOut])
def historial(
    tn_variant_id: int, _user: Usuario = Depends(require_permiso(VER)), db: Session = Depends(get_db)
) -> list[dict]:
    """The variant's corrections from the audit, newest first."""
    return consultas.historial(db, tn_variant_id)


@router.post("/releer-gbp", response_model=ReleerOut)
async def releer_gbp(user: Usuario = Depends(require_permiso(CORREGIR)), db: Session = Depends(get_async_db)) -> dict:
    """Read GBP's full list of TN links now and import it (the hourly job's work). 502 when GBP fails or is empty."""
    release_connection(db)  # never hold a transaction open while GBP answers
    try:
        relaciones = await gbp.leer_relaciones_gbp()
        resumen_import = importar_desde_gbp(db, relaciones)
    except (gbp.ErrorLecturaGbp, ValueError) as error:
        logger.warning("tn-vinculaciones: releer GBP by user %s failed: %s", user.id, type(error).__name__)
        raise HTTPException(status_code=502, detail=ERROR_GBP) from error
    db.commit()
    por_estado = {estado: resumen_import.por_estado.get(estado, 0) for estado in ESTADOS}
    return {"por_estado": por_estado, "relaciones": resumen_import.relaciones}


@router.post("/productos/{tn_product_id}/vincular", response_model=list[VinculoOut])
def vincular_producto(
    tn_product_id: int,
    datos: CambiarIn,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Link every active variant of the TN product to one item ("Vincular todas las variantes al mismo ítem")."""
    return _corregir(db, correcciones.vincular_producto, tn_product_id, datos.item_id, datos.motivo, user.id)


@router.post("/{tn_variant_id}/confirmar-gbp", response_model=VinculoOut)
def confirmar_gbp(
    tn_variant_id: int,
    datos: MotivoIn | None = None,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> dict:
    """Keep GBP's item as a manual link. The reason is optional. 409 when GBP does not link the variant."""
    motivo = datos.motivo if datos else None
    return _corregir(db, correcciones.confirmar_gbp, tn_variant_id, motivo, user.id)[0]


@router.post("/{tn_variant_id}/cambiar", response_model=VinculoOut)
def cambiar(
    tn_variant_id: int,
    datos: CambiarIn,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> dict:
    """Link the variant to another item ("Cambiar a…", "Vincular a…"). 404 for an unknown item."""
    return _corregir(db, correcciones.cambiar, tn_variant_id, datos.item_id, datos.motivo, user.id)[0]


@router.post("/{tn_variant_id}/no-vincular", response_model=VinculoOut)
def no_vincular(
    tn_variant_id: int,
    datos: MotivoIn,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> dict:
    """Mark the variant "do not link": no item, out of the pilot, never pushed."""
    return _corregir(db, correcciones.no_vincular, tn_variant_id, datos.motivo, user.id)[0]


@router.post("/{tn_variant_id}/marcar-duda", response_model=VinculoOut)
def marcar_duda(
    tn_variant_id: int,
    datos: MotivoIn,
    user: Usuario = Depends(require_permiso(CORREGIR)),
    db: Session = Depends(get_db),
) -> dict:
    """Send an OK row back to Dudas until a correction. 409 when the row is not OK."""
    return _corregir(db, correcciones.marcar_duda, tn_variant_id, datos.motivo, user.id)[0]
