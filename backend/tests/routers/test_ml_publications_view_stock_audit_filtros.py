"""auditoria-resto-metricas: Métricas ML's own filters on the Auditoría de stock's table, facets and export.

Stock (owner 23/12: "Un filtro de solo con stock también en el filtro de stock, osea no importa donde este el stock se
entiende?"; for Métricas too, "ponelo como un filtro más"): `product_stock`, Métricas' options by the row's ERP stock
plus `anywhere`, by its ERP + Full with its variants and packs. Solo con ventas, Ageing and Alertas:
the products Métricas ML's board keeps for the same filters. Real Postgres, the invented world of
`test_ml_publications_view_stock_audit` plus 160 (no stock), 180 (Full only), 190 (ERP stock unknown, no Full) and
mouse 111's stock left only in its pack's Full."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.routers import ml_metricas
from app.services.ml_publications.view import stock_audit
from app.services.ml_publications.view.filters import PublicationFilter
from tests.costo_si_lista import costo_si_lista  # noqa: F401
from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view import seed_rows
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import (  # noqa: F401 (fixtures)
    PERMISO,
    URL,
    audit,
    fill,
    no_split,
    product,
    publication,
    started,
)
from tests.services.ml_daily_metrics.seed import Line, seed_sale
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed

pytestmark = [pytest.mark.usefixtures("costo_si_lista", "no_split"), pytest.mark.postgres]

METRICAS, GANANCIA = "ml_metricas.ver", "ml_metricas.ver_ganancia"
FACETS = f"{URL}/facets"
# Where each product's stock is.
ERP, FULL, IN_A_VARIANT, NONE, UNKNOWN = 140, 180, 111, 160, 190


def _fill(conn) -> None:
    fill(conn)
    conn.execute(text("UPDATE productos_erp SET stock = 0 WHERE item_id = :i"), {"i": IN_A_VARIANT})
    product(conn, NONE, 40, "USD", 0, 60)
    publication(conn, "MLA60", NONE, "UP60")
    product(conn, FULL, 40, "USD", 0, 60)
    publication(conn, "MLA80", FULL, "UP80")
    seed.add_stock(conn, "UP80", full=2, own=0)
    product(conn, UNKNOWN, 40, "USD", 0, 60)
    publication(conn, "MLA90", UNKNOWN, "UP90")
    conn.execute(text("UPDATE productos_erp SET stock = NULL WHERE item_id = :i"), {"i": UNKNOWN})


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


@pytest.fixture()
def sold(session, db, rol_admin):
    """Yesterday, notebook 100 on MLA10; 45 days ago, 180 on MLA80. Nothing else ever sold."""
    grant(db, rol_admin, METRICAS)
    now = datetime.now(timezone.utc)
    for order_id, item, mla, days in ((1, 100, "MLA10", 1), (2, FULL, "MLA80", 45)):
        seed_sale(
            session, order_id, now - timedelta(days=days), [Line(item, mla, 1, Decimal(100))], tg="30", costo="50"
        )
    session.commit()


def ids(client, headers, **params) -> set[int]:
    return {r["product_item_id"] for r in audit(client, headers, limit=200, **params)["rows"]}


def error(client, headers, url=URL, **params) -> int:
    return client.get(url, headers=headers, params=params).status_code


ANYWHERE = {"product_stock": "anywhere"}


class TestStock:
    def test_anywhere_is_erp_full_or_only_a_variant(self, client, auditor) -> None:
        kept = ids(client, auditor, **ANYWHERE)
        assert {ERP, FULL, IN_A_VARIANT} <= kept
        assert not {NONE, UNKNOWN} & kept

    def test_the_other_three_read_the_erp_stock_of_the_row(self, client, auditor) -> None:
        con = ids(client, auditor, product_stock="con_stock")
        assert ERP in con and not {FULL, IN_A_VARIANT, NONE, UNKNOWN} & con
        assert {FULL, IN_A_VARIANT, NONE} <= ids(client, auditor, product_stock="sin_stock")
        assert ids(client, auditor, product_stock="sin_dato") == {UNKNOWN}

    def test_the_counts_say_the_rows_each_option_lists(self, client, auditor) -> None:
        options = ("con_stock", "sin_stock", "sin_dato", "anywhere")
        parts = {name: ids(client, auditor, product_stock=name) for name in options}
        assert set().union(*parts.values()) == ids(client, auditor)
        for params in ({}, {"product_stock": "sin_stock"}):  # its own selection never empties its siblings
            facets = client.get(FACETS, headers=auditor, params=params).json()
            assert facets["stock"] == {name: len(part) for name, part in parts.items()}

    def test_hidden_and_added_options(self, client, auditor) -> None:
        assert ids(client, auditor, product_stock_exclude="anywhere") == {
            NONE,
            UNKNOWN,
            130,
        }  # the PC is built from parts
        both = ids(client, auditor, product_stock="anywhere,sin_dato")
        assert both == ids(client, auditor, **ANYWHERE) | {UNKNOWN}

    def test_ocultar_sin_stock_is_its_old_name(self, client, auditor) -> None:
        assert ids(client, auditor, ocultar_sin_stock="true") == ids(client, auditor, **ANYWHERE)
        assert ids(client, auditor, ocultar_sin_stock="true", product_stock="sin_dato") == set()

    def test_an_unknown_stock_is_said_never_a_zero(self, client, auditor) -> None:
        rows = {r["product_item_id"]: r for r in audit(client, auditor, limit=200)["rows"]}
        assert rows[UNKNOWN]["erp_sin_dato"] is True
        assert rows[NONE]["erp_sin_dato"] is False

    def test_it_narrows_the_promo_counts_and_the_export(self, client, auditor) -> None:
        params = {"product_stock": "sin_dato"}
        every = client.get(FACETS, headers=auditor).json()["promo"]
        kept = client.get(FACETS, headers=auditor, params=params).json()["promo"]
        assert sum(kept.values()) == 1 < sum(every.values())
        content = client.get(f"{URL}/export", headers=auditor, params=params).content
        header, row = list(load_workbook(BytesIO(content)).active.values)
        cells = dict(zip(header, row))
        assert cells["Código"] == f"C{UNKNOWN}"
        assert [cells[c] for c in ("Stock ERP", "Stock total", "Valor ERP USD", "Valor total ARS")] == [None] * 4

    def test_a_variant_follows_its_row_in_the_kpis(self, session) -> None:
        found = stock_audit.products_by_stock(session, PublicationFilter(), ("anywhere",))
        assert {ERP, FULL, IN_A_VARIANT, 110} <= found

    def test_a_row_whose_product_left_the_erp_is_counted_as_unknown(self, client, auditor, session) -> None:
        """Its pack is still published: the row is listed, and the facets answer."""
        session.execute(text("DELETE FROM productos_erp WHERE item_id = :i"), {"i": IN_A_VARIANT})
        session.commit()
        assert IN_A_VARIANT in ids(client, auditor)
        facets = client.get(FACETS, headers=auditor)
        assert facets.status_code == 200
        assert facets.json()["stock"]["sin_dato"] == 2 == len(ids(client, auditor, product_stock="sin_dato"))

    @pytest.mark.parametrize(
        "params", [{"product_stock": "x"}, {"product_stock": "sin_dato", "product_stock_exclude": "sin_dato"}]
    )
    def test_a_wrong_value_is_422(self, client, auditor, params) -> None:
        assert error(client, auditor, **params) == 422


class TestRowFilters:
    def test_off_the_table_is_the_one_it_was(self, client, auditor, sold) -> None:
        assert ids(client, auditor, solo_con_ventas="false") == ids(client, auditor)
        assert ERP in ids(client, auditor)

    def test_solo_con_ventas_keeps_what_sold_in_the_period(self, client, auditor, sold) -> None:
        assert ids(client, auditor, solo_con_ventas="true") == {100}

    def test_sin_ventas_30d_keeps_the_stock_nobody_published(self, client, auditor, sold) -> None:
        kept = ids(client, auditor, alerts="sin_ventas_30d")
        assert {FULL, ERP} <= kept

    def test_ageing(self, client, auditor, sold) -> None:
        assert FULL in ids(client, auditor, ageing="from_31_to_60")
        assert 100 not in ids(client, auditor, ageing="from_31_to_60")
        assert FULL not in ids(client, auditor, ageing_exclude="from_31_to_60")

    def test_it_adds_to_the_stock_filter(self, client, auditor, sold) -> None:
        assert ids(client, auditor, solo_con_ventas="true", product_stock="sin_dato") == set()

    def test_the_marca_level_and_the_facets_follow_it(self, client, auditor, sold) -> None:
        assert audit(client, auditor, nivel="marca", solo_con_ventas="true")["kpis"]["productos"] == 1
        facets = client.get(FACETS, headers=auditor, params={"solo_con_ventas": "true"}).json()
        assert facets["stock"] == {"con_stock": 1, "sin_stock": 0, "sin_dato": 0, "anywhere": 1}

    def test_the_rotation_stays_the_whole_product_when_a_variant_of_its_publication_is_left_out(self, session, sold):
        """The variant shares MLA10 with its notebook: no publication is missing, but its part of the row is."""
        conn = session.connection()
        conn.execute(text("DELETE FROM ml_item_product_links WHERE producto_item_id = 101 OR item_id = 'MLA10'"))
        for variation_id, item in ((1, 100), (2, 101)):
            seed.add_variation(conn, "MLA10", variation_id, user_product_id=f"UP1{variation_id}")
            seed.add_link(conn, "MLA10", item, variation_id=variation_id)
        rate = stock_audit.read_rate(session)

        def rotation(**f):
            audit = stock_audit.build(session, PublicationFilter(**f), rate)
            stock_audit.add_sales(session, audit, False, datetime.now(timezone.utc).date())
            return next(stock_audit.rotation_out(r.whole) for r in audit.rows if r.product.item_id == 100)

        whole = rotation()
        assert whole["vendidas_30d"] == 2  # MLA10's sale, on the notebook and on its variant
        assert rotation(products=frozenset({100})) == whole

    def test_they_need_the_permissions_of_metricas(self, client, auditor) -> None:
        assert error(client, auditor, solo_con_ventas="true") == 403
        assert error(client, auditor, FACETS, ageing="over_60") == 403
        assert error(client, auditor, product_stock="anywhere") == 200

    def test_the_falling_markup_needs_the_profit_view(self, client, auditor, sold, db, rol_admin) -> None:
        assert error(client, auditor, alerts="margen_cayendo") == 403
        grant(db, rol_admin, GANANCIA)
        assert error(client, auditor, alerts="margen_cayendo") == 200

    @pytest.mark.parametrize("params", [{"ageing": "x"}, {"alerts": "x"}, {"alerts": "sin_costo"}])
    def test_a_wrong_value_is_422(self, client, auditor, sold, params) -> None:
        assert error(client, auditor, **params) == 422


class TestFind:
    def test_where_the_matches_sit_in_the_whole_table(self, client, auditor) -> None:
        params = {"nivel": "producto", "orden": "descripcion", "dir": "asc"}
        order = [r["product_item_id"] for r in audit(client, auditor, limit=200, **params)["rows"]]
        body = audit(client, auditor, find="C160", **params)
        assert body["find"] == {"total": 1, "matches": [{"index": order.index(NONE), "key": str(NONE)}]}
        assert body["rows"] == [] and body["total"] == len(order)

    def test_by_publication_and_by_variant(self, client, auditor) -> None:
        keys = lambda text: [m["key"] for m in audit(client, auditor, find=text)["find"]["matches"]]  # noqa: E731
        assert keys("MLA80") == [str(FULL)]
        assert keys("C101") == ["100"]  # the variant's row is its notebook's
        assert keys("C140") == [str(ERP)]  # no publication

    def test_it_keeps_the_filters(self, client, auditor) -> None:
        assert audit(client, auditor, find="C160", product_stock="anywhere")["find"]["total"] == 0

    def test_the_answer_is_bounded(self, client, auditor, monkeypatch) -> None:
        monkeypatch.setattr(ml_metricas, "FIND_MAX_MATCHES", 1)
        found = audit(client, auditor, find="Producto")["find"]
        assert found["total"] > 1 and len(found["matches"]) == 1

    @pytest.mark.parametrize("params", [{"find": " "}, {"find": "x", "nivel": "marca"}])
    def test_blank_text_or_a_grouped_table_is_422(self, client, auditor, params) -> None:
        assert error(client, auditor, **params) == 422

    def test_without_find_the_answer_has_none(self, client, auditor) -> None:
        assert "find" not in audit(client, auditor)
