"""A customer's Pricing-side data (vpf-vendedores-multi PR3; owner L7, WAHA L10/L14): phones and emails added when
GBP lacks them (`clientes.editar_contacto`), and the customer's vendedor in Pricing, over GBP's (`clientes.asignar_vendedor`,
or the customer's current vendedor handing it over; owner 17/12). Our own tables, never GBP; every change audited
(who, when, previous, new). Each write answers the customer's effective data, as the Clientes view shows it."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.schemas.cliente_contacto import (
    ContactoCrear,
    DatosClienteOut,
    VendedorAsignableOut,
    VendedorAsignar,
    datos_out,
)
from app.services import cliente_contacto as servicio
from app.services import whatsapp_bandeja
from app.services.odoo import customer_edits
from app.services.whatsapp import live

router = APIRouter(prefix="/clientes", tags=["clientes"])

PERMISO_CONTACTO = "clientes.editar_contacto"


def _respuesta(db: Session, cust_id: int, usuario: Usuario) -> DatosClienteOut:
    datos = servicio.datos_clientes(db, [cust_id], usuario).get(cust_id)
    if datos is None:  # gone from the company 1 mirror since the write
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente no encontrado")
    return datos_out(datos)


def _rechazo(error: servicio.ContactoError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


@router.get("/asignacion/vendedores", response_model=List[VendedorAsignableOut])
def vendedores_asignables(
    _: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[VendedorAsignableOut]:
    """The vendedor selector's choices, by name: company 1's enabled people, never a generic placeholder -- exactly
    what assigning accepts. Any user: a seller hands their own customers over with it."""
    return [VendedorAsignableOut(sm_id=sm_id, nombre=nombre) for sm_id, nombre in servicio.vendedores_asignables(db)]


@router.post("/{cust_id}/contactos", response_model=DatosClienteOut, status_code=status.HTTP_201_CREATED)
def agregar_contacto(
    datos: ContactoCrear,
    cust_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_CONTACTO)),
    db: Session = Depends(get_db),
) -> DatosClienteOut:
    """Add a phone or email to a GBP customer, kept in Pricing (source `manual`). 409 when the customer already has it
    (GBP's or ours, compared normalized), 422 when invalid, 404 for an unknown customer."""
    customer_edits.require(db, user)
    try:
        servicio.agregar_contacto(db, cust_id, datos.tipo, datos.valor, user.id)
    except servicio.ContactoError as error:
        raise _rechazo(error) from error
    return _respuesta(db, cust_id, user)


@router.delete("/{cust_id}/contactos/{contacto_id}", response_model=DatosClienteOut)
def borrar_contacto(
    cust_id: int = Path(..., ge=1),
    contacto_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_CONTACTO)),
    db: Session = Depends(get_db),
) -> DatosClienteOut:
    """Remove one of our contacts of the customer (the row stays, marked removed). GBP's are not ours to remove."""
    customer_edits.require(db, user)
    try:
        servicio.borrar_contacto(db, cust_id, contacto_id, user.id)
    except servicio.ContactoError as error:
        raise _rechazo(error) from error
    return _respuesta(db, cust_id, user)


@router.put("/{cust_id}/vendedor", response_model=DatosClienteOut)
def asignar_vendedor(
    datos: VendedorAsignar,
    cust_id: int = Path(..., ge=1),
    user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DatosClienteOut:
    """Assign the customer's vendedor in Pricing, over GBP's; `sm_id` null removes it (GBP's shows again). With
    `clientes.asignar_vendedor` any customer; without it, only the customer's current vendedor handing it to another
    (403 otherwise). 422 for a generic, disabled or unknown vendedor, 404 for an unknown customer."""
    try:
        servicio.asignar_vendedor(db, cust_id, datos.sm_id, user)
    except servicio.ContactoError as error:
        raise _rechazo(error) from error
    live.publish_assigned(db, whatsapp_bandeja.ids_de_cliente(db, cust_id))
    return _respuesta(db, cust_id, user)
