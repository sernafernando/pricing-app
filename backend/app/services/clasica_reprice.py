"""The Clásica price (and its cuotas) at a target markup, for the automatic deletion's kept markup (clasica-auto-delete
S3): the same computation as `POST /precios/aplicar-markup-masivo` — the Clásica list (4) with no additional markup, the
price rounded to pesos, and each cuota list with the product's additional cuotas markup (else the global one).
"""

from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy.orm import Session

from app.models.producto import ProductoERP, ProductoPricing
from app.services.pricing_calculator import ContextoPricing, calcular_precio_producto

logger = logging.getLogger(__name__)

PRICELIST_CLASICA = 4
CUOTAS_PRICELISTS = {
    "precio_3_cuotas": 17,
    "precio_6_cuotas": 14,
    "precio_9_cuotas": 13,
    "precio_12_cuotas": 23,
}


def prices_at_markup(
    db: Session,
    producto: ProductoERP,
    pricing: ProductoPricing,
    markup_pct: float,
    costo_ars: Optional[float],
    costo_envio: float,
    contexto: ContextoPricing,
) -> Optional[dict[str, float]]:
    """The Clásica price and the cuotas prices at `markup_pct` (a %), or None when the Clásica price cannot be computed
    (unknown cost, no commission). A cuota that cannot be computed is left out (stays empty). `costo_envio` comes
    from the caller's batch read (`resolver_costos_envio_batch`, ERP fallback)."""
    common = dict(
        db=db,
        costo=costo_ars,
        moneda_costo="ARS",
        iva=producto.iva,
        envio=costo_envio,
        subcategoria_id=producto.subcategoria_id,
        markup_objetivo=markup_pct,
        contexto=contexto,
    )
    clasica = calcular_precio_producto(pricelist_id=PRICELIST_CLASICA, adicional_markup=0, **common)
    if "error" in clasica or not clasica.get("precio") or clasica["precio"] <= 0:
        return None
    prices: dict[str, float] = {"precio_lista_ml": float(round(clasica["precio"]))}

    if pricing.markup_adicional_cuotas_custom is not None:
        adicional = float(pricing.markup_adicional_cuotas_custom)
    else:
        adicional = float(contexto.constantes.get("markup_adicional_cuotas", 4.0))
    for column, pricelist_id in CUOTAS_PRICELISTS.items():
        cuota = calcular_precio_producto(pricelist_id=pricelist_id, adicional_markup=adicional, **common)
        if "error" in cuota:
            logger.warning("clasica reprice: item %s %s: %s", producto.item_id, column, cuota["error"])
            continue
        price = round(float(cuota["precio"]), 2)
        if price > 0:
            prices[column] = price
    return prices
