"""Auditoría de stock, "Ocultar sin stock" (metricas-auditoria S6, owner: "'Ocultar sin stock' = hide rows whose TOTAL
stock (ERP + Full) is 0; off by default"): the audit lists every base product the filter reaches through its
publications, with stock or not, plus the stock-only products; `ocultar_sin_stock=true` drops the rows whose ERP + Full
is 0 -- rows, total, KPIs and the export alike. The values never change: a row without stock is worth nothing. Same
invented world as `test_ml_publications_view_stock_audit`, plus product 160 published (MLA60) with no stock anywhere
and product 170 with no stock and only a paused publication (MLA70).
"""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

import pytest

from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view import seed_rows
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import (  # noqa: F401 (fixtures)
    PERMISO,
    URL,
    fill,
    no_split,
    product,
    publication,
    sheet,
    started,
)
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.costo_si_lista import costo_si_lista  # noqa: F401

pytestmark = [pytest.mark.usefixtures("costo_si_lista", "no_split"), pytest.mark.postgres]

WITH_STOCK = [100, 111, 140]
BUILT_PC = 130  # its stock is its parts': none of its own


def fill_with_a_stockless_product(conn) -> None:
    fill(conn)
    product(conn, 160, 40, "USD", 0, 60)
    publication(conn, "MLA60", 160, "UP60")
    product(conn, 170, 40, "USD", 0, 60)
    publication(conn, "MLA70", 170, "UP70", status="paused")


@pytest.fixture()
def auditor(client, pg, db, rol_admin, admin_auth_headers, started):
    seed_rows(pg, fill_with_a_stockless_product)
    grant(db, rol_admin, PERMISO)
    return admin_auth_headers


def audit(client, headers, **params) -> dict:
    response = client.get(URL, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def ids(body: dict) -> list[int]:
    return sorted(row["product_item_id"] for row in body["rows"])


def test_off_by_default_a_published_product_without_stock_is_listed(client, auditor) -> None:
    body = audit(client, auditor)
    assert ids(body) == sorted([*WITH_STOCK, BUILT_PC, 160, 170])
    assert body["total"] == 6
    row = next(r for r in body["rows"] if r["product_item_id"] == 160)
    assert row["erp"]["unidades"] == 0 and row["full"]["unidades"] == 0
    assert audit(client, auditor, ocultar_sin_stock="false")["total"] == 6


def test_on_it_hides_the_rows_whose_erp_plus_full_is_zero(client, auditor) -> None:
    body = audit(client, auditor, ocultar_sin_stock="true")
    assert ids(body) == WITH_STOCK
    assert body["total"] == 3


def test_the_values_are_the_same_either_way_only_the_product_count_changes(client, auditor) -> None:
    shown = audit(client, auditor)["kpis"]
    hidden = audit(client, auditor, ocultar_sin_stock="true")["kpis"]
    for key in ("erp", "full", "total"):
        assert shown[key] == hidden[key]
    assert shown["productos"] == hidden["productos"] + 3


def test_con_stock_sin_publicacion_activa_counts_only_rows_with_stock(client, auditor) -> None:
    # 170 has no active publication but no stock either: it is no "con stock sin publicación activa"
    shown = audit(client, auditor)["kpis"]
    hidden = audit(client, auditor, ocultar_sin_stock="true")["kpis"]
    assert shown["productos_sin_publicacion_activa"] == hidden["productos_sin_publicacion_activa"]
    assert shown["valor_sin_publicacion_activa"] == hidden["valor_sin_publicacion_activa"]


def test_a_product_with_full_stock_only_is_not_hidden(client, auditor) -> None:
    # 111 has no ERP stock of its own beyond what its packs sell through Full: its ERP + Full is above 0.
    assert 111 in ids(audit(client, auditor, ocultar_sin_stock="true"))


def test_the_export_follows_it(client, auditor) -> None:
    codes = {r["Código"] for r in sheet(client, auditor)}
    assert "C160" in codes
    assert "C160" not in {r["Código"] for r in sheet(client, auditor, ocultar_sin_stock="true")}


def test_the_marca_level_counts_follow_it(client, auditor) -> None:
    shown = audit(client, auditor, nivel="marca")["kpis"]["productos"]
    hidden = audit(client, auditor, nivel="marca", ocultar_sin_stock="true")["kpis"]["productos"]
    assert shown == hidden + 3


def test_an_invalid_value_is_422(client, auditor) -> None:
    response = client.get(URL, headers=auditor, params={"ocultar_sin_stock": "maybe"})
    assert response.status_code == 422
