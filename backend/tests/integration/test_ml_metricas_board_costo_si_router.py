# ruff: noqa: F811 - the fixtures imported from the neighbour test modules are taken as parameters
"""The informative costo SI of the Métricas ML board (columnas-redimensionables L75): every product row of
`GET /api/ml-metricas/board` and its sub-rows carries the product's CURRENT unit costo SI (`rows[].costo_si`, the
`CostoSiPayload` Publicaciones ML and the ficha show), read in ONE `lote.actuales` call per request, never per row.

Display only: no other figure changes. A product without a cost has `costo_si` null (never 0); a group row and the
"sin producto" rows have none. It is cost data: only with `ml_metricas.ver_ganancia`, and never for `tplink.solo`.
The SQLite `db` gets the reader's 'lista' fallback (`tests/integration/conftest.py`); costo SI itself is tested on Postgres.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.models.producto import ProductoERP
from app.services.costo_si import lote
from tests.integration.test_ml_metricas_board_router import (  # noqa: F401 -- fixtures
    URL,
    _day,
    _frozen_clock,
    _grant,
    _producto,
    _pub,
    bg_sessions,
    board_data,
)
from tests.integration.test_ml_metricas_board_tplink_solo_router import _all_keys, tienda, tp_solo  # noqa: F401


def _get(client, headers, suffix="", **params):
    resp = client.get(URL + suffix, params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _by_key(body):
    return {row["key"]: row for row in body["rows"]}


def _cost(db, item_id: int, costo, moneda="ARS") -> None:
    producto = db.get(ProductoERP, item_id)
    producto.costo = costo
    producto.moneda_costo = moneda
    db.commit()


@pytest.fixture()
def costed(db, board_data):
    """11 costs 120 ARS, 12 costs 80 USD (no rate on record: its pesos are unknown), 13 and 14 have no cost."""
    _cost(db, 11, 120)
    _cost(db, 12, 80, "USD")


@pytest.fixture()
def calls(monkeypatch):
    """Every `lote.actuales` call of the request, as the sorted ids it asked for."""
    seen = []
    real = lote.actuales

    def spy(db, item_ids, **kwargs):
        ids = sorted(item_ids)
        seen.append(ids)
        return real(db, ids, **kwargs)

    monkeypatch.setattr(lote, "actuales", spy)
    return seen


class TestBoardRows:
    def test_each_product_row_carries_its_current_unit_costo_si(self, client, admin_auth_headers, costed):
        rows = _by_key(_get(client, admin_auth_headers))

        assert rows["11"]["costo_si"] == {
            "costo": 120.0,
            "moneda": "ARS",
            "fuente": "lista",
            "desde": None,
            "tipo_cambio": None,
            "tipo_cambio_fecha": None,
            "costo_ars": 120.0,
        }
        assert rows["12"]["costo_si"]["costo"] == 80.0
        assert rows["12"]["costo_si"]["moneda"] == "USD"
        # A USD cost without a rate: its pesos are unknown, never the USD number nor 0.
        assert rows["12"]["costo_si"]["costo_ars"] is None

    def test_a_product_without_a_cost_has_none_never_zero(self, client, admin_auth_headers, costed):
        rows = _by_key(_get(client, admin_auth_headers))

        assert rows["13"]["costo_si"] is None
        assert rows["14"]["costo_si"] is None

    def test_the_period_figures_do_not_change(self, client, admin_auth_headers, board_data, db):
        before = _by_key(_get(client, admin_auth_headers))
        _cost(db, 11, 999)
        after = _by_key(_get(client, admin_auth_headers))

        strip = {"costo_si"}
        assert {k: v for k, v in after["11"].items() if k not in strip} == {
            k: v for k, v in before["11"].items() if k not in strip
        }
        assert after["11"]["costo_si"]["costo"] == 999.0

    def test_one_read_for_the_whole_page(self, client, admin_auth_headers, costed, calls):
        _get(client, admin_auth_headers)

        assert calls == [[11, 12, 13, 14]]

    def test_grouped_by_publication_each_row_carries_its_product_cost(self, client, admin_auth_headers, costed, calls):
        rows = _get(client, admin_auth_headers, group_by="publication")["rows"]

        assert {row["mla"]: (row["costo_si"] or {}).get("costo") for row in rows} == {
            "MLA1": 120.0,
            "MLA2": 120.0,
            "MLA3": 80.0,
            "MLA4": None,
            "MLA5": None,
        }
        assert calls == [[11, 12, 13, 14]]


class TestSubRowsAndGroups:
    def test_a_products_publications_carry_its_cost(self, client, admin_auth_headers, costed, calls):
        rows = _get(client, admin_auth_headers, "/products/11/publications")["rows"]

        assert [row["costo_si"]["costo"] for row in rows] == [120.0, 120.0]
        assert calls == [[11]]

    def test_a_group_row_has_none_and_the_products_under_it_do(self, client, admin_auth_headers, costed, calls):
        groups = _get(client, admin_auth_headers, group_by="group", dimension="marca")["rows"]
        assert groups and all(row["costo_si"] is None for row in groups)
        assert calls == []

        # Below the last level (marca > categoría > subcategoría): the products.
        path = json.dumps(["EPSON", "CAT", "1"])
        leaves = _get(client, admin_auth_headers, "/group-nodes", path=path, group_by="group", dimension="marca")
        assert [row["costo_si"]["costo"] for row in leaves["rows"]] == [120.0]
        assert calls == [[11]]


class TestPermissions:
    def test_without_ver_ganancia_there_is_no_cost_and_no_read(self, client, admin_auth_headers, db, rol_admin, calls):
        _grant(db, rol_admin, "ml_metricas.ver")
        _producto(db, 11, "Impresora", "Epson")
        _pub(db, 1, "MLA1", 11, 57997)
        _day(db, 11, "MLA1", date(2026, 9, 30), 2, "200", "30", "100")
        db.commit()
        _cost(db, 11, 120)

        rows = _get(client, admin_auth_headers)["rows"]

        assert [row["costo_si"] for row in rows] == [None]
        assert calls == []

    def test_tplink_solo_never_gets_it(self, client, admin_auth_headers, db, rol_admin, tp_solo) -> None:
        _grant(db, rol_admin, "ml_metricas.ver_ganancia")
        db.commit()
        _cost(db, 11, 120)

        for suffix, params in (("", {}), ("/products/11/publications", {})):
            assert "costo_si" not in _all_keys(_get(client, admin_auth_headers, suffix, **params))


class TestReaderFailure:
    """Owner, #2413: an informative column must never take down Métricas. If the costo SI read fails, the request
    is still 200, every row has `costo_si` null (the UI shows 'sin costo') and the other figures are the usual ones;
    the failure is logged without ids or SQL."""

    @staticmethod
    def broken(monkeypatch):
        from sqlalchemy.exc import OperationalError

        def down(*args, **kwargs):
            raise OperationalError("SELECT costo_si FROM item 11", {"item_id": 11}, Exception("costo si reader down"))

        monkeypatch.setattr(lote, "actuales", down)

    def _rows(self, client, headers):
        path = json.dumps(["EPSON", "CAT", "1"])
        return {
            "board": _get(client, headers)["rows"],
            "publications": _get(client, headers, "/products/11/publications")["rows"],
            "leaves": _get(client, headers, "/group-nodes", path=path, group_by="group", dimension="marca")["rows"],
        }

    def test_the_board_answers_with_no_cost_and_the_usual_figures(
        self, client, admin_auth_headers, costed, monkeypatch, caplog
    ):
        working = self._rows(client, admin_auth_headers)
        self.broken(monkeypatch)

        with caplog.at_level("WARNING", logger="app.routers.ml_metricas"):
            failing = self._rows(client, admin_auth_headers)

        strip = {"costo_si"}
        for name, rows in failing.items():
            assert rows, name
            assert all(row["costo_si"] is None for row in rows), name
            assert [{k: v for k, v in r.items() if k not in strip} for r in rows] == [
                {k: v for k, v in r.items() if k not in strip} for r in working[name]
            ], name
        logged = [r for r in caplog.records if r.name == "app.routers.ml_metricas"]
        assert len(logged) == 3
        text = " ".join(r.getMessage() + str(r.exc_info or "") for r in logged)
        assert "costo SI" in text
        assert "11" not in text and "SELECT" not in text
