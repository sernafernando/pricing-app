"""auditoria-pcs A (2026-12-23): two ways a product's stock was read wrong in the Auditoría de stock.

* GBP says 99999999 for an item that does not control stock: that is no quantity. One such PC was worth USD 35.8
  thousand million in "Valor stock".
* The "Sin MLA" ban list says what is not to be published. It also hid the stock of those products.

Real Postgres, the invented world of `test_ml_publications_view_stock_audit` plus the products below."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

from datetime import date
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.erp_stock import STOCK_SENTINEL, is_unlimited
from app.services.ml_publications.view import stock_audit
from app.services.ml_publications.view.filters import PublicationFilter
from app.services.ml_publications.view.stock_snapshot import averages
from tests.costo_si_lista import costo_si_lista  # noqa: F401
from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view import seed_rows
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import (  # noqa: F401 (fixtures)
    PERMISO,
    URL,
    audit,
    combo,
    fill,
    no_split,
    product,
    publication,
    started,
)
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed

pytestmark = [pytest.mark.usefixtures("costo_si_lista", "no_split"), pytest.mark.postgres]

FACETS = f"{URL}/facets"
UNLIMITED, UNLIMITED_IN_FULL = 200, 201  # GBP does not control their stock; the second has 2 units in Full
BANNED, BANNED_PC, BANNED_EMPTY, BANNED_KIT = 210, 211, 212, 213  # in the "Sin MLA" ban list
BANNED_ON_SALE = 214  # in the list, and published all the same
BANLIST, BANLIST_EAN, BANLIST_OFF, IN_BOTH = 220, 221, 222, 223  # in the Banlist: by id, by EAN, lifted, in the two


def _fill(conn) -> None:
    fill(conn)
    product(conn, UNLIMITED, 358, "USD", STOCK_SENTINEL, 47)
    product(conn, UNLIMITED_IN_FULL, 40, "USD", STOCK_SENTINEL, 60)
    publication(conn, "MLA201", UNLIMITED_IN_FULL, "UP201")
    seed.add_stock(conn, "UP201", full=2, own=0)
    product(conn, BANNED, 10, "USD", 4, 60)
    product(conn, BANNED_PC, 500, "USD", 3, 47)
    combo(conn, BANNED_PC, (102, 5))
    product(conn, BANNED_EMPTY, 10, "USD", 0, 60)
    product(conn, BANNED_KIT, 30, "USD", 5, 57)
    combo(conn, BANNED_KIT, (121, 1), (111, 1))
    product(conn, BANNED_ON_SALE, 10, "USD", 1, 60)
    publication(conn, "MLA214", BANNED_ON_SALE, "UP214")
    for item in (BANLIST, BANLIST_EAN, BANLIST_OFF, IN_BOTH):
        product(conn, item, 10, "USD", 2, 60)
    conn.execute(
        text(
            "INSERT INTO producto_banlist (item_id, ean, activo) VALUES (:a, NULL, true), (NULL, :b, true), "
            "(:c, NULL, false), (:d, NULL, true)"
        ),
        {"a": BANLIST, "b": f"C{BANLIST_EAN}", "c": BANLIST_OFF, "d": IN_BOTH},
    )
    for item in (BANNED, BANNED_PC, BANNED_EMPTY, BANNED_KIT, BANNED_ON_SALE, IN_BOTH):
        conn.execute(text("INSERT INTO items_sin_mla_banlist (item_id) VALUES (:i)"), {"i": item})


@pytest.fixture()
def auditor(client, pg, db, rol_admin, admin_auth_headers, started, monkeypatch):
    monkeypatch.setattr(settings, "ML_USER_ID", 999)
    seed_rows(pg, _fill)
    grant(db, rol_admin, PERMISO)
    return admin_auth_headers


@pytest.fixture()
def session(pg, auditor):
    with Session(pg) as session:
        yield session


def rows(client, headers, **params) -> dict[int, dict]:
    return {r["product_item_id"]: r for r in audit(client, headers, limit=200, **params)["rows"]}


class TestUnlimitedStock:
    def test_the_number_is_not_a_quantity(self) -> None:
        assert is_unlimited(STOCK_SENTINEL) and is_unlimited(STOCK_SENTINEL + 1)
        assert not any(is_unlimited(stock) for stock in (None, -7, 0, 18, STOCK_SENTINEL - 1))

    def test_the_row_says_it_is_unknown_and_what_gbp_has(self, client, auditor) -> None:
        row = rows(client, auditor)[UNLIMITED]
        assert row["erp_sin_dato"] is True and row["unlimited_stock"] == STOCK_SENTINEL
        assert row["erp"]["unidades"] == 0 and not row["erp"]["usd"]
        assert row["total"]["unidades"] == 0 and not row["total"]["usd"]

    def test_its_full_units_still_count(self, client, auditor) -> None:
        row = rows(client, auditor)[UNLIMITED_IN_FULL]
        assert row["erp_sin_dato"] is True
        assert row["total"] == {"unidades": 2, "usd": 80.0, "ars": 80000.0}

    def test_an_ordinary_row_says_nothing_of_it(self, client, auditor) -> None:
        row = rows(client, auditor)[140]
        assert row["erp_sin_dato"] is False and row["unlimited_stock"] is None and row["not_published"] is False

    def test_the_kpis_and_the_brand_are_the_rows_without_it(self, client, auditor) -> None:
        body = audit(client, auditor, limit=200)
        # the world's own USD 5520 and 107 units, plus 4 x 10 + 3 x 500 + 1 x 10 of the banned ones
        assert body["kpis"]["erp"]["usd"] == sum(r["erp"]["usd"] or 0 for r in body["rows"]) < 10_000
        assert body["kpis"]["total"]["unidades"] == sum(r["total"]["unidades"] for r in body["rows"]) < 1_000
        brand = audit(client, auditor, nivel="marca", limit=200)["rows"]
        assert sum(g["total"]["unidades"] for g in brand) == body["kpis"]["total"]["unidades"]
        assert sum(g["erp"]["usd"] or 0 for g in brand) == body["kpis"]["erp"]["usd"]

    def test_the_stock_options_and_their_counts(self, client, auditor) -> None:
        assert UNLIMITED in rows(client, auditor, product_stock="sin_dato")
        for option in ("con_stock", "sin_stock", "anywhere"):
            assert UNLIMITED not in rows(client, auditor, product_stock=option)
        assert UNLIMITED_IN_FULL in rows(client, auditor, product_stock="anywhere")
        counts = client.get(FACETS, headers=auditor).json()["stock"]
        assert counts == {name: len(rows(client, auditor, product_stock=name)) for name in counts}

    def test_metricas_stock_anywhere_leaves_it_out(self, session) -> None:
        kept = stock_audit.stocked_products(session, PublicationFilter())
        assert UNLIMITED not in kept and UNLIMITED_IN_FULL in kept

    def test_the_excel_leaves_its_erp_empty(self, client, auditor) -> None:
        response = client.get(f"{URL}/export", headers=auditor)
        assert response.status_code == 200
        sheet = load_workbook(BytesIO(response.content)).active
        lines = [[cell.value for cell in line] for line in sheet.iter_rows()]
        header = next(line for line in lines if "Stock ERP" in line)
        row = dict(zip(header, next(line for line in lines if f"C{UNLIMITED}" in line)))
        assert [row[c] for c in ("Stock ERP", "Stock total", "Valor ERP USD", "Valor total ARS")] == [None] * 4
        assert not any(isinstance(v, (int, float)) and v >= STOCK_SENTINEL for line in lines for v in line)

    def test_an_old_photo_with_that_number_adds_no_average(self, session) -> None:
        day = date(2026, 12, 20)
        for item, erp, full in ((UNLIMITED_IN_FULL, STOCK_SENTINEL, 2), (140, 6, 0)):
            session.execute(
                text(
                    "INSERT INTO producto_stock_diario (fecha, item_id, stock_erp, stock_full) VALUES (:d, :i, :e, :f)"
                ),
                {"d": day, "i": item, "e": erp, "f": full},
            )
        found = averages(session, [UNLIMITED_IN_FULL, 140], day)
        assert found.stock == {UNLIMITED_IN_FULL: (0.0, 2.0), 140: (6.0, 0.0)}


class TestNotPublished:
    def test_a_product_not_to_be_published_has_its_row_and_its_value(self, client, auditor) -> None:
        found = rows(client, auditor)
        assert found[BANNED]["not_published"] is True
        assert found[BANNED]["erp"] == {"unidades": 4, "usd": 40.0, "ars": 40000.0}
        assert found[BANNED_PC]["not_published"] is True and found[BANNED_PC]["tipo"] == "pc"
        assert (found[BANNED_PC]["erp"]["unidades"], found[BANNED_PC]["buildable"]) == (0, 3)

    def test_a_product_of_the_banlist_has_its_row_its_value_and_its_mark(self, client, auditor) -> None:
        found = rows(client, auditor)
        for item in (BANLIST, BANLIST_EAN):
            assert found[item]["erp"] == {"unidades": 2, "usd": 20.0, "ars": 20000.0}
            assert (found[item]["banlisted"], found[item]["not_published"]) == (True, False)
        assert (found[IN_BOTH]["banlisted"], found[IN_BOTH]["not_published"]) == (True, True)
        assert found[BANLIST_OFF]["banlisted"] is False and found[BANNED]["banlisted"] is False

    def test_without_stock_or_as_a_kit_it_still_has_none(self, client, auditor) -> None:
        assert not {BANNED_EMPTY, BANNED_KIT} & rows(client, auditor).keys()

    def test_one_that_is_published_is_not_said_to_be_unpublished(self, client, auditor) -> None:
        assert rows(client, auditor)[BANNED_ON_SALE]["not_published"] is False

    def test_the_stock_without_an_active_publication_is_the_rows_that_say_so(self, client, auditor) -> None:
        # owner's side, 23/12: it counts the ones not to be published too; their row says "No se publica"
        body = audit(client, auditor, limit=200)
        idle = [r for r in body["rows"] if r["total"]["unidades"] > 0 and not r["publicacion_activa"]]
        assert BANNED in {r["product_item_id"] for r in idle}
        assert not {UNLIMITED, BANNED_PC} & {r["product_item_id"] for r in idle}
        assert body["kpis"]["productos_sin_publicacion_activa"] == len(idle)
        assert body["kpis"]["valor_sin_publicacion_activa"]["usd"] == sum(r["total"]["usd"] or 0 for r in idle)

    def test_the_filters_reach_it(self, client, auditor) -> None:
        assert BANNED in rows(client, auditor, product_stock="con_stock")
        assert BANNED in rows(client, auditor, product_stock="anywhere")
        assert BANNED not in rows(client, auditor, estado="active")

    def test_the_producto_view_still_leaves_it_out(self, client, auditor, session) -> None:
        from app.services.ml_publications.view.filters import T, product_select

        listed = {item for (item,) in session.execute(product_select(PublicationFilter(sin_mla=True), T.p.item_id))}
        assert 140 in listed and not {BANNED, BANNED_PC, BANNED_EMPTY, BANLIST, BANLIST_EAN, IN_BOTH} & listed
        assert BANLIST_OFF in listed
