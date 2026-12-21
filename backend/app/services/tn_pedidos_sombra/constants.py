"""What GBP's TN module does today, measured on prod (handoffs/tn-relevamiento-y-pedidos-tarea.md "Findings" and
"P1 research"), and the owner's decisions the shadow mirrors."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

COMP_ID = 1
BRA_ID = 45
# GBP's TN module creates its orders as this user; its orders are the ones the shadow compares with.
GBP_TN_USER_ID = 50021

PRLI_ID = 10
STOR_ID = 1
CURR_ID = 1
# "Vendedor TN": the last resort when neither Pricing nor GBP knows the customer's seller.
DEFAULT_SM_ID = 22

# Sale order states (`tb_sale_order_status`).
SSOS_AREA_COMERCIAL = 10  # "En Area Comercial": the owner's decision for an order whose payment is not credited
SSOS_PAID = 20  # "En Preparación"
SSOS_GBP_UNPAID = 5  # what GBP's module uses for an unpaid order: ours (10) against it is expected
SSOS_OK_FOR_EMISSION = 50
# In these states a person must cancel the order; before them a delete is enough (`SaleOrder_funDeleteData` works only
# on "Pendiente WEB", ssos 2).
SSOS_CANCEL_BY_HAND = (SSOS_PAID, SSOS_OK_FOR_EMISSION)
CANCEL_METHOD = "wsSaleOrder_funUpdateSSOS_ID(2) + SaleOrder_funDeleteData"

# Proposed payment condition (`st_id`): 26 "06-Tienda Nube" when TN shows the order paid at build time, else 19
# "02-Contado Cobranza Diferida". It matches today's observed use; the owner's rule is still open, so the shadow only
# records the comparison. Same value for every kind until the owner decides otherwise.
ST_ID_PAID = 26
ST_ID_UNPAID = 19
PAYMENT_KINDS = (
    "mp_credit_card",
    "mp_debit_card",
    "mp_wallet",
    "transfer",
    "cash_pickup",
    "pago_nube_wire",
    "other",
)
ST_ID_BY_PAYMENT_KIND: dict[str, tuple[int, int]] = {kind: (ST_ID_PAID, ST_ID_UNPAID) for kind in PAYMENT_KINDS}

# Shipping is a line with one of these items in GBP's module; which one and when is still to be learned, so ours is
# always the first and the comparison records the one GBP used.
SHIPPING_ITEM_ID = 2953
SHIPPING_ITEM_IDS = (2953, 2954)
SHIPPING_IVA_DIVISOR = Decimal("1.21")  # the owner's rule for shipping (S2), not an item's rate

LINE_KINDS = ("product", "shipping")

# GBP's order must exist this long after TN created the order before it counts as missing.
GBP_MISSING_AFTER = timedelta(minutes=30)
# A price or the total may differ by this much (GBP rounds per line).
TOLERANCE = Decimal("1")

BATCH_SIZE = 100
# Owner (21/12): "al pricing trae desde 01/10". Only TN orders created from 2026-10-01 00:00 Argentina (03:00 UTC)
# are built; an order without `tn_created_at` counts by `tn_updated_at`.
BACKLOG_START = datetime(2026, 10, 1, 3, 0, tzinfo=UTC)
# GBP orders are looked up from this long before the oldest TN order of the batch.
LOOKUP_MARGIN = timedelta(days=1)
