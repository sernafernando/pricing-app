"""`GET /ml-publications/view/items` by period: the same `date_from` / `date_to` as the Auditoría de stock and the
Métricas board (the audit's product rows open their publications here, both must show the same period). The sales of
each publication follow it like the audit rows (money and markups over the period, `unidades_7d` / `unidades_30d`
windows ending on `date_to`, `unidades_periodo` its own units); the ageing and the last sale stay as of today.
Without the params the list answers what it always did. Invented data; the Board rows are hand-made."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest

from app.services.ml_daily_metrics import board
from app.services.ml_publications.view import row_metrics
from tests.costo_si_lista import costo_si_lista  # noqa: F401
from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import auditor, board_row, started  # noqa: F401
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401

pytestmark = [pytest.mark.usefixtures("costo_si_lista"), pytest.mark.postgres]

URL = "/api/ml-publications/view/items"
PAST = {"date_from": "2026-11-01", "date_to": "2026-11-10"}
LAST_SALE = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)


def row(units: int, gross: float, tg: float, costo: float, *, d7: int, d30: int, last=None, ageing=None):
    r = board_row("MLA10", d7=d7, d30=d30, gross=gross, tg=tg, costo=costo, last_sale_at=last)
    r.units, r.ageing_days = units, ageing
    return r


@pytest.fixture()
def reads(monkeypatch, db, rol_admin) -> list[Any]:
    """MLA10's Board row of the period asked, or of the fixed window up to today (`periodo` None)."""
    grant(db, rol_admin, "ml_ops.ver", "ml_metricas.ver", "ml_metricas.ver_ganancia")
    seen: list[Any] = []

    def metrics(db, mlas, sell_in_out=False, *, periodo=None):
        seen.append(periodo)
        found = (
            row(6, 6000.0, 600.0, 3000.0, d7=2, d30=6, last=LAST_SALE, ageing=6)
            if periodo is None
            else row(4, 4000.0, 400.0, 2000.0, d7=1, d30=5, last=None, ageing=None)
        )
        return {"MLA10": found} if "MLA10" in mlas else {}

    monkeypatch.setattr(row_metrics, "metrics_by_mla", metrics)
    monkeypatch.setattr(row_metrics, "fulfillment_by_mla", lambda db, mlas, *, periodo=None: {})
    return seen


def item(client, headers, **params) -> dict:
    response = client.get(URL, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return next(i for i in response.json()["items"] if i["item_id"] == "MLA10")


def test_the_sales_follow_the_period(client, auditor, reads) -> None:
    got = item(client, auditor, **PAST)
    metrics = got["metrics"]
    assert (metrics["units_7d"], metrics["units_30d"], metrics["unidades_periodo"]) == (1, 5, 4)
    assert (metrics["gross_30d"], metrics["total_gauss_30d"], metrics["markup_30d"]) == (4000.0, 400.0, 20.0)
    assert got["sales_30d"]["gross"] == 4000.0


def test_the_ageing_and_the_last_sale_stay_as_of_today(client, auditor, reads) -> None:
    metrics = item(client, auditor, **PAST)["metrics"]
    assert metrics["last_sale_at"] is not None and metrics["ageing_days"] == 6
    assert sorted(reads, key=lambda p: p is not None) == [None, (date(2026, 11, 1), date(2026, 11, 10))]


def test_without_a_period_the_list_is_the_one_it_always_was(client, auditor, reads) -> None:
    metrics = item(client, auditor)["metrics"]
    assert reads == [None]
    assert (metrics["units_7d"], metrics["units_30d"], metrics["gross_30d"]) == (2, 6, 6000.0)
    assert metrics["unidades_periodo"] == 6


def test_a_period_ending_today_is_one_read(client, auditor, reads) -> None:
    today = board.today_business()
    week = (today - timedelta(days=6), today)
    item(client, auditor, date_from=week[0].isoformat(), date_to=week[1].isoformat())
    assert reads == [week]


def test_a_bad_period_is_the_boards_422(client, auditor, reads) -> None:
    response = client.get(URL, headers=auditor, params={"date_from": "2026-11-10", "date_to": "2026-11-01"})
    assert response.status_code == 422
    assert "date_from es posterior a date_to" in response.text
    assert reads == []
