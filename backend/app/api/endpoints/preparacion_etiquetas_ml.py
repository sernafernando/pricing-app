"""Preparación → Etiquetas ML: print ML shipping labels grouped by parcel size and product.

- GET  /preparacion/etiquetas-ml           printable Flex/Turbo/Colecta shipments with products, units and size
- POST /preparacion/etiquetas-ml/imprimir  ZPL of the chosen shipments; when the switch is on, the printed labels are
                                           registered in Envíos Flex / a colecta lote exactly as an upload would
- GET/PUT /config-operaciones/tamanos-bulto  size cutoffs and the switch (Config Operaciones, audited)
"""

import logging
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional

import anyio
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.endpoints.etiquetas_colecta import _resolver_colecta, registrar_zpl_colecta
from app.api.endpoints.etiquetas_upload import registrar_zpl_flex
from app.core.database import get_db
from app.core.sse import sse_publish_bg
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfigHistorial
from app.models.usuario import Usuario
from app.services import ml_webhook_service
from app.services.etiqueta_enrichment_service import enriquecer_etiquetas_sync
from app.services.permisos_service import verificar_permiso
from app.services.preparacion_etiquetas import envios as servicio
from app.services.preparacion_etiquetas.clasificacion import TAMANOS

router = APIRouter()
logger = logging.getLogger(__name__)

PERMISO_TAB = "preparacion.etiquetas_ml"
PERMISO_CARGA = "envios_flex.subir_etiquetas"
PERMISO_CONFIG = "envios_flex.config"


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


@router.get("/preparacion/etiquetas-ml", response_model=List[EnvioEtiqueta])
def listar_etiquetas_ml(
    tipo: Optional[Literal["flex", "turbo", "colecta"]] = Query(None),
    tamano: Optional[Literal["chico", "mediano", "grande", "sin_medidas"]] = Query(None),
    incluir_impresos: bool = Query(False, description="También los ya impresos, para reimprimir"),
    domicilio: Optional[Literal["comercial", "particular", "sin_dato"]] = Query(None),
    zona: Optional[Literal["caba", "cordon_1", "cordon_2", "cordon_3", "interior"]] = Query(
        None, description="Cordón del CP; solo Flex y Turbo tienen zona"
    ),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Printable ML labels, filterable by method, size, address type and (Flex/Turbo) zone."""
    _exigir(db, current_user, PERMISO_TAB)
    return servicio.listar(db, tipo, tamano, incluir_impresos, domicilio, zona)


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

    # Same follow-ups as the manual uploads: give the connection back before the background enrichment, which
    # FastAPI runs before closing the request's session.
    db.close()
    if nuevos_flex:
        background_tasks.add_task(enriquecer_etiquetas_sync, nuevos_flex)
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    if impresion.zpl_colecta:
        sse_publish_bg("colectas:changed", {"hint": "reload"})
    return respuesta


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
