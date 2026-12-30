"""The `costos_tp` query param ("Costos TP" of Publicaciones ML), shared by the screen's reads and its promos'."""

from __future__ import annotations

from typing import Optional

from fastapi import Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.usuario import Usuario
from app.services.ml_publications.view.costo_tp import CostosTp, costos_tp_activos
from app.services.permisos_service import PermisosService
from app.services.tiendas_oficiales import StoreClaveNotConfigured

PERMISO_GANANCIA = "ml_metricas.ver_ganancia"


def costos_tp_ask(
    costos_tp: Optional[bool] = Query(
        None,
        description='"Costos TP": the TP store\'s publications over their Costo TP, the rest over costo SI (ver_ganancia)',
    ),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Optional[CostosTp]:
    """The tick of a request, None when off. 403 without `ml_metricas.ver_ganancia`, 503 with no TP store configured
    (every markup would silently stay over the costo SI). Declared last in a route: its own permission goes first."""
    if not costos_tp:
        return None
    if not PermisosService(db).tiene_permiso(user, PERMISO_GANANCIA):
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            ErrorCode.INSUFFICIENT_PERMISSIONS,
            f"Se requiere el permiso {PERMISO_GANANCIA} para ver los costos TP",
        )
    try:
        return costos_tp_activos(db)
    except StoreClaveNotConfigured as exc:
        raise api_error(
            status.HTTP_503_SERVICE_UNAVAILABLE, ErrorCode.MISSING_CONFIGURATION, "No hay una tienda TP configurada"
        ) from exc
