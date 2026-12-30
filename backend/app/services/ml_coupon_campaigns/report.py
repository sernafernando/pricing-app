"""The Cupones tab's per-campaign cross-check (ml-coupon-campaigns S1, S8). Read-only.

Lists the stored seller coupon campaigns live at some point of `[desde, hasta]` (Buenos Aires days). For each:
- "Según ML": `used_coupons` and `budget - remaining_budget` as the worker last stored them (`synced_at`);
- "Según nuestras ventas": the range's seller-funded coupon sales attributed to it (`attribution.attribute`), counted
  as the Cupones tab counts them (`range_sales`, the one source of both, owner 21/12): orders, the sum of their
  `coupon_fee`, their units and their gross;
- "Diferencia": ours minus ML's (orders minus used coupons, amount minus consumed).

Sales are counted as the Cupones report counts them (`services/ml_ads/cupones.py`): orders with a payment in a relevant
status (`RELEVANT_PAYMENT_STATUSES`), dated by the newest payment approval, so a cancelled order never counts. A fully
refunded order is left out of "Según nuestras ventas" and counted apart (`refunded_*`, `devueltas_orders`) so it can
be reconciled with ML; a partial refund keeps the order and counts the coupon net of the refunded share. ML's figures
always cover the campaign's whole life: `range_cuts_campaign` says when the range leaves part of it out, so ours (the
range) and ML's differ. A line several campaigns match counts in the one ML's used-coupon count points to (`ml_used`,
cupones-igualar-ml), or in the oldest of them when ML counted none (`oldest`, owner 21/12); those lines
and the ones with no campaign (`none`) are listed apart with their candidates, for a manual pick. `sections` gives, per
store, the campaign rows plus explicit rows ("Sin asignar", "Devueltas o canceladas", "Cupón pagado por ML") that add up
to the store's row of the Cupones tab.

Each campaign also carries its `aportes` (ml-coupon-campaigns S3): what its live coupon contributions cover of its
attributed cost over its life cut to the range, on the Ads aportes rule (`contributions.coupon_aportes`), and `net_amount`, the cost
they leave. `attributed_daily` is that cost per campaign and sale day, the spend coupon contributions apply to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, aliased

from app.core.constants import BUSINESS_TIMEZONE
from app.models.ml_coupon_campaign import MlCouponAssignment, MlCouponCampaign
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.ml_venta_metrica import MLVentaMetrica
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.ml_coupon_campaigns.attribution import (
    ML_USED,
    OLDEST,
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
    gross: Decimal = Decimal("0")  # "Ventas brutas": the attributed orders' items, price x quantity
    units: int = 0  # "Unidades vendidas"
    roi: Optional[Decimal] = None  # "Retorno de inversión": gross / our_amount
    seller_id: Optional[int] = None  # the seller: a coupon aporte's `advertiser_id`


@dataclass(frozen=True)
class PendingLine:
    order_id: int
    detail_index: int
    item_index: int
    item_id: Optional[str]
    sold_at: datetime
    amount_seller: Decimal
    how: str
    campaign_id: Optional[int]  # the campaign the rule gave it (`oldest`, `ml_used`); None: no campaign
    candidates: tuple[int, ...]


@dataclass
class CampaignsReport:
    desde: date
    hasta: date
    synced_at: Optional[datetime]
    campaigns: list[CampaignRow] = field(default_factory=list)
    pending: list[PendingLine] = field(default_factory=list)
    por_regla_orders: int = 0  # orders a tie-break rule decided (oldest campaign or ML's count)
    sin_asignar_orders: int = 0
    devueltas_orders: int = 0
    sections: list["StoreSection"] = field(default_factory=list)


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
        used_coupons=c.used_coupons,
    )


@dataclass(frozen=True)
class Sale:
    """An order as the Cupones report counts it (`cupones.py`): its payments in a relevant status, dated by the newest
    approval. `refunded`: fully refunded (counted apart); `net_share`: the share left after a partial refund."""

    sold_at: datetime
    refunded: bool
    net_share: Decimal


def _sales(
    db: Session,
    lo: Optional[datetime],
    hi: Optional[datetime],
    order_ids: Optional[set[int]],
    with_fee: bool = False,
) -> dict[int, Sale]:
    """`with_fee`: only the orders billed a `coupon_fee`, found first from its charges (a few hundred of the thousands
    of sales of a month)."""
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
    if with_fee:
        billed = aliased(MlPaymentOps)
        q = q.filter(
            MlPaymentOps.order_id.in_(
                select(billed.order_id)
                .join(MlPaymentCharge, MlPaymentCharge.payment_id == billed.payment_id)
                .where(MlPaymentCharge.name == COUPON_FEE, billed.status.in_(sorted(RELEVANT_PAYMENT_STATUSES)))
            )
        )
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


@dataclass(frozen=True)
class Fee:
    """`billed`: the `coupon_fee` of every payment in a relevant status, whose refunded share `Sale.net_share` takes off.
    `coupon`: the sale's coupon, the fee of its payments not refunded (a refunded payment and the one that replaced it
    each carry it); of all of them when every one was refunded."""

    billed: Decimal
    coupon: Decimal


def _fees(db: Session, order_ids: set[int]) -> dict[int, Fee]:
    """Each order's seller-funded coupon: the `coupon_fee` charges of its payments in a relevant status. This is what ML
    bills the seller (S1), also when the discounts API was never read for the order or says `seller: 0`."""
    if not order_ids:
        return {}
    amount = func.coalesce(MlPaymentCharge.amount, 0)
    rows = (
        db.query(
            MlPaymentOps.order_id,
            func.sum(amount),
            func.sum(case((MlPaymentOps.status != "refunded", amount), else_=0)),
        )
        .join(MlPaymentCharge, MlPaymentCharge.payment_id == MlPaymentOps.payment_id)
        .filter(
            MlPaymentCharge.name == COUPON_FEE,
            MlPaymentOps.status.in_(sorted(RELEVANT_PAYMENT_STATUSES)),
            MlPaymentOps.order_id.in_(order_ids),
        )
        .group_by(MlPaymentOps.order_id)
        # The lines follow this order and an aporte's rounding remainder goes to the last one (`line_aportes`), so it
        # must not depend on the plan.
        .order_by(MlPaymentOps.order_id)
    )
    return {
        int(order_id): Fee(billed=Decimal(billed), coupon=Decimal(kept) if kept and kept > 0 else Decimal(billed))
        for order_id, billed, kept in rows
        if billed and Decimal(billed) > 0
    }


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
    more than one store. When the published-items mirror has none of the order's publications (gbs 23/12), the store
    `ml_ventas_metricas` recorded with the sale, read from the ERP's publication of each order line at that time; what
    the mirror says, a publication with no store included, is never overridden."""
    names = store_names(db)
    found: dict[int, set[str]] = {}
    rows = (
        db.query(MlOrderItemOps.order_id, MercadoLibreItemPublicado.mlp_official_store_id)
        .join(MercadoLibreItemPublicado, MercadoLibreItemPublicado.mlp_publicationID == MlOrderItemOps.item_id)
        .filter(MlOrderItemOps.order_id.in_(order_ids))
    )
    mirrored: set[int] = set()
    for order_id, store_id in rows:
        mirrored.add(int(order_id))
        if store_id is not None and int(store_id) in names:
            found.setdefault(int(order_id), set()).add(names[int(store_id)])
    missing = [str(order_id) for order_id in order_ids if order_id not in mirrored]
    if missing:
        recorded = db.query(MLVentaMetrica.ml_order_id, MLVentaMetrica.mlp_official_store_id).filter(
            MLVentaMetrica.ml_order_id.in_(missing), MLVentaMetrica.mlp_official_store_id.isnot(None)
        )
        for order_id, store_id in recorded:
            if int(store_id) in names:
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


def _packs(
    db: Session, orders: dict[int, MlOrdersOps], fees: dict[int, Fee], stores: dict[int, Optional[str]]
) -> dict[int, tuple[Decimal, Decimal]]:
    """The coupon and the items total of each order's cart: the orders of its `pack_id` and store with a seller-funded
    coupon, also those outside the orders read, so a cart is the same whatever range is asked. Orders alone in their
    cart are absent."""
    pack_ids = {int(o.pack_id) for o in orders.values() if o.pack_id is not None}
    if not pack_ids:
        return {}
    pack_of = {
        int(order_id): int(pack_id)
        for order_id, pack_id in db.query(MlOrdersOps.order_id, MlOrdersOps.pack_id).filter(
            MlOrdersOps.pack_id.in_(pack_ids)
        )
    }
    unread = set(pack_of) - set(fees)
    all_fees = {**_fees(db, unread), **fees}
    all_stores = {**(_stores(db, unread) if unread else {}), **stores}
    carts: dict[tuple[int, Optional[str]], list[int]] = {}
    for order_id, pack_id in pack_of.items():
        if order_id in all_fees:
            carts.setdefault((pack_id, all_stores.get(order_id)), []).append(order_id)
    shared = [members for members in carts.values() if len(members) > 1]
    figures = _order_figures(db, {order_id for members in shared for order_id in members})
    out: dict[int, tuple[Decimal, Decimal]] = {}
    for members in shared:
        coupon = sum((all_fees[order_id].coupon for order_id in members), Decimal("0"))
        total = sum((figures[order_id].gross for order_id in members), Decimal("0"))
        out.update({order_id: (coupon, total) for order_id in members})
    return out


def _lines(
    db: Session,
    lo: Optional[datetime],
    hi: Optional[datetime],
    order_ids: Optional[set[int]] = None,
    with_fee: bool = False,
) -> tuple[list[CouponLine], dict[int, Sale]]:
    """The seller-funded coupon lines of the sales approved in `[lo, hi)`, and those sales. An order is seller-funded
    when its payments carry a `coupon_fee` charge; that charge is spread over its coupon lines of the discounts API
    (by their `amount_total`), or, when the API has none for it, over its items (by price × quantity: `detail_index`
    -1). A cancelled order counts as fully refunded (apart, as ML leaves it out). `with_fee`: the sales are only those
    billed a `coupon_fee` (`_sales`); the lines are the same."""
    sales = _sales(db, lo, hi, order_ids, with_fee)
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
    packs = _packs(db, orders, fees, stores)

    out: list[CouponLine] = []
    for order_id, order_fee in fees.items():
        fee, coupon = order_fee.billed, order_fee.coupon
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
        pack_coupon, pack_total = packs.get(order_id, (coupon, None))
        common = dict(
            order_id=order_id,
            sold_at=sales[order_id].sold_at,
            cart=cart,
            tienda=stores.get(order_id),
            pack_coupon=pack_coupon,
            pack_total=pack_total,
            buyer_id=int(order.buyer_id) if order is not None and order.buyer_id is not None else None,
        )
        found = discounts.get(order_id)
        if found and any((line.amount_seller or 0) > 0 for line in found):
            # A mixed order: the fee is the seller's coupon, never ML's own line.
            found = [line for line in found if (line.amount_seller or 0) > 0]
        if found:
            weights = [line.amount_total or Decimal("0") for line in found]
            for line, share, whole in zip(found, _split(fee, weights), _split(coupon, weights)):
                out.append(
                    CouponLine(
                        detail_index=int(line.detail_index),
                        item_index=int(line.item_index),
                        amount_seller=share,
                        amount_total=line.amount_total or whole,
                        base=bases.get(str(line.item_id), total),
                        item_id=line.item_id,
                        **common,
                    )
                )
            continue
        priced = [item for item in order_items if item.unit_price is not None]
        if not priced:
            out.append(
                CouponLine(detail_index=-1, item_index=0, amount_seller=fee, amount_total=coupon, base=cart, **common)
            )
            continue
        weights = [item.unit_price * (item.quantity or 1) for item in priced]
        for index, (item, share, whole, weight) in enumerate(
            zip(priced, _split(fee, weights), _split(coupon, weights), weights)
        ):
            out.append(
                CouponLine(
                    detail_index=-1,
                    item_index=index,
                    amount_seller=share,
                    amount_total=whole,
                    base=weight,
                    item_id=str(item.item_id),
                    **common,
                )
            )
    return out, sales


Range = tuple[Optional[datetime], Optional[datetime]]
Attributed = tuple[list[CouponLine], dict[int, Sale], dict[LineKey, Attribution]]


def _whole_lives(lo: Optional[datetime], hi: Optional[datetime], rules: list[CampaignRule]) -> Range:
    """`[lo, hi)` widened to the whole life of every campaign live in it that ML counted (`used_coupons`, both bounds
    known); a campaign that overlaps one of those is read whole too, and so on until nothing is read in part."""
    pending = [r for r in rules if r.used_coupons is not None and r.start is not None and r.finish is not None]
    while True:
        live = [r for r in pending if (hi is None or r.start < hi) and (lo is None or r.finish >= lo)]
        if not live:
            return lo, hi
        pending = [r for r in pending if r not in live]
        if lo is not None:
            lo = min(lo, *(r.start for r in live))
        if hi is not None:
            hi = max(hi, *(r.finish + timedelta(seconds=1) for r in live))


def _cut(lines: list[CouponLine], sales: dict[int, Sale], within: Range) -> tuple[list[CouponLine], dict[int, Sale]]:
    lo, hi = within
    kept = {
        order_id: sale
        for order_id, sale in sales.items()
        if (lo is None or sale.sold_at >= lo) and (hi is None or sale.sold_at < hi)
    }
    return [line for line in lines if line.order_id in kept], kept


def _attributed(
    lines: list[CouponLine],
    sales: dict[int, Sale],
    rules: list[CampaignRule],
    picks: dict[LineKey, Optional[int]],
    within: Range,
) -> Attributed:
    """These whole lives' lines attributed together, then cut to the range `within`."""
    refunded = {order_id for order_id, sale in sales.items() if sale.refunded}
    attributed = attribute(lines, rules, picks, refunded)
    lines, sales = _cut(lines, sales, within)
    return lines, sales, {key: a for key, a in attributed.items() if key[0] in sales}


def attributed_lines(
    db: Session, lo: Optional[datetime], hi: Optional[datetime], rules: list[CampaignRule]
) -> Attributed:
    """The lines and sales of `[lo, hi)` and their attribution, decided the same whatever the range (cupones-igualar-ml
    S2): ML's count of a campaign covers its whole life, so the lines are attributed over the whole lives
    (`_whole_lives`), then cut to the range. The sales are all the range's; `CouponLines` reads only those with a
    seller-funded coupon."""
    lines, sales = _lines(db, *_whole_lives(lo, hi, rules))
    return _attributed(lines, sales, rules, current_picks(db, {line.order_id for line in lines}), (lo, hi))


class CouponLines:
    """`attributed_lines` for several ranges from one read of the sales billed a `coupon_fee` (Métricas ML, owner
    30/12: the board read every sale of the month twice to keep a few hundred). Each range's `sales` holds only those
    orders. One instance per call: it never outlives the request's figures."""

    def __init__(self, db: Session, rules: list[CampaignRule], lo: Optional[datetime], hi: Optional[datetime]) -> None:
        """`[lo, hi)`: a range that will be asked, read along with the first one."""
        self.db = db
        self.rules = rules
        self._next = _whole_lives(lo, hi, rules)
        self._read: Optional[Range] = None

    def _cover(self, wide: Range) -> None:
        lo, hi = self._next if self._read is None else self._read
        both = (
            None if lo is None or wide[0] is None else min(lo, wide[0]),
            None if hi is None or wide[1] is None else max(hi, wide[1]),
        )
        if both == self._read:
            return
        self._lines, self._sales = _lines(self.db, *both, with_fee=True)
        self._picks = current_picks(self.db, {line.order_id for line in self._lines})
        self._read = both

    def attributed(self, lo: Optional[datetime], hi: Optional[datetime]) -> Attributed:
        """The attribution of `[lo, hi)`, over its own whole lives and picks, as `attributed_lines` decides it."""
        wide = _whole_lives(lo, hi, self.rules)
        self._cover(wide)
        lines, sales = _cut(self._lines, self._sales, wide)
        picks = {key: picked for key, picked in self._picks.items() if key[0] in sales}
        return _attributed(lines, sales, self.rules, picks, (lo, hi))


def _order_figures(db: Session, order_ids: set[int]) -> dict[int, Order]:
    figures: dict[int, Order] = {}
    if not order_ids:
        return figures
    units: dict[int, int] = {}
    priced: dict[int, Decimal] = {}
    for order_id, quantity, price in db.query(
        MlOrderItemOps.order_id, MlOrderItemOps.quantity, MlOrderItemOps.unit_price
    ).filter(MlOrderItemOps.order_id.in_(order_ids)):
        units[int(order_id)] = units.get(int(order_id), 0) + int(quantity or 1)
        if price is not None:
            priced[int(order_id)] = priced.get(int(order_id), Decimal("0")) + Decimal(price) * int(quantity or 1)
    totals = {
        int(order_id): Decimal(total or 0)
        for order_id, total in db.query(MlOrdersOps.order_id, MlOrdersOps.total_amount).filter(
            MlOrdersOps.order_id.in_(order_ids)
        )
    }
    for order_id in set(units) | set(totals):
        # "Ventas brutas": the items' price x quantity; the order's `total_amount` only when no item has a price.
        gross = priced.get(order_id) or totals.get(order_id, Decimal("0"))
        figures[order_id] = Order(gross=gross, units=units.get(order_id, 0))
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
    life, ours only the range, so the two differ."""
    return rule.start is None or rule.finish is None or rule.start < start or rule.finish >= end


def attributed_daily(
    db: Session,
    campaign_ids: set[int],
    start_day: Optional[date],
    end_day: Optional[date],
    source: Optional[CouponLines] = None,
) -> dict[tuple[int, date], Decimal]:
    """The seller-funded coupon cost attributed to each of `campaign_ids` per Buenos Aires sale day of
    `[start_day, end_day]` (None: unbounded), by the one attribution rule over every stored campaign and the current
    manual picks. ML-funded lines, lines with no campaign (waiting for a pick, "Sin asignar") and fully refunded
    sales are absent; a partial refund counts the coupon net, as `campaigns_report` counts it. `source`: the lines a
    caller already reads for its own range."""
    if not campaign_ids:
        return {}
    lo = None if start_day is None else _day_start(start_day)
    hi = None if end_day is None or end_day == date.max else _day_start(end_day + timedelta(days=1))
    if source is None:
        source = CouponLines(db, [_rule(c) for c in db.query(MlCouponCampaign).all()], lo, hi)
    lines, sales, attributed = source.attributed(lo, hi)
    by_key = {line.key: line for line in lines}
    daily: dict[tuple[int, date], Decimal] = {}
    for key, a in attributed.items():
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


CAMPAIGN = "campaign"
SIN_ASIGNAR = "sin_asignar"
DEVUELTAS = "devueltas"
PAGADO_ML = "pagado_ml"


@dataclass(frozen=True)
class CouponSale:
    """One coupon sale of the range, as the Cupones tab and the campaigns table both count it (owner 21/12: "el desglose
    de campañas no cuadra con lo que dice por tienda en el mismo periodo"). Every sale of the range with a coupon lands
    in exactly one bucket: its campaign (by the tie-break when several match), "Sin asignar", "Devueltas o canceladas" or "Cupón pagado por ML".
    `tienda`: its campaign's store when it has one, else the order's store (None: unknown). `amount`: the seller-funded
    coupon (`coupon_fee`), net of a partial refund; a fully refunded or cancelled sale keeps its whole fee and an
    ML-funded one is 0. `campaign_id`: the campaign of its lines, also for a refunded sale."""

    order_id: int
    tienda: Optional[str]
    kind: str
    campaign_id: Optional[int]
    amount: Decimal
    units: int
    gross: Decimal
    order_tienda: Optional[str] = None  # the order's own store: what a single store's view (TP-Link role) filters on


@dataclass(frozen=True)
class SectionRow:
    kind: str
    campaign_id: Optional[int]
    amount: Decimal
    orders: int
    units: int
    gross: Decimal


@dataclass(frozen=True)
class StoreSection:
    """A store's part of the campaigns table: its campaigns' rows and the explicit rows, which add up to `total`, the
    store's row of the Cupones tab grouped by store."""

    tienda: Optional[str]
    rows: list[SectionRow]
    total: SectionRow


@dataclass(frozen=True)
class RangeSales:
    sales: list[CouponSale]
    lines: list[CouponLine]  # the seller-funded lines of the range
    attributed: dict[LineKey, Attribution]
    line_amounts: dict[LineKey, Decimal]  # each seller-funded line's amount as its sale counts it
    ml_funded: set[int]  # the range's coupon orders with no `coupon_fee`


def _ml_funded_orders(db: Session, order_ids: set[int]) -> set[int]:
    if not order_ids:
        return set()
    rows = db.query(MlOrderDiscountLine.order_id).filter(
        MlOrderDiscountLine.type == "coupon", MlOrderDiscountLine.order_id.in_(order_ids)
    )
    return {int(order_id) for (order_id,) in rows.distinct()}


def _paid_by_ml(db: Session, order_ids: set[int]) -> list[CouponSale]:
    """The sales of these ML-funded coupon orders, each in its order's store."""
    figures = _order_figures(db, order_ids)
    stores = _stores(db, order_ids) if order_ids else {}
    out: list[CouponSale] = []
    for order_id in order_ids:
        order = figures.get(order_id, Order(gross=Decimal("0"), units=0))
        store = stores.get(order_id)
        out.append(CouponSale(order_id, store, PAGADO_ML, None, Decimal("0"), order.units, order.gross, store))
    return out


def ml_paid_sales(db: Session, desde: date, hasta: date) -> tuple[list[CouponSale], dict[int, datetime]]:
    """The range's "Cupón pagado por ML" sales, the same ones `range_sales` counts, and when each was sold. They have no
    `coupon_fee`, so no campaign is read nor attributed."""
    start, end = _bounds(desde, hasta)
    sales = _sales(db, start, end, None)
    found = _paid_by_ml(db, _ml_funded_orders(db, set(sales) - set(_fees(db, set(sales)))))
    return found, {s.order_id: sales[s.order_id].sold_at for s in found}


def range_sales(db: Session, desde: date, hasta: date) -> RangeSales:
    """The range's coupon sales (approved in `[desde, hasta]`, Buenos Aires days), each in its one bucket."""
    start, end = _bounds(desde, hasta)
    stored = db.query(MlCouponCampaign).all()
    stores_of = {int(c.campaign_id): c.tienda for c in stored}
    lines, sales, attributed = attributed_lines(db, start, end, [_rule(c) for c in stored])
    fee_orders = {line.order_id for line in lines}
    ml_funded = _ml_funded_orders(db, set(sales) - fee_orders)
    figures = _order_figures(db, fee_orders)

    by_order: dict[int, list[CouponLine]] = {}
    for line in lines:
        by_order.setdefault(line.order_id, []).append(line)
    out: list[CouponSale] = []
    line_amounts: dict[LineKey, Decimal] = {}
    for order_id, order_lines in by_order.items():
        sale = sales[order_id]
        pairs = [(line, attributed[line.key]) for line in order_lines if line.key in attributed]
        if not pairs:
            continue  # no seller-funded share (a zero fee)
        for line, _ in pairs:
            line_amounts[line.key] = line.amount_seller if sale.refunded else _net(line, sale)
        amount = sum((line_amounts[line.key] for line, _ in pairs), Decimal("0"))
        # One coupon per sale: the order goes to the campaign of its largest attributed line.
        chosen = max((p for p in pairs if p[1].campaign_id is not None), key=lambda p: p[0].amount_seller, default=None)
        campaign_id = chosen[1].campaign_id if chosen is not None else None
        if sale.refunded:
            kind = DEVUELTAS
        elif campaign_id is not None:
            kind = CAMPAIGN
        else:
            kind = SIN_ASIGNAR
        tienda = (stores_of.get(campaign_id) if campaign_id is not None else None) or order_lines[0].tienda
        order = figures.get(order_id, Order(gross=Decimal("0"), units=0))
        gross = order.gross if sale.refunded else (order.gross * sale.net_share).quantize(CENT)
        out.append(CouponSale(order_id, tienda, kind, campaign_id, amount, order.units, gross, order_lines[0].tienda))
    out.extend(_paid_by_ml(db, ml_funded))
    out.sort(key=lambda s: s.order_id)
    return RangeSales(sales=out, lines=lines, attributed=attributed, line_amounts=line_amounts, ml_funded=ml_funded)


def _row(kind: str, campaign_id: Optional[int], sales: list[CouponSale]) -> SectionRow:
    return SectionRow(
        kind=kind,
        campaign_id=campaign_id,
        amount=sum((s.amount for s in sales), Decimal("0")),
        orders=len(sales),
        units=sum(s.units for s in sales),
        gross=sum((s.gross for s in sales), Decimal("0")),
    )


EXPLICIT = (SIN_ASIGNAR, DEVUELTAS, PAGADO_ML)


def sections(sales: list[CouponSale], shown: list[MlCouponCampaign]) -> list[StoreSection]:
    """Per store: a row per campaign (one with no sale in the range included) and the explicit rows that have sales.
    The rows add up to the total by construction: both come from the same sales."""
    stores = {s.tienda for s in sales} | {c.tienda for c in shown}
    out: list[StoreSection] = []
    for tienda in sorted(stores, key=lambda t: (t is None, t or "")):
        mine = [s for s in sales if s.tienda == tienda]
        rows = [
            _row(
                CAMPAIGN, int(c.campaign_id), [s for s in mine if s.kind == CAMPAIGN and s.campaign_id == c.campaign_id]
            )
            for c in shown
            if c.tienda == tienda
        ]
        listed = {r.campaign_id for r in rows}
        # A campaign of another store (or none) that took a sale of this store still shows here, so the sum holds.
        for number in sorted({s.campaign_id for s in mine if s.kind == CAMPAIGN} - listed):
            rows.append(_row(CAMPAIGN, number, [s for s in mine if s.kind == CAMPAIGN and s.campaign_id == number]))
        for kind in EXPLICIT:
            picked = [s for s in mine if s.kind == kind]
            if picked:
                rows.append(_row(kind, None, picked))
        out.append(StoreSection(tienda=tienda, rows=rows, total=_row("total", None, mine)))
    return out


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

    ranged = range_sales(db, desde, hasta)
    # A single store's view keeps filtering on the order's own store, as it always did (never one of unknown store).
    own = [s for s in ranged.sales if tienda is None or s.order_tienda == tienda]
    # For a pick: the lines a tie-break decided and those of the orders with no campaign. The store's own
    # view lists only its orders (never one of unknown store); a refunded sale is not listed.
    kinds = {s.order_id: s.kind for s in own}
    by_key = {line.key: line for line in ranged.lines}
    for key, a in ranged.attributed.items():
        line = by_key[key]
        kind = kinds.get(line.order_id)
        tied = a.how in (OLDEST, ML_USED)
        if not ((tied and kind == CAMPAIGN) or (a.campaign_id is None and kind == SIN_ASIGNAR)):
            continue
        got.pending.append(
            PendingLine(
                order_id=line.order_id,
                detail_index=line.detail_index,
                item_index=line.item_index,
                item_id=line.item_id,
                sold_at=line.sold_at,
                amount_seller=line.amount_seller,
                how=a.how if tied else NONE,
                campaign_id=a.campaign_id if tied else None,
                candidates=a.candidates,
            )
        )
    got.pending.sort(key=lambda p: (p.sold_at, p.order_id, p.detail_index, p.item_index))
    got.por_regla_orders = len({p.order_id for p in got.pending if p.how in (OLDEST, ML_USED)})
    got.sin_asignar_orders = sum(1 for s in own if s.kind == SIN_ASIGNAR)
    got.devueltas_orders = sum(1 for s in own if s.kind == DEVUELTAS)
    got.sections = sections(own, shown)

    # Imported here: contributions reads this module's `attributed_daily`.
    from app.services.ml_ads.contributions import coupon_aportes

    # The aportes cover the cost the row counts: the campaign's life cut to the range.
    aportes = coupon_aportes(
        db, {int(c.campaign_id): (max(_life(c)[0], desde), min(_life(c)[1], hasta)) for c in shown}
    )
    for c in shown:
        number = int(c.campaign_id)
        consumed = _consumed(c)
        mine = [s for s in own if s.kind == CAMPAIGN and s.campaign_id == number]
        refunded = [s for s in own if s.kind == DEVUELTAS and s.campaign_id == number]
        ours = len(mine)
        amount = sum((s.amount for s in mine), Decimal("0"))
        covered = aportes.get(number, Decimal("0"))
        gross = sum((s.gross for s in mine), Decimal("0"))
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
                refunded_orders=len(refunded),
                refunded_amount=sum((s.amount for s in refunded), Decimal("0")),
                range_cuts_campaign=_cuts(rules[number], start, end),
                aportes=covered,
                net_amount=amount - covered,
                tienda=c.tienda,
                min_purchase=c.min_purchase_amount,
                gross=gross,
                units=sum(s.units for s in mine),
                roi=(gross / amount).quantize(CENT) if amount > 0 else None,
                seller_id=int(c.seller_id),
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
    """Records a manual pick of a line's campaign (owner S8): a line several campaigns match (a tie-break gave it
    one) takes one of its candidates; a line with no candidate takes any stored campaign; `None` puts it back to "Sin
    asignar". One new row per pick.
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
