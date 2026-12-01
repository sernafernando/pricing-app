"""Costo SI override of a product from the ABM de productos (owner L69-L74): `/productos/{item_id}/costo-si-override`.

Reading needs `productos.ver`, like the rest of the ABM; loading or removing one needs `costo_si.override` (ADMIN by
default). Nothing is written to GBP: only `costo_si_overrides` (`app.services.costo_si.overrides`).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.costo_si_override import OverrideAnular, OverrideCrear, OverrideFila, OverridesProducto
from app.services.costo_si import overrides
from app.services.permisos_service import PermisosService

PERMISO_VER = "productos.ver"
PERMISO_OVERRIDE = "costo_si.override"

router = APIRouter(prefix="/productos", tags=["Costo SI override"])


def get_costo_si_override_db(db: Session = Depends(get_db)) -> Session:
    """The session the product data is read and written through: the request's own. A separate dependency only so a
    test can point it at a Postgres schema."""
    return db


def _no_encontrado(mensaje: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, mensaje)


@router.get("/{item_id}/costo-si-override", response_model=OverridesProducto)
def leer(
    item_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_VER)),
    auth_db: Session = Depends(get_db),
    db: Session = Depends(get_costo_si_override_db),
) -> dict:
    """The product's overrides (newest first), the one in force, its costo SI start and current value, and the sell
    in / sell out options that can be excluded."""
    puede = PermisosService(auth_db).tiene_permiso(user, PERMISO_OVERRIDE)
    try:
        return overrides.leer(db, item_id, puede)
    except overrides.ProductoNoEncontrado:
        raise _no_encontrado("Producto no encontrado")


@router.post("/{item_id}/costo-si-override", response_model=OverrideFila, status_code=status.HTTP_201_CREATED)
def crear(
    body: OverrideCrear,
    item_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_OVERRIDE)),
    db: Session = Depends(get_costo_si_override_db),
) -> dict:
    """Load an override. 422 with the reason when it cannot be loaded; the recompute runs in the background."""
    try:
        fila = overrides.crear(db, item_id, body.model_dump(), user.id)
    except overrides.ProductoNoEncontrado:
        raise _no_encontrado("Producto no encontrado")
    except overrides.OverrideInvalido as e:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    db.commit()
    return fila


@router.post("/{item_id}/costo-si-override/{override_id}/anular", response_model=OverrideFila)
def anular(
    body: OverrideAnular,
    item_id: int = Path(..., ge=1),
    override_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_OVERRIDE)),
    db: Session = Depends(get_costo_si_override_db),
) -> dict:
    """Remove an override (soft): as if it never existed. 404 for another product's, 409 when already removed."""
    try:
        fila = overrides.anular(db, item_id, override_id, body.motivo, user.id)
    except overrides.OverrideNoEncontrado:
        raise _no_encontrado("Costo SI cargado no encontrado")
    except overrides.OverrideYaAnulado:
        raise HTTPException(status.HTTP_409_CONFLICT, "El costo SI cargado ya estaba quitado")
    except overrides.OverrideInvalido as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    db.commit()
    return fila
