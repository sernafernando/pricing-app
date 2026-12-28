"""The trial products: told by their number, found by code, name or EAN, and never mixed with real ones."""

from __future__ import annotations

import pytest

from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.services import trial_products

SCREEN, MOUSE, RETIRED = FIRST_TRIAL_ITEM, FIRST_TRIAL_ITEM + 1, FIRST_TRIAL_ITEM + 2


@pytest.fixture()
def products(db) -> None:
    for item_id, code, name, ean in (
        (SCREEN, "PRUEBA-SERIE", "Monitor de prueba", "2900000000018"),
        (MOUSE, "PRUEBA-SINSERIE", "Mouse de prueba", "2900000000025"),
        (RETIRED, "PRUEBA-VIEJO", "Monitor viejo de prueba", "2900000000032"),
    ):
        db.add(
            TrialProduct(
                item_id=item_id, code=code, name=name, ean=ean, vat=21, cost=100, price=130, active=item_id != RETIRED
            )
        )
    db.flush()


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("prueba", [SCREEN, MOUSE]),
        ("PRUEBA monitor", [SCREEN]),
        ("prueba-sinserie", [MOUSE]),
        (" 2900000000025 ", [MOUSE]),
        ("29000000000", []),  # an EAN is scanned whole
        ("%", []),
        ("  ", []),
    ],
)
def test_search(db, products, query, found) -> None:
    assert [p.item_id for p in trial_products.search(db, query, 20)] == found


def test_an_exact_code_comes_first_and_the_limit_holds(db, products) -> None:
    db.add(TrialProduct(item_id=RETIRED + 1, code="MOUSE", name="Otro", ean="2900000000049", vat=21, cost=1, price=2))
    db.flush()
    assert [p.item_id for p in trial_products.search(db, "mouse", 1)] == [RETIRED + 1]


def test_read_gives_the_inactive_ones_too_and_never_a_real_one(db, products) -> None:
    assert set(trial_products.read(db, [7001, SCREEN, RETIRED])) == {SCREEN, RETIRED}
    assert trial_products.read(db, [7001]) == {}


def test_they_are_told_by_their_number_and_not_mixed() -> None:
    assert (trial_products.is_trial(SCREEN), trial_products.is_trial(SCREEN - 1)) == (True, False)
    assert trial_products.is_mixed([7001, SCREEN])
    assert not trial_products.is_mixed([SCREEN, MOUSE])
    assert not trial_products.is_mixed([7001, 7002])
    assert not trial_products.is_mixed([])
