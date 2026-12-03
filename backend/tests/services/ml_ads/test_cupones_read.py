"""ML Ads Cupones tab — read of `ml_order_discount_lines` (`type=coupon`) grouped for the spend report."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_payments import MlPaymentOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.services.ml_ads import cupones


def _payment(db, *, order_id: int, day: date, amount: Decimal = Decimal("100")) -> None:
    db.add(
        MlPaymentOps(
            payment_id=order_id * 10,
            order_id=order_id,
            status="approved",
            date_approved=datetime(day.year, day.month, day.day, 15, 0, tzinfo=timezone.utc),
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
    campaign_id: int | None = None,
    meli_campaign: str | None = None,
) -> None:
    db.add(
        MlOrderDiscountLine(
            order_id=order_id,
            detail_index=detail_index,
            item_index=0,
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
    _line(db, order_id=1, coupon_id=100, item_id="MLA1", seller=Decimal("10.00"), total=Decimal("10.00"))
    _line(db, order_id=2, coupon_id=100, item_id="MLA2", seller=Decimal("5.50"), total=Decimal("20.00"), qty=2)
    _line(db, order_id=2, coupon_id=200, item_id="MLA2", seller=Decimal("0"), total=Decimal("7.00"), detail_index=1)
    _line(db, order_id=3, coupon_id=100, item_id="MLA1", seller=Decimal("99.00"), total=Decimal("99.00"))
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
    def test_groups_by_coupon_in_the_sale_day_range(self, db) -> None:
        _seed_basic(db)
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 31), "cupon")
        assert (got.ventas, got.unidades) == (2, 4)  # qty 1 + qty 2 + qty 1
        assert got.amount_seller == Decimal("15.50")
        assert got.amount_total == Decimal("37.00")
        by_key = {g.key: g for g in got.grupos}
        assert by_key["100"].ventas == 2
        assert by_key["100"].amount_seller == Decimal("15.50")
        assert by_key["200"].amount_seller == Decimal("0")
        assert by_key["200"].amount_total == Decimal("7.00")

    def test_groups_by_mla(self, db) -> None:
        _seed_basic(db)
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 2), "mla")
        by_key = {g.key: g for g in got.grupos}
        assert set(by_key) == {"MLA1", "MLA2"}
        assert by_key["MLA2"].unidades == 3  # qty 2 + qty 1 on same MLA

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
        _payment(db, order_id=1, day=date(2026, 12, 1))
        _line(db, order_id=1, coupon_id=1, item_id="MLA1", seller=Decimal("3"), total=Decimal("3"))
        db.commit()
        got = cupones.cupones_report(db, date(2026, 12, 1), date(2026, 12, 1), "tienda")
        assert got.grupos[0].key == "55"
        assert got.grupos[0].label == "TP-Link"

    def test_empty_range_is_zeros(self, db) -> None:
        got = cupones.cupones_report(db, date(2026, 1, 1), date(2026, 1, 2), "cupon")
        assert (got.ventas, got.unidades, got.grupos) == (0, 0, [])
