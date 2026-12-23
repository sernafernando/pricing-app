"""Coupon spend report for the ML Ads Cupones tab: the coupon lines (`ml_order_discount_lines`, `type='coupon'`) of
the range's sales, with the seller-funded part read from the payment's `coupon_fee` (`report.range_sales`).

Read-only. Sale day = MAX(`ml_payments_ops.date_approved`) as a Buenos Aires calendar day (Ventas /
accreditation). `agrupar=tienda` keys on the store the campaigns table puts the sale in; `agrupar=cupon` keys on
`meli_campaign`. Units count once per `(order_id, item_index)`, except by store (the order's units). No new ingest
and no effect on Métricas.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional, Literal

from sqlalchemy.orm import Session

from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps
from app.services.ml_coupon_campaigns import report as coupon_report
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


def _units(db: Session, order_ids: set[int]) -> dict[tuple[int, str], int]:
    """(order_id, item_id) → the order's units of that MLA."""
    out: dict[tuple[int, str], int] = {}
    if not order_ids:
        return out
    for order_id, item_id, quantity in db.query(
        MlOrderItemOps.order_id, MlOrderItemOps.item_id, MlOrderItemOps.quantity
    ).filter(MlOrderItemOps.order_id.in_(order_ids)):
        key = (int(order_id), str(item_id))
        out[key] = out.get(key, 0) + int(quantity or 1)
    return out


def cupones_report(
    db: Session, desde: date, hasta: date, agrupar: Agrupar, store_ids: Optional[set[int]] = None
) -> CuponesReport:
    """Coupon lines of sales whose accreditation day falls in `[desde, hasta]`, grouped as asked. `store_ids` (a
    TP-Link-only user): only lines of MLAs currently in those stores, or, for an MLA missing from the published-items
    mirror, of sales of those stores; a line with no known store is left out.

    "Cargo vendedor" is the seller-funded coupon as the campaigns table counts it (`report.range_sales`, the one source
    of both, owner 21/12): the payment's `coupon_fee` spread over the order's coupon lines, net of a partial refund (a
    fully refunded or cancelled sale keeps its whole fee); an ML-funded coupon is 0. A sale billed a `coupon_fee` whose
    discounts ML never gave counts too, as a line per item. Grouped by store, each sale goes to the store of its
    campaign (else of its order) with its units, so the store's row is the sum of its campaigns table section."""
    if agrupar not in AGRUPAR:
        raise ValueError(f"agrupar must be one of {sorted(AGRUPAR)}")

    ranged = coupon_report.range_sales(db, desde, hasta)
    order_ids = {sale.order_id for sale in ranged.sales}
    if not order_ids:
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

    rows: list[_Row] = [
        _Row(
            order_id=int(line.order_id),
            item_index=int(line.item_index),
            item_id=line.item_id,
            quantity=int(line.quantity or 0),
            campaign_id=line.campaign_id,
            meli_campaign=line.meli_campaign,
            amount_seller=ranged.line_amounts.get(
                (int(line.order_id), int(line.detail_index), int(line.item_index)), Decimal("0")
            ),
            amount_total=_money(line.amount_total),
        )
        for line in db.query(MlOrderDiscountLine).filter(
            MlOrderDiscountLine.type == "coupon", MlOrderDiscountLine.order_id.in_(order_ids)
        )
    ]
    fee_only = [line for line in ranged.lines if line.detail_index == -1]
    units = _units(db, {line.order_id for line in fee_only})
    rows += [
        _Row(
            order_id=line.order_id,
            item_index=-1 - line.item_index,  # never one of the order's discount lines
            item_id=line.item_id,
            quantity=units.get((line.order_id, str(line.item_id)), 0),
            campaign_id=None,
            meli_campaign=None,
            amount_seller=ranged.line_amounts.get(line.key, Decimal("0")),
            amount_total=line.amount_total,
        )
        for line in fee_only
    ]

    mlas = {str(row.item_id) for row in rows if row.item_id}
    if store_ids is not None:
        stores = stores_por_mla(db, mlas)
        # A publication missing from the mirror: its sale's store, as the campaigns table reads it (`report._stores`).
        names = coupon_report.store_names(db)
        own = {names[store_id] for store_id in store_ids if store_id in names}
        of_sale = {sale.order_id: sale.order_tienda for sale in ranged.sales}
        rows = [
            row
            for row in rows
            if (
                stores[str(row.item_id)] in store_ids
                if str(row.item_id) in stores
                else of_sale.get(row.order_id) in own
            )
        ]
    if agrupar == "tienda":
        grupos = _by_store(ranged.sales, rows)
    else:
        grupos = _grouped(agrupar, rows)
    grupos.sort(key=lambda g: (-g.amount_seller, g.label))

    report_items: dict[tuple[int, int], int] = {}
    for row in rows:
        report_items.setdefault((row.order_id, row.item_index), row.quantity)
    # By store every sale counts its order's units, so the card is the sum of the rows (and of the campaigns table).
    unidades = sum(g.unidades for g in grupos) if agrupar == "tienda" else sum(report_items.values())
    return CuponesReport(
        desde=desde,
        hasta=hasta,
        agrupar=agrupar,
        amount_seller=sum((row.amount_seller for row in rows), Decimal("0")),
        amount_total=sum((row.amount_total for row in rows), Decimal("0")),
        ventas=len({row.order_id for row in rows}),
        unidades=unidades,
        grupos=grupos,
    )


@dataclass(frozen=True)
class _Row:
    order_id: int
    item_index: int
    item_id: Optional[str]
    quantity: int
    campaign_id: Optional[int]
    meli_campaign: Optional[str]
    amount_seller: Decimal
    amount_total: Decimal


def _grouped(agrupar: Agrupar, rows: list[_Row]) -> list[CuponesGrupo]:
    buckets: dict[str, dict] = {}
    for row in rows:
        key, label = _group_key(
            agrupar, campaign_id=row.campaign_id, meli_campaign=row.meli_campaign, item_id=row.item_id, store_id=None
        )
        bucket = buckets.setdefault(
            key,
            {"label": label, "amount_seller": Decimal("0"), "amount_total": Decimal("0"), "orders": set(), "items": {}},
        )
        bucket["amount_seller"] += row.amount_seller
        bucket["amount_total"] += row.amount_total
        bucket["orders"].add(row.order_id)
        bucket["items"].setdefault((row.order_id, row.item_index), row.quantity)  # units once per (order, item_index)
    return [
        CuponesGrupo(
            key=key,
            label=b["label"],
            amount_seller=b["amount_seller"],
            amount_total=b["amount_total"],
            ventas=len(b["orders"]),
            unidades=sum(b["items"].values()),
        )
        for key, b in buckets.items()
    ]


def _by_store(sales: list, rows: list[_Row]) -> list[CuponesGrupo]:
    """Each sale under the store the campaigns table puts it in, with its units (the order's): the row is that store's
    section total."""
    totals: dict[int, Decimal] = {}
    for row in rows:
        totals[row.order_id] = totals.get(row.order_id, Decimal("0")) + row.amount_total
    buckets: dict[Optional[str], list] = {}
    for sale in sales:
        if sale.order_id in totals:
            buckets.setdefault(sale.tienda, []).append(sale)
    return [
        CuponesGrupo(
            key=tienda if tienda is not None else "sin_tienda",
            label=tienda if tienda is not None else "Sin tienda",
            amount_seller=sum((sale.amount for sale in mine), Decimal("0")),
            amount_total=sum((totals[sale.order_id] for sale in mine), Decimal("0")),
            ventas=len(mine),
            unidades=sum(sale.units for sale in mine),
        )
        for tienda, mine in buckets.items()
    ]
