"""States of a TN variant's link (tn-vinculaciones S2): pure precedence rules, no database.

A manual correction wins and is never overwritten; GBP disagreeing with it is a doubt. A GBP link is a doubt when the
EAN or our SKU link disagrees or is ambiguous, a GBP failure when its three last values are 0, else OK. An active TN
variant nobody links is "sin vincular". EAN keys keep the `-OB` suffix: an open-box item is a different item.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.tn_vinculaciones.estados import Estado, VinculoActual, calcular_estado, normalizar_codigo
from app.services.tn_vinculaciones.gbp import RelacionGbp


def relacion(item_id: int = 10, *, precio: str = "100", promo: str = "0", stock: str = "3") -> RelacionGbp:
    return RelacionGbp(
        tn_product_id=1,
        tn_variant_id=11,
        gbp_relation_id=500,
        item_id=item_id,
        last_price=Decimal(precio),
        last_promo=Decimal(promo),
        last_stock=Decimal(stock),
        last_update=None,
        disabled=False,
    )


def estado(**kwargs) -> Estado | None:
    defaults = {"relacion": relacion(), "actual": None, "activa": True, "item_sku": None, "candidatos_ean": (10,)}
    return calcular_estado(**{**defaults, **kwargs})


class TestGbpLink:
    def test_ean_and_sku_agree_is_ok(self) -> None:
        assert estado(item_sku=10) == Estado("ok", None)

    def test_two_ean_candidates_is_an_ambiguous_doubt_even_when_gbp_is_one_of_them(self) -> None:
        assert estado(candidatos_ean=(10, 20)) == Estado("duda", "ean_ambiguo")

    def test_one_ean_candidate_other_than_gbp_is_a_doubt(self) -> None:
        assert estado(candidatos_ean=(20,)) == Estado("duda", "ean_distinto")

    def test_no_ean_candidate_is_a_doubt(self) -> None:
        assert estado(candidatos_ean=()) == Estado("duda", "sin_ean")

    def test_our_sku_link_to_another_item_is_a_doubt(self) -> None:
        assert estado(item_sku=20) == Estado("duda", "sku_distinto")

    def test_all_three_last_values_at_zero_is_a_gbp_failure(self) -> None:
        assert estado(relacion=relacion(precio="0", promo="0.00", stock="0.0000")) == Estado(
            "falla_gbp", "ultimos_en_cero"
        )

    @pytest.mark.parametrize(("precio", "promo", "stock"), [("1", "0", "0"), ("0", "1", "0"), ("0", "0", "1")])
    def test_one_non_zero_last_value_is_not_a_failure(self, precio: str, promo: str, stock: str) -> None:
        assert estado(relacion=relacion(precio=precio, promo=promo, stock=stock)) == Estado("ok", None)

    def test_a_doubt_wins_over_a_failure(self) -> None:
        cero = relacion(precio="0", promo="0", stock="0")
        assert estado(relacion=cero, candidatos_ean=(10, 20)) == Estado("duda", "ean_ambiguo")


class TestManualCorrection:
    def test_no_vincular_stays_whatever_gbp_says(self) -> None:
        actual = VinculoActual(origen="manual", item_id=None, estado="no_vincular")
        assert estado(actual=actual, candidatos_ean=(20, 30)) == Estado("no_vincular", None)

    def test_gbp_linking_another_item_sends_it_back_to_doubts(self) -> None:
        actual = VinculoActual(origen="manual", item_id=20, estado="ok")
        assert estado(actual=actual) == Estado("duda", "gbp_distinto_de_manual")

    def test_confirmar_gbp_skips_the_ean_and_sku_checks(self) -> None:
        actual = VinculoActual(origen="manual", item_id=10, estado="ok")
        assert estado(actual=actual, candidatos_ean=(10, 20), item_sku=30) == Estado("ok", None)

    def test_confirmed_gbp_link_with_zeros_is_still_a_gbp_failure(self) -> None:
        actual = VinculoActual(origen="manual", item_id=10, estado="ok")
        cero = relacion(precio="0", promo="0", stock="0")
        assert estado(actual=actual, relacion=cero) == Estado("falla_gbp", "ultimos_en_cero")

    def test_manual_link_without_gbp_is_ok(self) -> None:
        actual = VinculoActual(origen="manual", item_id=20, estado="ok")
        assert estado(actual=actual, relacion=None, candidatos_ean=()) == Estado("ok", None)


class TestMarcadoAMano:
    """ "Marcar duda" (S3, Vinculados OK): the doubt stays through every import until a correction."""

    @pytest.mark.parametrize("origen", ["gbp", "manual"])
    def test_a_row_marked_by_hand_stays_a_doubt_while_gbp_agrees(self, origen: str) -> None:
        actual = VinculoActual(origen=origen, item_id=10, estado="duda", motivo_estado="marcado_a_mano")
        assert estado(actual=actual, item_sku=10) == Estado("duda", "marcado_a_mano")

    def test_a_gbp_row_marked_by_hand_that_gbp_dropped_is_sin_vincular(self) -> None:
        actual = VinculoActual(origen="gbp", item_id=10, estado="duda", motivo_estado="marcado_a_mano")
        assert estado(actual=actual, relacion=None) == Estado("sin_vincular", None)

    def test_another_doubt_reason_is_recomputed(self) -> None:
        actual = VinculoActual(origen="gbp", item_id=10, estado="duda", motivo_estado="ean_ambiguo")
        assert estado(actual=actual, item_sku=10) == Estado("ok", None)


class TestSinVincular:
    def test_active_variant_without_any_link_is_sin_vincular(self) -> None:
        assert estado(relacion=None) == Estado("sin_vincular", None)

    def test_inactive_variant_without_any_link_has_no_row(self) -> None:
        assert estado(relacion=None, activa=False) is None

    def test_an_imported_row_gbp_dropped_is_sin_vincular_again(self) -> None:
        actual = VinculoActual(origen="gbp", item_id=10, estado="ok")
        assert estado(relacion=None, actual=actual) == Estado("sin_vincular", None)


class TestNormalizarCodigo:
    @pytest.mark.parametrize(
        ("valor", "esperado"),
        [
            (" 0097855171627 ", "97855171627"),
            ("649528900470-ob", "649528900470-OB"),
            ("b110-toner", "B110-TONER"),
            ("000", None),
            ("  ", None),
            (None, None),
        ],
    )
    def test_trims_uppercases_and_strips_leading_zeros_keeping_ob(self, valor: str | None, esperado) -> None:
        assert normalizar_codigo(valor) == esperado

    def test_open_box_and_new_item_keys_differ(self) -> None:
        assert normalizar_codigo("6925281963636-OB") != normalizar_codigo("6925281963636")
