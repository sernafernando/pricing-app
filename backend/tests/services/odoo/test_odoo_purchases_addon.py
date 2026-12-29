"""The addon `pricing_bridge_purchases`: what is owed of an order, and that a payment is never made twice. Its `rules.py`
alone, without Odoo. Invented amounts."""

from __future__ import annotations

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[4] / "odoo_addons" / "pricing_bridge_purchases" / "rules.py"
_spec = importlib.util.spec_from_file_location("pricing_bridge_purchases_rules", _PATH)
rules = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = rules  # dataclasses look their module up
_spec.loader.exec_module(rules)

TOTAL = Decimal("121.00")


def bill(total: str, residual: str) -> rules.Bill:
    return rules.Bill(Decimal(total), Decimal(residual))


def payment(position: int = 1, amount: str = "100", loose: str = "0", journal: int = 7, day: str = "d1", **state):
    return rules.Payment(position, journal, Decimal(amount), day, loose=Decimal(loose), **state)


@pytest.mark.parametrize(
    ("bills", "payments", "left"),
    [
        ([], [], "121"),
        ([], [payment(amount="21", loose="21")], "100"),  # paid before its invoice
        ([bill("121", "121")], [], "121"),
        ([bill("121", "21")], [payment()], "21"),  # matched: it is already in what is left of the invoice
        ([bill("121", "0")], [], "0"),  # paid by hand in Odoo
        ([bill("121", "121")], [payment(loose="100", undone=True)], "121"),
        ([bill("60", "0")], [payment(amount="60")], "61"),  # the rest is not invoiced yet
    ],
)
def test_what_is_owed(bills, payments, left) -> None:
    assert rules.owed(TOTAL, bills, payments) == Decimal(left)


def test_a_payment_can_be_new_or_already_made() -> None:
    assert rules.check_payment(payment(), [], TOTAL) == rules.NEW
    # Its answer was lost and it is asked again: nothing is owed any more, and it is not a second payment.
    assert rules.check_payment(payment(), [payment()], Decimal(0)) == rules.DONE
    assert rules.check_payment(payment(2, "21"), [payment()], Decimal(21)) == rules.NEW
    # The first one was deleted by hand in Odoo.
    assert rules.check_payment(payment(3, "21"), [payment(2)], Decimal(21)) == rules.NEW


@pytest.mark.parametrize(
    ("asked", "made", "why"),
    [
        (payment(amount="121.01"), [], "mayor"),
        (payment(amount="0"), [], "mayor que cero"),
        (payment(2), [], "cambiaron"),  # it saw a payment that is not there
        (payment(1, "50"), [payment()], "otro pago"),  # somebody else paid meanwhile
        (payment(1, journal=8), [payment()], "otro pago"),
        (payment(1, day="d2"), [payment()], "otro pago"),
        (payment(), [payment(undone=True)], "anuló"),
        (payment(), [payment(draft=True)], "borrador"),  # by hand in Odoo: it can be posted again
        (payment(2), [payment(draft=True)], "borrador"),
    ],
)
def test_a_payment_that_is_refused(asked, made, why) -> None:
    with pytest.raises(rules.Refused, match=why):
        rules.check_payment(asked, made, TOTAL)
