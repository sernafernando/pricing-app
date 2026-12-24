"""auditoria-pcs B (owner, 2026-12-24: "sí, pero con badge"): a PC built from parts holds no stock of its own.

GBP derives its stock from its parts, so its row says how many can be built, apart, and that number is in no unit, value,
KPI, brand, count nor total. The parts are valued once, each in its own row; so are the bases, which have no catalog
row and get theirs here, only with a stock read lately.

Real Postgres, the invented world of `test_ml_publications_view_stock_audit` plus the products below."""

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
from app.services.erp_stock import STOCK_SENTINEL
from app.services.ml_daily_metrics import board
from app.services.ml_publications.view import stock_audit
from app.services.ml_publications.view.filters import PublicationFilter
from app.services.ml_publications.view.stock_audit import PC, PRODUCTO, Average, Group, Product, Row, Sales, Whole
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
    photo,
    product,
    publication,
    started,
)
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed

pytestmark = [pytest.mark.usefixtures("costo_si_lista", "no_split"), pytest.mark.postgres]

FACETS = f"{URL}/facets"
BUILT, BUILT_IN_FULL, NOT_BUILDABLE, WHOLE_PC, UNLIMITED_PC = 310, 311, 312, 313, 314
BASE, STALE_BASE, EMPTY_BASE = 300, 301, 302  # no catalog row: read today, ten days ago, today with none
MEMORY = 140  # the world's own: USD 10, 2 units
NOTHING = {"unidades": 0, "usd": None, "ars": None}
TEN_DAYS_AGO = datetime.now(timezone.utc) - timedelta(days=10)


def _base(conn, item: int, cost: float, stock: int, read_at: datetime) -> None:
    conn.execute(
        text(
            "INSERT INTO tb_item (comp_id, item_id, item_code, item_desc, cat_id, brand_id) "
            "VALUES (1, :i, :c, :d, 72, 9)"
        ),
        {"i": item, "c": f"BASE{item}", "d": f"Base armada {item}"},
    )
    conn.execute(
        text("INSERT INTO tb_item_cost_list (comp_id, coslis_id, item_id, coslis_price, curr_id) VALUES (1,1,:i,:p,2)"),
        {"i": item, "p": cost},
    )
    conn.execute(
        text("INSERT INTO stock_por_deposito (item_id, stor_id, stock, updated_at) VALUES (:i, 1, :s, :at)"),
        {"i": item, "s": stock, "at": read_at},
    )


def _fill(conn) -> None:
    fill(conn)
    now = datetime.now(timezone.utc)
    conn.execute(text("INSERT INTO tb_brand (comp_id, brand_id, brand_desc) VALUES (1, 9, 'Bases Demo')"))
    conn.execute(text("INSERT INTO tb_category (comp_id, cat_id, cat_desc) VALUES (1, 72, 'Armado')"))
    _base(conn, BASE, 60, 6, now)
    _base(conn, STALE_BASE, 100, 7, TEN_DAYS_AGO)
    _base(conn, EMPTY_BASE, 80, 0, now)
    product(conn, BUILT, 500, "USD", 6, 47)
    product(conn, BUILT_IN_FULL, 400, "USD", 3, 47)
    product(conn, NOT_BUILDABLE, 450, "USD", -7, 47)
    product(conn, WHOLE_PC, 700, "USD", 2, 47)
    product(conn, UNLIMITED_PC, 700, "USD", STOCK_SENTINEL, 47)
    combo(conn, BUILT, (BASE, 1), (MEMORY, 1))
    combo(conn, BUILT_IN_FULL, (STALE_BASE, 1), (MEMORY, 1))
    combo(conn, NOT_BUILDABLE, (EMPTY_BASE, 1), (MEMORY, 1))
    combo(conn, UNLIMITED_PC, (BASE, 1))
    for item in (BUILT_IN_FULL, NOT_BUILDABLE):
        publication(conn, f"MLA{item}", item, f"UP{item}")
    seed.add_stock(conn, f"UP{BUILT_IN_FULL}", full=2, own=0)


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


class TestBuiltPcs:
    def test_the_row_says_how_many_can_be_built_and_holds_no_erp_stock(self, client, auditor) -> None:
        row = rows(client, auditor)[BUILT]
        assert (row["tipo"], row["buildable"], row["erp_sin_dato"]) == ("pc", 6, False)
        assert row["erp"] == NOTHING and row["total"] == NOTHING

    def test_its_full_units_are_built_already_and_count(self, client, auditor) -> None:
        row = rows(client, auditor)[BUILT_IN_FULL]
        assert row["buildable"] == 3 and row["erp"] == NOTHING
        assert row["total"] == row["full"] == {"unidades": 2, "usd": 800.0, "ars": 800_000.0}

    def test_a_negative_one_reads_zero_and_an_unlimited_one_is_unknown(self, client, auditor) -> None:
        found = rows(client, auditor)
        assert found[NOT_BUILDABLE]["buildable"] == 0 and found[NOT_BUILDABLE]["erp_sin_dato"] is False
        assert UNLIMITED_PC in found and found[UNLIMITED_PC]["buildable"] is None
        assert found[UNLIMITED_PC]["erp_sin_dato"] is True

    def test_a_pc_that_is_no_combo_and_a_part_keep_their_stock(self, client, auditor) -> None:
        found = rows(client, auditor)
        assert found[WHOLE_PC]["erp"] == {"unidades": 2, "usd": 1400.0, "ars": 1_400_000.0}
        assert found[MEMORY]["erp"] == {"unidades": 2, "usd": 20.0, "ars": 20_000.0}
        assert found[WHOLE_PC]["buildable"] is None and found[MEMORY]["buildable"] is None

    def test_the_kpis_the_brands_and_the_categories_add_the_rows_without_it(self, client, auditor) -> None:
        body = audit(client, auditor, limit=200)
        kpis = body["kpis"]
        # notebooks 5 x 1000, mice 100 x 2, memory 2 x 10, the whole PC 2 x 700, the base 6 x 60
        assert kpis["erp"] == {"unidades": 115, "usd": 6980.0, "ars": 6_980_000.0}
        assert kpis["erp"]["usd"] == sum(r["erp"]["usd"] or 0 for r in body["rows"])
        for level in ("marca", "categoria"):
            groups = audit(client, auditor, nivel=level, limit=200)["rows"]
            assert sum(g["erp"]["unidades"] for g in groups) == 115
            assert sum(g["total"]["usd"] or 0 for g in groups) == kpis["total"]["usd"]

    def test_with_nothing_but_buildable_it_is_no_stock_without_a_publication(self, client, auditor) -> None:
        body = audit(client, auditor, limit=200)
        idle = {
            r["product_item_id"] for r in body["rows"] if r["total"]["unidades"] > 0 and not r["publicacion_activa"]
        }
        assert BUILT not in idle and body["kpis"]["productos_sin_publicacion_activa"] == len(idle)

    def test_the_stock_options_and_their_counts(self, client, auditor) -> None:
        assert {BUILT, BUILT_IN_FULL, NOT_BUILDABLE} <= rows(client, auditor, product_stock="sin_stock").keys()
        assert not {BUILT, BUILT_IN_FULL} & rows(client, auditor, product_stock="con_stock").keys()
        anywhere = rows(client, auditor, product_stock="anywhere")
        assert BUILT_IN_FULL in anywhere and BUILT not in anywhere
        counts = client.get(FACETS, headers=auditor).json()["stock"]
        assert counts == {name: len(rows(client, auditor, product_stock=name)) for name in counts}

    def test_metricas_own_stock_option_does_not_change(self, session) -> None:
        assert BUILT not in stock_audit.stocked_products(session, PublicationFilter())
        assert BUILT in stock_audit.stocked_products(session, PublicationFilter(), buildable=True)

    def test_the_excel_says_it_in_its_own_column_and_adds_it_nowhere(self, client, auditor) -> None:
        response = client.get(f"{URL}/export", headers=auditor)
        assert response.status_code == 200
        header, *lines = [
            [c.value for c in line] for line in load_workbook(BytesIO(response.content)).active.iter_rows()
        ]
        found = {line[header.index("Código")]: dict(zip(header, line)) for line in lines}
        stock = ("Stock ERP", "Stock Full", "Stock total", "Valor ERP USD", "Valor total USD", "Se pueden armar")
        assert [found[f"C{BUILT}"][c] for c in stock] == [None, 0, None, None, None, 6]
        assert [found[f"C{BUILT_IN_FULL}"][c] for c in stock] == [None, 2, 2, None, 800, 3]
        assert [found[f"C{WHOLE_PC}"][c] for c in stock] == [2, 0, 2, 1400, 1400, None]
        assert [found[f"BASE{BASE}"][c] for c in stock] == [6, 0, 6, 360, 360, None]
        assert found[f"BASE{BASE}"]["Costo SI"] == 60


class TestBases:
    def test_a_base_read_lately_has_its_row_and_its_value_once(self, client, auditor) -> None:
        row = rows(client, auditor)[BASE]
        assert (row["codigo"], row["descripcion"], row["marca"]) == ("BASE300", "Base armada 300", "Bases Demo")
        assert row["erp"] == {"unidades": 6, "usd": 360.0, "ars": 360_000.0}
        assert row["tipo"] == "producto" and row["buildable"] is None and row["stale_stock_at"] is None

    def test_an_old_stock_is_unknown_never_shown_as_todays(self, client, auditor) -> None:
        row = rows(client, auditor)[STALE_BASE]
        assert row["erp_sin_dato"] is True and row["erp"] == NOTHING
        assert datetime.fromisoformat(row["stale_stock_at"]) == TEN_DAYS_AGO

    def test_one_gbp_does_not_control_says_so_and_one_without_cost_has_no_value(self, client, auditor, pg) -> None:
        with pg.begin() as conn:
            conn.execute(
                text("UPDATE stock_por_deposito SET stock = :s WHERE item_id = :i"), {"s": STOCK_SENTINEL, "i": BASE}
            )
            conn.execute(text("UPDATE stock_por_deposito SET stock = 4 WHERE item_id = :i"), {"i": EMPTY_BASE})
            conn.execute(text("DELETE FROM tb_item_cost_list WHERE item_id = :i"), {"i": EMPTY_BASE})
        found = rows(client, auditor)
        assert found[BASE]["erp_sin_dato"] is True and found[BASE]["unlimited_stock"] == STOCK_SENTINEL
        assert found[EMPTY_BASE]["sin_costo"] is True
        assert found[EMPTY_BASE]["erp"] == {"unidades": 4, "usd": None, "ars": None}

    def test_one_without_stock_has_no_row(self, client, auditor) -> None:
        assert EMPTY_BASE not in rows(client, auditor)

    def test_it_is_in_its_brand_and_category(self, client, auditor) -> None:
        for level, name in (("marca", "Bases Demo"), ("categoria", "Armado")):
            groups = {g["descripcion"]: g for g in audit(client, auditor, nivel=level, limit=200)["rows"]}
            assert groups[name]["erp"]["usd"] == 360.0 and groups[name]["productos"] == 2

    @pytest.mark.parametrize(
        "params, listed",
        [
            ({"marcas": "bases demo"}, True),
            ({"marcas": "Marca"}, False),
            ({"categorias": "Armado"}, True),
            ({"q": "armada 300"}, True),
            ({"q": "otra cosa"}, False),
            ({"product_stock": "con_stock"}, True),
            ({"product_stock": "sin_dato"}, False),
            ({"estado": "active"}, False),
            ({"nuevos_ultimos_7_dias": "true"}, False),
        ],
    )
    def test_the_filters_reach_it(self, client, auditor, params, listed) -> None:
        assert (BASE in rows(client, auditor, **params)) is listed

    def test_the_search_in_the_table_finds_its_row(self, client, auditor) -> None:
        listed = [r["product_item_id"] for r in audit(client, auditor, limit=200)["rows"]]
        found = audit(client, auditor, find="armada 300", limit=200)["find"]
        assert found["matches"] == [{"index": listed.index(BASE), "key": str(BASE)}]

    def test_the_daily_photos_do_not_have_it_so_its_stock_now_stands_in(self, client, auditor, session) -> None:
        photo(session, board.today_business(), p140=(4, 0))
        rows = stock_audit.build(session, PublicationFilter(), stock_audit.read_rate(session)).rows
        stock_audit._add_averages(session, rows, board.today_business())
        found = {r.product.item_id: r.average for r in rows}
        assert found[BASE] == Average(6.0, 0, 6.0, 0.0) and found[MEMORY] == Average(4.0, 1, 4.0, 0.0)

    def test_metricas_rotation_still_shows_a_pc_that_can_be_built(self, session) -> None:
        found = stock_audit.rotation_by_product(session, [BUILT], board.today_business())
        assert found[BUILT]["stock_actual"] == 6 and found[BUILT]["cobertura_infinita"] is True

    def test_the_old_one_is_in_sin_dato(self, client, auditor) -> None:
        assert STALE_BASE in rows(client, auditor, product_stock="sin_dato")


HIDDEN_PART, INACTIVE_PART, HIDDEN_ALONE, HIDDEN_KIT_PART, HIDDEN_EMPTY, KIT = 320, 321, 322, 323, 324, 325


class TestPartsNotForSale:
    """A PC's stock adds nothing, so whatever part of one has stock has its row: also the parts the sale lists leave
    out, inactive or hidden by their category (owner's rule, 2026-12-24)."""

    @pytest.fixture(autouse=True)
    def parts(self, auditor, pg) -> None:
        with pg.begin() as conn:
            for item, stock in ((HIDDEN_PART, 13), (INACTIVE_PART, 4), (HIDDEN_ALONE, 5), (HIDDEN_KIT_PART, 5)):
                product(conn, item, 20, "USD", stock, 60)
            product(conn, HIDDEN_EMPTY, 20, "USD", 0, 60)
            product(conn, KIT, 90, "USD", 0, 57)
            conn.execute(
                text("UPDATE productos_erp SET oculto_por_categoria = true WHERE item_id = ANY(:ids)"),
                {"ids": [HIDDEN_PART, HIDDEN_ALONE, HIDDEN_KIT_PART, HIDDEN_EMPTY]},
            )
            conn.execute(text("UPDATE productos_erp SET activo = false WHERE item_id = :i"), {"i": INACTIVE_PART})
            for pc in (BUILT, BUILT_IN_FULL):  # two PCs share the hidden one
                conn.execute(
                    text(
                        "INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (:p, :i, 1)"
                    ),
                    {"p": pc, "i": HIDDEN_PART},
                )
            combo(conn, NOT_BUILDABLE, (INACTIVE_PART, 1), (HIDDEN_EMPTY, 1))
            combo(conn, KIT, (HIDDEN_KIT_PART, 1), (MEMORY, 1))

    def test_each_has_its_row_marked_and_its_value_once(self, client, auditor) -> None:
        body = audit(client, auditor, limit=200)
        found = {r["product_item_id"]: r for r in body["rows"]}
        assert [r["product_item_id"] for r in body["rows"]].count(HIDDEN_PART) == 1
        assert found[HIDDEN_PART]["erp"] == {"unidades": 13, "usd": 260.0, "ars": 260_000.0}
        assert found[INACTIVE_PART]["erp"] == {"unidades": 4, "usd": 80.0, "ars": 80_000.0}
        assert found[HIDDEN_PART]["not_for_sale"] is True and found[INACTIVE_PART]["not_for_sale"] is True
        assert found[MEMORY]["not_for_sale"] is False and found[BASE]["not_for_sale"] is False
        # the world's 115 units and USD 6,980, plus these two
        assert body["kpis"]["erp"] == {"unidades": 132, "usd": 7320.0, "ars": 7_320_000.0}

    def test_what_is_no_part_of_a_pc_or_has_no_stock_is_still_left_out(self, client, auditor) -> None:
        assert not {HIDDEN_ALONE, HIDDEN_KIT_PART, HIDDEN_EMPTY} & rows(client, auditor).keys()

    def test_the_filters_and_their_counts_have_it(self, client, auditor) -> None:
        assert HIDDEN_PART in rows(client, auditor, product_stock="con_stock")
        assert HIDDEN_PART in rows(client, auditor, q=f"C{HIDDEN_PART}")
        assert HIDDEN_PART not in rows(client, auditor, estado="active")
        counts = client.get(FACETS, headers=auditor).json()["stock"]
        assert counts == {name: len(rows(client, auditor, product_stock=name)) for name in counts}

    def test_the_products_offered_to_publish_do_not_have_it(self, client, auditor, db, rol_admin) -> None:
        grant(db, rol_admin, "productos.ver")
        response = client.get("/api/ml-publications/view/products", headers=auditor, params={"con_mla": "false"})
        assert response.status_code == 200, response.text
        assert f'"item_id":{HIDDEN_PART},' not in response.text.replace(" ", "")

    def test_a_part_with_no_catalog_row_that_is_no_base_is_treated_as_one(self, client, auditor, pg) -> None:
        with pg.begin() as conn:
            _base(conn, 330, 23, 91, TEN_DAYS_AGO)
            conn.execute(text("UPDATE tb_item SET item_code = 'GABINETE' WHERE item_id = 330"))
            conn.execute(
                text("INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (:p, 330, 1)"),
                {"p": BUILT},
            )
        row = rows(client, auditor)[330]
        assert row["codigo"] == "GABINETE" and row["erp_sin_dato"] is True and row["erp"] == NOTHING
        with pg.begin() as conn:
            conn.execute(text("UPDATE stock_por_deposito SET updated_at = now() WHERE item_id = 330"))
        assert rows(client, auditor)[330]["erp"] == {"unidades": 91, "usd": 2093.0, "ars": 2_093_000.0}


def _row(kind: str, item: int, *, erp: int, full: int, sold: int, sold_full: int) -> Row:
    """A row with `erp` units (buildable ones for a PC) and `full`, and its 30 days' sales."""
    r = Row(Product(item, None, None, None, erp, None, "USD"), kind)
    if kind != PC:
        r.erp.add(erp, None, None)
    r.full.add(full, None, None)
    r.sales = Sales(units_30d=Decimal(sold), full_30d=Decimal(sold_full), any_board_row=True)
    r.average = Average(float(erp + full), 0, float(erp), float(full))
    r.whole = Whole(r.sales, r.stock_now, r.average, r.stock_erp, r.stock_full)
    return r


class TestCoverage:
    def test_a_pcs_own_coverage_is_still_what_can_be_built_over_its_sales(self) -> None:
        out = stock_audit.rotation_out(stock_audit.whole_of(_row(PC, 1, erp=10, full=0, sold=30, sold_full=0)))
        assert (out["stock_actual"], out["dias_cobertura"], out["rotacion"]) == (10, 10.0, 3.0)

    def test_a_brands_coverage_leaves_out_what_can_be_built_and_what_was_built_and_sold(self) -> None:
        pc = _row(PC, 1, erp=10, full=5, sold=40, sold_full=10)
        plain = _row(PRODUCTO, 2, erp=20, full=0, sold=30, sold_full=0)
        g = Group("marca", "M", None, "M", [pc, plain])
        out = stock_audit.rotation_out(g.whole)
        # stock 5 in Full + 20; sold 10 from Full + 30: the PC's other 30 were built from its parts' stock
        assert (out["stock_actual"], out["vendidas_30d"], out["stock_promedio"]) == (25, 40, 25.0)
        assert out["dias_cobertura"] == 18.8 and out["rotacion"] == 1.6
        assert out["por_origen"]["erp"]["dias_cobertura"] == 20.0
        assert out["por_origen"]["full"]["dias_cobertura"] == 15.0
        assert g.sales.units_30d == 70  # the sales shown are every one
