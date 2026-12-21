"""The promotion active on each product's Clásica publication, for Tienda's Precio Clásica column.

Owner 21/12: "traer la promo activa correspondiente al precio de clásica que figura con todo el detalle de la promo
tal como se ve en publicaciones ml". So the promotions are the very ones the Publicaciones ML panel lists under
"Activa ahora" for the Clásica publication: the mirror's rows (`fetch_display_promotions_for_mlas`, the panel's read in
one query for the page), `derivar_application_status` per publication, only `active`, and the panel's markups
(`enriquecer_markup_por_promo` with the sell in / sell out figure). No other listing's promotion and no PVP price.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.services.ml_promotions_pricing import (
    enriquecer_markup_por_promo,
    resolver_contextos_promos,
    resolver_sell_in_out_para_mlas,
)
from app.services.ml_promotions_service import derivar_application_status, fetch_display_promotions_for_mlas
from app.services.sell_out.alcance import stores_por_mla

logger = get_logger(__name__)

# The payload keys the cell shows (the co-funded cost split); the rest of ML's object stays out of the listing.
_PAYLOAD_SHOWN = ("seller_percentage", "meli_percentage")

# The Clásica price list (`publicaciones_ml.pricelist_id`), the list Tienda's `precio_lista_ml` prices.
PRICELIST_CLASICA = 4


def mla_clasica(pubs: Iterable[Any]) -> Optional[str]:
    """The product's Clásica publication: an active one first, then the lowest id (the order the rows were stored)."""
    clasicas = [pub for pub in pubs if pub.pricelist_id == PRICELIST_CLASICA and pub.mla]
    if not clasicas:
        return None
    return min(clasicas, key=lambda pub: (not pub.activo, pub.id)).mla


def promos_clasica_activas_por_item(
    db: Session, pubs_by_item: Mapping[int, Iterable[Any]]
) -> Dict[int, List[Dict[str, Any]]]:
    """Per product, the promotions active now on its Clásica publication, as the panel shows them.

    A product without a Clásica publication or without an active promotion on it is absent. The header units are
    resolved in one store read for the page (`resolver_contextos_promos`), never publication by publication. Fail-open:
    when the mirror or the markups cannot be read the listing shows no promotion rather than failing.
    """
    mla_by_item = {item_id: mla for item_id, pubs in pubs_by_item.items() if (mla := mla_clasica(pubs))}
    if not mla_by_item:
        return {}
    try:
        promos_by_mla = fetch_display_promotions_for_mlas(sorted(set(mla_by_item.values())))
    except Exception:
        logger.warning("Tienda: the Clásica promotions could not be read", exc_info=True)
        return {}

    activas_by_mla = {
        mla: [promo for promo in derivar_application_status(promos) if promo.get("application_status") == "active"]
        for mla, promos in promos_by_mla.items()
    }
    activas_by_mla = {mla: promos for mla, promos in activas_by_mla.items() if promos}
    if not activas_by_mla:
        return {}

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
    return {item_id: activas_by_mla[mla] for item_id, mla in mla_by_item.items() if mla in activas_by_mla}
