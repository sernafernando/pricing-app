"""A product on sale with stock whose publications are ALL deleted in ML has its row in the Auditoría de stock.

It was neither published (the audit lists no deleted publication) nor "without MLA" (its links are still there), so its
stock was in no row nor total (gbs, 2026-12-24: 6 products, 84 units).

So has the stock of GBP's PRODUCCIÓN category, which the sale lists hide, with its mark (owner, 2026-12-24: "sí, pero
que aparezcan con algo que es de producción"). Real Postgres, invented data."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.erp_stock import STOCK_SENTINEL
from app.services.ml_publications.view.filters import PublicationFilter, T, product_select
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

GONE = datetime(2026, 12, 1, tzinfo=timezone.utc)
MARKED, VANISHED, GHOST, GONE_VARIATION = 401, 402, 403, 404  # the ways a publication stops being there
ONE_LEFT, EMPTY, PACK, HIDDEN = 405, 406, 407, 408
PRODUCTION, PRODUCTION_PART, PRODUCTION_UNLIMITED, PRODUCTION_OFF, SERVICE, TO_FILE = 410, 411, 412, 413, 414, 415
LOST = {MARKED, VANISHED, GHOST, GONE_VARIATION}


def _fill(conn) -> None:
    fill(conn)
    for item in (*sorted(LOST), ONE_LEFT, PACK, HIDDEN):
        product(conn, item, 10, "USD", 3, 60)
    product(conn, EMPTY, 10, "USD", 0, 60)
    combo(conn, PACK, (EMPTY, 2))
    conn.execute(text("UPDATE productos_erp SET oculto_por_categoria = true WHERE item_id = :i"), {"i": HIDDEN})
    for item in (MARKED, ONE_LEFT, EMPTY, PACK, HIDDEN):
        seed.add_item(conn, f"MLA{item}", status="closed", sub_status=["deleted"], listing_type_id="gold_special")
        seed.add_link(conn, f"MLA{item}", item)
    seed.add_item(conn, "MLA4010", status="inactive", sub_status=["deleted"], listing_type_id="gold_special")
    seed.add_link(conn, "MLA4010", MARKED)  # two deleted ones: still one row
    seed.add_item(conn, "MLA402", status="active", gone_at=GONE, listing_type_id="gold_special")
    seed.add_link(conn, "MLA402", VANISHED)
    seed.add_item(conn, "MLA403", status="active", never_existed=True, listing_type_id="gold_special")
    seed.add_link(conn, "MLA403", GHOST)
    seed.add_item(conn, "MLA404", status="active", listing_type_id="gold_special")
    seed.add_variation(conn, "MLA404", 4041, gone_at=GONE)
    seed.add_link(conn, "MLA404", GONE_VARIATION, variation_id=4041)
    for item, category in ((PRODUCTION, 72), (PRODUCTION_PART, 72), (PRODUCTION_OFF, 72), (SERVICE, 67), (TO_FILE, 1)):
        product(conn, item, 20, "USD", 7, category)
    product(conn, PRODUCTION_UNLIMITED, 20, "USD", STOCK_SENTINEL, 72)
    conn.execute(
        text(
            "UPDATE productos_erp SET oculto_por_categoria = true WHERE item_id IN "
            "(SELECT item_id FROM tb_item WHERE cat_id IN (1, 67, 72))"
        )
    )
    conn.execute(text("UPDATE productos_erp SET activo = false WHERE item_id = :i"), {"i": PRODUCTION_OFF})
    combo(conn, 130, (PRODUCTION_PART, 1))
    publication(conn, "MLA4050", ONE_LEFT, "UP405", status="paused")


@pytest.fixture()
def auditor(client, pg, db, rol_admin, admin_auth_headers, started):
    seed_rows(pg, _fill)
    grant(db, rol_admin, PERMISO)
    return admin_auth_headers


def rows(client, headers, **params) -> dict[int, dict]:
    listed = audit(client, headers, limit=200, **params)["rows"]
    found = {r["product_item_id"]: r for r in listed}
    assert len(found) == len(listed)
    return found


@pytest.mark.parametrize("item", sorted(LOST))
def test_it_has_its_row_with_its_stock_and_no_publication(client, auditor, item) -> None:
    row = rows(client, auditor)[item]
    assert row["erp"] == row["total"] == {"unidades": 3, "usd": 30.0, "ars": 30_000.0}
    assert (row["publications_count"], row["publicacion_activa"]) == (0, False)
    assert not (row["not_published"] or row["banlisted"] or row["not_for_sale"])


def test_it_counts_as_stock_without_an_active_publication(client, auditor) -> None:
    body = audit(client, auditor, limit=200)
    idle = {r["product_item_id"]: r for r in body["rows"] if r["total"]["unidades"] > 0 and not r["publicacion_activa"]}
    assert LOST <= idle.keys()
    assert body["kpis"]["productos_sin_publicacion_activa"] == len(idle)
    assert body["kpis"]["valor_sin_publicacion_activa"]["usd"] == sum(r["total"]["usd"] or 0 for r in idle.values())
    assert body["kpis"]["erp"]["unidades"] == sum(r["erp"]["unidades"] for r in body["rows"])


def test_one_with_another_publication_keeps_its_row(client, auditor) -> None:
    row = rows(client, auditor)[ONE_LEFT]
    assert (row["erp"]["unidades"], row["publications_count"]) == (3, 1)


def test_without_stock_as_a_pack_or_not_for_sale_it_still_has_none(client, auditor) -> None:
    assert not {EMPTY, PACK, HIDDEN} & rows(client, auditor).keys()


def test_the_filters_and_the_counts_reach_it(client, auditor) -> None:
    assert LOST <= rows(client, auditor, product_stock="con_stock").keys()
    assert not LOST & rows(client, auditor, estado="active").keys()
    counts = client.get(f"{URL}/facets", headers=auditor).json()["stock"]
    assert counts == {name: len(rows(client, auditor, product_stock=name)) for name in counts}


def test_asking_for_the_deleted_ones_lists_it_once_by_its_publications(client, auditor) -> None:
    assert rows(client, auditor, estado="gone")[MARKED]["publications_count"] == 2


class TestProduction:
    def test_it_has_its_row_with_its_mark_and_adds_to_the_totals(self, client, auditor) -> None:
        body = audit(client, auditor, limit=200)
        row = {r["product_item_id"]: r for r in body["rows"]}[PRODUCTION]
        assert row["total"] == {"unidades": 7, "usd": 140.0, "ars": 140_000.0}
        assert (row["production"], row["not_for_sale"], row["not_published"]) == (True, False, False)
        assert body["kpis"]["erp"]["unidades"] == sum(r["erp"]["unidades"] for r in body["rows"])
        assert body["kpis"]["erp"]["usd"] == sum(r["erp"]["usd"] or 0 for r in body["rows"])

    def test_a_part_of_a_pc_says_both_and_any_other_product_neither(self, client, auditor) -> None:
        found = rows(client, auditor)
        assert (found[PRODUCTION_PART]["production"], found[PRODUCTION_PART]["not_for_sale"]) == (True, True)
        assert (found[MARKED]["production"], found[MARKED]["not_for_sale"]) == (False, False)

    def test_the_stock_gbp_does_not_control_adds_nothing(self, client, auditor) -> None:
        row = rows(client, auditor)[PRODUCTION_UNLIMITED]
        assert row["erp_sin_dato"] is True and row["total"]["unidades"] == 0 and row["production"] is True

    def test_the_other_hidden_categories_and_an_inactive_one_are_still_left_out(self, client, auditor) -> None:
        assert not {SERVICE, TO_FILE, PRODUCTION_OFF} & rows(client, auditor).keys()

    def test_the_products_offered_to_publish_do_not_have_it(self, pg, auditor) -> None:
        with Session(pg) as session:
            query = product_select(PublicationFilter(sin_mla=True), T.p.item_id)
            listed = {item for (item,) in session.execute(query)}
        assert 140 in listed and not {PRODUCTION, PRODUCTION_PART, PRODUCTION_UNLIMITED} & listed

    @pytest.mark.parametrize("change", ["DELETE FROM tb_item", "UPDATE tb_item SET cat_id = NULL"])
    def test_a_product_the_erp_gives_no_category_is_listed_without_the_mark(self, client, auditor, pg, change) -> None:
        with pg.begin() as conn:
            conn.execute(text(f"{change} WHERE item_id = :i"), {"i": MARKED})
        row = rows(client, auditor)[MARKED]
        assert row["production"] is False and row["erp"]["unidades"] == 3
