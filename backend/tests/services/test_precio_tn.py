"""The one TN price formula (owner, 16/12) and the export rounding it shares."""

from decimal import Decimal

import pytest

from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.services.precio_tn import precio_tn, precio_tn_item, precios_tn_items, redondear_a_10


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


def _producto(db, item_id: int, precio_web: str | None, *, participa: bool = True) -> None:
    db.add(ProductoERP(item_id=item_id, codigo=f"C{item_id}", descripcion=f"Producto {item_id}"))
    db.flush()
    precio = Decimal(precio_web) if precio_web is not None else None
    db.add(ProductoPricing(item_id=item_id, participa_web_transferencia=participa, precio_web_transferencia=precio))


@pytest.fixture()
def catalogo(db) -> list[int]:
    """10 and 11 priced, 20 outside Web Transferencia, 30 without a web price, 99 unknown; card percentage 15."""
    _producto(db, 10, "1000")
    _producto(db, 11, "999")
    _producto(db, 20, "1000", participa=False)
    _producto(db, 30, None)
    db.add(TiendaConfig(clave="porcentaje_tarjeta_tn", valor=15))
    db.flush()
    return [10, 11, 20, 30, 99]


class TestPreciosTnItems:
    def test_the_bulk_prices_equal_the_one_item_price_none_cases_included(self, db, catalogo) -> None:
        precios = precios_tn_items(db, catalogo)

        assert precios == {item_id: precio_tn_item(db, item_id) for item_id in catalogo}
        assert precios == {10: Decimal("1150.00"), 11: Decimal("1150.00"), 20: None, 30: None, 99: None}

    def test_a_given_percentage_wins_over_the_configured_one(self, db, catalogo) -> None:
        precios = precios_tn_items(db, catalogo, porcentaje=10)

        assert precios == {item_id: precio_tn_item(db, item_id, 10) for item_id in catalogo}
        assert precios[10] == Decimal("1100.00")

    def test_without_a_configured_percentage_it_counts_as_zero(self, db) -> None:
        _producto(db, 10, "1234")
        db.flush()

        assert precios_tn_items(db, [10]) == {10: Decimal("1230.00")} == {10: precio_tn_item(db, 10)}

    def test_no_ids_and_repeated_ids(self, db, catalogo) -> None:
        assert precios_tn_items(db, []) == {}
        assert precios_tn_items(db, [10, 10, None]) == {10: Decimal("1150.00")}

    def test_one_query_for_the_prices_and_one_for_the_percentage_whatever_the_count(
        self, db, catalogo, query_counter
    ) -> None:
        for items in ([10], catalogo):
            with query_counter() as counter:
                precios_tn_items(db, items)

            assert (counter.matching("productos_pricing"), counter.matching("tienda_config")) == (1, 1)
            assert counter.total == 2
