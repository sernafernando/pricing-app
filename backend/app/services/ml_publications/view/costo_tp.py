"""The "Costos TP" tick of Publicaciones ML (owner 30/12): with it, the publications whose store is the TP-Link one
are priced over today's Costo TP of their product, and the rest over the costo SI, as Métricas ML does.

Off unless a request of the screen passes a `CostosTp`: the automatic processes that price publications through the
same functions (hay mejores, Tienda, the stock audit) never do, so their figures stay over the costo SI.

A TP publication without a Costo TP has no markup and says why (`REASON_SIN_COSTO_TP`); one whose cost could not be
read says that instead (`REASON_COSTO_TP_NO_LEIDO`). Neither ever falls back to the costo SI.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence

from sqlalchemy import Text, any_, literal, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.ml_publications import MlItem
from app.services.combos.componentes import CombosNoSincronizados
from app.services.ml_orders_ingestion.tp_cost_resolver import costos_hoy
from app.services.tiendas_oficiales import TPLINK_CLAVE, require_store_ids_for_clave

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CostoTp:
    """Today's Costo TP of a product: the amount as loaded in its currency, the rate of a USD one, its pesos, and whether it is
    GBP's list cost standing in for a product never on the TP-Link list."""

    amount: float
    currency: str
    tipo_cambio: Optional[float]
    costo_ars: float
    es_lista_gbp: bool


@dataclass(frozen=True)
class CostosTp:
    """The tick, on: the TP stores (`leer_costos_tp` reads the costs, over the session of each read: an export page
    has its own)."""

    store_ids: frozenset[int]


OK, SIN_COSTO, NO_LEIDO = "ok", "sin_costo", "no_leido"
POR_VARIACION, SIN_PRODUCTO = "por_variacion", "sin_producto"


@dataclass(frozen=True)
class PublicacionTp:
    """What a TP publication shows of the tick: the Costo TP of the product its markup is over, or why there is no
    single one (its product has none, it could not be read, each variation has its own product, or it has no product).
    `costos`: the ones read, by product (None: not read), for its variations."""

    estado: str
    costo: Optional[CostoTp] = None
    costos: Optional[Mapping[int, CostoTp]] = None

    @classmethod
    def de(cls, products: Iterable[Optional[int]], costos: Optional[Mapping[int, CostoTp]]) -> PublicacionTp:
        """`products`: the ones of the units its markup prices."""
        found = {product for product in products if product is not None}
        if not found:
            return cls(SIN_PRODUCTO, costos=costos)
        if costos is None:
            return cls(NO_LEIDO)
        if len(found) > 1:
            return cls(POR_VARIACION, costos=costos)
        cost = costos.get(found.pop())
        return cls(SIN_COSTO if cost is None else OK, cost, costos)


def publicaciones_tp(db: Session, item_ids: Sequence[str], tp: CostosTp) -> set[str]:
    """The publications of `item_ids` in the TP stores, by the store the screen shows and filters by (`ml_items`)."""
    if not item_ids:
        return set()
    wanted = literal(list(item_ids), ARRAY(Text))
    query = select(MlItem.item_id).where(
        MlItem.item_id == any_(wanted), MlItem.official_store_id.in_(sorted(tp.store_ids))
    )
    return set(db.execute(query).scalars())


def leer_costos_tp(db: Session, item_ids: Iterable[int]) -> Optional[dict[int, CostoTp]]:
    """`costos_hoy` for the screen, in a savepoint: a product without a Costo TP is absent, and None (logged) means the
    costs could not be read, never a guess."""
    try:
        with db.begin_nested():
            found = costos_hoy(db, item_ids)
    except (CombosNoSincronizados, SQLAlchemyError):
        logger.exception("Publicaciones ML: today's Costo TP could not be read")
        return None
    return {
        item_id: CostoTp(
            float(c.costo),
            c.moneda,
            None if c.tipo_cambio is None else float(c.tipo_cambio),
            float(c.costo_ars),
            c.es_lista_gbp,
        )
        for item_id, c in found.items()
    }


def costos_tp_activos(db: Session) -> CostosTp:
    """The tick, on, for a request. Raises `StoreClaveNotConfigured` when no store is the TP-Link one: showing every publication over the costo SI under the tick would be a wrong figure."""
    return CostosTp(frozenset(require_store_ids_for_clave(db, TPLINK_CLAVE)))


def costo_tp_out(tp: PublicacionTp) -> dict[str, Any]:
    """The Costo TP cell of a TP publication's row."""
    if tp.costo is None:
        return {"estado": tp.estado}
    return {"estado": tp.estado, **asdict(tp.costo)}


def costo_tp_de_variacion(tp: PublicacionTp, product: Optional[int]) -> dict[str, Any]:
    """The Costo TP cell of one of its variations, by the variation's product."""
    return costo_tp_out(PublicacionTp.de([product], tp.costos))
