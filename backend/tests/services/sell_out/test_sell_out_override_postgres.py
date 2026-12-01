"""Costo SI override sell out exclusions (costo-si-override T2, S4/S6): a sell out campaign excluded for a product
(by its `tipo` or its id) by the override governing the sale's day does not count that product's sales, exactly as
if the product were outside the campaign's groups on those days: no consumo row, and its cap stays for the others.

Postgres only (the rebuild takes advisory locks), in a throwaway schema (`_world` plus `costo_si_overrides`).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterator, List, Sequence

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from app.models.commercial_transaction import CommercialTransaction
from app.models.costo_si import CostoSiOverride, CostoSiPaso
from app.models.item_cost_list_history import ItemCostListHistory
from app.models.item_transaction import ItemTransaction
from app.models.sell_in import SellInBonoItem, SellInBonoMarca, SellInCompra, SellInCompraItem, SellInCompraPedido
from app.models.sell_out import SellOutCampana
from app.services.sell_out import asignacion, resumen
from app.services.sell_out.asignacion import recalcular
from tests.services.sell._schema import throwaway_schema
from tests.services.sell_out import _world as w

pytestmark = pytest.mark.postgres

D = date
ROUTERS = {"categoria": "Routers"}  # 2964 (TP-LINK) and 950 (MERCUSYS)


# What the costo SI engine reads to find a product's start (`costo_si.fuentes.inicio_de`): the allocator honours an
# override only from that same live start.
INICIO_TABLES = [
    CostoSiOverride.__table__,
    CostoSiPaso.__table__,
    SellInBonoMarca.__table__,
    SellInBonoItem.__table__,
    SellInCompra.__table__,
    SellInCompraItem.__table__,
    SellInCompraPedido.__table__,
    CommercialTransaction.__table__,
    ItemTransaction.__table__,
    ItemCostListHistory.__table__,
]
INICIO_STUBS = [
    "CREATE TABLE IF NOT EXISTS proveedores (id INTEGER PRIMARY KEY, nombre TEXT)",
    "CREATE TABLE IF NOT EXISTS pedidos_compra (id BIGINT PRIMARY KEY, tipo_cambio NUMERIC(18, 6), "
    "tipo_cambio_manual NUMERIC(18, 6))",
    "CREATE TABLE IF NOT EXISTS pedido_compra_facturas (id BIGSERIAL PRIMARY KEY, pedido_id BIGINT NOT NULL, "
    "ct_transaction_id BIGINT NOT NULL, fecha_factura DATE)",
    "CREATE TABLE IF NOT EXISTS v_facturas_compra_vigentes (ct_transaction BIGINT PRIMARY KEY, clasificacion TEXT, "
    "ct_docnumber TEXT)",
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    tablas = {t.name: t for t in [*w.TABLES, *INICIO_TABLES]}
    with throwaway_schema("sell_out_override", list(tablas.values()), [*w.STUBS, *INICIO_STUBS], after=w._install) as e:
        yield e


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)
    w.execute(engine, "DELETE FROM costo_si_overrides")
    w.execute(engine, "DELETE FROM costo_si_pasos")
    w.execute(engine, "UPDATE productos_erp SET moneda_costo = NULL")


def _override(
    engine: Engine,
    item_id: int,
    desde: date,
    *,
    tipos: Sequence[str] = (),
    campanas: Sequence[int] = (),
    anulado: bool = False,
    moneda: str = "ARS",  # the world's products have no moneda_costo: ARS, like the costo SI engine reads it
) -> int:
    """A costo SI override of `item_id` from `desde` excluding the given sell out kinds / campaigns."""
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO costo_si_overrides (item_id, fecha_desde, costo, moneda, se_actualiza, "
                "sell_out_tipos_excluidos, sell_out_campanas_excluidas, motivo, usuario_id, anulado_at, "
                "anulado_motivo) VALUES (:i, :d, 100, :m, true, CAST(:t AS varchar[]), CAST(:c AS bigint[]), "
                "'test', 7, CASE WHEN :a THEN now() END, CASE WHEN :a THEN 'quitado' END) RETURNING id"
            ),
            {"i": item_id, "d": desde, "t": list(tipos), "c": list(campanas), "a": anulado, "m": moneda},
        ).scalar()


def _recalcular(engine: Engine, *ids: int) -> None:
    with sessionmaker(bind=engine)() as db:
        recalcular(db, ids)
        db.commit()


def _filas(engine: Engine, campana_id: int) -> List[tuple]:
    """`(venta_ref, item_id, unidades, monto)` of one campaign, in sale order."""
    return [(r[2], r[3], r[5], r[6]) for r in w.consumos(engine, campana_id)]


class TestExclusion:
    def test_excluded_by_tipo_from_its_day_on_only_for_that_product(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])])
        antes = w.venta(engine, "ml", 2964, 1, D(2026, 11, 9))  # the day before the override: still counts
        w.venta(engine, "ml", 2964, 2, D(2026, 11, 10))  # the override's own day: excluded
        w.venta(engine, "fuera", 2964, 3, D(2026, 11, 20))  # excluded
        otro = w.venta(engine, "tn", 950, 4, D(2026, 11, 12))  # another product: counts
        _override(engine, 2964, D(2026, 11, 10), tipos=["por_unidad"])

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(antes, 2964, 1, Decimal("10.00")), (otro, 950, 4, Decimal("40.00"))]

    def test_an_exclusion_of_another_tipo_changes_nothing(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])])
        venta = w.venta(engine, "ml", 2964, 2, D(2026, 11, 12))
        _override(engine, 2964, D(2026, 11, 1), tipos=["porcentaje", "monto_total"])

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(venta, 2964, 2, Decimal("20.00"))]

    def test_excluded_by_campaign_id_leaves_the_other_campaigns(self, engine: Engine) -> None:
        grupo = w.grupo(engine, [ROUTERS])
        excluida = w.campana(engine, [grupo])
        otra = w.campana(engine, [grupo], monto_unit="5.00")
        venta = w.venta(engine, "ml", 2964, 2, D(2026, 11, 12))
        _override(engine, 2964, D(2026, 11, 1), campanas=[excluida])

        _recalcular(engine, excluida, otra)

        assert _filas(engine, excluida) == []
        assert _filas(engine, otra) == [(venta, 2964, 2, Decimal("10.00"))]

    def test_a_later_override_without_the_exclusion_ends_it(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])])
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 12))  # under the first override: excluded
        despues = w.venta(engine, "ml", 2964, 2, D(2026, 11, 15))  # the second one's day: counts again
        _override(engine, 2964, D(2026, 11, 10), tipos=["por_unidad"])
        _override(engine, 2964, D(2026, 11, 15))

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(despues, 2964, 2, Decimal("20.00"))]

    def test_a_removed_override_is_as_if_it_never_existed(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])])
        venta = w.venta(engine, "ml", 2964, 2, D(2026, 11, 12))
        _override(engine, 2964, D(2026, 11, 1), tipos=["por_unidad"], anulado=True)

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(venta, 2964, 2, Decimal("20.00"))]

    def test_removing_it_brings_the_sales_back_on_the_next_rebuild(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])])
        venta = w.venta(engine, "ml", 2964, 2, D(2026, 11, 12))
        override = _override(engine, 2964, D(2026, 11, 1), tipos=["por_unidad"])
        _recalcular(engine, campana)
        assert _filas(engine, campana) == []

        w.execute(
            engine,
            "UPDATE costo_si_overrides SET anulado_at = now(), anulado_motivo = 'quitado' WHERE id = :i",
            i=override,
        )
        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(venta, 2964, 2, Decimal("20.00"))]

    def test_without_overrides_the_rows_are_unchanged(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])], tope_unidades=4)
        a = w.venta(engine, "ml", 2964, 3, D(2026, 11, 2))
        b = w.venta(engine, "fuera", 950, 3, D(2026, 11, 3))
        _recalcular(engine, campana)
        sin = w.consumos(engine, campana)
        # An override with nothing excluded is the same as none.
        _override(engine, 2964, D(2026, 11, 1))
        _recalcular(engine, campana)

        assert w.consumos(engine, campana) == sin
        assert _filas(engine, campana) == [(a, 2964, 3, Decimal("30.00")), (b, 950, 1, Decimal("10.00"))]


class TestTope:
    def test_the_units_cap_stays_for_the_other_product(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])], tope_unidades=3)
        w.venta(engine, "ml", 2964, 3, D(2026, 11, 2))
        otro = w.venta(engine, "ml", 950, 3, D(2026, 11, 5))
        _override(engine, 2964, D(2026, 11, 1), tipos=["por_unidad"])

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(otro, 950, 3, Decimal("30.00"))]

    def test_the_money_cap_stays_for_the_other_product(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])], tope_monto="25.00")
        w.venta(engine, "ml", 2964, 3, D(2026, 11, 2))
        otro = w.venta(engine, "ml", 950, 3, D(2026, 11, 5))
        _override(engine, 2964, D(2026, 11, 1), campanas=[campana])

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(otro, 950, 3, Decimal("25.00"))]

    def test_a_return_dated_in_the_exclusion_frees_no_units(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])], tope_unidades=2)
        vieja = w.venta(engine, "ml", 2964, 2, D(2026, 11, 2))  # before the override: takes the whole cap
        w.venta(engine, "fuera", 2964, 1, D(2026, 11, 12), cliente=55)  # excluded
        # Its return, with no link to a sale: counted, it would free a unit of the 11/02 sale for 950.
        w.venta(engine, "fuera", 2964, 1, D(2026, 11, 13), signo=-1, cliente=None)
        w.venta(engine, "ml", 950, 1, D(2026, 11, 20))
        _override(engine, 2964, D(2026, 11, 10), tipos=["por_unidad"])

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(vieja, 2964, 2, Decimal("20.00"))]


class TestMontoTotal:
    def _campana(self, engine: Engine, total: str, criterio=None) -> int:
        return w.monto_total(engine, [w.grupo(engine, [ROUTERS])], total, reparto_criterio=criterio)

    def test_by_units_the_whole_total_goes_to_the_other_product(self, engine: Engine) -> None:
        campana = self._campana(engine, "100.00", "unidades")
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 2))
        otro = w.venta(engine, "ml", 950, 1, D(2026, 11, 3))
        _override(engine, 2964, D(2026, 11, 1), tipos=["monto_total"])

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(otro, 950, 1, Decimal("100.00"))]

    def test_in_equal_parts_the_excluded_product_gets_no_part(self, engine: Engine) -> None:
        campana = self._campana(engine, "100.00", "iguales")
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 2))
        otro = w.venta(engine, "ml", 950, 1, D(2026, 11, 3))
        _override(engine, 2964, D(2026, 11, 1), campanas=[campana])

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(otro, 950, 1, Decimal("100.00"))]

    def test_by_cost_the_excluded_product_weighs_nothing(self, engine: Engine) -> None:
        campana = self._campana(engine, "100.00", "costo")
        w.reparto(engine, campana, 2964, porcentaje="70")
        w.reparto(engine, campana, 950, porcentaje="30")
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 2))
        otro = w.venta(engine, "ml", 950, 1, D(2026, 11, 3))
        _override(engine, 2964, D(2026, 11, 1), tipos=["monto_total"])

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [(otro, 950, 1, Decimal("100.00"))]

    def _hand_split(self, engine: Engine) -> tuple:
        """60/40 by hand; 2964 (60) excluded by an override, 950 (40) sells. Returns (campaign, 950's sale)."""
        campana = self._campana(engine, "100.00")
        w.reparto(engine, campana, 2964, porcentaje="60")
        w.reparto(engine, campana, 950, porcentaje="40")
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 2))
        otro = w.venta(engine, "ml", 950, 1, D(2026, 11, 3))
        _override(engine, 2964, D(2026, 11, 1), tipos=["monto_total"])
        _recalcular(engine, campana)
        return campana, otro

    def test_a_hand_split_share_of_the_excluded_product_stays_unassigned(self, engine: Engine) -> None:
        # Owner A3: the excluded product's hand-set share stays unassigned; the other products' shares never move.
        campana, otro = self._hand_split(engine)

        assert _filas(engine, campana) == [(otro, 950, 1, Decimal("40.00"))]
        with sessionmaker(bind=engine)() as db:
            [out] = resumen.serializar(db, [db.get(SellOutCampana, campana)])
        reparto = out["resumen"]["reparto"]
        assert {k: reparto[k] for k in ("asignado", "asignado_sin_ventas", "sin_asignar", "sin_asignar_excluido")} == {
            "asignado": Decimal("40.00"),
            "asignado_sin_ventas": Decimal("0.00"),
            "sin_asignar": Decimal("0.00"),
            "sin_asignar_excluido": Decimal("60.00"),
        }

    def test_without_an_override_nothing_is_unassigned_for_exclusion(self, engine: Engine) -> None:
        campana = self._campana(engine, "100.00")
        w.reparto(engine, campana, 2964, porcentaje="60")
        w.reparto(engine, campana, 950, porcentaje="40")
        w.venta(engine, "ml", 950, 1, D(2026, 11, 3))
        _recalcular(engine, campana)

        with sessionmaker(bind=engine)() as db:
            [out] = resumen.serializar(db, [db.get(SellOutCampana, campana)])
        reparto = out["resumen"]["reparto"]
        assert (reparto["asignado_sin_ventas"], reparto["sin_asignar_excluido"]) == (Decimal("60.00"), Decimal("0.00"))

    def test_the_metricas_totals_count_it_once_like_sin_asignar(self, engine: Engine) -> None:
        # Like "Sin asignar" it belongs to no product: counted once on fecha_hasta, and for a scoped viewer only when
        # they see the campaign's whole reach (never as the excluded product's own share).
        self._hand_split(engine)

        with sessionmaker(bind=engine)() as db:
            todos = resumen.remanentes(db, D(2026, 11, 1), D(2026, 12, 31))
            solo_excluido = resumen.remanentes(db, D(2026, 11, 1), D(2026, 12, 31), visibles=[2964])
            ambos = resumen.remanentes(db, D(2026, 11, 1), D(2026, 12, 31), visibles=[2964, 950])

        assert (todos.monto_ars, solo_excluido.monto_ars, ambos.monto_ars) == (
            Decimal("60.00"),
            Decimal("0"),
            Decimal("60.00"),
        )

    def test_the_split_preview_drops_the_excluded_sales_too(self, engine: Engine) -> None:
        campana = self._campana(engine, "100.00", "unidades")
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 2))
        otro = w.venta(engine, "ml", 950, 1, D(2026, 11, 3))
        _override(engine, 2964, D(2026, 11, 1), tipos=["monto_total"])

        with sessionmaker(bind=engine)() as db:
            filas = asignacion.filas_de(db, db.get(SellOutCampana, campana))

        assert [(x.venta_ref, x.item_id, x.unidades, x.monto) for x in filas] == [(otro, 950, 1, Decimal("100.00"))]


class TestPendientesBase:
    def test_the_sales_of_an_excluded_product_are_not_pending(self, engine: Engine) -> None:
        # Owner: an excluded product's sales never get this campaign, so they are not waiting for their base either.
        campana = w.campana(engine, [w.grupo(engine, [ROUTERS])], tipo="porcentaje", monto_unit=None, porcentaje="10")
        for item_id, dia in ((2964, D(2026, 11, 2)), (2964, D(2026, 11, 3)), (950, D(2026, 11, 3))):
            ref = w.venta(engine, "ml", item_id, 1, dia)
            w.execute(engine, "UPDATE ml_sale_lines SET gross = 0, mcosto = 0 WHERE item_row_id = :r", r=ref)
        _override(engine, 2964, D(2026, 11, 3), campanas=[campana])

        with sessionmaker(bind=engine)() as db:
            result = recalcular(db, [campana])
            r = resumen.resumenes(db, [db.get(SellOutCampana, campana)])

        # 2964 on 11/02 (before its override) and 950 wait; 2964 on 11/03 is excluded. Allocator and summary agree.
        assert (result.pendientes_base, r[campana]["pendientes_base"]) == ({campana: 2}, 2)


class TestSameFilterAsCostoSi:
    """The allocator honours exactly the overrides the costo SI engine honours (`fuentes.overrides_de`): from the
    product's start through today and in its cost currency; any other one does not exist."""

    def _campana(self, engine: Engine) -> int:
        return w.campana(engine, [w.grupo(engine, [ROUTERS])])

    def test_an_override_in_another_currency_excludes_nothing(self, engine: Engine) -> None:
        campana = self._campana(engine)
        w.execute(engine, "UPDATE productos_erp SET moneda_costo = 'USD' WHERE item_id = 2964")
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 2))
        _override(engine, 2964, D(2026, 11, 1), tipos=["por_unidad"], moneda="ARS")

        _recalcular(engine, campana)

        assert [f[1] for f in _filas(engine, campana)] == [2964]

    def test_an_override_dated_before_the_live_start_excludes_nothing_whatever_the_stored_start(
        self, engine: Engine
    ) -> None:
        # Live start (no sell in reaches it): 2026-11-01, as the engine reads it; the stored step 0 is stale (10-01).
        campana = self._campana(engine)
        w.execute(
            engine,
            "INSERT INTO costo_si_pasos (item_id, orden, tipo, fecha, cantidad, costo_neto_usd, stock_antes, stock_base, stock_despues) "
            "VALUES (2964, 0, 'inicio', '2026-10-01', 0, 50, 0, 0, 0)",
        )
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 12))
        _override(engine, 2964, D(2026, 10, 25), tipos=["por_unidad"])

        _recalcular(engine, campana)

        assert [f[1] for f in _filas(engine, campana)] == [2964]

    def test_one_from_the_live_start_on_in_its_currency_still_excludes(self, engine: Engine) -> None:
        # Live start 2026-11-01; the stored step 0 is stale (11-10) and must not hide the override.
        campana = self._campana(engine)
        w.execute(engine, "UPDATE productos_erp SET moneda_costo = 'USD' WHERE item_id = 2964")
        w.execute(
            engine,
            "INSERT INTO costo_si_pasos (item_id, orden, tipo, fecha, cantidad, costo_neto_usd, stock_antes, stock_base, stock_despues) "
            "VALUES (2964, 0, 'inicio', '2026-11-10', 0, 50, 0, 0, 0)",
        )
        w.venta(engine, "ml", 2964, 1, D(2026, 11, 12))
        _override(engine, 2964, D(2026, 11, 1), tipos=["por_unidad"], moneda="USD")

        _recalcular(engine, campana)

        assert _filas(engine, campana) == []
