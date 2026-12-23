"""Creating a customer from Pricing (cargador-clientes PR3, S10): the form's options, the search by document, the ARCA
A13 prefill for a DNI, and the create (GBP first, then Odoo with the same number). Every route needs `clientes.crear`
(S1).

Errors are `{codigo, detail, ...}` at the root of the body: a dict `detail` without `code` passes the global handler
as is (the WhatsApp shape)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_async_db, get_db
from app.models.odoo_cliente import DocumentoInvalido, normalizar_documento
from app.models.usuario import Usuario
from app.schemas.clientes_alta import (
    AltaClienteIn,
    AltaClienteOut,
    BuscarDocumentoOut,
    OpcionesAltaOut,
    PadronDniOut,
    ResolverPendienteIn,
    ResolverPendienteOut,
    RevisarPendienteIn,
    RevisarPendienteOut,
)
from app.services import clientes_alta as servicio
from app.services import clientes_alta_padron, clientes_alta_pendiente

PERMISO = "clientes.crear"

router = APIRouter(prefix="/clientes/alta", tags=["clientes-alta"])


def _normalizar(documento: str) -> str:
    try:
        return normalizar_documento(documento)
    except DocumentoInvalido as error:
        raise HTTPException(status_code=400, detail={"codigo": "documento_invalido", "detail": str(error)}) from error


@router.get("/opciones", response_model=OpcionesAltaOut)
def opciones(
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> dict:
    """Document types, fiscal classes, Argentine provinces, the DNI default fiscal class, whether creating in GBP is
    on, and this creator's seller choice (every enabled person, the default, whether it can change)."""
    return servicio.opciones(db, user)


@router.get("/buscar", response_model=BuscarDocumentoOut)
def buscar(
    documento: str = Query("", max_length=100),
    _user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> dict:
    """Customers with exactly this document (digits only), in Pricing and in GBP, and whether an earlier create of it is
    still to be confirmed. 400 when it has no digits."""
    normalizado = _normalizar(documento)
    return {
        "documento": normalizado,
        "existentes": servicio.buscar(db, normalizado),
        "alta_pendiente": clientes_alta_pendiente.hay_pendiente(db, normalizado),
    }


@router.get("/padron", response_model=PadronDniOut)
async def padron(
    documento: str = Query("", max_length=100),
    _user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_async_db),
) -> dict:
    """Prefill for a DNI from ARCA's Padrón A13 only (owner 21/12): the CUIT/CUIL list of the DNI (several: the user
    picks) with each one's name and address. Never the Constancia (A5) and never a fiscal condition: a DNI customer
    is Consumidor Final. Nothing found or ARCA failing answers 200 with no personas and a `motivo` (load by hand).
    400 `documento_invalido` when it is not a DNI (7 or 8 digits)."""
    normalizado = _normalizar(documento)
    if not normalizado.isdigit() or len(normalizado) not in servicio.LARGOS_DOCUMENTO["DNI"]:
        raise HTTPException(
            status_code=400, detail={"codigo": "documento_invalido", "detail": "El DNI tiene que tener 7 u 8 dígitos."}
        )
    return await clientes_alta_padron.datos_dni(db, normalizado)


@router.post("", response_model=AltaClienteOut, status_code=201)
async def crear(
    datos: AltaClienteIn,
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_async_db),
) -> dict:
    """Create the customer in GBP as the general WS user (GBP gives it the seller "Pricing"; its real seller is kept
    in Pricing), then in Odoo with the same number. 400 invalid, no seller or a disabled or unknown one; 403
    `vendedor_no_permitido` (another seller without `clientes.asignar_vendedor`); 409 `documento_existente`, a create
    of it in progress (`alta_en_curso`) or an earlier create of it still being confirmed in GBP
    (`alta_por_confirmar`); 502 GBP refused; 503 GBP write off, or outcome unknown (`gbp_incierto`: the
    `odoo.clientes` worker confirms it by a live GBP read, and the document stays blocked meanwhile). `odoo_estado` is
    `pendiente` when Odoo failed: the worker retries it."""
    try:
        return await servicio.crear(db, datos, user)
    except servicio.AltaError as error:
        raise HTTPException(status_code=error.status, detail=error.cuerpo()) from error


@router.post("/pendiente/revisar", response_model=RevisarPendienteOut)
async def revisar_pendiente(
    datos: RevisarPendienteIn,
    _user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_async_db),
) -> dict:
    """What GBP has, read live, with the document of an unconfirmed create. Changes nothing. 404 `alta_no_pendiente`;
    409 `alta_en_curso` (its create is still running); 503 `gbp_sin_lectura` (GBP did not answer OK)."""
    try:
        return await clientes_alta_pendiente.revisar(db, _normalizar(datos.documento))
    except servicio.AltaError as error:
        raise HTTPException(status_code=error.status, detail=error.cuerpo()) from error


@router.post("/pendiente/resolver", response_model=ResolverPendienteOut)
async def resolver_pendiente(
    datos: ResolverPendienteIn,
    user: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_async_db),
) -> dict:
    """Link an unconfirmed create to a customer GBP has, or release its document; GBP is read again first and never
    written. Audited. The errors of `revisar`, and 409 `cliente_no_coincide` (GBP has not that number with this
    document), `existe_en_gbp`, `creado_en_gbp` or `liberar_muy_pronto` (not releasable), 500 `resolucion_fallida`."""
    try:
        return await clientes_alta_pendiente.resolver(
            db, _normalizar(datos.documento), datos.accion, datos.cust_id, user.id
        )
    except servicio.AltaError as error:
        raise HTTPException(status_code=error.status, detail=error.cuerpo()) from error
