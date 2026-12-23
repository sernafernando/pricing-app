"""The legajo's identity links (CRM D4 §6): GBP vendedor, company WhatsApp numbers and Anura internos (several per
person, owner 14/12; each by its label, "<name> (ext. <extension>)", never its id in the UI). Reading needs
`rrhh.ver`; writing needs `rrhh.unificar`. Logic in `app.services.rrhh_unificacion`."""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.services import rrhh_unificacion

router = APIRouter(prefix="/rrhh", tags=["rrhh-unificacion"])

PERMISO_VER = "rrhh.ver"
PERMISO_UNIFICAR = "rrhh.unificar"


class WhatsappLinea(BaseModel):
    phone_id: int
    label: str
    session: str


class Interno(BaseModel):
    cuenta_id: int  # Anura's account id: what the save sends back, never shown
    nombre: str  # the label to show


class UnificacionOut(BaseModel):
    empleado_id: int
    usuario_id: Optional[int] = None
    sm_id: Optional[int] = None
    vendedor: Optional[str] = None
    whatsapp: List[WhatsappLinea]
    internos: List[Interno]


class UnificacionIn(BaseModel):
    sm_id: Optional[int] = None
    phone_ids: List[int] = Field(default_factory=list)
    # The legajo's internos after the save (Anura account ids): the ones left out are removed.
    anura_cuenta_ids: List[int] = Field(default_factory=list)
    # Take an interno, number or vendedor that another legajo holds (it loses it).
    mover: bool = False


class LegajoDueno(BaseModel):
    empleado_id: int
    legajo: str
    nombre: str


class VendedorOpcion(BaseModel):
    sm_id: int
    nombre: str
    legajo: Optional[LegajoDueno] = None


class WhatsappOpcion(WhatsappLinea):
    legajo: Optional[LegajoDueno] = None


class InternoOpcion(Interno):
    legajo: Optional[LegajoDueno] = None


class UnificacionOpciones(BaseModel):
    vendedores: List[VendedorOpcion]
    whatsapp: List[WhatsappOpcion]
    internos: List[InternoOpcion]


@router.get("/empleados/{empleado_id}/unificacion", response_model=UnificacionOut)
def leer_unificacion(
    empleado_id: int,
    db: Session = Depends(get_db),
    _: Usuario = Depends(require_permiso(PERMISO_VER)),
) -> UnificacionOut:
    """The legajo's vendedor, WhatsApp numbers and Anura internos, with their names. 404 unknown legajo."""
    try:
        return UnificacionOut(**rrhh_unificacion.leer(db, empleado_id))
    except rrhh_unificacion.UnificacionError as error:
        raise HTTPException(error.status, str(error)) from error


@router.get("/unificacion/opciones", response_model=UnificacionOpciones)
def opciones_unificacion(
    db: Session = Depends(get_db),
    _: Usuario = Depends(require_permiso(PERMISO_VER)),
) -> UnificacionOpciones:
    """The enabled vendedores, the active WhatsApp numbers and the Anura internos (Anura's accounts and those seen in
    the last 90 days, plus the assigned ones, by label), each with the legajo that holds it."""
    return UnificacionOpciones(**rrhh_unificacion.opciones(db))


@router.put("/empleados/{empleado_id}/unificacion", response_model=UnificacionOut)
def guardar_unificacion(
    empleado_id: int,
    datos: UnificacionIn,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_UNIFICAR)),
) -> UnificacionOut:
    """Save the three links in one transaction. 404 unknown legajo; 422 seller or numbers on a legajo without user,
    unknown or inactive number, unknown seller; 409 taken by another legajo without `mover` (names the holder)."""
    try:
        resultado = rrhh_unificacion.guardar(
            db,
            empleado_id,
            datos.sm_id,
            datos.phone_ids,
            datos.anura_cuenta_ids,
            datos.mover,
            current_user,
        )
    except rrhh_unificacion.UnificacionError as error:
        raise HTTPException(error.status, str(error)) from error
    return UnificacionOut(**resultado)
