"""Preparación → Etiquetas ML: print ML shipping labels grouped by parcel size and product.

- GET  /preparacion/etiquetas-ml           printable Flex/Turbo/Colecta shipments with products, units and size
- POST /preparacion/etiquetas-ml/imprimir  ZPL of the chosen shipments; when the switch is on, the printed labels are
                                           registered in Envíos Flex / a colecta lote exactly as an upload would
- POST /preparacion/etiquetas-ml/mensajeria[/conflictos]  the mensajería of the active preset, assigned to the printed
                                           shipments once their labels are out (etiquetas-presets-mensajeria S6)
- GET/PUT /config-operaciones/tamanos-bulto  size cutoffs and the switch (Config Operaciones, audited)
"""

import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Literal, Optional
from zoneinfo import ZoneInfo

import anyio
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.endpoints.etiquetas_colecta import _resolver_colecta, registrar_zpl_colecta
from app.api.endpoints.etiquetas_upload import registrar_zpl_flex
from app.core.constants import BUSINESS_TIMEZONE
from app.core.database import get_db
from app.core.sse import sse_publish_bg
from app.models.auditoria import ENTIDAD_ETIQUETA_ENVIO, Auditoria, TipoAccion
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.ml_publicaciones_preset import MlPublicacionesPreset
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfigHistorial
from app.models.preparacion_impresion_lote import PreparacionImpresionLote
from app.models.usuario import Usuario
from app.services import ml_webhook_service
from app.services.etiqueta_enrichment_service import enriquecer_etiquetas_sync
from app.services.etiquetas.logistica_historial_origen import marcar_origen_logistica
from app.services.permisos_service import verificar_permiso
from app.services.preparacion_etiquetas import envios as servicio
from app.services.preparacion_etiquetas.clasificacion import TAMANOS

router = APIRouter()
logger = logging.getLogger(__name__)

PERMISO_TAB = "preparacion.etiquetas_ml"
PERMISO_CARGA = "envios_flex.subir_etiquetas"
PERMISO_CONFIG = "envios_flex.config"
# Overwriting a shipment's mensajería is the same write Envíos Flex guards with this permission.
PERMISO_ASIGNAR = "envios_flex.asignar_logistica"


def _exigir(db: Session, user: Usuario, permiso: str) -> None:
    if not verificar_permiso(db, user, permiso):
        raise HTTPException(status_code=403, detail=f"No tenés permiso: {permiso}")


class ProductoEnvio(BaseModel):
    codigo: str
    descripcion: Optional[str] = None
    cantidad: int


class EnvioEtiqueta(BaseModel):
    shipment_id: str
    tipo: str
    domicilio: Literal["comercial", "particular", "sin_dato"]
    # Only Flex and Turbo have a zone (cordón of the zip code); Colecta: None.
    zona: Optional[Literal["caba", "cordon_1", "cordon_2", "cordon_3", "interior"]] = None
    impreso: bool
    fecha: Optional[datetime] = None
    productos: List[ProductoEnvio]
    unidades: int
    grupo: str
    tamano: str
    volumen_cm3: Optional[Decimal] = None
    peso_kg: Optional[Decimal] = None
    lado_max_cm: Optional[Decimal] = None
    # ML sale price: products of the shipment's orders, without shipping; None = "sin precio".
    precio: Optional[Decimal] = None


@router.get("/preparacion/etiquetas-ml", response_model=List[EnvioEtiqueta])
def listar_etiquetas_ml(
    tipo: Optional[Literal["flex", "turbo", "colecta"]] = Query(None),
    tamano: Optional[Literal["chico", "mediano", "grande", "sin_medidas"]] = Query(None),
    incluir_impresos: bool = Query(False, description="También los ya impresos, para reimprimir"),
    domicilio: Optional[Literal["comercial", "particular", "sin_dato"]] = Query(None),
    zona: Optional[Literal["caba", "cordon_1", "cordon_2", "cordon_3", "interior"]] = Query(
        None, description="Cordón del CP; solo Flex y Turbo tienen zona"
    ),
    precio_min: Optional[Decimal] = Query(None, ge=0, description="Precio de venta ML mínimo (sin envío)"),
    precio_max: Optional[Decimal] = Query(None, ge=0, description="Precio de venta ML máximo (sin envío)"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Printable ML labels, filterable by method, size, address type, (Flex/Turbo) zone and ML sale price; the
    shipments without a price stay with the price filter on."""
    _exigir(db, current_user, PERMISO_TAB)
    return servicio.listar(db, tipo, tamano, incluir_impresos, domicilio, zona, precio_min, precio_max)


class ImprimirRequest(BaseModel):
    shipment_ids: List[str] = Field(..., min_length=1, max_length=500)


class CargaResultado(BaseModel):
    nuevas: int = 0
    duplicadas: int = 0
    errores: int = 0


class ImprimirResponse(BaseModel):
    zpl: str
    impresos: List[str]
    errores: List[dict]
    carga_activa: bool
    carga_omitida: Optional[str] = None
    flex: Optional[CargaResultado] = None
    colecta: Optional[CargaResultado] = None
    # The print batch of what ML printed: the only thing the mensajería assignment accepts (S6).
    lote_id: Optional[uuid.UUID] = None
    # How many shipments this print loaded into Envíos Flex: the only ones the "¿Para cuándo?" date goes to
    # (etiquetas-fecha-lote S3; a reprint keeps the date of its first print).
    sin_fecha: int = 0


# How long a print batch can still receive the preset's mensajería: enough to accept Browser Print's popup and retry.
LOTE_VIGENCIA = timedelta(minutes=15)


def _registrar_lote(db: Session, usuario_id: int, impresos: List[str]) -> uuid.UUID:
    """Record the print batch (and delete the expired ones, so the table never grows); committed right away, before
    the auto-load, which may roll back."""
    ahora = datetime.now(timezone.utc)
    db.query(PreparacionImpresionLote).filter(PreparacionImpresionLote.expira_at <= ahora).delete(
        synchronize_session=False
    )
    lote = PreparacionImpresionLote(
        id=uuid.uuid4(), usuario_id=usuario_id, shipment_ids=list(impresos), expira_at=ahora + LOTE_VIGENCIA
    )
    db.add(lote)
    db.commit()
    return lote.id


@router.post("/preparacion/etiquetas-ml/imprimir", response_model=ImprimirResponse)
def imprimir_etiquetas_ml(
    body: ImprimirRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Sync endpoint (threadpool): the ML calls run through `anyio.from_thread` after the session gave its connection
    back, so a slow ML never holds a pool connection nor blocks the event loop."""
    _exigir(db, current_user, PERMISO_TAB)
    auto_cargar = bool(servicio.cargar_config(db).auto_cargar)
    puede_cargar = verificar_permiso(db, current_user, PERMISO_CARGA)
    validos, familia, errores = servicio.validar_pedido(db, body.shipment_ids)
    db.commit()

    impresion = anyio.from_thread.run(
        servicio.descargar_etiquetas, validos, familia, ml_webhook_service.fetch_shipment_labels_zpl
    )
    respuesta = ImprimirResponse(
        zpl="\n".join(impresion.partes),
        impresos=impresion.impresos,
        errores=errores + impresion.errores,
        carga_activa=auto_cargar,
    )
    if impresion.impresos:
        respuesta.lote_id = _registrar_lote(db, current_user.id, impresion.impresos)
    if not auto_cargar or not impresion.impresos:
        return respuesta
    if not puede_cargar:
        respuesta.carga_omitida = f"Se imprimió pero no se cargó: falta el permiso {PERMISO_CARGA}"
        return respuesta

    nombre = f"impresion-preparacion-{datetime.now():%Y%m%d-%H%M%S}.txt"
    nuevos_flex: List[str] = []
    try:
        if impresion.zpl_flex:
            registro = registrar_zpl_flex(db, "\n".join(impresion.zpl_flex), nombre, date.today())
            respuesta.flex = CargaResultado(
                nuevas=registro.nuevas, duplicadas=registro.duplicadas, errores=registro.errores
            )
            nuevos_flex = registro.nuevos_shipping_ids
            if nuevos_flex and respuesta.lote_id:
                # Loaded with today's date for now: the chosen one replaces it once the print is confirmed (S4).
                db.query(PreparacionImpresionLote).filter(PreparacionImpresionLote.id == respuesta.lote_id).update(
                    {PreparacionImpresionLote.pendientes_fecha: nuevos_flex}, synchronize_session=False
                )
        texto_colecta = "\n".join(impresion.zpl_colecta)
        ids_colecta = servicio.ids_en_zpl(texto_colecta)
        ya_cargadas = {
            sid for (sid,) in db.query(EtiquetaColecta.shipping_id).filter(EtiquetaColecta.shipping_id.in_(ids_colecta))
        }
        if not ids_colecta:
            # No label QR to register: never open a colecta for nothing.
            if impresion.zpl_colecta:
                respuesta.colecta = CargaResultado(errores=1)
        elif ids_colecta <= ya_cargadas:
            # A reprint of labels already in a colecta: nothing to add, and no empty colecta is created for it.
            respuesta.colecta = CargaResultado(duplicadas=len(ids_colecta))
        else:
            colecta = _resolver_colecta(db, None, None, None)
            _, nuevas, duplicadas, errores_colecta, _ = registrar_zpl_colecta(
                texto_colecta, nombre, db, colecta.fecha, colecta.id, uuid.uuid4()
            )
            respuesta.colecta = CargaResultado(nuevas=nuevas, duplicadas=duplicadas, errores=errores_colecta)
        db.commit()
    except Exception:
        # The labels are already printed at ML: hand the ZPL back anyway and say the load failed.
        db.rollback()
        logger.exception("Etiquetas ML: falló la carga automática de %s", impresion.impresos)
        respuesta.flex = respuesta.colecta = None
        respuesta.carga_omitida = (
            "Se imprimió pero no se pudo cargar en Envíos Flex / Colecta. "
            "Volvé a imprimir con «incluir ya impresos» para cargarlas."
        )
        return respuesta

    if respuesta.lote_id:
        respuesta.sin_fecha = len(nuevos_flex)
    # Same follow-ups as the manual uploads: give the connection back before the background enrichment, which
    # FastAPI runs before closing the request's session.
    db.close()
    if nuevos_flex:
        background_tasks.add_task(enriquecer_etiquetas_sync, nuevos_flex)
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    if impresion.zpl_colecta:
        sse_publish_bg("colectas:changed", {"hint": "reload"})
    return respuesta


# ── Mensajería del preset al imprimir (etiquetas-presets-mensajeria S6) ─────
#
# The frontend asks for the conflicts before printing (one confirm: "N ya tienen otra mensajería") and assigns once the
# labels are out (sent to the Zebra or downloaded). The mensajería always comes from a shared Etiquetas ML preset,
# never from the request: whoever prints applies what someone with `envios_flex.config` set up. The shipments always
# come from a print batch the server recorded when ML printed them (`preparacion_impresion_lotes`: the caller's own,
# single-use, short-lived), never from the client; only those loaded in Envíos Flex (`etiquetas_envio`) carry a
# mensajería. Giving one to a shipment without one needs the tab; overwriting another
# needs `envios_flex.asignar_logistica`, as in Envíos Flex. The history trigger audits every change.

VISTA_PRESETS = "etiquetas_ml"
# An id as the client sends it: ASCII digits only (str.isdigit() also takes "²", which int() refuses).
ENTERO = re.compile(r"[0-9]{1,18}")


class ConflictosRequest(BaseModel):
    """Read only: which of the shipments about to be printed already have another mensajería."""

    preset_id: int
    shipment_ids: List[str] = Field(..., min_length=1, max_length=500)


class AsignacionRequest(BaseModel):
    """The print batch the mensajería goes to: never a list of shipments from the client."""

    model_config = ConfigDict(extra="forbid")

    lote_id: uuid.UUID
    preset_id: int
    sobrescribir: bool = False


class ConflictosResponse(BaseModel):
    mensajeria: str
    cambiarian: List[str]


class AsignacionResponse(BaseModel):
    mensajeria: str
    asignadas: List[str]
    conservadas: List[str]
    sin_etiqueta: List[str]


def _mensajeria_del_preset(db: Session, preset_id: int) -> Logistica:
    """The active mensajería of a shared Etiquetas ML preset: 404 for any other preset, 422 when it has none."""
    preset = db.get(MlPublicacionesPreset, preset_id)
    if preset is None or preset.vista != VISTA_PRESETS or preset.usuario_id is not None:
        raise HTTPException(status_code=404, detail="Preset no encontrado")
    valor = ((preset.payload or {}).get("params") or {}).get("mensajeria", "")
    if not ENTERO.fullmatch(str(valor)):
        raise HTTPException(status_code=422, detail="El preset no tiene mensajería")
    logistica = db.query(Logistica).filter(Logistica.id == int(valor), Logistica.activa.is_(True)).first()
    if logistica is None:
        raise HTTPException(status_code=422, detail="La mensajería del preset no existe o está inactiva")
    return logistica


def _de_la_pestana(db: Session, shipment_ids: List[str]) -> tuple[List[str], List[str]]:
    """Split the ids into this tab's shipments (printable or printed at ML) and the rest."""
    numericos = [int(sid) for sid in set(shipment_ids) if ENTERO.fullmatch(sid)]
    validos = {str(e.shipment_id) for e in servicio.envios_imprimibles(db, True, numericos)} if numericos else set()
    return sorted(validos), sorted(set(shipment_ids) - validos)


def _etiquetas(db: Session, shipment_ids: List[str], bloquear: bool = False) -> List[EtiquetaEnvio]:
    q = db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id.in_(set(shipment_ids)))
    if bloquear:
        # `of`: the row loads its logística, transporte and operador by outer join, which FOR UPDATE cannot lock.
        q = q.with_for_update(of=EtiquetaEnvio)
    return q.order_by(EtiquetaEnvio.shipping_id).all()


@router.post("/preparacion/etiquetas-ml/mensajeria/conflictos", response_model=ConflictosResponse)
def conflictos_mensajeria(
    body: ConflictosRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
) -> ConflictosResponse:
    """The shipments that already have a different mensajería: assigning the preset's would change them."""
    _exigir(db, current_user, PERMISO_TAB)
    logistica = _mensajeria_del_preset(db, body.preset_id)
    validos, _ = _de_la_pestana(db, body.shipment_ids)
    cambiarian = [
        e.shipping_id for e in _etiquetas(db, validos) if e.logistica_id is not None and e.logistica_id != logistica.id
    ]
    return ConflictosResponse(mensajeria=logistica.nombre, cambiarian=cambiarian)


@router.post("/preparacion/etiquetas-ml/mensajeria", response_model=AsignacionResponse)
def asignar_mensajeria(
    body: AsignacionRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
) -> AsignacionResponse:
    """Assign the preset's mensajería to the shipments of one print batch of the caller: 404 for an unknown, used or
    another user's batch, 410 for an expired one. Single-use: the batch is deleted with the assignment. A shipment
    with another mensajería keeps it unless `sobrescribir`; one not loaded in Envíos Flex (a colecta, or the auto-load
    off) has nothing to assign."""
    _exigir(db, current_user, PERMISO_TAB)
    if body.sobrescribir:
        _exigir(db, current_user, PERMISO_ASIGNAR)
    logistica = _mensajeria_del_preset(db, body.preset_id)
    lote = (
        db.query(PreparacionImpresionLote)
        .filter(PreparacionImpresionLote.id == body.lote_id, PreparacionImpresionLote.usuario_id == current_user.id)
        .with_for_update()
        .first()
    )
    if lote is None:
        raise HTTPException(status_code=404, detail="Lote de impresión no encontrado o ya usado")
    if lote.expira_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="El lote de impresión venció: volvé a imprimir para asignar")
    impresos = sorted(set(lote.shipment_ids))
    etiquetas = _etiquetas(db, impresos, bloquear=True)
    marcar_origen_logistica(db, "impresion", usuario_id=current_user.id)
    asignadas: List[str] = []
    conservadas: List[str] = []
    for etiqueta in etiquetas:
        if etiqueta.logistica_id not in (None, logistica.id) and not body.sobrescribir:
            conservadas.append(etiqueta.shipping_id)
            continue
        etiqueta.logistica_id = logistica.id
        asignadas.append(etiqueta.shipping_id)
    encontradas = {e.shipping_id for e in etiquetas}
    sin_etiqueta = [sid for sid in impresos if sid not in encontradas]
    db.delete(lote)
    db.commit()
    if asignadas:
        sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    return AsignacionResponse(
        mensajeria=logistica.nombre, asignadas=asignadas, conservadas=conservadas, sin_etiqueta=sin_etiqueta
    )


# ── "¿Para cuándo?": fecha de envío al imprimir (etiquetas-fecha-lote S2-S4) ──
#
# Every print asks for the shipping date (Hoy, Mañana or a picked day). It goes, once the labels are out, to the
# shipments that print loaded into Envíos Flex and to no other: the print batch remembers them (`pendientes_fecha`),
# the client sends only the batch id. A reprint loads nothing, so its shipments keep the date of their first print.
# One assignment per batch (the list empties), which leaves the batch for the mensajería. Same permission as printing.


class FechaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lote_id: uuid.UUID
    fecha_envio: date


class FechaResponse(BaseModel):
    fecha_envio: date
    asignadas: List[str]


@router.post("/preparacion/etiquetas-ml/fecha", response_model=FechaResponse)
def asignar_fecha(
    body: FechaRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
) -> FechaResponse:
    """Write the chosen shipping date on the shipments one print batch of the caller loaded: 404 for an unknown or
    another user's batch, 410 for an expired one, 422 for a day before today. Audited per shipment."""
    _exigir(db, current_user, PERMISO_TAB)
    # The business day in Argentina, whatever the server's clock zone: "Hoy" in the browser is never in the past.
    if body.fecha_envio < datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date():
        raise HTTPException(status_code=422, detail="La fecha de envío no puede ser anterior a hoy")
    lote = (
        db.query(PreparacionImpresionLote)
        .filter(PreparacionImpresionLote.id == body.lote_id, PreparacionImpresionLote.usuario_id == current_user.id)
        .with_for_update()
        .first()
    )
    if lote is None:
        raise HTTPException(status_code=404, detail="Lote de impresión no encontrado o ya usado")
    if lote.expira_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="El lote de impresión venció: la fecha quedó en hoy")
    etiquetas = _etiquetas(db, sorted(set(lote.pendientes_fecha or [])), bloquear=True)
    ahora = datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like the audit column's default
    for etiqueta in etiquetas:
        # One audit row per shipment, on the shipment: who, when, from which print, and the date it had.
        db.add(
            Auditoria(
                usuario_id=current_user.id,
                tipo_accion=TipoAccion.ETIQUETAS_FECHA_IMPRESION,
                entidad_tipo=ENTIDAD_ETIQUETA_ENVIO,
                entidad_id=int(etiqueta.shipping_id) if ENTERO.fullmatch(etiqueta.shipping_id) else None,
                valores_anteriores={"fecha_envio": etiqueta.fecha_envio.isoformat()},
                valores_nuevos={
                    "fecha_envio": body.fecha_envio.isoformat(),
                    "origen": "impresion",
                    "lote_id": str(lote.id),
                },
                fecha=ahora,
            )
        )
        etiqueta.fecha_envio = body.fecha_envio
    asignadas = [e.shipping_id for e in etiquetas]
    lote.pendientes_fecha = []
    db.commit()
    if asignadas:
        sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    return FechaResponse(fecha_envio=body.fecha_envio, asignadas=asignadas)


# ── Config Operaciones → Tamaños de bulto ──────────────────────────────────


class TamanosBulto(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chico_max_volumen_cm3: Decimal = Field(..., gt=0)
    chico_max_peso_kg: Decimal = Field(..., gt=0)
    mediano_max_volumen_cm3: Decimal = Field(..., gt=0)
    mediano_max_peso_kg: Decimal = Field(..., gt=0)
    grande_lado_cm: Decimal = Field(..., gt=0)
    auto_cargar: bool

    @model_validator(mode="after")
    def _mediano_sobre_chico(self):
        if (
            self.mediano_max_volumen_cm3 < self.chico_max_volumen_cm3
            or self.mediano_max_peso_kg < self.chico_max_peso_kg
        ):
            raise ValueError("Los cortes de mediano no pueden ser menores que los de chico")
        return self


class TamanosBultoResponse(TamanosBulto):
    updated_at: Optional[datetime] = None
    tamanos: List[str] = list(TAMANOS)


def _como_dict(config) -> dict:
    return {
        k: (float(v) if isinstance(v, Decimal) else v)
        for k, v in TamanosBulto.model_validate(config).model_dump().items()
    }


@router.get("/config-operaciones/tamanos-bulto", response_model=TamanosBultoResponse)
def obtener_tamanos_bulto(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    _exigir(db, current_user, PERMISO_CONFIG)
    return servicio.cargar_config(db)


@router.put("/config-operaciones/tamanos-bulto", response_model=TamanosBultoResponse)
def guardar_tamanos_bulto(
    body: TamanosBulto, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    _exigir(db, current_user, PERMISO_CONFIG)
    config = servicio.cargar_config(db)
    antes = _como_dict(config)
    for campo, valor in body.model_dump().items():
        setattr(config, campo, valor)
    config.updated_by_id = current_user.id
    db.flush()
    despues = _como_dict(config)
    if despues != antes:
        db.add(PreparacionEtiquetasConfigHistorial(usuario_id=current_user.id, antes=antes, despues=despues))
    db.commit()
    db.refresh(config)
    return config
