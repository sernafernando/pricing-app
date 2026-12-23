"""Factories shared by the TN orders shadow tests (tn-pedidos-sombra). Every value is invented: no real order, customer
or seller. `make_order` / `make_line` build unsaved rows for the pure builder; the `seed_*` helpers write the rows the
job reads (TN mirror, links, IVA, sellers, and GBP's own order tables)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.models.cliente_contacto import ClienteVendedor
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.models.tb_customer import TBCustomer
from app.models.tb_item_taxes import TBItemTaxes
from app.models.tb_tax_name import TBTaxName
from app.models.tn_order import TnOrder, TnOrderItem
from app.models.tn_vinculaciones import TnVinculoVariante
from app.services.tn_pedidos_sombra.context import BuildContext, VariantLink

ART = ZoneInfo("America/Argentina/Buenos_Aires")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
TN_ID = 2_153_740_153  # above int4, like today's TN order ids
NUMBER = 1001
GBP_USER = 50021


def make_order(tn_order_id: int = TN_ID, **over) -> TnOrder:
    base = {
        "tn_order_id": tn_order_id,
        "number": NUMBER,
        "status": "open",
        "payment_status": "paid",
        "tn_created_at": NOW - timedelta(minutes=5),
        "tn_updated_at": NOW - timedelta(minutes=1),
        "paid_at": NOW - timedelta(minutes=2),
        "total": Decimal("1210.00"),
        "discount_gateway": Decimal("0"),
        "discount_coupon": Decimal("0"),
        "promotional_discount": Decimal("0"),
        "shipping_pickup_type": "pickup",
        "shipping_cost_customer": Decimal("0"),
        "gateway": "mercadopago",
        "payment_method": "credit_card",
        "customer_id": 900,
        "cliente_id": 77,
        "cliente_match_source": "doc",
        "billing_document_type": "dni",
        "raw": {},
    }
    base.update(over)
    return TnOrder(**base)


def make_line(tn_order_id: int = TN_ID, line_id: int = 1, *, variant_id: int = 11, price="1210.00", qty: int = 1):
    return TnOrderItem(
        tn_order_id=tn_order_id,
        tn_line_id=line_id,
        variant_id=variant_id,
        price=Decimal(str(price)),
        quantity=qty,
        match_source="variante",
    )


def make_context(**over) -> BuildContext:
    """Variant 11 linked ok to item 10 (IVA 21 %), the shipping item 2953 (10.5 %) and the payment-discount item 2954
    (21 %), customer 77 with Pricing seller 5 and GBP seller 9."""
    base = {
        "variant_links": {11: VariantLink("ok", 10)},
        "iva_percent_by_item": {10: Decimal("21.00"), 2953: Decimal("10.50"), 2954: Decimal("21.00")},
        "pricing_seller_by_customer": {77: 5},
        "gbp_seller_by_customer": {77: 9},
    }
    base.update(over)
    return BuildContext(**base)


def seed_catalog(db) -> None:
    """Items 10 (IVA 21 %) and 20 (IVA 10.5 %), shipping 2953 (10.5 %) and payment discount 2954 (21 %), variants 11 -> item 10 (ok) and 21 -> item 20 (falla_gbp), 31 duda;
    customer 77 with GBP seller 9 and the Pricing seller 5."""
    db.add_all(
        [
            TBTaxName(comp_id=1, tax_id=1, tax_desc="IVA 21%", tax_percentage=Decimal("21.00")),
            TBTaxName(comp_id=1, tax_id=2, tax_desc="IVA 10.5%", tax_percentage=Decimal("10.50")),
            TBItemTaxes(comp_id=1, item_id=10, tax_id=1),
            TBItemTaxes(comp_id=1, item_id=20, tax_id=2),
            TBItemTaxes(comp_id=1, item_id=2953, tax_id=2),
            TBItemTaxes(comp_id=1, item_id=2954, tax_id=1),
            TnVinculoVariante(tn_variant_id=11, tn_product_id=1, item_id=10, origen="gbp", estado="ok"),
            TnVinculoVariante(tn_variant_id=21, tn_product_id=2, item_id=20, origen="gbp", estado="falla_gbp"),
            TnVinculoVariante(tn_variant_id=31, tn_product_id=3, item_id=30, origen="gbp", estado="duda"),
            TBCustomer(comp_id=1, cust_id=77, sm_id=9),
            ClienteVendedor(cust_id=77, sm_id=5),
        ]
    )
    db.flush()


def seed_order(db, tn_order_id: int = TN_ID, *, lines=((1, 11, "1210.00", 1),), **over) -> TnOrder:
    order = make_order(tn_order_id, **over)
    db.add(order)
    db.add_all(
        [
            make_line(tn_order_id, line_id, variant_id=variant_id, price=price, qty=qty)
            for line_id, variant_id, price, qty in lines
        ]
    )
    db.flush()
    return order


def seed_gbp_order(
    db,
    tn_order_id: int = TN_ID,
    *,
    soh_id: int = 7001,
    user_id: int = GBP_USER,
    number: int = NUMBER,
    cust_id: int = 77,
    sm_id: int = 5,
    st_id: int = 26,
    ssos_id: int = 20,
    total="1210.00",
    created: datetime | None = None,
    lines=((10, 1, "1000.00"),),
    bra_id: int = 45,
) -> SaleOrderHeader:
    """GBP's own TN order as its module writes it: user 50021, annotation `Orden: <number>  (<tn id>)` (two spaces)."""
    header = SaleOrderHeader(
        comp_id=1,
        bra_id=bra_id,
        soh_id=soh_id,
        # GBP's clock is Argentina local time, stored without a zone.
        soh_cd=(created or NOW - timedelta(minutes=4)).astimezone(ART).replace(tzinfo=None),
        user_id=user_id,
        cust_id=cust_id,
        sm_id=sm_id,
        st_id=st_id,
        ssos_id=ssos_id,
        soh_total=Decimal(str(total)),
        soh_discount=Decimal("0"),
        soh_internalannotation=f"Orden: {number}  ({tn_order_id})",
    )
    db.add(header)
    for index, (item_id, qty, price) in enumerate(lines, start=1):
        db.add(
            SaleOrderDetail(
                comp_id=1,
                bra_id=bra_id,
                soh_id=soh_id,
                sod_id=index,
                item_id=item_id,
                sod_qty=Decimal(qty),
                sod_price=Decimal(str(price)),
            )
        )
    db.flush()
    return header
