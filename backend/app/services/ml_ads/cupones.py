"""Coupon spend report for the ML Ads Cupones tab: sums of `ml_order_discount_lines` (`type='coupon'`).

Read-only. Sale day = MAX(`ml_payments_ops.date_approved`) of relevant payments (same rule as Ventas /
discounts pending). Official store = current `mlp_official_store_id` of the line's MLA. No new ingest and no
effect on Métricas.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_payments import MlPaymentOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.sell_out.alcance import stores_por_mla

Agrupar = Literal["cupon", "tienda", "mla", "campania"]
AGRUPAR: frozenset[str] = frozenset({"cupon", "tienda", "mla", "campania"})


@dataclass(frozen=True)
class CuponesGrupo:
    key: str
    label: str
    amount_seller: Decimal
    amount_total: Decimal
    ventas: int
    unidades: int


@dataclass(frozen=True)
class CuponesReport:
    desde: date
    hasta: date
    agrupar: Agrupar
    amount_seller: Decimal
    amount_total: Decimal
    ventas: int
    unidades: int
    grupos: list[CuponesGrupo]


def _money(value: Decimal | None) -> Decimal:
    return Decimal("0") if value is None else Decimal(value)


def _sale_days(db: Session, desde: date, hasta: date) -> dict[int, date]:
    """order_id → sale day for orders with a relevant payment approved in `[desde, hasta]`."""
    day = func.max(MlPaymentOps.date_approved)
    stmt = (
        select(MlPaymentOps.order_id, day)
        .where(
            MlPaymentOps.status.in_(sorted(RELEVANT_PAYMENT_STATUSES)),
            MlPaymentOps.date_approved.isnot(None),
        )
        .group_by(MlPaymentOps.order_id)
        .having(and_(func.date(day) >= desde, func.date(day) <= hasta))
    )
    out: dict[int, date] = {}
    for order_id, sale_at in db.execute(stmt):
        if sale_at is None:
            continue
        when = sale_at.date() if isinstance(sale_at, datetime) else sale_at
        out[int(order_id)] = when
    return out


def _store_labels(db: Session, store_ids: set[int]) -> dict[int, str]:
    if not store_ids:
        return {}
    rows = db.query(MlTiendaOficial.store_id, MlTiendaOficial.nombre).filter(MlTiendaOficial.store_id.in_(store_ids))
    return {int(store_id): str(nombre) for store_id, nombre in rows}


def _group_key(agrupar: Agrupar, *, coupon_id, campaign_id, meli_campaign, item_id, store_id) -> tuple[str, str]:
    if agrupar == "cupon":
        if coupon_id is None:
            return ("sin_cupon", "Sin cupón")
        return (str(int(coupon_id)), f"Cupón #{int(coupon_id)}")
    if agrupar == "mla":
        mla = (item_id or "").strip() or "sin_mla"
        return (mla, mla if mla != "sin_mla" else "Sin publicación")
    if agrupar == "campania":
        if meli_campaign:
            return (str(meli_campaign), str(meli_campaign))
        if campaign_id is not None:
            return (str(int(campaign_id)), f"Campaña #{int(campaign_id)}")
        return ("sin_campania", "Sin campaña")
    # tienda
    if store_id is None:
        return ("sin_tienda", "Sin tienda")
    return (str(int(store_id)), f"Tienda {int(store_id)}")


def cupones_report(db: Session, desde: date, hasta: date, agrupar: Agrupar) -> CuponesReport:
    """Coupon lines of sales whose accreditation day falls in `[desde, hasta]`, grouped as asked."""
    if agrupar not in AGRUPAR:
        raise ValueError(f"agrupar must be one of {sorted(AGRUPAR)}")

    sale_days = _sale_days(db, desde, hasta)
    if not sale_days:
        empty = CuponesReport(
            desde=desde,
            hasta=hasta,
            agrupar=agrupar,
            amount_seller=Decimal("0"),
            amount_total=Decimal("0"),
            ventas=0,
            unidades=0,
            grupos=[],
        )
        return empty

    order_ids = list(sale_days.keys())
    lines = (
        db.query(MlOrderDiscountLine)
        .filter(MlOrderDiscountLine.type == "coupon", MlOrderDiscountLine.order_id.in_(order_ids))
        .all()
    )

    mlas = {str(line.item_id) for line in lines if line.item_id}
    stores = stores_por_mla(db, mlas) if agrupar == "tienda" else {}
    names = _store_labels(db, {sid for sid in stores.values() if sid is not None}) if agrupar == "tienda" else {}

    buckets: dict[str, dict] = {}
    for line in lines:
        store_id = stores.get(str(line.item_id)) if agrupar == "tienda" else None
        key, label = _group_key(
            agrupar,
            coupon_id=line.coupon_id,
            campaign_id=line.campaign_id,
            meli_campaign=line.meli_campaign,
            item_id=line.item_id,
            store_id=store_id,
        )
        if agrupar == "tienda" and store_id is not None:
            label = names.get(int(store_id), f"Tienda {int(store_id)}")
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "key": key,
                "label": label,
                "amount_seller": Decimal("0"),
                "amount_total": Decimal("0"),
                "unidades": 0,
                "orders": set(),
            }
            buckets[key] = bucket
        bucket["amount_seller"] += _money(line.amount_seller)
        bucket["amount_total"] += _money(line.amount_total)
        bucket["unidades"] += int(line.quantity or 0)
        bucket["orders"].add(int(line.order_id))

    grupos = [
        CuponesGrupo(
            key=b["key"],
            label=b["label"],
            amount_seller=b["amount_seller"],
            amount_total=b["amount_total"],
            ventas=len(b["orders"]),
            unidades=b["unidades"],
        )
        for b in buckets.values()
    ]
    grupos.sort(key=lambda g: (-g.amount_seller, g.label))

    all_orders: set[int] = set()
    amount_seller = Decimal("0")
    amount_total = Decimal("0")
    unidades = 0
    for g in grupos:
        amount_seller += g.amount_seller
        amount_total += g.amount_total
        unidades += g.unidades
    for b in buckets.values():
        all_orders |= b["orders"]

    return CuponesReport(
        desde=desde,
        hasta=hasta,
        agrupar=agrupar,
        amount_seller=amount_seller,
        amount_total=amount_total,
        ventas=len(all_orders),
        unidades=unidades,
        grupos=grupos,
    )
