"""ML Ads Cupones tab — read of `ml_order_discount_lines` (`type=coupon`) grouped for the spend report. The seller part
is the payment's `coupon_fee` (owner 21/12: one source with the campaigns table), so a seller-funded line here is seeded
with its fee."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.services.ml_ads import cupones


def _payment(
    db, *, order_id: int, day: date | None = None, amount: Decimal = Decimal("100"), approved_at: datetime | None = None
) -> None:
    when = approved_at or datetime(day.year, day.month, day.day, 15, 0, tzinfo=timezone.utc)
    db.add(
        MlPaymentOps(
            payment_id=order_id * 10,
            order_id=order_id,
            status="approved",
            date_approved=when,
            coupon_amount=amount,
            transaction_amount=amount,
        )
    )


def _line(
    db,
    *,
    order_id: int,
    coupon_id: int,
    item_id: str,
    seller: Decimal,
    total: Decimal,
    qty: int = 1,
    detail_index: int = 0,
    item_index: int = 0,
    campaign_id: int | None = None,
    meli_campaign: str | None = None,
) -> None:
    if seller > 0:
        # ML bills the seller-funded coupon as the payment's `coupon_fee` (one per payment).
        fee = (
            db.query(MlPaymentCharge)
            .filter(MlPaymentCharge.payment_id == order_id * 10, MlPaymentCharge.name == "coupon_fee")
            .one_or_none()
        )
        if fee is None:
            db.add(MlPaymentCharge(payment_id=order_id * 10, name="coupon_fee", type="coupon", amount=seller))
        else:
            fee.amount += seller
    db.add(
        MlOrderDiscountLine(
            order_id=order_id,
            detail_index=detail_index,
            item_index=item_index,
            type="coupon",
            coupon_id=coupon_id,
            campaign_id=campaign_id if campaign_id is not None else coupon_id,
            meli_campaign=meli_campaign,
            item_id=item_id,
            quantity=qty,
            amount_seller=seller,
            amount_total=total,
        )
    )


def _seed_basic(db) -> None:
    _payment(db, order_id=1, day=date(2026, 12, 1))
    _payment(db, order_id=2, day=date(2026, 12, 2))
    _payment(db, order_id=3, day=date(2026, 11, 30))  # out of Dec range
    _line(
        db,
        order_id=1,
        coupon_id=100,
        item_id="MLA1",
        seller=Decimal("10.00"),
        total=Decimal("10.00"),
        meli_campaign="C-MLA-A",
    )
    _line(
        db,
        order_id=2,
        coupon_id=101,
        item_id="MLA2",
        seller=Decimal("5.50"),
        total=Decimal("20.00"),
        qty=2,
        meli_campaign="C-MLA-A",
    )
    _line(
        db,
        order_id=2,
        coupon_id=200,
        item_id="MLA2",
        seller=Decimal("0"),
        total=Decimal("7.00"),
        detail_index=1,
        meli_campaign="C-MLA-B",
    )
    _line(
        db,
        order_id=3,
        coupon_id=100,
        item_id="MLA1",
        seller=Decimal("99.00"),
        total=Decimal("99.00"),
        meli_campaign="C-MLA-A",
    )
    # non-coupon line must be ignored
    db.add(
        MlOrderDiscountLine(
            order_id=1,
            detail_index=9,
            item_index=0,
            type="discount",
            item_id="MLA1",
            quantity=1,
            amount_seller=Decimal("50"),
            amount_total=Decimal("50"),
            funding_mode="seller",
        )
    )
    db.commit()


class TestCuponesReport:
    def test_groups_by_meli_campaign_in_the_sale_day_range(self, db) -> None:
        _seed_basic(db)
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 31), "cupon")
        # order 2 has two coupon lines on the same item_index: units count once (qty 2), not 2+1
        assert (got.ventas, got.unidades) == (2, 3)
        assert got.amount_seller == Decimal("15.50")
        assert got.amount_total == Decimal("37.00")
        by_key = {g.key: g for g in got.grupos}
        assert by_key["C-MLA-A"].ventas == 2
        assert by_key["C-MLA-A"].amount_seller == Decimal("15.50")
        assert by_key["C-MLA-B"].amount_seller == Decimal("0")
        assert by_key["C-MLA-B"].amount_total == Decimal("7.00")

    def test_two_sales_of_the_same_meli_campaign_are_one_group(self, db) -> None:
        _payment(db, order_id=1, day=date(2026, 12, 1))
        _payment(db, order_id=2, day=date(2026, 12, 1))
        _line(
            db,
            order_id=1,
            coupon_id=1,
            item_id="MLA1",
            seller=Decimal("3"),
            total=Decimal("3"),
            meli_campaign="C-MLA-X",
        )
        _line(
            db,
            order_id=2,
            coupon_id=2,
            item_id="MLA2",
            seller=Decimal("4"),
            total=Decimal("4"),
            meli_campaign="C-MLA-X",
        )
        db.commit()
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 1), "cupon")
        assert len(got.grupos) == 1
        assert got.grupos[0].key == "C-MLA-X"
        assert got.grupos[0].ventas == 2

    def test_null_meli_campaign_is_sin_campania(self, db) -> None:
        _payment(db, order_id=1, day=date(2026, 12, 1))
        _line(db, order_id=1, coupon_id=9, item_id="MLA1", seller=Decimal("1"), total=Decimal("1"), meli_campaign=None)
        db.commit()
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 1), "cupon")
        assert got.grupos[0].key == "sin_campania"
        assert got.grupos[0].label == "Sin campaña"

    def test_units_count_once_per_order_item_index(self, db) -> None:
        _payment(db, order_id=1, day=date(2026, 12, 1))
        _line(
            db,
            order_id=1,
            coupon_id=1,
            item_id="MLA1",
            seller=Decimal("1"),
            total=Decimal("1"),
            qty=3,
            detail_index=0,
            item_index=0,
            meli_campaign="C-MLA-A",
        )
        _line(
            db,
            order_id=1,
            coupon_id=2,
            item_id="MLA1",
            seller=Decimal("2"),
            total=Decimal("2"),
            qty=3,
            detail_index=1,
            item_index=0,
            meli_campaign="C-MLA-B",
        )
        db.commit()
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 1), "cupon")
        assert got.unidades == 3
        assert sum(g.unidades for g in got.grupos) == 6  # each group sees the item once

    def test_accreditation_day_uses_buenos_aires(self, db) -> None:
        # 23:30 AR on 2026-12-01 == 02:30 UTC on 2026-12-02 → included in hasta=2026-12-01
        _payment(db, order_id=1, approved_at=datetime(2026, 12, 2, 2, 30, tzinfo=timezone.utc))
        _line(
            db,
            order_id=1,
            coupon_id=1,
            item_id="MLA1",
            seller=Decimal("1"),
            total=Decimal("1"),
            meli_campaign="C-MLA-IN",
        )
        # 00:30 AR on 2026-12-02 == 03:30 UTC on 2026-12-02 → excluded
        _payment(db, order_id=2, approved_at=datetime(2026, 12, 2, 3, 30, tzinfo=timezone.utc))
        _line(
            db,
            order_id=2,
            coupon_id=2,
            item_id="MLA2",
            seller=Decimal("9"),
            total=Decimal("9"),
            meli_campaign="C-MLA-OUT",
        )
        db.commit()
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 1), "cupon")
        assert [g.key for g in got.grupos] == ["C-MLA-IN"]
        assert got.ventas == 1

    def test_groups_by_mla(self, db) -> None:
        _seed_basic(db)
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 2), "mla")
        by_key = {g.key: g for g in got.grupos}
        assert set(by_key) == {"MLA1", "MLA2"}
        assert by_key["MLA2"].unidades == 2  # same item_index on two coupon lines → once

    def test_groups_by_campania_prefers_meli_campaign(self, db) -> None:
        _payment(db, order_id=9, day=date(2026, 12, 5))
        _line(
            db,
            order_id=9,
            coupon_id=1,
            item_id="MLA9",
            seller=Decimal("1"),
            total=Decimal("1"),
            meli_campaign="P-MLA1",
            campaign_id=1,
        )
        db.commit()
        got = cupones.cupones_report(db, date(2026, 12, 5), date(2026, 12, 5), "campania")
        assert got.grupos[0].key == "P-MLA1"

    def test_groups_by_tienda_uses_official_store(self, db) -> None:
        db.add(MlTiendaOficial(store_id=55, nombre="TP-Link"))
        db.add(
            MercadoLibreItemPublicado(
                mlp_id=1,
                mlp_publicationID="MLA1",
                mlp_official_store_id=55,
            )
        )
        # The sale's store is its items' (the campaigns table's rule).
        db.add(MlOrderItemOps(order_id=1, item_id="MLA1", quantity=1, unit_price=Decimal("100")))
        _payment(db, order_id=1, day=date(2026, 12, 1))
        _line(
            db,
            order_id=1,
            coupon_id=1,
            item_id="MLA1",
            seller=Decimal("3"),
            total=Decimal("3"),
            meli_campaign="C-MLA-T",
        )
        db.commit()
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 1), "tienda")
        # Keyed by the store's name, the one the campaigns table groups its sections by.
        assert got.grupos[0].key == "TP-Link"
        assert got.grupos[0].label == "TP-Link"

    def test_empty_range_is_zeros(self, db) -> None:
        got = cupones.cupones_report(db, date(2026, 1, 1), date(2026, 1, 2), "cupon")
        assert (got.ventas, got.unidades, got.grupos) == (0, 0, [])


class TestSellerPartIsTheCouponFee:
    def test_a_line_the_discounts_api_calls_ml_funded_counts_the_payments_coupon_fee(self, db) -> None:
        """gbs 21/12: the tab summed the discounts API's `amount_seller` (1,63M in December) while the campaigns table
        summed `coupon_fee` (2,07M). A line that says `seller: 0` but whose payment was billed a fee is seller cost."""
        _payment(db, order_id=1, day=date(2026, 12, 1))
        _line(db, order_id=1, coupon_id=1, item_id="MLA1", seller=Decimal("0"), total=Decimal("15"), meli_campaign="C")
        db.add(MlPaymentCharge(payment_id=10, name="coupon_fee", type="coupon", amount=Decimal("15")))
        db.commit()

        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 1), "cupon")

        assert (got.amount_seller, got.amount_total, got.ventas) == (Decimal("15"), Decimal("15"), 1)

    def test_a_discounts_api_seller_amount_without_a_coupon_fee_is_not_seller_cost(self, db) -> None:
        _payment(db, order_id=1, day=date(2026, 12, 1))
        db.add(
            MlOrderDiscountLine(
                order_id=1,
                detail_index=0,
                item_index=0,
                type="coupon",
                coupon_id=1,
                item_id="MLA1",
                quantity=1,
                amount_seller=Decimal("9"),
                amount_total=Decimal("9"),
                meli_campaign="C",
            )
        )
        db.commit()

        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 1), "cupon")

        assert (got.amount_seller, got.amount_total, got.ventas) == (Decimal("0"), Decimal("9"), 1)
