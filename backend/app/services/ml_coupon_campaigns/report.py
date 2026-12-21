"""The Cupones tab's per-campaign cross-check (ml-coupon-campaigns S1, S8). Read-only.

Lists the stored seller coupon campaigns live at some point of `[desde, hasta]` (Buenos Aires days). For each:
- "Según ML": `used_coupons` and `budget - remaining_budget` as the worker last stored them (`synced_at`);
- "Según nuestras ventas": the seller-funded coupon lines attributed to it (`attribution.attribute`) over the
  campaign's whole life, so both sides cover the same window: distinct orders and the sum of `amount_seller`;
- "Diferencia": ours minus ML's (orders minus used coupons, amount minus consumed).

Sales are counted as the Cupones report counts them (`services/ml_ads/cupones.py`): orders with a payment in a relevant
status (`RELEVANT_PAYMENT_STATUSES`), dated by the newest payment approval, so a cancelled order never counts. A fully
refunded order is left out of "Según nuestras ventas" and counted apart (`refunded_*`, `devueltas_orders`) so it can
be reconciled with ML; a partial refund keeps the order and counts the coupon net of the refunded share. ML's figures
always cover the campaign's whole life: `range_cuts_campaign` says when the range leaves part of it out. The range's
lines that wait for a pick (`ambiguous`) or have no campaign (`none`) are listed apart with their candidates.

Each campaign also carries its `aportes` (ml-coupon-campaigns S3): what its live coupon contributions cover of its
attributed cost over its life, on the Ads aportes rule (`contributions.coupon_aportes`), and `net_amount`, the cost
they leave. `attributed_daily` is that cost per campaign and sale day, the spend coupon contributions apply to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.ml_coupon_campaign import MlCouponAssignment, MlCouponCampaign
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.ml_coupon_campaigns.attribution import (
    AMBIGUOUS,
    NONE,
    Attribution,
    CampaignRule,
    CouponLine,
    LineKey,
    attribute,
)

BUSINESS_TZ = ZoneInfo(BUSINESS_TIMEZONE)


@dataclass(frozen=True)
class CampaignRow:
    campaign_id: int
    ml_id: str
    name: str
    status: Optional[str]
    start_date: Optional[datetime]
    finish_date: Optional[datetime]
    percentage: Optional[Decimal]
    max_discount: Optional[Decimal]
    synced_at: datetime
    ml_used_coupons: Optional[int]
    ml_consumed: Optional[Decimal]
    our_orders: int
    our_amount: Decimal
    diff_orders: Optional[int]
    diff_amount: Optional[Decimal]
    refunded_orders: int
    refunded_amount: Decimal
    range_cuts_campaign: bool  # ML's figures cover the campaign's whole life, beyond the range
    aportes: Decimal = Decimal("0")  # income: what the campaign's coupon contributions cover of `our_amount`
    net_amount: Decimal = Decimal("0")  # our_amount - aportes
    # ML's coupon screen, mirrored (S3): `our_orders` is "Cantidad de ventas" and `our_amount` "Presupuesto consumido".
    tienda: Optional[str] = None
    min_purchase: Optional[Decimal] = None
    gross: Decimal = Decimal("0")  # "Ventas brutas": the attributed orders' `total_amount`
    units: int = 0  # "Unidades vendidas"
    roi: Optional[Decimal] = None  # "Retorno de inversión": gross / our_amount


@dataclass(frozen=True)
class PendingLine:
    order_id: int
    detail_index: int
    item_index: int
    item_id: Optional[str]
    sold_at: datetime
    amount_seller: Decimal
    how: str
    candidates: tuple[int, ...]


@dataclass
class CampaignsReport:
    desde: date
    hasta: date
    synced_at: Optional[datetime]
    campaigns: list[CampaignRow] = field(default_factory=list)
    pending: list[PendingLine] = field(default_factory=list)
    por_elegir_orders: int = 0
    sin_asignar_orders: int = 0
    devueltas_orders: int = 0


def _utc(when: Optional[datetime]) -> Optional[datetime]:
    if when is None:
        return None
    return when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)


def _bounds(desde: date, hasta: date) -> tuple[datetime, datetime]:
    start = datetime.combine(desde, time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    end = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    return start, end


def _rule(c: MlCouponCampaign) -> CampaignRule:
    return CampaignRule(
        campaign_id=int(c.campaign_id),
        start=_utc(c.start_date),
        finish=_utc(c.finish_date),
        percentage=c.percentage,
        max_discount=c.max_discount,
        min_purchase=c.min_purchase_amount,
        tienda=c.tienda,
    )


def _window(shown: list[CampaignRule], start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """The span the lines are read from: the range plus every shown campaign's life. A campaign with an open end does
    not widen the span on that side (it would read the whole coupon history)."""
    lo, hi = start, end
    for r in shown:
        if r.start is not None:
            lo = min(lo, r.start)
        if r.finish is not None:
            hi = max(hi, r.finish + timedelta(seconds=1))
    return lo, hi


@dataclass(frozen=True)
class Sale:
    """An order as the Cupones report counts it (`cupones.py`): its payments in a relevant status, dated by the newest
    approval. `refunded`: fully refunded (counted apart); `net_share`: the share left after a partial refund."""

    sold_at: datetime
    refunded: bool
    net_share: Decimal


def _sales(
    db: Session, lo: Optional[datetime], hi: Optional[datetime], order_ids: Optional[set[int]]
) -> dict[int, Sale]:
    approved_at = func.max(MlPaymentOps.date_approved)
    q = (
        db.query(
            MlPaymentOps.order_id,
            approved_at,
            func.sum(func.coalesce(MlPaymentOps.transaction_amount, 0)),
            func.sum(func.coalesce(MlPaymentOps.transaction_amount_refunded, 0)),
            func.sum(case((MlPaymentOps.status == "refunded", 0), else_=1)),
        )
        .filter(
            MlPaymentOps.status.in_(sorted(RELEVANT_PAYMENT_STATUSES)),
            MlPaymentOps.date_approved.isnot(None),
        )
        .group_by(MlPaymentOps.order_id)
    )
    if order_ids is not None:
        q = q.filter(MlPaymentOps.order_id.in_(order_ids))
    if lo is not None or hi is not None:
        # Bound the scan first (an index on `date_approved`), as `cupones.py` does; the HAVING then keeps the rule of
        # the newest approval.
        approved = select(MlPaymentOps.order_id).where(
            MlPaymentOps.status.in_(sorted(RELEVANT_PAYMENT_STATUSES)),
            *([MlPaymentOps.date_approved >= lo] if lo is not None else []),
            *([MlPaymentOps.date_approved < hi] if hi is not None else []),
        )
        q = q.filter(MlPaymentOps.order_id.in_(approved))
    if lo is not None:
        q = q.having(approved_at >= lo)
    if hi is not None:
        q = q.having(approved_at < hi)
    out: dict[int, Sale] = {}
    for order_id, when, paid, refunded, not_refunded in q:
        paid, refunded = Decimal(paid or 0), Decimal(refunded or 0)
        whole = not_refunded == 0 or (paid > 0 and refunded >= paid)
        share = Decimal("1") if whole or paid <= 0 or refunded <= 0 else (paid - refunded) / paid
        out[int(order_id)] = Sale(sold_at=_utc(when), refunded=whole, net_share=share)
    return out


def _net(line: CouponLine, sale: Sale) -> Decimal:
    """The line's seller-funded coupon net of the sale's partially refunded share."""
    return (line.amount_seller * sale.net_share).quantize(Decimal("0.01"))


SEED_PREFIX = "SEED-"  # `ml_id` of a finished campaign seeded by hand (migration 20270163)
COUPON_FEE = "coupon_fee"  # the payment charge ML bills the seller for a seller-funded coupon
CANCELLED = "cancelled"
CENT = Decimal("0.01")


def _fees(db: Session, order_ids: set[int]) -> dict[int, Decimal]:
    """Each order's seller-funded coupon: the `coupon_fee` charges of its payments in a relevant status. This is what ML
    bills the seller (S1), also when the discounts API was never read for the order or says `seller: 0`."""
    rows = (
        db.query(MlPaymentOps.order_id, func.sum(func.coalesce(MlPaymentCharge.amount, 0)))
        .join(MlPaymentCharge, MlPaymentCharge.payment_id == MlPaymentOps.payment_id)
        .filter(
            MlPaymentCharge.name == COUPON_FEE,
            MlPaymentOps.status.in_(sorted(RELEVANT_PAYMENT_STATUSES)),
            MlPaymentOps.order_id.in_(order_ids),
        )
        .group_by(MlPaymentOps.order_id)
    )
    return {int(order_id): Decimal(fee) for order_id, fee in rows if fee and Decimal(fee) > 0}


def store_names(db: Session) -> dict[int, str]:
    """Each official store's name as campaigns record it (`MlCouponCampaign.tienda`): stores sharing a `clave` (one
    store under its old and new ML id) take the name of the first one by (`orden`, `store_id`)."""
    names: dict[int, str] = {}
    first: dict[str, str] = {}
    for store in db.query(MlTiendaOficial).order_by(MlTiendaOficial.orden, MlTiendaOficial.store_id):
        if store.clave:
            first.setdefault(store.clave, store.nombre)
        names[int(store.store_id)] = first[store.clave] if store.clave else store.nombre
    return names


def _stores(db: Session, order_ids: set[int]) -> dict[int, Optional[str]]:
    """Each order's store (`store_names`, by the publication of its items); None when unknown or when its items are in
    more than one store."""
    names = store_names(db)
    found: dict[int, set[str]] = {}
    rows = (
        db.query(MlOrderItemOps.order_id, MercadoLibreItemPublicado.mlp_official_store_id)
        .join(MercadoLibreItemPublicado, MercadoLibreItemPublicado.mlp_publicationID == MlOrderItemOps.item_id)
        .filter(MlOrderItemOps.order_id.in_(order_ids))
    )
    for order_id, store_id in rows:
        if store_id is not None and int(store_id) in names:
            found.setdefault(int(order_id), set()).add(names[int(store_id)])
    return {
        order_id: next(iter(found_names)) if len(found_names) == 1 else None for order_id, found_names in found.items()
    }


@dataclass(frozen=True)
class Order:
    """What ML's coupon screen counts of an order: its gross (`total_amount`) and its units."""

    gross: Decimal
    units: int


def _split(fee: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """`fee` spread over `weights` to the cent; the last share takes the remainder so they sum to `fee`."""
    total = sum(weights, Decimal("0"))
    shares: list[Decimal] = []
    for index, weight in enumerate(weights):
        if index == len(weights) - 1:
            shares.append(fee - sum(shares, Decimal("0")))
        else:
            share = fee * weight / total if total > 0 else fee / len(weights)
            shares.append(share.quantize(CENT))
    return shares


def _lines(
    db: Session, lo: Optional[datetime], hi: Optional[datetime], order_ids: Optional[set[int]] = None
) -> tuple[list[CouponLine], dict[int, Sale]]:
    """The seller-funded coupon lines of the sales approved in `[lo, hi)`, and those sales. An order is seller-funded
    when its payments carry a `coupon_fee` charge; that charge is spread over its coupon lines of the discounts API
    (by their `amount_total`), or, when the API has none for it, over its items (by price × quantity: `detail_index`
    -1). A cancelled order counts as fully refunded (apart, as ML leaves it out)."""
    sales = _sales(db, lo, hi, order_ids)
    if not sales:
        return [], sales
    fees = _fees(db, set(sales))
    if not fees:
        return [], sales
    orders = {int(o.order_id): o for o in db.query(MlOrdersOps).filter(MlOrdersOps.order_id.in_(set(fees)))}
    for order_id, order in orders.items():
        if order.status == CANCELLED and not sales[order_id].refunded:
            sales[order_id] = Sale(sold_at=sales[order_id].sold_at, refunded=True, net_share=Decimal("1"))
    items: dict[int, list[MlOrderItemOps]] = {}
    for item in db.query(MlOrderItemOps).filter(MlOrderItemOps.order_id.in_(set(fees))).order_by(MlOrderItemOps.id):
        items.setdefault(int(item.order_id), []).append(item)
    discounts: dict[int, list[MlOrderDiscountLine]] = {}
    for line in (
        db.query(MlOrderDiscountLine)
        .filter(MlOrderDiscountLine.type == "coupon", MlOrderDiscountLine.order_id.in_(set(fees)))
        .order_by(MlOrderDiscountLine.detail_index, MlOrderDiscountLine.item_index)
    ):
        discounts.setdefault(int(line.order_id), []).append(line)
    stores = _stores(db, set(fees))

    out: list[CouponLine] = []
    for order_id, fee in fees.items():
        order_items = items.get(order_id, [])
        bases: dict[str, Decimal] = {}
        for item in order_items:
            if item.unit_price is not None:
                bases[str(item.item_id)] = bases.get(str(item.item_id), Decimal("0")) + item.unit_price * (
                    item.quantity or 1
                )
        order = orders.get(order_id)
        total = order.total_amount if order is not None else None
        cart = sum(bases.values(), Decimal("0")) or total
        common = dict(
            order_id=order_id, sold_at=sales[order_id].sold_at, cart=cart, tienda=stores.get(order_id), order_coupon=fee
        )
        found = discounts.get(order_id)
        if found and any((line.amount_seller or 0) > 0 for line in found):
            # A mixed order: the fee is the seller's coupon, never ML's own line.
            found = [line for line in found if (line.amount_seller or 0) > 0]
        if found:
            shares = _split(fee, [line.amount_total or Decimal("0") for line in found])
            for line, share in zip(found, shares):
                out.append(
                    CouponLine(
                        detail_index=int(line.detail_index),
                        item_index=int(line.item_index),
                        amount_seller=share,
                        amount_total=line.amount_total or share,
                        base=bases.get(str(line.item_id), total),
                        item_id=line.item_id,
                        **common,
                    )
                )
            continue
        priced = [item for item in order_items if item.unit_price is not None]
        if not priced:
            out.append(
                CouponLine(detail_index=-1, item_index=0, amount_seller=fee, amount_total=fee, base=cart, **common)
            )
            continue
        weights = [item.unit_price * (item.quantity or 1) for item in priced]
        for index, (item, share, weight) in enumerate(zip(priced, _split(fee, weights), weights)):
            out.append(
                CouponLine(
                    detail_index=-1,
                    item_index=index,
                    amount_seller=share,
                    amount_total=share,
                    base=weight,
                    item_id=str(item.item_id),
                    **common,
                )
            )
    return out, sales


def _order_figures(db: Session, order_ids: set[int]) -> dict[int, Order]:
    figures: dict[int, Order] = {}
    if not order_ids:
        return figures
    units: dict[int, int] = {}
    for order_id, quantity in db.query(MlOrderItemOps.order_id, MlOrderItemOps.quantity).filter(
        MlOrderItemOps.order_id.in_(order_ids)
    ):
        units[int(order_id)] = units.get(int(order_id), 0) + int(quantity or 1)
    for order_id, total in db.query(MlOrdersOps.order_id, MlOrdersOps.total_amount).filter(
        MlOrdersOps.order_id.in_(order_ids)
    ):
        figures[int(order_id)] = Order(gross=Decimal(total or 0), units=units.get(int(order_id), 0))
    return figures


def current_picks(db: Session, order_ids: set[int]) -> dict[LineKey, Optional[int]]:
    """The newest manual pick of each line of these orders, ordered oldest to newest."""
    picks: dict[LineKey, Optional[int]] = {}
    if not order_ids:
        return picks
    rows = (
        db.query(MlCouponAssignment).filter(MlCouponAssignment.order_id.in_(order_ids)).order_by(MlCouponAssignment.id)
    )
    for a in rows:
        key = (int(a.order_id), int(a.detail_index), int(a.item_index))
        picks.pop(key, None)  # re-inserted: the dict's order stays the picks' order, newest last (`attribute` reads it)
        picks[key] = int(a.campaign_id) if a.campaign_id is not None else None
    return picks


def _cuts(rule: CampaignRule, start: datetime, end: datetime) -> bool:
    """Whether the range leaves part of the campaign out (or it has an open end): ML's figures still cover its whole
    life, ours are counted over its whole life too."""
    return rule.start is None or rule.finish is None or rule.start < start or rule.finish >= end


def attributed_daily(
    db: Session, campaign_ids: set[int], start_day: Optional[date], end_day: Optional[date]
) -> dict[tuple[int, date], Decimal]:
    """The seller-funded coupon cost attributed to each of `campaign_ids` per Buenos Aires sale day of
    `[start_day, end_day]` (None: unbounded), by the one attribution rule over every stored campaign and the current
    manual picks. ML-funded lines, lines with no campaign (waiting for a pick, "Sin asignar") and fully refunded
    sales are absent; a partial refund counts the coupon net, as `campaigns_report` counts it."""
    if not campaign_ids:
        return {}
    lo = None if start_day is None else _day_start(start_day)
    hi = None if end_day is None or end_day == date.max else _day_start(end_day + timedelta(days=1))
    lines, sales = _lines(db, lo, hi)
    by_key = {line.key: line for line in lines}
    rules = [_rule(c) for c in db.query(MlCouponCampaign).all()]
    daily: dict[tuple[int, date], Decimal] = {}
    for key, a in attribute(lines, rules, current_picks(db, {line.order_id for line in lines})).items():
        if a.campaign_id not in campaign_ids:
            continue
        line = by_key[key]
        sale = sales[line.order_id]
        if sale.refunded:
            continue
        day = line.sold_at.astimezone(BUSINESS_TZ).date()
        daily[(a.campaign_id, day)] = daily.get((a.campaign_id, day), Decimal("0")) + _net(line, sale)
    return daily


def _day_start(day: date) -> Optional[datetime]:
    """A Buenos Aires day's first instant in UTC; None (unbounded) when it falls outside what datetime holds."""
    try:
        return datetime.combine(day, time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    except OverflowError:
        return None


def _life(c: MlCouponCampaign) -> tuple[date, date]:
    """The campaign's life in Buenos Aires days; an open bound reaches every day."""
    start, finish = _utc(c.start_date), _utc(c.finish_date)
    return (
        date.min if start is None else start.astimezone(BUSINESS_TZ).date(),
        date.max if finish is None else finish.astimezone(BUSINESS_TZ).date(),
    )


def _consumed(c: MlCouponCampaign) -> Optional[Decimal]:
    if c.budget is None or c.remaining_budget is None:
        return None
    return Decimal(c.budget) - Decimal(c.remaining_budget)


def campaigns_report(db: Session, desde: date, hasta: date, tienda: Optional[str] = None) -> CampaignsReport:
    """`tienda`: only that store's campaigns and pending lines (the TP-Link role's view); None: every store."""
    start, end = _bounds(desde, hasta)
    stored = db.query(MlCouponCampaign).all()
    rules = {int(c.campaign_id): _rule(c) for c in stored}
    shown = [
        c
        for c in stored
        if (rules[int(c.campaign_id)].start is None or rules[int(c.campaign_id)].start < end)
        and (rules[int(c.campaign_id)].finish is None or rules[int(c.campaign_id)].finish >= start)
        and (tienda is None or c.tienda == tienda)
    ]
    shown.sort(key=lambda c: (-(_utc(c.start_date) or start).timestamp(), c.name))
    # ML's last sync ("corte"): a seeded finished campaign (`SEED-…`) was never read from ML.
    synced = [_utc(c.synced_at) for c in stored if not c.ml_id.startswith(SEED_PREFIX)]
    got = CampaignsReport(desde=desde, hasta=hasta, synced_at=max(synced) if synced else None)

    lo, hi = _window([rules[int(c.campaign_id)] for c in shown], start, end)
    lines, sales = _lines(db, lo, hi)
    by_key = {line.key: line for line in lines}
    attributed = attribute(lines, rules.values(), current_picks(db, {line.order_id for line in lines}))

    orders: dict[int, set[int]] = {}
    amounts: dict[int, Decimal] = {}
    refunded_orders: dict[int, set[int]] = {}
    refunded_amounts: dict[int, Decimal] = {}
    por_elegir: set[int] = set()
    sin_asignar: set[int] = set()
    devueltas: set[int] = set()
    for key, a in attributed.items():
        line = by_key[key]
        sale = sales[line.order_id]
        if tienda is not None and line.tienda != tienda:
            continue  # the store's own view counts only its orders (never one of unknown store)
        in_range = start <= line.sold_at < end
        if sale.refunded:
            if in_range:
                devueltas.add(line.order_id)
            if a.campaign_id is not None:
                refunded_orders.setdefault(a.campaign_id, set()).add(line.order_id)
                refunded_amounts[a.campaign_id] = refunded_amounts.get(a.campaign_id, Decimal("0")) + line.amount_seller
            continue
        if a.campaign_id is not None:
            orders.setdefault(a.campaign_id, set()).add(line.order_id)
            amounts[a.campaign_id] = amounts.get(a.campaign_id, Decimal("0")) + _net(line, sale)
            continue
        if not in_range:
            continue
        (por_elegir if a.how == AMBIGUOUS else sin_asignar).add(line.order_id)
        got.pending.append(
            PendingLine(
                order_id=line.order_id,
                detail_index=line.detail_index,
                item_index=line.item_index,
                item_id=line.item_id,
                sold_at=line.sold_at,
                amount_seller=line.amount_seller,
                how=AMBIGUOUS if a.how == AMBIGUOUS else NONE,
                candidates=a.candidates,
            )
        )
    got.pending.sort(key=lambda p: (p.sold_at, p.order_id, p.detail_index, p.item_index))
    got.por_elegir_orders = len(por_elegir)
    got.sin_asignar_orders = len(sin_asignar)
    got.devueltas_orders = len(devueltas)

    # Imported here: contributions reads this module's `attributed_daily`.
    from app.services.ml_ads.contributions import coupon_aportes

    # The aportes cover the cost the row counts: the campaign's life cut to the window `our_amount` was read over.
    figures = _order_figures(db, set().union(*orders.values()) if orders else set())
    first, last = lo.astimezone(BUSINESS_TZ).date(), (hi - timedelta(microseconds=1)).astimezone(BUSINESS_TZ).date()
    aportes = coupon_aportes(db, {int(c.campaign_id): (max(_life(c)[0], first), min(_life(c)[1], last)) for c in shown})
    for c in shown:
        number = int(c.campaign_id)
        consumed = _consumed(c)
        ours = len(orders.get(number, set()))
        amount = amounts.get(number, Decimal("0"))
        covered = aportes.get(number, Decimal("0"))
        # Net of a partial refund, like `our_amount`, so the ROI compares like with like.
        gross = sum(
            (figures[o].gross * sales[o].net_share for o in orders.get(number, set()) if o in figures), Decimal("0")
        ).quantize(CENT)
        got.campaigns.append(
            CampaignRow(
                campaign_id=number,
                ml_id=c.ml_id,
                name=c.name,
                status=c.status,
                start_date=_utc(c.start_date),
                finish_date=_utc(c.finish_date),
                percentage=c.percentage,
                max_discount=c.max_discount,
                synced_at=_utc(c.synced_at),
                ml_used_coupons=c.used_coupons,
                ml_consumed=consumed,
                our_orders=ours,
                our_amount=amount,
                diff_orders=None if c.used_coupons is None else ours - int(c.used_coupons),
                diff_amount=None if consumed is None else amount - consumed,
                refunded_orders=len(refunded_orders.get(number, set())),
                refunded_amount=refunded_amounts.get(number, Decimal("0")),
                range_cuts_campaign=_cuts(rules[number], start, end),
                aportes=covered,
                net_amount=amount - covered,
                tienda=c.tienda,
                min_purchase=c.min_purchase_amount,
                gross=gross,
                units=sum(figures[o].units for o in orders.get(number, set()) if o in figures),
                roi=(gross / amount).quantize(CENT) if amount > 0 else None,
            )
        )
    return got


class LineNotFound(LookupError):
    """No seller-funded coupon line with that key (an ML-funded line is not ours to pick)."""


class PickRefused(ValueError):
    """The campaign is not one the line may take."""


def pick(
    db: Session, key: LineKey, campaign_id: Optional[int], user_id: int, tienda: Optional[str] = None
) -> Attribution:
    """Records a manual pick of a line's campaign (owner S8): a line waiting for a pick takes one of its candidates; a
    line with no candidate takes any stored campaign; `None` puts it back to "Sin asignar". One new row per pick.
    `tienda` (a TP-Link-only user): only that store's lines, and only that store's campaigns (never one with no store)."""
    order_id = key[0]
    rules = [_rule(c) for c in db.query(MlCouponCampaign).all()]
    found, _ = _lines(db, None, None, {order_id})
    line = next((x for x in found if x.key == key), None)
    if line is None or (tienda is not None and line.tienda != tienda):
        raise LineNotFound(key)
    current = attribute([line], rules, {})[key]
    if campaign_id is not None:
        # A TP-Link-only user picks only that store's campaigns, never one with no known store.
        own = {r.campaign_id for r in rules if tienda is None or r.tienda == tienda}
        allowed = tuple(c for c in current.candidates if c in own) if current.candidates else tuple(own)
        if campaign_id not in allowed:
            raise PickRefused(campaign_id)
    db.add(
        MlCouponAssignment(
            order_id=key[0], detail_index=key[1], item_index=key[2], campaign_id=campaign_id, assigned_by_id=user_id
        )
    )
    db.commit()
    return attribute([line], rules, {key: campaign_id})[key]
