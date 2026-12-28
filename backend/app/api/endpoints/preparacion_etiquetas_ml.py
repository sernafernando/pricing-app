"""Preparación → Etiquetas ML: print ML shipping labels grouped by parcel size and product.

- GET  /preparacion/etiquetas-ml           printable Flex/Turbo/Colecta shipments with products, units and size
- GET  /preparacion/etiquetas-ml/proximo-dia  "Ver etiquetas de mañana": the next dispatch day with labels, how many
- POST /preparacion/etiquetas-ml/imprimir  ZPL of the chosen shipments of ONE shipping type; each shipment is claimed
                                           before the ML download so it never prints twice by accident (only an
                                           explicit reprint does), and every print is logged; when the switch is on,
                                           the printed labels are registered in Envíos Flex / a colecta lote exactly
                                           as an upload would
- GET  /preparacion/etiquetas-ml/impresiones[/{id}]  the print log: who printed, when, with which filters, what
- POST /preparacion/etiquetas-ml/mensajeria[/conflictos]  the mensajería of the active preset, assigned to the printed
                                           shipments once their labels are out (etiquetas-presets-mensajeria S6)
- POST /preparacion/etiquetas-ml/copias    the kept copy of printed labels, to download (every print keeps one)
- GET/PUT /config-operaciones/tamanos-bulto  size cutoffs, the switch and the days a copy is kept (audited)
"""

import json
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
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.endpoints.etiquetas_colecta import _resolver_colecta, registrar_zpl_colecta
from app.api.endpoints.etiquetas_upload import registrar_zpl_flex
from app.core.constants import BUSINESS_TIMEZONE
from app.core.database import get_db
from app.core.sse import sse_publish_bg
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.ml_publicaciones_preset import MlPublicacionesPreset
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfigHistorial
from app.models.preparacion_impresion import PreparacionImpresion
from app.models.preparacion_impresion_lote import PreparacionImpresionLote
from app.models.usuario import Usuario
from app.services import ml_webhook_service
from app.services.etiqueta_enrichment_service import enriquecer_etiquetas_sync
from app.services.etiquetas import zonas_apagadas
from app.services.etiquetas.logistica_historial_origen import marcar_origen_logistica
from app.services.ml_orders_ingestion import shipment_refresh
from app.services.permisos_service import verificar_permiso
from app.services.preparacion_etiquetas import copias
from app.services.preparacion_etiquetas import envios as servicio
from app.services.preparacion_etiquetas import impresiones as log_impresiones
from app.services.preparacion_etiquetas import reimpresion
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
    # Only found by number (`buscar`): ML does not have it ready to ship anymore, and a print uses our copy.
    fuera: Optional[Literal["despachado", "cancelado"]] = None
    # Only when `impreso`: the shipping date its first print registered (Envíos Flex for Flex/Turbo, its colecta's
    # date for Colecta), the one a reprint keeps; None when it was never loaded.
    fecha_envio_original: Optional[date] = None
    fecha: Optional[datetime] = None
    # The Argentine day ML expects it dispatched (today, or earlier when late); None = "sin fecha de despacho".
    fecha_despacho: Optional[date] = None
    # Only in the list of a later day: ML has not enabled its label yet, and the day it says it will.
    sin_habilitar: bool = False
    habilita_el: Optional[date] = None
    # The name of its zone, when the chosen mensajería does not do it: listed apart and not printed with it.
    fuera_de_zona: Optional[str] = None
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
    buscar: Optional[str] = Query(
        None, max_length=2000, description="Números de envío: solo esos, también los ya despachados con copia guardada"
    ),
    fecha_despacho: Optional[date] = Query(
        None,
        description="Solo las que se despachan ese día (ver etiquetas de mañana); sin fecha, las de hoy y atrasadas",
    ),
    logistica_id: Optional[int] = Query(
        None, description="Mensajería elegida: marca los envíos de zonas que no hace (fuera_de_zona)"
    ),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Printable ML labels, filterable by method, size, address type, (Flex/Turbo) zone and ML sale price; the
    shipments without a price stay with the price filter on. `buscar` wins over every filter but the method and the
    day of the list."""
    _exigir(db, current_user, PERMISO_TAB)
    numeros = None if buscar is None else [int(n) for n in re.findall(r"[0-9]+", buscar) if len(n) <= 18]
    return servicio.listar(
        db,
        tipo,
        tamano,
        incluir_impresos,
        domicilio,
        zona,
        precio_min,
        precio_max,
        numeros,
        fecha_despacho,
        logistica_id,
    )


class ProximoDia(BaseModel):
    fecha: date
    para_imprimir: int
    # Printed from here or on ML's site.
    impresas: int
    # ML has not enabled their label yet.
    sin_habilitar: int


@router.get("/preparacion/etiquetas-ml/proximo-dia", response_model=ProximoDia)
def proximo_dia_etiquetas_ml(
    tipo: Optional[Literal["flex", "turbo", "colecta"]] = Query(None),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> dict:
    """The next dispatch day after today with labels of this type, and how many there are, for the button that shows
    them. Tomorrow, in zero, when there is none."""
    _exigir(db, current_user, PERMISO_TAB)
    return servicio.proximo_dia(db, tipo)


def _hoy() -> date:
    """The business day in Argentina, whatever the server's clock zone."""
    return datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()


# The tab filters and preset are stored verbatim in the print log: enough for every filter, never an unbounded blob.
FILTROS_MAX_BYTES = 4000
YA_IMPRESA = "Ya impresa: para volver a imprimirla usá Reimprimir"
YA_IMPRESA_ML = "Ya impresa desde ML: para volver a imprimirla usá Reimprimir"
# Longest the print waits for ML's live state of the asked shipments before deciding.
LECTURA_ML_SEGUNDOS = 45.0
# A shipment ML did not answer (or answered 429) is asked again after each of these waits, within LECTURA_ML_SEGUNDOS.
ESPERAS_LECTURA_ML = (1.0, 2.0, 4.0, 8.0)


class ImprimirRequest(BaseModel):
    shipment_ids: List[str] = Field(..., min_length=1, max_length=500)
    # "¿Para cuándo?" (etiquetas-fecha-lote S2/S2c): the shipping date the auto-load registers the labels with, exactly
    # as the manual uploads take it (Envíos Flex's fecha_envio, the colecta of that day). Missing = today, as before.
    fecha_envio: Optional[date] = None
    # The dispatch day of the list it is printed from ("Ver etiquetas de mañana"); missing = today's list. A shipment of
    # another day is refused, whatever the screen sent: today's batch never takes tomorrow's, nor the other way round.
    fecha_despacho: Optional[date] = None
    # The chosen mensajería: a shipment of a zone it does not do is refused, whatever the screen sent.
    logistica_id: Optional[int] = None
    # Of those, the ones the person accepted ("Asignar igual").
    asignar_igual: List[str] = Field(default_factory=list, max_length=500)
    # One shipping type per print (S4): "Todos" can list but never print; every shipment must be of this type.
    tipo: Literal["flex", "turbo", "colecta"]
    modo: Literal["lote", "seleccion", "individual"]
    # Explicit reprint (S2): prints shipments already printed and is logged as such; without it they are refused.
    reimpresion: bool = False
    # The exact tab filters and preset the client printed with (S3), stored as sent.
    filtros: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def _no_en_el_pasado(self):
        if self.fecha_envio is not None and self.fecha_envio < _hoy():
            raise ValueError("La fecha de envío no puede ser anterior a hoy")
        return self

    @model_validator(mode="after")
    def _filtros_acotados(self):
        if len(json.dumps(self.filtros, default=str).encode()) > FILTROS_MAX_BYTES:
            raise ValueError("Los filtros de la impresión son demasiado grandes")
        return self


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
    # The print log entry of this request (S3).
    impresion_id: Optional[uuid.UUID] = None
    # Asked shipments refused because they were already printed (S2): print them again only with `reimpresion`.
    ya_impresos: List[str] = []
    # Shipments that failed only because ML was saturated or down, after the automatic retries: the client offers ONE
    # "reintentar las que fallaron" for exactly these (their claims were released).
    reintentar: List[str] = []
    # Reprinted from our copy: ML was not asked for their label.
    copias: List[str] = []


# How long a print batch can still receive the preset's mensajería: enough to accept Browser Print's popup and retry.
LOTE_VIGENCIA = timedelta(minutes=15)


def _leer_en_ml(db: Session, shipment_ids: List[str]) -> dict[str, dict]:
    """ML's state of each asked shipment our copy still has pending, as the print decides on it.

    Every `shipments` webhook makes the activity drain re-read that shipment from ML within seconds (18/12: 3-5 s,
    none behind). So our row is trusted when it was read after ML's last notification about it
    (`last_synced_at >= notified_at`) and the drain is healthy (`shipment_refresh.drain_al_dia`). Only the rest is asked
    live (GET /shipments, read only, a few at a time, retried after each of `ESPERAS_LECTURA_ML` while ML does not
    answer or answers 429, within `LECTURA_ML_SEGUNDOS`) and stored, so the list heals: what ML still did not answer is
    missing, and is not printed (`servicio.SIN_CONFIRMAR`) unless it is an explicit reprint. A shipment our copy has
    printed or not ready is refused anyway and never asked. The session gives its connection back before ML answers."""
    ids = [int(s) for s in dict.fromkeys(str(x) for x in shipment_ids) if s.isascii() and s.isdigit()]
    pendientes = servicio.envios_imprimibles(db, False, ids)
    al_dia = shipment_refresh.drain_al_dia(db, datetime.now(timezone.utc))
    confiables = {
        str(e.shipment_id): {"status": e.status, "substatus": e.substatus}
        for e in pendientes
        if al_dia and (e.notified_at is None or e.last_synced_at >= e.notified_at)
    }
    ids = [e.shipment_id for e in pendientes if str(e.shipment_id) not in confiables]
    db.commit()
    if not ids:
        return confiables
    en_ml = anyio.from_thread.run(
        shipment_refresh.fetch_shipments, ids, LECTURA_ML_SEGUNDOS, ESPERAS_LECTURA_ML
    ).payloads
    if en_ml:
        # Storing only heals the list; deciding what to print needs only ML's answer, so a failed write never fails it.
        try:
            shipment_refresh.store_shipments(db, en_ml)
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.warning("Etiquetas ML: no se pudo guardar el estado de ML de %s", list(en_ml), exc_info=True)
    return {**confiables, **{str(sid): envio for sid, envio in en_ml.items()}}


def _estado_de_copias(db: Session, shipment_ids: List[str]) -> reimpresion.Estado:
    """Which copies may come out, for Reimprimir and Descargar: never a cancelled one (`reimpresion`)."""
    actual = reimpresion.estado(db, shipment_ids)
    if actual.sin_confirmar:
        db.commit()
        anyio.from_thread.run(reimpresion.confirmar, actual, LECTURA_ML_SEGUNDOS)
    return actual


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
    """Print the labels of one shipping type, never a label already printed unless it is an explicit reprint.

    1. Validate: the printable shipments; any of another type than `tipo` is a 422 and nothing is printed nor logged.
    2. One transaction, committed before ML: the print log row and a claim per shipment (`log_impresiones.reclamar`,
       guarded by a unique index, so two users or two clicks cannot both print one). Without `reimpresion`, the
       shipments ML already marked printed or that another print claimed are refused (`ya_impresos`, `errores`).
    3. Download from ML what was claimed, refreshing this print's claims before every ML call (a live print never
       looks abandoned) and skipping any claim it lost. If ML raises, its own pending claims are released and the
       error surfaces.
    4. One short transaction: what ML returned and this print still owns is `impreso`, the rest of its claims is
       released, the log keeps what it printed. A label whose claim was lost meanwhile is removed from the ZPL and
       reported (`ya_impresos`, `errores`): it is never delivered twice, nor loaded nor put in the lote.
       "impreso" = the label bytes were delivered to the client; the Zebra prints in the browser afterwards, and if it
       fails the user reprints (confirmed and logged with `reimpresion = true`).

    Sync endpoint (threadpool): the ML calls run through `anyio.from_thread` after the session gave its connection
    back, so a slow ML never holds a pool connection nor blocks the event loop."""
    _exigir(db, current_user, PERMISO_TAB)
    auto_cargar = bool(servicio.cargar_config(db).auto_cargar)
    puede_cargar = verificar_permiso(db, current_user, PERMISO_CARGA)
    # Only ML's own answer clears a label to print; an explicit reprint does not need it.
    # A reprint uses our copy first, and ML is not asked about what has one (`reimpresion`).
    guardadas = _estado_de_copias(db, body.shipment_ids) if body.reimpresion else reimpresion.Estado()
    en_ml = _leer_en_ml(db, [sid for sid in body.shipment_ids if sid not in guardadas.con_copia | guardadas.cancelados])
    pedido = servicio.validar_pedido(
        db,
        body.shipment_ids,
        en_ml,
        exigir_ml=not body.reimpresion,
        fecha_despacho=body.fecha_despacho,
        logistica_id=body.logistica_id,
        asignar_igual=body.asignar_igual,
    )
    # Read before anything is claimed: if this fails, nothing stays reserved.
    etiquetas_copia = reimpresion.sumar_copias(db, pedido, guardadas) if body.reimpresion else {}
    de_copia = list(etiquetas_copia)
    otro_tipo = [f"{sid} ({pedido.tipos[sid]})" for sid in pedido.validos + de_copia if pedido.tipos[sid] != body.tipo]
    if otro_tipo:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"No se pueden mezclar tipos de envío: {', '.join(otro_tipo)}. Elegí solo {body.tipo}.",
        )

    log = PreparacionImpresion(
        id=uuid.uuid4(),
        usuario_id=current_user.id,
        modo=body.modo,
        reimpresion=body.reimpresion,
        tipo=body.tipo,
        filtros=body.filtros,
        fecha_envio=body.fecha_envio,
        shipment_ids=pedido.pedidos,
        impresos=[],
    )
    db.add(log)
    db.flush()
    candidatos = (
        pedido.validos + de_copia if body.reimpresion else [s for s in pedido.validos if s not in pedido.impresos_ml]
    )
    reclamados = log_impresiones.reclamar(db, log.id, candidatos, body.reimpresion)
    ya_impresos = [sid for sid in pedido.validos if sid not in reclamados]
    impresion_id = log.id
    db.commit()

    # Heartbeat before every ML call, in its own short transaction: the download holds no session.
    engine = db.get_bind()

    def _renovar() -> set[str]:
        with Session(bind=engine) as corta:
            vigentes = log_impresiones.renovar(corta, impresion_id)
            corta.commit()
        return vigentes

    async def latido() -> set[str]:
        return await anyio.to_thread.run_sync(_renovar)

    try:
        impresion = anyio.from_thread.run(
            servicio.descargar_etiquetas,
            [sid for sid in reclamados if sid not in de_copia],
            pedido.familia,
            ml_webhook_service.fetch_shipment_labels_zpl,
            latido,
        )
    except Exception:
        db.rollback()
        log_impresiones.liberar(db, impresion_id)
        db.commit()
        raise
    impresion.usar_copias({sid: zpl for sid, zpl in etiquetas_copia.items() if sid in reclamados}, pedido.familia)
    # Refused for good, with a copy nobody could say is not of a cancelled shipment: it stays put.
    for e in impresion.errores:
        if e["shipment_id"] in guardadas.sin_confirmar and e["shipment_id"] not in impresion.reintentables:
            e["error"] = reimpresion.SIN_CONFIRMAR
    # Only what this print still owns is delivered: a label whose claim it lost is dropped from the ZPL.
    perdidos = log_impresiones.cerrar(db, log, impresion.impresos)
    db.commit()
    impresion.quitar(perdidos, servicio.PERDIDA)
    if impresion.impresos:
        copias.guardar_impresas(engine, impresion.partes, impresion.impresos)
    # ML marks printed every downloaded label, ours too: "desde ML" only for one no print of ours ever claimed.
    de_pricing = log_impresiones.reclamados_de(db, ya_impresos)
    desde_ml = {sid for sid in pedido.impresos_ml if sid not in de_pricing}
    rechazados = [
        {"shipment_id": sid, "error": YA_IMPRESA_ML if sid in desde_ml else YA_IMPRESA} for sid in ya_impresos
    ]
    ya_impresos += [sid for sid in impresion.perdidos if sid not in ya_impresos]

    respuesta = ImprimirResponse(
        zpl="\n".join(impresion.partes),
        impresos=impresion.impresos,
        errores=pedido.errores + rechazados + impresion.errores,
        carga_activa=auto_cargar,
        impresion_id=impresion_id,
        ya_impresos=ya_impresos,
        reintentar=[e["shipment_id"] for e in pedido.errores if e["error"] == servicio.SIN_CONFIRMAR]
        + [sid for sid in impresion.reintentables if sid not in impresion.impresos],
        copias=[sid for sid in impresion.copias if sid in impresion.impresos],
    )
    if impresion.impresos:
        respuesta.lote_id = _registrar_lote(db, current_user.id, impresion.impresos)
    if not auto_cargar or not impresion.impresos:
        return respuesta
    if not puede_cargar:
        respuesta.carga_omitida = f"Se imprimió pero no se cargó: falta el permiso {PERMISO_CARGA}"
        return respuesta

    nombre = f"impresion-preparacion-{datetime.now():%Y%m%d-%H%M%S}.txt"
    # Same registration as the manual uploads, with their date: a duplicate (a reprint) keeps the one it has. No date:
    # the business day in Argentina, never the server clock's (at 01:30 UTC it is still the previous day there).
    fecha_envio = body.fecha_envio or _hoy()
    nuevos_flex: List[str] = []
    try:
        if impresion.zpl_flex:
            registro = registrar_zpl_flex(db, "\n".join(impresion.zpl_flex), nombre, fecha_envio)
            respuesta.flex = CargaResultado(
                nuevas=registro.nuevas, duplicadas=registro.duplicadas, errores=registro.errores
            )
            nuevos_flex = registro.nuevos_shipping_ids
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
            colecta = _resolver_colecta(db, None, fecha_envio, None)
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
            "Volvé a imprimirlas con Reimprimir para cargarlas."
        )
        return respuesta

    # Same follow-ups as the manual uploads: give the connection back before the background enrichment, which
    # FastAPI runs before closing the request's session.
    db.close()
    if nuevos_flex:
        background_tasks.add_task(enriquecer_etiquetas_sync, nuevos_flex)
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    if impresion.zpl_colecta:
        sse_publish_bg("colectas:changed", {"hint": "reload"})
    return respuesta


# ── Copia de las etiquetas impresas ────────────────────────────────────────


class CopiasRequest(BaseModel):
    shipment_ids: List[str] = Field(..., min_length=1, max_length=500)


class CopiasResponse(BaseModel):
    zpl: str
    encontradas: List[str]
    # Never printed from here, or printed longer ago than the days a copy is kept.
    sin_copia: List[str]
    # Left out: cancelled, or nobody could say whether they are.
    canceladas: List[str]
    sin_confirmar: List[str]


@router.post("/preparacion/etiquetas-ml/copias", response_model=CopiasResponse)
def descargar_copias(
    body: CopiasRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
) -> CopiasResponse:
    """The kept labels of these shipments, one after the other as they were printed, and which have none.
    Nothing is printed nor asked to ML for the label. A cancelled shipment is left out, by the same rule as Reimprimir
    (owner, 28/12). It takes the permission that prints: a label has the buyer's name and address."""
    _exigir(db, current_user, PERMISO_TAB)
    pedidas = list(dict.fromkeys(body.shipment_ids))
    actual = _estado_de_copias(db, pedidas)
    afuera = actual.cancelados | actual.sin_confirmar
    # Only what the rule lets out: a copy it could not look up is not downloaded.
    guardadas = copias.leer(db, [sid for sid in pedidas if sid in actual.sirven])
    return CopiasResponse(
        zpl="".join(guardadas.values()),
        encontradas=list(guardadas),
        sin_copia=[sid for sid in pedidas if sid not in guardadas and sid not in afuera],
        canceladas=[sid for sid in pedidas if sid in actual.cancelados],
        sin_confirmar=[sid for sid in pedidas if sid in actual.sin_confirmar],
    )


# ── Historial de impresiones (etiquetas-preset-log-duplicada S3) ───────────


class UsuarioImpresion(BaseModel):
    id: int
    nombre: Optional[str] = None


class ImpresionResumen(BaseModel):
    id: uuid.UUID
    usuario: UsuarioImpresion
    created_at: datetime
    modo: str
    reimpresion: bool
    tipo: str
    filtros: dict
    fecha_envio: Optional[date] = None
    # How many labels ML printed, and how many shipments were asked.
    cantidad: int
    pedidos: int


class EnvioImpreso(BaseModel):
    shipment_id: str
    # ML returned its label (the bytes reached the client).
    impreso: bool
    reimpresion: bool


class ImpresionDetalle(ImpresionResumen):
    envios: List[EnvioImpreso]


@router.get("/preparacion/etiquetas-ml/impresiones", response_model=List[ImpresionResumen])
def listar_impresiones(
    usuario_id: Optional[int] = Query(None, description="Solo las impresiones de este usuario"),
    desde: Optional[date] = Query(None, description="Desde este día (Argentina), inclusive"),
    hasta: Optional[date] = Query(None, description="Hasta este día (Argentina), inclusive"),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> List[dict]:
    """The print log of the tab, newest first: who printed, when, mode, reprint, type, the exact filters and preset,
    the date chosen in the modal, and how many labels ML printed out of how many asked. Refused attempts (every
    shipment already printed) are logged too, with `cantidad` 0."""
    _exigir(db, current_user, PERMISO_TAB)
    return log_impresiones.listar(db, usuario_id, desde, hasta, limit)


@router.get("/preparacion/etiquetas-ml/impresiones/{impresion_id}", response_model=ImpresionDetalle)
def detalle_impresion(
    impresion_id: uuid.UUID, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
) -> dict:
    """One print of the log with each asked shipment and whether ML printed its label; 404 when it does not exist."""
    _exigir(db, current_user, PERMISO_TAB)
    detalle = log_impresiones.detalle(db, impresion_id)
    if detalle is None:
        raise HTTPException(status_code=404, detail="Impresión no encontrada")
    return detalle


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
    # Of the batch, the ones of a zone the mensajería does not do that the person accepted.
    asignar_igual: List[str] = Field(default_factory=list, max_length=500)


class ConflictosResponse(BaseModel):
    mensajeria: str
    cambiarian: List[str]


class AsignacionResponse(BaseModel):
    mensajeria: str
    asignadas: List[str]
    conservadas: List[str]
    sin_etiqueta: List[str]
    # Of a zone this mensajería does not do: not assigned.
    fuera_de_zona: List[str] = []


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
    # The print already refused them for the mensajería on screen; this one is the preset's, as it is saved now.
    nuevas = [
        e.shipping_id for e in etiquetas if e.logistica_id != logistica.id and e.shipping_id not in body.asignar_igual
    ]
    afuera = zonas_apagadas.etiquetas_fuera_de_zona(db, logistica.id, nuevas)
    for etiqueta in etiquetas:
        if etiqueta.shipping_id in afuera:
            continue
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
        mensajeria=logistica.nombre,
        asignadas=asignadas,
        conservadas=conservadas,
        sin_etiqueta=sin_etiqueta,
        fuera_de_zona=sorted(afuera),
    )


# ── Config Operaciones → Tamaños de bulto ──────────────────────────────────


class TamanosBulto(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chico_max_volumen_cm3: Decimal = Field(..., gt=0)
    chico_max_peso_kg: Decimal = Field(..., gt=0)
    mediano_max_volumen_cm3: Decimal = Field(..., gt=0)
    mediano_max_peso_kg: Decimal = Field(..., gt=0)
    grande_lado_cm: Decimal = Field(..., gt=0)
    auto_cargar: bool
    # Days the copy of a printed label is kept. A page opened before it existed does not send it: it stays as it was.
    dias_copia: int = Field(7, ge=1, le=365)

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
    for campo, valor in body.model_dump(exclude_unset=True).items():
        setattr(config, campo, valor)
    config.updated_by_id = current_user.id
    db.flush()
    despues = _como_dict(config)
    if despues != antes:
        db.add(PreparacionEtiquetasConfigHistorial(usuario_id=current_user.id, antes=antes, despues=despues))
    db.commit()
    db.refresh(config)
    return config
