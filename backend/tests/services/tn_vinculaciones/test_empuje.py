"""The pilot push decision and the shadow log (tn-vinculaciones T3: S6, S7).

A field is pushed only when OUR value moved away from "our base"; TN's value differing alone never pushes (the owner's
rule: TN's value stays the default). Promo is never pushed (L4) and an unknown stock is never pushed. Our stock is
`productos_erp.stock` (L11): GBP's report 78 is never read.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tn_vinculaciones import TnPushLog, TnSyncCampo, TnVinculoVariante
from app.services.precio_tn import precio_tn_item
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


class TestStockPricing:
    def test_productos_erp_stock_negative_is_0_and_a_missing_row_or_null_is_unknown(self, db) -> None:
        db.add_all(
            [
                ProductoERP(item_id=10, codigo="C10", descripcion="Diez", stock=9),
                ProductoERP(item_id=13, codigo="C13", descripcion="Trece", stock=-2),
                ProductoERP(item_id=14, codigo="C14", descripcion="Catorce"),
            ]
        )
        db.flush()
        db.query(ProductoERP).filter(ProductoERP.item_id == 14).update({"stock": None})  # the insert default is 0
        db.flush()

        assert empuje.stock_pricing(db, [10, 13, 14, 99, 10]) == {10: 9, 13: 0, 14: None, 99: None}
        assert empuje.stock_pricing(db, []) == {}


class TestSinReporte78:
    def test_the_pilot_never_reads_gbp_report_78(self) -> None:
        from app.services.tn_vinculaciones import piloto

        for modulo in (empuje, piloto):
            assert not hasattr(modulo, "fetch_gbp_report_78")
            assert not hasattr(modulo, "leer_stock_gbp")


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

    def test_only_the_latest_shadow_of_each_variant_and_field_counts(self, db) -> None:
        db.add_all(
            [
                TnPushLog(tn_variant_id=12, campo="precio", valor_nuevo="1100.00", modo="sombra"),
                TnPushLog(tn_variant_id=12, campo="precio", valor_nuevo="1150.00", modo="sombra"),
                TnPushLog(tn_variant_id=12, campo="stock", valor_nuevo="2", modo="sombra"),
                TnPushLog(tn_variant_id=13, campo="precio", valor_nuevo="1100.00", modo="sombra"),
                TnPushLog(tn_variant_id=13, campo="precio", valor_nuevo="1100.00", modo="externo"),
            ]
        )
        db.flush()

        nuevas = empuje.registrar_sombra(
            db,
            [
                Cambio(12, 1, 10, "precio", "1200.00", Decimal("1100.00")),  # the latest is 1150.00: written
                Cambio(12, 1, 10, "stock", "4", 2),  # the latest: skipped
                Cambio(13, 1, 10, "precio", "1200.00", Decimal("1100")),  # the latest shadow, as a number: skipped
                Cambio(14, 1, 10, "precio", "1200.00", Decimal("1100.00")),  # none yet: written
            ],
        )

        assert nuevas == 2
        assert _sombras(db)[-2:] == [
            (12, "precio", "1200.00", "1100.00", "sombra"),
            (14, "precio", "1200.00", "1100.00", "sombra"),
        ]

    def test_one_read_of_the_log_whatever_the_number_of_changes(self, db, query_counter) -> None:
        for cuantos, variante in ((1, 100), (40, 200)):
            cambios = [Cambio(variante + i, 1, 10, "precio", "1.00", Decimal("2.00")) for i in range(cuantos)]
            db.add_all(
                TnPushLog(tn_variant_id=c.tn_variant_id, campo="precio", valor_nuevo="1.50", modo="sombra")
                for c in cambios
            )
            db.flush()

            with query_counter() as counter:
                assert empuje.registrar_sombra(db, cambios) == cuantos

            assert counter.matching("tn_push_log") == 1


def _precio_web(db, item_id: int, precio_web: str | None, *, participa: bool = True, stock: int = 3) -> None:
    db.add(ProductoERP(item_id=item_id, codigo=f"C{item_id}", descripcion=f"Item {item_id}", stock=stock))
    db.flush()
    precio = Decimal(precio_web) if precio_web is not None else None
    db.add(ProductoPricing(item_id=item_id, participa_web_transferencia=participa, precio_web_transferencia=precio))


class TestCalcularCambios:
    def test_our_price_is_the_shared_tn_price_of_each_item(self, db) -> None:
        _precio_web(db, 10, "1000")
        _precio_web(db, 20, "1000", participa=False)
        db.add(TiendaConfig(clave="porcentaje_tarjeta_tn", valor=10))
        filas = [_fila(), _fila(tn_variant_id=22, item_id=20)]
        bases = {12: BASE, 22: _base(precio=("1200.00", "1000.00"), stock=("4", "5"))}
        db.flush()

        cambios = empuje.calcular_cambios(db, filas, bases=bases, forzar=True)

        # item 20 is outside Web Transferencia: no price of ours, only its stock
        assert [(c.tn_variant_id, c.campo, c.valor_nuevo) for c in cambios] == [
            (12, "precio", precio_tn_item(db, 10)),
            (12, "stock", 3),
            (22, "stock", 3),
        ]
        assert precio_tn_item(db, 10) == Decimal("1100.00")

    def test_a_constant_number_of_queries_for_one_item_and_for_many(self, db, query_counter) -> None:
        items = list(range(10, 40))
        for item_id in items:
            _precio_web(db, item_id, str(1000 + item_id))
        db.add(TiendaConfig(clave="porcentaje_tarjeta_tn", valor=10))
        db.flush()
        cuentas = []
        for lote in (items[:1], items):
            filas = [_fila(tn_variant_id=1000 + item_id, item_id=item_id) for item_id in lote]
            with query_counter() as counter:
                empuje.calcular_cambios(db, filas)
            cuentas.append(
                (
                    counter.total,
                    counter.matching("productos_pricing"),
                    counter.matching("tienda_config"),
                    counter.matching("tn_sync_campos"),
                )
            )

        assert cuentas[0] == cuentas[1] == (4, 1, 1, 1)
