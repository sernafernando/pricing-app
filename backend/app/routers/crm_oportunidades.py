"""CRM D4b pipeline (handoffs/crm-d4-plan.md §8), replacing Daniela's CRM_PIPELINE sheet.

`crm.configurar_etapas` edits the stages (each with a default probability and a result); `crm.oportunidades` loads and
reads your own opportunities; `crm.ver_equipo` reads and edits every seller's. Weighted amount and estado are derived
from the amount, the probability and the stage."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ConfigDict, BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso, require_permiso
from app.core.database import get_db
from app.models.crm_oportunidades import LARGO_CATEGORIA, LARGO_EMPRESA, LARGO_ETAPA
from app.models.usuario import Usuario
from app.services import crm_oportunidades as servicio
from app.services import crm_pipeline_metricas as metricas
from app.services import whatsapp_accesos as accesos
from app.services import whatsapp_bandeja as bandeja
from app.services.ml_daily_metrics import visibilidad as vis
from app.services.cliente_contacto import texto
from app.services.permisos_service import PermisosService, verificar_permiso

router = APIRouter(prefix="/crm", tags=["crm"])

PERMISO = servicio.PERMISO
PERMISO_EQUIPO = "crm.ver_equipo"
PERMISO_ETAPAS = "crm.configurar_etapas"
WHATSAPP_VER = "whatsapp.ver"
LARGO_OBSERVACIONES = 2000
LARGO_ACCION = 500
MES = re.compile(r"^(?!0000|9999)\d{4}-(0[1-9]|1[0-2])$")  # years 0000 and 9999 overflow datetime: 422, never 500

Resultado = Literal["abierta", "ganada", "perdida"]
Segmento = Literal["CF", "CORPO"]
Probabilidad = Field(ge=0, le=100)
Monto = Field(ge=0, le=Decimal("99999999999999.99"), max_digits=16, decimal_places=2)
Id = Field(ge=1, le=2**31 - 1)
# Stripped before the length check: a name of only spaces is 422, never a stored "".
NombreEtapa = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LARGO_ETAPA)]


class EtapaIn(BaseModel):
    nombre: NombreEtapa
    orden: int = Field(0, ge=0, le=10_000)
    probabilidad: int = Probabilidad
    resultado: Resultado
    activa: bool = True


class EtapaCambio(BaseModel):
    nombre: Optional[NombreEtapa] = None
    orden: Optional[int] = Field(None, ge=0, le=10_000)
    probabilidad: Optional[int] = Field(None, ge=0, le=100)
    resultado: Optional[Resultado] = None
    activa: Optional[bool] = None


class CrmEtapaOut(BaseModel):
    id: int
    nombre: str
    orden: int
    probabilidad: int
    resultado: Resultado
    activa: bool

    model_config = {"from_attributes": True}


class OportunidadIn(BaseModel):
    """`cust_id` (a GBP customer) or `empresa` (a prospect); `probabilidad` left out = the stage's default;
    `usuario_id` left out = yourself (another seller needs `crm.ver_equipo`); `whatsapp_chat_id`: the inbox chat it
    is created from, one the user may read (set once, never edited). Any other field is a 422."""

    model_config = ConfigDict(extra="forbid")

    usuario_id: Optional[int] = Field(None, ge=1, le=2**31 - 1)
    cust_id: Optional[int] = Field(None, ge=1, le=2**31 - 1)
    empresa: Optional[str] = Field(None, max_length=LARGO_EMPRESA)
    segmento: Segmento
    categoria: Optional[str] = Field(None, max_length=LARGO_CATEGORIA)
    monto_estimado: Decimal = Monto
    probabilidad: Optional[int] = Field(None, ge=0, le=100)
    etapa_id: int = Id
    proxima_accion: Optional[str] = Field(None, max_length=LARGO_ACCION)
    fecha_proxima_accion: Optional[date] = None
    observaciones: Optional[str] = Field(None, max_length=LARGO_OBSERVACIONES)
    whatsapp_chat_id: Optional[int] = Field(None, ge=1, le=2**63 - 1)  # whatsapp_chats.id is BigInteger


class OportunidadCambio(BaseModel):
    """Only the fields sent change. A new `etapa_id` without `probabilidad` takes the stage's default. Any other
    field, the origin chat included (set on create only), is a 422, never silently ignored."""

    model_config = ConfigDict(extra="forbid")

    usuario_id: Optional[int] = Field(None, ge=1, le=2**31 - 1)
    cust_id: Optional[int] = Field(None, ge=1, le=2**31 - 1)
    empresa: Optional[str] = Field(None, max_length=LARGO_EMPRESA)
    segmento: Optional[Segmento] = None
    categoria: Optional[str] = Field(None, max_length=LARGO_CATEGORIA)
    monto_estimado: Optional[Decimal] = Field(
        None, ge=0, le=Decimal("99999999999999.99"), max_digits=16, decimal_places=2
    )
    probabilidad: Optional[int] = Field(None, ge=0, le=100)
    etapa_id: Optional[int] = Field(None, ge=1, le=2**31 - 1)
    proxima_accion: Optional[str] = Field(None, max_length=LARGO_ACCION)
    fecha_proxima_accion: Optional[date] = None
    observaciones: Optional[str] = Field(None, max_length=LARGO_OBSERVACIONES)


class OportunidadOut(BaseModel):
    id: int
    usuario_id: int
    vendedor: Optional[str] = None
    cust_id: Optional[int] = None
    cliente: Optional[str] = None
    empresa: Optional[str] = None
    segmento: Segmento
    categoria: Optional[str] = None
    monto_estimado: float
    probabilidad: int
    monto_ponderado: float
    etapa_id: int
    etapa: str
    estado: Resultado
    proxima_accion: Optional[str] = None
    fecha_proxima_accion: Optional[date] = None
    observaciones: Optional[str] = None
    whatsapp_chat_id: Optional[int] = None
    creado_at: datetime
    actualizado_at: datetime


class CambioOut(BaseModel):
    etapa: str
    probabilidad: int
    monto_estimado: float
    proxima_accion: Optional[str] = None
    fecha_proxima_accion: Optional[date] = None
    vendedor_id: Optional[int] = None  # the seller after the change
    cust_id: Optional[int] = None  # the customer after the change
    empresa: Optional[str] = None
    segmento: Optional[Segmento] = None
    categoria: Optional[str] = None
    observaciones: Optional[str] = None
    usuario_id: Optional[int] = None  # who made the change
    creado_at: datetime


class OportunidadDetalleOut(OportunidadOut):
    historial: List[CambioOut]
    ultimo_contacto: Optional[datetime] = None
    ultimo_contacto_canal: Optional[str] = None
    dias_sin_contacto: Optional[int] = None


class EtapasOut(BaseModel):
    etapas: List[CrmEtapaOut]


class EtapaConteo(BaseModel):
    etapa_id: int
    cantidad: int
    monto: Decimal


class ConteoPipeline(BaseModel):
    """A seller's opportunities (or the sum over the rows returned) created in one month, by their current stage's
    result (PR 6)."""

    mes: str
    total: int
    abiertas: int
    ganadas: int
    perdidas: int
    tasa_cierre: Optional[float]  # ganadas / (ganadas + perdidas); null with nothing closed
    monto_total: Decimal
    monto_ganado: Decimal
    monto_ponderado_abierto: Decimal  # the open ones' monto × probabilidad / 100
    por_etapa: List[EtapaConteo]  # the funnel: current stage, in stage order


class ConteoVendedor(ConteoPipeline):
    usuario_id: int
    vendedor: str


class MetricasOut(BaseModel):
    desde: str
    hasta: str
    etapas: List[CrmEtapaOut]
    filas: List[ConteoVendedor]
    totales: List[ConteoPipeline]


class OportunidadesOut(BaseModel):
    items: List[OportunidadOut]


class ClienteOpcion(BaseModel):
    cust_id: int
    nombre: Optional[str] = None
    ciudad: Optional[str] = None


class ClientesOut(BaseModel):
    items: List[ClienteOpcion]


class VendedorOpcion(BaseModel):
    usuario_id: int
    nombre: str


class VendedoresOut(BaseModel):
    items: List[VendedorOpcion]


def _rechazo(error: servicio.OportunidadError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=str(error))


def _equipo(db: Session, usuario: Usuario) -> bool:
    return PermisosService(db).tiene_permiso(usuario, PERMISO_EQUIPO)


def _chats_legibles(db: Session, usuario: Usuario, chat_ids) -> set:
    """Which of these chats this user reads in the inbox: `whatsapp.ver` and the inbox's own rule (line access,
    familiar chats hidden), in one query. An opportunity's origin chat is linked, and shown, only through it: a seller
    never links a chat they could not open, and a viewer never gets the id of one they cannot (ecc2 pre-review)."""
    ids = {i for i in chat_ids if i is not None}
    if not ids or not verificar_permiso(db, usuario, WHATSAPP_VER):
        return set()
    lector = accesos.lector_de(db, usuario)
    return bandeja.legibles(db, ids, lector)


def _alcance_clientes(db: Session, usuario: Usuario):
    """The customers whose contact this user may see, as Métricas > Clientes (`visibilidad.alcance_vendedor`): None =
    all, else their own GBP seller's; without a linked seller, none."""
    permisos = PermisosService(db)
    try:
        return vis.alcance_vendedor(db, usuario, lambda codigo: permisos.tiene_permiso(usuario, codigo))
    except vis.SinVendedor:
        return ()


def _out(f: servicio.Fila, legibles: set) -> OportunidadOut:
    o = f.oportunidad
    monto = Decimal(o.monto_estimado)
    return OportunidadOut(
        id=o.id,
        usuario_id=o.usuario_id,
        vendedor=f.vendedor,
        cust_id=o.cust_id,
        cliente=f.cliente,
        empresa=o.empresa,
        segmento=o.segmento,
        categoria=o.categoria,
        monto_estimado=float(monto),
        probabilidad=o.probabilidad,
        monto_ponderado=float((monto * o.probabilidad / 100).quantize(Decimal("0.01"))),
        etapa_id=o.etapa_id,
        etapa=f.etapa,
        estado=f.resultado,
        proxima_accion=o.proxima_accion,
        fecha_proxima_accion=o.fecha_proxima_accion,
        observaciones=o.observaciones,
        whatsapp_chat_id=o.whatsapp_chat_id if o.whatsapp_chat_id in legibles else None,
        creado_at=o.creado_at,
        actualizado_at=o.actualizado_at,
    )


def _detalle(db: Session, f: servicio.Fila, usuario: Usuario) -> OportunidadDetalleOut:
    contacto = servicio.contacto(db, f.oportunidad, _alcance_clientes(db, usuario))
    legibles = _chats_legibles(db, usuario, [f.oportunidad.whatsapp_chat_id])
    return OportunidadDetalleOut(
        **_out(f, legibles).model_dump(),
        historial=[
            CambioOut(**{**c.__dict__, "monto_estimado": float(c.monto_estimado)})
            for c in servicio.historial(db, f.oportunidad.id)
        ],
        ultimo_contacto=contacto.ultimo_contacto,
        ultimo_contacto_canal=contacto.ultimo_contacto_canal,
        dias_sin_contacto=contacto.dias_sin_contacto,
    )


# --- stages -----------------------------------------------------------------------------------------------------


@router.get("/etapas", response_model=EtapasOut)
def listar_etapas(
    _usuario: Usuario = Depends(require_algun_permiso([PERMISO, PERMISO_ETAPAS])),
    db: Session = Depends(get_db),
) -> EtapasOut:
    """The pipeline's stages in funnel order, inactive ones included (opportunities may still be in them)."""
    return EtapasOut(etapas=[CrmEtapaOut.model_validate(e) for e in servicio.etapas(db)])


@router.post("/etapas", response_model=CrmEtapaOut, status_code=201)
def crear_etapa(
    datos: EtapaIn,
    _usuario: Usuario = Depends(require_permiso(PERMISO_ETAPAS)),
    db: Session = Depends(get_db),
) -> CrmEtapaOut:
    try:
        etapa = servicio.crear_etapa(db, datos.model_dump())
    except servicio.OportunidadError as error:
        raise _rechazo(error) from error
    db.commit()
    return CrmEtapaOut.model_validate(etapa)


@router.put("/etapas/{etapa_id}", response_model=CrmEtapaOut)
def editar_etapa(
    etapa_id: int,
    datos: EtapaCambio,
    _usuario: Usuario = Depends(require_permiso(PERMISO_ETAPAS)),
    db: Session = Depends(get_db),
) -> CrmEtapaOut:
    """Edit a stage; there is no delete (deactivate it). A new default probability applies only to the opportunities
    that enter the stage from now on."""
    cambios = datos.model_dump(exclude_unset=True)
    vacios = sorted(k for k, v in cambios.items() if v is None)
    if vacios:  # every stage field is required: an explicit null is a mistake, never a silent no-op
        raise HTTPException(status_code=422, detail=f"Campos sin valor: {', '.join(vacios)}")
    try:
        etapa = servicio.editar_etapa(db, etapa_id, cambios)
    except servicio.OportunidadError as error:
        raise _rechazo(error) from error
    db.commit()
    return CrmEtapaOut.model_validate(etapa)


# --- the form's pickers -----------------------------------------------------------------------------------------


@router.get("/clientes", response_model=ClientesOut)
def buscar_clientes(
    q: str = Query(..., min_length=2, max_length=100, description="Nombre, CUIT, código o cualquier dato del cliente"),
    limit: int = Query(20, ge=1, le=50),
    _usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> ClientesOut:
    """The opportunity form's customer picker (the Clientes list search, by name): code, name and city only."""
    return ClientesOut(
        items=[
            ClienteOpcion(cust_id=c.cust_id, nombre=texto(c.cust_name), ciudad=texto(c.cust_city))
            for c in servicio.buscar_clientes(db, q, limit)
        ]
    )


@router.get("/vendedores", response_model=VendedoresOut)
def listar_vendedores(
    _usuario: Usuario = Depends(require_permiso(PERMISO_EQUIPO)),
    db: Session = Depends(get_db),
) -> VendedoresOut:
    """The sellers to filter by or assign an opportunity to: active users with a GBP seller, plus whoever has an
    opportunity. Only with crm.ver_equipo (without it, everything is the user's own)."""
    return VendedoresOut(
        items=[VendedorOpcion(usuario_id=u.id, nombre=u.nombre or u.username) for u in servicio.vendedores(db)]
    )


# --- opportunities ----------------------------------------------------------------------------------------------


@router.get("/pipeline/metricas", response_model=MetricasOut)
def metricas_pipeline(
    desde: str = Query(..., description="Primer mes de alta, AAAA-MM"),
    hasta: str = Query(..., description="Último mes de alta, AAAA-MM; a lo sumo 12 meses"),
    usuario_id: Optional[int] = Query(None, ge=1, le=2**31 - 1, description="Vendedor (requiere crm.ver_equipo)"),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> MetricasOut:
    """Close rate and funnel per seller and creation month (crm-d4-plan.md §8b): your own, every seller's with
    crm.ver_equipo, plus per month the total over the rows returned (the team only with crm.ver_equipo and no
    `usuario_id`)."""
    if not (MES.match(desde) and MES.match(hasta)):
        raise HTTPException(status_code=422, detail="`desde` y `hasta` son AAAA-MM")
    if not _equipo(db, usuario):
        if usuario_id is not None and usuario_id != usuario.id:
            raise HTTPException(status_code=403, detail=f"Permiso requerido: {PERMISO_EQUIPO}")
        usuario_id = usuario.id
    try:
        return MetricasOut.model_validate(metricas.metricas(db, desde, hasta, usuario_id), from_attributes=True)
    except metricas.RangoInvalido as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


# ponytail: no limit/offset yet; one seller's pipeline is tens of rows and the MCP tool trims with fit(). Add paging
# when ver_equipo pipelines grow past a few hundred rows.
@router.get("/oportunidades", response_model=OportunidadesOut)
def listar_oportunidades(
    usuario_id: Optional[int] = Query(None, ge=1, le=2**31 - 1, description="Vendedor (requiere crm.ver_equipo)"),
    etapa_id: Optional[int] = Query(None, ge=1, le=2**31 - 1),
    resultado: Optional[Resultado] = Query(None, description="abierta, ganada o perdida"),
    mes: Optional[str] = Query(None, description="Mes de alta, AAAA-MM"),
    cust_id: Optional[int] = Query(None, ge=1, le=2**31 - 1),
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> OportunidadesOut:
    """Your opportunities (every seller's with crm.ver_equipo), next action first: overdue on top, then the ones
    without a date, newest first."""
    if mes is not None and not MES.match(mes):
        raise HTTPException(status_code=422, detail="`mes` es AAAA-MM")
    if not _equipo(db, usuario):
        if usuario_id is not None and usuario_id != usuario.id:
            raise HTTPException(status_code=403, detail=f"Permiso requerido: {PERMISO_EQUIPO}")
        usuario_id = usuario.id
    filas = servicio.listar(db, usuario_id=usuario_id, etapa_id=etapa_id, resultado=resultado, mes=mes, cust_id=cust_id)
    legibles = _chats_legibles(db, usuario, [f.oportunidad.whatsapp_chat_id for f in filas])
    return OportunidadesOut(items=[_out(f, legibles) for f in filas])


@router.post("/oportunidades", response_model=OportunidadDetalleOut, status_code=201)
def crear_oportunidad(
    datos: OportunidadIn,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> OportunidadDetalleOut:
    equipo = _equipo(db, usuario)
    if not equipo and datos.usuario_id not in (None, usuario.id):
        # Before any chat check: a 422-or-403 by whether the other seller reads the chat would say who reads which.
        raise HTTPException(status_code=403, detail=f"Permiso requerido: {PERMISO_EQUIPO}")
    chat_id = datos.whatsapp_chat_id
    if chat_id is not None:
        # Whoever links it and the seller who will work it must both read the chat (piconf pre-review N1). A seller
        # who is not a user is the service's 422.
        vendedor = db.get(Usuario, datos.usuario_id) if datos.usuario_id not in (None, usuario.id) else usuario
        lectores = [usuario] if vendedor is None or vendedor is usuario else [usuario, vendedor]
        if any(chat_id not in _chats_legibles(db, lector, [chat_id]) for lector in lectores):
            raise HTTPException(status_code=422, detail="Chat de WhatsApp no encontrado")
    try:
        o = servicio.crear(db, datos.model_dump(), lector=usuario.id, equipo=equipo)
        db.commit()
        return _detalle(db, servicio.fila(db, o.id, lector=usuario.id, equipo=True), usuario)
    except servicio.OportunidadError as error:
        db.rollback()
        raise _rechazo(error) from error


@router.get("/oportunidades/{oportunidad_id}", response_model=OportunidadDetalleOut)
def ver_oportunidad(
    oportunidad_id: int,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> OportunidadDetalleOut:
    """One opportunity with its history (newest first) and the customer's last contact by call or WhatsApp."""
    try:
        f = servicio.fila(db, oportunidad_id, lector=usuario.id, equipo=_equipo(db, usuario))
    except servicio.OportunidadError as error:
        raise _rechazo(error) from error
    return _detalle(db, f, usuario)


@router.put("/oportunidades/{oportunidad_id}", response_model=OportunidadDetalleOut)
def editar_oportunidad(
    oportunidad_id: int,
    datos: OportunidadCambio,
    usuario: Usuario = Depends(require_permiso(PERMISO)),
    db: Session = Depends(get_db),
) -> OportunidadDetalleOut:
    equipo = _equipo(db, usuario)
    try:
        servicio.editar(db, oportunidad_id, datos.model_dump(exclude_unset=True), lector=usuario.id, equipo=equipo)
        db.commit()
        return _detalle(db, servicio.fila(db, oportunidad_id, lector=usuario.id, equipo=True), usuario)
    except servicio.OportunidadError as error:
        db.rollback()
        raise _rechazo(error) from error
