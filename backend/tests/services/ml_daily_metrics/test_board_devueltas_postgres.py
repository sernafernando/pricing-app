"""Métricas subtracts what a sale given back through a claim lost, and never counts it as a sale
(claims-in-total-gauss S6; owner, 2026-12-30: "2 y Sí"). Same numbers from the live and the persisted lines."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import insert, select, text

from app.core.config import settings
from app.models.ml_order_metrics import MlOrderMetrics
from app.models.ml_sale_line import MlSaleLine
from app.services.ml_daily_metrics import board
from app.services.ml_daily_metrics.sales import last_sales, persisted_last_sales, sale_lines
from app.services.order_metrics.sale_lines_store import STORED_COLUMNS
from tests.services.ml_daily_metrics.test_board_postgres import MLA, NOW, OTHER, TODAY, _group, _order

pytestmark = pytest.mark.postgres

VENTA, DEVUELTA, UNICA, CANCELADA = 2000012345678921, 2000012345678922, 2000012345678923, 2000012345678924
PERIOD = {"date_from": TODAY - timedelta(days=29), "date_to": TODAY}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "ML_USER_ID", 999)
    monkeypatch.setattr(board, "now_utc", lambda: NOW)


def _devolver(db, order_id: int, perdida: str) -> None:
    db.query(MlOrderMetrics).filter_by(order_id=order_id).update(
        {"devuelta": True, "total_gauss": Decimal(perdida), "costo_mercaderia": None}
    )


@pytest.fixture(params=["live", "persisted"])
def ventas(request, board_pg, monkeypatch):
    """Product 777: a sale of 2 (Total Gauss 10) and, later, one of 5 given back that lost 40. Product 778: only one
    given back, that lost 7. And a cancellation never delivered, which counts nothing."""
    db = board_pg
    db.execute(
        text(
            "INSERT INTO productos_erp (item_id, codigo, descripcion, marca, categoria, subcategoria_id, stock) "
            "VALUES (777, 'P777', 'Router', 'TP-Link', 'Redes', 1, 1), (778, 'P778', 'Mouse', 'Logi', 'Perif', 2, 1)"
        )
    )
    _order(db, VENTA, [(777, MLA, 2, 10)])
    _order(db, DEVUELTA, [(777, MLA, 5, 10)], status="cancelled")
    _devolver(db, DEVUELTA, "-40")
    _order(db, UNICA, [(778, OTHER, 1, 50)], status="cancelled")
    _devolver(db, UNICA, "-7")
    _order(db, CANCELADA, [(777, MLA, 1, 10)], status="cancelled", tg="-3")
    for i, order_id in enumerate((VENTA, DEVUELTA, UNICA, CANCELADA)):
        _group(db, f"o:{order_id}", [order_id], NOW - timedelta(days=5 - i))
    db.flush()
    if request.param == "persisted":
        lines = sale_lines(sqlite=False, queue=False, keyed=True, tp=True)
        db.execute(
            insert(MlSaleLine.__table__).from_select(
                list(STORED_COLUMNS), select(*(lines.c[n] for n in STORED_COLUMNS))
            )
        )
        monkeypatch.setattr(settings, "METRICAS_SALE_LINES_ENABLED", True)
        db.flush()
    return db


def _kpis(db, **filters):
    with board.Board(db, board.BoardFilter(**PERIOD, **filters), scope_pairs=None) as b:
        return b.kpis()


@pytest.mark.parametrize("solo_con_ventas", [False, True])
def test_the_loss_lowers_total_gauss_and_nothing_else(ventas, solo_con_ventas) -> None:
    k = _kpis(ventas, solo_con_ventas=solo_con_ventas)

    assert k.tg == sum(k.series_tg) == Decimal("-37")  # 10 - 40 - 7
    assert k.units == 2
    assert k.gross == Decimal("200")
    assert k.operations == 1


def test_the_average_markup_does_not_move(ventas) -> None:
    k = _kpis(ventas)
    assert (k.mtg, k.costo) == (Decimal("10"), Decimal("50"))  # the sale's own


def test_a_returned_sale_is_not_the_last_sale(ventas) -> None:
    """Its pair is known, so its loss has a row, but with no date: it never sold."""
    if settings.METRICAS_SALE_LINES_ENABLED:
        consulta = persisted_last_sales()
    else:
        consulta = last_sales(sqlite=False, losses=True)
    ultimas = {(r.product, r.mla): r.last_at for r in ventas.execute(consulta)}
    assert ultimas == {(777, MLA): NOW - timedelta(days=5), (778, OTHER): None}


def test_its_line_has_no_units_and_no_gross(ventas) -> None:
    lines = sale_lines(sqlite=False, keyed=True)
    filas = {r.order_id: r for r in ventas.execute(select(lines))}
    assert set(filas) == {VENTA, DEVUELTA, UNICA}
    d = filas[DEVUELTA]
    assert (d.qty, d.gross, d.tg, d.tg_known, d.mtg, d.mcosto) == (0, 0, Decimal("-40"), True, 0, 0)
