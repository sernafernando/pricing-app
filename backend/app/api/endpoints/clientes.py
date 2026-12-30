"""
Endpoints para consulta de clientes
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, and_
from pydantic import BaseModel, ConfigDict
from typing import List, Optional
from datetime import UTC, datetime, date
import io
from contextlib import nullcontext
from dataclasses import asdict
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from app.core.database import get_db, release_connection
from app.api.deps import require_algun_permiso, require_permiso
from app.models.usuario import Usuario
from app.models.tb_customer import TBCustomer
from app.models.tb_state import TBState
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_branch import TBBranch
from app.models.tb_salesman import TBSalesman
from app.schemas.cliente_contacto import VendedorClienteOut
from app.services import cliente_contacto, clientes_condicion_iva, clientes_correcciones, clientes_gbp_sync
from app.services.clientes_busqueda import condicion_busqueda
from app.services.odoo import customer_edits
from app.services.partner_tax import refresh as partner_tax_refresh
from app.services.partner_tax import registry as partner_tax_registry


router = APIRouter(prefix="/clientes", tags=["Clientes"])

# The backend asks the permission of the web screen, not only a login (before, only App.jsx gated /clientes).
PERMISO_VER = "clientes.ver"
PERMISO_EDITAR = "clientes.editar"  # the card's Editar (migration 20270153)
# Other screens that read a customer: the manual shipment forms of Envíos Flex and Pedidos, and the remito manual.
_ENVIO_MANUAL = ["envios_flex.subir_etiquetas", "pedidos.crear_envio_flex"]
PERMISOS_DETALLE = [PERMISO_VER, *_ENVIO_MANUAL, "documentos.imprimir"]
PERMISOS_SUCURSALES = [PERMISO_VER, *_ENVIO_MANUAL]
# The Admin panel of GBP WS sellers picks from the same list.
PERMISOS_VENDEDORES = [PERMISO_VER, "gbp.ws_vendedores"]


# Schemas
class CorreccionReemplazadaOut(BaseModel):
    campo: str
    valor: Optional[str] = None
    valor_gbp_nuevo: Optional[str] = None
    editado_el: datetime
    editado_por: Optional[str] = None
    reemplazada_el: datetime


class WaitingChangeOut(BaseModel):
    # A field of the contact (name, email, phone, street, city, zip), or `creation`: the whole customer.
    what: str
    by: Optional[str] = None
    # The key of who did it stopped working (or they were deleted): it waits until they have one, or somebody takes it.
    without_key: bool
    can_take: bool
    # Its contact has an Odoo user: an administrator changes it there.
    needs_admin: bool

    model_config = ConfigDict(from_attributes=True)


class ClienteResponse(BaseModel):
    comp_id: int
    cust_id: int
    cust_name: Optional[str] = None
    cust_name1: Optional[str] = None
    cust_taxnumber: Optional[str] = None
    cust_address: Optional[str] = None
    cust_city: Optional[str] = None
    cust_zip: Optional[str] = None
    cust_phone1: Optional[str] = None
    cust_cellphone: Optional[str] = None
    cust_email: Optional[str] = None
    cust_inactive: Optional[bool] = None
    cust_mercadolibrenickname: Optional[str] = None
    cust_mercadolibreid: Optional[str] = None
    cust_cd: Optional[datetime] = None
    cust_lastupdate: Optional[datetime] = None

    # Datos relacionados
    state_id: Optional[int] = None
    state_desc: Optional[str] = None
    fc_id: Optional[int] = None
    fc_desc: Optional[str] = None
    bra_id: Optional[int] = None
    bra_desc: Optional[str] = None
    sm_id: Optional[int] = None
    sm_name: Optional[str] = None
    sm_id_2: Optional[int] = None
    tnt_id: Optional[int] = None
    country_id: Optional[int] = None
    prli_id: Optional[int] = None
    # The card only (one customer): the seller in Pricing over GBP's, and whether this user may change it.
    vendedor_cliente: Optional[VendedorClienteOut] = None
    # The card only: what was corrected here and GBP changed afterwards.
    correcciones_reemplazadas: list[CorreccionReemplazadaOut] = []
    # The card only: the IVA condition GBP has, when the one of this customer is ours (`fc_desc`) and not GBP's.
    condicion_en_gbp: Optional[str] = None
    # The card only: what is not in Odoo yet, while each person's changes go with their own key.
    waiting_changes: list[WaitingChangeOut] = []

    model_config = ConfigDict(from_attributes=True)


class ClienteUpdateRequest(BaseModel):
    """Request para actualizar campos editables de un cliente"""

    cust_name: Optional[str] = None
    cust_email: Optional[str] = None
    cust_phone1: Optional[str] = None
    cust_cellphone: Optional[str] = None
    cust_address: Optional[str] = None
    cust_city: Optional[str] = None
    cust_zip: Optional[str] = None


class ClienteListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    total_pages: int
    clientes: List[ClienteResponse]


class ExportClientesRequest(BaseModel):
    """Request para exportar clientes con campos seleccionados"""

    campos: List[str]  # Lista de campos a exportar
    # Filtros (mismos que el GET)
    search: Optional[str] = None
    state_id: Optional[int] = None
    fc_id: Optional[int] = None
    bra_id: Optional[int] = None
    sm_id: Optional[int] = None
    solo_activos: Optional[bool] = None
    con_ml: Optional[bool] = None
    con_email: Optional[bool] = None
    con_telefono: Optional[bool] = None
    fecha_desde: Optional[date] = None
    fecha_hasta: Optional[date] = None
    cust_id_desde: Optional[int] = None
    cust_id_hasta: Optional[int] = None
    cust_ids: Optional[str] = None  # IDs separados por coma


# Mapeo de campos disponibles para exportación
CAMPOS_DISPONIBLES = {
    "cust_id": "ID Cliente",
    "cust_name": "Nombre",
    "cust_name1": "Razón Social",
    "cust_taxnumber": "CUIT/DNI",
    "cust_address": "Dirección",
    "cust_city": "Ciudad",
    "cust_zip": "Código Postal",
    "state_desc": "Provincia",
    "cust_phone1": "Teléfono",
    "cust_cellphone": "Celular",
    "cust_email": "Email",
    "fc_desc": "Condición Fiscal",
    "bra_desc": "Sucursal",
    "sm_name": "Vendedor",
    "cust_mercadolibrenickname": "Usuario ML",
    "cust_mercadolibreid": "ID ML",
    "cust_inactive": "Inactivo",
}


@router.get("/campos-disponibles")
def obtener_campos_disponibles(current_user: Usuario = Depends(require_permiso(PERMISO_VER))):
    """
    Retorna la lista de campos disponibles para exportación
    """
    return {"campos": [{"key": key, "label": label} for key, label in CAMPOS_DISPONIBLES.items()]}


@router.get("", response_model=ClienteListResponse)
def listar_clientes(
    page: int = Query(1, ge=1, description="Número de página"),
    page_size: int = Query(50, ge=1, le=1000, description="Cantidad de registros por página"),
    search: Optional[str] = Query(
        None,
        description="Buscar por nombre, razón social, CUIT/DNI (con o sin puntos), email, ciudad, dirección o código",
    ),
    state_id: Optional[int] = Query(None, description="Filtrar por provincia"),
    fc_id: Optional[int] = Query(None, description="Filtrar por condición fiscal"),
    bra_id: Optional[int] = Query(None, description="Filtrar por sucursal"),
    sm_id: Optional[int] = Query(None, description="Filtrar por vendedor"),
    solo_activos: Optional[bool] = Query(None, description="Solo clientes activos"),
    con_ml: Optional[bool] = Query(None, description="Solo clientes con MercadoLibre"),
    con_email: Optional[bool] = Query(None, description="Solo clientes con email"),
    con_telefono: Optional[bool] = Query(None, description="Solo clientes con teléfono"),
    fecha_desde: Optional[date] = Query(None, description="Filtrar por fecha de alta desde"),
    fecha_hasta: Optional[date] = Query(None, description="Filtrar por fecha de alta hasta"),
    cust_id_desde: Optional[int] = Query(None, description="ID de cliente desde (rango)"),
    cust_id_hasta: Optional[int] = Query(None, description="ID de cliente hasta (rango)"),
    cust_ids: Optional[str] = Query(None, description="IDs de clientes separados por coma (ej: 123,456,789)"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_VER)),
):
    """
    Lista clientes con filtros y paginación
    """
    # Query base con joins
    query = (
        db.query(
            TBCustomer.comp_id,
            TBCustomer.cust_id,
            TBCustomer.cust_name,
            TBCustomer.cust_name1,
            TBCustomer.cust_taxnumber,
            TBCustomer.cust_address,
            TBCustomer.cust_city,
            TBCustomer.cust_zip,
            TBCustomer.cust_phone1,
            TBCustomer.cust_cellphone,
            TBCustomer.cust_email,
            TBCustomer.cust_inactive,
            TBCustomer.cust_mercadolibrenickname,
            TBCustomer.cust_mercadolibreid,
            TBCustomer.state_id,
            TBState.state_desc,
            TBCustomer.fc_id,
            TBFiscalClass.fc_desc,
            TBCustomer.bra_id,
            TBBranch.bra_desc,
            TBCustomer.sm_id,
            TBSalesman.sm_name,
        )
        .outerjoin(
            TBState,
            and_(
                TBCustomer.state_id == TBState.state_id,
                TBState.country_id == 54,  # Argentina
            ),
        )
        .outerjoin(TBFiscalClass, TBCustomer.fc_id == TBFiscalClass.fc_id)
        .outerjoin(TBBranch, and_(TBCustomer.bra_id == TBBranch.bra_id, TBCustomer.comp_id == TBBranch.comp_id))
        .outerjoin(TBSalesman, and_(TBCustomer.sm_id == TBSalesman.sm_id, TBCustomer.comp_id == TBSalesman.comp_id))
    )

    # Aplicar filtros
    if search:
        query = query.filter(condicion_busqueda(search))

    if state_id is not None:
        query = query.filter(TBCustomer.state_id == state_id)

    if fc_id is not None:
        query = query.filter(TBCustomer.fc_id == fc_id)

    if bra_id is not None:
        query = query.filter(TBCustomer.bra_id == bra_id)

    if sm_id is not None:
        query = query.filter(TBCustomer.sm_id == sm_id)

    if solo_activos is not None:
        query = query.filter(TBCustomer.cust_inactive == (not solo_activos))

    if con_ml is not None:
        if con_ml:
            query = query.filter(TBCustomer.cust_mercadolibreid.isnot(None))
        else:
            query = query.filter(TBCustomer.cust_mercadolibreid.is_(None))

    if con_email is not None:
        if con_email:
            query = query.filter(TBCustomer.cust_email.isnot(None), TBCustomer.cust_email != "")
        else:
            query = query.filter(or_(TBCustomer.cust_email.is_(None), TBCustomer.cust_email == ""))

    if con_telefono is not None:
        if con_telefono:
            query = query.filter(
                or_(
                    and_(TBCustomer.cust_phone1.isnot(None), TBCustomer.cust_phone1 != ""),
                    and_(TBCustomer.cust_cellphone.isnot(None), TBCustomer.cust_cellphone != ""),
                )
            )
        else:
            query = query.filter(
                or_(TBCustomer.cust_phone1.is_(None), TBCustomer.cust_phone1 == ""),
                or_(TBCustomer.cust_cellphone.is_(None), TBCustomer.cust_cellphone == ""),
            )

    if fecha_desde is not None:
        query = query.filter(func.date(TBCustomer.cust_cd) >= fecha_desde)

    if fecha_hasta is not None:
        query = query.filter(func.date(TBCustomer.cust_cd) <= fecha_hasta)

    if cust_id_desde is not None:
        query = query.filter(TBCustomer.cust_id >= cust_id_desde)

    if cust_id_hasta is not None:
        query = query.filter(TBCustomer.cust_id <= cust_id_hasta)

    if cust_ids is not None:
        # Parsear IDs separados por coma (ej: "123,456,789")
        ids_list = [int(id.strip()) for id in cust_ids.split(",") if id.strip().isdigit()]
        if ids_list:
            query = query.filter(TBCustomer.cust_id.in_(ids_list))

    # Contar total
    total = query.count()

    # Aplicar paginación
    offset = (page - 1) * page_size
    clientes_raw = query.order_by(TBCustomer.cust_name).offset(offset).limit(page_size).all()

    # Convertir a ClienteResponse
    clientes = [
        ClienteResponse(
            comp_id=c.comp_id,
            cust_id=c.cust_id,
            cust_name=c.cust_name,
            cust_name1=c.cust_name1,
            cust_taxnumber=c.cust_taxnumber,
            cust_address=c.cust_address,
            cust_city=c.cust_city,
            cust_zip=c.cust_zip,
            cust_phone1=c.cust_phone1,
            cust_cellphone=c.cust_cellphone,
            cust_email=c.cust_email,
            cust_inactive=c.cust_inactive,
            cust_mercadolibrenickname=c.cust_mercadolibrenickname,
            cust_mercadolibreid=c.cust_mercadolibreid,
            state_id=c.state_id,
            state_desc=c.state_desc,
            fc_id=c.fc_id,
            fc_desc=c.fc_desc,
            bra_id=c.bra_id,
            bra_desc=c.bra_desc,
            sm_id=c.sm_id,
            sm_name=c.sm_name,
        )
        for c in clientes_raw
    ]

    total_pages = (total + page_size - 1) // page_size

    return ClienteListResponse(total=total, page=page, page_size=page_size, total_pages=total_pages, clientes=clientes)


def _aplicar_condicion(db: Session, ficha: ClienteResponse) -> None:
    """The card of a customer whose IVA condition is ours and not GBP's shows ours, and what GBP has."""
    condicion = clientes_condicion_iva.corregida_sobre_gbp(db, ficha.cust_id) if ficha.comp_id == 1 else None
    if condicion is not None:
        ficha.fc_id, ficha.fc_desc = condicion.fc_id, condicion.condicion_fiscal
        ficha.condicion_en_gbp = condicion.condicion_origen


def _vendedor_cliente(db: Session, cust_id: int, usuario: Usuario) -> Optional[VendedorClienteOut]:
    datos = cliente_contacto.datos_clientes(db, [cust_id], usuario).get(cust_id)
    return VendedorClienteOut(**asdict(datos.vendedor)) if datos and datos.vendedor else None


def _waiting_changes(db: Session, cust_id: int, usuario: Usuario) -> list[WaitingChangeOut]:
    return [WaitingChangeOut.model_validate(w) for w in customer_edits.waiting(db, cust_id, usuario)]


@router.post("/{cust_id}/waiting-changes/take", response_model=list[WaitingChangeOut])
def take_waiting_changes(
    cust_id: int,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_algun_permiso([PERMISO_EDITAR, customer_edits.MAY_CREATE])),
) -> list[WaitingChangeOut]:
    """What waits for an Odoo key that stopped working goes in the caller's name: the changes with `clientes.editar`, the
    creation with `clientes.crear`. Answers what still waits. 409 when there is nothing to take, 403 or 503
    `sin_clave_odoo` without a key of their own."""
    try:
        customer_edits.take(db, cust_id, current_user)
    except customer_edits.NothingToTake as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _waiting_changes(db, cust_id, current_user)


@router.get("/{cust_id}", response_model=ClienteResponse)
def obtener_cliente(
    cust_id: int,
    background_tasks: BackgroundTasks,
    comp_id: int = Query(1, description="ID de compañía"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_algun_permiso(PERMISOS_DETALLE)),
):
    """
    Obtiene un cliente específico por ID.

    Opening the card counts as using the customer: when its ARCA data is older than the registry's period (and the
    registry's switch is on), it is refreshed after the response. That never changes the customer's IVA condition.
    """
    result = (
        db.query(
            TBCustomer.comp_id,
            TBCustomer.cust_id,
            TBCustomer.cust_name,
            TBCustomer.cust_name1,
            TBCustomer.cust_taxnumber,
            TBCustomer.cust_address,
            TBCustomer.cust_city,
            TBCustomer.cust_zip,
            TBCustomer.cust_phone1,
            TBCustomer.cust_cellphone,
            TBCustomer.cust_email,
            TBCustomer.cust_inactive,
            TBCustomer.cust_mercadolibrenickname,
            TBCustomer.cust_mercadolibreid,
            TBCustomer.cust_cd,
            TBCustomer.cust_lastupdate,
            TBCustomer.state_id,
            TBState.state_desc,
            TBCustomer.fc_id,
            TBFiscalClass.fc_desc,
            TBCustomer.bra_id,
            TBBranch.bra_desc,
            TBCustomer.sm_id,
            TBSalesman.sm_name,
            TBCustomer.sm_id_2,
            TBCustomer.tnt_id,
            TBCustomer.country_id,
            TBCustomer.prli_id,
        )
        .outerjoin(TBState, and_(TBCustomer.state_id == TBState.state_id, TBState.country_id == 54))
        .outerjoin(TBFiscalClass, TBCustomer.fc_id == TBFiscalClass.fc_id)
        .outerjoin(TBBranch, and_(TBCustomer.bra_id == TBBranch.bra_id, TBCustomer.comp_id == TBBranch.comp_id))
        .outerjoin(TBSalesman, and_(TBCustomer.sm_id == TBSalesman.sm_id, TBCustomer.comp_id == TBSalesman.comp_id))
        .filter(TBCustomer.comp_id == comp_id, TBCustomer.cust_id == cust_id)
        .first()
    )

    if not result:
        raise HTTPException(status_code=404, detail="Cliente no encontrado")

    respuesta = ClienteResponse(
        comp_id=result.comp_id,
        cust_id=result.cust_id,
        cust_name=result.cust_name,
        cust_name1=result.cust_name1,
        cust_taxnumber=result.cust_taxnumber,
        cust_address=result.cust_address,
        cust_city=result.cust_city,
        cust_zip=result.cust_zip,
        cust_phone1=result.cust_phone1,
        cust_cellphone=result.cust_cellphone,
        cust_email=result.cust_email,
        cust_inactive=result.cust_inactive,
        cust_mercadolibrenickname=result.cust_mercadolibrenickname,
        cust_mercadolibreid=result.cust_mercadolibreid,
        cust_cd=result.cust_cd,
        cust_lastupdate=result.cust_lastupdate,
        state_id=result.state_id,
        state_desc=result.state_desc,
        fc_id=result.fc_id,
        fc_desc=result.fc_desc,
        bra_id=result.bra_id,
        bra_desc=result.bra_desc,
        sm_id=result.sm_id,
        sm_name=result.sm_name,
        sm_id_2=result.sm_id_2,
        tnt_id=result.tnt_id,
        country_id=result.country_id,
        prli_id=result.prli_id,
        vendedor_cliente=_vendedor_cliente(db, result.cust_id, current_user) if comp_id == 1 else None,
        correcciones_reemplazadas=clientes_correcciones.reemplazadas(db, cust_id) if comp_id == 1 else [],
        waiting_changes=_waiting_changes(db, cust_id, current_user) if comp_id == 1 else [],
    )
    _aplicar_condicion(db, respuesta)
    cuit = None
    if comp_id == 1:
        with partner_tax_registry.best_effort(db, "the card refresh"):
            cuit = partner_tax_refresh.card_cuit_due(db, cust_id)
    if cuit:
        background_tasks.add_task(partner_tax_refresh.refresh_from_card, cust_id, cuit)
        release_connection(db)  # the request's session must not stay in a transaction while ARCA answers
    return respuesta


@router.post("/exportar")
def exportar_clientes(
    export_request: ExportClientesRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_VER)),
):
    """
    Exporta clientes a CSV con campos seleccionados y filtros aplicados
    """
    # Validar campos solicitados
    campos_invalidos = [c for c in export_request.campos if c not in CAMPOS_DISPONIBLES]
    if campos_invalidos:
        raise HTTPException(status_code=400, detail=f"Campos inválidos: {', '.join(campos_invalidos)}")

    # Query base con joins (mismo que listar_clientes)
    query = (
        db.query(
            TBCustomer.comp_id,
            TBCustomer.cust_id,
            TBCustomer.cust_name,
            TBCustomer.cust_name1,
            TBCustomer.cust_taxnumber,
            TBCustomer.cust_address,
            TBCustomer.cust_city,
            TBCustomer.cust_zip,
            TBCustomer.cust_phone1,
            TBCustomer.cust_cellphone,
            TBCustomer.cust_email,
            TBCustomer.cust_inactive,
            TBCustomer.cust_mercadolibrenickname,
            TBCustomer.cust_mercadolibreid,
            TBCustomer.state_id,
            TBState.state_desc,
            TBCustomer.fc_id,
            TBFiscalClass.fc_desc,
            TBCustomer.bra_id,
            TBBranch.bra_desc,
            TBCustomer.sm_id,
            TBSalesman.sm_name,
        )
        .outerjoin(TBState, and_(TBCustomer.state_id == TBState.state_id, TBState.country_id == 54))
        .outerjoin(TBFiscalClass, TBCustomer.fc_id == TBFiscalClass.fc_id)
        .outerjoin(TBBranch, and_(TBCustomer.bra_id == TBBranch.bra_id, TBCustomer.comp_id == TBBranch.comp_id))
        .outerjoin(TBSalesman, and_(TBCustomer.sm_id == TBSalesman.sm_id, TBCustomer.comp_id == TBSalesman.comp_id))
    )

    # Aplicar los mismos filtros que en listar_clientes
    if export_request.search:
        query = query.filter(condicion_busqueda(export_request.search))

    if export_request.state_id is not None:
        query = query.filter(TBCustomer.state_id == export_request.state_id)

    if export_request.fc_id is not None:
        query = query.filter(TBCustomer.fc_id == export_request.fc_id)

    if export_request.bra_id is not None:
        query = query.filter(TBCustomer.bra_id == export_request.bra_id)

    if export_request.sm_id is not None:
        query = query.filter(TBCustomer.sm_id == export_request.sm_id)

    if export_request.solo_activos is not None:
        query = query.filter(TBCustomer.cust_inactive == (not export_request.solo_activos))

    if export_request.con_ml is not None:
        if export_request.con_ml:
            query = query.filter(TBCustomer.cust_mercadolibreid.isnot(None))
        else:
            query = query.filter(TBCustomer.cust_mercadolibreid.is_(None))

    if export_request.con_email is not None:
        if export_request.con_email:
            query = query.filter(TBCustomer.cust_email.isnot(None), TBCustomer.cust_email != "")
        else:
            query = query.filter(or_(TBCustomer.cust_email.is_(None), TBCustomer.cust_email == ""))

    if export_request.con_telefono is not None:
        if export_request.con_telefono:
            query = query.filter(
                or_(
                    and_(TBCustomer.cust_phone1.isnot(None), TBCustomer.cust_phone1 != ""),
                    and_(TBCustomer.cust_cellphone.isnot(None), TBCustomer.cust_cellphone != ""),
                )
            )
        else:
            query = query.filter(
                or_(TBCustomer.cust_phone1.is_(None), TBCustomer.cust_phone1 == ""),
                or_(TBCustomer.cust_cellphone.is_(None), TBCustomer.cust_cellphone == ""),
            )

    if export_request.fecha_desde is not None:
        query = query.filter(func.date(TBCustomer.cust_cd) >= export_request.fecha_desde)

    if export_request.fecha_hasta is not None:
        query = query.filter(func.date(TBCustomer.cust_cd) <= export_request.fecha_hasta)

    if export_request.cust_id_desde is not None:
        query = query.filter(TBCustomer.cust_id >= export_request.cust_id_desde)

    if export_request.cust_id_hasta is not None:
        query = query.filter(TBCustomer.cust_id <= export_request.cust_id_hasta)

    if export_request.cust_ids is not None:
        # Parsear IDs separados por coma (ej: "123,456,789")
        ids_list = [int(id.strip()) for id in export_request.cust_ids.split(",") if id.strip().isdigit()]
        if ids_list:
            query = query.filter(TBCustomer.cust_id.in_(ids_list))

    # Obtener todos los resultados
    clientes_raw = query.order_by(TBCustomer.cust_name).all()

    # Crear archivo Excel en memoria
    wb = Workbook()
    ws = wb.active
    ws.title = "Clientes"

    # Estilos para el encabezado
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_alignment = Alignment(horizontal="center", vertical="center")
    header_border = Border(
        left=Side(style="thin"), right=Side(style="thin"), top=Side(style="thin"), bottom=Side(style="thin")
    )

    # Escribir encabezados (solo los campos seleccionados)
    headers = [CAMPOS_DISPONIBLES[campo] for campo in export_request.campos]
    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
        cell.border = header_border

    # Mapeo de campos a índices en la tupla del resultado
    campo_a_indice = {
        "cust_id": 1,
        "cust_name": 2,
        "cust_name1": 3,
        "cust_taxnumber": 4,
        "cust_address": 5,
        "cust_city": 6,
        "cust_zip": 7,
        "cust_phone1": 8,
        "cust_cellphone": 9,
        "cust_email": 10,
        "cust_inactive": 11,
        "cust_mercadolibrenickname": 12,
        "cust_mercadolibreid": 13,
        "state_desc": 15,
        "fc_desc": 17,
        "bra_desc": 19,
        "sm_name": 21,
    }

    # Estilos para las celdas de datos
    cell_border = Border(
        left=Side(style="thin", color="CCCCCC"),
        right=Side(style="thin", color="CCCCCC"),
        top=Side(style="thin", color="CCCCCC"),
        bottom=Side(style="thin", color="CCCCCC"),
    )

    # Escribir filas
    for row_num, cliente in enumerate(clientes_raw, 2):
        for col_num, campo in enumerate(export_request.campos, 1):
            if campo in campo_a_indice:
                valor = cliente[campo_a_indice[campo]]
                # Formatear valores especiales
                if campo == "cust_inactive" and valor is not None:
                    valor = "Sí" if valor else "No"
                cell = ws.cell(row=row_num, column=col_num, value=valor if valor is not None else "")
                cell.border = cell_border
            else:
                cell = ws.cell(row=row_num, column=col_num, value="")
                cell.border = cell_border

    # Ajustar ancho de columnas
    for col_num, campo in enumerate(export_request.campos, 1):
        column_letter = ws.cell(row=1, column=col_num).column_letter
        max_length = len(CAMPOS_DISPONIBLES[campo])
        # Calcular el ancho basado en el contenido
        for row in ws.iter_rows(min_row=2, max_row=min(100, len(clientes_raw) + 1), min_col=col_num, max_col=col_num):
            for cell in row:
                try:
                    if cell.value:
                        max_length = max(max_length, len(str(cell.value)))
                except:
                    pass
        adjusted_width = min(max_length + 2, 50)  # Máximo 50 caracteres
        ws.column_dimensions[column_letter].width = adjusted_width

    # Guardar en memoria
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    # Preparar respuesta
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    filename = f"clientes_{timestamp}.xlsx"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/filtros/provincias")
def obtener_provincias(db: Session = Depends(get_db), current_user: Usuario = Depends(require_permiso(PERMISO_VER))):
    """
    Retorna lista de provincias para el filtro
    """
    provincias = (
        db.query(TBState.state_id, TBState.state_desc)
        .filter(
            TBState.country_id == 54  # Argentina
        )
        .order_by(TBState.state_desc)
        .all()
    )

    return [{"state_id": p.state_id, "state_desc": p.state_desc} for p in provincias]


@router.get("/filtros/condiciones-fiscales")
def obtener_condiciones_fiscales(
    db: Session = Depends(get_db), current_user: Usuario = Depends(require_permiso(PERMISO_VER))
):
    """
    Retorna lista de condiciones fiscales que tienen clientes asignados
    """
    condiciones = (
        db.query(TBFiscalClass.fc_id, TBFiscalClass.fc_desc, func.count(TBCustomer.cust_id).label("total_clientes"))
        .join(TBCustomer, TBCustomer.fc_id == TBFiscalClass.fc_id)
        .group_by(TBFiscalClass.fc_id, TBFiscalClass.fc_desc)
        .having(func.count(TBCustomer.cust_id) > 0)
        .order_by(TBFiscalClass.fc_desc)
        .all()
    )

    return [{"fc_id": c.fc_id, "fc_desc": f"{c.fc_desc} ({c.total_clientes:,} clientes)"} for c in condiciones]


@router.get("/filtros/sucursales")
def obtener_sucursales(
    db: Session = Depends(get_db), current_user: Usuario = Depends(require_algun_permiso(PERMISOS_SUCURSALES))
):
    """
    Retorna lista de sucursales para el filtro
    """
    sucursales = (
        db.query(TBBranch.bra_id, TBBranch.bra_desc)
        .filter(TBBranch.bra_disabled == False)
        .order_by(TBBranch.bra_desc)
        .all()
    )

    return [{"bra_id": s.bra_id, "bra_desc": s.bra_desc} for s in sucursales]


@router.get("/filtros/vendedores")
def obtener_vendedores(
    db: Session = Depends(get_db), current_user: Usuario = Depends(require_algun_permiso(PERMISOS_VENDEDORES))
):
    """
    Retorna lista de vendedores para el filtro
    """
    vendedores = (
        db.query(TBSalesman.sm_id, TBSalesman.sm_name)
        .filter(TBSalesman.sm_disabled == False)
        .order_by(TBSalesman.sm_name)
        .all()
    )

    return [{"sm_id": v.sm_id, "sm_name": v.sm_name} for v in vendedores]


@router.patch("/{cust_id}", response_model=ClienteResponse)
def actualizar_cliente(
    cust_id: int,
    datos: ClienteUpdateRequest,
    comp_id: int = Query(1, description="ID de compañía"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
):
    """
    Actualiza campos editables de un cliente
    Solo permite editar: nombre, email, teléfonos, dirección, ciudad, código postal
    Cada campo corregido queda mientras GBP conserve el valor que tenía (`clientes_correcciones`)
    """
    if comp_id == clientes_correcciones.COMP_ID:
        customer_edits.require(db, current_user)
    corte = clientes_gbp_sync.leer_corte(db)  # commits: before locking the customer
    al_dia = clientes_gbp_sync.copia_al_dia(db)
    cliente = (
        db.query(TBCustomer)
        .filter(TBCustomer.comp_id == comp_id, TBCustomer.cust_id == cust_id)
        .with_for_update()
        .first()
    )

    if not cliente:
        raise HTTPException(status_code=404, detail="Cliente no encontrado")

    # Actualizar solo los campos que vienen en el request
    recording = customer_edits.recording(db, cust_id, current_user.id)
    with recording if comp_id == clientes_correcciones.COMP_ID else nullcontext():
        cambios = datos.model_dump(exclude_unset=True)
        clientes_correcciones.registrar(db, cliente, cambios, current_user.id, corte, al_dia)
    db.commit()
    db.refresh(cliente)

    # Retornar cliente actualizado con joins
    result = (
        db.query(
            TBCustomer.comp_id,
            TBCustomer.cust_id,
            TBCustomer.cust_name,
            TBCustomer.cust_name1,
            TBCustomer.cust_taxnumber,
            TBCustomer.cust_address,
            TBCustomer.cust_city,
            TBCustomer.cust_zip,
            TBCustomer.cust_phone1,
            TBCustomer.cust_cellphone,
            TBCustomer.cust_email,
            TBCustomer.cust_inactive,
            TBCustomer.cust_mercadolibrenickname,
            TBCustomer.cust_mercadolibreid,
            TBCustomer.cust_cd,
            TBCustomer.cust_lastupdate,
            TBCustomer.state_id,
            TBState.state_desc,
            TBCustomer.fc_id,
            TBFiscalClass.fc_desc,
            TBCustomer.bra_id,
            TBBranch.bra_desc,
            TBCustomer.sm_id,
            TBSalesman.sm_name,
        )
        .outerjoin(TBState, and_(TBCustomer.state_id == TBState.state_id, TBState.country_id == 54))
        .outerjoin(TBFiscalClass, TBCustomer.fc_id == TBFiscalClass.fc_id)
        .outerjoin(TBBranch, and_(TBCustomer.bra_id == TBBranch.bra_id, TBCustomer.comp_id == TBBranch.comp_id))
        .outerjoin(TBSalesman, and_(TBCustomer.sm_id == TBSalesman.sm_id, TBCustomer.comp_id == TBSalesman.comp_id))
        .filter(TBCustomer.comp_id == comp_id, TBCustomer.cust_id == cust_id)
        .first()
    )

    respuesta = ClienteResponse(
        comp_id=result.comp_id,
        cust_id=result.cust_id,
        cust_name=result.cust_name,
        cust_name1=result.cust_name1,
        cust_taxnumber=result.cust_taxnumber,
        cust_address=result.cust_address,
        cust_city=result.cust_city,
        cust_zip=result.cust_zip,
        cust_phone1=result.cust_phone1,
        cust_cellphone=result.cust_cellphone,
        cust_email=result.cust_email,
        cust_inactive=result.cust_inactive,
        cust_mercadolibrenickname=result.cust_mercadolibrenickname,
        cust_mercadolibreid=result.cust_mercadolibreid,
        cust_cd=result.cust_cd,
        cust_lastupdate=result.cust_lastupdate,
        state_id=result.state_id,
        state_desc=result.state_desc,
        fc_id=result.fc_id,
        fc_desc=result.fc_desc,
        bra_id=result.bra_id,
        bra_desc=result.bra_desc,
        sm_id=result.sm_id,
        sm_name=result.sm_name,
        vendedor_cliente=_vendedor_cliente(db, result.cust_id, current_user) if comp_id == 1 else None,
        correcciones_reemplazadas=clientes_correcciones.reemplazadas(db, cust_id) if comp_id == 1 else [],
        waiting_changes=_waiting_changes(db, cust_id, current_user) if comp_id == 1 else [],
    )
    _aplicar_condicion(db, respuesta)
    return respuesta
