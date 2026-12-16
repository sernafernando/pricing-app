"""
Service para recalcular markups de todos los productos con precio.

Extraído del endpoint /recalcular-markups para poder ejecutarse
tanto desde la API como desde scripts standalone.
"""

import logging
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.models.producto import ProductoERP, ProductoPricing
from app.services.envio_real_service import resolver_costos_envio_batch
from app.services.pricing_calculator import (
    VARIOS_DEFAULT,
    ContextoPricing,
    calcular_comision_ml_total,
    calcular_limpio,
    calcular_markup,
    calcular_markup_oferta,
    calcular_markup_rebate,
    costos_ars_actuales,
    limpio_web_transferencia,
    obtener_comision_base,
    obtener_constantes_pricing,
    obtener_grupo_subcategoria,
    obtener_tipo_cambio_actual,
    pct,
)

logger = logging.getLogger(__name__)


TAMANO_LOTE = 200


def recalcular_markups(db: Session, tamano_lote: int = TAMANO_LOTE) -> Dict:
    """
    Recalcula markups de todos los productos que tienen precio_lista_ml.

    In item-ordered chunks of `tamano_lote`, each locked first (`web_transferencia.bloquear_filas`) and committed, as
    the Web Transferencia worker does: one transaction over every row, flushed in PK order, could deadlock with a
    worker chunk (#2420). Idempotent, so a chunk that fails is redone by the next run.

    Returns:
        Dict con status, actualizados, errores
    """
    from app.services.web_transferencia import bloquear_filas

    actualizados = 0
    errores = 0

    ids = [
        item_id
        for (item_id,) in db.query(ProductoPricing.item_id)
        .filter(ProductoPricing.precio_lista_ml.isnot(None))
        .order_by(ProductoPricing.item_id)
        .all()
    ]
    tipo_cambio = obtener_tipo_cambio_actual(db, "USD")

    for inicio in range(0, len(ids), tamano_lote):
        pricings = list(bloquear_filas(db, ids[inicio : inicio + tamano_lote]).values())
        # Pre-fetch real shipping costs for the chunk in one batch query.
        # Items absent from the dict fall back to ProductoERP.envio (ERP value).
        chunk_ids = [p.item_id for p in pricings]
        envio_real_by_item: Dict[int, float] = resolver_costos_envio_batch(db, chunk_ids)
        costos = costos_ars_actuales(db, chunk_ids, tipo_cambio)  # costo SI (S13)

        for pricing in pricings:
            try:
                producto = db.query(ProductoERP).filter(ProductoERP.item_id == pricing.item_id).first()

                if not producto:
                    continue

                costo_ars = costos.get(pricing.item_id)
                if not costo_ars:  # unknown cost: never a made-up 0 % markup
                    logger.warning(
                        "costo_si pricing: item %s markup %s not recomputed: %s",
                        pricing.item_id,
                        "markup_calculado",
                        SIN_COSTO,
                    )
                    continue
                grupo_id = obtener_grupo_subcategoria(db, producto.subcategoria_id)
                # Use real shipping cost when available; fall back to ERP envio otherwise.
                costo_envio = envio_real_by_item.get(pricing.item_id)
                if costo_envio is None:
                    costo_envio = float(producto.envio or 0)

                markup = _markup_clasica(db, pricing, producto, costo_ars, costo_envio, grupo_id)
                if markup is None:
                    continue

                pricing.markup_calculado = markup
                actualizados += 1

            except Exception:
                errores += 1
                continue

        db.commit()
    return {"status": "success", "actualizados": actualizados, "errores": errores}


def limpio_y_markup(
    db: Session,
    producto: ProductoERP,
    precio: float,
    pricelist_id: int,
    grupo_id: int,
    costo_ars: Optional[float],
    costo_envio: float,
    constantes: Optional[Dict] = None,
    contexto: Optional[ContextoPricing] = None,
) -> Optional[Tuple[float, Optional[float]]]:
    """THE markup formula of a list price: (limpio, markup %) of `precio` on `pricelist_id` over `costo_ars`.

    None without a commission for that list; the markup is None when the cost is unknown (never a made-up 0). Every
    stored markup (`recalcular_markups_guardados`) and every figure an endpoint answers from a price comes from here.
    A batch passes its `contexto` so the commission and the constants are read once per batch, not per call.
    """
    if contexto is not None:
        comision_base = contexto.comision(pricelist_id, grupo_id)
        constantes = constantes if constantes is not None else contexto.constantes
    else:
        comision_base = obtener_comision_base(db, pricelist_id, grupo_id)
    if not comision_base:
        return None
    if constantes is None:
        constantes = obtener_constantes_pricing(db)  # once for both steps below
    comisiones = calcular_comision_ml_total(
        float(precio), comision_base, producto.iva, VARIOS_DEFAULT, db=db, constantes=constantes
    )
    limpio = calcular_limpio(
        float(precio),
        producto.iva,
        costo_envio,
        comisiones["comision_total"],
        db=db,
        constantes=constantes,
        grupo_id=grupo_id,
    )
    return limpio, (None if costo_ars is None else pct(calcular_markup(limpio, costo_ars)))


def _markup_clasica(
    db: Session,
    pricing: ProductoPricing,
    producto: ProductoERP,
    costo_ars: float,
    costo_envio: float,
    grupo_id: int,
    contexto: Optional[ContextoPricing] = None,
) -> Optional[float]:
    """`markup_calculado` (%) of the stored ML Clásica price over `costo_ars`; None without a list 4 commission."""
    calculo = limpio_y_markup(
        db, producto, pricing.precio_lista_ml, 4, grupo_id, costo_ars, costo_envio, contexto=contexto
    )
    return None if calculo is None else calculo[1]


# Public name: the Web Transferencia recompute targets this same live Clásica markup (`app.services.web_transferencia`).
markup_clasica_vivo = _markup_clasica


# Stored PVP markups: (price column, pricelist, markup column).
_PVP = (
    ("precio_pvp", 12, "markup_pvp"),
    ("precio_pvp_3_cuotas", 18, "markup_pvp_3_cuotas"),
    ("precio_pvp_6_cuotas", 19, "markup_pvp_6_cuotas"),
    ("precio_pvp_9_cuotas", 20, "markup_pvp_9_cuotas"),
    ("precio_pvp_12_cuotas", 21, "markup_pvp_12_cuotas"),
)

# Every stored markup this recompute owns, with the price it is a markup of.
MARKUPS_GUARDADOS = (
    ("precio_lista_ml", "markup_calculado"),
    ("precio_lista_ml", "markup_rebate"),
    ("precio_lista_ml", "markup_oferta"),
    ("precio_web_transferencia", "markup_web_real"),
) + tuple((precio, markup) for precio, _, markup in _PVP)

SIN_COSTO = "sin_costo"
SIN_TIPO_CAMBIO = "sin_tipo_cambio"
SIN_COMISION = "sin_comision"
SIN_PRECIO = "sin_precio"
SIN_IVA = "sin_iva"
ERROR_CALCULO = "error_calculo"

Omitido = Tuple[int, str, str]  # (item_id, markup column or "todos", reason)


def _positivo(valor) -> Optional[float]:
    return float(valor) if valor is not None and float(valor) > 0 else None


def recalcular_markups_guardados(
    db: Session, item_ids: Iterable[int], *, aislar: bool = True, contexto: Optional[ContextoPricing] = None
) -> List[Omitido]:
    """Rewrite the stored markups of `item_ids` over their current costo SI (owner L15: a costo SI change moves every
    figure computed from it; D4: from the STORED prices, which are never written). Returns what could not be
    recomputed; each one is also logged as a warning with the product, the markup and the reason, never skipped
    silently. Each product runs in its own savepoint (`aislar`): one that raises is rolled back alone and reported as
    "error_calculo". `aislar=False` only for the read-only impact simulation (`costo_si.impacto`), which cannot
    flush a savepoint; there an error raises. The constants, each subcategoría's group and each (list, group)
    commission are read once per call (`contexto`, or the caller's batch one), never per product."""
    from app.services.costo_si import lote

    ids = sorted({int(i) for i in item_ids if i is not None})
    filas = (
        db.query(ProductoPricing, ProductoERP)
        .join(ProductoERP, ProductoERP.item_id == ProductoPricing.item_id)
        .filter(ProductoPricing.item_id.in_(ids))
        .all()
        if ids
        else []
    )
    omitidos: List[Omitido] = []

    def omitir(item_id: int, campo: str, motivo: str) -> None:
        logger.warning("costo_si pricing: item %s markup %s not recomputed: %s", item_id, campo, motivo)
        omitidos.append((item_id, campo, motivo))

    if not filas:
        return omitidos
    tipo_cambio = obtener_tipo_cambio_actual(db, "USD")
    costos = lote.actuales(db, [p.item_id for p, _ in filas], tipo_cambio=tipo_cambio)
    envios = resolver_costos_envio_batch(db, [p.item_id for p, _ in filas])
    contexto = contexto if contexto is not None else ContextoPricing(db)
    constantes = contexto.constantes

    def calcular_uno(pricing: ProductoPricing, producto: ProductoERP) -> None:
        item_id = pricing.item_id
        costo = costos.get(item_id)
        if costo is None or not costo.costo_ars:
            sin_tasa = costo is not None and costo.costo is not None and costo.moneda == "USD"
            omitir(item_id, "todos", SIN_TIPO_CAMBIO if sin_tasa else SIN_COSTO)
            return
        if producto.iva is None:
            omitir(item_id, "todos", SIN_IVA)  # every net price divides by the VAT: nothing to recompute with
            return
        costo_ars = float(costo.costo_ars)
        envio = envios.get(item_id)
        envio = float(producto.envio or 0) if envio is None else envio
        grupo_id = contexto.grupo(producto.subcategoria_id)

        for precio_col, markup_col in MARKUPS_GUARDADOS:
            if _positivo(getattr(pricing, precio_col)) is None and getattr(pricing, markup_col) is not None:
                omitir(item_id, markup_col, SIN_PRECIO)  # a markup left without its price: nothing to recompute

        if _positivo(pricing.precio_lista_ml) is not None:
            markup = _markup_clasica(db, pricing, producto, costo_ars, envio, grupo_id, contexto)
            if markup is None:
                omitir(item_id, "markup_calculado", SIN_COMISION)
            else:
                pricing.markup_calculado = markup
            pricing.markup_rebate = calcular_markup_rebate(
                db, producto, pricing, tipo_cambio, costo_envio=envio, costo_ars=costo_ars, contexto=contexto
            )
            pricing.markup_oferta = calcular_markup_oferta(
                db, producto, tipo_cambio, costo_envio=envio, costo_ars=costo_ars, contexto=contexto
            )

        precio_web = _positivo(pricing.precio_web_transferencia)
        if precio_web is not None:
            limpio = limpio_web_transferencia(
                precio_web, producto.iva, constantes["comision_tienda_nube"], constantes["varios"]
            )
            pricing.markup_web_real = round((limpio - costo_ars) / costo_ars * 100, 2)

        for precio_col, pricelist_id, markup_col in _PVP:
            precio = _positivo(getattr(pricing, precio_col))
            if precio is None:
                continue
            calculo = limpio_y_markup(
                db, producto, precio, pricelist_id, grupo_id, costo_ars, envio, constantes, contexto=contexto
            )
            if calculo is None:
                omitir(item_id, markup_col, SIN_COMISION)
                continue
            setattr(pricing, markup_col, calculo[1])

    for pricing, producto in filas:
        if not aislar:
            calcular_uno(pricing, producto)
            continue
        try:
            # One savepoint per product: a product whose figures raise (bad data) is rolled back alone and reported;
            # the others are still recomputed, and the caller's price write is never lost to it.
            with db.begin_nested():
                calcular_uno(pricing, producto)
        except Exception:  # noqa: BLE001 -- isolated, logged with its traceback and reported
            logger.exception("pricing: item %s markups not recomputed: unexpected error", pricing.item_id)
            omitidos.append((pricing.item_id, "todos", ERROR_CALCULO))
    db.flush()
    return omitidos
