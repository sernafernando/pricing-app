"""RED/GREEN -- refunds in the IVA decomposition (gauss-devoluciones, fix a).

ML never lowers an item's `quantity` when part of the sale is refunded, but the
payment's net already lost the refunded amount. The goods line therefore kept
the ORIGINAL quantity and the payment side missed by exactly
`transaction_amount_refunded` (production: 4914 refunded orders, every one with
a single item line, every partial refund off by exactly what was refunded).

Owner (21/12): the refund enters as a negative sale at the refunded product's
own IVA rate. When the product is known, even a multi-rate order reconciles;
only an unidentifiable refunded product stays unresolved, and says so.

The single-line shapes are captured from production (amounts only, no customer
data): order 2000019032932416 (TL-CPE220, 3 units, 1 refunded) and order
2000019971878938 (Tapo L530E, cancelled, refunded in full). Production has no
multi-line refunded order, so the multi-rate cases are built on purpose.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.services.ml_ventas_desglose.iva import (
    CONCEPTO_DEVOLUCION_ENVIO,
    CONCEPTO_DEVOLUCION_VENTA,
    CONCEPTO_VENTA_ITEM,
    RAZON_DEVOLUCION_SIN_PRODUCTO,
    descomponer_neto,
)


def _order(db, order_id: int, status: str = "partially_refunded") -> None:
    db.add(
        MlOrdersOps(
            order_id=order_id,
            status=status,
            ml_last_updated=datetime(2026, 10, 17, tzinfo=timezone.utc),
            seller_id=999,
        )
    )


def _line(db, order_id: int, item_id: str, precio_unitario: Decimal, iva_pct: Decimal, quantity: int) -> None:
    db.add(MlOrderItemOps(order_id=order_id, item_id=item_id, seller_sku=item_id, quantity=quantity))
    db.add(
        MlOrderItemCosto(
            order_id=order_id,
            item_id=item_id,
            costo_origen=Decimal("10.00"),
            moneda="ARS",
            costo_unitario_ars=Decimal("10.00"),
            iva_pct=iva_pct,
            precio_unitario=precio_unitario,
            fuente="sku",
            producto_item_id=1,
        )
    )


def _payment(db, payment_id: int, order_id: int, **kwargs) -> None:
    db.add(MlPaymentOps(payment_id=payment_id, order_id=order_id, **kwargs))


def _charge(db, payment_id: int, type_: str, name: str, amount: str, refunded: str) -> None:
    db.add(
        MlPaymentCharge(
            payment_id=payment_id, type=type_, name=name, amount=Decimal(amount), refunded=Decimal(refunded)
        )
    )


def _seed_cpe220_partial_refund(db) -> int:
    """Order 2000019032932416 as stored in production: 3 x 134955 at 10,5%,
    one unit refunded (134955), charges refunded pro rata."""
    order_id = 2000019032932416
    _order(db, order_id)
    _line(db, order_id, "MLA-CPE220", Decimal("134955.00"), Decimal("10.50"), 3)
    _payment(
        db,
        184728280550,
        order_id,
        status="approved",
        transaction_amount=Decimal("404865.00"),
        shipping_amount=Decimal("0.00"),
        net_received_amount=Decimal("284215.24"),
        transaction_amount_refunded=Decimal("134955.00"),
        coupon_amount=Decimal("0.00"),
    )
    _charge(db, 184728280550, "tax", "tax_withholding_sirtac-caba", "1214.60", "404.87")
    _charge(db, 184728280550, "tax", "tax_withholding_collector-debitos_creditos", "2429.19", "809.73")
    _charge(db, 184728280550, "fee", "meli_percentage_fee", "62754.06", "20918.02")
    _charge(db, 184728280550, "fee", "financing_add_on_fee", "54251.91", "18083.97")
    db.commit()
    return order_id


def _seed_l530e_cancelled_full_refund(db) -> int:
    """Order 2000019971878938 as stored in production: cancelled, the single
    payment refunded in full and every charge with it."""
    order_id = 2000019971878938
    _order(db, order_id, status="cancelled")
    _line(db, order_id, "MLA-L530E", Decimal("13999.00"), Decimal("10.50"), 1)
    _payment(
        db,
        192047251103,
        order_id,
        status="refunded",
        transaction_amount=Decimal("13999.00"),
        shipping_amount=Decimal("0.00"),
        net_received_amount=Decimal("10499.15"),
        transaction_amount_refunded=Decimal("13999.00"),
        coupon_amount=Decimal("0.00"),
    )
    _charge(db, 192047251103, "tax", "tax_withholding_sirtac-caba", "56.00", "56.00")
    _charge(db, 192047251103, "tax", "tax_withholding_collector-debitos_creditos", "83.99", "83.99")
    _charge(db, 192047251103, "fee", "meli_percentage_fee", "2029.86", "2029.86")
    _charge(db, 192047251103, "fee", "flat_fee", "1330.00", "1330.00")
    db.commit()
    return order_id


def _multi_rate_order(db, order_id: int, refunded: str) -> int:
    """Two lines at different rates: 1 x 1000 at 21% and 2 x 500 at 10,5%.
    No charges, so the payment net is just the sale minus the refund."""
    _order(db, order_id)
    _line(db, order_id, "MLA-21", Decimal("1000.00"), Decimal("21.00"), 1)
    _line(db, order_id, "MLA-105", Decimal("500.00"), Decimal("10.50"), 2)
    refund = Decimal(refunded)
    _payment(
        db,
        order_id * 10,
        order_id,
        status="approved",
        transaction_amount=Decimal("2000.00"),
        shipping_amount=Decimal("0.00"),
        net_received_amount=Decimal("2000.00"),
        transaction_amount_refunded=refund,
    )
    db.commit()
    return order_id


def _refund_components(result):
    return [c for c in result.componentes if c.concepto == CONCEPTO_DEVOLUCION_VENTA]


class TestPartialRefundSingleRate:
    def test_the_refund_closes_the_payment_to_the_cent(self, db) -> None:
        order_id = _seed_cpe220_partial_refund(db)

        result = descomponer_neto(db, [order_id])[order_id]

        assert result.diferencia == Decimal("0")
        assert result.reconcilia is True
        assert result.razones == []
        assert result.neto_sin_iva is not None

    def test_the_refund_is_a_negative_sale_at_the_item_rate(self, db) -> None:
        order_id = _seed_cpe220_partial_refund(db)

        result = descomponer_neto(db, [order_id])[order_id]

        (refund,) = _refund_components(result)
        assert refund.bruto == Decimal("-134955.00")
        assert refund.alicuota == Decimal("10.50")
        assert refund.base + refund.iva == refund.bruto
        assert refund.base == Decimal("-122131.22")  # 134955 / 1.105
        assert refund.fuera_del_pago is False and refund.informativo is False

    def test_the_goods_line_keeps_the_original_quantity(self, db) -> None:
        order_id = _seed_cpe220_partial_refund(db)

        result = descomponer_neto(db, [order_id])[order_id]

        (venta,) = [c for c in result.componentes if c.concepto == CONCEPTO_VENTA_ITEM]
        assert venta.bruto == Decimal("404865.00")


class TestCancelledFullRefund:
    def test_it_reconciles_with_the_whole_sale_refunded(self, db) -> None:
        order_id = _seed_l530e_cancelled_full_refund(db)

        result = descomponer_neto(db, [order_id])[order_id]

        assert result.reconcilia is True
        assert result.razones == []
        (refund,) = _refund_components(result)
        assert refund.bruto == Decimal("-13999.00")
        assert result.reembolso_total is True

    def test_a_partial_refund_is_not_a_total_one(self, db) -> None:
        order_id = _seed_cpe220_partial_refund(db)

        assert descomponer_neto(db, [order_id])[order_id].reembolso_total is False


class TestMultiRateRefund:
    def test_identified_product_refunds_at_its_own_rate(self, db) -> None:
        # 500 only matches one unit of the 10,5% line (the 21% line is 1000).
        order_id = _multi_rate_order(db, 7001, "500.00")

        result = descomponer_neto(db, [order_id])[order_id]

        assert result.reconcilia is True
        assert result.razones == []
        (refund,) = _refund_components(result)
        assert refund.bruto == Decimal("-500.00")
        assert refund.alicuota == Decimal("10.50")

    def test_every_product_refunded_splits_at_each_rate(self, db) -> None:
        order_id = _multi_rate_order(db, 7002, "2000.00")

        result = descomponer_neto(db, [order_id])[order_id]

        assert result.reconcilia is True
        assert result.razones == []
        refunds = sorted(_refund_components(result), key=lambda c: c.alicuota)
        assert [(c.alicuota, c.bruto) for c in refunds] == [
            (Decimal("10.50"), Decimal("-1000.00")),
            (Decimal("21.00"), Decimal("-1000.00")),
        ]

    def test_unidentified_product_stays_unresolved_and_says_why(self, db) -> None:
        # 700 is no whole number of units of either line.
        order_id = _multi_rate_order(db, 7003, "700.00")

        result = descomponer_neto(db, [order_id])[order_id]

        assert result.reconcilia is False
        assert result.neto_sin_iva is None
        assert RAZON_DEVOLUCION_SIN_PRODUCTO in result.razones
        assert _refund_components(result) == []

    def test_an_amount_matching_both_lines_is_not_identified(self, db) -> None:
        # 1000 is one unit at 21% AND two units at 10,5%: guessing either
        # would invent the rate.
        order_id = _multi_rate_order(db, 7004, "1000.00")

        result = descomponer_neto(db, [order_id])[order_id]

        assert RAZON_DEVOLUCION_SIN_PRODUCTO in result.razones
        assert result.neto_sin_iva is None


class TestRefundedShipping:
    def test_refund_above_the_goods_returns_the_buyer_shipping_at_21(self, db) -> None:
        """515 production full refunds also give the buyer's shipping back:
        the excess over the goods is that shipping, at ML's 21%."""
        order_id = 7005
        _order(db, order_id, status="cancelled")
        _line(db, order_id, "MLA-X", Decimal("1000.00"), Decimal("10.50"), 1)
        _payment(
            db,
            70051,
            order_id,
            status="refunded",
            transaction_amount=Decimal("1000.00"),
            shipping_amount=Decimal("121.00"),
            net_received_amount=Decimal("1121.00"),
            transaction_amount_refunded=Decimal("1121.00"),
        )
        db.commit()

        result = descomponer_neto(db, [order_id])[order_id]

        assert result.reconcilia is True
        (goods,) = _refund_components(result)
        assert goods.bruto == Decimal("-1000.00")
        (envio,) = [c for c in result.componentes if c.concepto == CONCEPTO_DEVOLUCION_ENVIO]
        assert envio.bruto == Decimal("-121.00")
        assert envio.alicuota == Decimal("21")


class TestReviewOf2801:
    def test_single_rate_partial_refund_returns_shipping_at_21(self, db) -> None:
        """1 unit + the buyer's shipping refunded: the goods at the product's
        rate, the shipping at ML's 21% -- never all of it at 10,5%."""
        order_id = 7010
        _order(db, order_id)
        _line(db, order_id, "MLA-X", Decimal("1000.00"), Decimal("10.50"), 3)
        _payment(
            db,
            70101,
            order_id,
            status="approved",
            transaction_amount=Decimal("3000.00"),
            shipping_amount=Decimal("121.00"),
            net_received_amount=Decimal("3121.00"),
            transaction_amount_refunded=Decimal("1121.00"),
        )
        db.commit()

        result = descomponer_neto(db, [order_id])[order_id]

        assert result.reconcilia is True
        (goods,) = _refund_components(result)
        assert (goods.bruto, goods.alicuota) == (Decimal("-1000.00"), Decimal("10.50"))
        (envio,) = [c for c in result.componentes if c.concepto == CONCEPTO_DEVOLUCION_ENVIO]
        assert (envio.bruto, envio.alicuota) == (Decimal("-121.00"), Decimal("21"))

    def test_candidate_lines_sharing_a_rate_identify_it(self, db) -> None:
        """Two 10,5% lines both explain the amount: the product is ambiguous
        but its rate is not, so the refund is identified."""
        order_id = 7011
        _order(db, order_id)
        _line(db, order_id, "MLA-A", Decimal("500.00"), Decimal("10.50"), 1)
        _line(db, order_id, "MLA-B", Decimal("500.00"), Decimal("10.50"), 1)
        _line(db, order_id, "MLA-C", Decimal("2000.00"), Decimal("21.00"), 1)
        _payment(
            db,
            70111,
            order_id,
            status="approved",
            transaction_amount=Decimal("3000.00"),
            net_received_amount=Decimal("3000.00"),
            transaction_amount_refunded=Decimal("500.00"),
        )
        db.commit()

        result = descomponer_neto(db, [order_id])[order_id]

        assert result.reconcilia is True
        assert result.razones == []
        (refund,) = _refund_components(result)
        assert (refund.bruto, refund.alicuota) == (Decimal("-500.00"), Decimal("10.50"))


class TestCostDetailShowsKeptUnits:
    def test_the_per_item_detail_says_how_many_came_back(self, db) -> None:
        from app.services.ml_ventas_desglose.deducciones import resolve_costo_mercaderia_detalle

        order_id = _seed_cpe220_partial_refund(db)

        (detalle,) = resolve_costo_mercaderia_detalle(db, [order_id])[order_id]

        assert detalle.quantity == 3
        assert detalle.devueltas == 1

    def test_without_a_refund_nothing_came_back(self, db) -> None:
        from app.services.ml_ventas_desglose.deducciones import resolve_costo_mercaderia_detalle

        order_id = 7301
        _order(db, order_id, status="paid")
        _line(db, order_id, "MLA-1", Decimal("100.00"), Decimal("21.00"), 2)
        _payment(db, 73011, order_id, status="approved", net_received_amount=Decimal("200.00"))
        db.commit()

        (detalle,) = resolve_costo_mercaderia_detalle(db, [order_id])[order_id]

        assert detalle.devueltas == 0


def _seed_superseded_payment(db) -> int:
    """Order 2000017412381024 as stored in production: one unit at 171930
    (10,5%). The buyer first paid 50030, ML refunded that payment in full, and
    the sale was paid again as 121930 + 50000 (a rejected 121900 attempt sits
    beside them). Nothing came back: the approved payments cover the line."""
    order_id = 2000017412381024
    _order(db, order_id, status="paid")
    _line(db, order_id, "MLA1516464499", Decimal("171930.00"), Decimal("10.50"), 1)
    _payment(
        db,
        168770391488,
        order_id,
        status="rejected",
        transaction_amount=Decimal("121900.00"),
        shipping_amount=Decimal("0.00"),
        net_received_amount=Decimal("0.00"),
        transaction_amount_refunded=Decimal("0.00"),
        coupon_amount=Decimal("0.00"),
    )
    _charge(db, 168770391488, "tax", "tax_withholding_collector-debitos_creditos", "731.40", "0.00")
    _charge(db, 168770391488, "tax", "tax_withholding_sirtac-buenos_aires", "365.70", "0.00")
    _payment(
        db,
        168770902340,
        order_id,
        status="refunded",
        transaction_amount=Decimal("50030.00"),
        shipping_amount=Decimal("0.00"),
        net_received_amount=Decimal("49579.73"),
        transaction_amount_refunded=Decimal("50030.00"),
        coupon_amount=Decimal("0.00"),
    )
    _charge(db, 168770902340, "tax", "tax_withholding_collector-debitos_creditos", "300.18", "300.18")
    _charge(db, 168770902340, "tax", "tax_withholding_sirtac-buenos_aires", "150.09", "150.09")
    _payment(
        db,
        168954939048,
        order_id,
        status="approved",
        transaction_amount=Decimal("121930.00"),
        shipping_amount=Decimal("0.00"),
        net_received_amount=Decimal("72021.36"),
        transaction_amount_refunded=Decimal("0.00"),
        coupon_amount=Decimal("0.00"),
    )
    _charge(db, 168954939048, "fee", "financing_add_on_fee", "14442.12", "0.00")
    _charge(db, 168954939048, "fee", "meli_percentage_fee", "26649.15", "0.00")
    _charge(db, 168954939048, "shipping", "shp_cross_docking", "7720.00", "0.00")
    _charge(db, 168954939048, "tax", "tax_withholding_collector-debitos_creditos", "731.58", "0.00")
    _charge(db, 168954939048, "tax", "tax_withholding_sirtac-buenos_aires", "365.79", "0.00")
    _payment(
        db,
        168955888184,
        order_id,
        status="approved",
        transaction_amount=Decimal("50000.00"),
        shipping_amount=Decimal("0.00"),
        net_received_amount=Decimal("49550.00"),
        transaction_amount_refunded=Decimal("0.00"),
        coupon_amount=Decimal("0.00"),
    )
    _charge(db, 168955888184, "tax", "tax_withholding_collector-debitos_creditos", "300.00", "0.00")
    _charge(db, 168955888184, "tax", "tax_withholding_sirtac-buenos_aires", "150.00", "0.00")
    db.commit()
    return order_id


class TestSupersededPayment:
    """gauss-pago-reemplazado: a payment refunded in full and paid again is
    not a refund of the sale."""

    def test_a_refunded_and_repaid_payment_is_not_a_devolucion(self, db) -> None:
        order_id = _seed_superseded_payment(db)

        result = descomponer_neto(db, [order_id])[order_id]

        assert _refund_components(result) == []
        assert result.diferencia == Decimal("0")
        assert result.reconcilia is True
        assert result.razones == []
        assert result.neto_sin_iva is not None
        assert result.reembolso_total is False

    def test_a_fully_refunded_payment_the_others_do_not_cover_is_still_a_refund(self, db) -> None:
        """2 x 1000 paid as two payments of 1000; one came back in full. The
        approved payment covers one unit only, so this IS a refund."""
        order_id = 3000
        _order(db, order_id)
        _line(db, order_id, "MLA-2U", Decimal("1000.00"), Decimal("21.00"), 2)
        _payment(
            db,
            30001,
            order_id,
            status="approved",
            transaction_amount=Decimal("1000.00"),
            shipping_amount=Decimal("0.00"),
            net_received_amount=Decimal("1000.00"),
            transaction_amount_refunded=Decimal("0.00"),
        )
        _payment(
            db,
            30002,
            order_id,
            status="refunded",
            transaction_amount=Decimal("1000.00"),
            shipping_amount=Decimal("0.00"),
            net_received_amount=Decimal("1000.00"),
            transaction_amount_refunded=Decimal("1000.00"),
        )
        db.commit()

        result = descomponer_neto(db, [order_id])[order_id]

        (refund,) = _refund_components(result)
        assert refund.bruto == Decimal("-1000.00")
        assert result.reconcilia is True

    def test_the_cost_side_reads_no_unit_back_either(self, db) -> None:
        from app.services.ml_ventas_desglose.devoluciones import unidades_devueltas_by_order

        order_id = _seed_superseded_payment(db)

        assert unidades_devueltas_by_order(db, [order_id]) == {order_id: {}}
