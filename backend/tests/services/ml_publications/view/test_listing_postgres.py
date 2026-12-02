"""P5.T2-T4: the list query of `/ml-publications/view/items` on Postgres (rows, filters, search, sorts, paging, facets).

Runs over the real store migrations in a throwaway schema (`env`: core, sub-resources, product links, quality,
stock locations, plus the `productos_erp` table built from the model). Rows are plain inserts (`seed.py`).
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.services.ml_publications.view import listing
from app.services.ml_publications.view.filters import FilterError, parse_filter
from tests.services.ml_publications.conftest import env, mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed

pytestmark = pytest.mark.postgres


STORES_DDL = (
    "CREATE TABLE ml_tiendas_oficiales (store_id bigint PRIMARY KEY, nombre varchar(100) NOT NULL, "
    "clave varchar(50), orden integer NOT NULL DEFAULT 0, activa boolean NOT NULL DEFAULT true)"
)


@pytest.fixture()
def conn(env):  # noqa: F811
    """An autocommit connection for seeding (the service reads through its own session), plus the display-name
    table of the official stores, which lives in the application database next to the store."""
    with env.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text(STORES_DDL))
        yield connection


@pytest.fixture()
def db(env, conn):  # noqa: F811
    session = sessionmaker(bind=env, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def run(db: Session, *, limit: int = 50, offset: int = 0, events: bool = True, orden=None, direction=None, **params):
    return listing.list_items(
        db, parse_filter(**params), listing.parse_sort(orden, direction), limit, offset, events=events
    )


def ids(page) -> list[str]:
    return [row["item_id"] for row in page.items]


class TestOneRowPerMla:
    def test_a_classic_item_with_four_variations_is_one_row_with_a_count_of_four(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", title="Zapatilla")
        for variation_id in (11, 12, 13, 14):
            seed.add_variation(conn, "MLA1", variation_id)
        seed.add_variation(conn, "MLA1", 15, gone_at=seed.NOW)  # a variation ML dropped is not counted
        seed.add_item(conn, "MLA2", title="Sin variaciones")
        page = run(db)
        by_id = {row["item_id"]: row for row in page.items}
        assert sorted(by_id) == ["MLA1", "MLA2"] and page.total == 2
        assert by_id["MLA1"]["variations_count"] == 4
        assert by_id["MLA2"]["variations_count"] == 0

    def test_two_items_of_the_same_family_are_two_rows(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", family_id=900, user_product_id="MLAU1", family_name="Familia")
        seed.add_item(conn, "MLA2", family_id=900, user_product_id="MLAU2", family_name="Familia")
        page = run(db)
        assert sorted(ids(page)) == ["MLA1", "MLA2"]
        assert {row["family_id"] for row in page.items} == {900}

    def test_the_row_carries_the_item_fields_the_screen_shows(self, conn, db) -> None:
        seed.add_item(
            conn,
            "MLA1",
            title="Router",
            thumbnail="http://t/1.jpg",
            permalink="http://p/1",
            status="active",
            sub_status=["out_of_stock"],
            listing_type_id="gold_pro",
            catalog_listing=True,
            catalog_product_id="MLA61813247",
            logistic_type="fulfillment",
            official_store_id=2645,
            brand="TP-Link",
            family_id=7,
            family_name="Archer",
            user_product_id="MLAU1",
            last_trigger_received_at=seed.NOW,
        )
        (row,) = run(db).items
        assert row["title"] == "Router" and row["thumbnail"] == "http://t/1.jpg" and row["permalink"] == "http://p/1"
        assert row["status"] == "active" and row["sub_status"] == ["out_of_stock"]
        assert row["listing_type_id"] == "gold_pro" and row["catalog_listing"] is True
        assert row["catalog_product_id"] == "MLA61813247"
        assert row["logistic_type"] == "fulfillment" and row["is_full"] is True
        assert row["official_store_id"] == 2645 and row["ml_brand"] == "TP-Link"
        assert (row["family_id"], row["family_name"], row["user_product_id"]) == (7, "Archer", "MLAU1")
        assert row["last_activity_at"] == seed.NOW
        assert row["gone"] is False

    def test_the_row_carries_the_publication_sku_with_the_link_rule_precedence(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", seller_sku="AX55-SKU", seller_custom_field="ARCHER-AX55")
        seed.add_item(conn, "MLA2", seller_sku="", seller_custom_field="3075")
        seed.add_item(conn, "MLA3")
        by_id = {row["item_id"]: row["seller_sku"] for row in run(db).items}
        assert by_id == {"MLA1": "AX55-SKU", "MLA2": "3075", "MLA3": None}

    @pytest.mark.parametrize(
        ("attribute", "custom_field", "expected"),
        [
            ("AX55-SKU", "ARCHER", "AX55-SKU"),
            ("", "3075", "3075"),
            ("   ", "3075", "3075"),  # blank counts as missing, like the link rule
            (None, "3075", "3075"),
            ("", "", None),
            ("   ", " ", None),
            (None, None, None),
        ],
    )
    def test_the_row_sku_is_exactly_the_link_rule_key(self, conn, db, attribute, custom_field, expected) -> None:
        from app.services.ml_publications.links import sku_key

        seed.add_item(conn, "MLA1", seller_sku=attribute, seller_custom_field=custom_field)
        (row,) = run(db).items
        assert row["seller_sku"] == sku_key(attribute, custom_field)[0] == expected

    def test_the_response_schema_keeps_the_sku(self, conn, db) -> None:
        from app.routers.ml_publications_view import ItemRowOut

        seed.add_item(conn, "MLA1", seller_sku="AX55-SKU")
        (row,) = run(db).items
        assert ItemRowOut.model_validate(row).model_dump()["seller_sku"] == "AX55-SKU"

    def test_is_full_is_false_for_any_other_logistic_type_and_for_none(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", logistic_type="cross_docking")
        seed.add_item(conn, "MLA2")
        assert {row["item_id"]: row["is_full"] for row in run(db).items} == {"MLA1": False, "MLA2": False}


class TestLinkedProduct:
    def test_an_unlinked_item_is_listed_with_null_product_columns(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", title="Sin evaluar")
        seed.add_item(conn, "MLA2", title="Sin producto")
        seed.add_link(conn, "MLA2", None, source="manual_none", match_status="no_product")
        page = run(db)
        by_id = {row["item_id"]: row["link"] for row in page.items}
        assert page.total == 2
        assert by_id["MLA1"] == {
            "state": "no_evaluado",
            "producto_item_id": None,
            "codigo": None,
            "descripcion": None,
            "marca": None,
        }
        assert by_id["MLA2"]["state"] == "sin_producto" and by_id["MLA2"]["descripcion"] is None

    def test_a_linked_item_carries_the_product_and_its_link_state(self, conn, db) -> None:
        seed.add_product(conn, 70, "7790001", "Router AC1200", marca="TP-Link", categoria="Redes")
        seed.add_product(conn, 71, "7790002", "Switch 8p", marca="TP-Link", categoria="Redes")
        seed.add_item(conn, "MLA1")
        seed.add_item(conn, "MLA2")
        seed.add_item(conn, "MLA3")
        seed.add_link(conn, "MLA1", 70)
        seed.add_link(conn, "MLA2", 71, source="manual")
        seed.add_link(conn, "MLA3", None, match_status="conflict")
        by_id = {row["item_id"]: row["link"] for row in run(db).items}
        assert by_id["MLA1"] == {
            "state": "auto",
            "producto_item_id": 70,
            "codigo": "7790001",
            "descripcion": "Router AC1200",
            "marca": "TP-Link",
        }
        assert by_id["MLA2"]["state"] == "manual" and by_id["MLA2"]["producto_item_id"] == 71
        assert by_id["MLA3"]["state"] == "conflicto" and by_id["MLA3"]["producto_item_id"] is None

    def test_only_the_item_level_link_counts(self, conn, db) -> None:
        seed.add_product(conn, 70, "7790001", "Router")
        seed.add_item(conn, "MLA1")
        seed.add_link(conn, "MLA1", 70, variation_id=11)  # a variation-level link is not the item's
        (row,) = run(db).items
        assert row["link"]["state"] == "no_evaluado" and row["link"]["codigo"] is None

    def test_a_link_to_a_vanished_product_is_still_one_row(self, conn, db) -> None:
        seed.add_item(conn, "MLA1")
        seed.add_link(conn, "MLA1", 999)  # productos_erp has no item 999: the link dangles
        page = run(db)
        assert ids(page) == ["MLA1"] and page.total == 1
        assert page.items[0]["link"]["codigo"] is None


class TestSkuDivergence:
    """`vinculo=sku_divergente` (publicaciones-ml-vinculo-mapa V2): automatic links whose seller SKU names another
    product than the linked one (`otro_producto`) or no single product (`sin_coincidencia`)."""

    @pytest.fixture()
    def rows(self, conn):
        seed.add_product(conn, 70, "MAP-70", "Router del mapa")
        seed.add_product(conn, 71, "SKU-71", "Switch del SKU")
        for item_id in ("MLA1", "MLA2", "MLA3", "MLA4", "MLA5", "MLA6", "MLA7"):
            seed.add_item(conn, item_id, seller_sku=f"SKU-{item_id}")
        linked = {"suggestion_status": "linked"}
        seed.add_link(conn, "MLA1", 70, **linked, suggested_producto_item_id=71)  # other product
        seed.add_link(conn, "MLA2", 70, suggestion_status="unmatched")  # SKU matches nothing
        seed.add_link(conn, "MLA3", 70, suggestion_status="conflict")  # SKU matches several
        seed.add_link(conn, "MLA4", 70, **linked, suggested_producto_item_id=70)  # agrees
        seed.add_link(conn, "MLA5", None, match_status="unmatched", suggestion_status="unmatched")  # not linked
        seed.add_link(conn, "MLA6", 70, source="manual", **linked, suggested_producto_item_id=71)  # manual
        seed.add_link(conn, "MLA7", 70)  # never evaluated against the SKU: no suggestion
        return conn

    def test_the_filter_lists_both_kinds_and_nothing_else(self, rows, db) -> None:
        assert sorted(ids(run(db, vinculo="sku_divergente"))) == ["MLA1", "MLA2", "MLA3"]

    def test_values_of_the_link_filter_are_ored(self, rows, db) -> None:
        assert sorted(ids(run(db, vinculo="sku_divergente,manual"))) == ["MLA1", "MLA2", "MLA3", "MLA6"]

    def test_a_divergent_row_carries_the_kind_and_the_product_its_sku_names(self, rows, db) -> None:
        by_id = {row["item_id"]: row for row in run(db).items}
        assert by_id["MLA1"]["sku_divergence"] == {
            "kind": "otro_producto",
            "producto_item_id": 71,
            "codigo": "SKU-71",
            "descripcion": "Switch del SKU",
        }
        assert by_id["MLA1"]["link"]["codigo"] == "MAP-70" and by_id["MLA1"]["seller_sku"] == "SKU-MLA1"
        for item_id in ("MLA2", "MLA3"):
            assert by_id[item_id]["sku_divergence"] == {
                "kind": "sin_coincidencia",
                "producto_item_id": None,
                "codigo": None,
                "descripcion": None,
            }

    def test_any_other_row_has_no_divergence(self, rows, db) -> None:
        by_id = {row["item_id"]: row for row in run(db).items}
        assert {i: by_id[i]["sku_divergence"] for i in ("MLA4", "MLA5", "MLA6", "MLA7")} == dict.fromkeys(
            ("MLA4", "MLA5", "MLA6", "MLA7")
        )

    def test_the_response_schema_keeps_the_divergence(self, rows, db) -> None:
        from app.routers.ml_publications_view import ItemRowOut

        by_id = {row["item_id"]: row for row in run(db).items}
        assert ItemRowOut.model_validate(by_id["MLA1"]).model_dump()["sku_divergence"]["kind"] == "otro_producto"
        assert ItemRowOut.model_validate(by_id["MLA4"]).model_dump()["sku_divergence"] is None

    def test_the_facet_counts_the_divergent_rows_beside_the_link_states(self, rows, db) -> None:
        link = listing.facets(db, parse_filter())["link"]
        assert link == {"auto": 5, "manual": 1, "sin_producto": 1, "sku_divergente": 3}
        assert link["sku_divergente"] == run(db, vinculo="sku_divergente").total

    def test_a_sku_that_matches_nothing_names_no_product_even_with_a_stale_suggestion(self, conn, db) -> None:
        seed.add_product(conn, 70, "MAP-70", "Router del mapa")
        seed.add_product(conn, 71, "SKU-71", "Switch del SKU")
        seed.add_item(conn, "MLA1", seller_sku="SKU-MLA1")
        # a suggestion that once matched product 71, then stopped matching: the stored id is stale
        seed.add_link(conn, "MLA1", 70, suggestion_status="unmatched", suggested_producto_item_id=71)
        (row,) = run(db).items
        assert row["sku_divergence"] == {
            "kind": "sin_coincidencia",
            "producto_item_id": None,
            "codigo": None,
            "descripcion": None,
        }

    def test_with_the_links_flag_off_nothing_is_evaluated_so_link_and_divergence_read_empty(self, conn, db) -> None:
        """`links.enabled` off: the store writes no link row (`store._evaluate_links`), and the divergence reads
        only the stored link row, exactly like `link` (status_block.FLAG_EFFECTS["links"])."""
        seed.add_product(conn, 71, "SKU-71", "Switch del SKU")
        seed.add_item(conn, "MLA1", seller_sku="SKU-71")
        (row,) = run(db).items
        assert row["link"]["state"] == "no_evaluado" and row["link"]["producto_item_id"] is None
        assert row["sku_divergence"] is None
        assert run(db, vinculo="sku_divergente").total == 0
        assert "sku_divergente" not in listing.facets(db, parse_filter())["link"]

    def test_the_facet_offers_no_divergence_when_there_is_none(self, conn, db) -> None:
        seed.add_item(conn, "MLA1")
        seed.add_link(conn, "MLA1", None, match_status="unmatched")
        assert listing.facets(db, parse_filter())["link"] == {"sin_producto": 1}


class TestErpStock:
    """The ERP stock of the linked product (depósito 1, as Productos shows it), apart from the ML stock block."""

    def test_a_linked_product_gives_its_erp_stock_and_a_real_zero_stays_zero(self, conn, db) -> None:
        seed.add_product(conn, 70, "A1", "Router", stock=7)
        seed.add_product(conn, 71, "B1", "Switch", stock=0)
        seed.add_item(conn, "MLA1", available_quantity=3)
        seed.add_item(conn, "MLA2")
        seed.add_link(conn, "MLA1", 70)
        seed.add_link(conn, "MLA2", 71, source="manual")
        by_id = {row["item_id"]: row for row in run(db).items}
        assert by_id["MLA1"]["erp_stock"] == {"quantity": 7}
        assert by_id["MLA1"]["stock"]["available"] == 3  # the ML stock stays its own block
        assert by_id["MLA2"]["erp_stock"] == {"quantity": 0}

    def test_without_a_linked_product_the_erp_stock_is_unknown_never_zero(self, conn, db) -> None:
        seed.add_product(conn, 70, "A1", "Router", stock=7)
        seed.add_item(conn, "MLA1")  # never evaluated
        seed.add_item(conn, "MLA2")
        seed.add_link(conn, "MLA2", None, source="manual_none", match_status="no_product")
        seed.add_item(conn, "MLA3")
        seed.add_link(conn, "MLA3", None, match_status="conflict")
        seed.add_item(conn, "MLA4")
        seed.add_link(conn, "MLA4", 999)  # dangling: the product vanished
        assert {row["item_id"]: row["erp_stock"] for row in run(db).items} == {
            item_id: {"quantity": None} for item_id in ("MLA1", "MLA2", "MLA3", "MLA4")
        }


class TestPrice:
    def test_a_sale_price_wins_over_the_item_price(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", price=1000)
        seed.add_sale_price(conn, "MLA1", 900, regular_amount=1000, promotion_type="deal", campaign_id="C1")
        (row,) = run(db).items
        assert row["price"] == {
            "amount": 900,
            "source": "sale_price",
            "regular_amount": 1000,
            "promotion_type": "deal",
            "campaign": "C1",
            "pricelist_id": None,
            "lista_nombre": None,
        }

    def test_without_a_sale_price_the_item_price_is_used(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", price=1000)
        (row,) = run(db).items
        assert row["price"]["amount"] == 1000 and row["price"]["source"] == "item_price"
        assert row["price"]["regular_amount"] is None

    def test_a_failed_or_gone_sale_price_row_is_ignored(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", price=1000)
        seed.add_sale_price(conn, "MLA1", 1, http_status=404)
        seed.add_item(conn, "MLA2", price=2000)
        seed.add_sale_price(conn, "MLA2", 2, gone_at=seed.NOW)
        assert {r["item_id"]: r["price"]["source"] for r in run(db).items} == {
            "MLA1": "item_price",
            "MLA2": "item_price",
        }

    def test_no_price_at_all_is_null_with_no_source(self, conn, db) -> None:
        seed.add_item(conn, "MLA1")
        (row,) = run(db).items
        assert row["price"]["amount"] is None and row["price"]["source"] is None


class TestStoreLabel:
    def test_the_label_is_the_configured_name_or_null(self, conn, db) -> None:
        conn.execute(text("INSERT INTO ml_tiendas_oficiales (store_id, nombre) VALUES (2645, 'TP-Link')"))
        seed.add_item(conn, "MLA1", official_store_id=2645)
        seed.add_item(conn, "MLA2", official_store_id=999)  # a store nobody named
        seed.add_item(conn, "MLA3")
        assert {row["item_id"]: row["store_label"] for row in run(db).items} == {
            "MLA1": "TP-Link",
            "MLA2": None,
            "MLA3": None,
        }


class TestStock:
    def test_full_stock_is_null_without_a_stock_row_never_zero(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", user_product_id="MLAU1", available_quantity=4)
        seed.add_item(conn, "MLA2", available_quantity=0)  # no user product at all
        by_id = {row["item_id"]: row["stock"] for row in run(db).items}
        assert by_id["MLA1"] == {"available": 4, "full": None, "own": None, "as_of": None}
        assert by_id["MLA2"] == {"available": 0, "full": None, "own": None, "as_of": None}

    def test_a_stock_row_gives_the_split_and_a_real_zero_stays_zero(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", user_product_id="MLAU1", available_quantity=9)
        seed.add_item(conn, "MLA2", user_product_id="MLAU2", available_quantity=0)
        seed.add_item(conn, "MLA3", user_product_id="MLAU3")
        seed.add_stock(conn, "MLAU1", full=6, own=3)
        seed.add_stock(conn, "MLAU2", full=0, own=0)
        seed.add_stock(conn, "MLAU3", full=None, own=None, ml_last_updated=None)  # no readable locations list
        by_id = {row["item_id"]: row["stock"] for row in run(db).items}
        assert by_id["MLA1"] == {"available": 9, "full": 6, "own": 3, "as_of": seed.NOW}
        assert (by_id["MLA2"]["full"], by_id["MLA2"]["own"]) == (0, 0)
        assert (by_id["MLA3"]["full"], by_id["MLA3"]["own"]) == (None, None)


class TestGone:
    def test_gone_items_are_hidden_by_default_and_never_existed_items_always(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", status="active")
        seed.add_item(conn, "MLA2", status="closed", gone_at=seed.NOW)
        seed.add_item(conn, "MLA3", never_existed=True)
        page = run(db)
        assert ids(page) == ["MLA1"] and page.total == 1
        assert ids(run(db, estado="gone")) == ["MLA2"]

    def test_a_gone_item_is_flagged_when_it_is_asked_for(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", status="active")
        seed.add_item(conn, "MLA2", status="closed", gone_at=seed.NOW)
        rows = {row["item_id"]: row for row in run(db, estado="active,gone").items}
        assert sorted(rows) == ["MLA1", "MLA2"]
        assert rows["MLA2"]["gone"] is True and rows["MLA2"]["gone_at"] == seed.NOW
        assert rows["MLA1"]["gone"] is False and rows["MLA1"]["gone_at"] is None

    def test_items_without_a_status_are_selected_and_excluded_by_their_own_token(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", status="active")
        seed.add_item(conn, "MLA2", status=None)
        seed.add_item(conn, "MLA3", status="closed")
        assert ids(run(db, estado="sin_estado")) == ["MLA2"]
        assert sorted(ids(run(db, estado="sin_estado,closed"))) == ["MLA2", "MLA3"]
        assert sorted(ids(run(db, estado_excluir="sin_estado"))) == ["MLA1", "MLA3"]
        assert sorted(ids(run(db, estado_excluir="sin_estado,closed"))) == ["MLA1"]

    def test_a_status_filter_on_its_own_does_not_bring_gone_items_back(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", status="closed")
        seed.add_item(conn, "MLA2", status="closed", gone_at=seed.NOW)
        assert ids(run(db, estado="closed")) == ["MLA1"]

    def test_an_item_ml_marks_deleted_only_in_sub_status_is_gone(self, conn, db) -> None:
        # ML keeps a deleted item as inactive/closed with "deleted" in sub_status and no gone_at of ours
        seed.add_item(conn, "MLA1", status="active")
        seed.add_item(conn, "MLA2", status="inactive", sub_status=["forbidden", "deleted"])
        seed.add_item(conn, "MLA3", status="closed", sub_status=["deleted", "paused_by_seller"])
        seed.add_item(conn, "MLA4", status="closed", sub_status=["expired"])
        page = run(db)
        assert sorted(ids(page)) == ["MLA1", "MLA4"] and page.total == 2
        assert sorted(ids(run(db, estado="gone"))) == ["MLA2", "MLA3"]
        assert ids(run(db, estado="inactive")) == []
        assert ids(run(db, estado="closed")) == ["MLA4"]
        assert sorted(ids(run(db, estado="closed,gone"))) == ["MLA2", "MLA3", "MLA4"]
        assert sorted(ids(run(db, estado="closed,gone", estado_excluir="gone"))) == ["MLA4"]
        rows = {row["item_id"]: row for row in run(db, estado="active,gone").items}
        assert rows["MLA2"]["gone"] is True and rows["MLA2"]["gone_at"] is None
        assert rows["MLA1"]["gone"] is False
        assert listing.facets(db, parse_filter())["status"] == {"active": 1, "closed": 1, "gone": 2}

    def test_never_existed_stays_out_even_when_gone_is_asked_for(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", gone_at=seed.NOW, never_existed=True)
        assert ids(run(db, estado="gone")) == []


class TestSearch:
    @pytest.fixture(autouse=True)
    def rows(self, conn) -> None:
        seed.add_product(conn, 70, "7790001234567", "Cámara Hikvision Domo", marca="Hikvision")
        seed.add_product(conn, 72, "KB-HDMI-2M", "Cable HDMI 2m", marca="Kabel")
        seed.add_item(conn, "MLA900100", title="Router Wifi AC1200", seller_sku="ARCHER-C6")
        seed.add_item(conn, "MLA900200", title="Switch 8 puertos", seller_custom_field="SW-08-GIGA")
        seed.add_item(conn, "MLA900300", title="Camara de seguridad")
        seed.add_link(conn, "MLA900300", 70)
        seed.add_item(conn, "MLA900400", title="Cable UTP 100% cobre_x")
        seed.add_item(conn, "MLA900500", title="Soporte universal")
        seed.add_variation(conn, "MLA900500", 1, seller_sku="SOP-VAR-AZUL")
        seed.add_item(conn, "MLA900600", title="Gone router", gone_at=seed.NOW)
        seed.add_item(conn, "MLA900700", title="Alargue")
        seed.add_link(conn, "MLA900700", 72)

    def test_title_is_case_insensitive_substring(self, db) -> None:
        assert ids(run(db, q="wifi ac12")) == ["MLA900100"]
        assert ids(run(db, q="ROUTER")) == ["MLA900100"]

    def test_an_mla_id_is_exact_and_case_insensitive(self, db) -> None:
        assert ids(run(db, q="mla900200")) == ["MLA900200"]
        assert ids(run(db, q="MLA9002")) == []  # a prefix of an id is not an id

    def test_digits_are_the_numeric_part_of_an_mla(self, db) -> None:
        assert ids(run(db, q="900300")) == ["MLA900300"]

    def test_seller_sku_and_seller_custom_field(self, db) -> None:
        assert ids(run(db, q="archer-c")) == ["MLA900100"]
        assert ids(run(db, q="sw-08")) == ["MLA900200"]

    def test_a_variation_sku_finds_its_item_once(self, db) -> None:
        assert ids(run(db, q="sop-var")) == ["MLA900500"]

    def test_the_linked_product_name_and_code(self, db) -> None:
        assert ids(run(db, q="hikvision domo")) == ["MLA900300"]
        assert ids(run(db, q="kb-hdmi")) == ["MLA900700"]  # a fragment of the code is a substring
        assert ids(run(db, q="hdmi 2M")) == ["MLA900700"]

    def test_an_ean_typed_in_full_is_an_exact_key_on_the_product_code(self, db) -> None:
        assert ids(run(db, q="7790001234567")) == ["MLA900300"]
        assert ids(run(db, q="779000123456")) == []  # digits-only is exact, not a prefix

    def test_like_wildcards_are_literal(self, db) -> None:
        assert ids(run(db, q="100%")) == ["MLA900400"]
        assert ids(run(db, q="cobre_x")) == ["MLA900400"]
        assert ids(run(db, q="cobre_y")) == []
        assert ids(run(db, q="%")) == ["MLA900400"]  # only the title that really holds a percent sign

    def test_codigo_and_ean_operators_are_exact_and_case_insensitive_on_the_product_code(self, db) -> None:
        assert ids(run(db, q="codigo:kb-hdmi-2m")) == ["MLA900700"]
        assert ids(run(db, q="ean:7790001234567")) == ["MLA900300"]
        assert ids(run(db, q="codigo:kb-hdmi")) == []  # exact, not a fragment

    def test_codigo_operator_upper_cases_like_the_database_on_letters_python_upper_cases_differently(
        self, conn, db
    ) -> None:
        # Python upper-cases "ß" to "SS"; Postgres keeps it. Upper-cased in Python, "codigo:straße-1" asked for
        # "STRASSE-1" and missed the very code typed.
        seed.add_product(conn, 73, "STRAßE-1", "Soporte")
        seed.add_item(conn, "MLA900800", title="Soporte de pared")
        seed.add_link(conn, "MLA900800", 73)
        assert ids(run(db, q="codigo:straße-1")) == ["MLA900800"]

    def test_marca_operator_is_the_exact_brand(self, db) -> None:
        assert ids(run(db, q="marca:hikvision")) == ["MLA900300"]
        assert ids(run(db, q="marca:hik")) == []

    def test_a_leading_asterisk_matches_the_end_of_title_name_brand_or_code(self, db) -> None:
        assert ids(run(db, q="*domo")) == ["MLA900300"]  # product name
        assert ids(run(db, q="*ac1200")) == ["MLA900100"]  # title
        assert ids(run(db, q="*bel")) == ["MLA900700"]  # brand
        assert ids(run(db, q="*-2m")) == ["MLA900700"]  # code
        assert ids(run(db, q="*router")) == []  # "Router Wifi AC1200" starts with it, does not end with it
        assert ids(run(db, q="*100%")) == []  # the wildcard is literal

    def test_desc_operator_is_a_folded_substring_of_the_product_description(self, db) -> None:
        assert ids(run(db, q="desc:hikvision-domo")) == ["MLA900300"]  # `-` and spaces folded away
        assert ids(run(db, q="descripcion:CABLEHDMI")) == ["MLA900700"]
        assert ids(run(db, q="desc:router")) == []  # the publication title is not the description
        assert ids(run(db, q="desc:100%")) == []  # the wildcard is literal

    def test_a_trailing_asterisk_matches_the_start_of_title_name_brand_or_code(self, db) -> None:
        assert ids(run(db, q="router*")) == ["MLA900100"]  # title
        assert ids(run(db, q="cámara hik*")) == ["MLA900300"]  # product name
        assert ids(run(db, q="kab*")) == ["MLA900700"]  # brand
        assert ids(run(db, q="kb-hd*")) == ["MLA900700"]  # code
        assert ids(run(db, q="ac1200*")) == []  # "Router Wifi AC1200" ends with it, does not start with it
        assert ids(run(db, q="100%*")) == []  # the wildcard is literal

    def test_plain_text_matches_the_brand_and_folds_dashes_and_spaces_on_the_product(self, db) -> None:
        assert ids(run(db, q="kabel")) == ["MLA900700"]  # brand
        assert ids(run(db, q="kbhdmi")) == ["MLA900700"]  # code without its dashes
        assert ids(run(db, q="cablehdmi")) == ["MLA900700"]  # name without its spaces
        assert ids(run(db, q="hik vision")) == ["MLA900300"]  # brand typed with a space
        # nothing left to fold: no product matches everything, only the fields that really hold a dash
        assert sorted(ids(run(db, q="-"))) == ["MLA900100", "MLA900200", "MLA900500", "MLA900700"]

    def test_mla_operator_is_the_exact_item_id(self, db) -> None:
        assert ids(run(db, q="mla:mla900200")) == ["MLA900200"]
        assert ids(run(db, q="mla:900200")) == []  # the id, not its digits: as Productos

    def test_a_promo_search_the_router_did_not_resolve_matches_nothing(self, db) -> None:
        # the MLAs of a promotion live in another database: unresolved, the search fails closed
        assert ids(run(db, q="promo:deal")) == []

    def test_no_match_is_an_empty_page_with_total_zero(self, db) -> None:
        page = run(db, q="inexistente")
        assert (page.items, page.total) == ([], 0)

    def test_the_search_does_not_bring_gone_items(self, db) -> None:
        assert ids(run(db, q="gone router")) == []
        assert ids(run(db, q="gone router", estado="gone")) == ["MLA900600"]


class TestFilters:
    @pytest.fixture(autouse=True)
    def rows(self, conn) -> None:
        seed.add_product(conn, 70, "A1", "Router", marca="TP-Link", categoria="Redes", subcategoria_id=5)
        seed.add_product(conn, 71, "B1", "Camara", marca="Hikvision", categoria="Video", subcategoria_id=6)
        seed.add_item(conn, "MLA1", status="active", official_store_id=1, family_id=10, listing_type_id="gold_special")
        seed.add_item(conn, "MLA2", status="paused", official_store_id=2, family_id=10, listing_type_id="gold_pro")
        seed.add_item(conn, "MLA3", status="active", official_store_id=2, catalog_listing=True)
        seed.add_item(conn, "MLA4", status="closed", logistic_type="fulfillment")
        seed.add_item(conn, "MLA5", status=None, available_quantity=0, user_product_id="MLAU5")
        seed.add_link(conn, "MLA1", 70)
        seed.add_link(conn, "MLA2", 71, source="manual")
        seed.add_link(conn, "MLA3", None, match_status="conflict")
        seed.add_stock(conn, "MLAU5", full=0, own=3)

    def test_values_of_one_filter_are_ored(self, db) -> None:
        assert sorted(ids(run(db, estado="active,paused"))) == ["MLA1", "MLA2", "MLA3"]
        assert sorted(ids(run(db, tiendas="1,2"))) == ["MLA1", "MLA2", "MLA3"]

    def test_different_filters_are_anded(self, db) -> None:
        assert ids(run(db, tiendas="2", estado="active")) == ["MLA3"]
        assert ids(run(db, tiendas="1,2", estado="active", tipo="catalogo")) == ["MLA3"]

    def test_status_exclude_keeps_the_rows_without_a_status(self, db) -> None:
        assert sorted(ids(run(db, estado_excluir="active,paused"))) == ["MLA4", "MLA5"]

    def test_no_store_matches_the_items_without_one_and_mixes_with_ids(self, db) -> None:
        assert sorted(ids(run(db, tiendas="none"))) == ["MLA4", "MLA5"]
        assert sorted(ids(run(db, tiendas="none,1"))) == ["MLA1", "MLA4", "MLA5"]

    def test_brand_category_and_subcategory_come_from_the_linked_product_ignoring_case(self, db) -> None:
        assert ids(run(db, marcas="tp-link")) == ["MLA1"]
        assert sorted(ids(run(db, marcas="TP-LINK,hikvision"))) == ["MLA1", "MLA2"]
        assert ids(run(db, categorias="video")) == ["MLA2"]
        assert ids(run(db, subcategorias="5")) == ["MLA1"]

    def test_family(self, db) -> None:
        assert sorted(ids(run(db, familia="10"))) == ["MLA1", "MLA2"]

    def test_listing_type_values_are_ored(self, db) -> None:
        assert ids(run(db, tipo="clasica")) == ["MLA1"]
        assert ids(run(db, tipo="premium")) == ["MLA2"]
        assert ids(run(db, tipo="full")) == ["MLA4"]
        assert sorted(ids(run(db, tipo="clasica,catalogo"))) == ["MLA1", "MLA3"]

    def test_link_state(self, db) -> None:
        assert ids(run(db, vinculo="auto")) == ["MLA1"]
        assert ids(run(db, vinculo="manual")) == ["MLA2"]
        assert ids(run(db, vinculo="conflicto")) == ["MLA3"]
        assert sorted(ids(run(db, vinculo="no_evaluado"))) == ["MLA4", "MLA5"]

    def test_stock_filters(self, db) -> None:
        assert ids(run(db, stock="sin_stock")) == ["MLA5"]
        assert ids(run(db, stock="full_sin_stock")) == ["MLA5"]

    def test_erp_without_stock_matches_linked_products_at_or_below_zero_only(self, conn, db) -> None:
        seed.add_product(conn, 80, "Z0", "Cero", stock=0)
        seed.add_product(conn, 81, "ZN", "Negativo", stock=-2)
        seed.add_product(conn, 82, "ZP", "Con stock", stock=4)
        for item_id, product_id in (("MLA6", 80), ("MLA7", 81), ("MLA8", 82)):
            seed.add_item(conn, item_id)
            seed.add_link(conn, item_id, product_id)
        # MLA1/MLA2 link products with no stock figure (unknown) and MLA3-MLA5 have no product: none of them match
        assert sorted(ids(run(db, stock="erp_sin_stock"))) == ["MLA6", "MLA7"]
        assert sorted(ids(run(db, stock="sin_stock,erp_sin_stock"))) == ["MLA5", "MLA6", "MLA7"]

    def test_the_retired_own_without_stock_filter_is_ignored(self, conn, db) -> None:
        # The "Sin stock propio" chip is gone (owner, 2026-11-10): an old link that carries it lists as if it did not.
        seed.add_item(conn, "MLA6", available_quantity=4, user_product_id="MLAU6")
        seed.add_stock(conn, "MLAU6", full=4, own=0)
        assert sorted(ids(run(db, stock="propio_sin_stock"))) == sorted(ids(run(db)))
        assert sorted(ids(run(db, stock="propio_sin_stock,full_sin_stock"))) == sorted(
            ids(run(db, stock="full_sin_stock"))
        )
        assert "propio_sin_stock" not in listing.facets(db, parse_filter())["stock"]

    def test_full_without_stock_does_not_match_an_item_with_no_stock_row(self, conn, db) -> None:
        seed.add_item(conn, "MLA6", available_quantity=3, user_product_id="MLAU6")  # no stock row: unknown, not zero
        assert "MLA6" not in ids(run(db, stock="full_sin_stock"))

    def test_the_event_filter_matches_items_with_such_an_event_since_the_given_time(self, conn, db) -> None:
        seed.add_event(conn, "MLA1", "price_changed", seed.real_hours_ago(2))
        seed.add_event(conn, "MLA2", "price_changed", seed.real_hours_ago(24 * 10))
        seed.add_event(conn, "MLA3", "status_paused", seed.real_hours_ago(1))
        seed.add_event(conn, "MLA1", "price_changed", seed.real_hours_ago(3))  # two events, still one row
        assert sorted(ids(run(db, evento="price_changed"))) == ["MLA1", "MLA2"]
        assert ids(run(db, evento="price_changed", evento_desde="7d")) == ["MLA1"]
        assert sorted(ids(run(db, evento="price_changed,status_paused", evento_desde="24h"))) == ["MLA1", "MLA3"]


class TestTreeNodeFilters:
    """P7a.T4: the filters a node of the Agrupado tree hands to `/items` for its leaves."""

    @pytest.fixture(autouse=True)
    def rows(self, conn) -> None:
        seed.add_product(conn, 70, "A1", "Router", marca="TP-Link", categoria="Redes", subcategoria_id=5)
        seed.add_product(conn, 71, "B1", "Camara", marca=" tp-link ", categoria="redes", subcategoria_id=6)
        seed.add_product(conn, 72, "C1", "Sin datos")
        seed.add_item(conn, "MLA1", family_id=900, family_name="F")
        seed.add_link(conn, "MLA1", 70)
        seed.add_item(conn, "MLA2")
        seed.add_link(conn, "MLA2", 71)
        seed.add_item(conn, "MLA3")  # no link at all
        seed.add_item(conn, "MLA4")
        seed.add_link(conn, "MLA4", None, match_status="no_product")
        seed.add_item(conn, "MLA5")
        seed.add_link(conn, "MLA5", 72)

    def test_producto_selects_the_publications_of_one_product(self, db) -> None:
        assert ids(run(db, producto="70")) == ["MLA1"]
        assert ids(run(db, producto="71")) == ["MLA2"]
        assert run(db, producto="999").total == 0  # a product that exists nowhere: empty because nothing links to it

    def test_sin_producto_selects_the_publications_with_no_product_whatever_the_reason(self, db) -> None:
        assert sorted(ids(run(db, sin_producto=True))) == ["MLA3", "MLA4"]

    def test_the_none_key_selects_the_rows_with_no_brand_category_or_subcategory(self, db) -> None:
        assert sorted(ids(run(db, marcas="__none__"))) == ["MLA3", "MLA4", "MLA5"]
        assert sorted(ids(run(db, categorias="__none__"))) == ["MLA3", "MLA4", "MLA5"]
        assert sorted(ids(run(db, subcategorias="__none__"))) == ["MLA3", "MLA4", "MLA5"]
        assert sorted(ids(run(db, marcas="__none__,TP-LINK"))) == ["MLA1", "MLA2", "MLA3", "MLA4", "MLA5"]
        assert sorted(ids(run(db, subcategorias="5,__none__"))) == ["MLA1", "MLA3", "MLA4", "MLA5"]

    def test_a_brand_matches_its_trimmed_upper_case_key_like_the_tree_builds_it(self, db) -> None:
        # " tp-link " (padded, lower case) and "TP-Link" are ONE tree node, `TP-LINK`: the filter finds both
        assert sorted(ids(run(db, marcas="TP-LINK"))) == ["MLA1", "MLA2"]
        assert sorted(ids(run(db, categorias="REDES"))) == ["MLA1", "MLA2"]

    def test_a_leaf_row_is_dict_equal_to_the_list_row(self, db) -> None:
        full = {row["item_id"]: row for row in run(db).items}
        leaf = run(db, producto="70", marcas="TP-LINK", categorias="REDES", subcategorias="5", familia="900")
        assert [row for row in leaf.items] == [full["MLA1"]]
        unlinked = run(db, sin_producto=True, marcas="__none__")
        assert {row["item_id"]: row for row in unlinked.items} == {k: full[k] for k in ("MLA3", "MLA4")}


class TestProductManagerFilter:
    @pytest.fixture(autouse=True)
    def rows(self, conn) -> None:
        conn.execute(
            text("CREATE TABLE marcas_pm (id serial PRIMARY KEY, marca text, categoria text, usuario_id integer)")
        )
        conn.execute(text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES ('tp-link', 'redes', 7)"))
        seed.add_product(conn, 70, "A1", "Router", marca="TP-Link", categoria="Redes")
        seed.add_product(conn, 71, "B1", "Camara", marca="TP-Link", categoria="Video")
        seed.add_item(conn, "MLA1")
        seed.add_item(conn, "MLA2")
        seed.add_item(conn, "MLA3")
        seed.add_link(conn, "MLA1", 70)
        seed.add_link(conn, "MLA2", 71)

    def test_a_pm_filters_by_the_marca_and_categoria_pairs_it_owns(self, db) -> None:
        assert ids(run(db, pms="7")) == ["MLA1"]

    def test_an_assignment_row_with_a_null_marca_or_categoria_is_ignored(self, conn, db) -> None:
        conn.execute(text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES (NULL, 'redes', 7)"))
        conn.execute(text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES ('tp-link', NULL, 7)"))
        assert ids(run(db, pms="7")) == ["MLA1"]  # the one complete pair still applies; the broken rows are skipped

    def test_a_padded_brand_or_category_is_the_same_pair_as_the_tree_node_it_sits_in(self, conn, db) -> None:
        # " tp-link " is the `TP-LINK` node of the tree (trimmed key), so the PM who owns TP-LINK / REDES owns it too
        seed.add_product(conn, 72, "C1", "Switch", marca=" tp-link ", categoria=" Redes")
        seed.add_item(conn, "MLA4")
        seed.add_link(conn, "MLA4", 72)
        assert sorted(ids(run(db, pms="7"))) == ["MLA1", "MLA4"]
        conn.execute(text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES (' Tenda ', 'redes ', 8)"))
        seed.add_product(conn, 73, "D1", "Antena", marca="TENDA", categoria="REDES")
        seed.add_item(conn, "MLA5")
        seed.add_link(conn, "MLA5", 73)
        assert ids(run(db, pms="8")) == ["MLA5"]  # a padded assignment row matches the trimmed key as well

    def test_a_name_that_python_and_postgres_upper_case_differently_still_matches_its_pair(self, conn, db) -> None:
        conn.execute(text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES ('Maßstab', 'Straße', 9)"))
        seed.add_product(conn, 74, "E1", "Masa", marca="Maßstab", categoria="Straße")
        seed.add_item(conn, "MLA6")
        seed.add_link(conn, "MLA6", 74)
        assert ids(run(db, pms="9")) == ["MLA6"]

    def test_a_pm_without_pairs_matches_nothing_never_everything(self, db) -> None:
        page = run(db, pms="99")
        assert (ids(page), page.total) == ([], 0)


class TestInvalidFilters:
    def test_the_event_filter_with_the_events_flag_off_is_refused(self, db) -> None:
        with pytest.raises(FilterError) as caught:
            listing.list_items(
                db, parse_filter(evento="price_changed"), listing.parse_sort(None, None), 50, 0, events=False
            )
        assert caught.value.field == "evento"


def test_the_cost_columns_are_not_even_selected_without_the_margin() -> None:
    def names(columns) -> set[str]:
        return {getattr(column, "key", None) or getattr(column, "name", None) for column in columns}

    assert not {"costo", "moneda_costo"} & names(listing.row_columns())
    assert {"costo", "moneda_costo"} <= names(listing.row_columns(cost=True))


class TestSorting:
    def test_the_default_is_recent_activity_newest_first_with_events_off(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", last_trigger_received_at=seed.hours_ago(5))
        seed.add_item(conn, "MLA2", last_trigger_received_at=seed.hours_ago(1))
        seed.add_item(conn, "MLA3", last_trigger_received_at=seed.hours_ago(3))
        page = run(db, events=False)
        assert ids(page) == ["MLA2", "MLA3", "MLA1"]
        assert all("last_event" not in row for row in page.items)

    @pytest.mark.parametrize(
        "direction, expected", [("desc", ["MLA2", "MLA1", "MLA3"]), ("asc", ["MLA1", "MLA2", "MLA3"])]
    )
    def test_an_item_without_activity_is_last_in_either_direction(self, conn, db, direction, expected) -> None:
        seed.add_item(conn, "MLA1", last_trigger_received_at=seed.hours_ago(5))
        seed.add_item(conn, "MLA2", last_trigger_received_at=seed.hours_ago(1))
        seed.add_item(conn, "MLA3")
        assert ids(run(db, orden="actividad", direction=direction)) == expected

    def test_price_orders_by_the_ml_price_sale_price_first_nulls_last(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", price=500)
        seed.add_item(conn, "MLA2", price=1000)
        seed.add_sale_price(conn, "MLA2", 300)  # the sale price wins: 300, not 1000
        seed.add_item(conn, "MLA3", price=700)
        seed.add_item(conn, "MLA4")
        assert ids(run(db, orden="precio", direction="asc")) == ["MLA2", "MLA1", "MLA3", "MLA4"]
        assert ids(run(db, orden="precio", direction="desc")) == ["MLA3", "MLA1", "MLA2", "MLA4"]

    def test_several_keys_each_with_its_direction_then_item_id(self, conn, db) -> None:
        for product_id, marca in ((70, "Zeta"), (71, "Acme")):
            seed.add_product(conn, product_id, f"C{product_id}", "P", marca=marca)
        for item_id, product_id, price in (("MLA1", 70, 500), ("MLA2", 71, 300), ("MLA3", 71, 900), ("MLA4", 70, 500)):
            seed.add_item(conn, item_id, price=price)
            seed.add_link(conn, item_id, product_id)
        assert ids(run(db, orden="marca,precio", direction="asc,desc")) == ["MLA3", "MLA2", "MLA1", "MLA4"]
        assert ids(run(db, orden="marca,precio")) == ["MLA2", "MLA3", "MLA1", "MLA4"]  # each key's own default
        # a key without a direction takes its default; equal on every key, item_id decides
        assert ids(run(db, orden="marca,precio", direction="desc")) == ["MLA1", "MLA4", "MLA2", "MLA3"]
        assert listing.ordered_keys(
            db, parse_filter(), listing.parse_sort("marca,precio", "asc,desc"), None, events=False
        ) == ["MLA3", "MLA2", "MLA1", "MLA4"]  # the export's keys, in the same order

    def test_codigo_and_brand_sort_ignore_case_and_put_publications_without_product_last(self, conn, db) -> None:
        for product_id, codigo, marca in ((70, "b-200", "tp-link"), (71, "A-100", "Zeta"), (72, "C-300", "Hikvision")):
            seed.add_product(conn, product_id, codigo, "P", marca=marca)
        for item_id, product_id in (("MLA1", 70), ("MLA2", 71), ("MLA3", 72)):
            seed.add_item(conn, item_id)
            seed.add_link(conn, item_id, product_id)
        seed.add_item(conn, "MLA4")  # no product
        assert ids(run(db, orden="codigo")) == ["MLA2", "MLA1", "MLA3", "MLA4"]  # ascending by default
        assert ids(run(db, orden="codigo", direction="desc")) == ["MLA3", "MLA1", "MLA2", "MLA4"]
        assert ids(run(db, orden="marca")) == ["MLA3", "MLA1", "MLA2", "MLA4"]

    def test_cost_sort_compares_in_pesos_at_the_latest_usd_rate_and_needs_the_margin(self, conn, db) -> None:
        seed.add_usd_rate(conn, 900.0, "2026-10-26")
        seed.add_usd_rate(conn, 1000.0, "2026-10-27")  # the latest wins
        for product_id, costo, moneda in ((70, 60000.0, "ARS"), (71, 50.0, "USD"), (72, 40000.0, "ARS")):
            seed.add_product(conn, product_id, f"C{product_id}", "P")
            seed.add_cost(conn, product_id, costo, moneda_costo=moneda)
        for item_id, product_id in (("MLA1", 70), ("MLA2", 71), ("MLA3", 72)):
            seed.add_item(conn, item_id)
            seed.add_link(conn, item_id, product_id)
        seed.add_item(conn, "MLA4")  # no product, no cost
        sort = listing.parse_sort("costo", None)

        def by_cost(direction=None) -> list[str]:
            page = listing.list_items(
                db, parse_filter(), listing.parse_sort("costo", direction), 50, 0, events=True, can_see_margin=True
            )
            return ids(page)

        # USD 50 at 1000 is 50000 pesos: between the two ARS costs, not the cheapest
        assert by_cost() == ["MLA3", "MLA2", "MLA1", "MLA4"]
        assert by_cost("desc") == ["MLA1", "MLA2", "MLA3", "MLA4"]
        with pytest.raises(FilterError) as raised:
            listing.list_items(db, parse_filter(), sort, 50, 0, events=True)
        assert raised.value.field == "orden"

    def test_without_a_usd_rate_usd_costs_follow_the_peso_costs_before_the_missing_ones(self, conn, db) -> None:
        """No USD rate on record: a USD cost cannot be compared with a peso cost, but it is still a cost. It goes
        after the peso costs, sorted by its dollar amount in the same direction, and before the rows with no cost."""
        seed.add_usd_rate(conn, 1000.0, "2026-10-27")  # builds the table; then no rate is left
        conn.execute(text("DELETE FROM tipo_cambio"))
        costs = ((70, 60000.0, "ARS"), (71, 50.0, "USD"), (72, 40000.0, "ARS"), (73, 80.0, "USD"), (74, None, "ARS"))
        for product_id, costo, moneda in costs:
            seed.add_product(conn, product_id, f"C{product_id}", "P")
            seed.add_cost(conn, product_id, costo, moneda_costo=moneda)
        for item_id, product_id in (("MLA1", 70), ("MLA2", 71), ("MLA3", 72), ("MLA6", 73), ("MLA5", 74)):
            seed.add_item(conn, item_id)
            seed.add_link(conn, item_id, product_id)
        seed.add_item(conn, "MLA4")  # no product, no cost

        def by_cost(direction=None) -> list[str]:
            page = listing.list_items(
                db, parse_filter(), listing.parse_sort("costo", direction), 50, 0, events=True, can_see_margin=True
            )
            return ids(page)

        assert by_cost() == ["MLA3", "MLA1", "MLA2", "MLA6", "MLA4", "MLA5"]
        assert by_cost("desc") == ["MLA1", "MLA3", "MLA6", "MLA2", "MLA4", "MLA5"]
        first = listing.list_items(
            db, parse_filter(), listing.parse_sort("costo", None), 3, 0, events=True, can_see_margin=True
        )
        second = listing.list_items(
            db, parse_filter(), listing.parse_sort("costo", None), 3, 3, events=True, can_see_margin=True
        )
        assert ids(first) + ids(second) == by_cost()  # the same order page by page

    def test_cost_as_a_later_key_keeps_its_usd_tie_break(self, conn, db) -> None:
        """`marca,costo` with no USD rate on record: within a brand, the peso costs first, then the USD costs by their
        dollar amount, then no cost -- as when the cost leads."""
        seed.add_usd_rate(conn, 1000.0, "2026-10-27")  # builds the table; then no rate is left
        conn.execute(text("DELETE FROM tipo_cambio"))
        costs = ((70, 80.0, "USD"), (71, 60000.0, "ARS"), (72, None, "ARS"), (73, 50.0, "USD"))
        for product_id, costo, moneda in costs:
            seed.add_product(conn, product_id, f"C{product_id}", "P", marca="Kabel")
            seed.add_cost(conn, product_id, costo, moneda_costo=moneda)
        for item_id, product_id in (("MLA1", 70), ("MLA2", 71), ("MLA3", 72), ("MLA4", 73)):
            seed.add_item(conn, item_id)
            seed.add_link(conn, item_id, product_id)

        def by(direction) -> list[str]:
            sort = listing.parse_sort("marca,costo", direction)
            return ids(listing.list_items(db, parse_filter(), sort, 50, 0, events=True, can_see_margin=True))

        assert by("asc,asc") == ["MLA2", "MLA4", "MLA1", "MLA3"]
        assert by("asc,desc") == ["MLA2", "MLA1", "MLA4", "MLA3"]

    @pytest.mark.parametrize(
        ("orden", "column"),
        [
            ("lista_clasica", "markup_calculado"),
            ("lista_rebate", "markup_rebate"),
            ("lista_oferta", "markup_oferta"),
            ("lista_web", "markup_web_real"),
        ],
    )
    def test_a_price_column_sorts_by_its_markup_like_productos_and_needs_the_margin(
        self, conn, db, orden, column
    ) -> None:
        # Productos sorts these headers by the stored markup of the list (`productos_listing`), not by the price
        seed.create_presence_tables(conn, with_pricing=True)
        conn.execute(text(seed.MARKUP_DDL))
        for product_id, markup in ((70, 12.5), (71, -3.0), (72, 40.0), (73, None)):
            seed.add_product(conn, product_id, f"C{product_id}", "P")
            seed.add_pricing(conn, product_id, **{column: markup})
        for item_id, product_id in (("MLA1", 70), ("MLA2", 71), ("MLA3", 72), ("MLA5", 73)):
            seed.add_item(conn, item_id)
            seed.add_link(conn, item_id, product_id)
        seed.add_item(conn, "MLA4")  # no product, no markup

        def by(direction=None) -> list[str]:
            sort = listing.parse_sort(orden, direction)
            return ids(listing.list_items(db, parse_filter(), sort, 50, 0, events=True, can_see_margin=True))

        assert by() == ["MLA2", "MLA1", "MLA3", "MLA4", "MLA5"]  # the worst markup first; none, last
        assert by("desc") == ["MLA3", "MLA1", "MLA2", "MLA4", "MLA5"]
        with pytest.raises(FilterError) as raised:
            listing.list_items(db, parse_filter(), listing.parse_sort(orden, None), 50, 0, events=True)
        assert raised.value.field == "orden"

    def test_a_price_markup_combines_with_other_keys(self, conn, db) -> None:
        seed.create_presence_tables(conn, with_pricing=True)
        conn.execute(text(seed.MARKUP_DDL))
        for product_id, marca, markup in ((70, "B", 5.0), (71, "A", 9.0), (72, "A", 1.0)):
            seed.add_product(conn, product_id, f"C{product_id}", "P", marca=marca)
            seed.add_pricing(conn, product_id, markup_calculado=markup)
        for item_id, product_id in (("MLA1", 70), ("MLA2", 71), ("MLA3", 72)):
            seed.add_item(conn, item_id)
            seed.add_link(conn, item_id, product_id)
        sort = listing.parse_sort("marca,lista_clasica", "asc,desc")
        page = listing.list_items(db, parse_filter(), sort, 50, 0, events=True, can_see_margin=True)
        assert ids(page) == ["MLA2", "MLA3", "MLA1"]

    def test_title_ignores_case_and_puts_missing_titles_last(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", title="banana")
        seed.add_item(conn, "MLA2", title="Apple")
        seed.add_item(conn, "MLA3", title="cherry")
        seed.add_item(conn, "MLA4")
        assert ids(run(db, orden="titulo", direction="asc")) == ["MLA2", "MLA1", "MLA3", "MLA4"]
        assert ids(run(db, orden="titulo", direction="desc")) == ["MLA3", "MLA1", "MLA2", "MLA4"]

    def test_erp_stock_is_highest_first_by_default_and_unknown_last_in_either_direction(self, conn, db) -> None:
        for product_id, stock in ((70, 5), (71, 0), (72, 9)):
            seed.add_product(conn, product_id, f"C{product_id}", "P", stock=stock)
        for item_id, product_id in (("MLA1", 70), ("MLA2", 71), ("MLA3", 72)):
            seed.add_item(conn, item_id)
            seed.add_link(conn, item_id, product_id)
        seed.add_item(conn, "MLA4")  # no product: unknown
        assert ids(run(db, orden="stock_erp")) == ["MLA3", "MLA1", "MLA2", "MLA4"]
        assert ids(run(db, orden="stock_erp", direction="asc")) == ["MLA2", "MLA1", "MLA3", "MLA4"]

    def test_full_stock_puts_unknown_last_and_a_real_zero_before_it(self, conn, db) -> None:
        for item_id, up, full in (("MLA1", "MLAU1", 5), ("MLA2", "MLAU2", 0), ("MLA3", "MLAU3", 9)):
            seed.add_item(conn, item_id, user_product_id=up)
            seed.add_stock(conn, up, full=full, own=0)
        seed.add_item(conn, "MLA4", user_product_id="MLAU4")  # no stock row: unknown
        assert ids(run(db, orden="stock_full", direction="desc")) == ["MLA3", "MLA1", "MLA2", "MLA4"]
        assert ids(run(db, orden="stock_full", direction="asc")) == ["MLA2", "MLA1", "MLA3", "MLA4"]

    def test_total_stock_is_erp_plus_full_highest_first_and_unknown_last(self, conn, db) -> None:
        # ERP 5 + Full 9 = 14; ERP 0 + no stock row = 0; no product + Full 3 = 3; nothing known: last.
        seed.add_product(conn, 70, "C70", "P", stock=5)
        seed.add_product(conn, 71, "C71", "P", stock=0)
        seed.add_item(conn, "MLA1", user_product_id="MLAU1")
        seed.add_stock(conn, "MLAU1", full=9, own=40)  # our own (published) quantity never counts
        seed.add_link(conn, "MLA1", 70)
        seed.add_item(conn, "MLA2")
        seed.add_link(conn, "MLA2", 71)
        seed.add_item(conn, "MLA3", user_product_id="MLAU3")
        seed.add_stock(conn, "MLAU3", full=3, own=0)
        seed.add_item(conn, "MLA4")
        assert ids(run(db, orden="stock_total")) == ["MLA1", "MLA3", "MLA2", "MLA4"]
        assert ids(run(db, orden="stock_total", direction="asc")) == ["MLA2", "MLA3", "MLA1", "MLA4"]
        totals = {row["item_id"]: row["stock_total"] for row in run(db).items}
        assert totals == {"MLA1": 14, "MLA2": 0, "MLA3": 3, "MLA4": None}

    def test_the_retired_own_stock_sort_is_ignored_with_its_direction(self, conn, db) -> None:
        # An old link still carries `orden=stock_propio`: it opens with the rest of its sort, never a 422.
        seed.add_item(conn, "MLA1", title="b")
        seed.add_item(conn, "MLA2", title="a")
        assert ids(run(db, orden="stock_propio,titulo", direction="desc,asc")) == ["MLA2", "MLA1"]
        assert listing.parse_sort("stock_propio", "desc") == listing.parse_sort(None, None)

    def test_updated_orders_by_the_ml_last_update_newest_first_by_default(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", ml_last_updated=seed.hours_ago(9))
        seed.add_item(conn, "MLA2", ml_last_updated=seed.hours_ago(2))
        seed.add_item(conn, "MLA3")
        assert ids(run(db, orden="actualizado")) == ["MLA2", "MLA1", "MLA3"]
        assert ids(run(db, orden="actualizado", direction="asc")) == ["MLA1", "MLA2", "MLA3"]

    def test_text_and_price_sorts_default_to_ascending(self, conn, db) -> None:
        seed.add_item(conn, "MLA1", title="b", price=2)
        seed.add_item(conn, "MLA2", title="a", price=9)
        assert ids(run(db, orden="titulo")) == ["MLA2", "MLA1"]
        assert ids(run(db, orden="precio")) == ["MLA1", "MLA2"]

    @pytest.mark.parametrize("params", [{"orden": "nope"}, {"dir": "sideways"}])
    def test_an_unknown_sort_or_direction_is_refused(self, params) -> None:
        with pytest.raises(FilterError):
            listing.parse_sort(params.get("orden"), params.get("dir"))

    def test_the_markup_sort_puts_the_worst_first_by_default(self) -> None:
        assert listing.parse_sort("markup", None) == listing.Sort("markup", descending=False)
        assert listing.parse_sort("markup", "desc") == listing.Sort("markup", descending=True)

    def test_the_markup_sort_without_the_margin_permission_is_refused_by_the_service_too(self, conn, db) -> None:
        seed.add_item(conn, "MLA1")
        with pytest.raises(FilterError) as refused:
            run(db, orden="markup")
        assert refused.value.field == "orden"


class TestListingKind:
    """Publicaciones ML lists publications Clásica first, then 3, 6, 9 and 12 cuotas (owner, 2026-11-02): each row
    carries its listing kind, and the `tipo` sort orders by it in SQL before LIMIT/OFFSET."""

    @pytest.fixture()
    def kinds(self, conn) -> None:
        for item_id, listing_type_id, tags, campaign, hours in (
            ("MLA1", "gold_pro", ["12x_campaign"], None, 1),
            ("MLA2", "gold_special", [], None, 2),
            ("MLA3", "gold_pro", [], None, 3),
            ("MLA4", "gold_pro", ["good_quality_thumbnail", "3x_campaign"], None, 4),
            ("MLA5", "gold_pro", [], "9x_campaign", 5),
            ("MLA6", "gold_special", ["pcj-co-funded"], None, 6),
            ("MLA7", "free", [], None, 7),
        ):
            seed.add_item(
                conn,
                item_id,
                listing_type_id=listing_type_id,
                tags=tags,
                installments_campaign=campaign,
                last_trigger_received_at=seed.hours_ago(hours),
            )

    def test_each_row_carries_its_listing_kind(self, kinds, db) -> None:
        assert {row["item_id"]: row["listing_kind"] for row in run(db).items} == {
            "MLA1": "cuotas_12",
            "MLA2": "clasica",
            "MLA3": "cuotas_6",
            "MLA4": "cuotas_3",
            "MLA5": "cuotas_9",
            "MLA6": "clasica_cofinanciada",
            "MLA7": "free",
        }

    def test_the_tipo_sort_pages_clasica_then_3_6_9_12_cuotas_with_the_activity_as_tiebreak(self, kinds, db) -> None:
        order = ["MLA2", "MLA6", "MLA4", "MLA3", "MLA5", "MLA1", "MLA7"]
        assert ids(run(db, orden="tipo,actividad")) == order
        assert ids(run(db, orden="tipo,actividad", limit=2, offset=2)) == order[2:4]

    def test_the_tipo_sort_descending_turns_the_known_kinds_around_and_keeps_another_type_last(self, kinds, db) -> None:
        order = ids(run(db, orden="tipo,actividad", direction="desc,desc"))
        assert order[:4] == ["MLA1", "MLA5", "MLA3", "MLA4"]
        assert order[-1] == "MLA7"

    def test_the_tipo_order_reads_the_listing_kind_once_in_either_direction(self) -> None:
        from sqlalchemy.dialects import postgresql

        for descending in (False, True):
            clauses = listing._column_order("tipo", descending)
            sql = " ".join(str(c.compile(dialect=postgresql.dialect())) for c in clauses)
            assert sql.count("array_position") <= 48, (descending, sql.count("array_position"))

    def test_the_tipo_sort_defaults_to_ascending(self) -> None:
        assert listing.parse_sort("tipo", None) == listing.Sort("tipo", descending=False)


class TestPaging:
    @pytest.fixture()
    def many(self, conn) -> None:
        for n in range(120):  # one shared activity time: the tie is broken by item_id only
            seed.add_item(conn, f"MLA{n:04d}", title="igual", last_trigger_received_at=seed.NOW)

    @pytest.mark.parametrize("orden", ["actividad", "titulo", "precio", "stock_full", "actualizado"])
    def test_equal_keys_page_without_repeats_or_skips(self, many, db, orden) -> None:
        pages = [ids(run(db, orden=orden, limit=50, offset=offset)) for offset in (0, 50, 100)]
        assert [len(p) for p in pages] == [50, 50, 20]
        flat = [item_id for page in pages for item_id in page]
        assert flat == sorted(flat) and len(set(flat)) == 120

    def test_the_last_page_holds_the_rest_and_the_total_is_the_filtered_set(self, many, db) -> None:
        page = run(db, limit=50, offset=100)
        assert len(page.items) == 20 and page.total == 120

    def test_a_page_beyond_the_end_is_empty_with_the_total_intact(self, many, db) -> None:
        page = run(db, limit=50, offset=99 * 50)
        assert page.items == [] and page.total == 120

    def test_the_total_follows_the_filter_not_the_page(self, conn, many, db) -> None:
        seed.add_item(conn, "MLAX", title="distinto")
        page = run(db, q="distinto", limit=1)
        assert ids(page) == ["MLAX"] and page.total == 1


class TestFacets:
    @pytest.fixture(autouse=True)
    def rows(self, conn) -> None:
        seed.add_product(conn, 70, "A1", "Router", marca="TP-Link")
        seed.add_product(conn, 71, "B1", "Camara", marca="Hikvision")
        seed.add_item(conn, "MLA1", status="active", official_store_id=1, listing_type_id="gold_special")
        seed.add_item(conn, "MLA2", status="active", official_store_id=2, listing_type_id="gold_pro")
        seed.add_item(conn, "MLA3", status="paused", official_store_id=2, logistic_type="fulfillment")
        seed.add_item(conn, "MLA4", status="closed", catalog_listing=True, available_quantity=0)
        seed.add_item(conn, "MLA5", status="active", official_store_id=1, user_product_id="MLAU5")
        seed.add_item(conn, "MLA6", status="closed", gone_at=seed.NOW)  # gone: only the status facet offers it
        seed.add_link(conn, "MLA1", 70)
        seed.add_link(conn, "MLA2", 71, source="manual")
        seed.add_link(conn, "MLA3", None, match_status="conflict")
        seed.add_stock(conn, "MLAU5", full=0, own=1)

    def test_a_padded_brand_is_the_same_facet_value_as_its_trimmed_spelling(self, conn, db) -> None:
        seed.add_product(conn, 72, "C1", "Switch", marca=" tp-link ")
        seed.add_item(conn, "MLA7", status="active")
        seed.add_link(conn, "MLA7", 72)
        brands = listing.facets(db, parse_filter())["marcas"]
        assert brands == {"TP-LINK": 2, "HIKVISION": 1}  # one value, and selecting it lists both publications
        assert sorted(ids(run(db, marcas="TP-LINK"))) == ["MLA1", "MLA7"]
        assert brands["TP-LINK"] == run(db, marcas="TP-LINK").total

    def test_a_brand_with_a_comma_is_offered_under_a_key_the_filter_takes_back(self, conn, db) -> None:
        seed.add_product(conn, 74, "E1", "Parlante", marca="Audio, Video Inc")
        seed.add_item(conn, "MLA9", status="active")
        seed.add_link(conn, "MLA9", 74)
        brands = listing.facets(db, parse_filter())["marcas"]
        key = next(k for k in brands if "AUDIO" in k)
        assert "," not in key and brands[key] == 1
        assert ids(run(db, marcas=key)) == ["MLA9"]

    def test_a_product_with_a_blank_brand_is_not_offered_as_a_brand(self, conn, db) -> None:
        seed.add_product(conn, 73, "D1", "Sin marca", marca="   ")
        seed.add_item(conn, "MLA8", status="active")
        seed.add_link(conn, "MLA8", 73)
        assert listing.facets(db, parse_filter())["marcas"] == {"TP-LINK": 1, "HIKVISION": 1}

    def test_every_axis_counts_the_whole_set_when_nothing_is_selected(self, db) -> None:
        facets = listing.facets(db, parse_filter())
        assert facets == {
            "status": {"active": 3, "paused": 1, "closed": 1, "gone": 1},
            "stores": {"1": 2, "2": 2, "none": 1},
            "marcas": {"TP-LINK": 1, "HIKVISION": 1},
            "listing": {"clasica": 1, "premium": 1, "catalogo": 1, "full": 1},
            "link": {"auto": 1, "manual": 1, "conflicto": 1, "no_evaluado": 2},
            "stock": {
                "sin_stock": 1,
                "full_sin_stock": 1,
                "erp_sin_stock": 0,
                "erp_con_stock": 0,
            },
            # each chip group's "Todos": the live rows (MLA6 is gone), the status axis' `gone` left out
            "totals": {"status": 5, "stores": 5, "listing": 5, "link": 5, "stock": 5},
        }

    def test_the_promo_axis_counts_the_publications_with_a_started_promotion_and_the_rest(self, db) -> None:
        # MLA6 is gone (hidden by default); MLA9 is a started promotion of a publication the store does not hold
        facets = listing.facets(db, parse_filter(), promo_mlas=frozenset({"MLA1", "MLA3", "MLA6", "MLA9"}))
        assert facets["promo"] == {"con_promo": 2, "sin_promo": 3}

    def test_the_promo_axis_obeys_the_other_filters(self, db) -> None:
        facets = listing.facets(db, parse_filter(estado="active"), promo_mlas=frozenset({"MLA1", "MLA3"}))
        assert facets["promo"] == {"con_promo": 1, "sin_promo": 2}

    def test_no_started_promotion_is_every_publication_without_promo(self, db) -> None:
        assert listing.facets(db, parse_filter(), promo_mlas=frozenset())["promo"] == {"con_promo": 0, "sin_promo": 5}

    def test_the_promo_axis_ignores_its_own_filter_and_keeps_the_pxq_one(self, db) -> None:
        # the list is filtered to the promoted MLA1 (promo filter) among the PxQ ones (MLA1, MLA2, MLA3)
        f = replace(parse_filter(), mla_scope=frozenset({"MLA1"}), pxq_scope=frozenset({"MLA1", "MLA2", "MLA3"}))
        facets = listing.facets(db, replace(f, promo_filter=True), promo_mlas=frozenset({"MLA1"}))
        assert facets["promo"] == {"con_promo": 1, "sin_promo": 2}
        assert facets["status"] == {"active": 1}  # every other axis still obeys the promo filter

    def test_without_a_promo_filter_the_scope_is_the_pxq_one_and_the_promo_axis_obeys_it(self, db) -> None:
        f = replace(parse_filter(), mla_scope=frozenset({"MLA1", "MLA2"}), pxq_scope=frozenset({"MLA1", "MLA2"}))
        assert listing.facets(db, f, promo_mlas=frozenset({"MLA1"}))["promo"] == {"con_promo": 1, "sin_promo": 1}

    def test_without_the_promotions_there_is_no_promo_axis(self, db) -> None:
        assert "promo" not in listing.facets(db, parse_filter())

    def test_the_erp_without_stock_count_is_what_selecting_it_lists(self, conn, db) -> None:
        conn.execute(text("UPDATE productos_erp SET stock = 0 WHERE item_id = 70"))
        count = listing.facets(db, parse_filter())["stock"]["erp_sin_stock"]
        assert count == 1 and run(db, stock="erp_sin_stock").total == count

    def test_an_axis_ignores_its_own_selection_and_obeys_the_others(self, db) -> None:
        facets = listing.facets(db, parse_filter(estado="active", tiendas="2"))
        # the status facet ignores `estado` but keeps `tiendas=2`; the stores facet ignores `tiendas` but keeps `estado`
        assert facets["status"] == {"active": 1, "paused": 1}
        assert facets["stores"] == {"1": 2, "2": 1}
        assert facets["link"] == {"manual": 1}

    def test_every_status_the_facet_offers_can_be_selected_and_gives_its_count(self, conn, db) -> None:
        seed.add_item(conn, "MLA7", status=None)  # the facet calls it `sin_estado`
        offered = listing.facets(db, parse_filter())["status"]
        assert set(offered) == {"active", "paused", "closed", "gone", "sin_estado"}
        for value, count in offered.items():
            assert run(db, estado=value).total == count, value

    def test_the_status_facet_offers_gone_even_while_gone_is_selected(self, db) -> None:
        # selecting `gone` must not hide the other statuses' counts, nor make the gone count vanish
        facets = listing.facets(db, parse_filter(estado="gone"))
        assert facets["status"] == {"active": 3, "paused": 1, "closed": 1, "gone": 1}
        assert facets["stores"] == {"none": 1}  # the other axes obey it: the one gone item has no store

    def test_the_store_facet_counts_only_what_the_status_filter_lets_through(self, db) -> None:
        assert listing.facets(db, parse_filter(estado="paused"))["stores"] == {"2": 1}

    def test_the_search_applies_to_every_axis(self, db) -> None:
        facets = listing.facets(db, parse_filter(q="MLA1"))
        assert facets["status"] == {"active": 1}
        assert facets["stores"] == {"1": 1}
        assert facets["link"] == {"auto": 1}

    def test_the_brand_axis_ignores_a_brand_selection(self, db) -> None:
        assert listing.facets(db, parse_filter(marcas="tp-link"))["marcas"] == {"TP-LINK": 1, "HIKVISION": 1}

    def test_an_empty_store_answers_empty_axes_without_error(self, conn, db) -> None:
        conn.execute(text("DELETE FROM ml_items"))
        assert listing.facets(db, parse_filter()) == {
            "status": {},
            "stores": {},
            "marcas": {},
            "listing": {"clasica": 0, "premium": 0, "catalogo": 0, "full": 0},
            "link": {},
            "stock": {
                "sin_stock": 0,
                "full_sin_stock": 0,
                "erp_sin_stock": 0,
                "erp_con_stock": 0,
            },
            "totals": {"status": 0, "stores": 0, "listing": 0, "link": 0, "stock": 0},
        }

    def test_one_statement_per_axis_whatever_the_data(self, db) -> None:
        from sqlalchemy import event

        statements: list[str] = []

        def record(conn, cursor, statement, *rest) -> None:
            statements.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            listing.facets(db, parse_filter())
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert len(statements) == len(listing.FACET_AXES) == 6


class TestProductOptions:
    """The Marca / Subcategoría lists of the product filter (`pubml-filtros` S2): what the publications under every
    OTHER active filter have on their linked products, each list ignoring only its own selection."""

    @pytest.fixture(autouse=True)
    def rows(self, conn) -> None:
        # In stock: a brand without stock is not offered (marcas-sin-stock, see the test at the end).
        seed.add_product(conn, 70, "A1", "Router", marca="TP-Link", categoria="Redes", subcategoria_id=10, stock=1)
        seed.add_product(conn, 71, "B1", "Camara", marca="Hikvision", categoria="Camaras", subcategoria_id=20, stock=1)
        seed.add_product(
            conn, 72, "C1", "Impresora", marca="Epson", categoria="Impresoras", subcategoria_id=30, stock=1
        )
        seed.add_product(conn, 73, "D1", "Camara IP", marca="TP-Link", categoria="Camaras", subcategoria_id=21, stock=1)
        seed.add_item(conn, "MLA1", status="active", official_store_id=1)
        seed.add_item(conn, "MLA2", status="active", official_store_id=1)
        seed.add_item(conn, "MLA3", status="paused", official_store_id=1)
        seed.add_item(conn, "MLA4", status="active", official_store_id=2)
        seed.add_link(conn, "MLA1", 70)
        seed.add_link(conn, "MLA2", 71)
        seed.add_link(conn, "MLA3", 72)
        seed.add_link(conn, "MLA4", 73)

    @staticmethod
    def options(db, f=None, **params) -> dict:
        return listing.product_options(db, f if f is not None else parse_filter(**params))

    def test_without_brand_and_without_subcategory_never_come_back_as_blank_options(self, conn, db) -> None:
        # A product with no brand nor subcategory, and the "without" selections (`__none__`): never a blank option.
        seed.add_product(conn, 74, "E1", "Cable", categoria="Redes")
        seed.add_item(conn, "MLA5", status="active", official_store_id=1)
        seed.add_link(conn, "MLA5", 74)
        options = self.options(db, marcas="__none__", subcategorias="__none__")
        assert "" not in options["marcas"] and None not in options["subcategorias"]
        assert self.options(db, marcas="__none__")["subcategorias"] == []
        assert self.options(db, subcategorias="__none__")["marcas"] == []

    def test_the_brands_are_those_of_the_publications_under_the_other_filters(self, db) -> None:
        assert self.options(db)["marcas"] == ["Epson", "Hikvision", "TP-Link"]
        assert self.options(db, estado="paused")["marcas"] == ["Epson"]
        assert self.options(db, tiendas="2")["marcas"] == ["TP-Link"]
        assert self.options(db, categorias="CAMARAS")["marcas"] == ["Hikvision", "TP-Link"]
        assert self.options(db, subcategorias="20")["marcas"] == ["Hikvision"]
        pm = replace(parse_filter(pms="5"), pm_pairs=(("TP-LINK", "REDES"),))  # resolved, as the router hands it
        assert self.options(db, pm)["marcas"] == ["TP-Link"]

    def test_the_subcategories_are_those_of_the_publications_under_the_other_filters(self, db) -> None:
        assert self.options(db)["subcategorias"] == [10, 20, 21, 30]
        assert self.options(db, estado="paused")["subcategorias"] == [30]
        assert self.options(db, tiendas="1")["subcategorias"] == [10, 20, 30]
        assert self.options(db, marcas="TP-LINK")["subcategorias"] == [10, 21]
        assert self.options(db, categorias="CAMARAS")["subcategorias"] == [20, 21]
        pm = replace(parse_filter(pms="5"), pm_pairs=(("TP-LINK", "CAMARAS"),))
        assert self.options(db, pm)["subcategorias"] == [21]

    def test_each_list_ignores_its_own_selection(self, db) -> None:
        assert self.options(db, marcas="EPSON")["marcas"] == ["Epson", "Hikvision", "TP-Link"]
        assert self.options(db, subcategorias="10")["subcategorias"] == [10, 20, 21, 30]

    def test_a_selected_value_stays_offered_when_the_other_filters_rule_it_out(self, db) -> None:
        assert self.options(db, estado="paused", marcas="TP-LINK")["marcas"] == ["Epson", "TP-LINK"]
        assert self.options(db, estado="paused", subcategorias="10")["subcategorias"] == [10, 30]
        # a brand the publications have keeps their spelling: picking it writes the URL value it writes today
        assert self.options(db, marcas="tp-link")["marcas"] == ["Epson", "Hikvision", "TP-Link"]

    def test_the_lists_cost_one_statement(self, db) -> None:
        from sqlalchemy import event

        statements: list[str] = []
        engine = db.get_bind()
        record = lambda conn, cursor, statement, *rest: statements.append(statement)  # noqa: E731
        event.listen(engine, "before_cursor_execute", record)
        try:
            self.options(db, estado="active", marcas="EPSON", subcategorias="99")
        finally:
            event.remove(engine, "before_cursor_execute", record)
        # The lists, plus the ONE grouped statement of the brand visibility rule (`app.services.marcas_visibles`).
        assert len(statements) == 2

    def test_a_brand_without_stock_is_not_offered_unless_excepted_or_selected(self, conn, db) -> None:
        """marcas-sin-stock S2/S3: a brand whose products have no stock is not offered; an admin exception brings
        it back; a URL that already selects it keeps it offered (its chip shows)."""
        seed.add_product(conn, 75, "F1", "Mouse", marca="Agotada", categoria="Perifericos", subcategoria_id=40, stock=0)
        seed.add_item(conn, "MLA6", status="active", official_store_id=1)
        seed.add_link(conn, "MLA6", 75)
        assert self.options(db)["marcas"] == ["Epson", "Hikvision", "TP-Link"]
        assert self.options(db, marcas="AGOTADA")["marcas"] == ["Agotada", "Epson", "Hikvision", "TP-Link"]
        conn.execute(text("INSERT INTO marcas_visibles_excepciones (marca) VALUES ('AGOTADA')"))
        assert self.options(db)["marcas"] == ["Agotada", "Epson", "Hikvision", "TP-Link"]


class TestSortKeys:
    """`orden` / `dir` as csv (Productos' multi-column sort): one value is today's single sort."""

    def test_one_key_is_a_single_sort(self) -> None:
        sort = listing.parse_sort("precio", "desc")
        assert (sort.key, sort.descending, sort.then) == ("precio", True, ())

    def test_markup_and_the_metricas_figures_combine_at_any_position(self) -> None:
        sort = listing.parse_sort("precio,markup", None)
        assert (sort.key, sort.descending, sort.then) == ("precio", False, (("markup", False),))
        sort = listing.parse_sort("titulo,facturado_30d,markup", "asc")
        assert (sort.key, sort.descending, sort.then) == ("titulo", False, (("facturado_30d", True), ("markup", False)))
        sort = listing.parse_sort("facturado_30d,titulo", "desc")
        assert (sort.key, sort.descending, sort.then) == ("facturado_30d", True, (("titulo", False),))

    def test_a_blank_key_takes_its_direction_with_it(self) -> None:
        sort = listing.parse_sort("precio,,titulo", "asc,,desc")
        assert (sort.key, sort.descending, sort.then) == ("precio", False, (("titulo", True),))

    @pytest.mark.parametrize(
        ("orden", "direction", "field"),
        [("precio,precio", None, "orden"), ("precio", "asc,desc", "dir"), ("precio,titulo", "asc,sideways", "dir")],
    )
    def test_a_repeated_key_or_a_wrong_direction_is_refused(self, orden, direction, field) -> None:
        with pytest.raises(FilterError) as raised:
            listing.parse_sort(orden, direction)
        assert raised.value.field == field
