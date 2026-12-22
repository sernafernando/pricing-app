"""cupones-ml-espejo S1-S6: the Cupones tab mirrors ML's seller-coupon screen.

Shapes taken from production (21/12/2026, no personal data): a seller-funded coupon is the payment's `coupon_fee`
charge, also when the order has no coupon line at all (78 of 216 December orders never had their discounts read) or
the line says `seller: 0`; FOLL (12 %, min 45.000) and "Carritos abandonados" (12 %, min 164.889) share % and cap, so
the minimum purchase decides; ML counts units ("Unidades vendidas"), orders ("Cantidad de ventas"), the orders'
total ("Ventas brutas"), the `coupon_fee` sum ("Presupuesto consumido") and their ratio ("Retorno de inversión");
a campaign belongs to one store and the TP-Link role sees only TP-Link's."""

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
from app.services.ml_coupon_campaigns import report

SYNC = datetime(2026, 12, 21, 14, 26, tzinfo=timezone.utc)
SOLD = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
DEC = (datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc), datetime(2027, 1, 1, 2, 59, 59, tzinfo=timezone.utc))
TP_STORE, GAUSS_STORE = 2645, 57997
RANGE = (date(2026, 12, 1), date(2026, 12, 31))


def stores(db) -> None:
    db.add(MlTiendaOficial(store_id=TP_STORE, nombre="TP-Link", clave="tplink", orden=1))
    db.add(MlTiendaOficial(store_id=GAUSS_STORE, nombre="Gauss", orden=0))


def campaign(db, number: int, pct: str, minimum: str, cap: str, *, tienda: Optional[str] = "TP-Link") -> None:
    db.add(
        MlCouponCampaign(
            campaign_id=number,
            ml_id=f"C-MLA{number}",
            seller_id=111,
            name=f"camp {number}",
            status="started",
            percentage=Decimal(pct),
            min_purchase_amount=Decimal(minimum),
            max_discount=Decimal(cap),
            start_date=DEC[0],
            finish_date=DEC[1],
            tienda=tienda,
            body={},
            synced_at=SYNC,
        )
    )


def sale(
    db,
    order_id: int,
    items: list[tuple[str, int, str]],
    fee: Optional[str],
    *,
    line: Optional[tuple[str, str]] = None,
    store: int = TP_STORE,
    order_status: str = "paid",
) -> None:
    """One sale: `items` as (MLA, quantity, unit price), its `coupon_fee` charge (None: no seller coupon) and, when
    given, one coupon line of the discounts API as (amount_seller, amount_total) on its first item."""
    total = sum(Decimal(price) * qty for _, qty, price in items)
    db.add(
        MlPaymentOps(
            payment_id=order_id * 10,
            order_id=order_id,
            status="approved",
            transaction_amount=total - Decimal(fee or "0"),
            transaction_amount_refunded=Decimal("0"),
            date_approved=SOLD,
        )
    )
    if fee is not None:
        db.add(MlPaymentCharge(payment_id=order_id * 10, name="coupon_fee", type="coupon", amount=Decimal(fee)))
    db.add(
        MlOrdersOps(
            order_id=order_id,
            status=order_status,
            date_created=SOLD,
            ml_last_updated=SOLD,
            seller_id=111,
            total_amount=total,
        )
    )
    for mla, qty, price in items:
        db.add(MlOrderItemOps(order_id=order_id, item_id=mla, quantity=qty, unit_price=Decimal(price)))
        if db.get(MercadoLibreItemPublicado, int(mla[3:])) is None:
            db.add(MercadoLibreItemPublicado(mlp_id=int(mla[3:]), mlp_publicationID=mla, mlp_official_store_id=store))
    if line is not None:
        seller, total_line = line
        db.add(
            MlOrderDiscountLine(
                order_id=order_id,
                detail_index=0,
                item_index=0,
                type="coupon",
                item_id=items[0][0],
                quantity=items[0][1],
                amount_seller=Decimal(seller),
                amount_total=Decimal(total_line),
            )
        )


def rows(db, tienda: Optional[str] = None) -> dict[int, report.CampaignRow]:
    db.commit()
    got = report.campaigns_report(db, *RANGE, tienda)
    return {r.campaign_id: r for r in got.campaigns}


def test_an_order_with_coupon_fee_and_no_coupon_line_counts_for_its_campaign(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")  # NEW FOLL
    sale(db, 1, [("MLA1", 1, "100000")], "15000")  # the discounts API never read for it
    sale(db, 2, [("MLA2", 1, "300000")], "30000")  # the cap, no line either

    got = rows(db)[1996251]
    assert (got.our_orders, got.our_amount) == (2, Decimal("45000"))


def test_a_line_that_says_seller_zero_counts_the_coupon_fee(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    sale(db, 1, [("MLA1", 1, "100000")], "15000", line=("0", "15000"))

    got = rows(db)[1996251]
    assert (got.our_orders, got.our_amount) == (1, Decimal("15000"))


def test_an_order_without_coupon_fee_is_ml_funded_even_with_a_coupon_line(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    sale(db, 1, [("MLA1", 1, "100000")], None, line=("15000", "15000"))

    assert rows(db)[1996251].our_orders == 0


def test_the_minimum_purchase_tells_foll_from_carritos(db) -> None:
    stores(db)
    campaign(db, 1996291, "12", "45000", "24000")  # FOLL
    campaign(db, 1996242, "12", "164889", "24000")  # Carritos abandonados
    sale(db, 1, [("MLA1", 1, "100000")], "12000")  # below Carritos' minimum: FOLL only
    sale(db, 2, [("MLA2", 1, "200000")], "24000")  # reaches both minimums: the oldest (same start: lowest id)

    db.commit()
    got = report.campaigns_report(db, *RANGE)
    by_id = {r.campaign_id: r for r in got.campaigns}
    assert (by_id[1996291].our_orders, by_id[1996242].our_orders) == (1, 1)
    assert [(p.order_id, p.how, p.campaign_id, p.candidates) for p in got.pending] == [
        (2, "oldest", 1996242, (1996242, 1996291))
    ]


def test_recompra_one_order_of_two_units_mirrors_ml_columns(db) -> None:
    stores(db)
    campaign(db, 1996224, "10", "20000", "30000")  # Recompra
    sale(db, 1, [("MLA1", 2, "16884")], "3376.80")  # ML: 33.768 | 2 u. | 1 venta | 3.376,80 | 10x

    got = rows(db)[1996224]
    assert (got.gross, got.units, got.our_orders, got.our_amount, got.roi) == (
        Decimal("33768"),
        2,
        1,
        Decimal("3376.80"),
        Decimal("10.00"),
    )


def test_a_multi_item_order_without_line_spreads_its_fee_over_its_items(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    sale(db, 1, [("MLA1", 1, "60000"), ("MLA2", 2, "20000")], "15000")

    db.commit()
    lines, _ = report._lines(db, None, None)
    assert sorted((x.item_id, x.amount_seller) for x in lines) == [
        ("MLA1", Decimal("9000.00")),
        ("MLA2", Decimal("6000.00")),
    ]
    assert rows(db)[1996251].units == 3


def test_a_cancelled_order_is_left_out_and_counted_apart(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    sale(db, 1, [("MLA1", 1, "100000")], "15000")
    sale(db, 2, [("MLA2", 1, "100000")], "15000", order_status="cancelled")

    got = rows(db)[1996251]
    assert (got.our_orders, got.our_amount, got.refunded_orders) == (1, Decimal("15000"), 1)


def test_a_line_only_takes_campaigns_of_its_orders_store(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")  # TP-Link
    campaign(db, 9001, "15", "1", "30000", tienda="Gauss")
    sale(db, 1, [("MLA1", 1, "100000")], "15000")
    sale(db, 2, [("MLA9", 1, "100000")], "15000", store=GAUSS_STORE)

    got = rows(db)
    assert (got[1996251].our_orders, got[9001].our_orders) == (1, 1)


def test_the_tp_link_view_has_only_tp_link_campaigns_and_lines(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    campaign(db, 9001, "5", "20000", "8000", tienda="Gauss")
    sale(db, 1, [("MLA1", 1, "100000")], "7000")  # TP-Link, no TP-Link campaign matches
    sale(db, 2, [("MLA9", 1, "100000")], "7000", store=GAUSS_STORE)  # Gauss, no match either

    db.commit()
    got = report.campaigns_report(db, *RANGE, "TP-Link")
    assert [c.campaign_id for c in got.campaigns] == [1996251]
    assert [p.order_id for p in got.pending] == [1]
    assert got.sin_asignar_orders == 1


def test_seeded_finished_campaigns_do_not_move_the_ml_sync_time(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    db.add(
        MlCouponCampaign(
            campaign_id=-202611001,
            ml_id="SEED-202611001",
            seller_id=111,
            name="TO TP-LINK FOL",
            status="finished",
            percentage=Decimal("15"),
            start_date=datetime(2026, 11, 4, 3, 0, tzinfo=timezone.utc),
            finish_date=datetime(2026, 12, 1, 2, 59, 59, tzinfo=timezone.utc),
            tienda="TP-Link",
            synced_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        )
    )
    db.commit()

    assert report.campaigns_report(db, *RANGE).synced_at == SYNC


def test_a_pick_holds_for_the_whole_order_when_its_lines_change(db) -> None:
    """One coupon per sale: a pick made on a line built from the fee alone still holds once ML gives the order's
    discounts (its line gets another key)."""
    from app.models.ml_coupon_campaign import MlCouponAssignment

    stores(db)
    campaign(db, 1996291, "12", "45000", "24000")
    campaign(db, 1996242, "12", "164889", "24000")
    sale(db, 2, [("MLA2", 1, "200000")], "24000", line=("24000", "24000"))
    db.add(MlCouponAssignment(order_id=2, detail_index=-1, item_index=0, campaign_id=1996291, assigned_by_id=7))

    got = rows(db)
    assert (got[1996291].our_orders, got[1996242].our_orders) == (1, 0)


def test_the_fee_goes_only_to_the_seller_funded_lines_of_a_mixed_order(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    sale(db, 1, [("MLA1", 1, "100000"), ("MLA2", 1, "50000")], "15000", line=("15000", "15000"))
    db.add(
        MlOrderDiscountLine(
            order_id=1,
            detail_index=1,
            item_index=0,
            type="coupon",
            item_id="MLA2",
            quantity=1,
            amount_seller=Decimal("0"),
            amount_total=Decimal("5000"),
        )
    )
    db.commit()

    lines, _ = report._lines(db, None, None)
    assert [(x.item_id, x.amount_seller) for x in lines] == [("MLA1", Decimal("15000"))]


def test_the_tp_link_view_leaves_out_orders_of_unknown_store(db) -> None:
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    sale(db, 1, [("MLA1", 1, "100000")], "15000")
    sale(db, 2, [("MLA7", 1, "100000")], "15000", store=999)  # a store not in ml_tiendas_oficiales

    assert rows(db)[1996251].our_orders == 2
    assert rows(db, "TP-Link")[1996251].our_orders == 1


def test_a_line_without_its_own_pick_takes_the_newest_pick_of_its_order(db) -> None:
    """Picks on line A, then B, then A again: a third line with no pick takes A's (the newest), not B's."""
    from app.models.ml_coupon_campaign import MlCouponAssignment
    from app.services.ml_coupon_campaigns.attribution import attribute

    stores(db)
    campaign(db, 1996291, "12", "45000", "24000")
    campaign(db, 1996242, "12", "164889", "24000")
    sale(db, 2, [("MLA2", 1, "100000"), ("MLA3", 1, "100000"), ("MLA4", 1, "100000")], "24000")
    for item_index, campaign_id in ((0, 1996291), (1, 1996242), (0, 1996291)):
        db.add(
            MlCouponAssignment(
                order_id=2, detail_index=-1, item_index=item_index, campaign_id=campaign_id, assigned_by_id=7
            )
        )
    db.commit()

    lines, _ = report._lines(db, None, None)
    rules = [report._rule(c) for c in db.query(MlCouponCampaign)]
    got = attribute(lines, rules, report.current_picks(db, {2}))
    assert got[(2, -1, 2)].campaign_id == 1996291


def test_the_cap_only_matches_a_campaign_whose_percentage_reaches_it(db) -> None:
    """30.000 on a 250.000 cart is NEW FOLL's cap (15 % = 37.500); Recompra's 10 % is 25.000, under its 30.000 cap."""
    stores(db)
    campaign(db, 1996251, "15", "1", "30000")  # NEW FOLL
    campaign(db, 1996224, "10", "20000", "30000")  # Recompra
    sale(db, 1, [("MLA1", 1, "250000")], "30000")

    db.commit()
    got = report.campaigns_report(db, *RANGE)
    assert {r.campaign_id: r.our_orders for r in got.campaigns} == {1996251: 1, 1996224: 0}
    assert got.pending == []


def test_a_coupon_somewhat_under_its_percentage_still_matches(db) -> None:
    """Prod, October: Gauss's 5 % coupons are 4,6-4,9 % of the sale's price (ML applies the % to a smaller base, the
    price without the instalment surcharge); a coupon is never above its percentage."""
    stores(db)
    campaign(db, 9001, "5", "20000", "20000", tienda="Gauss")
    sale(db, 1, [("MLA9", 1, "29574")], "1419.90", store=GAUSS_STORE)  # 4,8 %
    sale(db, 2, [("MLA8", 1, "29574")], "1700", store=GAUSS_STORE)  # 5,75 %: above the percentage

    assert rows(db)[9001].our_orders == 1
