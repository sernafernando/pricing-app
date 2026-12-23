"""The GBP order Pricing would send for a TN order (tn-pedidos-sombra S2), as a pure function over the TN mirror rows and a
`BuildContext` read from Pricing's tables. It mirrors what GBP's TN module does today (measured on prod) and the owner's
decisions. No GBP call, no TN call, no database access: it cannot send anything.

The payload carries no personal data: the customer is an id, or a "would create" block with only the document TYPE and
TN's own customer id.

Never guess: an item whose link is not `ok` / `falla_gbp`, an item without an IVA rate, a CUIT buyer without a
customer, an ambiguous customer match: the order is `review`, with the reasons, and the payload shows what is known.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.services.tn_pedidos_sombra import constants as c
from app.services.tn_pedidos_sombra.context import BuildContext
from app.services.tn_pedidos_sombra.payment import payment_kind

CENT = Decimal("0.01")
LINKED_STATES = ("ok", "falla_gbp")


@dataclass(frozen=True)
class BuildResult:
    state: str  # built | review | skipped
    review_reasons: list[str] = field(default_factory=list)
    target_ssos_id: int | None = None
    payment_kind: str | None = None
    payload: dict[str, Any] | None = None


def money(value: Decimal | None) -> str:
    """Two decimals as text: JSON has no Decimal and a float would lose cents."""
    return format((value if value is not None else Decimal("0")).quantize(CENT, ROUND_HALF_UP), "f")


def is_cancelled(order: Any) -> bool:
    return order.status in ("cancelled", "voided") or order.payment_status == "voided"


def is_paid(order: Any) -> bool:
    return order.payment_status == "paid"


def _without_iva(price: Decimal, divisor: Decimal) -> Decimal:
    return (price / divisor).quantize(CENT, ROUND_HALF_UP)


def _customer(order: Any, reasons: list[str]) -> tuple[int | None, dict[str, Any] | None]:
    if order.cliente_id is not None:
        return order.cliente_id, None
    if order.cliente_match_source == "ambiguo":
        reasons.append("customer_match_ambiguous")
        return None, None
    document_type = (order.billing_document_type or "").strip().lower()
    if document_type == "dni":
        return None, {"fiscal_profile": "consumidor_final", "document_type": "dni", "tn_customer_id": order.customer_id}
    if document_type == "cuit":
        # Owner 22/12: "que cree los clientes con CUIT también para qué hicimos el módulo de afip?". The fiscal profile
        # comes from ARCA when the customer is created (tn-pedidos-gbp `cliente_tn`), never assumed Consumidor Final.
        return None, {"fiscal_profile": "arca", "document_type": "cuit", "tn_customer_id": order.customer_id}
    reasons.append("customer_document_unknown")
    return None, None


def _seller(cust_id: int | None, ctx: BuildContext) -> int:
    if cust_id is not None:
        return ctx.pricing_seller_by_customer.get(cust_id) or ctx.gbp_seller_by_customer.get(cust_id) or c.DEFAULT_SM_ID
    return c.DEFAULT_SM_ID


def _product_line(line: Any, ctx: BuildContext, reasons: list[str]) -> dict[str, Any]:
    link = ctx.variant_links.get(line.variant_id) if line.variant_id is not None else None
    entry: dict[str, Any] = {
        "kind": "product",
        "tn_line_id": line.tn_line_id,
        "variant_id": line.variant_id,
        "item_id": None,
        "qty": line.quantity,
        "price": None,
        "prli_id": c.PRLI_ID,
        "stor_id": c.STOR_ID,
        "curr_id": c.CURR_ID,
        "link_state": link.estado if link else "none",
    }
    if link is None or link.estado not in LINKED_STATES or link.item_id is None:
        reasons.append(f"item_link_{entry['link_state']}")
        return entry
    entry["item_id"] = link.item_id
    percent = ctx.iva_percent_by_item.get(link.item_id)
    if percent is None:
        reasons.append("item_iva_missing")
    elif line.price is None:
        reasons.append("item_price_missing")
    else:
        entry["price"] = money(_without_iva(Decimal(line.price), 1 + percent / 100))
    return entry


def _special_line(
    kind: str, item_id: int, qty: int, amount: Decimal, ctx: BuildContext, reasons: list[str]
) -> dict[str, Any]:
    """A shipping or payment-discount line as GBP's module writes it: `amount` without the item's own IVA."""
    percent = ctx.iva_percent_by_item.get(item_id)
    if percent is None:
        reasons.append("item_iva_missing")
    return {
        "kind": kind,
        "item_id": item_id,
        "qty": qty,
        "price": money(_without_iva(amount, 1 + percent / 100)) if percent is not None else None,
        "prli_id": c.PRLI_ID,
        "stor_id": c.STOR_ID,
        "curr_id": c.CURR_ID,
    }


def build(order: Any, lines: Sequence[Any], ctx: BuildContext) -> BuildResult:
    """`built` when the payload is complete, `review` with the reasons when a person must look, `skipped` for a
    cancelled or voided TN order (nothing would be created)."""
    if is_cancelled(order):
        return BuildResult("skipped", ["cancelled_in_tn"])
    reasons: list[str] = []
    paid = is_paid(order)
    kind = payment_kind(order)
    st_paid, st_unpaid = c.ST_ID_BY_PAYMENT_KIND[kind]
    target = c.SSOS_PAID if paid else c.SSOS_AREA_COMERCIAL
    cust_id, would_create = _customer(order, reasons)
    if order.number is None:
        reasons.append("order_number_missing")
    payload_lines = [_product_line(line, ctx, reasons) for line in sorted(lines, key=lambda line: line.tn_line_id)]
    shipping = Decimal(order.shipping_cost_customer or 0)
    if shipping > 0:
        payload_lines.append(_special_line("shipping", c.SHIPPING_ITEM_ID, 1, shipping, ctx, reasons))
    payment_discount = Decimal(order.discount_gateway or 0)
    if payment_discount > 0:
        payload_lines.append(
            _special_line("payment_discount", c.PAYMENT_DISCOUNT_ITEM_ID, -1, payment_discount, ctx, reasons)
        )
    payload = {
        "bra_id": c.BRA_ID,
        "cust_id": cust_id,
        "would_create_customer": would_create,
        "sm_id": _seller(cust_id, ctx),
        "st_id": st_paid if paid else st_unpaid,
        "ssos_id": target,
        "internal_annotation": f"Orden: {order.number}  ({order.tn_order_id})" if order.number is not None else None,
        "total": money(order.total) if order.total is not None else None,
        "lines": payload_lines,
        "discounts": {
            "gateway": money(order.discount_gateway),
            "coupon": money(order.discount_coupon),
            "promotional": money(order.promotional_discount),
        },
    }
    unique_reasons = list(dict.fromkeys(reasons))
    return BuildResult("review" if unique_reasons else "built", unique_reasons, target, kind, payload)
