"""Tasks proxy: `/api/odoo/tareas` (study §8.4, tests §8.5).

Every call goes to Odoo AS the logged-in person, with his own key: `get_odoo_cliente` builds the client from the
session user only, and no request parameter can name whose key is used. Odoo's own rights and record rules decide
what he sees and may do. All endpoints need `odoo.calendario_tareas`.

`cust_id` / `ref` map to `pricing_cust_id` / `pricing_ref`, fields of the Odoo module `pricing_bridge_links` (§8.2)
that may not be installed yet: they are sent to Odoo only when the request uses them. Deadlines are ISO with a
timezone in and out (UTC out).
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.usuario import Usuario

# Shared with the calendar proxy; they will move to a shared Odoo router module.
from app.routers.odoo_calendario import _errores_odoo, get_odoo_cliente
from app.schemas.odoo_tareas import ProyectoOut, TableroOut, TareaCrear, TareaEditar, TareaMover, TareaOut
from app.services.odoo import tareas as servicio
from app.services.odoo.credenciales import OdooCliente
from app.services.permisos_service import verificar_permiso

router = APIRouter(prefix="/odoo/tareas", tags=["odoo-tareas"])

PERMISO_CLIENTES = "clientes.ver"
VINCULO_CLIENTE = {"cust_id", "ref"}


def _exigir_clientes(db: Session, usuario: Usuario) -> None:
    """A customer link (`cust_id` / `ref`) is the customer file's data: reading or writing it needs `clientes.ver`."""
    if not verificar_permiso(db, usuario, PERMISO_CLIENTES):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Permiso requerido: {PERMISO_CLIENTES}")


@router.get("/proyectos", response_model=List[ProyectoOut])
def listar_proyectos(
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> List[ProyectoOut]:
    """Active projects the person may see in Odoo, each with the count of his open tasks in it."""
    with _errores_odoo():
        return servicio.listar_proyectos(cliente)


@router.get("/proyectos/{proyecto_id}/tablero", response_model=TableroOut)
def tablero(
    proyecto_id: int = Path(..., ge=1),
    plegadas: bool = Query(False, description="También las tareas de columnas plegadas"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> TableroOut:
    """The project's columns in order and its tasks (at most 500); folded columns' tasks only with `plegadas=1`."""
    with _errores_odoo():
        return servicio.tablero(db, cliente, proyecto_id, plegadas)


@router.get("/mias", response_model=List[TareaOut])
def mis_tareas(
    cust_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> List[TareaOut]:
    """The person's open tasks across projects, by deadline (at most 500); `cust_id` narrows to one customer and
    also needs `clientes.ver` (the customer file's gate). Which tasks they see stays Odoo's own record rules."""
    if cust_id is not None:
        _exigir_clientes(db, current_user)
    with _errores_odoo():
        return servicio.mis_tareas(db, cliente, cust_id)


@router.get("/{tarea_id}", response_model=TareaOut)
def obtener_tarea(
    tarea_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> TareaOut:
    """One task (a bell notice's link); 404 when it is gone or the person may not see it."""
    with _errores_odoo():
        return servicio.obtener_tarea(db, cliente, tarea_id)


@router.post("", response_model=TareaOut, status_code=status.HTTP_201_CREATED)
def crear_tarea(
    datos: TareaCrear,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> TareaOut:
    """Creates a task as the person. `asignados` are Pricing usuario_ids; any without an Odoo twin answers 422.
    Sending `cust_id` or `ref` (even null) also needs `clientes.ver`."""
    if datos.model_fields_set & VINCULO_CLIENTE:
        _exigir_clientes(db, current_user)
    with _errores_odoo():
        return servicio.crear_tarea(db, cliente, datos)


@router.patch("/{tarea_id}", response_model=TareaOut)
def editar_tarea(
    datos: TareaEditar,
    tarea_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> TareaOut:
    """Changes only the fields sent; Odoo decides whether the person may. Sending `cust_id` or `ref` (even null, to
    unlink) also needs `clientes.ver`."""
    if datos.model_fields_set & VINCULO_CLIENTE:
        _exigir_clientes(db, current_user)
    with _errores_odoo():
        return servicio.editar_tarea(db, cliente, tarea_id, datos)


@router.post("/{tarea_id}/mover", response_model=TareaOut)
def mover_tarea(
    datos: TareaMover,
    tarea_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
    cliente: OdooCliente = Depends(get_odoo_cliente),
) -> TareaOut:
    """Moves the card to `etapa_id`, right after `despues_de_id` (first in the column when it is left out)."""
    with _errores_odoo():
        return servicio.mover_tarea(db, cliente, tarea_id, datos.etapa_id, datos.despues_de_id)
