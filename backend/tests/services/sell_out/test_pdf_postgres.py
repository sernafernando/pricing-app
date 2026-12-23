"""Sell out on ventas por fuera from the PDF reports (VPF T4, S15/S18/L14).

A campaign credits the PDF lines under canal `fuera` (`venta_ref` = line id, orchestrator L20), never the GBP sync
rows; a percentage on cost takes Costo D = 'Precio Costo' x 1.065 (owner, L14).
Invented data only (the repo is public).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterator, List

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from sqlalchemy import text

from app.services.sell_out import queue as sell_out_queue
from app.services.sell_out.asignacion import recalcular
from tests.services.sell_in import _world as wi
from tests.services.sell_out import _world as w

pytestmark = pytest.mark.postgres

D = date
TP = {"marca": "TP-LINK"}


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("sell_out_pdf") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)


def _recalcular(engine: Engine, *ids: int) -> None:
    with sessionmaker(bind=engine)() as db:
        recalcular(db, ids)
        db.commit()


def _filas(engine: Engine, campana_id: int) -> List[tuple]:
    return [(r[1], r[2], r[5], r[6]) for r in w.consumos(engine, campana_id)]


class TestCredito:
    def test_a_pdf_line_is_credited_under_canal_fuera(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [TP])])
        pdf = w.venta(engine, "fuera", 2964, 2, D(2026, 11, 2))

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [("fuera", pdf, 2, Decimal("20.00"))]

    def test_a_gbp_synced_sale_is_not_credited(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [TP])])
        w.venta(engine, "gbp", 2964, 2, D(2026, 11, 2))

        _recalcular(engine, campana)

        assert _filas(engine, campana) == []

    def test_a_credit_note_line_nets_its_sale(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [TP])])
        pdf = w.venta(engine, "fuera", 2964, 3, D(2026, 11, 2), cliente=101)
        w.venta(engine, "fuera", 2964, 1, D(2026, 11, 5), signo=-1, cliente=101)

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [("fuera", pdf, 2, Decimal("20.00"))]

    def test_percentage_on_cost_takes_costo_d(self, engine: Engine) -> None:
        """10% of Costo D: 'Precio Costo' 1000.00 for 2 units x 1.065 = 1065.00 -> 106.50."""
        grupo = w.grupo(engine, [TP])
        campana = w.campana(
            engine, [grupo], tipo="porcentaje", monto_unit=None, porcentaje="10", base_porcentaje="costo"
        )
        pdf = w.venta(engine, "fuera", 2964, 2, D(2026, 11, 2), precio_costo=Decimal("1000.00"))

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [("fuera", pdf, 2, Decimal("106.50"))]

    def test_percentage_on_net_price_takes_the_line_price(self, engine: Engine) -> None:
        grupo = w.grupo(engine, [TP])
        campana = w.campana(
            engine, [grupo], tipo="porcentaje", monto_unit=None, porcentaje="10", base_porcentaje="precio_neto"
        )
        pdf = w.venta(engine, "fuera", 2964, 2, D(2026, 11, 2), precio=Decimal("2000.00"))

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [("fuera", pdf, 2, Decimal("200.00"))]


def _otra_linea(engine: Engine, ref: int, item_id: int, cantidad: int, precio: Decimal = Decimal("0")) -> int:
    """One more line on the document of PDF line `ref` (signed like it), as GBP prints a combo with its breakdown."""
    with engine.begin() as conn:
        operacion, signo = conn.execute(
            text("SELECT operacion_id, sign(cantidad) FROM ventas_fuera_operacion_lineas WHERE id = :r"), {"r": ref}
        ).one()
        nuevo = ref + 500_000  # clear of the world's own line ids (`venta`)
        conn.execute(
            text(
                "INSERT INTO ventas_fuera_operacion_lineas (id, operacion_id, renglon, codigo, articulo, cantidad, "
                "moneda, precio, precio_costo, precio_costo_pp, item_id) "
                "VALUES (:id, :o, 2, :cod, 'Articulo demo', :q, 'ARS', :p, 0, 0, :i)"
            ),
            {
                "id": nuevo,
                "o": operacion,
                "cod": f"C{item_id}",
                "q": cantidad * signo,
                "p": precio * signo,
                "i": item_id,
            },
        )
    return nuevo


class TestDevolucionSinObjetivo:
    """Diagnosis 4a (NB 4766, Nc B 2484): a fuera credit note whose customer has more than one earlier invoice of the
    product has no target; it frees units only from that customer's earlier fuera sales, never an ML sale."""

    def test_it_never_frees_an_ml_sale_when_its_customer_holds_nothing(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [TP])], tope_unidades=1)
        ml = w.venta(engine, "ml", 2964, 1, D(2026, 11, 2))
        w.venta(engine, "fuera", 2964, 1, D(2026, 11, 3), cliente=101)
        w.venta(engine, "fuera", 2964, 1, D(2026, 11, 3), cliente=101)
        w.venta(engine, "fuera", 2964, 1, D(2026, 11, 4), signo=-1, cliente=101)

        _recalcular(engine, campana)

        assert _filas(engine, campana) == [("ml", ml, 1, Decimal("10.00"))]

    def test_it_frees_its_own_customers_latest_fuera_sale(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [TP])])
        primera = w.venta(engine, "fuera", 2964, 1, D(2026, 11, 2), cliente=101)
        w.venta(engine, "fuera", 2964, 1, D(2026, 11, 3), cliente=101)
        ml = w.venta(engine, "ml", 2964, 1, D(2026, 11, 4))
        otro = w.venta(engine, "fuera", 2964, 1, D(2026, 11, 4), cliente=202)
        w.venta(engine, "fuera", 2964, 1, D(2026, 11, 5), signo=-1, cliente=101)

        _recalcular(engine, campana)

        assert sorted(_filas(engine, campana)) == sorted(
            [
                ("fuera", primera, 1, Decimal("10.00")),
                ("ml", ml, 1, Decimal("10.00")),
                ("fuera", otro, 1, Decimal("10.00")),
            ]
        )


class TestComboDesglosado:
    """Diagnosis 4b: GBP prints a combo at $0 with its components on the same document; like costing (owner L19,
    `costo_erp.combos_desglosados`) the combo line counts no units, its components do."""

    def test_a_combo_line_broken_down_on_its_document_counts_no_units(self, engine: Engine) -> None:
        wi.combo(engine, 2270, {2964: 1})
        try:
            campana = w.campana(engine, [w.grupo(engine, [{"item_id": 2964}])])
            combo = w.venta(engine, "fuera", 2270, 1, D(2026, 11, 2), precio=Decimal("0"))
            componente = _otra_linea(engine, combo, 2964, 1, Decimal("54298.64"))

            _recalcular(engine, campana)

            assert _filas(engine, campana) == [("fuera", componente, 1, Decimal("10.00"))]
        finally:
            w.execute(engine, "DELETE FROM combo_componentes WHERE combo_item_id = 2270")

    def test_a_credit_note_with_the_same_breakdown_nets_it(self, engine: Engine) -> None:
        wi.combo(engine, 2270, {2964: 1})
        try:
            campana = w.campana(engine, [w.grupo(engine, [{"item_id": 2964}])])
            for dia in (2, 3):
                combo = w.venta(engine, "fuera", 2270, 1, D(2026, 11, dia), precio=Decimal("0"), cliente=101)
                _otra_linea(engine, combo, 2964, 1, Decimal("54298.64"))
            nc = w.venta(engine, "fuera", 2270, 1, D(2026, 11, 4), signo=-1, precio=Decimal("0"), cliente=101)
            _otra_linea(engine, nc, 2964, 1, Decimal("54298.64"))

            _recalcular(engine, campana)

            assert [(canal, u) for canal, _, u, _ in _filas(engine, campana)] == [("fuera", 1)]
        finally:
            w.execute(engine, "DELETE FROM combo_componentes WHERE combo_item_id = 2270")

    def test_a_priced_combo_beside_its_components_still_counts(self, engine: Engine) -> None:
        """Only the $0 combo line of a breakdown counts no units (#2512, `ventas.combo_desglosado`): a PRICED combo
        line is a sale even with all its components on the same document, so it keeps its sell out units."""
        wi.combo(engine, 2270, {2964: 1})
        try:
            campana = w.campana(engine, [w.grupo(engine, [{"item_id": 2964}])])
            combo = w.venta(engine, "fuera", 2270, 1, D(2026, 11, 2), precio=Decimal("60000"))
            componente = _otra_linea(engine, combo, 2964, 1, Decimal("54298.64"))

            _recalcular(engine, campana)

            assert sorted(_filas(engine, campana)) == sorted(
                [("fuera", combo, 1, Decimal("10.00")), ("fuera", componente, 1, Decimal("10.00"))]
            )
        finally:
            w.execute(engine, "DELETE FROM combo_componentes WHERE combo_item_id = 2270")

    def test_a_combo_sold_alone_still_counts_its_components(self, engine: Engine) -> None:
        wi.combo(engine, 2270, {2964: 1})
        try:
            campana = w.campana(engine, [w.grupo(engine, [{"item_id": 2964}])])
            combo = w.venta(engine, "fuera", 2270, 1, D(2026, 11, 2))

            _recalcular(engine, campana)

            assert _filas(engine, campana) == [("fuera", combo, 1, Decimal("10.00"))]
        finally:
            w.execute(engine, "DELETE FROM combo_componentes WHERE combo_item_id = 2270")


class TestCola:
    def test_a_pdf_line_queues_the_campaigns_that_reach_it(self, engine: Engine) -> None:
        campana = w.campana(engine, [w.grupo(engine, [TP])])
        w.campana(engine, [w.grupo(engine, [{"marca": "MERCUSYS"}])])  # does not reach it
        pdf = w.venta(engine, "fuera", 2964, 1, D(2026, 11, 2))

        with sessionmaker(bind=engine)() as db:
            assert sell_out_queue.campanas_de_ventas(db, [("fuera", pdf)]) == {campana}
