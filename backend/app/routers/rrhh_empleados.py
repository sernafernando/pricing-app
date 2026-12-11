"""
Router del módulo RRHH - Empleados y Legajos.

Endpoints:
- CRUD de empleados (crear, listar, obtener, actualizar, soft-delete)
- Upload/download/delete de documentos del legajo
- CRUD de tipos de documento (configuración)
- CRUD de campos custom del legajo (schema_legajo)
- Historial de cambios del legajo (auditoría)
"""

import io
import os
import unicodedata
import uuid
from datetime import date, datetime, UTC
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.database import get_db, get_async_db
from app.api.deps import get_current_user
from app.core.security import get_password_hash
from app.models.rrhh_documento import RRHHDocumento
from app.models.rol import Rol
from app.models.rrhh_empleado import EstadoEmpleado, RRHHEmpleado
from app.models.rrhh_legajo_historial import RRHHLegajoHistorial
from app.models.rrhh_motivo_baja import RRHHMotivoBaja
from app.models.rrhh_schema_legajo import RRHHSchemaLegajo
from app.models.rrhh_tipo_documento import RRHHTipoDocumento
from app.models.usuario import Usuario
from app.services.odoo import sync as odoo_sync
from app.services.odoo import cumpleanos as odoo_cumpleanos
from app.services.permisos_service import PermisosService
from app.services.whatsapp.derivar import normalizar_whatsapp

router = APIRouter(prefix="/rrhh", tags=["rrhh"])

# The fields a birthday event in Odoo depends on (L-cumple): changing any wakes the `odoo.cumpleanos` sync.
CAMPOS_CUMPLEANOS = {"nombre", "apellido", "fecha_nacimiento", "estado", "activo"}


# ──────────────────────────────────────────────
# HELPERS
# ──────────────────────────────────────────────


def _require_rrhh_permiso(
    permiso: str,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Usuario:
    """Dependency: verifica que el usuario tenga un permiso RRHH específico."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, permiso):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Sin permiso: {permiso}",
        )
    return current_user


def _registrar_cambio(
    db: Session,
    empleado_id: int,
    campo: str,
    valor_anterior: Optional[str],
    valor_nuevo: Optional[str],
    usuario_id: int,
) -> None:
    """Registra un cambio en el historial del legajo."""
    historial = RRHHLegajoHistorial(
        empleado_id=empleado_id,
        campo=campo,
        valor_anterior=str(valor_anterior) if valor_anterior is not None else None,
        valor_nuevo=str(valor_nuevo) if valor_nuevo is not None else None,
        usuario_id=usuario_id,
    )
    db.add(historial)


# ──────────────────────────────────────────────
# SCHEMAS — Empleados
# ──────────────────────────────────────────────


class EmpleadoCreate(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    apellido: str = Field(min_length=1, max_length=100)
    dni: str = Field(min_length=1, max_length=20)
    cuil: Optional[str] = Field(default=None, max_length=20)
    fecha_nacimiento: Optional[date] = None
    domicilio: Optional[str] = Field(default=None, max_length=500)
    telefono: Optional[str] = Field(default=None, max_length=50)
    email_personal: Optional[str] = Field(default=None, max_length=255)
    contacto_emergencia: Optional[str] = Field(default=None, max_length=255)
    contacto_emergencia_tel: Optional[str] = Field(default=None, max_length=50)
    legajo: str = Field(min_length=1, max_length=20)
    fecha_ingreso: date
    puesto: Optional[str] = Field(default=None, max_length=100)
    area: Optional[str] = Field(default=None, max_length=100)
    estado: str = Field(default="activo", max_length=20)
    empresa_id: Optional[int] = None
    usuario_id: Optional[int] = None
    datos_custom: Optional[dict] = None
    observaciones: Optional[str] = None
    hikvision_employee_no: Optional[str] = Field(default=None, max_length=20)


def _empty_to_none(v: object) -> object:
    """Convierte '' a None (el frontend manda strings vacíos para campos no completados)."""
    if v == "":
        return None
    return v


class EmpleadoUpdate(BaseModel):
    nombre: Optional[str] = Field(default=None, max_length=100)
    apellido: Optional[str] = Field(default=None, max_length=100)
    dni: Optional[str] = Field(default=None, max_length=20)
    cuil: Optional[str] = Field(default=None, max_length=20)
    fecha_nacimiento: Optional[date] = None
    calle: Optional[str] = Field(default=None, max_length=200)
    numero: Optional[str] = Field(default=None, max_length=20)
    piso_depto: Optional[str] = Field(default=None, max_length=50)
    entre_calles: Optional[str] = Field(default=None, max_length=200)
    localidad: Optional[str] = Field(default=None, max_length=100)
    provincia: Optional[str] = Field(default=None, max_length=100)
    codigo_postal: Optional[str] = Field(default=None, max_length=20)
    domicilio: Optional[str] = Field(default=None, max_length=500)
    latitud: Optional[float] = None
    longitud: Optional[float] = None
    telefono: Optional[str] = Field(default=None, max_length=50)
    email_personal: Optional[str] = Field(default=None, max_length=255)
    contacto_emergencia: Optional[str] = Field(default=None, max_length=255)
    contacto_emergencia_tel: Optional[str] = Field(default=None, max_length=50)
    legajo: Optional[str] = Field(default=None, max_length=20)
    fecha_ingreso: Optional[date] = None
    fecha_egreso: Optional[date] = None
    puesto: Optional[str] = Field(default=None, max_length=100)
    area: Optional[str] = Field(default=None, max_length=100)
    estado: Optional[str] = Field(default=None, max_length=20)
    motivo_baja_id: Optional[int] = None
    detalle_baja: Optional[str] = None
    usuario_id: Optional[int] = None
    datos_custom: Optional[dict] = None
    observaciones: Optional[str] = None
    hikvision_employee_no: Optional[str] = Field(default=None, max_length=20)
    empresa_id: Optional[int] = None
    banco_nombre: Optional[str] = Field(default=None, max_length=100)
    banco_cbu: Optional[str] = Field(default=None, max_length=22)
    banco_alias: Optional[str] = Field(default=None, max_length=100)
    banco_tipo_cuenta: Optional[str] = Field(default=None, max_length=20)
    banco_nro_cuenta: Optional[str] = Field(default=None, max_length=50)
    # W4: the seller's personal WhatsApp, where "Pasar a mi WhatsApp" sends the customer; stored normalized.
    whatsapp: Optional[str] = Field(default=None, max_length=40)

    @field_validator("whatsapp")
    @classmethod
    def whatsapp_normalizado(cls, valor: Optional[str]) -> Optional[str]:
        if valor is None:
            return None
        numero = normalizar_whatsapp(valor)
        if numero is None:
            raise ValueError("No es un número de WhatsApp: escribilo con la característica, por ejemplo 11 2345 6789")
        return numero

    @model_validator(mode="before")
    @classmethod
    def empty_strings_to_none(cls, data: dict) -> dict:
        """El frontend manda '' para campos vacíos. Pydantic no los parsea como date/int/float."""
        if isinstance(data, dict):
            return {k: _empty_to_none(v) for k, v in data.items()}
        return data


class CrearUsuarioFichajeRequest(BaseModel):
    """Datos para crear usuario de fichaje desde empleado."""

    usar_segundo_nombre: bool = Field(default=False, description="Usar inicial del segundo nombre en vez del primero")
    solo_primer_apellido: bool = Field(default=False, description="Usar solo el primer apellido (ignorar compuesto)")


class CrearUsuarioFichajeResponse(BaseModel):
    """Resultado de crear usuario de fichaje."""

    usuario_id: int
    username: str
    message: str


class DatosBancariosRow(BaseModel):
    """Fila de datos bancarios de un empleado para transferencias de sueldos."""

    empleado_id: int
    legajo: str
    apellido: str
    nombre: str
    cuil: Optional[str] = None
    empresa_nombre: Optional[str] = None
    banco_nombre: Optional[str] = None
    banco_cbu: Optional[str] = None
    banco_alias: Optional[str] = None
    banco_tipo_cuenta: Optional[str] = None
    banco_nro_cuenta: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class EmpleadoResponse(BaseModel):
    id: int
    nombre: str
    apellido: str
    dni: str
    cuil: Optional[str] = None
    fecha_nacimiento: Optional[date] = None
    calle: Optional[str] = None
    numero: Optional[str] = None
    piso_depto: Optional[str] = None
    entre_calles: Optional[str] = None
    localidad: Optional[str] = None
    provincia: Optional[str] = None
    codigo_postal: Optional[str] = None
    domicilio: Optional[str] = None
    latitud: Optional[float] = None
    longitud: Optional[float] = None
    telefono: Optional[str] = None
    whatsapp: Optional[str] = None
    email_personal: Optional[str] = None
    contacto_emergencia: Optional[str] = None
    contacto_emergencia_tel: Optional[str] = None
    legajo: str
    fecha_ingreso: date
    fecha_egreso: Optional[date] = None
    puesto: Optional[str] = None
    area: Optional[str] = None
    estado: str
    empresa_id: Optional[int] = None
    empresa_nombre: Optional[str] = None
    motivo_baja_id: Optional[int] = None
    motivo_baja_nombre: Optional[str] = None
    detalle_baja: Optional[str] = None
    usuario_id: Optional[int] = None
    hikvision_employee_no: Optional[str] = None
    foto_path: Optional[str] = None
    banco_nombre: Optional[str] = None
    banco_cbu: Optional[str] = None
    banco_alias: Optional[str] = None
    banco_tipo_cuenta: Optional[str] = None
    banco_nro_cuenta: Optional[str] = None
    datos_custom: Optional[dict] = None
    observaciones: Optional[str] = None
    activo: bool
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class EmpleadoListResponse(BaseModel):
    items: list[EmpleadoResponse]
    total: int
    page: int
    page_size: int


# ──────────────────────────────────────────────
# SCHEMAS — Documentos
# ──────────────────────────────────────────────


class DocumentoResponse(BaseModel):
    id: int
    empleado_id: int
    tipo_documento_id: int
    tipo_documento_nombre: Optional[str] = None
    nombre_archivo: str
    mime_type: Optional[str] = None
    tamano_bytes: Optional[int] = None
    descripcion: Optional[str] = None
    fecha_documento: Optional[date] = None
    fecha_vencimiento: Optional[date] = None
    numero_documento: Optional[str] = None
    subido_por_id: int
    subido_por_nombre: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class DocumentoUpdate(BaseModel):
    """Schema para editar metadata de un documento sin re-subir el archivo."""

    tipo_documento_id: Optional[int] = None
    descripcion: Optional[str] = Field(default=None, max_length=500)
    fecha_documento: Optional[date] = None
    fecha_vencimiento: Optional[date] = None
    numero_documento: Optional[str] = Field(default=None, max_length=100)


# ──────────────────────────────────────────────
# SCHEMAS — Motivos de baja
# ──────────────────────────────────────────────


class MotivoBajaCreate(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    descripcion: Optional[str] = Field(default=None, max_length=500)
    requiere_documentacion: bool = False


class MotivoBajaUpdate(BaseModel):
    nombre: Optional[str] = Field(default=None, max_length=100)
    descripcion: Optional[str] = Field(default=None, max_length=500)
    requiere_documentacion: Optional[bool] = None
    activo: Optional[bool] = None


class MotivoBajaResponse(BaseModel):
    id: int
    nombre: str
    descripcion: Optional[str] = None
    requiere_documentacion: bool
    activo: bool
    orden: int
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# ──────────────────────────────────────────────
# SCHEMAS — Tipos de documento
# ──────────────────────────────────────────────


class TipoDocumentoCreate(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    descripcion: Optional[str] = Field(default=None, max_length=500)
    requiere_vencimiento: bool = False
    orden: int = 0


class TipoDocumentoUpdate(BaseModel):
    nombre: Optional[str] = Field(default=None, max_length=100)
    descripcion: Optional[str] = Field(default=None, max_length=500)
    requiere_vencimiento: Optional[bool] = None
    activo: Optional[bool] = None
    orden: Optional[int] = None


class TipoDocumentoResponse(BaseModel):
    id: int
    nombre: str
    descripcion: Optional[str] = None
    requiere_vencimiento: bool
    activo: bool
    orden: int
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# ──────────────────────────────────────────────
# SCHEMAS — Schema Legajo (campos custom)
# ──────────────────────────────────────────────


class SchemaLegajoCreate(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=200)
    tipo_campo: str = Field(min_length=1, max_length=50)
    requerido: bool = False
    opciones: Optional[list] = None
    orden: int = 0


class SchemaLegajoUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=200)
    tipo_campo: Optional[str] = Field(default=None, max_length=50)
    requerido: Optional[bool] = None
    opciones: Optional[list] = None
    activo: Optional[bool] = None
    orden: Optional[int] = None


class SchemaLegajoResponse(BaseModel):
    id: int
    nombre: str
    label: str
    tipo_campo: str
    requerido: bool
    opciones: Optional[list] = None
    orden: int
    activo: bool
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# ──────────────────────────────────────────────
# SCHEMAS — Historial
# ──────────────────────────────────────────────


class HistorialResponse(BaseModel):
    id: int
    empleado_id: int
    campo: str
    valor_anterior: Optional[str] = None
    valor_nuevo: Optional[str] = None
    usuario_id: int
    usuario_nombre: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# ═══════════════════════════════════════════════
# ENDPOINTS — Empleados
# ═══════════════════════════════════════════════


@router.get("/empleados", response_model=EmpleadoListResponse)
def listar_empleados(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=10000),
    search: Optional[str] = Query(default=None, max_length=200),
    estado: Optional[str] = Query(default=None, max_length=20),
    area: Optional[str] = Query(default=None, max_length=100),
    puesto: Optional[str] = Query(default=None, max_length=100),
    activo: Optional[bool] = None,
    sort_by: Optional[str] = Query(default=None, max_length=30),
    sort_order: Optional[str] = Query(default="asc", max_length=4),
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmpleadoListResponse:
    """
    Lista empleados con paginación, búsqueda y filtros.
    Requiere autenticación. Permiso rrhh.ver para acceder.
    """
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    query = db.query(RRHHEmpleado)

    # Filtros
    if activo is not None:
        query = query.filter(RRHHEmpleado.activo == activo)
    else:
        # Por defecto solo activos
        query = query.filter(RRHHEmpleado.activo.is_(True))

    if estado:
        query = query.filter(RRHHEmpleado.estado == estado)

    if area:
        query = query.filter(RRHHEmpleado.area == area)

    if puesto:
        query = query.filter(RRHHEmpleado.puesto == puesto)

    if search:
        term = f"%{search}%"
        query = query.filter(
            or_(
                RRHHEmpleado.nombre.ilike(term),
                RRHHEmpleado.apellido.ilike(term),
                RRHHEmpleado.dni.ilike(term),
                RRHHEmpleado.legajo.ilike(term),
                RRHHEmpleado.cuil.ilike(term),
            )
        )

    total = query.count()
    offset = (page - 1) * page_size

    # Dynamic sorting
    SORT_COLUMNS = {
        "legajo": RRHHEmpleado.legajo,
        "nombre": RRHHEmpleado.apellido,  # sort by apellido when "nombre" requested
        "dni": RRHHEmpleado.dni,
        "puesto": RRHHEmpleado.puesto,
        "area": RRHHEmpleado.area,
        "estado": RRHHEmpleado.estado,
        "fecha_ingreso": RRHHEmpleado.fecha_ingreso,
    }

    sort_col = SORT_COLUMNS.get(sort_by, RRHHEmpleado.apellido)
    if sort_order == "desc":
        sort_col = sort_col.desc()

    empleados = (
        query.options(selectinload(RRHHEmpleado.motivo_baja), selectinload(RRHHEmpleado.empresa))
        .order_by(sort_col)
        .offset(offset)
        .limit(page_size)
        .all()
    )

    items = []
    for e in empleados:
        resp = EmpleadoResponse.model_validate(e)
        if e.motivo_baja:
            resp.motivo_baja_nombre = e.motivo_baja.nombre
        if e.empresa:
            resp.empresa_nombre = e.empresa.nombre
        items.append(resp)

    return EmpleadoListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/empleados/contadores")
def contadores_empleados(
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Contadores por estado de empleados activos en una sola query."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    from sqlalchemy import func, case

    result = (
        db.query(
            func.count(case((RRHHEmpleado.estado == "activo", 1))).label("activos"),
            func.count(case((RRHHEmpleado.estado == "licencia", 1))).label("licencia"),
            func.count(case((RRHHEmpleado.estado == "baja", 1))).label("bajas"),
        )
        .filter(RRHHEmpleado.activo.is_(True))
        .one()
    )

    return {
        "activos": result.activos,
        "licencia": result.licencia,
        "bajas": result.bajas,
    }


@router.get("/empleados/filtros/opciones")
def opciones_filtros_empleados(
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Opciones únicas de área y puesto para filtros."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    areas = (
        db.query(RRHHEmpleado.area)
        .filter(RRHHEmpleado.activo.is_(True), RRHHEmpleado.area.isnot(None))
        .distinct()
        .order_by(RRHHEmpleado.area)
        .all()
    )
    puestos = (
        db.query(RRHHEmpleado.puesto)
        .filter(RRHHEmpleado.activo.is_(True), RRHHEmpleado.puesto.isnot(None))
        .distinct()
        .order_by(RRHHEmpleado.puesto)
        .all()
    )

    return {
        "areas": [a[0] for a in areas if a[0]],
        "puestos": [p[0] for p in puestos if p[0]],
    }


@router.get(
    "/empleados/datos-bancarios",
    response_model=list[DatosBancariosRow],
    summary="Listado de datos bancarios de empleados activos",
)
def listar_datos_bancarios(
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> list[DatosBancariosRow]:
    """
    Retorna los datos bancarios de todos los empleados activos.

    Usado para la pantalla de sueldos (transferencias bancarias).
    Requiere: rrhh.ver
    """
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    empleados = (
        db.query(RRHHEmpleado)
        .options(selectinload(RRHHEmpleado.empresa))
        .filter(
            RRHHEmpleado.activo.is_(True),
            RRHHEmpleado.estado == "activo",
        )
        .order_by(RRHHEmpleado.apellido, RRHHEmpleado.nombre)
        .all()
    )

    return [
        DatosBancariosRow(
            empleado_id=emp.id,
            legajo=emp.legajo,
            apellido=emp.apellido,
            nombre=emp.nombre,
            cuil=emp.cuil,
            empresa_nombre=emp.empresa.nombre if emp.empresa else None,
            banco_nombre=emp.banco_nombre,
            banco_cbu=emp.banco_cbu,
            banco_alias=emp.banco_alias,
            banco_tipo_cuenta=emp.banco_tipo_cuenta,
            banco_nro_cuenta=emp.banco_nro_cuenta,
        )
        for emp in empleados
    ]


# ══════════════════════════════════════════════
# ENDPOINT — Exportar empleados a Excel
# ══════════════════════════════════════════════

# Categorías de columnas disponibles para exportación
EXPORT_CATEGORIES: dict[str, list[tuple[str, str]]] = {
    "datos_personales": [
        ("apellido", "Apellido"),
        ("nombre", "Nombre"),
        ("dni", "DNI"),
        ("cuil", "CUIL"),
        ("fecha_nacimiento", "Fecha Nacimiento"),
        ("telefono", "Teléfono"),
        ("email_personal", "Email Personal"),
        ("contacto_emergencia", "Contacto Emergencia"),
        ("contacto_emergencia_tel", "Tel. Emergencia"),
    ],
    "datos_laborales": [
        ("legajo", "Legajo"),
        ("puesto", "Puesto"),
        ("area", "Área"),
        ("estado", "Estado"),
        ("empresa_nombre", "Empresa"),
        ("fecha_ingreso", "Fecha Ingreso"),
        ("fecha_egreso", "Fecha Egreso"),
        ("observaciones", "Observaciones"),
    ],
    "direccion": [
        ("calle", "Calle"),
        ("numero", "Número"),
        ("piso_depto", "Piso/Depto"),
        ("entre_calles", "Entre Calles"),
        ("localidad", "Localidad"),
        ("provincia", "Provincia"),
        ("codigo_postal", "Código Postal"),
    ],
    "datos_bancarios": [
        ("banco_nombre", "Banco"),
        ("banco_tipo_cuenta", "Tipo Cuenta"),
        ("banco_cbu", "CBU"),
        ("banco_alias", "Alias CBU"),
        ("banco_nro_cuenta", "Nro. Cuenta"),
    ],
    "baja": [
        ("motivo_baja_nombre", "Motivo Baja"),
        ("detalle_baja", "Detalle Baja"),
    ],
}

ALL_CATEGORY_KEYS = list(EXPORT_CATEGORIES.keys())


@router.get(
    "/empleados/exportar-excel",
    summary="Exportar empleados a Excel con selector de categorías",
)
def exportar_empleados_excel(
    categorias: Optional[str] = Query(
        default=None,
        description="Categorías separadas por coma. Opciones: datos_personales, datos_laborales, "
        "direccion, datos_bancarios, baja. Si no se envía, se exportan todas.",
    ),
    estado: Optional[str] = Query(default=None, max_length=20),
    area: Optional[str] = Query(default=None, max_length=100),
    puesto: Optional[str] = Query(default=None, max_length=100),
    search: Optional[str] = Query(default=None, max_length=200),
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """
    Exporta la ficha completa de empleados a Excel (.xlsx).

    Permite seleccionar categorías de columnas para incluir.
    Aplica los mismos filtros que el listado (estado, area, puesto, search).
    Requiere permiso rrhh.ver.
    """
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    # Parse categorías
    if categorias:
        selected = [c.strip() for c in categorias.split(",") if c.strip()]
        invalid = [c for c in selected if c not in EXPORT_CATEGORIES]
        if invalid:
            raise HTTPException(
                status_code=400,
                detail=f"Categorías inválidas: {', '.join(invalid)}. Opciones: {', '.join(ALL_CATEGORY_KEYS)}",
            )
    else:
        selected = ALL_CATEGORY_KEYS

    # Build query (same filters as listar_empleados)
    query = db.query(RRHHEmpleado).filter(RRHHEmpleado.activo.is_(True))

    if estado:
        query = query.filter(RRHHEmpleado.estado == estado)
    if area:
        query = query.filter(RRHHEmpleado.area == area)
    if puesto:
        query = query.filter(RRHHEmpleado.puesto == puesto)
    if search:
        term = f"%{search}%"
        query = query.filter(
            or_(
                RRHHEmpleado.nombre.ilike(term),
                RRHHEmpleado.apellido.ilike(term),
                RRHHEmpleado.dni.ilike(term),
                RRHHEmpleado.legajo.ilike(term),
                RRHHEmpleado.cuil.ilike(term),
            )
        )

    empleados = (
        query.options(selectinload(RRHHEmpleado.motivo_baja), selectinload(RRHHEmpleado.empresa))
        .order_by(RRHHEmpleado.apellido, RRHHEmpleado.nombre)
        .all()
    )

    # Build columns from selected categories
    columns: list[tuple[str, str]] = []
    for cat in selected:
        columns.extend(EXPORT_CATEGORIES[cat])

    # Legajo siempre en la primera columna, sin importar las categorías elegidas
    columns = [c for c in columns if c[0] != "legajo"]
    columns.insert(0, ("legajo", "Legajo"))

    # Generate Excel
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Empleados"

    # Header
    headers = [col[1] for col in columns]
    ws.append(headers)

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="2563EB", end_color="2563EB", fill_type="solid")
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill

    # Data rows
    for emp in empleados:
        row = []
        for field_name, _ in columns:
            if field_name == "motivo_baja_nombre":
                val = emp.motivo_baja.nombre if emp.motivo_baja else None
            elif field_name == "empresa_nombre":
                val = emp.empresa.nombre if emp.empresa else None
            else:
                val = getattr(emp, field_name, None)

            # Format dates
            if isinstance(val, date):
                val = val.strftime("%d/%m/%Y")
            elif val is None:
                val = ""
            else:
                val = str(val)
            row.append(val)
        ws.append(row)

    # Auto-width
    for col_cells in ws.columns:
        max_length = 0
        col_letter = col_cells[0].column_letter
        for cell in col_cells:
            if cell.value:
                max_length = max(max_length, len(str(cell.value)))
        ws.column_dimensions[col_letter].width = min(max_length + 4, 50)

    # Write to buffer
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M")
    filename = f"empleados_{timestamp}.xlsx"

    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/empleados/{empleado_id}", response_model=EmpleadoResponse)
def obtener_empleado(
    empleado_id: int,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmpleadoResponse:
    """Obtiene un empleado por ID. Requiere rrhh.ver."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    empleado = (
        db.query(RRHHEmpleado)
        .options(
            selectinload(RRHHEmpleado.documentos),
            selectinload(RRHHEmpleado.motivo_baja),
            selectinload(RRHHEmpleado.empresa),
        )
        .filter(RRHHEmpleado.id == empleado_id)
        .first()
    )
    if not empleado:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")
    resp = EmpleadoResponse.model_validate(empleado)
    if empleado.motivo_baja:
        resp.motivo_baja_nombre = empleado.motivo_baja.nombre
    if empleado.empresa:
        resp.empresa_nombre = empleado.empresa.nombre
    return resp


@router.post(
    "/empleados",
    response_model=EmpleadoResponse,
    status_code=status.HTTP_201_CREATED,
)
def crear_empleado(
    data: EmpleadoCreate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmpleadoResponse:
    """Crea un empleado nuevo. Requiere rrhh.gestionar."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.gestionar"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.gestionar")

    # Validar unicidad de DNI
    if db.query(RRHHEmpleado).filter(RRHHEmpleado.dni == data.dni).first():
        raise HTTPException(status_code=400, detail="Ya existe un empleado con ese DNI")

    # Validar unicidad de legajo
    if db.query(RRHHEmpleado).filter(RRHHEmpleado.legajo == data.legajo).first():
        raise HTTPException(status_code=400, detail="Ya existe un empleado con ese legajo")

    # Validar estado
    valid_estados = [e.value for e in EstadoEmpleado]
    if data.estado not in valid_estados:
        raise HTTPException(
            status_code=400,
            detail=f"Estado inválido. Opciones: {valid_estados}",
        )

    # Validar usuario_id si se provee
    if data.usuario_id is not None:
        existing = db.query(RRHHEmpleado).filter(RRHHEmpleado.usuario_id == data.usuario_id).first()
        if existing:
            raise HTTPException(
                status_code=400,
                detail="Ese usuario ya está asignado a otro empleado",
            )

    empleado = RRHHEmpleado(
        **data.model_dump(),
        creado_por_id=current_user.id,
    )
    db.add(empleado)
    db.flush()

    # Registrar en historial
    _registrar_cambio(db, empleado.id, "alta", None, "Empleado creado", current_user.id)
    odoo_cumpleanos.notificar(db)

    db.commit()
    db.refresh(empleado)
    return EmpleadoResponse.model_validate(empleado)


def _whatsapp_libre(db: Session, empleado: RRHHEmpleado, cambios: dict) -> None:
    """W4 (plan §3): a WhatsApp number sits on one active legajo only (`activo` and not `baja`; one on leave keeps
    it). Checked on the values the legajo will have, so bringing back a legajo whose number was taken meanwhile is
    refused too. A 409 that names the other legajo."""
    whatsapp = cambios.get("whatsapp", empleado.whatsapp)
    estado = cambios.get("estado", empleado.estado)
    if not whatsapp or not empleado.activo or estado == EstadoEmpleado.BAJA.value:
        return
    otro = (
        db.query(RRHHEmpleado)
        .filter(
            RRHHEmpleado.whatsapp == whatsapp,
            RRHHEmpleado.id != empleado.id,
            RRHHEmpleado.activo.is_(True),
            RRHHEmpleado.estado != EstadoEmpleado.BAJA.value,
        )
        .first()
    )
    if otro is not None:
        raise HTTPException(
            status_code=409, detail=f"Ese WhatsApp ya está en el legajo {otro.legajo} ({otro.nombre_completo})"
        )


@router.put("/empleados/{empleado_id}", response_model=EmpleadoResponse)
def actualizar_empleado(
    empleado_id: int,
    data: EmpleadoUpdate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmpleadoResponse:
    """Actualiza un empleado. Requiere rrhh.gestionar. Registra cambios en historial."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.gestionar"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.gestionar")

    empleado = db.query(RRHHEmpleado).filter(RRHHEmpleado.id == empleado_id).first()
    if not empleado:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    update_data = data.model_dump(exclude_unset=True)

    # Validar unicidad si se cambia DNI
    if "dni" in update_data and update_data["dni"] != empleado.dni:
        if (
            db.query(RRHHEmpleado)
            .filter(RRHHEmpleado.dni == update_data["dni"], RRHHEmpleado.id != empleado_id)
            .first()
        ):
            raise HTTPException(status_code=400, detail="Ya existe un empleado con ese DNI")

    # Validar unicidad si se cambia legajo
    if "legajo" in update_data and update_data["legajo"] != empleado.legajo:
        if (
            db.query(RRHHEmpleado)
            .filter(
                RRHHEmpleado.legajo == update_data["legajo"],
                RRHHEmpleado.id != empleado_id,
            )
            .first()
        ):
            raise HTTPException(status_code=400, detail="Ya existe un empleado con ese legajo")

    # Validar unicidad si se cambia hikvision_employee_no
    if "hikvision_employee_no" in update_data and update_data["hikvision_employee_no"]:
        if update_data["hikvision_employee_no"] != empleado.hikvision_employee_no:
            if (
                db.query(RRHHEmpleado)
                .filter(
                    RRHHEmpleado.hikvision_employee_no == update_data["hikvision_employee_no"],
                    RRHHEmpleado.id != empleado_id,
                )
                .first()
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Ese ID de Hikvision ya está asignado a otro empleado",
                )

    # Validar estado si se cambia
    if "estado" in update_data:
        valid_estados = [e.value for e in EstadoEmpleado]
        if update_data["estado"] not in valid_estados:
            raise HTTPException(
                status_code=400,
                detail=f"Estado inválido. Opciones: {valid_estados}",
            )

    # Validar usuario_id si se cambia
    if "usuario_id" in update_data and update_data["usuario_id"] is not None:
        existing = (
            db.query(RRHHEmpleado)
            .filter(
                RRHHEmpleado.usuario_id == update_data["usuario_id"],
                RRHHEmpleado.id != empleado_id,
            )
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=400,
                detail="Ese usuario ya está asignado a otro empleado",
            )

    _whatsapp_libre(db, empleado, update_data)

    # Registrar cambios en historial
    for campo, nuevo_valor in update_data.items():
        anterior = getattr(empleado, campo, None)
        if str(anterior) != str(nuevo_valor):
            _registrar_cambio(db, empleado.id, campo, anterior, nuevo_valor, current_user.id)

    # Aplicar cambios
    for campo, valor in update_data.items():
        setattr(empleado, campo, valor)

    empleado.updated_at = datetime.now(UTC)
    # The request row is written in the same transaction, so a refused save also drops it.
    if CAMPOS_CUMPLEANOS & update_data.keys():
        odoo_cumpleanos.notificar(db)
    try:
        db.commit()
    except IntegrityError as error:
        # Another save took the number between the check and the commit: the partial unique index refused it.
        db.rollback()
        # Postgres names the index; SQLite names the column.
        if not any(
            marca in str(error.orig) for marca in ("uq_rrhh_empleados_whatsapp_activo", "rrhh_empleados.whatsapp")
        ):
            raise
        raise HTTPException(status_code=409, detail="Ese WhatsApp ya está en otro legajo activo") from error
    db.refresh(empleado)
    return EmpleadoResponse.model_validate(empleado)


@router.delete("/empleados/{empleado_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_empleado(
    empleado_id: int,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Soft-delete de un empleado (activo=False). Requiere rrhh.gestionar."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.gestionar"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.gestionar")

    empleado = db.query(RRHHEmpleado).filter(RRHHEmpleado.id == empleado_id).first()
    if not empleado:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    empleado.activo = False
    empleado.updated_at = datetime.now(UTC)
    _registrar_cambio(db, empleado.id, "activo", "True", "False", current_user.id)
    odoo_cumpleanos.notificar(db)
    db.commit()


# ═══════════════════════════════════════════════
# ENDPOINTS — Documentos del legajo
# ═══════════════════════════════════════════════

ALLOWED_MIME_TYPES = {
    # PDF
    "application/pdf",
    # Imágenes comunes
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/bmp",
    "image/tiff",
    "image/avif",
    "image/heic",
    "image/heif",
    "image/svg+xml",
    # Word
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# Magic bytes: firma real del archivo (los primeros N bytes identifican el formato)
# Esto evita que alguien renombre un .exe a .pdf y pase la validación.
MAGIC_BYTES: dict[str, list[bytes]] = {
    "PDF": [b"%PDF"],
    "JPEG": [b"\xff\xd8\xff"],
    "PNG": [b"\x89PNG\r\n\x1a\n"],
    "GIF": [b"GIF87a", b"GIF89a"],
    "BMP": [b"BM"],
    "TIFF": [b"II\x2a\x00", b"MM\x00\x2a"],  # little-endian / big-endian
    "WebP": [b"RIFF"],  # RIFF....WEBP (se valida más abajo)
    "AVIF/HEIC": [b"\x00\x00\x00"],  # ftyp box (ISO BMFF container, se valida más abajo)
    # Word .doc (OLE2 compound) y .docx (ZIP/PK)
    "DOC": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    "DOCX/ZIP": [b"PK\x03\x04"],
    # SVG es XML-based, se valida por contenido textual
}


def _validate_magic_bytes(content: bytes, filename: str) -> bool:
    """
    Valida que los primeros bytes del archivo correspondan a un formato permitido.
    Devuelve True si el archivo es válido, False si no se reconoce.
    """
    if len(content) < 8:
        return False

    header = content[:16]

    # PDF
    if header.startswith(b"%PDF"):
        return True

    # JPEG
    if header.startswith(b"\xff\xd8\xff"):
        return True

    # PNG
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return True

    # GIF
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return True

    # BMP
    if header.startswith(b"BM"):
        return True

    # TIFF (little-endian o big-endian)
    if header[:4] in (b"II\x2a\x00", b"MM\x00\x2a"):
        return True

    # WebP (RIFF container con "WEBP" en offset 8)
    if header[:4] == b"RIFF" and len(content) >= 12 and content[8:12] == b"WEBP":
        return True

    # AVIF / HEIC / HEIF (ISO BMFF container — ftyp box)
    # Estructura: 4 bytes size + "ftyp" + brand (avif, heic, mif1, etc.)
    if len(content) >= 12 and content[4:8] == b"ftyp":
        brand = content[8:12].lower()
        if brand in (b"avif", b"heic", b"heix", b"mif1", b"msf1"):
            return True

    # Word .doc (OLE2 Compound Document)
    if header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return True

    # Word .docx (ZIP/PK — Office Open XML)
    if header.startswith(b"PK\x03\x04"):
        return True

    # SVG (XML-based, puede empezar con BOM, <?xml, o <svg directamente)
    file_ext = os.path.splitext(filename or "")[-1].lower()
    if file_ext == ".svg":
        text_start = content[:500].decode("utf-8", errors="ignore").strip().lower()
        if "<svg" in text_start or "<?xml" in text_start:
            return True

    return False


@router.get(
    "/empleados/{empleado_id}/documentos",
    response_model=list[DocumentoResponse],
)
def listar_documentos(
    empleado_id: int,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DocumentoResponse]:
    """Lista documentos del legajo de un empleado. Requiere rrhh.ver."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    # Verificar que el empleado existe
    empleado = db.query(RRHHEmpleado).filter(RRHHEmpleado.id == empleado_id).first()
    if not empleado:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    docs = (
        db.query(RRHHDocumento)
        .options(
            selectinload(RRHHDocumento.tipo_documento),
            selectinload(RRHHDocumento.subido_por),
        )
        .filter(RRHHDocumento.empleado_id == empleado_id)
        .order_by(RRHHDocumento.created_at.desc())
        .all()
    )

    result = []
    for doc in docs:
        resp = DocumentoResponse.model_validate(doc)
        resp.tipo_documento_nombre = doc.tipo_documento.nombre if doc.tipo_documento else None
        resp.subido_por_nombre = doc.subido_por.nombre if doc.subido_por else None
        result.append(resp)
    return result


@router.post(
    "/empleados/{empleado_id}/documentos",
    response_model=DocumentoResponse,
    status_code=status.HTTP_201_CREATED,
)
async def subir_documento(
    empleado_id: int,
    tipo_documento_id: int = Query(..., description="ID del tipo de documento"),
    descripcion: Optional[str] = Query(default=None, max_length=500),
    fecha_documento: Optional[date] = Query(default=None, description="Fecha de emisión del documento"),
    fecha_vencimiento: Optional[date] = Query(default=None, description="Fecha de vencimiento"),
    numero_documento: Optional[str] = Query(default=None, max_length=100),
    file: UploadFile = File(...),
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_async_db),
) -> DocumentoResponse:
    """
    Sube un documento al legajo de un empleado.
    Requiere rrhh.gestionar. Archivos permitidos: PDF, imágenes, Word.
    Tamaño máximo: RRHH_MAX_FILE_SIZE_MB (default 10MB).
    """
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.gestionar"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.gestionar")

    # Verificar empleado
    empleado = db.query(RRHHEmpleado).filter(RRHHEmpleado.id == empleado_id).first()
    if not empleado:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    # Verificar tipo de documento
    tipo_doc = (
        db.query(RRHHTipoDocumento)
        .filter(RRHHTipoDocumento.id == tipo_documento_id, RRHHTipoDocumento.activo.is_(True))
        .first()
    )
    if not tipo_doc:
        raise HTTPException(status_code=400, detail="Tipo de documento no encontrado o inactivo")

    # Leer archivo primero (necesitamos los bytes para validar magic bytes)
    content = await file.read()
    max_bytes = settings.RRHH_MAX_FILE_SIZE_MB * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=400,
            detail=f"Archivo demasiado grande. Máximo: {settings.RRHH_MAX_FILE_SIZE_MB}MB",
        )

    # Validar contenido real del archivo via magic bytes.
    # No confiamos solo en content_type (lo manda el browser, manipulable)
    # ni en la extensión (renombrable). Los magic bytes son la fuente de verdad.
    if not _validate_magic_bytes(content, file.filename):
        file_ext = os.path.splitext(file.filename or "")[-1].lower()
        raise HTTPException(
            status_code=400,
            detail=(
                f"El contenido del archivo no corresponde a un formato permitido "
                f"(content-type: {file.content_type}, extensión: {file_ext or 'sin extensión'}). "
                f"Formatos aceptados: PDF, imágenes (JPG, PNG, WebP, GIF, BMP, TIFF, AVIF, HEIC, SVG), Word."
            ),
        )

    # Guardar en disco: uploads/rrhh/{empleado_id}/{uuid}_{filename}
    upload_dir = os.path.join(settings.RRHH_UPLOADS_DIR, str(empleado_id))
    os.makedirs(upload_dir, exist_ok=True)

    safe_filename = file.filename or "archivo"
    stored_name = f"{uuid.uuid4().hex}_{safe_filename}"
    full_path = os.path.join(upload_dir, stored_name)

    with open(full_path, "wb") as f:
        f.write(content)

    # Guardar en DB (path relativo)
    rel_path = os.path.join(str(empleado_id), stored_name)
    documento = RRHHDocumento(
        empleado_id=empleado_id,
        tipo_documento_id=tipo_documento_id,
        nombre_archivo=safe_filename,
        path_archivo=rel_path,
        mime_type=file.content_type,
        tamano_bytes=len(content),
        descripcion=descripcion,
        fecha_documento=fecha_documento,
        fecha_vencimiento=fecha_vencimiento,
        numero_documento=numero_documento,
        subido_por_id=current_user.id,
    )
    db.add(documento)
    db.flush()

    _registrar_cambio(
        db,
        empleado_id,
        "documento_subido",
        None,
        f"{tipo_doc.nombre}: {safe_filename}",
        current_user.id,
    )

    db.commit()
    db.refresh(documento)

    resp = DocumentoResponse.model_validate(documento)
    resp.tipo_documento_nombre = tipo_doc.nombre
    resp.subido_por_nombre = current_user.nombre if hasattr(current_user, "nombre") else None
    return resp


@router.get("/documentos/{documento_id}/descargar")
def descargar_documento(
    documento_id: int,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Descarga un documento del legajo. Auth-gated (no StaticFiles). Requiere rrhh.ver."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    documento = db.query(RRHHDocumento).filter(RRHHDocumento.id == documento_id).first()
    if not documento:
        raise HTTPException(status_code=404, detail="Documento no encontrado")

    full_path = os.path.join(settings.RRHH_UPLOADS_DIR, documento.path_archivo)
    if not os.path.exists(full_path):
        raise HTTPException(status_code=404, detail="Archivo no encontrado en disco")

    return FileResponse(
        path=full_path,
        filename=documento.nombre_archivo,
        media_type=documento.mime_type or "application/octet-stream",
    )


@router.delete("/documentos/{documento_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_documento(
    documento_id: int,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Elimina un documento del legajo (archivo + registro). Requiere rrhh.gestionar."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.gestionar"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.gestionar")

    documento = (
        db.query(RRHHDocumento)
        .options(selectinload(RRHHDocumento.tipo_documento))
        .filter(RRHHDocumento.id == documento_id)
        .first()
    )
    if not documento:
        raise HTTPException(status_code=404, detail="Documento no encontrado")

    # Registrar en historial antes de borrar
    tipo_nombre = documento.tipo_documento.nombre if documento.tipo_documento else "desconocido"
    _registrar_cambio(
        db,
        documento.empleado_id,
        "documento_eliminado",
        f"{tipo_nombre}: {documento.nombre_archivo}",
        None,
        current_user.id,
    )

    # Borrar archivo de disco
    full_path = os.path.join(settings.RRHH_UPLOADS_DIR, documento.path_archivo)
    if os.path.exists(full_path):
        os.remove(full_path)

    db.delete(documento)
    db.commit()


@router.put("/documentos/{documento_id}", response_model=DocumentoResponse)
def editar_documento(
    documento_id: int,
    body: DocumentoUpdate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentoResponse:
    """Edita la metadata de un documento (fechas, descripción, número, tipo). Requiere rrhh.gestionar."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.gestionar"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.gestionar")

    documento = (
        db.query(RRHHDocumento)
        .options(
            selectinload(RRHHDocumento.tipo_documento),
            selectinload(RRHHDocumento.subido_por),
        )
        .filter(RRHHDocumento.id == documento_id)
        .first()
    )
    if not documento:
        raise HTTPException(status_code=404, detail="Documento no encontrado")

    # Validar tipo_documento si se cambia
    if body.tipo_documento_id is not None:
        tipo_doc = (
            db.query(RRHHTipoDocumento)
            .filter(RRHHTipoDocumento.id == body.tipo_documento_id, RRHHTipoDocumento.activo.is_(True))
            .first()
        )
        if not tipo_doc:
            raise HTTPException(status_code=400, detail="Tipo de documento no encontrado o inactivo")

    # Aplicar solo los campos enviados (exclude_unset para no pisar con None)
    update_data = body.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(documento, field, value)

    db.commit()
    db.refresh(documento)

    resp = DocumentoResponse.model_validate(documento)
    resp.tipo_documento_nombre = documento.tipo_documento.nombre if documento.tipo_documento else None
    resp.subido_por_nombre = documento.subido_por.nombre if documento.subido_por else None
    return resp


# ═══════════════════════════════════════════════
# ENDPOINTS — Tipos de documento (configuración)
# ═══════════════════════════════════════════════


@router.get("/tipos-documento", response_model=list[TipoDocumentoResponse])
def listar_tipos_documento(
    activo: Optional[bool] = None,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TipoDocumentoResponse]:
    """Lista tipos de documento configurados. Requiere rrhh.ver."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    query = db.query(RRHHTipoDocumento)
    if activo is not None:
        query = query.filter(RRHHTipoDocumento.activo == activo)
    tipos = query.order_by(RRHHTipoDocumento.orden, RRHHTipoDocumento.nombre).all()
    return [TipoDocumentoResponse.model_validate(t) for t in tipos]


@router.post(
    "/tipos-documento",
    response_model=TipoDocumentoResponse,
    status_code=status.HTTP_201_CREATED,
)
def crear_tipo_documento(
    data: TipoDocumentoCreate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TipoDocumentoResponse:
    """Crea un tipo de documento nuevo. Requiere rrhh.config."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.config"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.config")

    if db.query(RRHHTipoDocumento).filter(RRHHTipoDocumento.nombre == data.nombre).first():
        raise HTTPException(status_code=400, detail="Ya existe un tipo de documento con ese nombre")

    tipo = RRHHTipoDocumento(**data.model_dump())
    db.add(tipo)
    db.commit()
    db.refresh(tipo)
    return TipoDocumentoResponse.model_validate(tipo)


@router.put("/tipos-documento/{tipo_id}", response_model=TipoDocumentoResponse)
def actualizar_tipo_documento(
    tipo_id: int,
    data: TipoDocumentoUpdate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TipoDocumentoResponse:
    """Actualiza un tipo de documento. Requiere rrhh.config."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.config"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.config")

    tipo = db.query(RRHHTipoDocumento).filter(RRHHTipoDocumento.id == tipo_id).first()
    if not tipo:
        raise HTTPException(status_code=404, detail="Tipo de documento no encontrado")

    update_data = data.model_dump(exclude_unset=True)

    # Validar unicidad del nombre si se cambia
    if "nombre" in update_data and update_data["nombre"] != tipo.nombre:
        if (
            db.query(RRHHTipoDocumento)
            .filter(RRHHTipoDocumento.nombre == update_data["nombre"], RRHHTipoDocumento.id != tipo_id)
            .first()
        ):
            raise HTTPException(
                status_code=400,
                detail="Ya existe un tipo de documento con ese nombre",
            )

    for campo, valor in update_data.items():
        setattr(tipo, campo, valor)

    db.commit()
    db.refresh(tipo)
    return TipoDocumentoResponse.model_validate(tipo)


# ═══════════════════════════════════════════════
# ENDPOINTS — Schema Legajo (campos custom)
# ═══════════════════════════════════════════════


@router.get("/schema-legajo", response_model=list[SchemaLegajoResponse])
def listar_schema_legajo(
    activo: Optional[bool] = None,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[SchemaLegajoResponse]:
    """Lista campos custom del legajo. Requiere rrhh.ver."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    query = db.query(RRHHSchemaLegajo)
    if activo is not None:
        query = query.filter(RRHHSchemaLegajo.activo == activo)
    campos = query.order_by(RRHHSchemaLegajo.orden, RRHHSchemaLegajo.nombre).all()
    return [SchemaLegajoResponse.model_validate(c) for c in campos]


@router.post(
    "/schema-legajo",
    response_model=SchemaLegajoResponse,
    status_code=status.HTTP_201_CREATED,
)
def crear_campo_legajo(
    data: SchemaLegajoCreate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SchemaLegajoResponse:
    """Crea un campo custom para el legajo. Requiere rrhh.config."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.config"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.config")

    valid_tipos = {"text", "number", "date", "select", "boolean"}
    if data.tipo_campo not in valid_tipos:
        raise HTTPException(
            status_code=400,
            detail=f"tipo_campo inválido. Opciones: {sorted(valid_tipos)}",
        )

    if data.tipo_campo == "select" and not data.opciones:
        raise HTTPException(
            status_code=400,
            detail="tipo_campo 'select' requiere opciones",
        )

    if db.query(RRHHSchemaLegajo).filter(RRHHSchemaLegajo.nombre == data.nombre).first():
        raise HTTPException(status_code=400, detail="Ya existe un campo con ese nombre")

    campo = RRHHSchemaLegajo(**data.model_dump())
    db.add(campo)
    db.commit()
    db.refresh(campo)
    return SchemaLegajoResponse.model_validate(campo)


@router.put("/schema-legajo/{campo_id}", response_model=SchemaLegajoResponse)
def actualizar_campo_legajo(
    campo_id: int,
    data: SchemaLegajoUpdate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SchemaLegajoResponse:
    """Actualiza un campo custom del legajo. Requiere rrhh.config."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.config"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.config")

    campo = db.query(RRHHSchemaLegajo).filter(RRHHSchemaLegajo.id == campo_id).first()
    if not campo:
        raise HTTPException(status_code=404, detail="Campo no encontrado")

    update_data = data.model_dump(exclude_unset=True)

    # Validar tipo_campo si se cambia
    if "tipo_campo" in update_data:
        valid_tipos = {"text", "number", "date", "select", "boolean"}
        if update_data["tipo_campo"] not in valid_tipos:
            raise HTTPException(
                status_code=400,
                detail=f"tipo_campo inválido. Opciones: {sorted(valid_tipos)}",
            )

    for campo_key, valor in update_data.items():
        setattr(campo, campo_key, valor)

    db.commit()
    db.refresh(campo)
    return SchemaLegajoResponse.model_validate(campo)


# ═══════════════════════════════════════════════
# ENDPOINTS — Historial del legajo
# ═══════════════════════════════════════════════


@router.get(
    "/empleados/{empleado_id}/historial",
    response_model=list[HistorialResponse],
)
def listar_historial(
    empleado_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[HistorialResponse]:
    """Lista historial de cambios del legajo de un empleado. Requiere rrhh.ver."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    # Verificar que el empleado existe
    empleado = db.query(RRHHEmpleado).filter(RRHHEmpleado.id == empleado_id).first()
    if not empleado:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    offset = (page - 1) * page_size
    historial = (
        db.query(RRHHLegajoHistorial)
        .options(selectinload(RRHHLegajoHistorial.usuario))
        .filter(RRHHLegajoHistorial.empleado_id == empleado_id)
        .order_by(RRHHLegajoHistorial.created_at.desc())
        .offset(offset)
        .limit(page_size)
        .all()
    )

    result = []
    for h in historial:
        resp = HistorialResponse.model_validate(h)
        resp.usuario_nombre = h.usuario.nombre if h.usuario else None
        result.append(resp)
    return result


# ═══════════════════════════════════════════════
# ENDPOINTS — Motivos de baja
# ═══════════════════════════════════════════════


@router.get("/motivos-baja", response_model=list[MotivoBajaResponse])
def listar_motivos_baja(
    activo: Optional[bool] = Query(default=None),
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MotivoBajaResponse]:
    """Lista motivos de baja. Requiere rrhh.ver."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.ver"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.ver")

    query = db.query(RRHHMotivoBaja)
    if activo is not None:
        query = query.filter(RRHHMotivoBaja.activo == activo)
    return query.order_by(RRHHMotivoBaja.orden, RRHHMotivoBaja.nombre).all()


@router.post(
    "/motivos-baja",
    response_model=MotivoBajaResponse,
    status_code=status.HTTP_201_CREATED,
)
def crear_motivo_baja(
    data: MotivoBajaCreate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MotivoBajaResponse:
    """Crea un motivo de baja. Requiere rrhh.config."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.config"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.config")

    existing = db.query(RRHHMotivoBaja).filter(RRHHMotivoBaja.nombre == data.nombre).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Ya existe el motivo '{data.nombre}'")

    motivo = RRHHMotivoBaja(**data.model_dump())
    db.add(motivo)
    db.commit()
    db.refresh(motivo)
    return motivo


@router.put("/motivos-baja/{motivo_id}", response_model=MotivoBajaResponse)
def actualizar_motivo_baja(
    motivo_id: int,
    data: MotivoBajaUpdate,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MotivoBajaResponse:
    """Actualiza un motivo de baja. Requiere rrhh.config."""
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.config"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.config")

    motivo = db.query(RRHHMotivoBaja).filter(RRHHMotivoBaja.id == motivo_id).first()
    if not motivo:
        raise HTTPException(status_code=404, detail="Motivo no encontrado")

    update_data = data.model_dump(exclude_unset=True)
    if "nombre" in update_data and update_data["nombre"] != motivo.nombre:
        dup = db.query(RRHHMotivoBaja).filter(RRHHMotivoBaja.nombre == update_data["nombre"]).first()
        if dup:
            raise HTTPException(status_code=400, detail=f"Ya existe el motivo '{update_data['nombre']}'")

    for key, value in update_data.items():
        setattr(motivo, key, value)

    db.commit()
    db.refresh(motivo)
    return motivo


# ═══════════════════════════════════════════════
# ENDPOINTS — Geocodificación de dirección
# ═══════════════════════════════════════════════


@router.post(
    "/empleados/{empleado_id}/geocodificar",
    summary="Geocodificar la dirección del empleado",
)
async def geocodificar_empleado(
    empleado_id: int,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_async_db),
) -> dict:
    """
    Geocodifica la dirección del empleado usando Mapbox (con cache).

    Arma la dirección a partir de los campos estructurados
    (calle, numero, localidad, provincia, CP) y la geocodifica.
    Guarda lat/lng en el empleado.
    """
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.gestionar"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.gestionar")

    empleado = db.query(RRHHEmpleado).filter(RRHHEmpleado.id == empleado_id).first()
    if not empleado:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    # Armar dirección completa desde campos estructurados
    partes = []
    if empleado.calle:
        dir_str = str(empleado.calle)
        if empleado.numero:
            dir_str += f" {empleado.numero}"
        partes.append(dir_str)
    if empleado.localidad:
        partes.append(str(empleado.localidad))
    if empleado.provincia:
        partes.append(str(empleado.provincia))

    if not partes:
        if empleado.domicilio:
            partes.append(str(empleado.domicilio))
        else:
            raise HTTPException(
                status_code=400,
                detail="El empleado no tiene dirección cargada",
            )

    direccion_completa = ", ".join(partes)
    ciudad = str(empleado.localidad) if empleado.localidad else "Buenos Aires"
    zip_code = str(empleado.codigo_postal) if empleado.codigo_postal else None

    from app.services.geocoding_service import geocode_address

    coords = await geocode_address(
        direccion=direccion_completa,
        ciudad=ciudad,
        pais="Argentina",
        zip_code=zip_code,
        db=db,
        usar_cache=True,
    )

    if not coords:
        raise HTTPException(
            status_code=422,
            detail=f"No se pudo geocodificar: {direccion_completa}",
        )

    lat, lng = coords
    empleado.latitud = lat
    empleado.longitud = lng
    db.commit()

    return {
        "latitud": float(lat),
        "longitud": float(lng),
        "direccion_geocodificada": direccion_completa,
    }


# ═══════════════════════════════════════════════
# ENDPOINTS — Crear usuario de fichaje desde empleado
# ═══════════════════════════════════════════════


def _strip_accents(text: str) -> str:
    """Remove accents from text, returning ASCII-only lowercase."""
    normalized = unicodedata.normalize("NFD", text)
    return normalized.encode("ascii", "ignore").decode("ascii").lower()


@router.post(
    "/empleados/{empleado_id}/crear-usuario-fichaje",
    response_model=CrearUsuarioFichajeResponse,
    status_code=status.HTTP_201_CREATED,
)
def crear_usuario_fichaje(
    empleado_id: int,
    data: CrearUsuarioFichajeRequest,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CrearUsuarioFichajeResponse:
    """
    Crea un usuario con rol FICHAJE a partir de un empleado existente.

    El username se genera automáticamente: inicial del nombre + apellido (sin acentos).
    El password inicial es el DNI del empleado.
    Requiere permiso rrhh.gestionar.
    """
    svc = PermisosService(db)
    if not svc.tiene_permiso(current_user, "rrhh.gestionar"):
        raise HTTPException(status_code=403, detail="Sin permiso: rrhh.gestionar")

    # 1. Buscar empleado
    empleado = db.query(RRHHEmpleado).filter(RRHHEmpleado.id == empleado_id).first()
    if not empleado:
        raise HTTPException(status_code=404, detail="Empleado no encontrado")

    # 2. Verificar que no tenga usuario vinculado
    if empleado.usuario_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Este empleado ya tiene un usuario vinculado",
        )

    # 3. Generar username: inicial + apellido
    nombre_parts = empleado.nombre.strip().split()
    if data.usar_segundo_nombre and len(nombre_parts) > 1:
        inicial = _strip_accents(nombre_parts[1][0])
    else:
        inicial = _strip_accents(nombre_parts[0][0])

    if data.solo_primer_apellido:
        apellido_clean = _strip_accents(empleado.apellido.strip().split()[0])
    else:
        apellido_clean = _strip_accents(empleado.apellido.strip().replace(" ", ""))
    base_username = f"{inicial}{apellido_clean}"

    # 4. Asegurar unicidad del username
    username = base_username
    suffix = 1
    while db.query(Usuario).filter(Usuario.username == username).first():
        username = f"{base_username}{suffix}"
        suffix += 1

    # 5. Buscar rol FICHAJE
    fichaje_rol = db.query(Rol).filter(Rol.codigo == "FICHAJE").first()
    if not fichaje_rol:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Rol FICHAJE no encontrado. Ejecutar migración 20260330_rol_fichaje.",
        )

    # 6. Crear usuario
    hashed_password = get_password_hash(empleado.dni)
    new_user = Usuario(
        username=username,
        nombre=f"{empleado.nombre} {empleado.apellido}",
        password_hash=hashed_password,
        rol=None,
        rol_id=fichaje_rol.id,
        auth_provider="local",
        activo=True,
    )
    db.add(new_user)
    db.flush()

    # 7. Vincular empleado al usuario
    empleado.usuario_id = new_user.id
    empleado.updated_at = datetime.now(UTC)

    # 8. Registrar en historial
    _registrar_cambio(
        db,
        empleado.id,
        "usuario_fichaje_creado",
        None,
        f"Usuario '{username}' (id={new_user.id})",
        current_user.id,
    )

    db.commit()
    db.refresh(new_user)
    odoo_sync.al_cambiar_usuarios(db, [new_user.id], current_user.id)
    db.commit()

    return CrearUsuarioFichajeResponse(
        usuario_id=new_user.id,
        username=username,
        message=f"Usuario '{username}' creado. Password: DNI del empleado.",
    )


# ──────────────────────────────────────────────
# ENDPOINT — Datos bancarios para sueldos
# ──────────────────────────────────────────────
