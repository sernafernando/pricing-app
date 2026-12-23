"""Our payload against the order GBP's own TN module created (tn-pedidos-sombra S3), field by field. Pure: it gets our
payload and what `gbp_lookup` read, and returns the status plus the detail the "Pedidos" tab shows.

Each field is `{"ours", "gbp", "equal", "expected"}`. `expected` marks a difference the owner decided (ssos 10 where
GBP's module uses 5 for an unpaid order): it is shown, labelled, and never makes the order a `diff`. Fields flagged
`informational` (TN's coupon and promotional discounts, which GBP's treatment of is unknown) are shown but
never decide the status.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.services.tn_pedidos_sombra import constants as c
from app.services.tn_pedidos_sombra.builder import money


@dataclass(frozen=True)
class GbpLine:
    item_id: int | None
    qty: Decimal
    price: Decimal


@dataclass(frozen=True)
class GbpOrder:
    soh_id: int
    bra_id: int
    cust_id: int | None
    sm_id: int | None
    st_id: int | None
    ssos_id: int | None
    total: Decimal | None
    discount: Decimal | None
    created_at: datetime | None
    lines: Sequence[GbpLine] = ()
    duplicates: int = 1  # GBP orders found for the same TN order (the newest is compared)


@dataclass(frozen=True)
class Comparison:
    status: str  # match | diff | gbp_missing | pending
    fields: dict[str, dict[str, Any]] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {"fields": self.fields, "context": self.context}


def _field(ours: Any, gbp: Any, *, equal: bool | None = None, expected: bool = False, informational: bool = False):
    entry: dict[str, Any] = {"ours": ours, "gbp": gbp, "equal": ours == gbp if equal is None else equal}
    entry["expected"] = expected
    if informational:
        entry["informational"] = True
    return entry


def _qty(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def _our_lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"item_id": line["item_id"], "qty": line["qty"], "price": line["price"]}
        for line in payload["lines"]
        if line["kind"] == "product"
    ]


def _gbp_lines(gbp: GbpOrder) -> list[dict[str, Any]]:
    return [
        {"item_id": line.item_id, "qty": _qty(line.qty), "price": money(line.price)}
        for line in gbp.lines
        if line.item_id not in c.SPECIAL_ITEM_IDS
    ]


def _special_field(payload: dict[str, Any], gbp: GbpOrder, kind: str, item_id: int) -> dict[str, Any]:
    """The signed amount (qty x price) of our shipping or payment-discount line against GBP's line with that item;
    `None` on a side without one. Equal when both lack it or the amounts are within the tolerance."""
    ours_line = next((line for line in payload["lines"] if line["kind"] == kind), None)
    gbp_lines = [line for line in gbp.lines if line.item_id == item_id]
    ours = (
        money(Decimal(ours_line["price"]) * ours_line["qty"])
        if ours_line is not None and ours_line["price"] is not None
        else None
    )
    theirs = money(sum((line.qty * line.price for line in gbp_lines), Decimal("0"))) if gbp_lines else None
    if ours_line is None and not gbp_lines:
        return _field(None, None, equal=True)
    return _field(ours, theirs, equal=_same_price(ours, theirs))


def _same_price(ours: str | None, gbp: str | None) -> bool:
    if ours is None or gbp is None:
        return False
    return abs(Decimal(ours) - Decimal(gbp)) <= c.TOLERANCE


def _match_lines(ours: list[dict[str, Any]], gbp: list[dict[str, Any]]):
    """Multiset match on (item, qty, price within the tolerance): each of ours takes one GBP line, whatever the order."""
    pending = list(gbp)
    unmatched_ours: list[dict[str, Any]] = []
    for line in ours:
        for index, candidate in enumerate(pending):
            if (
                candidate["item_id"] == line["item_id"]
                and candidate["qty"] == line["qty"]
                and _same_price(line["price"], candidate["price"])
            ):
                del pending[index]
                break
        else:
            unmatched_ours.append(line)
    return unmatched_ours, pending


def _header_fields(payload: dict[str, Any], gbp: GbpOrder) -> dict[str, dict[str, Any]]:
    ours_ssos = payload["ssos_id"]
    # The owner's decision: an unpaid order goes to the commercial area (10) where GBP's module leaves it in 5.
    expected_area = ours_ssos == c.SSOS_AREA_COMERCIAL and gbp.ssos_id == c.SSOS_GBP_UNPAID
    return {
        "customer": _field(payload["cust_id"], gbp.cust_id),
        "seller": _field(payload["sm_id"], gbp.sm_id),
        "branch": _field(payload["bra_id"], gbp.bra_id),
        "st_id": _field(payload["st_id"], gbp.st_id),
        "ssos_id": _field(ours_ssos, gbp.ssos_id, expected=expected_area),
    }


def _body_fields(payload: dict[str, Any], gbp: GbpOrder) -> dict[str, dict[str, Any]]:
    ours_lines, gbp_lines = _our_lines(payload), _gbp_lines(gbp)
    unmatched_ours, unmatched_gbp = _match_lines(ours_lines, gbp_lines)
    lines = _field(ours_lines, gbp_lines, equal=not unmatched_ours and not unmatched_gbp)
    lines["unmatched_ours"] = unmatched_ours
    lines["unmatched_gbp"] = unmatched_gbp

    ours_total = Decimal(payload["total"]) if payload["total"] is not None else None
    total_equal = (
        ours_total is not None and gbp.total is not None and abs(ours_total - Decimal(gbp.total)) <= c.TOLERANCE
    )
    return {
        "lines": lines,
        "shipping": _special_field(payload, gbp, "shipping", c.SHIPPING_ITEM_ID),
        "payment_discount": _special_field(payload, gbp, "payment_discount", c.PAYMENT_DISCOUNT_ITEM_ID),
        "total": _field(payload["total"], money(gbp.total) if gbp.total is not None else None, equal=total_equal),
        # Not comparable: GBP's treatment of TN's discounts is unknown (a no-item line, or none), so `equal` is null.
        "discounts": {
            "ours": payload["discounts"],
            "gbp": {
                "soh_discount": money(gbp.discount),
                "lines_without_item": [line for line in gbp_lines if line["item_id"] is None],
            },
            "equal": None,
            "expected": False,
            "informational": True,
        },
    }


def _waited_enough(tn_created_at: datetime | None, now: datetime) -> bool:
    if tn_created_at is None:
        return True
    if tn_created_at.tzinfo is None:
        tn_created_at = tn_created_at.replace(tzinfo=now.tzinfo)
    return now - tn_created_at >= c.GBP_MISSING_AFTER


def _status(fields: dict[str, dict[str, Any]]) -> str:
    unexplained = any(
        not entry["equal"] and not entry["expected"] and not entry.get("informational") for entry in fields.values()
    )
    return "diff" if unexplained else "match"


def _aware(value: datetime | None, reference: datetime) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=reference.tzinfo)
    return value


def compare(
    payload: dict[str, Any] | None,
    gbp: GbpOrder | None,
    *,
    state: str,
    tn_created_at: datetime | None,
    tn_paid_at: datetime | None,
    now: datetime,
) -> Comparison:
    """`pending` / `gbp_missing` while GBP has no order; else `match` or `diff` over the fields of what we could build:
    everything for a `built` order, the header for a `review` one (its lines are not known), only whether the order
    exists for a `skipped` one."""
    if payload is None and state != "skipped":
        return Comparison("pending")  # nothing could be built (a failed build): nothing to compare yet
    if gbp is None:
        if _waited_enough(tn_created_at, now):
            return Comparison("match" if state == "skipped" else "gbp_missing")
        return Comparison("pending")
    context: dict[str, Any] = {"gbp_orders_found": gbp.duplicates, "gbp_created_at": None, "tn_paid_at": None}
    if gbp.created_at is not None:
        context["gbp_created_at"] = gbp.created_at.isoformat()
    if tn_paid_at is not None:
        context["tn_paid_at"] = tn_paid_at.isoformat()
    created, paid = _aware(gbp.created_at, now), _aware(tn_paid_at, now)
    context["paid_before_gbp_created"] = None if created is None else (paid is not None and paid <= created)
    if payload is None:
        fields = {"order": _field("not_created", gbp.soh_id, equal=False, expected=True)}
    else:
        fields = _header_fields(payload, gbp)
        if state == "built":
            fields |= _body_fields(payload, gbp)
        if gbp.duplicates > 1:
            fields["gbp_orders"] = _field(1, gbp.duplicates)
    return Comparison(_status(fields), fields, context)
