"""What we charge for a shipment, by zone and size (odoo-roadmap J), typed in Config Operaciones → Precios Envío.

- The zone is the cordón of the postcode, the one that decides what the shipment costs us. With a transport, it is the
  transport's: we charge the trip to it (owner, 28/12). `zone_of` is the only place that says so.
- The size is that of all the products of the sale in one parcel, with the cutoffs of Tamaños de bulto.
- What is not known is None: never a guess, and never $ 0. Then a person says it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.logistica import Logistica
from app.models.logistica_costo_cordon import LogisticaCostoCordon
from app.models.preparacion_etiquetas_config import CONFIG_ID, PreparacionEtiquetasConfig
from app.models.shipping_price import SIZES, ZONES, ShippingPrice
from app.models.tb_item import TBItem
from app.models.transporte import Transporte
from app.schemas.shipping_prices import PriceIn, PriceOut, PricesOut, ZoneOut
from app.services.costo_si.overrides import hoy
from app.services.logistica_costo_service import normalizar_cordon
from app.services.preparacion_etiquetas.clasificacion import MedidasProducto, bulto
from app.services.preparacion_etiquetas.envios import cortes_de

COMP_ID = 1


def zone_of(db: Session, postcode: Optional[str], transport_id: Optional[int]) -> Optional[str]:
    if transport_id is not None:
        postcode = db.scalar(select(Transporte.cp).where(Transporte.id == transport_id))
    digits = re.sub(r"\D", "", postcode or "")
    if not digits:
        return None
    zone = db.scalar(select(CodigoPostalCordon.cordon).where(CodigoPostalCordon.codigo_postal == digits))
    return zone if zone in ZONES else None


def size_of(db: Session, products: Sequence[tuple[int, int]]) -> Optional[str]:
    """Of (product, units). None when one of them has no measures, unless a side alone makes it a big one."""
    config = db.get(PreparacionEtiquetasConfig, CONFIG_ID)
    if config is None or not products:
        return None
    item = TBItem
    rows = db.execute(
        select(
            item.item_id, item.item_weight, item.item_volume, item.item_wide, item.item_large, item.item_higth
        ).where(item.comp_id == COMP_ID, item.item_id.in_({item_id for item_id, _ in products}))
    )
    measures = {item_id: MedidasProducto(*rest) for item_id, *rest in rows}
    size = bulto([(measures.get(item_id), units) for item_id, units in products], cortes_de(config)).tamano
    return size if size in SIZES else None


def price_of(db: Session, zone: Optional[str], size: Optional[str], day: Optional[date] = None) -> Optional[Decimal]:
    """With VAT, in force that day (today): the one of the latest date, and of that date the last typed."""
    return db.scalar(
        select(ShippingPrice.price)
        .where(ShippingPrice.zone == zone, ShippingPrice.size == size, ShippingPrice.valid_from <= (day or hoy()))
        .order_by(ShippingPrice.valid_from.desc(), ShippingPrice.id.desc())
        .limit(1)
    )


def table(db: Session) -> PricesOut:
    today = hoy()
    now: dict[tuple[str, str], ShippingPrice] = {}
    after: dict[tuple[str, str], ShippingPrice] = {}
    for price in db.scalars(select(ShippingPrice).order_by(ShippingPrice.valid_from, ShippingPrice.id)):
        key = (price.zone, price.size)
        if price.valid_from <= today:
            now[key] = price
        elif key not in after or after[key].valid_from == price.valid_from:
            after[key] = price
    costs = _costs(db, today)

    def cell(key: tuple[str, str]) -> Optional[PriceOut]:
        current, upcoming = now.get(key), after.get(key)
        if current is None and upcoming is None:
            return None
        return PriceOut(
            price=current and current.price,
            valid_from=current and current.valid_from,
            next_price=upcoming and upcoming.price,
            next_from=upcoming and upcoming.valid_from,
        )

    return PricesOut(
        zones=[
            ZoneOut(
                zone=zone,
                prices={size: cell((zone, size)) for size in SIZES},
                cost_min=min(costs.get(zone, []), default=None),
                cost_max=max(costs.get(zone, []), default=None),
            )
            for zone in ZONES
        ]
    )


def _costs(db: Session, today: date) -> dict[str, list[Decimal]]:
    """What each carrier in use charges us today, by zone: the last one typed, as Costos Envío shows it."""
    cost = LogisticaCostoCordon
    last = (
        select(func.max(cost.id)).where(cost.vigente_desde <= today).group_by(cost.logistica_id, cost.cordon)
    ).scalar_subquery()
    rows = db.execute(
        select(cost.cordon, cost.costo)
        .join(Logistica, Logistica.id == cost.logistica_id)
        .where(cost.id.in_(last), Logistica.activa.is_(True))
    ).all()
    return {zone: [amount for name, amount in rows if name == normalizar_cordon(zone)] for zone in ZONES}


class PastDate(ValueError):
    """It would be saved and change nothing: the price in force is of a later date."""


def save(db: Session, prices: Sequence[PriceIn], user_id: int) -> None:
    """All of them or none. The caller commits. Raises `PastDate`."""
    if any(p.valid_from < hoy() for p in prices):
        raise PastDate("La fecha no puede ser anterior a hoy")
    db.add_all(
        ShippingPrice(zone=p.zone, size=p.size, price=p.price, valid_from=p.valid_from, user_id=user_id) for p in prices
    )
    db.flush()
