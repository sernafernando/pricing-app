"""Owner 21/12: "el desglose de campañas no cuadra con lo que dice por tienda en el mismo periodo".

The Cupones tab grouped by store and the campaigns table read one source (`report.range_sales`): each sale of the range
with a coupon lands in exactly one bucket (a campaign, the oldest when several match; "Sin asignar"; "Devueltas o
canceladas"; or "Cupón pagado por ML"), so per store the campaign rows plus the explicit rows add up to the store's row,
column by column.
Seller cost is the payment's `coupon_fee`; "Ventas brutas" is the items' price × quantity. Invented data."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_coupon_campaign import MlCouponCampaign
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.services.ml_ads import cupones
from app.services.ml_coupon_campaigns import report

DEC3 = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
JAN1 = datetime(2027, 1, 1, 2, 59, 59, tzinfo=timezone.utc)
SOLD = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
TP, GAUSS = "TP-Link", "Gauss"
NEW_FOLL, RECOMPRA, GAUSS_CARRITO = 1996251, 1996224, -202610005
DESDE, HASTA = date(2026, 12, 1), date(2026, 12, 31)


def campaign(db, number: int, tienda: str, pct: str, cap: str, minimum: Optional[str] = None) -> None:
    db.add(
        MlCouponCampaign(
            campaign_id=number,
            ml_id=f"C-MLA{abs(number)}",
            seller_id=111,
            name=f"Campaña {number}",
            status="started",
            percentage=Decimal(pct),
            max_discount=Decimal(cap),
            min_purchase_amount=Decimal(minimum) if minimum else None,
            start_date=DEC3,
            finish_date=JAN1,
            tienda=tienda,
            synced_at=SOLD,
        )
    )


def sale(
    db,
    order_id: int,
    mla: str,
    price: str,
    coupon: str,
    *,
    quantity: int = 1,
    fee: Optional[str] = None,
    discounts: bool = True,
    payment: str = "approved",
    total_amount: Optional[str] = "same",
    approved_at: datetime = SOLD,
) -> None:
    """One sale of `quantity` × `price` with a coupon of `coupon`. `fee`: the payment's `coupon_fee` (the seller's part;
    None: ML-funded). `discounts=False`: ML never gave the order's discounts (only the fee is known)."""
    gross = Decimal(price) * quantity
    db.add(
        MlPaymentOps(
            payment_id=order_id * 10,
            order_id=order_id,
            status=payment,
            transaction_amount=gross - Decimal(coupon),
            transaction_amount_refunded=gross - Decimal(coupon) if payment == "refunded" else Decimal("0"),
            date_approved=approved_at,
        )
    )
    if fee is not None:
        db.add(MlPaymentCharge(payment_id=order_id * 10, name="coupon_fee", type="coupon", amount=Decimal(fee)))
    db.add(
        MlOrdersOps(
            order_id=order_id,
            status="paid",
            date_created=approved_at,
            ml_last_updated=approved_at,
            seller_id=111,
            total_amount=gross if total_amount == "same" else (None if total_amount is None else Decimal(total_amount)),
        )
    )
    db.add(MlOrderItemOps(order_id=order_id, item_id=mla, quantity=quantity, unit_price=Decimal(price)))
    if discounts:
        db.add(
            MlOrderDiscountLine(
                order_id=order_id,
                detail_index=0,
                item_index=0,
                type="coupon",
                item_id=mla,
                quantity=quantity,
                amount_seller=Decimal(fee) if fee is not None else Decimal("0"),
                amount_total=Decimal(coupon),
            )
        )


def seed(db) -> None:
    db.add(MlTiendaOficial(store_id=2645, nombre=TP, orden=1))
    db.add(MlTiendaOficial(store_id=57997, nombre=GAUSS, orden=2))
    db.add(MercadoLibreItemPublicado(mlp_id=1, mlp_publicationID="MLA1", mlp_official_store_id=2645))
    db.add(MercadoLibreItemPublicado(mlp_id=2, mlp_publicationID="MLA2", mlp_official_store_id=57997))
    campaign(db, NEW_FOLL, TP, "15", "30000")
    campaign(db, RECOMPRA, TP, "10", "30000")
    campaign(db, GAUSS_CARRITO, GAUSS, "5", "20000")
    sale(db, 1, "MLA1", "100000", "15000", fee="15000")  # NEW FOLL
    sale(db, 2, "MLA1", "50000", "15000", quantity=2, fee="15000", total_amount=None)  # NEW FOLL, no total_amount
    sale(db, 3, "MLA1", "400000", "30000", fee="30000")  # both caps: the oldest (same start: the lowest id, Recompra)
    sale(db, 4, "MLA1", "100000", "7000", fee="7000")  # no match: Sin asignar
    sale(db, 5, "MLA1", "100000", "15000", fee="15000", payment="refunded")  # Devueltas
    sale(db, 6, "MLA1", "100000", "15000")  # ML-funded: Cupón pagado por ML
    sale(db, 7, "MLA1", "100000", "15000", fee="15000", discounts=False)  # only the fee: NEW FOLL
    sale(db, 8, "MLA2", "200000", "10000", fee="10000")  # Gauss 5 %
    sale(db, 9, "MLA1", "100000", "15000", fee="15000", approved_at=datetime(2026, 11, 20, tzinfo=timezone.utc))
    db.commit()


def _tab(db) -> dict:
    got = cupones.cupones_report(db, DESDE, HASTA, "tienda")
    return {g.label: (g.amount_seller, g.ventas, g.unidades) for g in got.grupos}


def test_each_stores_campaign_rows_plus_explicit_rows_add_up_to_its_row_of_the_tab(db) -> None:
    seed(db)
    got = report.campaigns_report(db, DESDE, HASTA)
    tab = _tab(db)

    for section in got.sections:
        rows = section.rows
        summed = (
            sum((r.amount for r in rows), Decimal("0")),
            sum(r.orders for r in rows),
            sum(r.units for r in rows),
        )
        assert summed == (section.total.amount, section.total.orders, section.total.units)
        assert tab[section.tienda] == summed
    assert set(tab) == {s.tienda for s in got.sections}
    whole = cupones.cupones_report(db, DESDE, HASTA, "tienda")
    assert (whole.amount_seller, whole.ventas, whole.unidades) == (
        sum((s.total.amount for s in got.sections), Decimal("0")),
        sum(s.total.orders for s in got.sections),
        sum(s.total.units for s in got.sections),
    )


def test_the_tp_link_section_lists_each_bucket_apart(db) -> None:
    seed(db)
    [tp] = [s for s in report.campaigns_report(db, DESDE, HASTA).sections if s.tienda == TP]

    rows = {(r.kind, r.campaign_id): (r.amount, r.orders, r.units) for r in tp.rows}
    assert rows == {
        ("campaign", NEW_FOLL): (Decimal("45000"), 3, 4),
        ("campaign", RECOMPRA): (Decimal("30000"), 1, 1),
        ("sin_asignar", None): (Decimal("7000"), 1, 1),
        ("devueltas", None): (Decimal("15000"), 1, 1),
        ("pagado_ml", None): (Decimal("0"), 1, 1),
    }
    assert (tp.total.amount, tp.total.orders, tp.total.units) == (Decimal("97000"), 7, 8)


def test_a_campaign_counts_only_the_ranges_sales_and_its_gross_is_price_times_quantity(db) -> None:
    """Order 9 (November) is out of the range; order 2 has no `total_amount`, so its gross is 2 × 50.000."""
    seed(db)
    rows = {r.campaign_id: r for r in report.campaigns_report(db, DESDE, HASTA).campaigns}

    new_foll = rows[NEW_FOLL]
    assert (new_foll.our_orders, new_foll.our_amount, new_foll.units) == (3, Decimal("45000"), 4)
    assert new_foll.gross == Decimal("300000")
    assert rows[GAUSS_CARRITO].our_amount == Decimal("10000")


def test_a_range_that_cuts_the_campaign_counts_only_its_own_days(db) -> None:
    seed(db)
    sale(db, 10, "MLA1", "100000", "15000", fee="15000", approved_at=datetime(2026, 12, 20, 15, tzinfo=timezone.utc))
    db.commit()

    first = {r.campaign_id: r for r in report.campaigns_report(db, date(2026, 12, 1), date(2026, 12, 10)).campaigns}
    assert (first[NEW_FOLL].our_orders, first[NEW_FOLL].range_cuts_campaign) == (3, True)
    whole = {r.campaign_id: r for r in report.campaigns_report(db, DESDE, HASTA).campaigns}
    assert whole[NEW_FOLL].our_orders == 4
