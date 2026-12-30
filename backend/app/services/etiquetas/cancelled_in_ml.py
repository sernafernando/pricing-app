"""Which labels are of a parcel ML cancelled, so the depot does not send them.

Our own copy of ML decides: its notifications refresh it within seconds. GBP's copy, only for a shipment ours does not
have. The order counts as well as the shipment, because ML cancels the order first; a pack goes out while one of its
orders is alive.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps

_CANCELLED = "cancelled"


def cancelled_in_ml(db: Session, shipping_ids: Iterable[str]) -> set[str]:
    # One loaded by hand is not a shipment of ML.
    ids = {int(i): i for i in shipping_ids if i.isascii() and i.isdigit() and len(i) <= 18}
    if not ids:
        return set()
    shipments = dict(
        db.execute(
            select(MlShipmentOps.shipment_id, MlShipmentOps.status).where(
                MlShipmentOps.shipment_id.in_(ids), MlShipmentOps.status.is_not(None)
            )
        )
        .tuples()
        .all()
    )
    orders: dict[int, set[str | None]] = defaultdict(set)
    for shipment_id, status in db.execute(
        select(MlOrdersOps.shipping_id, MlOrdersOps.status).where(MlOrdersOps.shipping_id.in_(ids))
    ):
        orders[shipment_id].add(status)
    found = {i for i, status in shipments.items() if status == _CANCELLED}
    found |= {i for i, statuses in orders.items() if statuses == {_CANCELLED}}
    if unknown := [text for number, text in ids.items() if number not in shipments and number not in orders]:
        in_gbp = select(MercadoLibreOrderShipping.mlshippingid).where(
            MercadoLibreOrderShipping.mlshippingid.in_(unknown), MercadoLibreOrderShipping.mlstatus == _CANCELLED
        )
        found |= {int(i) for i in db.scalars(in_gbp)}
    return {ids[i] for i in found}
