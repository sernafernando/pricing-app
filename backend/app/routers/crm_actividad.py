"""CRM D4a daily activity per seller (handoffs/crm-d4-plan.md §7), replacing Daniela's ACTIVIDAD_DIARIA sheet.

`crm.cargar_actividad` loads and reads your own days; `crm.ver_equipo` reads every seller's. A day answers either the
loaded fields (`estado: cargado`) or just `{fecha, estado: sin_cargar}`."""

from __future__ import annotations

from datetime import date
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.services import crm_actividad as servicio
from app.services.permisos_service import PermisosService

router = APIRouter(prefix="/crm", tags=["crm"])

PERMISO_CARGAR = "crm.cargar_actividad"
PERMISO_VER_EQUIPO = "crm.ver_equipo"

Segmento = Literal["CF", "CORPO"]
MAXIMO_CONTADOR = 10_000  # a day's count; above it is a typo, and past INTEGER Postgres would answer a 500
LARGO_OBSERVACIONES = 2000
Contador = Annotated[int, Field(ge=0, le=MAXIMO_CONTADOR)]


class ActividadCargar(BaseModel):
    """One day of a seller's activity; counters left out are 0."""

    segmento: Segmento
    contactos_efectivos: Contador = 0
    prospectos_nuevos: Contador = 0
    cotizaciones: Contador = 0
    seguimientos: Contador = 0
    reuniones: Contador = 0
    nuevos_clientes: Contador = 0
    incidentes: Contador = 0
    observaciones: Optional[str] = Field(None, max_length=LARGO_OBSERVACIONES)


class DiaActividad(BaseModel):
    """A day: the loaded fields, or only `fecha` and `estado: sin_cargar` (unset fields are left out)."""

    fecha: date
    estado: Literal["cargado", "sin_cargar"]
    segmento: Optional[Segmento] = None
    contactos_efectivos: Optional[int] = None
    prospectos_nuevos: Optional[int] = None
    cotizaciones: Optional[int] = None
    seguimientos: Optional[int] = None
    reuniones: Optional[int] = None
    nuevos_clientes: Optional[int] = None
    incidentes: Optional[int] = None
    observaciones: Optional[str] = None
    # Never typed: the day's Anura calls of the seller's extension (legajo); absent when the seller has none.
    llamadas: Optional[int] = None


class VendedorActividad(BaseModel):
    usuario_id: int
    nombre: str
    sm_id: Optional[int] = None
    dias: List[DiaActividad]


class ActividadEquipo(BaseModel):
    desde: date
    hasta: date
    vendedores: List[VendedorActividad]


def _rechazo(error: servicio.ActividadError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


@router.get("/actividad", response_model=ActividadEquipo, response_model_exclude_unset=True)
def listar_actividad(
    desde: date = Query(..., description="Primer día (incluido)"),
    hasta: date = Query(..., description="Último día (incluido); a lo sumo 93 días desde `desde`"),
    usuario_id: Optional[int] = Query(None, ge=1, description="Un solo vendedor; sin crm.ver_equipo, solo el propio"),
    user: Usuario = Depends(require_algun_permiso([PERMISO_CARGAR, PERMISO_VER_EQUIPO])),
    db: Session = Depends(get_db),
) -> ActividadEquipo:
    """Each seller's days in the range: every weekday loaded or `sin_cargar`, weekends only when loaded, nothing
    pending after today. With crm.ver_equipo, the active users linked to a GBP vendedor plus anyone who loaded a day
    in the range; without it, only your own (another `usuario_id` is a 403)."""
    if not PermisosService(db).tiene_permiso(user, PERMISO_VER_EQUIPO):
        if usuario_id is not None and usuario_id != user.id:
            raise HTTPException(status_code=403, detail=f"Permiso requerido: {PERMISO_VER_EQUIPO}")
        usuario_id = user.id
    try:
        return ActividadEquipo.model_validate(servicio.listar(db, desde, hasta, usuario_id))
    except servicio.ActividadError as error:
        raise _rechazo(error) from error


@router.get("/actividad/{fecha}", response_model=DiaActividad, response_model_exclude_unset=True)
def leer_actividad(
    fecha: date,
    user: Usuario = Depends(require_permiso(PERMISO_CARGAR)),
    db: Session = Depends(get_db),
) -> DiaActividad:
    """Your own day, or `{fecha, estado: sin_cargar}`."""
    return DiaActividad.model_validate(servicio.leer_dia(db, user.id, fecha))


@router.put("/actividad/{fecha}", response_model=DiaActividad, response_model_exclude_unset=True)
def cargar_actividad(
    fecha: date,
    datos: ActividadCargar,
    user: Usuario = Depends(require_permiso(PERMISO_CARGAR)),
    db: Session = Depends(get_db),
) -> DiaActividad:
    """Load or correct your own day (any past date; a future one is a 422). Answers the saved day."""
    try:
        return DiaActividad.model_validate(servicio.guardar_dia(db, user.id, fecha, datos.model_dump()))
    except servicio.ActividadError as error:
        raise _rechazo(error) from error
