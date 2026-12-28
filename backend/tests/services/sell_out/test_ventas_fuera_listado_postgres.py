"""The sell out of each line in the Operaciones por fuera list (owner, verbatim: "Las métricas de ventas por fuera no
tienen el sell out, y las operaciones por fuera tampoco lo tienen, en ambos lados tienen que aparecer...").

Each line shows what the allocator credited to it (`sell_out_consumos`, canal 'fuera', `venta_ref` = the line id),
read with the Ventas ML reader (`sell_in_out_ventas.montos_por_venta`: ARS, the USD part of USD campaigns, estimated
while an `al_cobro` rate is not set) and the figures WITH it as Métricas computes them (`costo_si.so`: Total c/ SO =
Total Gauss + sell out, markup c/ SO). A line a percentage campaign skips while its base (cost) is unknown says
"pendiente", never 0. Profit figures need `ventas_fuera.ver_ganancia`. Invented data only (the repo is public).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.models.venta_fuera_pdf import VentaFueraLineaOverride
from app.services.sell_out.asignacion import recalcular
from app.services.ventas_fuera_pdf import listado
from tests.services.sell_out import _world as w

pytestmark = pytest.mark.postgres

D = date
TP = {"marca": "TP-LINK"}
FILTROS = listado.Filtros(desde=D(2026, 11, 1), hasta=D(2026, 11, 30))


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("sell_out_vpf_listado") as engine:
        # The list reads the manual fixes and names their user: not part of the sell out world.
        w.execute(engine, "ALTER TABLE usuarios ADD COLUMN nombre VARCHAR(100)")
        w.execute(engine, "DROP TABLE IF EXISTS ventas_fuera_linea_overrides")  # the helper's small copy
        VentaFueraLineaOverride.__table__.create(engine)
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)


def _lineas(engine: Engine, ver_ganancia: bool = True) -> dict:
    with sessionmaker(bind=engine)() as db:
        resultado = listado.listar(db, FILTROS, ver_ganancia)
    return {ln["id"]: ln for op in resultado.operaciones for ln in op["lineas"]}, resultado


def _recalcular(engine: Engine, *ids: int) -> None:
    with sessionmaker(bind=engine)() as db:
        recalcular(db, ids)
        db.commit()


def test_a_line_shows_its_sell_out_and_the_figures_c_so(engine: Engine) -> None:
    campana = w.campana(engine, [w.grupo(engine, [TP])])  # ARS 10 per unit
    ref = w.venta(engine, "fuera", 2964, 2, D(2026, 11, 2), precio=Decimal("3000"), precio_costo=Decimal("2000"))
    _recalcular(engine, campana)

    lineas, resultado = _lineas(engine)

    ln = lineas[ref]
    # Costo D 2000 x 1.065 = 2130; Total Gauss 3000 - 2130 = 870; c/ SO 870 + 20 = 890; markup c/ SO 890 / 2130.
    assert (ln["sell_out_ars"], ln["sell_out_usd"], ln["sell_out_estimado"], ln["sell_out_pendiente"]) == (
        20.0,
        None,
        False,
        False,
    )
    assert (ln["total_gauss_sell"], ln["markup_sell"]) == (890.0, 41.78)
    (op,) = resultado.operaciones
    assert (op["sell_out_ars"], op["total_gauss_sell"], op["markup_sell"]) == (20.0, 890.0, 41.78)
    assert (resultado.totales["sell_out_ars"], resultado.totales["total_gauss_sell"]) == (20.0, 890.0)


def test_a_usd_campaign_shows_its_usd_amount_next_to_the_ars(engine: Engine) -> None:
    campana = w.campana(
        engine, [w.grupo(engine, [TP])], moneda="USD", monto_unit="1.50", tc_modo="fijo", tipo_cambio="1000"
    )
    ref = w.venta(engine, "fuera", 2964, 2, D(2026, 11, 2))
    _recalcular(engine, campana)

    ln = _lineas(engine)[0][ref]

    assert (ln["sell_out_usd"], ln["sell_out_ars"]) == (3.0, 3000.0)


def test_a_line_waiting_for_its_cost_says_pendiente_never_0(engine: Engine) -> None:
    campana = w.campana(
        engine, [w.grupo(engine, [TP])], tipo="porcentaje", monto_unit=None, porcentaje="3", base_porcentaje="costo"
    )
    sin_costo = w.venta(engine, "fuera", 2964, 1, D(2026, 11, 2), precio_costo=Decimal("0"))
    _recalcular(engine, campana)

    lineas, resultado = _lineas(engine)

    ln = lineas[sin_costo]
    assert (ln["sell_out_ars"], ln["sell_out_pendiente"], ln["total_gauss_sell"]) == (None, True, None)
    assert resultado.operaciones[0]["sell_out_pendientes"] == 1
    assert resultado.totales["sell_out_pendientes"] == 1


def test_a_line_without_sell_out_leaves_it_empty(engine: Engine) -> None:
    ref = w.venta(engine, "fuera", 950, 1, D(2026, 11, 2))  # MERCUSYS: no campaign

    ln = _lineas(engine)[0][ref]

    assert (ln["sell_out_ars"], ln["sell_out_pendiente"], ln["total_gauss_sell"], ln["markup_sell"]) == (
        None,
        False,
        None,
        None,
    )


def test_without_ver_ganancia_the_sell_out_is_hidden(engine: Engine) -> None:
    campana = w.campana(engine, [w.grupo(engine, [TP])])
    ref = w.venta(engine, "fuera", 2964, 2, D(2026, 11, 2))
    _recalcular(engine, campana)

    lineas, resultado = _lineas(engine, ver_ganancia=False)

    assert (lineas[ref]["sell_out_ars"], lineas[ref]["total_gauss_sell"]) == (None, None)
    assert resultado.totales["sell_out_ars"] is None
