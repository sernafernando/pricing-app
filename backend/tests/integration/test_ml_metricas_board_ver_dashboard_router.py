"""vpf-pdf-metricas L26 (A), option (a): the old ML dashboard (/dashboard-metricas-ml) now redirects to the board's ML
view, so its permission `ventas_ml.ver_dashboard` opens canal=ml like `ml_metricas.ver` -- nobody who could read ML
metrics loses them. canal=fuera and canal=todo still need `ventas_fuera.ver_metricas_pdf`.

The profit view mirrors what the old dashboard showed: its "ganancia" needed `ventas_ml.ver_ganancia` on top of
`ventas_ml.ver_dashboard`, so on canal=ml that pair opens the BASE margin (`can_see_margin`, the rows' and KPIs' Total
Gauss and markup) -- never with `ventas_ml.ver_ganancia` alone. Everything the old dashboard never had stays on
`ml_metricas.ver_ganancia`: Costos TP, restar publicidad, margin sorts, the margen_cayendo alert, the sell out and costo
SI figures and the export's margin columns (the old dashboard's Excel export was a separate operations endpoint).

SQLite, on the seeded ML board of `test_ml_metricas_board_router` (clock frozen at 2026-09-30)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from tests.integration.test_ml_metricas_board_canal_router import ENDPOINTS, FUERA
from tests.integration.test_ml_metricas_board_router import (  # noqa: F401 -- fixtures
    URL,
    _day,
    _frozen_clock,
    _grant,
    _producto,
    _pub,
    bg_sessions,
)

VER_DASHBOARD = "ventas_ml.ver_dashboard"
GANANCIA_DASHBOARD = "ventas_ml.ver_ganancia"


@pytest.fixture()
def ml_rows(db):
    """The seeded ML board's products and sales, with no permission granted."""
    _producto(db, 11, "Impresora Epson L3250", "Epson")
    _producto(db, 12, "Notebook Lenovo V15", "Lenovo", subcategoria_id=2)
    db.flush()
    _pub(db, 1, "MLA1", 11, 57997, full=True)
    _pub(db, 3, "MLA3", 12, 2645)
    _day(db, 11, "MLA1", date(2026, 9, 30), 2, "200", "30", "100")
    _day(db, 11, "MLA1", date(2026, 9, 20), 3, "300", "60", "200")
    _day(db, 12, "MLA3", date(2026, 7, 10), 5, "500", "50", "400")
    db.flush()


def _board(client, headers, **params):
    resp = client.get(URL, params={"solo_con_ventas": "true", **params}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.usefixtures("ml_rows")
class TestVerDashboardOpensCanalMl:
    @pytest.mark.parametrize("canal", [None, "ml"])
    def test_ver_dashboard_alone_reads_the_ml_board(self, client, admin_auth_headers, rol_admin, db, canal):
        _grant(db, rol_admin, VER_DASHBOARD)
        db.commit()

        body = _board(client, admin_auth_headers, **({"canal": canal} if canal else {}))

        assert {row["key"] for row in body["rows"]} == {"11"}
        assert body["rows"][0]["gross"] == 500

    @pytest.mark.parametrize("name", sorted(ENDPOINTS))
    def test_every_board_endpoint_answers_canal_ml(self, client, admin_auth_headers, rol_admin, db, name):
        _grant(db, rol_admin, VER_DASHBOARD)
        db.commit()
        path, params = ENDPOINTS[name]
        # The default ML board sorts by markup in ENDPOINTS: a margin sort, 403 without the profit view (as before).
        params = {k: v for k, v in params.items() if k != "sort"}

        resp = client.get(path, params={**params, "canal": "ml"}, headers=admin_auth_headers)

        assert resp.status_code == 200, resp.text

    @pytest.mark.parametrize("canal", ["fuera", "todo"])
    def test_ver_dashboard_does_not_open_fuera_nor_todo(self, client, admin_auth_headers, rol_admin, db, canal):
        _grant(db, rol_admin, VER_DASHBOARD)
        db.commit()

        resp = client.get(URL, params={"canal": canal}, headers=admin_auth_headers)

        assert resp.status_code == 403
        assert FUERA in resp.text

    def test_without_any_ml_permission_is_still_403(self, client, admin_auth_headers, rol_admin, db):
        _grant(db, rol_admin, GANANCIA_DASHBOARD)
        db.commit()

        resp = client.get(URL, headers=admin_auth_headers)

        assert resp.status_code == 403
        assert "ml_metricas.ver" in resp.text


@pytest.mark.usefixtures("ml_rows")
class TestProfitViewMirrorsTheOldDashboard:
    def test_ver_dashboard_without_its_ganancia_hides_the_margin(self, client, admin_auth_headers, rol_admin, db):
        _grant(db, rol_admin, VER_DASHBOARD)
        db.commit()

        body = _board(client, admin_auth_headers)

        assert body["can_see_margin"] is False
        assert body["rows"][0]["total_gauss"] is None
        assert body["rows"][0]["markup_pct"] is None
        assert body["kpis"]["total_gauss"]["value"] is None
        assert client.get(URL, params={"sort": "markup"}, headers=admin_auth_headers).status_code == 403

    def test_ver_dashboard_with_its_ganancia_shows_the_margin(self, client, admin_auth_headers, rol_admin, db):
        _grant(db, rol_admin, VER_DASHBOARD, GANANCIA_DASHBOARD)
        db.commit()

        body = _board(client, admin_auth_headers)

        assert body["can_see_margin"] is True
        assert body["rows"][0]["total_gauss"] is not None
        assert body["rows"][0]["markup_pct"] is not None
        assert body["kpis"]["total_gauss"]["value"] is not None
        assert body["kpis"]["markup"]["value"] is not None

    @pytest.mark.parametrize("params", [{"costos_tp": "true"}, {"restar_publicidad": "true"}])
    def test_the_old_pair_does_not_open_tp_costs_nor_ads(self, client, admin_auth_headers, rol_admin, db, params):
        """The old dashboard never showed TP costs or ads: those stay on ml_metricas.ver_ganancia."""
        _grant(db, rol_admin, VER_DASHBOARD, GANANCIA_DASHBOARD)
        db.commit()
        resp = client.get(URL, params={"solo_con_ventas": "true", **params}, headers=admin_auth_headers)
        assert resp.status_code == 403
        assert "ml_metricas.ver_ganancia" in resp.text

    def test_todo_margin_needs_both_channels_profit(self, client, admin_auth_headers, rol_admin, db):
        _grant(db, rol_admin, VER_DASHBOARD, GANANCIA_DASHBOARD, FUERA, "ventas_fuera.ver_todos_vendedores")
        db.commit()
        body = _board(client, admin_auth_headers, canal="todo")
        assert body["can_see_margin"] is False

    @pytest.mark.parametrize("params", [{"sort": "markup"}, {"sort": "total_gauss"}, {"alerts": "margen_cayendo"}])
    def test_the_old_pair_does_not_open_margin_sorts_nor_the_falling_markup_alert(
        self, client, admin_auth_headers, rol_admin, db, params
    ):
        _grant(db, rol_admin, VER_DASHBOARD, GANANCIA_DASHBOARD)
        db.commit()

        resp = client.get(URL, params=params, headers=admin_auth_headers)

        assert resp.status_code == 403
        assert "ml_metricas.ver_ganancia" in resp.text

    def test_the_old_pair_gets_no_extra_profit_figures(self, client, admin_auth_headers, rol_admin, db):
        """Only Total Gauss and markup: no sell out, no costo SI, no falling-markup alert or chip count."""
        _grant(db, rol_admin, VER_DASHBOARD, GANANCIA_DASHBOARD)
        db.commit()

        body = _board(client, admin_auth_headers)

        row = body["rows"][0]
        assert row["sell_in_out"] is None
        assert row["costo_si"] is None
        assert "margen_cayendo" not in row["alerts"]
        assert body["kpis"]["sell_in_out"] is None
        assert body["facets"]["alerts"]["margen_cayendo"] is None

    def test_the_old_pair_exports_no_margin_columns(self, client, admin_auth_headers, rol_admin, db):
        _grant(db, rol_admin, VER_DASHBOARD, GANANCIA_DASHBOARD)
        db.commit()

        resp = client.get(f"{URL}/export", headers=admin_auth_headers)

        assert resp.status_code == 200
        header = resp.content.decode("utf-8-sig").splitlines()[0]
        assert "Total Gauss" not in header
        assert "Markup" not in header

    def test_the_old_ganancia_without_ver_dashboard_widens_nothing(self, client, admin_auth_headers, rol_admin, db):
        _grant(db, rol_admin, "ml_metricas.ver", GANANCIA_DASHBOARD)
        db.commit()

        body = _board(client, admin_auth_headers)

        assert body["can_see_margin"] is False
        assert body["rows"][0]["total_gauss"] is None


SUB_ENDPOINTS = {name: ENDPOINTS[name] for name in ("publications", "group_nodes")}
EXTRA_PROFIT_FIELDS = ("ads", "total_tp", "tp_incompletos", "sell_in_out", "costo_si")


def _sub_rows(client, headers, name):
    path, params = SUB_ENDPOINTS[name]
    if name == "group_nodes":
        # The brand node as the grouped board names it (its key), so the node opens into its products.
        groups = client.get(
            URL, params={"group_by": "group", "dimension": "marca", "solo_con_ventas": "true"}, headers=headers
        )
        assert groups.status_code == 200, groups.text
        params = {**params, "path": json.dumps([groups.json()["rows"][0]["key"]])}
    resp = client.get(path, params={**params, "solo_con_ventas": "true"}, headers=headers)
    assert resp.status_code == 200, resp.text
    rows = resp.json()["rows"]
    assert rows, name
    return rows


@pytest.mark.usefixtures("ml_rows")
class TestSubEndpointsMirrorTheOldDashboard:
    """The product's publications and the "Agrupado" nodes carry the same base margin as the board's rows."""

    @pytest.mark.parametrize("name", sorted(SUB_ENDPOINTS))
    def test_the_old_pair_gets_only_total_gauss_and_markup(self, client, admin_auth_headers, rol_admin, db, name):
        _grant(db, rol_admin, VER_DASHBOARD, GANANCIA_DASHBOARD)
        db.commit()

        rows = _sub_rows(client, admin_auth_headers, name)

        sold = [row for row in rows if row["units"]]
        assert sold, name
        for row in sold:
            assert row["total_gauss"] is not None
            assert row["markup_pct"] is not None
        for row in rows:
            for field in EXTRA_PROFIT_FIELDS:
                assert row.get(field) is None, (name, field)

    @pytest.mark.parametrize("name", sorted(SUB_ENDPOINTS))
    def test_ver_dashboard_alone_gets_no_margin(self, client, admin_auth_headers, rol_admin, db, name):
        _grant(db, rol_admin, VER_DASHBOARD)
        db.commit()

        rows = _sub_rows(client, admin_auth_headers, name)

        for row in rows:
            for field in ("total_gauss", "markup_pct", "series_markup_90d", *EXTRA_PROFIT_FIELDS):
                assert row.get(field) is None, (name, field)
