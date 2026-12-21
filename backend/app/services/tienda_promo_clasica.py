"""The promotion that set each product's Clásica price, for Tienda's Precio Clásica column.

Owner 21/12 (the rule): "el precio tiene que ser el del que puso el precio de clásica, si el precio de clásica se pone
al elegir una promo, esa promo es la que se tiene que ver". The Clásica price (`productos_pricing.precio_lista_ml`) is
set from a promotion by `promo_price_propagation.recompute_item`, which records the winner in `producto_precio_origen`
(`column_key='precio_lista_ml'`, `origen='promo'`, `promo_id`, `mla`). That promotion, and only it, is shown, with the
detail of the Publicaciones ML panel (the mirror's row, `derivar_application_status`, the panel's markups).

Nothing is shown when the price was not set by a promotion (manual edit or no origin), when the origin's MLA is not
one of the product's Clásica publications, when the promotion is no longer in the mirror, or when its price is not the
Clásica price shown (a later manual edit). A promotion whose price differs from the Clásica price never appears: the
earlier read took every active promo of the Clásica MLA and showed a $53.000 "PREMIUM DICIEMBRE" campaign over a
$45.105 Clásica price.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.services.ml_promotions_pricing import (
    enriquecer_markup_por_promo,
    resolver_contextos_promos,
    resolver_sell_in_out_para_mlas,
)
from app.services.ml_promotions_service import derivar_application_status, fetch_display_promotions_for_mlas
from app.models.producto_precio_origen import ProductoPrecioOrigen
from app.services.sell_out.alcance import stores_por_mla

logger = get_logger(__name__)

# The payload keys the cell shows (the co-funded cost split); the rest of ML's object stays out of the listing.
_PAYLOAD_SHOWN = ("seller_percentage", "meli_percentage")

# The Clásica price list (`publicaciones_ml.pricelist_id`), the list Tienda's `precio_lista_ml` prices.
PRICELIST_CLASICA = 4
# The pricing column the Clásica price lives in (`producto_precio_origen.column_key`).
COLUMNA_CLASICA = "precio_lista_ml"
# ML prices are whole pesos; the stored Clásica price may carry cents. Anything further apart is another price.
TOLERANCIA_PRECIO = 1.0


class OrigenPromo(NamedTuple):
    """The promotion that last set a product's Clásica price (`producto_precio_origen`)."""

    promo_id: str
    mla: str


def origenes_promo_clasica(db: Session, item_ids: Iterable[int]) -> Dict[int, OrigenPromo]:
    """Per product, the promotion that set its Clásica price: one read for the page. Manual or absent origins are out."""
    ids = list(item_ids)
    if not ids:
        return {}
    rows = (
        db.query(ProductoPrecioOrigen.item_id, ProductoPrecioOrigen.promo_id, ProductoPrecioOrigen.mla)
        .filter(
            ProductoPrecioOrigen.item_id.in_(ids),
            ProductoPrecioOrigen.column_key == COLUMNA_CLASICA,
            ProductoPrecioOrigen.origen == "promo",
        )
        .all()
    )
    return {item_id: OrigenPromo(promo_id, mla) for item_id, promo_id, mla in rows if promo_id and mla}


def _es_el_precio(promo: Mapping[str, Any], precio: Optional[float]) -> bool:
    if precio is None or promo.get("price") is None:
        return False
    return abs(float(promo["price"]) - float(precio)) <= TOLERANCIA_PRECIO


def promos_clasica_activas_por_item(
    db: Session,
    pubs_by_item: Mapping[int, Iterable[Any]],
    precio_clasica_por_item: Mapping[int, Optional[float]],
) -> Dict[int, List[Dict[str, Any]]]:
    """Per product, the promotion that set its Clásica price, as the panel shows it (a one-element list).

    `precio_clasica_por_item` is the Clásica price the column shows; the promotion's price must be that price. A
    product whose Clásica price was not set by a promotion is absent. The header units are resolved in one store read
    for the page (`resolver_contextos_promos`), never publication by publication. Fail-open: when the origins, the
    mirror or the markups cannot be read the listing shows no promotion rather than failing.
    """
    clasicas_by_item = {
        item_id: {pub.mla for pub in pubs if pub.pricelist_id == PRICELIST_CLASICA and pub.mla}
        for item_id, pubs in pubs_by_item.items()
    }
    try:
        with db.begin_nested():  # a failed read leaves the listing's session usable
            origenes = origenes_promo_clasica(db, [item_id for item_id, mlas in clasicas_by_item.items() if mlas])
    except Exception:
        logger.warning("Tienda: the Clásica price origins could not be read", exc_info=True)
        return {}
    origen_by_item = {
        item_id: origen for item_id, origen in origenes.items() if origen.mla in clasicas_by_item.get(item_id, ())
    }
    if not origen_by_item:
        return {}
    try:
        promos_by_mla = fetch_display_promotions_for_mlas(sorted({origen.mla for origen in origen_by_item.values()}))
    except Exception:
        logger.warning("Tienda: the Clásica promotions could not be read", exc_info=True)
        return {}

    elegida_by_item: Dict[int, Dict[str, Any]] = {}
    for item_id, origen in origen_by_item.items():
        promos = derivar_application_status([dict(promo) for promo in promos_by_mla.get(origen.mla, [])])
        elegida = next((promo for promo in promos if promo.get("promotion_id") == origen.promo_id), None)
        if elegida is not None and _es_el_precio(elegida, precio_clasica_por_item.get(item_id)):
            elegida_by_item[item_id] = elegida
    if not elegida_by_item:
        return {}
    activas_by_mla: Dict[str, List[Dict[str, Any]]] = {}
    for item_id, promo in elegida_by_item.items():
        activas_by_mla.setdefault(origen_by_item[item_id].mla, []).append(promo)

    try:
        with db.begin_nested():  # a failed markup read leaves the listing's session usable
            contextos = resolver_contextos_promos(db, activas_by_mla.keys())
            # c/ SO is scoped to each MLA's official store, as the panel reads it: one batch per store on the page.
            store_by_mla = stores_por_mla(db, set(activas_by_mla))
            mlas_by_store: Dict[Optional[int], List[str]] = {}
            for mla in activas_by_mla:
                mlas_by_store.setdefault(store_by_mla.get(mla), []).append(mla)
            for mlas in mlas_by_store.values():
                batch = resolver_sell_in_out_para_mlas(db, mlas)
                for mla in mlas:
                    enriquecer_markup_por_promo(
                        db, mla, activas_by_mla[mla], sell_in_out=True, batch=batch, context=contextos.get(mla)
                    )
    except Exception:
        logger.warning("Tienda: the Clásica promotions' markups could not be read", exc_info=True)
        return {}
    for promos in activas_by_mla.values():
        for promo in promos:
            payload = promo.get("payload") or {}
            promo["payload"] = {key: payload[key] for key in _PAYLOAD_SHOWN if key in payload}
    return {item_id: [promo] for item_id, promo in elegida_by_item.items()}
