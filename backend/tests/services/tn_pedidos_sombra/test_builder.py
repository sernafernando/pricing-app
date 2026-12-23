"""The payload builder (tn-pedidos-sombra S2): the GBP order Pricing would send for a TN order, as a pure function over
the TN mirror and Pricing's own tables. No GBP or TN call is possible here: the builder gets plain rows and a context."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.tn_pedidos_sombra.builder import build
from app.services.tn_pedidos_sombra.context import VariantLink
from app.services.tn_pedidos_sombra.payment import payment_kind
from tests.services.tn_pedidos_sombra.conftest import NUMBER, TN_ID, make_context, make_line, make_order


def built(order=None, lines=None, ctx=None):
    order = order or make_order()
    lines = [make_line()] if lines is None else lines
    return build(order, lines, ctx or make_context())


class TestHeader:
    def test_a_paid_order_with_a_linked_customer_and_items_is_built_for_area_20(self) -> None:
        result = built()

        assert (result.state, result.review_reasons) == ("built", [])
        assert (result.target_ssos_id, result.payment_kind) == (20, "mp_credit_card")
        payload = result.payload
        assert (payload["bra_id"], payload["cust_id"], payload["would_create_customer"]) == (45, 77, None)
        assert (payload["st_id"], payload["ssos_id"], payload["total"]) == (26, 20, "1210.00")

    def test_the_annotation_is_gbps_with_two_spaces_and_the_tn_id_in_parentheses(self) -> None:
        assert built().payload["internal_annotation"] == f"Orden: {NUMBER}  ({TN_ID})"

    def test_an_unpaid_order_goes_to_the_commercial_area_10_with_the_unpaid_st_id(self) -> None:
        result = built(make_order(payment_status="pending", paid_at=None))

        assert (result.state, result.target_ssos_id) == ("built", 10)
        assert (result.payload["st_id"], result.payload["ssos_id"]) == (19, 10)

    @pytest.mark.parametrize("status", ["pending", "authorized", "abandoned", None])
    def test_only_paid_goes_to_20(self, status) -> None:
        assert built(make_order(payment_status=status)).target_ssos_id == 10

    def test_the_seller_is_the_one_stored_in_pricing_for_the_customer(self) -> None:
        assert built().payload["sm_id"] == 5

    def test_without_a_pricing_seller_it_is_the_customers_seller_in_gbp(self) -> None:
        assert built(ctx=make_context(pricing_seller_by_customer={})).payload["sm_id"] == 9

    def test_without_any_seller_it_is_22_vendedor_tn(self) -> None:
        ctx = make_context(pricing_seller_by_customer={}, gbp_seller_by_customer={})
        assert built(ctx=ctx).payload["sm_id"] == 22

    def test_an_order_without_a_number_cannot_carry_the_annotation_and_goes_to_review(self) -> None:
        result = built(make_order(number=None))

        assert (result.state, result.review_reasons) == ("review", ["order_number_missing"])


class TestCustomer:
    def test_no_link_with_a_dni_would_create_a_consumidor_final_without_personal_data(self) -> None:
        result = built(make_order(cliente_id=None, cliente_match_source="none", billing_document_type="dni"))

        assert result.state == "built"
        payload = result.payload
        assert payload["cust_id"] is None and payload["sm_id"] == 22
        assert payload["would_create_customer"] == {
            "fiscal_profile": "consumidor_final",
            "document_type": "dni",
            "tn_customer_id": 900,
        }

    def test_no_link_with_a_cuit_would_create_the_customer_from_arca_never_as_consumidor_final(self) -> None:
        # Owner 22/12: "que cree los clientes con CUIT también para qué hicimos el módulo de afip?"
        result = built(make_order(cliente_id=None, cliente_match_source="none", billing_document_type="cuit"))

        assert (result.state, result.review_reasons) == ("built", [])
        assert result.payload["would_create_customer"] == {
            "fiscal_profile": "arca",
            "document_type": "cuit",
            "tn_customer_id": 900,
        }

    def test_no_link_and_no_document_type_goes_to_review(self) -> None:
        result = built(make_order(cliente_id=None, cliente_match_source="none", billing_document_type=None))

        assert (result.state, result.review_reasons) == ("review", ["customer_document_unknown"])

    def test_an_ambiguous_match_is_not_a_missing_customer(self) -> None:
        result = built(make_order(cliente_id=None, cliente_match_source="ambiguo"))

        assert (result.state, result.review_reasons) == ("review", ["customer_match_ambiguous"])

    def test_a_linked_customer_with_a_cuit_is_fine(self) -> None:
        assert built(make_order(billing_document_type="cuit")).state == "built"


class TestLines:
    def test_the_price_is_the_tn_unit_price_without_the_items_iva_at_two_decimals(self) -> None:
        ctx = make_context(
            variant_links={11: VariantLink("ok", 10), 21: VariantLink("falla_gbp", 20)},
            iva_percent_by_item={10: Decimal("21.00"), 20: Decimal("10.50")},
        )
        lines = [
            make_line(line_id=1, variant_id=11, price="1000.00", qty=2),
            make_line(line_id=2, variant_id=21, price="1105"),
        ]

        result = built(lines=lines, ctx=ctx)

        assert result.state == "built"
        assert result.payload["lines"] == [
            {"kind": "product", "tn_line_id": 1, "variant_id": 11, "item_id": 10, "qty": 2, "price": "826.45",
             "prli_id": 10, "stor_id": 1, "curr_id": 1, "link_state": "ok"},
            {"kind": "product", "tn_line_id": 2, "variant_id": 21, "item_id": 20, "qty": 1, "price": "1000.00",
             "prli_id": 10, "stor_id": 1, "curr_id": 1, "link_state": "falla_gbp"},
        ]  # fmt: skip

    def test_the_iva_rate_comes_from_the_item_never_a_fixed_21(self) -> None:
        ctx = make_context(iva_percent_by_item={10: Decimal("10.50")})

        line = built(lines=[make_line(price="1105.00")], ctx=ctx).payload["lines"][0]

        assert line["price"] == "1000.00"

    def test_an_item_without_an_iva_rate_goes_to_review_and_has_no_price(self) -> None:
        result = built(ctx=make_context(iva_percent_by_item={}))

        assert (result.state, result.review_reasons) == ("review", ["item_iva_missing"])
        assert result.payload["lines"][0]["price"] is None

    @pytest.mark.parametrize("estado", ["duda", "sin_vincular", "no_vincular"])
    def test_any_link_state_but_ok_or_falla_gbp_goes_to_review_and_never_guesses(self, estado) -> None:
        ctx = make_context(variant_links={11: VariantLink(estado, 10)})

        result = built(ctx=ctx)

        assert (result.state, result.review_reasons) == ("review", [f"item_link_{estado}"])
        assert result.payload["lines"][0]["item_id"] is None
        assert result.payload["lines"][0]["link_state"] == estado

    def test_a_variant_without_a_link_row_goes_to_review_as_none(self) -> None:
        result = built(ctx=make_context(variant_links={}))

        assert (result.state, result.review_reasons) == ("review", ["item_link_none"])

    def test_a_linked_row_without_an_item_goes_to_review(self) -> None:
        result = built(ctx=make_context(variant_links={11: VariantLink("ok", None)}))

        assert (result.state, result.review_reasons) == ("review", ["item_link_ok"])

    def test_each_reason_is_listed_once_in_the_order_it_was_found(self) -> None:
        ctx = make_context(
            variant_links={11: VariantLink("duda", 10), 12: VariantLink("duda", 10)}, iva_percent_by_item={}
        )
        lines = [
            make_line(line_id=1, variant_id=11),
            make_line(line_id=2, variant_id=12),
            make_line(line_id=3, variant_id=13),
        ]

        assert built(lines=lines, ctx=ctx).review_reasons == ["item_link_duda", "item_link_none"]


class TestShipping:
    # Owner (21/12): "fijate en los pedidos de tn que ya tenemos desde gbp". GBP's module adds item 2953 ("Envio tienda
    # nube", IVA 10.5 %) only when the customer pays shipping, at that cost without the item's IVA.
    def test_a_shipping_the_customer_pays_adds_item_2953_at_the_cost_without_its_own_iva(self) -> None:
        order = make_order(
            shipping_pickup_type="ship", shipping_cost_customer=Decimal("1105.00"), total=Decimal("2315.00")
        )

        result = built(order)

        assert result.payload["lines"][-1] == {
            "kind": "shipping", "item_id": 2953, "qty": 1, "price": "1000.00", "prli_id": 10, "stor_id": 1, "curr_id": 1,
        }  # fmt: skip
        assert [line["kind"] for line in result.payload["lines"]] == ["product", "shipping"]
        assert result.state == "built"

    @pytest.mark.parametrize("pickup_type", ["ship", "pickup"])
    def test_no_shipping_line_when_the_customer_pays_no_shipping(self, pickup_type) -> None:
        order = make_order(shipping_pickup_type=pickup_type, shipping_cost_customer=Decimal("0"))

        assert [line["kind"] for line in built(order).payload["lines"]] == ["product"]

    def test_without_the_shipping_items_iva_the_order_goes_to_review(self) -> None:
        order = make_order(shipping_pickup_type="ship", shipping_cost_customer=Decimal("1105.00"))

        result = built(order, ctx=make_context(iva_percent_by_item={10: Decimal("21.00")}))

        assert (result.state, result.review_reasons) == ("review", ["item_iva_missing"])
        assert result.payload["lines"][-1]["price"] is None


class TestPaymentDiscount:
    # GBP's module turns TN's payment-method discount into item 2954 ("Descuento pago tienda nube", IVA 21 %), qty -1.
    def test_a_payment_method_discount_adds_item_2954_with_qty_minus_one_without_its_iva(self) -> None:
        order = make_order(discount_gateway=Decimal("121.00"), total=Decimal("1089.00"))

        result = built(order)

        assert result.payload["lines"][-1] == {
            "kind": "payment_discount", "item_id": 2954, "qty": -1, "price": "100.00", "prli_id": 10, "stor_id": 1,
            "curr_id": 1,
        }  # fmt: skip
        assert result.state == "built"

    def test_shipping_and_payment_discount_can_both_be_there(self) -> None:
        order = make_order(
            shipping_pickup_type="ship", shipping_cost_customer=Decimal("1105.00"), discount_gateway=Decimal("121.00")
        )

        assert [line["kind"] for line in built(order).payload["lines"]] == ["product", "shipping", "payment_discount"]

    def test_coupon_and_promotional_discounts_stay_information_only(self) -> None:
        order = make_order(
            discount_gateway=Decimal("0"), discount_coupon=Decimal("5.50"), promotional_discount=Decimal("0")
        )

        payload = built(order).payload

        assert payload["discounts"] == {"gateway": "0.00", "coupon": "5.50", "promotional": "0.00"}
        assert [line["kind"] for line in payload["lines"]] == ["product"]


class TestCancelledOrVoided:
    @pytest.mark.parametrize(
        ("status", "payment_status"), [("cancelled", "paid"), ("open", "voided"), ("cancelled", "pending")]
    )
    def test_a_cancelled_or_voided_order_is_skipped_and_has_no_payload(self, status, payment_status) -> None:
        result = built(make_order(status=status, payment_status=payment_status))

        assert (result.state, result.review_reasons) == ("skipped", ["cancelled_in_tn"])
        assert (result.payload, result.target_ssos_id) == (None, None)


class TestPaymentKind:
    @pytest.mark.parametrize(
        ("gateway", "gateway_name", "method", "kind"),
        [
            ("mercadopago", "Mercado Pago", "credit_card", "mp_credit_card"),
            ("mercadopago", "Mercado Pago", "debit_card", "mp_debit_card"),
            ("mercadopago", "Mercado Pago", "wallet", "mp_wallet"),
            ("custom", "Transferencia o depósito bancario", None, "transfer"),
            ("custom", "Efectivo (Retiro en el local)", None, "cash_pickup"),
            ("pagonube", "Pago Nube", "wire_transfer", "pago_nube_wire"),
            ("custom", "Algo nuevo", None, "other"),
            (None, None, None, "other"),
        ],
    )
    def test_the_kinds_seen_in_prod(self, gateway, gateway_name, method, kind) -> None:
        order = make_order(gateway=gateway, gateway_name=gateway_name, payment_method=method)

        assert payment_kind(order) == kind
        assert built(order).payment_kind == kind
