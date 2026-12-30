import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field
from typing import Optional
from datetime import UTC, datetime
from app.api.costos_tp import costos_tp_ask
from app.api.deps import get_current_user, require_algun_permiso
from app.core.database import get_db
from app.services.envio_real_service import resolver_costo_envio
from app.services.precio_variantes_envio import calcular_variantes_envio
from app.services.recalcular_markups_service import limpio_y_markup
from app.services.web_transferencia import MOTIVO_CLASICA, recalcular_tras_cambio_de_precio
from app.models.clasica_auto_delete import SOURCE_MANUAL
from app.services.clasica_auto_delete import delete_clasica_prices
from app.schemas.pricing_variantes_envio import VariantesEnvioResponse

logger = logging.getLogger(__name__)
from app.models.producto import ProductoERP, ProductoPricing, HistorialPrecio
from app.models.producto_precio_origen import upsert_origen_manual
from app.models.auditoria_precio import AuditoriaPrecio
from app.models.auditoria import Auditoria, TipoAccion
from app.models.usuario import Usuario
from app.services.costo_si.lote import FUENTE_COSTO_SI
from app.services.permisos_service import PermisosService
from app.services.precio_sobre_costo import (
    FUENTE_COSTO_TP,
    Alcance,
    SobreCosto,
    alcance,
    clasificar_en_masa,
    costo_para_calcular,
    exigir_confirmacion,
)
from app.services.pricing_calculator import (
    ContextoPricing,
    calcular_precio_producto,
    calcular_comision_ml_total,
    calcular_limpio,
    costo_ars_actual,
    costo_ars_y_fuente,
    costos_ars_actuales,
    markup_sobre_costo,
    pct,
    redondear,
    SIN_COSTO_ERROR,
    SIN_IVA_ERROR,
    obtener_tipo_cambio_actual,
    obtener_grupo_subcategoria,
    obtener_comision_base,
)


router = APIRouter()

# Permission sets mirror the frontend gates that expose each price-writing
# control, so enforcing them server-side does not break a flow the UI allows.
# Productos.jsx `puedeEditar` (inline clasica/cuota edits, pricing modal).
PERMISOS_EDITAR_PRODUCTOS = [
    "productos.editar_precio_clasica",
    "productos.editar_precio_cuotas",
    "productos.toggle_rebate",
    "productos.toggle_web_transferencia",
]
# Tienda.jsx `puedeEditar` (inline cuota edits, pricing modal).
PERMISOS_EDITAR_TIENDA = [
    "tienda.editar_precio_gremio",
    "tienda.editar_precio_web_transf",
    "productos.editar_precio_cuotas",
]
PERMISOS_EDITAR_PRODUCTOS_O_TIENDA = list(dict.fromkeys(PERMISOS_EDITAR_PRODUCTOS + PERMISOS_EDITAR_TIENDA))

# The price calculators (pricing modal, inline markup, Publicaciones ML's prices panel): Productos, Tienda and
# Publicaciones ML, plus whoever edits prices (the MCP write tools ask the markup through it).
PERMISOS_PRECIOS_CALCULO = list(
    dict.fromkeys(["productos.ver", "productos.ver_tienda", "ml_ops.ver"] + PERMISOS_EDITAR_PRODUCTOS_O_TIENDA)
)

# The ERP list cost (and a cost in pesos that falls back to it) is shown only with this permission; costo SI and the
# markups over it are for everyone (owner 09/12: "los vendedores deben ver el costo SI", #2519).
VER_COSTOS = "productos.ver_costos"


def _ve_costos(db: Session, user: Usuario) -> bool:
    return PermisosService(db).tiene_permiso(user, VER_COSTOS)


def _costo_expuesto(db: Session, user: Usuario, costo_ars: Optional[float], fuente: Optional[str]) -> Optional[float]:
    """The cost in pesos a response may show: a costo SI cost always; the list-cost fallback (fuente 'lista') only
    with `VER_COSTOS`, else None. The prices and markups are still computed with the real cost. A Costo TP was only
    read for a user who may see it."""
    if costo_ars is None or fuente in (FUENTE_COSTO_SI, FUENTE_COSTO_TP) or _ve_costos(db, user):
        return costo_ars
    return None


def _costo_para_calcular(
    db: Session, user: Usuario, item_id: int, tipo_cambio: Optional[float], sobre_costo: SobreCosto
) -> tuple[Optional[float], Optional[str]]:
    """`costo_para_calcular`, with the permission the Costo TP asks for (403 without it)."""
    if sobre_costo == "tp":
        costos_tp_ask(costos_tp=True, user=user, db=db)
    return costo_para_calcular(db, item_id, tipo_cambio, sobre_costo)


def _confirmar_alcance(db: Session, user: Usuario, movido: Alcance, confirmadas: int) -> None:
    """A save over the Costo TP: only for who may see it, and confirmed when another store's publications move."""
    costos_tp_ask(costos_tp=True, user=user, db=db)
    exigir_confirmacion(movido, confirmadas)


def _exigir_iva(producto: ProductoERP) -> None:
    """400 with the text the screens show when the product has no VAT: no markup, cuota or commission can be computed
    from a price without it. Called before anything is written; clearing a price does not need it."""
    if producto.iva is None:
        raise HTTPException(status_code=400, detail=SIN_IVA_ERROR)


def obtener_markup_adicional_cuotas(db: Session, constantes: Optional[dict] = None) -> float:
    """Obtiene el valor de markup adicional para cuotas desde pricing_constants (`constantes`: already read)."""
    from app.services.pricing_calculator import obtener_constantes_pricing

    if constantes is None:
        constantes = obtener_constantes_pricing(db)
    return constantes.get("markup_adicional_cuotas", 4.0)


def _registrar_cambio_precio_clasica(
    db: Session,
    *,
    pricing: ProductoPricing,
    item_id: int,
    usuario_id: int,
    precio_anterior: Optional[float],
    precio_nuevo: float,
    comentario: str,
    motivo: str,
) -> None:
    """Mismos rastros que set-rapido, sin commit: viven o mueren con el precio."""
    if getattr(pricing, "id", None) is None:
        db.flush()

    if precio_anterior != precio_nuevo:
        db.add(
            AuditoriaPrecio(
                producto_id=pricing.id,
                usuario_id=usuario_id,
                precio_anterior=precio_anterior,
                precio_contado_anterior=None,
                precio_nuevo=precio_nuevo,
                precio_contado_nuevo=None,
                comentario=comentario,
            )
        )
        db.add(
            Auditoria(
                item_id=item_id,
                usuario_id=usuario_id,
                tipo_accion=TipoAccion.MODIFICAR_PRECIO_CLASICA,
                valores_anteriores={"precio_lista_ml": float(precio_anterior) if precio_anterior is not None else None},
                valores_nuevos={"precio_lista_ml": float(precio_nuevo)},
            )
        )

    db.add(
        HistorialPrecio(
            producto_pricing_id=pricing.id,
            precio_anterior=precio_anterior,
            precio_nuevo=precio_nuevo,
            usuario_id=usuario_id,
            motivo=motivo,
        )
    )


class CalcularPorMarkupRequest(BaseModel):
    item_id: int
    pricelist_id: int
    markup_objetivo: float
    adicional_markup: Optional[float] = 4.0
    sobre_costo: SobreCosto = "si"


class CalcularPorPrecioRequest(BaseModel):
    item_id: int
    pricelist_id: int
    precio_manual: float


@router.post("/precios/calcular-por-markup", dependencies=[Depends(require_algun_permiso(PERMISOS_PRECIOS_CALCULO))])
def calcular_por_markup(
    request: CalcularPorMarkupRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """Dado un markup objetivo, calcula el precio necesario"""

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == request.item_id).first()

    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
        if not tipo_cambio:
            raise HTTPException(400, "No hay tipo de cambio disponible")

    costo_ars, fuente = _costo_para_calcular(db, current_user, producto.item_id, tipo_cambio, request.sobre_costo)
    costo_envio = resolver_costo_envio(db, producto)

    resultado = calcular_precio_producto(
        db=db,
        costo=costo_ars,
        moneda_costo="ARS",
        iva=producto.iva,
        envio=costo_envio,
        subcategoria_id=producto.subcategoria_id,
        pricelist_id=request.pricelist_id,
        markup_objetivo=request.markup_objetivo,
        tipo_cambio=tipo_cambio,
        adicional_markup=request.adicional_markup,
    )

    if "error" in resultado:
        raise HTTPException(400, resultado["error"])
    resultado["costo_ars"] = _costo_expuesto(db, current_user, resultado["costo_ars"], fuente)

    return {
        "modo": "por_markup",
        "item_id": request.item_id,
        "producto": {"descripcion": producto.descripcion, "marca": producto.marca, "categoria": producto.categoria},
        **resultado,
    }


@router.get("/precios/calcular-markup", dependencies=[Depends(require_algun_permiso(PERMISOS_PRECIOS_CALCULO))])
def calcular_markup_get(
    precio: float,
    item_id: Optional[int] = None,
    item_code: Optional[str] = None,
    pricelist_id: int = 4,
    sobre_costo: SobreCosto = "si",
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """
    Endpoint GET para calcular markup dado un precio.
    Accesible desde navegador:
    - Por item_id: /api/precios/calcular-markup?item_id=123&precio=150000
    - Por item_code (EAN): /api/precios/calcular-markup?item_code=7790001234567&precio=150000
    """
    if not item_id and not item_code:
        raise HTTPException(400, "Debe proporcionar item_id o item_code")

    if item_id:
        producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    else:
        producto = db.query(ProductoERP).filter(ProductoERP.codigo == item_code).first()

    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    _exigir_iva(producto)

    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
        if not tipo_cambio:
            raise HTTPException(400, "No hay tipo de cambio disponible")

    costo_ars, fuente = _costo_para_calcular(db, current_user, producto.item_id, tipo_cambio, sobre_costo)
    grupo_id = obtener_grupo_subcategoria(db, producto.subcategoria_id)
    comision_base = obtener_comision_base(db, pricelist_id, grupo_id)

    if comision_base is None:
        raise HTTPException(400, f"No hay comisión configurada para lista {pricelist_id}")

    costo_envio = resolver_costo_envio(db, producto)

    comisiones = calcular_comision_ml_total(precio, comision_base, producto.iva, db=db)
    limpio = calcular_limpio(precio, producto.iva, costo_envio, comisiones["comision_total"], db=db, grupo_id=grupo_id)
    markup_resultante = markup_sobre_costo(limpio, costo_ars)

    return {
        "item_id": producto.item_id,
        "item_code": producto.codigo,
        "descripcion": producto.descripcion,
        "precio": precio,
        "costo_ars": _costo_expuesto(db, current_user, redondear(costo_ars), fuente),
        "tipo_cambio": tipo_cambio,
        "comision_base_pct": comision_base,
        "comision_total": round(comisiones["comision_total"], 2),
        "limpio": round(limpio, 2),
        "markup": pct(markup_resultante),
    }


@router.get(
    "/precios/variantes-envio",
    dependencies=[Depends(require_algun_permiso(PERMISOS_PRECIOS_CALCULO))],
    response_model=VariantesEnvioResponse,
)
def variantes_envio(
    item_id: int,
    precio: float = Query(..., gt=0),
    pricelist_id: int = 4,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """
    Markup and profit of `precio` per active ML publication, each with its own shipping cost, plus a simple
    average, an average weighted by recent units sold, and today's MAX-based markup for `pricelist_id`.
    Read-only: it changes no stored markup.
    """
    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    _exigir_iva(producto)

    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
        if not tipo_cambio:
            raise HTTPException(400, "No hay tipo de cambio disponible")

    costo_ars, fuente = costo_ars_y_fuente(db, producto.item_id, tipo_cambio)
    if costo_ars is None:  # unknown cost (interfaz §7): no variant is priced from a made-up one
        raise HTTPException(400, SIN_COSTO_ERROR)
    resultado = calcular_variantes_envio(db, producto, precio, costo_ars, pricelist_actual=pricelist_id)
    return {
        "item_id": producto.item_id,
        "codigo": producto.codigo,
        "descripcion": producto.descripcion,
        "precio": precio,
        "costo_ars": _costo_expuesto(db, current_user, redondear(costo_ars), fuente),
        "tipo_cambio": tipo_cambio,
        **resultado,
    }


@router.post("/precios/calcular-por-precio", dependencies=[Depends(require_algun_permiso(PERMISOS_PRECIOS_CALCULO))])
def calcular_por_precio(
    request: CalcularPorPrecioRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """Dado un precio manual, calcula qué markup resulta"""

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == request.item_id).first()

    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    _exigir_iva(producto)

    # Obtener TC si es necesario
    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
        if not tipo_cambio:
            raise HTTPException(400, "No hay tipo de cambio disponible")

    # Convertir costo a pesos
    costo_ars, fuente = costo_ars_y_fuente(db, producto.item_id, tipo_cambio)
    if costo_ars is None:  # unknown cost (interfaz §7): no markup to report, nor cuotas to price from it
        raise HTTPException(status_code=400, detail=SIN_COSTO_ERROR)

    # Obtener grupo y comisión
    grupo_id = obtener_grupo_subcategoria(db, producto.subcategoria_id)
    comision_base = obtener_comision_base(db, request.pricelist_id, grupo_id)

    if comision_base is None:
        raise HTTPException(400, f"No hay comisión configurada para lista {request.pricelist_id} y grupo {grupo_id}")

    # Calcular comisiones y markup con el precio dado
    costo_envio = resolver_costo_envio(db, producto)

    comisiones = calcular_comision_ml_total(request.precio_manual, comision_base, producto.iva, db=db)

    limpio = calcular_limpio(
        request.precio_manual, producto.iva, costo_envio, comisiones["comision_total"], db=db, grupo_id=grupo_id
    )

    markup_resultante = markup_sobre_costo(limpio, costo_ars)

    return {
        "modo": "por_precio",
        "item_id": request.item_id,
        "producto": {"descripcion": producto.descripcion, "marca": producto.marca, "categoria": producto.categoria},
        "precio_manual": request.precio_manual,
        "costo_ars": _costo_expuesto(db, current_user, redondear(costo_ars), fuente),
        "tipo_cambio": tipo_cambio,
        "grupo_id": grupo_id,
        "pricelist_id": request.pricelist_id,
        "comision_base_pct": comision_base,
        "comision_total": round(comisiones["comision_total"], 2),
        "tier": round(comisiones["tier"], 2),
        "comision_varios": round(comisiones["comision_varios"], 2),
        "limpio": round(limpio, 2),
        "markup_resultante": pct(markup_resultante),
    }


class SetPrecioRequest(BaseModel):
    item_id: int
    precio_lista_ml: float = Field(gt=0, le=999999999.99)
    motivo: Optional[str] = None
    participa_rebate: Optional[bool] = False
    porcentaje_rebate: Optional[float] = 3.8
    # Precios con cuotas
    precio_3_cuotas: Optional[float] = None
    precio_6_cuotas: Optional[float] = None
    precio_9_cuotas: Optional[float] = None
    precio_12_cuotas: Optional[float] = None


@router.post("/precios/set", dependencies=[Depends(require_algun_permiso(PERMISOS_EDITAR_PRODUCTOS_O_TIENDA))])
def setear_precio(request: SetPrecioRequest, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Setea el precio de lista ML para un producto"""

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == request.item_id).first()

    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    _exigir_iva(producto)

    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == request.item_id).first()

    # Calcular markup
    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

    costo_ars = costo_ars_actual(db, producto.item_id, tipo_cambio)
    grupo_id = obtener_grupo_subcategoria(db, producto.subcategoria_id)
    costo_envio = resolver_costo_envio(db, producto)

    # The Clásica markup the omitted cuotas are priced from (the stored one is written by the shared recompute below)
    calculo = limpio_y_markup(db, producto, request.precio_lista_ml, 4, grupo_id, costo_ars, costo_envio)
    markup_calculado = calculo[1] if calculo else None

    # Si no se proporcionaron precios de cuotas, calcularlos automáticamente
    precios_cuotas_calculados = {
        "precio_3_cuotas": request.precio_3_cuotas,
        "precio_6_cuotas": request.precio_6_cuotas,
        "precio_9_cuotas": request.precio_9_cuotas,
        "precio_12_cuotas": request.precio_12_cuotas,
    }

    # Si al menos uno es None, calcular todos automáticamente
    cuotas_conservadas = set()
    if any(v is None for v in precios_cuotas_calculados.values()):
        if costo_ars is None:
            # Unknown cost (interfaz §7): no markup to price the omitted cuotas from; the stored ones stay (D4)
            cuotas_conservadas = {campo for campo, valor in precios_cuotas_calculados.items() if valor is None}
            logger.warning(
                "precios/set: item %s cuotas %s kept: sin costo en pesos", request.item_id, sorted(cuotas_conservadas)
            )
        elif markup_calculado is not None:
            # Usar la misma función que usa el modal: calcular_precio_producto
            # markup_calculado ya está en porcentaje (ej: 35.5)

            # IDs de pricelists para cuotas
            cuotas_config = {
                "precio_3_cuotas": 17,  # Lista ML PREMIUM 3C
                "precio_6_cuotas": 14,  # Lista ML PREMIUM 6C
                "precio_9_cuotas": 13,  # Lista ML PREMIUM 9C
                "precio_12_cuotas": 23,  # Lista ML PREMIUM 12C
            }

            # Obtener markup adicional: primero del producto, si no de configuración global
            if pricing and pricing.markup_adicional_cuotas_custom is not None:
                markup_adicional = float(pricing.markup_adicional_cuotas_custom)
            else:
                markup_adicional = obtener_markup_adicional_cuotas(db)

            for nombre_campo, pricelist_id in cuotas_config.items():
                try:
                    # Usar calcular_precio_producto con adicional_markup desde configuración
                    resultado = calcular_precio_producto(
                        db=db,
                        costo=costo_ars,
                        moneda_costo="ARS",
                        iva=producto.iva,
                        envio=costo_envio,
                        subcategoria_id=producto.subcategoria_id,
                        pricelist_id=pricelist_id,
                        markup_objetivo=markup_calculado,
                        tipo_cambio=tipo_cambio,
                        adicional_markup=markup_adicional,
                    )

                    if "error" not in resultado:
                        precio_calculado = round(resultado["precio"], 2)
                        # Solo guardar si el precio es válido (mayor a 0)
                        if precio_calculado > 0:
                            precios_cuotas_calculados[nombre_campo] = precio_calculado
                        else:
                            precios_cuotas_calculados[nombre_campo] = None
                except Exception as e:
                    logger.warning("Error calculando cuota %s para item %s: %s", nombre_campo, request.item_id, e)
                    # Si falla el cálculo, dejar en None
                    precios_cuotas_calculados[nombre_campo] = None

    if pricing:
        if pricing.precio_lista_ml != request.precio_lista_ml:
            auditoria = AuditoriaPrecio(
                producto_id=pricing.id,
                usuario_id=current_user.id,
                precio_anterior=pricing.precio_lista_ml,
                precio_contado_anterior=None,  # Por ahora no usamos contado aquí
                precio_nuevo=request.precio_lista_ml,
                precio_contado_nuevo=None,
                comentario=request.motivo,
            )
            db.add(auditoria)

        historial = HistorialPrecio(
            producto_pricing_id=pricing.id,
            precio_anterior=pricing.precio_lista_ml,
            precio_nuevo=request.precio_lista_ml,
            usuario_id=current_user.id,
            motivo=request.motivo,
        )
        db.add(historial)

        pricing.precio_lista_ml = request.precio_lista_ml
        pricing.clasica_origin_deletion_id = None  # a manual price drops the automatic origin badge (S7)
        pricing.usuario_id = current_user.id
        pricing.motivo_cambio = request.motivo
        pricing.fecha_modificacion = datetime.now(UTC)
        pricing.participa_rebate = request.participa_rebate
        pricing.porcentaje_rebate = request.porcentaje_rebate
        # Actualizar precios con cuotas (usar los calculados si no se proporcionaron)
        for campo, valor in precios_cuotas_calculados.items():
            if campo not in cuotas_conservadas:
                setattr(pricing, campo, valor)
    else:
        pricing = ProductoPricing(
            item_id=request.item_id,
            precio_lista_ml=request.precio_lista_ml,
            usuario_id=current_user.id,
            motivo_cambio=request.motivo,
            participa_rebate=request.participa_rebate,
            porcentaje_rebate=request.porcentaje_rebate,
            precio_3_cuotas=precios_cuotas_calculados["precio_3_cuotas"],
            precio_6_cuotas=precios_cuotas_calculados["precio_6_cuotas"],
            precio_9_cuotas=precios_cuotas_calculados["precio_9_cuotas"],
            precio_12_cuotas=precios_cuotas_calculados["precio_12_cuotas"],
        )
        db.add(pricing)

    # Tag origen='manual' for every column this endpoint just wrote (clásica + auto-calculated cuotas)
    columnas_escritas = ["precio_lista_ml"] + [
        campo for campo, valor in precios_cuotas_calculados.items() if valor is not None
    ]
    upsert_origen_manual(db, request.item_id, columnas_escritas)
    # Every stored % and the Web Transferencia price follow the new prices (web-transf-congruente L1)
    recalcular_tras_cambio_de_precio(db, [request.item_id], MOTIVO_CLASICA, usuario_id=current_user.id)

    db.commit()
    db.refresh(pricing)

    return {
        "item_id": request.item_id,
        "precio_lista_ml": request.precio_lista_ml,
        "markup": pricing.markup_calculado,
        "actualizado": pricing.fecha_modificacion,
    }


@router.get("/precios/historial/{item_id}", dependencies=[Depends(require_algun_permiso(PERMISOS_PRECIOS_CALCULO))])
def obtener_historial(item_id: int, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    """Obtiene el histórico de cambios de precio"""

    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()

    if not pricing:
        return {"historial": []}

    historial = (
        db.query(HistorialPrecio)
        .filter(HistorialPrecio.producto_pricing_id == pricing.id)
        .order_by(HistorialPrecio.timestamp.desc())
        .all()
    )

    return {
        "item_id": item_id,
        "precio_actual": pricing.precio_lista_ml,
        "historial": [
            {
                "precio_anterior": h.precio_anterior,
                "precio_nuevo": h.precio_nuevo,
                "timestamp": h.timestamp,
                "motivo": h.motivo,
            }
            for h in historial
        ],
    }


class CalcularPreciosCompletosRequest(BaseModel):
    item_id: int
    markup_objetivo: float
    adicional_cuotas: Optional[float] = 4.0
    # Mapeo de cuotas a pricelist_id
    pricelist_clasica: int = 4  # Lista para clásica
    pricelist_3_cuotas: int = 17  # Lista ML PREMIUM 3C
    pricelist_6_cuotas: int = 14  # Lista ML PREMIUM 6C
    pricelist_9_cuotas: int = 13  # Lista ML PREMIUM 9C
    pricelist_12_cuotas: int = 23  # Lista ML PREMIUM 12C


@router.post("/precios/calcular-completo", dependencies=[Depends(require_algun_permiso(PERMISOS_PRECIOS_CALCULO))])
def calcular_precios_completos(
    request: CalcularPreciosCompletosRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """
    Calcula precio clásica + todos los precios en cuotas
    Clásica usa markup objetivo directo
    Cuotas usan markup objetivo + adicional
    """

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == request.item_id).first()

    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
        if not tipo_cambio:
            raise HTTPException(400, "No hay tipo de cambio disponible")

    costo_ars, fuente = costo_ars_y_fuente(db, producto.item_id, tipo_cambio)
    costo_envio = resolver_costo_envio(db, producto)
    ve_costos = _ve_costos(db, current_user)
    # The list-cost fallback is blanked in every result below without `VER_COSTOS`; the prices use the real cost.
    costo_ars_expuesto = costo_ars if ve_costos or fuente == FUENTE_COSTO_SI else None

    resultado = {
        "item_id": request.item_id,
        "producto": {
            "descripcion": producto.descripcion,
            "marca": producto.marca,
            "categoria": producto.categoria,
            "costo": producto.costo if ve_costos else None,  # the raw ERP list cost is never costo SI
            "moneda_costo": producto.moneda_costo,
        },
        "markup_objetivo": request.markup_objetivo,
        "adicional_cuotas": request.adicional_cuotas,
    }

    # CLÁSICA - sin adicional
    clasica = calcular_precio_producto(
        db=db,
        costo=costo_ars,
        moneda_costo="ARS",
        iva=producto.iva,
        envio=costo_envio,
        subcategoria_id=producto.subcategoria_id,
        pricelist_id=request.pricelist_clasica,
        markup_objetivo=request.markup_objetivo,
        tipo_cambio=tipo_cambio,
        adicional_markup=0,  # SIN adicional para clásica
    )

    if "error" in clasica:
        raise HTTPException(400, clasica["error"])
    if costo_ars_expuesto is None:
        clasica["costo_ars"] = None

    resultado["clasica"] = clasica

    # CUOTAS - con adicional
    cuotas_config = {
        "3_cuotas": request.pricelist_3_cuotas,
        "6_cuotas": request.pricelist_6_cuotas,
        "9_cuotas": request.pricelist_9_cuotas,
        "12_cuotas": request.pricelist_12_cuotas,
    }

    resultado["cuotas"] = {}

    for nombre_cuota, pricelist_id in cuotas_config.items():
        calculo = calcular_precio_producto(
            db=db,
            costo=costo_ars,
            moneda_costo="ARS",
            iva=producto.iva,
            envio=costo_envio,
            subcategoria_id=producto.subcategoria_id,
            pricelist_id=pricelist_id,
            markup_objetivo=request.markup_objetivo,
            tipo_cambio=tipo_cambio,
            adicional_markup=request.adicional_cuotas,  # CON adicional para cuotas
        )

        if "error" not in calculo:
            if costo_ars_expuesto is None:
                calculo["costo_ars"] = None
            resultado["cuotas"][nombre_cuota] = calculo

    return resultado


class TiendaAlcanzadaOut(BaseModel):
    store_id: Optional[int]
    nombre: str
    es_tp: bool
    avisos: int


class AlcanceOut(BaseModel):
    """What saving a price moves, for the notice before it (`precio_sobre_costo.alcance`)."""

    listas: list[int]
    tiendas: list[TiendaAlcanzadaOut]
    otras_tiendas: int
    web_transferencia: bool
    sin_lista: int


@router.get(
    "/precios/alcance",
    dependencies=[Depends(require_algun_permiso(PERMISOS_PRECIOS_CALCULO))],
    response_model=AlcanceOut,
)
def alcance_de_un_precio(
    item_id: int,
    lista_tipo: str = Query("web", pattern="^(web|pvp)$"),
    tipo_cuota: str = Query("clasica", pattern="^(clasica|3|6|9|12)$"),
    recalcular_cuotas: bool = True,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """The active publications, by store, on every list that saving that price rewrites. Read only; asked before a
    save over the Costo TP, so with its permission."""
    costos_tp_ask(costos_tp=True, user=current_user, db=db)
    movido = alcance(db, item_id, lista_tipo, tipo_cuota, recalcular_cuotas)
    return AlcanceOut(
        listas=movido.listas,
        tiendas=[TiendaAlcanzadaOut(**vars(t)) for t in movido.tiendas],
        otras_tiendas=movido.otras_tiendas,
        web_transferencia=movido.web_transferencia,
        sin_lista=movido.sin_lista,
    )


@router.post("/precios/set-rapido", dependencies=[Depends(require_algun_permiso(PERMISOS_EDITAR_PRODUCTOS))])
def setear_precio_rapido(
    item_id: int,
    precio: float = Query(ge=0, le=999999999.99),  # Permitir 0 para borrar precios
    recalcular_cuotas: bool = Query(True, description="Si True, recalcula precios de cuotas automáticamente"),
    lista_tipo: str = Query("web", pattern="^(web|pvp)$", description="Tipo de lista: web o pvp"),
    sobre_costo: SobreCosto = "si",
    otras_tiendas_confirmadas: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Setea precio clásica (web o pvp) y calcula markup al instante. Si precio=0, borra todos los precios del producto."""

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    if not producto:
        raise HTTPException(404, "Producto no encontrado")
    if sobre_costo == "tp":
        _confirmar_alcance(
            db,
            current_user,
            alcance(db, item_id, lista_tipo, recalcular_cuotas=recalcular_cuotas or precio == 0),
            otras_tiendas_confirmadas,
        )

    # Si precio es 0, borrar precios según lista_tipo
    if precio == 0:
        pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
        if pricing:
            if lista_tipo == "pvp":
                # Borrar solo precios PVP
                pricing.precio_pvp = None
                pricing.precio_pvp_3_cuotas = None
                pricing.precio_pvp_6_cuotas = None
                pricing.precio_pvp_9_cuotas = None
                pricing.precio_pvp_12_cuotas = None
                mensaje = "Precios PVP borrados"
                pricing.usuario_id = current_user.id
                pricing.fecha_modificacion = datetime.now(UTC)
                # The cleared prices' markups go with them (the shared recompute); the PVP list does not move the web
                # price.
                recalcular_tras_cambio_de_precio(db, [item_id], MOTIVO_CLASICA, usuario_id=current_user.id, web=False)
            else:
                # Borrar solo precios Web: THE Clásica deletion (shared with the daily automatic one), which keeps a
                # copy so the deletion can be restored (clasica-auto-delete S4).
                delete_clasica_prices(
                    db,
                    pricing,
                    source=SOURCE_MANUAL,
                    user_id=current_user.id,
                    motivo="Edición rápida (borrado)",
                )
                mensaje = "Precios Web borrados"

            db.commit()

            return {"message": mensaje, "item_id": item_id, "precios_borrados": True, "lista_tipo": lista_tipo}
        else:
            raise HTTPException(404, "No hay precios configurados para este producto")

    # Continuar con lógica normal si precio > 0
    _exigir_iva(producto)

    # Obtener TC si es USD
    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

    # Calcular markup del precio ingresado
    from app.services.pricing_calculator import (
        obtener_grupo_subcategoria,
    )

    costo_ars, fuente = costo_ars_y_fuente(db, producto.item_id, tipo_cambio)
    # The cost the cuotas are priced over: the chosen one. The markups answered and stored stay over the costo SI.
    costo_cuotas = costo_ars
    if sobre_costo == "tp":
        costo_cuotas, _ = _costo_para_calcular(db, current_user, item_id, tipo_cambio, sobre_costo)
    grupo_id = obtener_grupo_subcategoria(db, producto.subcategoria_id)

    # Seleccionar pricelist según lista_tipo
    pricelist_clasica = 12 if lista_tipo == "pvp" else 4
    costo_envio = resolver_costo_envio(db, producto)

    # The markup the cuotas are priced from and the response shows; the stored one is written by the shared recompute
    calculo = limpio_y_markup(db, producto, precio, pricelist_clasica, grupo_id, costo_ars, costo_envio)
    if calculo is None:
        raise HTTPException(400, "No hay comisión configurada")
    limpio, markup_pct = calculo
    markup = None if markup_pct is None else markup_pct / 100

    # Calcular precios de cuotas si recalcular_cuotas es True
    # Nombres de campos según lista_tipo
    if lista_tipo == "pvp":
        precios_cuotas = {
            "precio_pvp_3_cuotas": None,
            "precio_pvp_6_cuotas": None,
            "precio_pvp_9_cuotas": None,
            "precio_pvp_12_cuotas": None,
        }
    else:
        precios_cuotas = {
            "precio_3_cuotas": None,
            "precio_6_cuotas": None,
            "precio_9_cuotas": None,
            "precio_12_cuotas": None,
        }

    # Obtener pricing para verificar configuración custom de cuotas
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()

    markup_cuotas = markup if sobre_costo == "si" else markup_sobre_costo(limpio, costo_cuotas)
    if recalcular_cuotas and markup_cuotas is None:
        # Unknown cost (interfaz §7): the cuotas would be priced from no markup. Keep the stored ones (D4).
        logger.warning("set-rapido: item %s cuotas not recalculated: sin costo en pesos", item_id)
        recalcular_cuotas = False

    if recalcular_cuotas:
        # markup está en decimal (ej: 0.355 para 35.5%), convertir a porcentaje
        markup_porcentaje = pct(markup_cuotas)

        # Configuración de cuotas según lista_tipo
        if lista_tipo == "pvp":
            cuotas_config = {
                "precio_pvp_3_cuotas": 18,
                "precio_pvp_6_cuotas": 19,
                "precio_pvp_9_cuotas": 20,
                "precio_pvp_12_cuotas": 21,
            }
        else:
            cuotas_config = {
                "precio_3_cuotas": 17,
                "precio_6_cuotas": 14,
                "precio_9_cuotas": 13,
                "precio_12_cuotas": 23,
            }

        # Obtener markup adicional: primero del producto (custom), si no de configuración global
        # Para PVP usar markup_adicional_cuotas_pvp_custom, para Web usar markup_adicional_cuotas_custom
        if lista_tipo == "pvp":
            if pricing and pricing.markup_adicional_cuotas_pvp_custom is not None:
                markup_adicional = float(pricing.markup_adicional_cuotas_pvp_custom)
            else:
                markup_adicional = obtener_markup_adicional_cuotas(db)
        else:
            if pricing and pricing.markup_adicional_cuotas_custom is not None:
                markup_adicional = float(pricing.markup_adicional_cuotas_custom)
            else:
                markup_adicional = obtener_markup_adicional_cuotas(db)

        for nombre_campo, pricelist_id in cuotas_config.items():
            try:
                # Usar calcular_precio_producto con goalseek (funciona con markup positivo o negativo)
                resultado = calcular_precio_producto(
                    db=db,
                    costo=costo_cuotas,
                    moneda_costo="ARS",
                    iva=producto.iva,
                    envio=costo_envio,
                    subcategoria_id=producto.subcategoria_id,
                    pricelist_id=pricelist_id,
                    markup_objetivo=markup_porcentaje,
                    tipo_cambio=tipo_cambio,
                    adicional_markup=markup_adicional,
                )

                if "error" not in resultado:
                    precio_calculado = round(resultado["precio"], 2)
                    # Solo guardar si el precio es válido (mayor a 0), el markup puede ser negativo
                    if precio_calculado > 0:
                        precios_cuotas[nombre_campo] = precio_calculado
            except Exception as e:
                logger.warning("Error calculando cuota %s para item %s: %s", nombre_campo, item_id, e)

    # Guardar precio (pricing ya se obtuvo arriba)
    if pricing:
        _registrar_cambio_precio_clasica(
            db,
            pricing=pricing,
            item_id=item_id,
            usuario_id=current_user.id,
            precio_anterior=pricing.precio_lista_ml,
            precio_nuevo=precio,
            comentario="Edición rápida",
            motivo="Edición rápida",
        )
        # Actualizar precio según lista_tipo
        if lista_tipo == "pvp":
            pricing.precio_pvp = precio
        else:
            pricing.precio_lista_ml = precio
            # A manual Clásica price is a normal price again: it drops the automatic deletion's origin badge (S7).
            pricing.clasica_origin_deletion_id = None

        pricing.usuario_id = current_user.id
        pricing.fecha_modificacion = datetime.now(UTC)

        # Actualizar precios de cuotas si se recalcularon
        if recalcular_cuotas:
            if lista_tipo == "pvp":
                pricing.precio_pvp_3_cuotas = precios_cuotas["precio_pvp_3_cuotas"]
                pricing.precio_pvp_6_cuotas = precios_cuotas["precio_pvp_6_cuotas"]
                pricing.precio_pvp_9_cuotas = precios_cuotas["precio_pvp_9_cuotas"]
                pricing.precio_pvp_12_cuotas = precios_cuotas["precio_pvp_12_cuotas"]
            else:
                pricing.precio_3_cuotas = precios_cuotas["precio_3_cuotas"]
                pricing.precio_6_cuotas = precios_cuotas["precio_6_cuotas"]
                pricing.precio_9_cuotas = precios_cuotas["precio_9_cuotas"]
                pricing.precio_12_cuotas = precios_cuotas["precio_12_cuotas"]
    else:
        # Crear nuevo registro según lista_tipo
        if lista_tipo == "pvp":
            pricing = ProductoPricing(
                item_id=item_id,
                precio_pvp=precio,
                usuario_id=current_user.id,
                motivo_cambio="Edición rápida PVP",
                precio_pvp_3_cuotas=precios_cuotas["precio_pvp_3_cuotas"] if recalcular_cuotas else None,
                precio_pvp_6_cuotas=precios_cuotas["precio_pvp_6_cuotas"] if recalcular_cuotas else None,
                precio_pvp_9_cuotas=precios_cuotas["precio_pvp_9_cuotas"] if recalcular_cuotas else None,
                precio_pvp_12_cuotas=precios_cuotas["precio_pvp_12_cuotas"] if recalcular_cuotas else None,
            )
        else:
            pricing = ProductoPricing(
                item_id=item_id,
                precio_lista_ml=precio,
                usuario_id=current_user.id,
                motivo_cambio="Edición rápida",
                precio_3_cuotas=precios_cuotas["precio_3_cuotas"] if recalcular_cuotas else None,
                precio_6_cuotas=precios_cuotas["precio_6_cuotas"] if recalcular_cuotas else None,
                precio_9_cuotas=precios_cuotas["precio_9_cuotas"] if recalcular_cuotas else None,
                precio_12_cuotas=precios_cuotas["precio_12_cuotas"] if recalcular_cuotas else None,
            )
        db.add(pricing)
        db.flush()

    # Every stored % (Clásica or PVP and their cuotas, rebate, oferta, web) follows the new prices; a Clásica price
    # also moves the Web Transferencia price (live Clásica markup + n, only when the product's switch is on,
    # web-transf-congruente L1). A PVP price does not move it.
    recalcular_tras_cambio_de_precio(db, [item_id], MOTIVO_CLASICA, usuario_id=current_user.id, web=lista_tipo == "web")

    # Tag origen='manual' for the classic column just written + any cascaded cuotas
    campo_clasica = "precio_pvp" if lista_tipo == "pvp" else "precio_lista_ml"
    columnas_escritas = [campo_clasica]
    if recalcular_cuotas:
        columnas_escritas += [campo for campo, valor in precios_cuotas.items() if valor is not None]
    upsert_origen_manual(db, item_id, columnas_escritas)

    db.commit()
    db.refresh(pricing)

    # Calcular precio rebate si está activo (solo para web, no se guarda)
    precio_rebate = None
    if lista_tipo == "web" and pricing.participa_rebate and pricing.porcentaje_rebate:
        precio_rebate = precio / (1 - float(pricing.porcentaje_rebate) / 100)

    # Construir respuesta según lista_tipo
    if lista_tipo == "pvp":
        response = {
            "item_id": item_id,
            "precio_pvp": precio,
            "markup_pvp": pct(markup),
            "limpio": round(limpio, 2),
            "costo_ars": _costo_expuesto(db, current_user, redondear(costo_ars), fuente),
        }
    else:
        response = {
            "item_id": item_id,
            "precio": precio,
            "markup": pct(markup),
            "limpio": round(limpio, 2),
            "costo_ars": _costo_expuesto(db, current_user, redondear(costo_ars), fuente),
            "precio_rebate": round(precio_rebate, 2) if precio_rebate else None,
            "precio_web_transferencia": float(pricing.precio_web_transferencia)
            if pricing.precio_web_transferencia
            else None,
            "markup_web_real": float(pricing.markup_web_real) if pricing.markup_web_real else None,
        }

    # Agregar precios de cuotas si se recalcularon
    if recalcular_cuotas:
        if lista_tipo == "pvp":
            response["precio_pvp_3_cuotas"] = precios_cuotas["precio_pvp_3_cuotas"]
            response["precio_pvp_6_cuotas"] = precios_cuotas["precio_pvp_6_cuotas"]
            response["precio_pvp_9_cuotas"] = precios_cuotas["precio_pvp_9_cuotas"]
            response["precio_pvp_12_cuotas"] = precios_cuotas["precio_pvp_12_cuotas"]
        else:
            response["precio_3_cuotas"] = precios_cuotas["precio_3_cuotas"]
            response["precio_6_cuotas"] = precios_cuotas["precio_6_cuotas"]
            response["precio_9_cuotas"] = precios_cuotas["precio_9_cuotas"]
            response["precio_12_cuotas"] = precios_cuotas["precio_12_cuotas"]

        # Calcular markups de cuotas si los precios fueron calculados
        if lista_tipo == "pvp":
            cuotas_pricelists = [
                (precios_cuotas["precio_pvp_3_cuotas"], 18, "markup_pvp_3_cuotas"),
                (precios_cuotas["precio_pvp_6_cuotas"], 19, "markup_pvp_6_cuotas"),
                (precios_cuotas["precio_pvp_9_cuotas"], 20, "markup_pvp_9_cuotas"),
                (precios_cuotas["precio_pvp_12_cuotas"], 21, "markup_pvp_12_cuotas"),
            ]
        else:
            cuotas_pricelists = [
                (precios_cuotas["precio_3_cuotas"], 17, "markup_3_cuotas"),
                (precios_cuotas["precio_6_cuotas"], 14, "markup_6_cuotas"),
                (precios_cuotas["precio_9_cuotas"], 13, "markup_9_cuotas"),
                (precios_cuotas["precio_12_cuotas"], 23, "markup_12_cuotas"),
            ]

        for precio_cuota, pricelist_id, nombre_markup in cuotas_pricelists:
            if precio_cuota and float(precio_cuota) > 0:
                try:
                    calculo_cuota = limpio_y_markup(
                        db, producto, precio_cuota, pricelist_id, grupo_id, costo_ars, costo_envio
                    )
                    if calculo_cuota is not None:
                        response[nombre_markup] = calculo_cuota[1]
                except Exception as e:
                    logger.warning("Error calculando markup cuota %s para item %s: %s", nombre_markup, item_id, e)
                    response[nombre_markup] = None

    return response


@router.post("/precios/recalcular-cuotas", dependencies=[Depends(require_algun_permiso(PERMISOS_EDITAR_PRODUCTOS))])
def recalcular_cuotas_desde_clasica(
    item_id: int,
    lista_tipo: str = Query("web", pattern="^(web|pvp)$", description="Tipo de lista: web o pvp"),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Recalcula precios de cuotas usando el precio clásica ya guardado.

    A diferencia de /precios/set-rapido, NO cambia el precio base: solo recalcula y guarda
    los precios de cuotas (web o pvp). Esto evita generar auditorías de precio cuando
    el usuario solo necesita actualizar las cuotas.
    """

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    if not producto:
        raise HTTPException(404, "Producto no encontrado")
    _exigir_iva(producto)

    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
    if not pricing:
        raise HTTPException(404, "No hay precios configurados para este producto")

    if lista_tipo == "pvp":
        if pricing.precio_pvp is None:
            raise HTTPException(400, "El producto no tiene Precio PVP para recalcular cuotas")
        precio_base = float(pricing.precio_pvp)
    else:
        if pricing.precio_lista_ml is None:
            raise HTTPException(400, "El producto no tiene Precio Web para recalcular cuotas")
        precio_base = float(pricing.precio_lista_ml)

    if precio_base <= 0:
        raise HTTPException(400, "El precio clásica debe ser mayor a 0")

    # Obtener TC si es USD
    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

    costo_ars = costo_ars_actual(db, producto.item_id, tipo_cambio)
    if costo_ars is None:  # unknown cost (interfaz §7): nothing is recalculated or written (D4)
        raise HTTPException(400, SIN_COSTO_ERROR)
    grupo_id = obtener_grupo_subcategoria(db, producto.subcategoria_id)

    # Calcular markup del precio base (the shared formula; stored markups are written by the shared recompute)
    pricelist_clasica = 12 if lista_tipo == "pvp" else 4
    costo_envio = resolver_costo_envio(db, producto)
    calculo = limpio_y_markup(db, producto, precio_base, pricelist_clasica, grupo_id, costo_ars, costo_envio)
    if calculo is None:
        raise HTTPException(400, "No hay comisión configurada")
    markup_porcentaje = calculo[1]

    # Configuración de cuotas según lista_tipo
    if lista_tipo == "pvp":
        cuotas_config = {
            "precio_pvp_3_cuotas": 18,
            "precio_pvp_6_cuotas": 19,
            "precio_pvp_9_cuotas": 20,
            "precio_pvp_12_cuotas": 21,
        }
    else:
        cuotas_config = {"precio_3_cuotas": 17, "precio_6_cuotas": 14, "precio_9_cuotas": 13, "precio_12_cuotas": 23}

    # Obtener markup adicional: primero del producto, si no de configuración global
    if lista_tipo == "pvp":
        if pricing.markup_adicional_cuotas_pvp_custom is not None:
            markup_adicional = float(pricing.markup_adicional_cuotas_pvp_custom)
        else:
            markup_adicional = obtener_markup_adicional_cuotas(db)
    else:
        if pricing.markup_adicional_cuotas_custom is not None:
            markup_adicional = float(pricing.markup_adicional_cuotas_custom)
        else:
            markup_adicional = obtener_markup_adicional_cuotas(db)

    precios_cuotas = {k: None for k in cuotas_config.keys()}

    for nombre_campo, pricelist_id in cuotas_config.items():
        try:
            resultado = calcular_precio_producto(
                db=db,
                costo=costo_ars,
                moneda_costo="ARS",
                iva=producto.iva,
                envio=costo_envio,
                subcategoria_id=producto.subcategoria_id,
                pricelist_id=pricelist_id,
                markup_objetivo=markup_porcentaje,
                tipo_cambio=tipo_cambio,
                adicional_markup=markup_adicional,
            )

            if "error" not in resultado:
                precio_calculado = round(resultado["precio"], 2)
                if precio_calculado > 0:
                    precios_cuotas[nombre_campo] = precio_calculado
        except Exception as e:
            logger.warning("Error recalculando cuota %s para item %s: %s", nombre_campo, item_id, e)

    # Persistir cuotas recalculadas (sin tocar precio base)
    for nombre_campo, precio_cuota in precios_cuotas.items():
        setattr(pricing, nombre_campo, precio_cuota)

    # Calcular y guardar markups de cuotas
    markups_cuotas = {}
    if lista_tipo == "pvp":
        cuotas_pricelists_save = [
            (precios_cuotas.get("precio_pvp_3_cuotas"), 18, "markup_pvp_3_cuotas"),
            (precios_cuotas.get("precio_pvp_6_cuotas"), 19, "markup_pvp_6_cuotas"),
            (precios_cuotas.get("precio_pvp_9_cuotas"), 20, "markup_pvp_9_cuotas"),
            (precios_cuotas.get("precio_pvp_12_cuotas"), 21, "markup_pvp_12_cuotas"),
        ]
    else:
        cuotas_pricelists_save = [
            (precios_cuotas.get("precio_3_cuotas"), 17, "markup_3_cuotas"),
            (precios_cuotas.get("precio_6_cuotas"), 14, "markup_6_cuotas"),
            (precios_cuotas.get("precio_9_cuotas"), 13, "markup_9_cuotas"),
            (precios_cuotas.get("precio_12_cuotas"), 23, "markup_12_cuotas"),
        ]

    for precio_cuota, pricelist_id, nombre_markup in cuotas_pricelists_save:
        if precio_cuota and float(precio_cuota) > 0:
            try:
                calculo_cuota = limpio_y_markup(
                    db, producto, precio_cuota, pricelist_id, grupo_id, costo_ars, costo_envio
                )
                if calculo_cuota is not None:
                    markups_cuotas[nombre_markup] = calculo_cuota[1]
            except Exception as e:
                logger.warning("Error calculando markup cuota %s para item %s: %s", nombre_markup, item_id, e)
                markups_cuotas[nombre_markup] = None

    pricing.usuario_id = current_user.id
    pricing.fecha_modificacion = datetime.now(UTC)
    # The stored cuota markups (PVP) follow the new cuota prices through the one shared recompute
    recalcular_tras_cambio_de_precio(db, [item_id], MOTIVO_CLASICA, usuario_id=current_user.id)

    db.commit()

    response = {
        "item_id": item_id,
        "lista_tipo": lista_tipo,
        "markup_adicional": markup_adicional,
    }

    if lista_tipo == "pvp":
        response["precio_pvp"] = float(pricing.precio_pvp) if pricing.precio_pvp else None
        response["markup_pvp"] = markup_porcentaje
    else:
        response["precio"] = float(pricing.precio_lista_ml) if pricing.precio_lista_ml else None
        response["markup"] = markup_porcentaje

    response.update(precios_cuotas)
    response.update(markups_cuotas)

    return response


@router.post("/precios/set-cuota", dependencies=[Depends(require_algun_permiso(PERMISOS_EDITAR_PRODUCTOS_O_TIENDA))])
def setear_precio_cuota(
    item_id: int,
    tipo_cuota: str = Query(pattern="^(clasica|3|6|9|12)$"),  # Acepta clasica, 3, 6, 9 o 12
    precio: float = Query(ge=0, le=999999999.99),  # Permitir 0 para borrar precios
    lista_tipo: str = Query("web", pattern="^(web|pvp)$", description="Tipo de lista: web o pvp"),
    sobre_costo: SobreCosto = "si",
    otras_tiendas_confirmadas: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Setea el precio de un tipo de cuota específico (web o pvp) y calcula su markup. Si precio=0, borra la cuota."""
    from app.services.permisos_service import PermisosService

    # Tienda codes only cover what the Tienda screen writes here: the ML list
    # cuotas (3/6/9/12), shared with Productos ("web" is the ML list's lista_tipo).
    # The clasica price and the PVP list need a Productos code.
    escribe_solo_cuota_ml = lista_tipo == "web" and tipo_cuota != "clasica"
    if not escribe_solo_cuota_ml and not PermisosService(db).tiene_algun_permiso(
        current_user, PERMISOS_EDITAR_PRODUCTOS
    ):
        raise HTTPException(status_code=403, detail="No tienes permiso para editar este precio")

    producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
    if not producto:
        raise HTTPException(404, "Producto no encontrado")

    if sobre_costo == "tp":
        _confirmar_alcance(
            db, current_user, alcance(db, item_id, lista_tipo, tipo_cuota, False), otras_tiendas_confirmadas
        )
        if precio > 0:  # a product without a Costo TP is refused here too, as by set-rapido
            _costo_para_calcular(db, current_user, item_id, None, sobre_costo)

    # Mapeo de tipo_cuota a campo en la base de datos según lista_tipo
    if lista_tipo == "pvp":
        if tipo_cuota == "clasica":
            campo_precio = "precio_pvp"
            campo_markup = "markup_pvp"
        else:
            campo_precio = f"precio_pvp_{tipo_cuota}_cuotas"
            campo_markup = f"markup_pvp_{tipo_cuota}_cuotas"
    else:  # web (comportamiento original)
        if tipo_cuota == "clasica":
            campo_precio = "precio_lista_ml"
            campo_markup = "markup"
        else:
            campo_precio = f"precio_{tipo_cuota}_cuotas"
            campo_markup = f"markup_{tipo_cuota}_cuotas"

    # Si precio es 0, borrar la cuota (setear a None)
    if precio == 0:
        pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
        if pricing:
            setattr(pricing, campo_precio, None)  # its markups (and the Clásica-based ones) go with it, below
            pricing.usuario_id = current_user.id
            pricing.fecha_modificacion = datetime.now(UTC)
            # A deletion by hand is a manual edit too: the automatic Clásica must not write the price back.
            upsert_origen_manual(db, item_id, [campo_precio], fecha=pricing.fecha_modificacion)
            recalcular_tras_cambio_de_precio(db, [item_id], MOTIVO_CLASICA, usuario_id=current_user.id)
            db.commit()
            db.refresh(pricing)

        return {campo_precio: None, campo_markup: None}

    _exigir_iva(producto)
    # Mapeo de tipo_cuota a pricelist_id según lista_tipo
    if lista_tipo == "pvp":
        pricelist_map = {
            "clasica": 12,  # Clásica PVP
            "3": 18,  # 3 Cuotas PVP
            "6": 19,  # 6 Cuotas PVP
            "9": 20,  # 9 Cuotas PVP
            "12": 21,  # 12 Cuotas PVP
        }
    else:  # web (comportamiento original)
        pricelist_map = {
            "clasica": 4,  # Clásica Web
            "3": 17,
            "6": 14,
            "9": 13,
            "12": 23,
        }
    pricelist_id = pricelist_map[tipo_cuota]

    # Obtener TC si es USD
    tipo_cambio = None
    if producto.moneda_costo == "USD":
        tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

    # Calcular markup del precio ingresado
    costo_ars, fuente = costo_ars_y_fuente(db, producto.item_id, tipo_cambio)
    grupo_id = obtener_grupo_subcategoria(db, producto.subcategoria_id)
    costo_envio = resolver_costo_envio(db, producto)

    # The markup the response shows (the shared formula); the stored markups are written by the shared recompute below
    calculo = limpio_y_markup(db, producto, precio, pricelist_id, grupo_id, costo_ars, costo_envio)
    if calculo is None:
        raise HTTPException(400, "No hay comisión configurada")
    limpio, markup_porcentaje = calculo

    # Guardar en la base de datos
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()

    if pricing:
        # Actualizar el campo correspondiente
        setattr(pricing, campo_precio, precio)
        pricing.usuario_id = current_user.id
        pricing.fecha_modificacion = datetime.now(UTC)
    else:
        # Crear nuevo registro
        pricing = ProductoPricing(
            item_id=item_id, usuario_id=current_user.id, motivo_cambio=f"Edición cuota {tipo_cuota}"
        )
        setattr(pricing, campo_precio, precio)
        db.add(pricing)
        db.flush()

    # Tag origen='manual' for the single column this endpoint just wrote
    upsert_origen_manual(db, item_id, [campo_precio])

    # Every stored % (Clásica, PVP, rebate, oferta, web) and the Web Transferencia price follow this price now.
    recalcular_tras_cambio_de_precio(db, [item_id], MOTIVO_CLASICA, usuario_id=current_user.id)

    db.commit()
    db.refresh(pricing)

    return {
        "item_id": item_id,
        "tipo_cuota": tipo_cuota,
        campo_precio: precio,
        campo_markup: markup_porcentaje,
        "limpio": round(limpio, 2),
        "costo_ars": _costo_expuesto(db, current_user, redondear(costo_ars), fuente),
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /precios/aplicar-markup-masivo
# Aplica un markup objetivo a una lista de productos (ML Clásica).
# Porta la lógica del script de consola aplicar-markup-visible.js al backend.
# ─────────────────────────────────────────────────────────────────────────────


class AplicarMarkupMasivoRequest(BaseModel):
    # Floor ge=-100 mirrors goalseek clamp (costo*0.5 ≈ −50% worst case); keep explicit in schema.
    markup_objetivo: float = Field(
        ...,
        ge=-100,
        allow_inf_nan=False,
        description="Markup objetivo en % (ej: 5 = 5%). Acepta 0 y negativos; mínimo −100.",
    )
    pricelist_id: int = Field(4, description="Lista de precios (4 = ML Clásica web)")
    recalcular_cuotas: bool = Field(True)
    item_ids: list[int] = Field(..., min_length=1, max_length=100)
    solo_sin_clasica: bool = Field(
        False,
        description="True: only products WITHOUT a Clásica price (first load, MCP); one that has it is refused.",
    )
    sobre_costo: SobreCosto = Field("si", description="tp: over today's Costo TP, only the TP store's products")
    compartidas_confirmadas: dict[int, int] = Field(
        default_factory=dict,
        max_length=100,
        description="Over the Costo TP: the products to include although other stores share their price, each with "
        "how many publications of those stores were confirmed. One that moves more now stays out.",
    )


class AlcanceMasivoRequest(BaseModel):
    item_ids: list[int] = Field(..., min_length=1, max_length=100)
    recalcular_cuotas: bool = True


class ProductoEnMasaOut(BaseModel):
    item_id: int
    grupo: str
    otras_tiendas: int


class AlcanceMasivoOut(BaseModel):
    productos: list[ProductoEnMasaOut]


@router.post("/precios/aplicar-markup-masivo/alcance", response_model=AlcanceMasivoOut)
def alcance_markup_masivo(
    request: AlcanceMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """What a bulk markup over the Costo TP would do with each product (`precio_sobre_costo.clasificar_en_masa`):
    calculate it, leave it out, or ask first because another store shares its price. Read only."""
    from app.services.permisos_service import verificar_permiso

    if not verificar_permiso(db, current_user, "productos.aplicar_markup_masivo"):
        raise HTTPException(status_code=403, detail="No tienes permiso para aplicar markup masivo")
    costos_tp_ask(costos_tp=True, user=current_user, db=db)
    grupos = clasificar_en_masa(db, request.item_ids, request.recalcular_cuotas)
    return AlcanceMasivoOut(
        productos=[
            ProductoEnMasaOut(item_id=i, grupo=g.grupo, otras_tiendas=g.otras_tiendas) for i, g in grupos.items()
        ]
    )


class AplicarMarkupMasivoItemResult(BaseModel):
    item_id: int
    codigo: str = ""
    descripcion: str = ""
    precio_antes: Optional[float] = None
    precio_nuevo: Optional[float] = None
    markup_real: Optional[float] = None
    ok: bool = False
    error: Optional[str] = None


class AplicarMarkupMasivoResponse(BaseModel):
    total: int
    ok: int
    errores: int
    resultados: list[AplicarMarkupMasivoItemResult]


@router.post("/precios/aplicar-markup-masivo", response_model=AplicarMarkupMasivoResponse)
def aplicar_markup_masivo(
    request: AplicarMarkupMasivoRequest,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """
    Aplica un markup objetivo a múltiples productos en ML Clásica.
    Para cada producto: calcula el precio via calcular_precio_producto,
    luego lo persiste (precio + cuotas opcionales).
    Porta la lógica del script de consola aplicar-markup-visible.js.
    Con `sobre_costo=tp` calcula sobre el Costo TP y solo los productos que `clasificar_en_masa` deja entrar.
    """
    from app.services.permisos_service import verificar_permiso

    if not verificar_permiso(db, current_user, "productos.aplicar_markup_masivo"):
        raise HTTPException(status_code=403, detail="No tienes permiso para aplicar markup masivo")

    sobre_tp = None
    if request.sobre_costo == "tp":
        costos_tp_ask(costos_tp=True, user=current_user, db=db)
        sobre_tp = clasificar_en_masa(db, request.item_ids, request.recalcular_cuotas)

    # Constants, groups and commissions are read once for the whole request, not per product (N+1)
    contexto = ContextoPricing(db)
    tipo_cambio_usd = obtener_tipo_cambio_actual(db, "USD")
    costos_masivo = costos_ars_actuales(db, request.item_ids, tipo_cambio_usd)  # one query for the whole set
    resultados = []

    for item_id in request.item_ids:
        res: dict = {
            "item_id": item_id,
            "codigo": "",
            "descripcion": "",
            "precio_antes": None,
            "precio_nuevo": None,
            "markup_real": None,
            "ok": False,
            "error": None,
        }
        try:
            producto = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
            if not producto:
                res["error"] = "Producto no encontrado"
                resultados.append(res)
                continue

            res["codigo"] = producto.codigo or ""
            res["descripcion"] = producto.descripcion or ""

            pricing_obj = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
            res["precio_antes"] = (
                float(pricing_obj.precio_lista_ml)
                if pricing_obj is not None and pricing_obj.precio_lista_ml is not None
                else None
            )
            if request.solo_sin_clasica and res["precio_antes"] is not None:
                # First load only (MCP primera Clásica): never overwrite a Clásica loaded meanwhile.
                res["error"] = "El producto ya tiene precio Clásica: la primera carga no lo pisa"
                resultados.append(res)
                continue

            # Tipo de cambio USD si aplica (un solo fetch por request)
            tipo_cambio = None
            if producto.moneda_costo == "USD":
                tipo_cambio = tipo_cambio_usd
                if not tipo_cambio:
                    res["error"] = "Sin tipo de cambio USD disponible"
                    resultados.append(res)
                    continue

            costo_ars = costos_masivo.get(item_id)  # None: unknown, refused below with SIN_COSTO_ERROR
            if sobre_tp is not None:
                afuera = sobre_tp[item_id].motivo_afuera(request.compartidas_confirmadas.get(item_id, 0))
                if afuera:
                    res["error"] = afuera
                    resultados.append(res)
                    continue
                costo_ars = sobre_tp[item_id].costo_ars
            costo_envio = resolver_costo_envio(db, producto)

            # Calcular precio para el markup objetivo (sin adicional de cuotas)
            calculo = calcular_precio_producto(
                db=db,
                costo=costo_ars,
                moneda_costo="ARS",
                iva=producto.iva,
                envio=costo_envio,
                subcategoria_id=producto.subcategoria_id,
                pricelist_id=request.pricelist_id,
                markup_objetivo=request.markup_objetivo,
                tipo_cambio=tipo_cambio,
                adicional_markup=0,  # Sin adicional → markup real == objetivo
                contexto=contexto,
            )

            if "error" in calculo:
                res["error"] = calculo["error"]
                resultados.append(res)
                continue

            precio_nuevo = float(calculo["precio"])

            # Markup real of the price actually stored (rounded), by the shared formula
            grupo_id = contexto.grupo(producto.subcategoria_id)
            calculo_markup = limpio_y_markup(
                db,
                producto,
                round(precio_nuevo),
                request.pricelist_id,
                grupo_id,
                costo_ars,
                costo_envio,
                contexto=contexto,
            )

            if calculo_markup is None:
                res["error"] = f"Sin comisión configurada para lista {request.pricelist_id}"
                resultados.append(res)
                continue
            markup_real = calculo_markup[1]

            # Persistir / crear registro de pricing
            if not pricing_obj:
                pricing_obj = ProductoPricing(item_id=item_id)
                db.add(pricing_obj)

            precio_anterior = pricing_obj.precio_lista_ml
            _registrar_cambio_precio_clasica(
                db,
                pricing=pricing_obj,
                item_id=item_id,
                usuario_id=current_user.id,
                precio_anterior=precio_anterior,
                precio_nuevo=round(precio_nuevo),
                comentario="Acción masiva markup ML Clásica",
                motivo="Acción masiva markup ML Clásica",
            )

            pricing_obj.precio_lista_ml = round(precio_nuevo)
            pricing_obj.clasica_origin_deletion_id = None  # a manual Clásica price drops the origin badge (S7)
            pricing_obj.usuario_id = current_user.id
            pricing_obj.fecha_modificacion = datetime.now(UTC)
            # A manual Clásica price: the lowest-publication rule keeps it until the winner changes after it.
            upsert_origen_manual(db, item_id, ["precio_lista_ml"], fecha=pricing_obj.fecha_modificacion)

            # Recalcular cuotas si se solicitó (mismas listas que set-rapido web)
            if request.recalcular_cuotas:
                if pricing_obj.markup_adicional_cuotas_custom is not None:
                    adicional = float(pricing_obj.markup_adicional_cuotas_custom)
                else:
                    adicional = obtener_markup_adicional_cuotas(db, contexto.constantes)

                cuotas_config = {
                    "precio_3_cuotas": 17,
                    "precio_6_cuotas": 14,
                    "precio_9_cuotas": 13,
                    "precio_12_cuotas": 23,
                }
                for campo, pricelist_cuota in cuotas_config.items():
                    try:
                        cal_cuota = calcular_precio_producto(
                            db=db,
                            costo=costo_ars,
                            moneda_costo="ARS",
                            iva=producto.iva,
                            envio=costo_envio,
                            subcategoria_id=producto.subcategoria_id,
                            pricelist_id=pricelist_cuota,
                            markup_objetivo=request.markup_objetivo,
                            tipo_cambio=tipo_cambio,
                            adicional_markup=adicional,
                            contexto=contexto,
                        )
                        if "error" not in cal_cuota:
                            precio_cuota = round(cal_cuota["precio"], 2)
                            if precio_cuota > 0:
                                setattr(pricing_obj, campo, precio_cuota)
                    except Exception as exc_cuota:
                        logger.warning(
                            "Error calculando cuota %s para item %s: %s",
                            campo,
                            item_id,
                            exc_cuota,
                        )

            # Every stored % and the Web Transferencia price follow the new prices (web-transf-congruente L1)
            recalcular_tras_cambio_de_precio(
                db, [item_id], MOTIVO_CLASICA, usuario_id=current_user.id, contexto=contexto
            )

            db.commit()

            res["precio_nuevo"] = float(round(precio_nuevo))  # the price stored, the one markup_real is of
            res["markup_real"] = markup_real
            res["ok"] = True

        except Exception as exc:
            logger.error("Error en markup masivo item_id=%s: %s", item_id, exc)
            try:
                db.rollback()
            except Exception:
                logger.exception("Rollback falló en markup masivo item_id=%s", item_id)
            res["error"] = str(exc)

        resultados.append(res)

    ok_count = sum(1 for r in resultados if r["ok"])
    error_count = len(resultados) - ok_count

    if ok_count:
        from app.services.auditoria_service import registrar_auditoria
        from app.models.auditoria import TipoAccion

        registrar_auditoria(
            db=db,
            usuario_id=current_user.id,
            tipo_accion=TipoAccion.MODIFICACION_MASIVA,
            es_masivo=True,
            productos_afectados=ok_count,
            valores_nuevos={
                "accion": "aplicar_markup_masivo",
                "markup_objetivo": request.markup_objetivo,
                "pricelist_id": request.pricelist_id,
                "recalcular_cuotas": request.recalcular_cuotas,
                **({"sobre_costo": "tp"} if sobre_tp is not None else {}),
                "item_ids": [r["item_id"] for r in resultados if r["ok"]],
            },
            comentario="Aplicación masiva de markup ML Clásica",
        )

    return {
        "total": len(resultados),
        "ok": ok_count,
        "errores": error_count,
        "resultados": resultados,
    }
