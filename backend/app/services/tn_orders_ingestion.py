"""Stores Tienda Nube orders, as the TN Orders API returns them, in `tn_orders` and its child tables
(`app/models/tn_order.py`). Called by the worker handler `tienda_nube.orders` for the backfill and the poll; the
webhook receiver (later PR) will call it too.

Rules:
- An order is written only when its payload is newer than the stored one (`updated_at` > `tn_orders.tn_updated_at`):
  an overlapping poll, a repeated page or an out-of-order delivery is a no-op.
- Every write that changed something besides `updated_at` appends one `tn_order_events` row with the old/new status
  trio and the changed top-level keys; personal data keys (contact_*, billing_*, addresses, customer) are recorded as
  `{"changed": true}`, never with their values. An order whose `updated_at` can't be parsed is skipped, counted in
  `sin_fecha` and logged.
- Lines are replaced by the payload's lines, except `item_id`/`match_source`: once a line has a product it keeps it,
  so re-linking a TN variant later does not rewrite past sales.
- A line's product: `tienda_nube_productos` by (product_id, variant_id) (it already carries the SKU match and the
  manual `producto_tn_vinculos`), else the catalog sync's SKU rule against `productos_erp.codigo` (exact, then
  without / with a leading 0), else none. No ERP table is read (owner L59).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.tn_order import TnOrder, TnOrderEvent, TnOrderFulfillment, TnOrderItem

logger = logging.getLogger(__name__)

# Keys that change on every write and say nothing about the order.
_DIFF_IGNORED = {"updated_at"}
# Personal data: an event records THAT it changed, never its values (the current values live only in `tn_orders`).
_PII_KEYS = {"customer", "client_details", "shipping_address", "billing_address", "note"}
_PII_PREFIXES = ("contact_", "billing_")


def _is_pii(key: str) -> bool:
    return key in _PII_KEYS or key.startswith(_PII_PREFIXES)


def parse_ts(value: Any) -> datetime | None:
    """TN timestamps (`2026-11-29T14:03:44+0000`, also `+00:00`, `Z` or fractional seconds). A value without an
    offset is UTC, as TN sends every timestamp."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _money(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _str(value: Any, limit: int | None = None) -> str | None:
    if value is None or value == "":
        return None
    text_value = str(value)
    return text_value[:limit] if limit else text_value


def _coupon_codes(order: dict) -> list[str] | None:
    coupons = order.get("coupon") or []
    codes = [str(c.get("code")) for c in coupons if isinstance(c, dict) and c.get("code")]
    return codes or None


def order_columns(order: dict) -> dict[str, Any]:
    """The typed `tn_orders` columns of one API order; `raw` is the payload itself."""
    payment = order.get("payment_details") or {}
    promo = order.get("promotional_discount") or {}
    customer = order.get("customer") or {}
    return {
        "tn_order_id": int(order["id"]),
        "number": _int(order.get("number")),
        "status": _str(order.get("status"), 32),
        "payment_status": _str(order.get("payment_status"), 32),
        "shipping_status": _str(order.get("shipping_status"), 32),
        "tn_created_at": parse_ts(order.get("created_at")),
        "tn_updated_at": parse_ts(order.get("updated_at")),
        "paid_at": parse_ts(order.get("paid_at")),
        "shipped_at": parse_ts(order.get("shipped_at")),
        "closed_at": parse_ts(order.get("closed_at")),
        "cancelled_at": parse_ts(order.get("cancelled_at")),
        "cancel_reason": _str(order.get("cancel_reason")),
        "currency": _str(order.get("currency"), 8),
        "subtotal": _money(order.get("subtotal")),
        "discount": _money(order.get("discount")),
        "discount_coupon": _money(order.get("discount_coupon")),
        "discount_gateway": _money(order.get("discount_gateway")),
        "promotional_discount": _money(promo.get("total_discount_amount") if isinstance(promo, dict) else None),
        "shipping_cost_customer": _money(order.get("shipping_cost_customer")),
        "shipping_cost_owner": _money(order.get("shipping_cost_owner")),
        "total": _money(order.get("total")),
        "total_paid": _money(order.get("total_paid")),
        "coupon_codes": _coupon_codes(order),
        "gateway": _str(order.get("gateway"), 64),
        "gateway_name": _str(order.get("gateway_name"), 128),
        "gateway_payment_id": _str(order.get("gateway_id"), 128),
        "payment_method": _str(payment.get("method"), 64),
        "card_company": _str(payment.get("credit_card_company"), 64),
        "installments": _int(payment.get("installments")),
        "payment_count": _int(order.get("payment_count")),
        "shipping_option": _str(order.get("shipping_option")),
        "shipping_option_code": _str(order.get("shipping_option_code"), 128),
        "shipping_carrier_name": _str(order.get("shipping_carrier_name"), 128),
        "shipping_pickup_type": _str(order.get("shipping_pickup_type"), 32),
        "shipping_tracking_number": _str(order.get("shipping_tracking_number"), 128),
        "storefront": _str(order.get("storefront"), 32),
        "customer_id": _int(customer.get("id")) if isinstance(customer, dict) else None,
        "contact_name": _str(order.get("contact_name")),
        "contact_email": _str(order.get("contact_email")),
        "contact_phone": _str(order.get("contact_phone")),
        "contact_identification": _str(order.get("contact_identification"), 64),
        "billing_name": _str(order.get("billing_name")),
        "billing_document_type": _str(order.get("billing_document_type"), 32),
        "note": _str(order.get("note")),
        "owner_note": _str(order.get("owner_note")),
        "raw": order,
    }


def item_rows(order: dict) -> list[dict[str, Any]]:
    rows = []
    for line in order.get("products") or []:
        promotions = line.get("promotions") or {}
        rows.append(
            {
                "tn_order_id": int(order["id"]),
                "tn_line_id": int(line["id"]),
                "product_id": _int(line.get("product_id")),
                "variant_id": _int(line.get("variant_id")),
                "sku": _str(line.get("sku"), 100),
                "barcode": _str(line.get("barcode"), 100),
                "name": _str(line.get("name")),
                "variant_values": line.get("variant_values") or None,
                "price": _money(line.get("price")),
                "compare_at_price": _money(line.get("compare_at_price")),
                "quantity": _int(line.get("quantity")) or 0,
                "promo_pct": _money(promotions.get("percentage_off") if isinstance(promotions, dict) else None),
                "is_gift": line.get("is_gift"),
                "free_shipping": line.get("free_shipping"),
            }
        )
    return rows


def fulfillment_rows(order: dict) -> list[dict[str, Any]]:
    rows = []
    for f in order.get("fulfillments") or []:
        if not isinstance(f, dict) or not f.get("id"):
            continue
        location = f.get("assigned_location") or {}
        rows.append(
            {
                "fulfillment_id": str(f["id"])[:64],
                "tn_order_id": int(order["id"]),
                "number": _str(f.get("number"), 32),
                "status": _str(f.get("status"), 32),
                "location_name": _str(location.get("name")) if isinstance(location, dict) else None,
                "shipping": f.get("shipping"),
                "tracking_info": f.get("tracking_info"),
            }
        )
    return rows


def _diff(old: dict, new: dict) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key in sorted((set(old) | set(new)) - _DIFF_IGNORED):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        if _is_pii(key) or isinstance(before, (dict, list)) or isinstance(after, (dict, list)):
            changes[key] = {"changed": True}
        else:
            changes[key] = {"old": before, "new": after}
    return changes


_VARIANTES_SQL = text(
    "SELECT product_id, variant_id, item_id FROM tienda_nube_productos "
    "WHERE variant_id IN :variantes AND item_id IS NOT NULL"
).bindparams(bindparam("variantes", expanding=True))

_CODIGOS_SQL = text(
    "SELECT codigo, MIN(item_id) AS item_id FROM productos_erp WHERE codigo IN :codigos GROUP BY codigo"
).bindparams(bindparam("codigos", expanding=True))


def _sku_candidates(sku: str) -> list[str]:
    """The catalog sync's SKU rule (`tienda_nube_sync_shared._MATCH_SKU_SQL`), in its order of preference."""
    if sku.startswith("0"):
        return [sku, sku[1:]] if len(sku) > 1 else [sku]
    return [sku, "0" + sku]


def resolver_productos(db: Session, rows: list[dict[str, Any]]) -> None:
    """Sets `item_id` and `match_source` on each line row, in place."""
    variantes = sorted({r["variant_id"] for r in rows if r["variant_id"] is not None})
    por_variante: dict[tuple[int | None, int], int] = {}
    if variantes:
        for product_id, variant_id, item_id in db.execute(_VARIANTES_SQL, {"variantes": variantes}):
            por_variante[(product_id, variant_id)] = item_id
    candidatos = sorted({c for r in rows if r["sku"] for c in _sku_candidates(r["sku"])})
    por_codigo: dict[str, int] = {}
    if candidatos:
        por_codigo = {codigo: item_id for codigo, item_id in db.execute(_CODIGOS_SQL, {"codigos": candidatos})}
    for row in rows:
        item_id = por_variante.get((row["product_id"], row["variant_id"]))
        if item_id is not None:
            row["item_id"], row["match_source"] = item_id, "variante"
            continue
        for candidato in _sku_candidates(row["sku"]) if row["sku"] else []:
            if candidato in por_codigo:
                row["item_id"], row["match_source"] = por_codigo[candidato], "sku"
                break
        else:
            row["item_id"], row["match_source"] = None, "none"


def upsert_orders(db: Session, orders: list[dict], *, source: str) -> dict[str, int]:
    """Writes the orders that are newer than what is stored. Does not commit. Returns counters for the job detail."""
    counters = {
        "recibidas": len(orders),
        "nuevas": 0,
        "actualizadas": 0,
        "sin_cambios": 0,
        "sin_fecha": 0,
        "lineas_sin_producto": 0,
    }
    latest: dict[int, dict] = {}
    for order in orders:
        if not isinstance(order, dict) or order.get("id") is None or parse_ts(order.get("updated_at")) is None:
            # Never silent: without `updated_at` the order can't be ordered against what is stored.
            counters["sin_fecha"] += 1
            order_id = order.get("id") if isinstance(order, dict) else None
            logger.warning("tn_orders: order %s skipped, unparseable updated_at", order_id)
            continue
        key = int(order["id"])
        if key not in latest or parse_ts(order["updated_at"]) > parse_ts(latest[key]["updated_at"]):
            latest[key] = order
    if not latest:
        return counters

    stored = {
        row.tn_order_id: row
        for row in db.query(
            TnOrder.tn_order_id,
            TnOrder.tn_updated_at,
            TnOrder.status,
            TnOrder.payment_status,
            TnOrder.shipping_status,
            TnOrder.raw,
        ).filter(TnOrder.tn_order_id.in_(list(latest)))
    }
    to_write: list[tuple[int, dict, dict[str, Any], list[dict[str, Any]]]] = []
    for order_id, order in latest.items():
        columns = order_columns(order)
        before = stored.get(order_id)
        if before is not None and before.tn_updated_at >= columns["tn_updated_at"]:
            counters["sin_cambios"] += 1
            continue
        to_write.append((order_id, order, columns, item_rows(order)))
    # One product lookup for every line of the batch (the backfill brings ~1.4k orders at once).
    resolver_productos(db, [line for *_, lines in to_write for line in lines])

    for order_id, order, columns, lines in to_write:
        before = stored.get(order_id)

        insert_order = insert(TnOrder).values(**columns)
        db.execute(
            insert_order.on_conflict_do_update(
                index_elements=[TnOrder.tn_order_id],
                set_={
                    **{k: insert_order.excluded[k] for k in columns if k != "tn_order_id"},
                    "refreshed_at": text("now()"),
                },
            )
        )

        line_ids = [r["tn_line_id"] for r in lines]
        stale = db.query(TnOrderItem).filter(TnOrderItem.tn_order_id == order_id)
        if line_ids:
            stale = stale.filter(TnOrderItem.tn_line_id.notin_(line_ids))
        stale.delete(synchronize_session=False)
        if lines:
            insert_lines = insert(TnOrderItem).values(lines)
            db.execute(
                insert_lines.on_conflict_do_update(
                    index_elements=[TnOrderItem.tn_order_id, TnOrderItem.tn_line_id],
                    set_={
                        **{
                            k: insert_lines.excluded[k]
                            for k in lines[0]
                            if k not in ("tn_order_id", "tn_line_id", "item_id", "match_source")
                        },
                        "item_id": text("COALESCE(tn_order_items.item_id, excluded.item_id)"),
                        "match_source": text(
                            "CASE WHEN tn_order_items.item_id IS NOT NULL THEN tn_order_items.match_source "
                            "ELSE excluded.match_source END"
                        ),
                    },
                )
            )
            counters["lineas_sin_producto"] += sum(1 for r in lines if r["item_id"] is None)

        db.query(TnOrderFulfillment).filter(TnOrderFulfillment.tn_order_id == order_id).delete(
            synchronize_session=False
        )
        fulfillments = fulfillment_rows(order)
        if fulfillments:
            insert_fulfillments = insert(TnOrderFulfillment).values(fulfillments)
            db.execute(
                insert_fulfillments.on_conflict_do_update(
                    index_elements=[TnOrderFulfillment.fulfillment_id],
                    set_={k: insert_fulfillments.excluded[k] for k in fulfillments[0] if k != "fulfillment_id"},
                )
            )

        diff = _diff(before.raw or {}, order) if before else None
        if before is None or diff:
            db.add(
                TnOrderEvent(
                    tn_order_id=order_id,
                    source=source,
                    tn_updated_at=columns["tn_updated_at"],
                    status_old=before.status if before else None,
                    status_new=columns["status"],
                    payment_status_old=before.payment_status if before else None,
                    payment_status_new=columns["payment_status"],
                    shipping_status_old=before.shipping_status if before else None,
                    shipping_status_new=columns["shipping_status"],
                    diff=diff,
                )
            )
        counters["actualizadas" if before else "nuevas"] += 1
    db.flush()
    return counters


def latest_tn_updated_at(db: Session) -> datetime | None:
    """The poll cursor: the newest TN `updated_at` stored. `None` = nothing stored yet (backfill)."""
    return db.execute(text("SELECT MAX(tn_updated_at) FROM tn_orders")).scalar()
