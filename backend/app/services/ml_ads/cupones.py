"""Coupon spend report for the ML Ads Cupones tab: sums of `ml_order_discount_lines` (`type='coupon'`).

Read-only. Sale day = MAX(`ml_payments_ops.date_approved`) as a Buenos Aires calendar day (Ventas /
accreditation). Official store = current `mlp_official_store_id` of the line's MLA (not the store at sale
time). `agrupar=cupon` keys on `meli_campaign`. Units count once per `(order_id, item_index)`. No new ingest
and no effect on Métricas.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Optional, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Date, and_, cast, func, select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_payments import MlPaymentOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.sell_out.alcance import stores_por_mla

Agrupar = Literal["cupon", "tienda", "mla", "campania"]
AGRUPAR: frozenset[str] = frozenset({"cupon", "tienda", "mla", "campania"})
BUSINESS_TZ = ZoneInfo(BUSINESS_TIMEZONE)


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


def _utc_window(desde: date, hasta: date) -> tuple[datetime, datetime]:
    """`[desde 00:00, hasta+1 00:00)` in Buenos Aires, as UTC bounds for `date_approved`."""
    start = datetime.combine(desde, time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    end = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    return start, end


def _business_day(expr, *, sqlite: bool):
    """SQL: Buenos Aires calendar day of a timestamptz (`date_approved`)."""
    if sqlite:
        # SQLite stores the UTC wall clock as text; Buenos Aires is fixed UTC-3 (no DST).
        offset = datetime.now(BUSINESS_TZ).utcoffset() or timedelta(0)
        return func.date(expr, f"{int(offset.total_seconds() // 3600):+d} hours")
    return cast(func.timezone(BUSINESS_TIMEZONE, expr), Date)


def _sale_days(db: Session, desde: date, hasta: date) -> dict[int, date]:
    """order_id → Buenos Aires sale day for orders whose accreditation day falls in `[desde, hasta]`."""
    sqlite = db.get_bind().dialect.name == "sqlite"
    start_utc, end_utc = _utc_window(desde, hasta)
    approved_at = func.max(MlPaymentOps.date_approved)
    sale_day = _business_day(approved_at, sqlite=sqlite)
    stmt = (
        select(MlPaymentOps.order_id, sale_day)
        .where(
            MlPaymentOps.status.in_(sorted(RELEVANT_PAYMENT_STATUSES)),
            MlPaymentOps.date_approved.isnot(None),
            MlPaymentOps.date_approved >= start_utc,
            MlPaymentOps.date_approved < end_utc,
        )
        .group_by(MlPaymentOps.order_id)
        .having(and_(sale_day >= desde, sale_day <= hasta))
    )
    out: dict[int, date] = {}
    for order_id, when in db.execute(stmt):
        if when is None:
            continue
        out[int(order_id)] = when.date() if isinstance(when, datetime) else when
    return out


def _store_labels(db: Session, store_ids: set[int]) -> dict[int, str]:
    if not store_ids:
        return {}
    rows = db.query(MlTiendaOficial.store_id, MlTiendaOficial.nombre).filter(MlTiendaOficial.store_id.in_(store_ids))
    return {int(store_id): str(nombre) for store_id, nombre in rows}


def _group_key(agrupar: Agrupar, *, campaign_id, meli_campaign, item_id, store_id) -> tuple[str, str]:
    if agrupar == "cupon":
        # Prod: coupon_id is unique per line; the reusable coupon identity is meli_campaign (C-MLA / P-MLA).
        if meli_campaign:
            text = str(meli_campaign).strip()
            if text:
                return (text, text)
        return ("sin_campania", "Sin campaña")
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


def cupones_report(
    db: Session, desde: date, hasta: date, agrupar: Agrupar, store_ids: Optional[set[int]] = None
) -> CuponesReport:
    """Coupon lines of sales whose accreditation day falls in `[desde, hasta]`, grouped as asked. `store_ids` (a
    TP-Link-only user): only lines of MLAs currently in those stores; a line with no known store is left out."""
    if agrupar not in AGRUPAR:
        raise ValueError(f"agrupar must be one of {sorted(AGRUPAR)}")

    sale_days = _sale_days(db, desde, hasta)
    if not sale_days:
        return CuponesReport(
            desde=desde,
            hasta=hasta,
            agrupar=agrupar,
            amount_seller=Decimal("0"),
            amount_total=Decimal("0"),
            ventas=0,
            unidades=0,
            grupos=[],
        )

    order_ids = list(sale_days.keys())
    lines = (
        db.query(MlOrderDiscountLine)
        .filter(MlOrderDiscountLine.type == "coupon", MlOrderDiscountLine.order_id.in_(order_ids))
        .all()
    )

    mlas = {str(line.item_id) for line in lines if line.item_id}
    stores = stores_por_mla(db, mlas) if agrupar == "tienda" or store_ids is not None else {}
    if store_ids is not None:
        lines = [line for line in lines if stores.get(str(line.item_id)) in store_ids]
    names = _store_labels(db, {sid for sid in stores.values() if sid is not None}) if agrupar == "tienda" else {}

    buckets: dict[str, dict] = {}
    report_items: dict[tuple[int, int], int] = {}
    for line in lines:
        store_id = stores.get(str(line.item_id)) if agrupar == "tienda" else None
        key, label = _group_key(
            agrupar,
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
                "orders": set(),
                "items": {},  # (order_id, item_index) → quantity (once)
            }
            buckets[key] = bucket
        bucket["amount_seller"] += _money(line.amount_seller)
        bucket["amount_total"] += _money(line.amount_total)
        bucket["orders"].add(int(line.order_id))
        item_key = (int(line.order_id), int(line.item_index))
        qty = int(line.quantity or 0)
        if item_key not in bucket["items"]:
            bucket["items"][item_key] = qty
        if item_key not in report_items:
            report_items[item_key] = qty

    grupos = [
        CuponesGrupo(
            key=b["key"],
            label=b["label"],
            amount_seller=b["amount_seller"],
            amount_total=b["amount_total"],
            ventas=len(b["orders"]),
            unidades=sum(b["items"].values()),
        )
        for b in buckets.values()
    ]
    grupos.sort(key=lambda g: (-g.amount_seller, g.label))

    all_orders: set[int] = set()
    amount_seller = Decimal("0")
    amount_total = Decimal("0")
    for g in grupos:
        amount_seller += g.amount_seller
        amount_total += g.amount_total
    for b in buckets.values():
        all_orders |= b["orders"]

    return CuponesReport(
        desde=desde,
        hasta=hasta,
        agrupar=agrupar,
        amount_seller=amount_seller,
        amount_total=amount_total,
        ventas=len(all_orders),
        unidades=sum(report_items.values()),
        grupos=grupos,
    )
