"""The pilot push decision and the shadow log (tn-vinculaciones T3: S6, S7).

A field is pushed only when OUR value moved away from "our base"; TN's value differing alone never pushes (the owner's
rule: TN's value stays the default). Promo is never pushed (L4) and an unknown stock is never pushed.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.tn_vinculaciones import TnPushLog, TnSyncCampo, TnVinculoVariante
from app.services.tn_vinculaciones import empuje
from app.services.tn_vinculaciones.empuje import Cambio, decidir


def _fila(**extra) -> TnVinculoVariante:
    datos = {"tn_variant_id": 12, "tn_product_id": 1, "item_id": 10, "origen": "gbp", "estado": "falla_gbp"}
    return TnVinculoVariante(**{**datos, "en_piloto": True, **extra})


def _base(**campos: tuple[str | None, str | None]) -> dict[str, TnSyncCampo]:
    return {
        campo: TnSyncCampo(tn_variant_id=12, campo=campo, valor_tn=tn, valor_nuestro_base=nuestro)
        for campo, (tn, nuestro) in campos.items()
    }


BASE = _base(precio=("1200.00", "1000.00"), stock=("4", "5"), precio_promocional=("900.00", None))


class TestDecidir:
    def test_nothing_changed_on_our_side_pushes_nothing(self) -> None:
        assert decidir(_fila(), BASE, {"precio": Decimal("1000.00"), "stock": 5}) == []

    def test_tn_differs_but_ours_did_not_move_pushes_nothing(self) -> None:
        base = _base(precio=("1.00", "1000.00"), stock=("999", "5"))

        assert decidir(_fila(), base, {"precio": Decimal("1000.00"), "stock": 5}) == []

    def test_values_compare_as_numbers_not_text(self) -> None:
        base = _base(precio=("1200.00", "1000"), stock=("4", "5.0000"))

        assert decidir(_fila(), base, {"precio": Decimal("1000.00"), "stock": 5}) == []

    def test_a_change_on_our_side_pushes_that_field_with_tns_baseline_value(self) -> None:
        cambios = decidir(_fila(), BASE, {"precio": Decimal("1100.00"), "stock": 5})

        assert cambios == [Cambio(12, 1, 10, "precio", "1200.00", Decimal("1100.00"))]

    def test_price_and_stock_both_changed(self) -> None:
        cambios = decidir(_fila(), BASE, {"precio": Decimal("1100.00"), "stock": 2})

        assert [(c.campo, c.valor_tn, c.valor_nuevo) for c in cambios] == [
            ("precio", "1200.00", Decimal("1100.00")),
            ("stock", "4", 2),
        ]

    def test_unknown_stock_is_skipped(self) -> None:
        assert decidir(_fila(), BASE, {"precio": Decimal("1000.00"), "stock": None}) == []

    def test_promo_is_never_pushed(self) -> None:
        base = _base(precio_promocional=("900.00", "800.00"))

        assert decidir(_fila(), base, {"precio_promocional": Decimal("700.00")}) == []

    @pytest.mark.parametrize("base", [{}, _base(precio=("1200.00", None), stock=("4", None))])
    def test_without_a_baseline_of_ours_nothing_is_pushed(self, base) -> None:
        assert decidir(_fila(), base, {"precio": Decimal("1100.00"), "stock": 2}) == []

    @pytest.mark.parametrize(
        "fila",
        [
            _fila(en_piloto=False),
            _fila(estado="duda"),
            _fila(estado="no_vincular"),
            _fila(estado="sin_vincular"),
            _fila(estado="ok"),
            _fila(item_id=None),
        ],
    )
    def test_only_pilot_rows_in_falla_gbp_are_pushed(self, fila) -> None:
        assert decidir(fila, BASE, {"precio": Decimal("1100.00"), "stock": 2}) == []

    def test_forced_push_sends_every_known_value_even_unchanged(self) -> None:
        cambios = decidir(_fila(), BASE, {"precio": Decimal("1000.00"), "stock": None}, forzar=True)

        assert cambios == [Cambio(12, 1, 10, "precio", "1200.00", Decimal("1000.00"))]

    def test_forced_push_still_ignores_rows_outside_the_pilot(self) -> None:
        assert decidir(_fila(estado="duda"), BASE, {"precio": Decimal("1.00")}, forzar=True) == []


class TestStockPorItem:
    def test_report_78_rows_map_item_to_available_stock_unknown_is_left_out(self) -> None:
        filas = [
            {"Item_ID": "10", "Stock_Disponible": "9.0000"},
            {"Item_ID": "11", "Stock_Disponible": ""},
            {"Item_ID": "12", "Stock_Disponible": None},
            {"Item_ID": "13", "Stock_Disponible": "-2.0000"},
            {"Item_ID": None, "Stock_Disponible": "1"},
            {"Item_ID": "10", "Stock_Disponible": "1"},
        ]

        assert empuje.stock_por_item(filas) == {10: 9, 13: 0}


def _sombras(db) -> list[tuple]:
    db.expire_all()
    filas = db.query(TnPushLog).order_by(TnPushLog.id).all()
    return [(f.tn_variant_id, f.campo, f.valor_tn, f.valor_nuevo, f.modo) for f in filas]


class TestSombra:
    def test_writes_one_row_per_change_and_never_repeats_the_same_value(self, db) -> None:
        cambio = Cambio(12, 1, 10, "precio", "1200.00", Decimal("1100.00"))

        assert empuje.registrar_sombra(db, [cambio, Cambio(12, 1, 10, "stock", "4", 2)]) == 2
        assert empuje.registrar_sombra(db, [cambio]) == 0
        assert empuje.registrar_sombra(db, [Cambio(12, 1, 10, "precio", "1200.00", Decimal("1150.00"))]) == 1

        assert _sombras(db) == [
            (12, "precio", "1200.00", "1100.00", "sombra"),
            (12, "stock", "4", "2", "sombra"),
            (12, "precio", "1200.00", "1150.00", "sombra"),
        ]

    def test_a_real_push_row_does_not_count_as_the_latest_shadow(self, db) -> None:
        db.add(TnPushLog(tn_variant_id=12, campo="precio", valor_nuevo="1100.00", modo="real", ok=True))
        db.flush()

        assert empuje.registrar_sombra(db, [Cambio(12, 1, 10, "precio", "1200.00", Decimal("1100.00"))]) == 1
