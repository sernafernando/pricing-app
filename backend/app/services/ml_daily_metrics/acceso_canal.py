"""What each Métricas canal needs (vpf-pdf-metricas S5, S6): the board's permissions per canal and per profit view,
shared by the Métricas board (`app.routers.ml_metricas`) and the stock audit's canal gate
(`app.routers.ml_publications_view._fuera_view`, metricas-auditoria S1), so neither router reaches into the other."""

from __future__ import annotations

from typing import FrozenSet, Tuple

from sqlalchemy.orm import Session

from app.models.usuario import Usuario
from app.services.ml_daily_metrics import visibilidad as vis
from app.services.permisos_service import PermisosService

# `app.routers.ventas_fuera_pdf.PERMISO_VER` (a service does not import a router; `test_acceso_canal` keeps them equal).
PERMISO_FUERA = "ventas_fuera.ver_metricas_pdf"
PERMISO_VER = "ml_metricas.ver"
PERMISO_GANANCIA = "ml_metricas.ver_ganancia"
PERMISO_GANANCIA_FUERA = "ventas_fuera.ver_ganancia"
# The old ML dashboard's permissions (vpf-pdf-metricas L26 A): /dashboard-metricas-ml now redirects to this board's
# ML view, so its viewers keep ML metrics; with the dashboard's own "ganancia" too they keep its BASE margin.
PERMISO_VER_DASHBOARD = "ventas_ml.ver_dashboard"
PERMISO_GANANCIA_DASHBOARD = "ventas_ml.ver_ganancia"
# What each canal needs (S5) and what its profit view needs (S6): every requirement must hold; a requirement is a tuple
# of alternatives, each alternative a tuple of codes that must all be held. An unknown canal is the ML board's (it is
# 422 later). The first code of a requirement names it in a 403.
VER_ML = ((PERMISO_VER,), (PERMISO_VER_DASHBOARD,))
VER_FUERA = ((PERMISO_FUERA,),)
GANANCIA_ML = ((PERMISO_GANANCIA,),)
# The old dashboard's profit pair: the base margin of canal=ml only (`ml_metricas._margen_base`), never the profit view.
MARGEN_BASE_DASHBOARD = (PERMISO_VER_DASHBOARD, PERMISO_GANANCIA_DASHBOARD)
# Fuera's figures are three permissions (metricas-vendedor-scope S3): any of them computes the profit figures, and the
# ones of a missing permission are blanked on the way out (`ml_metricas._ocultas`, `visibilidad.ocultar`).
GANANCIA_FUERA = ((PERMISO_GANANCIA_FUERA,), (vis.PERMISO_COSTO,), (vis.PERMISO_MARKUP,))
PERMISOS_CANAL = {"ml": (VER_ML,), "fuera": (VER_FUERA,), "todo": (VER_ML, VER_FUERA)}
GANANCIA_CANAL = {"ml": (GANANCIA_ML,), "fuera": (GANANCIA_FUERA,), "todo": (GANANCIA_ML, GANANCIA_FUERA)}


def cumple(permisos: PermisosService, user: Usuario, requisito: Tuple[Tuple[str, ...], ...]) -> bool:
    """Whether `user` holds one alternative of `requisito` (each alternative: all its codes)."""
    return any(all(permisos.tiene_permiso(user, codigo) for codigo in alternativa) for alternativa in requisito)


def can_see_margin(db: Session, user: Usuario, canal: str = "ml") -> bool:
    """The profit view of `canal` (S6): every requirement of `GANANCIA_CANAL[canal]`."""
    permisos = PermisosService(db)
    return all(cumple(permisos, user, requisito) for requisito in GANANCIA_CANAL[canal])


def faltan_fuera(permisos: PermisosService, user: Usuario, canal: str) -> FrozenSet[str]:
    """The fuera figure permissions (cost, ganancia, markup) the user lacks; none on canal=ml, which has no fuera
    figure (S3)."""
    if canal == "ml":
        return frozenset()
    return vis.faltantes(lambda codigo: permisos.tiene_permiso(user, codigo))
