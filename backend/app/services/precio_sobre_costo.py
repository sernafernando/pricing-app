"""Calculating and saving a product's price over the cost the user chose: the costo SI, as always, or today's Costo TP
(Publicaciones ML, "Costos TP").

A product has one price per list, shared by every store. So a save over the Costo TP says which publications move
(`alcance`) and is refused while another store's are among them, until the user confirms it (`exigir_confirmacion`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal, Optional

from fastapi import HTTPException, status
from sqlalchemy import exists, func
from sqlalchemy.orm import Session

from app.core.exceptions import ErrorCode, api_error
from app.models.ml_publications import MlItem, MlItemProductLink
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
    """What a save moves: the lists it rewrites, the active publications on them by store (`sin_lista` of them on a list
    the ERP does not give, so they may move), and whether the product's Web Transferencia price follows it."""

    listas: list[int]
    tiendas: list[TiendaAlcanzada]
    web_transferencia: bool
    sin_lista: int = 0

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
    costos = _costos_tp(db, [item_id])
    if item_id not in costos:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, SIN_COSTO_TP_ERROR)
    return costos[item_id].costo_ars, FUENTE_COSTO_TP


def _costos_tp(db: Session, item_ids: Iterable[int]):
    costos = leer_costos_tp(db, item_ids)
    if costos is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No se pudo leer el Costo TP: probá de nuevo")
    return costos


def _avisos(db: Session, item_ids: Iterable[int], listas: Iterable[int]) -> list[tuple[int, Optional[int], int]]:
    """(product, store, active publications) on those lists, with the list the ERP gives each publication."""
    return (
        db.query(PublicacionML.item_id, MlItem.official_store_id, func.count())
        .join(MlItem, PublicacionML.mla == MlItem.item_id)
        .filter(
            PublicacionML.item_id.in_(list(item_ids)),
            PublicacionML.pricelist_id.in_(list(listas)),
            MlItem.status == "active",
            MlItem.gone_at.is_(None),
        )
        .group_by(PublicacionML.item_id, MlItem.official_store_id)
        .all()
    )


def _avisos_sin_lista(db: Session, item_ids: Iterable[int]) -> list[tuple[int, Optional[int], int]]:
    """(product, store, active publications) linked to the product whose list for it the ERP does not say (none, or
    it has the publication under another product): counted as moved, never left out in silence."""
    con_lista = exists().where(
        PublicacionML.mla == MlItem.item_id,
        PublicacionML.item_id == MlItemProductLink.producto_item_id,
        PublicacionML.pricelist_id.isnot(None),
    )
    producto = MlItemProductLink.producto_item_id
    return (
        db.query(producto, MlItem.official_store_id, func.count(MlItem.item_id.distinct()))
        .join(MlItem, MlItemProductLink.item_id == MlItem.item_id)
        .filter(producto.in_(list(item_ids)), MlItem.status == "active", MlItem.gone_at.is_(None), ~con_lista)
        .group_by(producto, MlItem.official_store_id)
        .all()
    )


GrupoEnMasa = Literal["solo_tp", "compartido", "sin_costo_tp", "otras_tiendas"]


@dataclass(frozen=True)
class ProductoEnMasa:
    """A product of a bulk markup over the Costo TP: whether it is calculated ("solo_tp"), only when the user includes
    the shared ones ("compartido", its Clásica is also the price of `otras_tiendas` publications), or stays out."""

    grupo: GrupoEnMasa
    otras_tiendas: int
    costo_ars: Optional[float]

    def motivo_afuera(self, confirmadas: int) -> Optional[str]:
        """Why it stays out. `confirmadas`: the publications of other stores the user was told of and confirmed."""
        if self.grupo == "otras_tiendas":
            return "No tiene avisos activos de la tienda TP-Link en las listas que cambian"
        if self.grupo == "sin_costo_tp":
            return SIN_COSTO_TP_ERROR
        if self.otras_tiendas > confirmadas:
            return f"Comparte el precio con {self.otras_tiendas} avisos de otras tiendas: no se confirmó"
        return None


def clasificar_en_masa(db: Session, item_ids: list[int], recalcular_cuotas: bool) -> dict[int, ProductoEnMasa]:
    """The group of each product for a bulk Clásica over the Costo TP. 503 when that cost could not be read."""
    costos = _costos_tp(db, item_ids)
    por_plan = LISTAS["web"]
    tp = set(store_ids_for_clave(db, TPLINK_CLAVE))
    propios: dict[int, int] = {}
    ajenos: dict[int, int] = {}
    for item_id, store, avisos in _avisos(
        db, item_ids, por_plan.values() if recalcular_cuotas else [por_plan["clasica"]]
    ):
        cuenta = propios if store in tp else ajenos
        cuenta[item_id] = cuenta.get(item_id, 0) + avisos
    for item_id, store, avisos in _avisos_sin_lista(db, item_ids):
        if store not in tp:
            ajenos[item_id] = ajenos.get(item_id, 0) + avisos
    grupos: dict[int, ProductoEnMasa] = {}
    for item_id in item_ids:
        otras, costo = ajenos.get(item_id, 0), costos.get(item_id)
        if not propios.get(item_id):
            grupo: GrupoEnMasa = "otras_tiendas"
        elif costo is None:
            grupo = "sin_costo_tp"
        else:
            grupo = "compartido" if otras else "solo_tp"
        grupos[item_id] = ProductoEnMasa(grupo, otras, None if costo is None else costo.costo_ars)
    return grupos


def alcance(
    db: Session,
    item_id: int,
    lista_tipo: str,
    tipo_cuota: str = "clasica",
    recalcular_cuotas: bool = True,
) -> Alcance:
    """What saving that price moves."""
    por_plan = LISTAS[lista_tipo]
    es_clasica = tipo_cuota == "clasica"
    listas = list(por_plan.values()) if es_clasica and recalcular_cuotas else [por_plan[tipo_cuota]]
    filas: dict[Optional[int], int] = {store: n for _, store, n in _avisos(db, [item_id], listas)}
    sin_lista = 0
    for _, store, n in _avisos_sin_lista(db, [item_id]):
        filas[store] = filas.get(store, 0) + n
        sin_lista += n
    nombres = dict(db.query(MlTiendaOficial.store_id, MlTiendaOficial.nombre).all()) if filas else {}
    tp = set(store_ids_for_clave(db, TPLINK_CLAVE)) if filas else set()
    tiendas = [
        TiendaAlcanzada(
            store, "Sin tienda" if store is None else nombres.get(store, f"Tienda {store}"), store in tp, avisos
        )
        for store, avisos in filas.items()
    ]
    tiendas.sort(key=lambda t: (not t.es_tp, -t.avisos, t.nombre))
    sigue_web = False
    if lista_tipo == "web" and es_clasica:
        sigue_web = bool(
            db.query(ProductoPricing.participa_web_transferencia).filter(ProductoPricing.item_id == item_id).scalar()
        )
    return Alcance(listas, tiendas, sigue_web, sin_lista)


def exigir_confirmacion(movido: Alcance, confirmadas: int) -> None:
    """409 while the save moves more publications of other stores than the user was told of and confirmed. Before
    anything is written."""
    if movido.otras_tiendas > confirmadas:
        raise api_error(
            status.HTTP_409_CONFLICT,
            ErrorCode.OTRAS_TIENDAS,
            f"El precio es del producto: también cambia el de {movido.otras_tiendas} avisos de otras tiendas. "
            "Confirmalo para guardar.",
        )
