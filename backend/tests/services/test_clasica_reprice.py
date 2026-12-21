"""The Clásica price at a kept markup (clasica-auto-delete S3): same computation as aplicar-markup-masivo."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from app.services import clasica_reprice


def _contexto(adicional: float = 4.0) -> SimpleNamespace:
    return SimpleNamespace(constantes={"markup_adicional_cuotas": adicional})


def _calls(results: dict[int, dict]) -> tuple[list[dict], object]:
    seen: list[dict] = []

    def fake(**kwargs):
        seen.append(kwargs)
        return results[kwargs["pricelist_id"]]

    return seen, fake


PRODUCTO = SimpleNamespace(item_id=7, iva=21.0, subcategoria_id=3)


def test_clasica_has_no_additional_markup_and_cuotas_use_the_product_one():
    seen, fake = _calls(
        {4: {"precio": 1234.6}, 17: {"precio": 1400.123}, 14: {"precio": 1500.0}, 13: {"error": "x"}, 23: {"precio": 0}}
    )
    pricing = SimpleNamespace(markup_adicional_cuotas_custom=6.5)
    with (
        patch.object(clasica_reprice, "calcular_precio_producto", side_effect=fake),
        patch.object(clasica_reprice, "resolver_costo_envio", return_value=900.0),
    ):
        prices = clasica_reprice.prices_at_markup(None, PRODUCTO, pricing, 20.0, 1000.0, _contexto())

    assert prices == {"precio_lista_ml": 1235.0, "precio_3_cuotas": 1400.12, "precio_6_cuotas": 1500.0}
    by_list = {c["pricelist_id"]: c for c in seen}
    assert by_list[4]["adicional_markup"] == 0
    assert {by_list[p]["adicional_markup"] for p in (17, 14, 13, 23)} == {6.5}
    assert {c["markup_objetivo"] for c in seen} == {20.0}
    assert {(c["costo"], c["envio"], c["moneda_costo"]) for c in seen} == {(1000.0, 900.0, "ARS")}


def test_cuotas_without_a_product_value_use_the_global_additional_markup():
    seen, fake = _calls(
        {4: {"precio": 1000.0}, 17: {"precio": 1.0}, 14: {"precio": 1.0}, 13: {"precio": 1.0}, 23: {"precio": 1.0}}
    )
    with (
        patch.object(clasica_reprice, "calcular_precio_producto", side_effect=fake),
        patch.object(clasica_reprice, "resolver_costo_envio", return_value=0.0),
    ):
        clasica_reprice.prices_at_markup(
            None, PRODUCTO, SimpleNamespace(markup_adicional_cuotas_custom=None), 15.0, 1.0, _contexto(3.0)
        )

    assert {c["adicional_markup"] for c in seen if c["pricelist_id"] != 4} == {3.0}


def test_no_clasica_price_means_none():
    _seen, fake = _calls({4: {"error": "sin costo", "costo_ars": None}})
    with (
        patch.object(clasica_reprice, "calcular_precio_producto", side_effect=fake),
        patch.object(clasica_reprice, "resolver_costo_envio", return_value=0.0),
    ):
        assert (
            clasica_reprice.prices_at_markup(
                None, PRODUCTO, SimpleNamespace(markup_adicional_cuotas_custom=None), 15.0, None, _contexto()
            )
            is None
        )
