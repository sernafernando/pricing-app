"""What the builder needs from Pricing's tables, loaded for a whole batch of orders at once (no query per order):
the variant links, the items' IVA rates and the customers' sellers. The builder itself stays a pure function over this
plain data."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.cliente_contacto import ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_item_taxes import TBItemTaxes
from app.models.tb_tax_name import TBTaxName
from app.models.tn_vinculaciones import TnVinculoVariante
from app.services.tn_pedidos_sombra.constants import COMP_ID, SPECIAL_ITEM_IDS


@dataclass(frozen=True)
class VariantLink:
    """`tn_vinculos_variante.estado` and the chosen item."""

    estado: str
    item_id: int | None


@dataclass(frozen=True)
class BuildContext:
    variant_links: Mapping[int, VariantLink] = field(default_factory=dict)
    # item_id -> IVA percentage (21.00); an item missing here has no usable rate
    iva_percent_by_item: Mapping[int, Decimal] = field(default_factory=dict)
    # customer id -> sm_id: the real seller kept in Pricing (`cliente_vendedor`) and the one GBP has (`tb_customer`)
    pricing_seller_by_customer: Mapping[int, int] = field(default_factory=dict)
    gbp_seller_by_customer: Mapping[int, int] = field(default_factory=dict)


def _iva_percent_by_item(db: Session, item_ids: Collection[int]) -> dict[int, Decimal]:
    """The item's IVA rate from `tb_item_taxes` -> `tb_tax_name`. An item with several taxes keeps the ones named IVA;
    when the rate is still not a single one, the item has none (the order goes to review instead of guessing)."""
    if not item_ids:
        return {}
    rows = (
        db.query(TBItemTaxes.item_id, TBTaxName.tax_desc, TBTaxName.tax_percentage)
        .join(TBTaxName, (TBTaxName.comp_id == TBItemTaxes.comp_id) & (TBTaxName.tax_id == TBItemTaxes.tax_id))
        .filter(TBItemTaxes.comp_id == COMP_ID, TBItemTaxes.item_id.in_(item_ids), TBTaxName.tax_percentage.isnot(None))
        .all()
    )
    taxes: dict[int, list[tuple[str, Decimal]]] = {}
    for item_id, description, percentage in rows:
        taxes.setdefault(item_id, []).append((description or "", Decimal(percentage)))
    rates: dict[int, Decimal] = {}
    for item_id, found in taxes.items():
        named_iva = [rate for description, rate in found if "iva" in description.lower()]
        distinct = set(named_iva or [rate for _, rate in found])
        if len(distinct) == 1:
            rates[item_id] = distinct.pop()
    return rates


def load_context(db: Session, orders: Collection, lines_by_order: Mapping[int, Collection]) -> BuildContext:
    """Variant links, IVA rates and sellers for every order of the batch, in one query each."""
    variant_ids = {line.variant_id for lines in lines_by_order.values() for line in lines if line.variant_id}
    links: dict[int, VariantLink] = {}
    if variant_ids:
        for variant_id, estado, item_id in (
            db.query(TnVinculoVariante.tn_variant_id, TnVinculoVariante.estado, TnVinculoVariante.item_id)
            .filter(TnVinculoVariante.tn_variant_id.in_(variant_ids))
            .all()
        ):
            links[variant_id] = VariantLink(estado, item_id)
    # The shipping and payment-discount items always: their lines are priced with their own IVA too.
    item_ids = {link.item_id for link in links.values() if link.item_id is not None} | set(SPECIAL_ITEM_IDS)
    customer_ids = {order.cliente_id for order in orders if order.cliente_id is not None}
    pricing_sellers: dict[int, int] = {}
    gbp_sellers: dict[int, int] = {}
    if customer_ids:
        pricing_sellers = dict(
            db.query(ClienteVendedor.cust_id, ClienteVendedor.sm_id).filter(ClienteVendedor.cust_id.in_(customer_ids))
        )
        gbp_sellers = {
            cust_id: sm_id
            for cust_id, sm_id in db.query(TBCustomer.cust_id, TBCustomer.sm_id).filter(
                TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(customer_ids)
            )
            if sm_id is not None
        }
    return BuildContext(
        variant_links=links,
        iva_percent_by_item=_iva_percent_by_item(db, item_ids),
        pricing_seller_by_customer=pricing_sellers,
        gbp_seller_by_customer=gbp_sellers,
    )
