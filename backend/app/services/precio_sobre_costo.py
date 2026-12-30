"""Calculating and saving a product's price over the cost the user chose: the costo SI, as always, or today's Costo TP
(Publicaciones ML, "Costos TP").

A product has one price per list, shared by every store. So a save over the Costo TP says which publications move
(`alcance`) and is refused while another store's are among them, until the user confirms it (`exigir_confirmacion`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.exceptions import ErrorCode, api_error
from app.models.ml_publications import MlItem
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.producto import ProductoPricing
from app.models.publicacion_ml import PublicacionML
from app.services.ml_publications.view.costo_tp import leer_costos_tp
from app.services.pricing_calculator import costo_ars_y_fuente
from app.services.tiendas_oficiales import TPLINK_CLAVE, store_ids_for_clave

SobreCosto = Literal["si", "tp"]
FUENTE_COSTO_TP = "costo_tp"
SIN_COSTO_TP_ERROR = "El producto no tiene Costo TP: no se usa otro costo en su lugar"

# The list of each price: the Clásica first, then its cuotas, which a save of it rewrites when they are recalculated.
LISTAS = {
    "web": {"clasica": 4, "3": 17, "6": 14, "9": 13, "12": 23},
    "pvp": {"clasica": 12, "3": 18, "6": 19, "9": 20, "12": 21},
}


@dataclass(frozen=True)
class TiendaAlcanzada:
    store_id: Optional[int]
    nombre: str
    es_tp: bool
    avisos: int


@dataclass(frozen=True)
class Alcance:
    """What a save moves: the lists it rewrites, the active publications on them by store, and whether the product's
    Web Transferencia price follows it."""

    listas: list[int]
    tiendas: list[TiendaAlcanzada]
    web_transferencia: bool

    @property
    def otras_tiendas(self) -> int:
        return sum(t.avisos for t in self.tiendas if not t.es_tp)


def costo_para_calcular(
    db: Session, item_id: int, tipo_cambio: Optional[float], sobre_costo: SobreCosto
) -> tuple[Optional[float], Optional[str]]:
    """(cost in pesos, where it comes from) of a calculation. Over the Costo TP: 400 when the product has
    none, 503 when it could not be read; it never falls back to the costo SI. The caller checks who may see it."""
    if sobre_costo == "si":
        return costo_ars_y_fuente(db, item_id, tipo_cambio)
    costos = leer_costos_tp(db, [item_id])
    if costos is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No se pudo leer el Costo TP: probá de nuevo")
    if item_id not in costos:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, SIN_COSTO_TP_ERROR)
    return costos[item_id].costo_ars, FUENTE_COSTO_TP


def alcance(
    db: Session,
    item_id: int,
    lista_tipo: str,
    tipo_cuota: str = "clasica",
    recalcular_cuotas: bool = True,
    *,
    solo_cuotas: bool = False,
) -> Alcance:
    """What saving that price moves (`solo_cuotas`: recalculating the cuotas of the Clásica already saved). Active
    publications only, with the list the ERP gives each one."""
    por_plan = LISTAS[lista_tipo]
    es_clasica = tipo_cuota == "clasica" and not solo_cuotas
    if solo_cuotas:
        listas = [lista for plan, lista in por_plan.items() if plan != "clasica"]
    else:
        listas = list(por_plan.values()) if es_clasica and recalcular_cuotas else [por_plan[tipo_cuota]]
    filas = (
        db.query(MlItem.official_store_id, func.count())
        .join(PublicacionML, PublicacionML.mla == MlItem.item_id)
        .filter(
            PublicacionML.item_id == item_id,
            PublicacionML.pricelist_id.in_(listas),
            MlItem.status == "active",
            MlItem.gone_at.is_(None),
        )
        .group_by(MlItem.official_store_id)
        .all()
    )
    nombres = dict(db.query(MlTiendaOficial.store_id, MlTiendaOficial.nombre).all()) if filas else {}
    tp = set(store_ids_for_clave(db, TPLINK_CLAVE)) if filas else set()
    tiendas = [
        TiendaAlcanzada(
            store, "Sin tienda" if store is None else nombres.get(store, f"Tienda {store}"), store in tp, avisos
        )
        for store, avisos in filas
    ]
    tiendas.sort(key=lambda t: (not t.es_tp, -t.avisos, t.nombre))
    sigue_web = False
    if lista_tipo == "web" and es_clasica:
        sigue_web = bool(
            db.query(ProductoPricing.participa_web_transferencia).filter(ProductoPricing.item_id == item_id).scalar()
        )
    return Alcance(listas, tiendas, sigue_web)


def exigir_confirmacion(movido: Alcance, confirmado: bool) -> None:
    """409 while the save moves another store's publications and nobody confirmed it. Before anything is written."""
    if movido.otras_tiendas and not confirmado:
        raise api_error(
            status.HTTP_409_CONFLICT,
            ErrorCode.OTRAS_TIENDAS,
            f"El precio es del producto: también cambia el de {movido.otras_tiendas} avisos de otras tiendas. "
            "Confirmalo para guardar.",
        )
