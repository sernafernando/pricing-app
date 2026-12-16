"""The one TN price formula (owner, 16/12) and the export rounding it shares."""

import pytest

from app.services.precio_tn import precio_tn, redondear_a_10


@pytest.mark.parametrize(
    ("precio", "esperado"),
    [
        (1024.99, 1020),
        (1026, 1030),
        (1030, 1030),
        # Ties go to the even ten, as the exports' round() always did.
        (1025, 1020),
        (1035, 1040),
    ],
)
def test_rounds_to_the_nearest_ten_like_the_exports(precio: float, esperado: int) -> None:
    assert redondear_a_10(precio) == esperado
    assert redondear_a_10(precio) == int(round(precio / 10) * 10)


def test_the_tn_price_is_the_web_price_plus_the_card_percentage_rounded_to_ten() -> None:
    # 1000 x 1.15 = 1150; 999 x 1.15 = 1148.85 -> 1150; 1234 x 1.10 = 1357.4 -> 1360.
    assert precio_tn(1000, 15) == 1150
    assert precio_tn(999, 15) == 1150
    assert precio_tn(1234, 10) == 1360


def test_a_missing_percentage_counts_as_zero() -> None:
    assert precio_tn(1234, None) == 1230
