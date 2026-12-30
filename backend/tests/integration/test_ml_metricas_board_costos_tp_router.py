"""metricas-ml-tplink-mode P4: the `costos_tp` toggle of `GET /api/ml-metricas/board`, its sub-rows, its group
nodes and its CSV export.

- OFF (the default): no TP field anywhere (null), the response is what it was.
- ON: needs `ml_metricas.ver_ganancia` (Total TP and Markup TP are profit figures, like Total Gauss); the TP
  store group comes from the `tplink` clave (503 when none is configured: fail closed, never every store); the
  rows, the KPI strip and the CSV carry Total TP next to Total Gauss, and the incomplete TP count.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.exc import OperationalError

from app.models.combo_componente import ComboComponente
from app.models.item_cost_list import ItemCostList
from app.models.item_cost_list_history import ItemCostListHistory
from app.models.ml_ads import MlAdsItemDay
from app.models.ml_order_metrics import MlOrderMetrics
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.tipo_cambio import TipoCambio
from app.routers import ml_metricas
from app.services.ml_daily_metrics import board
from app.services.ml_daily_metrics import visibilidad as vis
from tests.integration.test_ml_metricas_board_router import (  # noqa: F401 -- fixtures
    URL,
    _frozen_clock,
    _grant,
    _producto,
    _pub,
    bg_sessions,
)
from tests.services.ml_daily_metrics.seed import Line, seed_sale

_ORDER_IDS = iter(range(2000095000000001, 2000095000100000))
ON = {"costos_tp": "true"}


def _sale(db, product, mla, units, gross, tg, costo, costo_tp=None, total_tp=None, day=date(2026, 9, 20)) -> None:
    order_id = next(_ORDER_IDS)
    accredited = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=15)
    seed_sale(db, order_id, accredited, [Line(product, mla, units, Decimal(gross) / units)], tg=tg, costo=costo)
    metrics = db.get(MlOrderMetrics, order_id)
    metrics.costo_tp = Decimal(costo_tp) if costo_tp is not None else None
    metrics.total_tp = Decimal(total_tp) if total_tp is not None else None
    metrics.tp_incompleto = costo_tp is None


@pytest.fixture()
def tp_data(db, rol_admin):
    """11 sells in Gauss 57997 (tg 30 / c 100) and in TP 2645 (tg 20 / c 100, TP cost 50, Total TP 70);
    12 sells only in TP 471846 without a TP cost (incomplete)."""
    _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
    db.add_all(
        [
            MlTiendaOficial(store_id=57997, nombre="Gauss", clave=None, orden=1, activa=True),
            MlTiendaOficial(store_id=2645, nombre="TP-Link vieja", clave="tplink", orden=2, activa=False),
            MlTiendaOficial(store_id=471846, nombre="TP-Link", clave="tplink", orden=3, activa=True),
        ]
    )
    _producto(db, 11, "Router AX55", "TP-Link")
    _producto(db, 12, "Switch", "TP-Link")
    db.flush()
    _pub(db, 1, "MLA1", 11, 57997)
    _pub(db, 2, "MLA2", 11, 2645)
    _pub(db, 3, "MLA3", 12, 471846)
    _sale(db, 11, "MLA1", 1, "200", "30", "100")
    _sale(db, 11, "MLA2", 1, "200", "20", "100", costo_tp="50", total_tp="70")
    _sale(db, 12, "MLA3", 1, "200", "40", "100")
    db.commit()


def _get(client, headers, path="", **params):
    resp = client.get(URL + path, params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _nodes(client, headers, node, **params):
    resp = client.get(URL + "/group-nodes", params={"path": node, **params}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _by_key(body):
    return {row["key"]: row for row in body["rows"]}


def test_off_carries_no_tp_field(client, admin_auth_headers, tp_data) -> None:
    body = _get(client, admin_auth_headers)

    assert body["kpis"]["total_tp"] is None
    assert all(row["total_tp"] is None and row["tp_incompletos"] is None for row in body["rows"])
    assert _by_key(body)["11"]["markup_pct"] == 25.0  # (30 + 20) / (100 + 100)


def test_on_swaps_the_tp_store_cost_and_adds_total_tp(client, admin_auth_headers, tp_data) -> None:
    body = _get(client, admin_auth_headers, **ON)

    rows = _by_key(body)
    # The TP pair counts its Total TP in the main total (owner 2026-12-11): 30 + 70; its markup is Markup TP:
    # (30 + 70) / (100 + 50).
    assert (rows["11"]["total_gauss"], rows["11"]["total_tp"], rows["11"]["tp_incompletos"]) == (100.0, 70.0, 0)
    assert rows["11"]["markup_pct"] == 66.7
    # No TP cost: no Total TP, no markup (never the Gauss cost), flagged.
    assert (rows["12"]["total_tp"], rows["12"]["tp_incompletos"], rows["12"]["markup_pct"]) == (None, 1, None)
    # 30 (Gauss) + 70 (TP); 12's TP operation has no TP cost, so it counts nothing and is flagged.
    assert body["kpis"]["total_gauss"]["value"] == 100.0
    assert body["kpis"]["total_tp"] == {"value": 70.0, "incompletos": 1}


def test_on_reaches_the_sub_rows_and_the_group_nodes(client, admin_auth_headers, tp_data) -> None:
    subs = _by_key(_get(client, admin_auth_headers, "/products/11/publications", **ON))
    assert (subs["MLA1"]["total_tp"], subs["MLA2"]["total_tp"]) == (None, 70.0)

    nodes = _get(client, admin_auth_headers, group_by="group", dimension="tienda", **ON)
    tp = _by_key(nodes)["c:tplink"]
    assert (tp["total_tp"], tp["tp_incompletos"]) == (70.0, 1)


def test_on_needs_ver_ganancia(client, admin_auth_headers, db, rol_admin) -> None:
    _grant(db, rol_admin, "ml_metricas.ver")
    db.commit()

    assert client.get(URL, params=ON, headers=admin_auth_headers).status_code == 403
    assert client.get(URL + "/export", params=ON, headers=admin_auth_headers).status_code == 403


def test_on_without_a_tplink_store_fails_closed(client, admin_auth_headers, db, rol_admin) -> None:
    _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
    db.commit()

    assert client.get(URL, params=ON, headers=admin_auth_headers).status_code == 503


def _csv(client, headers, **params):
    resp = client.get(URL + "/export", params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return list(csv.reader(io.StringIO(resp.text.lstrip("﻿")), delimiter=";"))


def test_the_csv_adds_total_tp_only_when_on(client, admin_auth_headers, tp_data) -> None:
    off = _csv(client, admin_auth_headers)
    assert "Total TP" not in off[0]

    on = _csv(client, admin_auth_headers, **ON)
    header = on[0]
    tp, incompletos = header.index("Total TP"), header.index("TP incompletas")
    assert header[tp - 1] == "Total Gauss"
    by_product = {line[0]: line for line in on[1:]}
    assert (by_product["Router AX55"][tp], by_product["Router AX55"][incompletos]) == ("70,00", "0")
    assert (by_product["Switch"][tp], by_product["Switch"][incompletos]) == ("", "1")


def test_the_filter_classifies_the_new_fields() -> None:
    assert {"costos_tp", "tp_store_ids"} <= board.NAVIGATION_FIELDS


def test_restar_publicidad_takes_the_ads_off_total_tp_too(db, tp_data) -> None:
    # Total TP = Total Gauss + cost - TP cost: with the ads off Total Gauss, they come off Total TP as well.
    db.add(MlAdsItemDay(advertiser_id=1, ad_group_id=1, item_id="MLA2", day=date(2026, 9, 21), raw={}, cost=10))
    db.commit()
    f = board.BoardFilter(
        date_from=date(2026, 9, 1),
        date_to=date(2026, 9, 30),
        restar_publicidad=True,
        costos_tp=True,
        tp_store_ids=(2645, 471846),
    )
    with board.Board(db, f, scope_pairs=None) as b:
        row = {r.key: r for r in b.page(None, with_series=False)}["11"]

    ads = row.ads_cost
    assert ads > 0
    # Main total with "Costos TP": 30 (Gauss) + 70 (TP), ads off.
    assert (row.tg, row.total_tp, row.mtg, row.costo) == (100 - ads, 70 - ads, 100 - ads, Decimal("150.00"))


def test_the_csv_combines_the_publicidad_position_and_costos_tp(client, admin_auth_headers, db, tp_data) -> None:
    # 10 of ads on the TP publication: off Total Gauss AND off Total TP, the board's figures at that position.
    db.add(MlAdsItemDay(advertiser_id=1, ad_group_id=1, item_id="MLA2", day=date(2026, 9, 21), raw={}, cost=10))
    db.commit()
    both = {**ON, "publicidad": "mla"}
    board_row = _by_key(_get(client, admin_auth_headers, **both))["11"]

    lines = _csv(client, admin_auth_headers, **both)

    header = lines[0]
    gauss = header.index("Total Gauss")
    assert header[gauss : gauss + 10] == [
        "Total Gauss",
        "Publicidad (inversión)",
        "Total TP",
        "TP incompletas",
        *ml_metricas.TP_COST_CSV_HEADER,
        "Markup %",
    ]
    router = {line[0]: line for line in lines[1:]}["Router AX55"]
    money = [f"{value:.2f}".replace(".", ",") for value in (100 - board_row["ads"]["cost"], board_row["ads"]["cost"])]
    assert board_row["ads"]["cost"] > 0
    assert router[gauss : gauss + 4] == [*money, f"{board_row['total_tp']:.2f}".replace(".", ","), "0"]
    assert board_row["total_tp"] == 70 - board_row["ads"]["cost"]


def test_sort_by_total_tp_with_costos_tp(client, admin_auth_headers, tp_data) -> None:
    body = _get(client, admin_auth_headers, sort="total_tp", sort_dir="asc", **ON)

    # 11 has a Total TP (70); 12 has none: last even ascending.
    assert [row["key"] for row in body["rows"]] == ["11", "12"]


@pytest.mark.parametrize("path", ["", "/products/11/publications", "/export"])
def test_sort_by_total_tp_without_costos_tp_is_refused(client, admin_auth_headers, tp_data, path) -> None:
    resp = client.get(URL + path, params={"sort": "total_tp"}, headers=admin_auth_headers)

    assert resp.status_code == 422
    assert "costos_tp" in resp.text


# sin-costo-filtro: the "N sin costo" KPI opens the board on exactly the rows it counts (alert `sin_costo`).
SIN_COSTO = {"alerts": "sin_costo", **ON}


def test_the_sin_costo_alert_keeps_only_the_rows_the_kpi_counts(client, admin_auth_headers, tp_data) -> None:
    count = _get(client, admin_auth_headers, **ON)["kpis"]["total_tp"]["incompletos"]
    body = _get(client, admin_auth_headers, **SIN_COSTO)

    assert [row["key"] for row in body["rows"]] == ["12"]
    assert all("sin_costo" in row["alerts"] for row in body["rows"])
    # count == rows: the filtered rows carry every line the KPI counts, and the KPI keeps the same count.
    assert sum(row["tp_incompletos"] for row in body["rows"]) == count == 1
    assert body["kpis"]["total_tp"]["incompletos"] == count
    # The chip's own count, like the other alerts.
    assert body["facets"]["alerts"]["sin_costo"] == 1


def test_the_sin_costo_alert_follows_the_date_range(client, admin_auth_headers, db, tp_data) -> None:
    # Product 11's Gauss MLA in the TP store without a TP cost, but on September 1st only.
    _sale(db, 11, "MLA2", 1, "200", "20", "100", day=date(2026, 9, 1))
    db.commit()

    late = _get(client, admin_auth_headers, date_from="2026-09-10", date_to="2026-09-25", **SIN_COSTO)
    assert [row["key"] for row in late["rows"]] == ["12"]
    whole = _get(client, admin_auth_headers, date_from="2026-09-01", date_to="2026-09-25", **SIN_COSTO)
    assert sorted(row["key"] for row in whole["rows"]) == ["11", "12"]
    assert sum(row["tp_incompletos"] for row in whole["rows"]) == whole["kpis"]["total_tp"]["incompletos"] == 2


def test_the_sin_costo_alert_is_not_offered_without_costos_tp(client, admin_auth_headers, tp_data) -> None:
    body = _get(client, admin_auth_headers)
    assert "sin_costo" not in body["facets"]["alerts"]

    resp = client.get(URL, params={"alerts": "sin_costo"}, headers=admin_auth_headers)
    assert resp.status_code == 422
    assert "costos_tp" in resp.text


@pytest.fixture()
def tp_lists(db, tp_data):
    """11 is on the TP list (USD 9); 12, never on it, takes the GBP list (USD 20): the TP store publishes it."""
    db.add_all(
        [
            ComboComponente(combo_item_id=99_000, componente_item_id=99_001, cantidad=1),
            TipoCambio(fecha=date(2026, 9, 1), moneda="USD", compra=990, venta=1000),
            ItemCostList(comp_id=1, coslis_id=8, item_id=11, coslis_price=9, curr_id=2, coslis_cd=datetime(2026, 9, 1)),
            ItemCostListHistory(
                iclh_id=1, comp_id=1, coslis_id=1, item_id=12, iclh_price=20, curr_id=2, iclh_cd=datetime(2026, 9, 1)
            ),
        ]
    )
    db.commit()


UNIT_11 = {"costo": 9.0, "moneda": "USD", "gbp_list": False, "tipo_cambio": 1000.0, "costo_ars": 9000.0}
UNIT_12 = {"costo": 20.0, "moneda": "USD", "gbp_list": True, "tipo_cambio": 1000.0, "costo_ars": 20000.0}


class TestTpCostOfTheRow:
    """Owner 30/12: "falta la columna costo tp [...] no hay forma de ver cuál es el costo tp de la fila"."""

    def test_a_row_says_its_unit_cost_and_the_tp_part_of_its_cost(self, client, admin_auth_headers, tp_lists) -> None:
        rows = _by_key(_get(client, admin_auth_headers, **ON))

        # 11 sold 2 units, 1 of them in the TP store at a TP cost of 50; the markup divides by 100 (Gauss) + 50.
        assert rows["11"]["tp_cost"] == {"unit": UNIT_11, "unit_read": True, "period": 50.0, "units": 1}
        assert rows["11"]["units"] == 2 and rows["11"]["sell_in_out"]["costo"] == 150.0
        # 12's sale has no TP cost yet: unknown, never 0.
        assert rows["12"]["tp_cost"] == {"unit": UNIT_12, "unit_read": True, "period": None, "units": 1}

    def test_the_publications_split_it(self, client, admin_auth_headers, tp_lists) -> None:
        subs = _by_key(_get(client, admin_auth_headers, "/products/11/publications", **ON))

        # The Gauss publication sold nothing in the TP store; the unit cost is the product's.
        assert subs["MLA1"]["tp_cost"] == {"unit": UNIT_11, "unit_read": True, "period": None, "units": 0}
        assert subs["MLA2"]["tp_cost"] == {"unit": UNIT_11, "unit_read": True, "period": 50.0, "units": 1}

    def test_a_group_adds_the_period_and_has_no_unit_cost(self, client, admin_auth_headers, tp_lists) -> None:
        group = {"group_by": "group", "dimension": "tienda"}
        node = _by_key(_get(client, admin_auth_headers, **group, **ON))["c:tplink"]
        assert node["tp_cost"] == {"unit": None, "unit_read": False, "period": 50.0, "units": 2}

        # Down the tree to its products.
        path, body = ["c:tplink"], _nodes(client, admin_auth_headers, '["c:tplink"]', **group, **ON)
        while body["level"] != "product":
            path.append(body["rows"][0]["key"])
            body = _nodes(client, admin_auth_headers, json.dumps(path), **group, **ON)
        leaves = _by_key(body)
        assert leaves["11"]["tp_cost"] == {"unit": UNIT_11, "unit_read": True, "period": 50.0, "units": 1}

    def test_a_product_without_a_tp_cost_is_told_apart_from_a_failed_read(
        self, client, admin_auth_headers, db, tp_lists, monkeypatch
    ) -> None:
        db.query(ItemCostListHistory).delete()
        db.commit()
        row = _by_key(_get(client, admin_auth_headers, **ON))["12"]
        assert row["tp_cost"] == {"unit": None, "unit_read": True, "period": None, "units": 1}
        assert self._origins(client, admin_auth_headers) == {"Lista TP", "Sin costo TP"}

        def broken(db, ids):
            raise OperationalError("SELECT 1", {}, Exception("boom"))

        monkeypatch.setattr(ml_metricas, "costos_hoy", broken)
        row = _by_key(_get(client, admin_auth_headers, **ON))["11"]
        assert row["tp_cost"] == {"unit": None, "unit_read": False, "period": 50.0, "units": 1}
        assert self._origins(client, admin_auth_headers) == {"No leído"}

    @staticmethod
    def _origins(client, headers) -> set:
        header, *lines = _csv(client, headers, **ON)
        return {line[header.index("Origen costo TP unit.")] for line in lines}

    def test_off_and_tplink_solo_do_not_have_it(self, client, admin_auth_headers, db, rol_admin, tp_lists) -> None:
        assert all("tp_cost" not in row for row in _get(client, admin_auth_headers)["rows"])
        assert "Costo TP unit." not in _csv(client, admin_auth_headers)[0]

        _grant(db, rol_admin, "tplink.solo")
        db.commit()
        row = _by_key(_get(client, admin_auth_headers))["11"]
        assert "tp_cost" not in row and row["costo_tp"] == 50.0
        header = _csv(client, admin_auth_headers)[0]
        assert "Costo" in header and not [name for name in header if "TP" in name]

    def test_the_csv_has_them_after_total_tp(self, client, admin_auth_headers, tp_lists) -> None:
        for params in ({}, {"group_by": "publication"}, {"group_by": "group", "dimension": "marca"}):
            header, *lines = _csv(client, admin_auth_headers, **params, **ON)
            start = header.index("TP incompletas") + 1
            assert tuple(header[start : start + 5]) == ml_metricas.TP_COST_CSV_HEADER
            cells = [line[start : start + 5] for line in lines]
            assert ["20,00", "USD", "Lista GBP", "", "1"] in cells
            assert ["9,00", "USD", "Lista TP", "50,00", "1"] in cells

    def test_the_csv_says_nothing_of_a_unit_cost_without_a_product(self) -> None:
        figures = ml_metricas.TpCostFigures(unit=None, unit_read=False, period=50.0, units=1)
        assert ml_metricas._tp_cost_csv(figures, has_product=False)[2:] == ["", "50,00", 1]
        assert ml_metricas._tp_cost_csv(figures, has_product=True)[2] == "No leído"

    def test_it_goes_with_the_cost_permission(self) -> None:
        figures = {"tp_cost": {"unit": UNIT_11, "unit_read": True, "period": 50.0, "units": 1}, "gross": 200.0}

        hidden = vis.ocultar(figures, vis.claves([vis.PERMISO_COSTO]))
        assert hidden["tp_cost"]["period"] is None and hidden["tp_cost"]["unit"]["costo"] is None
        assert hidden["gross"] == 200.0
        assert set(ml_metricas.TP_COST_CSV_HEADER) <= vis.columnas_csv([vis.PERMISO_COSTO])
