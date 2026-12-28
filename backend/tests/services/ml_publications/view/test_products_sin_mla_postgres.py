"""Productos' "Sin MLA" in the Producto view of Publicaciones (`con_mla=false`, S12e): the ERP products no publication
is linked to, which every other view of this screen cannot show because it starts from the publications.

"Has an MLA" is this screen's own source of truth: a `linked` row of `ml_item_product_links` at ANY variation (a
publication with variations links each variation, never the item). Productos reads the ERP mirror instead
(`tb_mercadolibre_items_publicados`), so its count can differ. As in Productos, the products in its two banlists are
left out (`items_sin_mla_banlist`, and `producto_banlist` by item id or EAN, which is the product code).

A product with stock whose publications are ALL deleted is there too, marked (owner, 2026-12-28): no other list has it.

Only the filters that read the product apply; a filter about publications has nothing to ask of a product that has
none and is refused (422), never silently ignored. The publication views list nothing under it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.models.producto import ProductoERP
from app.services.ml_daily_metrics.sales import NO_PRODUCT
from app.services.ml_publications.view import listing, products, stats
from app.services.ml_publications.view.filters import FilterError, MarkupFilter, T, parse_filter, product_select
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed

pytestmark = pytest.mark.postgres


@pytest.fixture()
def store(mlpub_pg):  # noqa: F811
    ProductoERP.__table__.create(bind=mlpub_pg)
    seed.create_board_tables(mlpub_pg)  # the Producto view reads its figures even when nobody sold
    with mlpub_pg.begin() as conn:  # the banlists come with `productos_erp` (`conftest._create_publication_map`)
        seed.add_product(conn, 70, "A70", "Router AX", marca="TP-Link", stock=9)  # linked at item level
        seed.add_product(conn, 71, "B71", "Switch 8p", marca="Mercusys", stock=0)  # linked on a variation only
        seed.add_product(conn, 72, "C72", "Antena", marca="Ubiquiti", stock=4)  # no MLA
        seed.add_product(conn, 73, "D73", "Cable HDMI", marca="Kabel", stock=0)  # no MLA
        seed.add_product(conn, 74, "E74", "Banned by id", marca="Kabel")
        seed.add_product(conn, 75, "7790001", "Banned by EAN", marca="Kabel")
        seed.add_product(conn, 76, "G76", "Banned from Sin MLA", marca="Kabel")
        seed.add_product(conn, 77, "H77", "Inactive ban", marca="Kabel")  # its ban is off: listed
        seed.add_item(conn, "MLA1")
        seed.add_link(conn, "MLA1", 70)
        seed.add_item(conn, "MLA2")
        seed.add_variation(conn, "MLA2", 11)
        seed.add_link(conn, "MLA2", 71, variation_id=11)
        conn.execute(text("INSERT INTO producto_banlist (item_id, activo) VALUES (74, true), (77, false)"))
        conn.execute(text("INSERT INTO producto_banlist (ean, activo) VALUES ('7790001', true)"))
        conn.execute(text("INSERT INTO items_sin_mla_banlist (item_id) VALUES (76)"))
    return mlpub_pg


@pytest.fixture()
def db(store):
    session = sessionmaker(bind=store)()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def sin_mla(**params):
    return parse_filter(con_mla=False, **params)


def keys(page) -> list[int]:
    return [row.product_item_id for row in page.rows]


class TestTheRows:
    def test_lists_the_products_no_publication_is_linked_to_by_name(self, db) -> None:
        page = products.list_products(db, sin_mla(), "titulo", False, 50, 0)
        assert keys(page) == [72, 73, 77]  # Antena, Cable HDMI, Inactive ban
        assert (page.total, page.mla_count) == (3, 0)
        row = page.rows[0]
        assert (row.title, row.sku, row.marca, row.stock, row.publications_count, row.units) == (
            "Antena",
            "C72",
            "Ubiquiti",
            4,
            0,
            0,
        )
        assert page.without_figures == {"72", "73", "77"}  # no publication: no Métricas figure

    def test_a_product_hidden_from_sale_is_left_out(self, db) -> None:
        """Its GBP category moved to PRODUCCIÓN (#2738): not for sale, so not offered to publish either."""
        db.execute(text("UPDATE productos_erp SET oculto_por_categoria = true WHERE item_id = 73"))

        assert keys(products.list_products(db, sin_mla(), "titulo", False, 50, 0)) == [72, 77]

    def test_a_product_linked_only_on_a_variation_has_an_mla(self, db) -> None:
        assert 71 not in keys(products.list_products(db, sin_mla(), "titulo", False, 50, 0))

    def test_a_figure_sort_falls_back_to_the_name_since_there_is_no_figure(self, db) -> None:
        assert keys(products.list_products(db, sin_mla(), "facturado_30d", True, 50, 0)) == [72, 73, 77]

    def test_a_figure_first_falls_back_to_the_name_in_the_direction_asked_for_it(self, db) -> None:
        then = (("titulo", True),)
        assert products.applied_sort(sin_mla(), "facturado_30d", True, then) == ("titulo", True, ())
        assert products.applied_sort(sin_mla(), "facturado_30d", True, ()) == ("titulo", False, ())
        assert products.applied_sort(sin_mla(), "titulo", True, (("unidades_30d", True),)) == ("titulo", True, ())
        assert products.applied_sort(parse_filter(), "facturado_30d", True, then) == ("facturado_30d", True, then)
        assert keys(products.list_products(db, sin_mla(), "facturado_30d", True, 50, 0, then=then)) == [77, 73, 72]

    def test_pages_are_stable(self, db) -> None:
        first = products.list_products(db, sin_mla(), "titulo", False, 2, 0)
        second = products.list_products(db, sin_mla(), "titulo", False, 2, 2)
        assert (keys(first), keys(second), second.total) == ([72, 73], [77], 3)


class TestFilters:
    def test_the_product_filters_apply(self, db) -> None:
        def listed(**params) -> list[int]:
            return keys(products.list_products(db, sin_mla(**params), "titulo", False, 50, 0))

        assert listed(marcas="KABEL") == [73, 77]
        assert listed(q="codigo:c72") == [72]
        assert listed(q="hdmi") == [73]  # the product name
        assert listed(q="*73") == [73]  # the code
        assert listed(q="72") == []  # digits are an exact code, never a fragment of "C72"
        assert listed(q="desc:cable-hdmi") == [73]  # the description, `-` and spaces folded
        assert listed(q="ant*") == [72]  # starts with
        assert listed(q="ubiquiti") == [72]  # the brand
        assert listed(q="cablehdmi") == [73]  # the name without its spaces
        assert listed(stock="erp_con_stock") == [72]
        assert listed(stock="erp_sin_stock") == [73]  # 77 has no stock figure: unknown, never "sin stock"
        assert listed(producto="73") == [73]  # one product: the product panel asks its row this way
        assert listed(producto="70") == []  # it has an MLA

    def test_the_product_s_own_toggles_and_colors_apply(self, db, store) -> None:
        # read on the product row itself: there is no publication, nor a link, to look a product up through
        with store.begin() as conn:
            seed.create_presence_tables(conn, with_pricing=True)
            seed.add_pricing(conn, 72, precio_lista_ml=1000)

        def listed(f) -> list[int]:
            return keys(products.list_products(db, f, "titulo", False, 50, 0))

        def colored(colores: str):
            return replace(sin_mla(colores=colores), color_ids=frozenset({72}), colored_ids=frozenset({72, 73}))

        assert listed(sin_mla(con_precio=True)) == [72]
        assert listed(sin_mla(con_precio=False)) == [73, 77]
        assert listed(colored("rojo")) == [72]
        assert listed(colored("sin_color")) == [77]

    @pytest.mark.parametrize(
        ("param", "params"),
        [
            ("estado", {"estado": "active"}),
            ("estado_excluir", {"estado_excluir": "paused"}),
            ("tiendas", {"tiendas": "57997"}),
            ("tipo", {"tipo": "full"}),
            ("vinculo", {"vinculo": "auto"}),
            ("stock", {"stock": "sin_stock"}),
            ("evento", {"evento": "price_changed"}),
            ("familia", {"familia": "123"}),
            ("sin_producto", {"sin_producto": True}),
            ("con_oferta", {"con_oferta": True}),
            ("promo_tipos", {"mla_scope": frozenset({"MLA1"})}),
            ("q", {"q": "MLA1"}),
        ],
    )
    def test_a_publication_filter_is_refused_naming_its_parameter(self, db, param, params) -> None:
        with pytest.raises(FilterError) as raised:
            products.list_products(db, sin_mla(**params), "titulo", False, 50, 0)
        assert raised.value.field == param

    def test_the_publication_views_list_nothing(self, db) -> None:
        page = listing.list_items(db, sin_mla(), listing.parse_sort(None, None), 50, 0, events=False)
        assert (page.items, page.total) == ([], 0)


class TestTheCount:
    def test_counts_the_products_without_mla_under_the_product_filters(self, db) -> None:
        assert products.sin_mla_count(db, parse_filter()) == 3
        assert products.sin_mla_count(db, parse_filter(marcas="KABEL")) == 2

    def test_a_publication_filter_leaves_it_unknown(self, db) -> None:
        assert products.sin_mla_count(db, parse_filter(estado="active")) is None


class TestBulkAndExport:
    def test_product_ids_are_the_products_without_mla(self, db) -> None:
        found = products.product_ids(db, sin_mla())
        assert (found.item_ids, found.sin_producto, found.fuera_de_catalogo) == ([72, 73, 77], 0, 0)

    @pytest.mark.parametrize(
        ("markup", "param"),
        [
            (MarkupFilter(negative=True), "markup_neg"),
            (MarkupFilter(minimum=5.0), "markup_min"),
            (MarkupFilter(maximum=9.0), "markup_max"),
        ],
    )
    def test_a_markup_filter_is_refused_naming_its_parameter(self, db, markup, param) -> None:
        with pytest.raises(FilterError) as raised:
            products.product_ids(db, sin_mla(), SimpleNamespace(filter=markup))
        assert raised.value.field == param

    def test_product_ids_over_the_cap_are_refused(self, db, monkeypatch) -> None:
        monkeypatch.setattr(products, "MAX_PRODUCT_IDS", 2)
        with pytest.raises(products.TooManyProducts) as raised:
            products.product_ids(db, sin_mla())
        assert raised.value.count == 3

    def test_the_export_reads_the_same_rows_in_the_same_order(self, db) -> None:
        ordered = products.ordered_product_keys(db, sin_mla(), "titulo", False, None)
        assert ordered == [72, 73, 77]
        page = products.products_for_keys(db, sin_mla(), [73, 72, NO_PRODUCT, 70])
        assert keys(page) == [73, 72]  # a key that has an MLA (or none) is not a Sin MLA row


MARKED, VANISHED, GONE_VARIATION = 80, 81, 82  # the ways a publication stops being there
PAUSED_LEFT, LIVE_LEFT, NO_STOCK, NOT_TO_PUBLISH, BANNED, PRODUCTION = 83, 84, 85, 86, 87, 88
OLD_VARIATION, UNKNOWN_VARIATION = 89, 90  # linked by a variation that is gone, or we never stored; live publication
DELETED = {"status": "closed", "sub_status": ["deleted"]}
LOST = [MARKED, VANISHED, GONE_VARIATION]


class TestAllItsPublicationsDeleted:
    @pytest.fixture(autouse=True)
    def lost(self, store) -> None:
        gone = datetime(2026, 12, 1, tzinfo=timezone.utc)
        with store.begin() as conn:
            for item in range(MARKED, UNKNOWN_VARIATION + 1):
                seed.add_product(
                    conn, item, f"Z{item}", f"Zeta {item}", marca="Zeta", stock=0 if item == NO_STOCK else 3
                )
            for item in (MARKED, PAUSED_LEFT, LIVE_LEFT, NO_STOCK, NOT_TO_PUBLISH, BANNED, PRODUCTION):
                seed.add_item(conn, f"MLA{item}", **DELETED)
                seed.add_link(conn, f"MLA{item}", item)
            seed.add_item(conn, "MLA800", **DELETED)
            seed.add_link(conn, "MLA800", MARKED)  # two deleted ones: still one row
            seed.add_item(conn, "MLA81", status="active", gone_at=gone)
            seed.add_link(conn, "MLA81", VANISHED)
            seed.add_item(conn, "MLA82", **DELETED)
            seed.add_variation(conn, "MLA82", 821, gone_at=gone)
            seed.add_link(conn, "MLA82", GONE_VARIATION, variation_id=821)
            seed.add_item(conn, "MLA89", status="active")
            seed.add_variation(conn, "MLA89", 891, gone_at=gone)
            seed.add_variation(conn, "MLA89", 892)
            seed.add_link(conn, "MLA89", OLD_VARIATION, variation_id=891)
            seed.add_item(conn, "MLA90", status="paused")
            seed.add_link(conn, "MLA90", UNKNOWN_VARIATION, variation_id=901)
            for item, status in ((PAUSED_LEFT, "paused"), (LIVE_LEFT, "active")):
                seed.add_item(conn, f"MLA{item}0", status=status)
                seed.add_link(conn, f"MLA{item}0", item)
            conn.execute(text(f"INSERT INTO items_sin_mla_banlist (item_id) VALUES ({NOT_TO_PUBLISH})"))
            conn.execute(text(f"INSERT INTO producto_banlist (item_id, activo) VALUES ({BANNED}, true)"))
            conn.execute(text(f"UPDATE productos_erp SET oculto_por_categoria = true WHERE item_id = {PRODUCTION}"))

    def test_one_with_stock_is_listed_and_marked(self, db) -> None:
        page = products.list_products(db, sin_mla(), "titulo", False, 50, 0)
        assert keys(page) == [72, 73, 77, *LOST]
        assert page.all_deleted == {str(item) for item in LOST}  # the never published ones have no mark
        assert {row.publications_count for row in page.rows} == {0}

    def test_the_count_the_bulk_ids_and_the_export_are_that_list(self, db) -> None:
        assert products.sin_mla_count(db, parse_filter()) == 6
        assert products.product_ids(db, sin_mla()).item_ids == [72, 73, 77, *LOST]
        ordered = products.ordered_product_keys(db, sin_mla(marcas="Zeta"), "titulo", False, None)
        assert ordered == keys(products.products_for_keys(db, sin_mla(), ordered)) == LOST

    def test_the_cards_count_it_with_stock(self, db, store) -> None:
        with store.begin() as conn:
            seed.create_presence_tables(conn, with_pricing=True)
            conn.execute(text(seed.MARKUP_DDL))
        got = stats.compute(db, parse_filter(marcas="Zeta"), markups=False, producto_view=True)
        assert (got["sin_mla"], got["sin_mla_con_stock"], got["sin_mla_sin_stock"]) == (3, 3, 0)

    def test_a_live_publication_keeps_it_out_whatever_became_of_its_variation(self, db) -> None:
        listed = keys(products.list_products(db, sin_mla(marcas="Zeta"), "titulo", False, 50, 0))
        assert not {OLD_VARIATION, UNKNOWN_VARIATION} & set(listed)

    def test_the_audit_still_values_those_too(self, db) -> None:
        """No publication row of the audit carries their stock (`product_links`), so it lists them on their own."""
        query = product_select(sin_mla(marcas="Zeta"), T.p.item_id, audited=True).where(T.p.stock > 0)
        audited = set(db.execute(query).scalars())
        # and both ban lists
        assert audited == {*LOST, NOT_TO_PUBLISH, BANNED, OLD_VARIATION, UNKNOWN_VARIATION}

    def test_the_list_without_filters_has_every_active_product(self, db) -> None:
        """Owner, 2026-12-28: with or without publications and with or without stock. Unlike "Sin MLA", the ones without
        stock whose publications were deleted are here too: an active product is never missing."""
        page = products.list_products(db, parse_filter(marcas="Zeta"), "titulo", False, 50, 0)
        assert keys(page) == [*LOST, PAUSED_LEFT, LIVE_LEFT, NO_STOCK, OLD_VARIATION, UNKNOWN_VARIATION]
        # the publication of OLD_VARIATION and UNKNOWN_VARIATION is still there: theirs were not all deleted
        assert page.all_deleted == {str(item) for item in (*LOST, NO_STOCK)}


class TestTheListWithoutTheFilter:
    """The products without publications in the Producto view itself, in its order (owner, 2026-12-28)."""

    ALL = [72, 73, 77, 70, 71]  # Antena, Cable HDMI, Inactive ban, Router AX, Switch 8p

    def test_they_are_in_the_list_and_its_total_but_bring_no_publication(self, db) -> None:
        page = products.list_products(db, parse_filter(), "titulo", False, 50, 0, cost=True)
        assert keys(page) == self.ALL
        assert (page.total, page.mla_count) == (5, 2)
        antena = page.rows[0]
        assert (antena.title, antena.sku, antena.marca, antena.stock) == ("Antena", "C72", "Ubiquiti", 4)
        assert (antena.publications_count, antena.units) == (0, 0)
        assert {"72", "73", "77"} <= page.without_figures
        assert page.summaries.keys() == {"70", "71"}
        assert page.costs.keys() == {str(item) for item in self.ALL}

    def test_pages_go_through_both_kinds_without_repeating_nor_skipping(self, db) -> None:
        pages = [products.list_products(db, parse_filter(), "titulo", False, 2, offset) for offset in (0, 2, 4)]
        assert [key for page in pages for key in keys(page)] == self.ALL
        assert {page.total for page in pages} == {5}

    @pytest.mark.parametrize("descending", [True, False])
    @pytest.mark.parametrize("orden", [key for key in products.PRODUCT_SORTS if key != "titulo"])
    def test_by_a_figure_of_the_publications_they_go_last_in_both_directions(self, db, orden, descending) -> None:
        # nobody sold: the ones with publications have no figure either, and still come first
        page = products.list_products(db, parse_filter(), orden, descending, 50, 0, sell=True)
        assert keys(page) == [70, 71, 72, 73, 77]

    @pytest.mark.parametrize("q", ["codigo:c72", "C72", "antena"])
    def test_the_search_finds_one_with_nothing_else_on(self, db, q) -> None:
        page = products.list_products(db, parse_filter(q=q), "facturado_30d", True, 50, 0)
        assert (keys(page), page.total, page.mla_count) == ([72], 1, 0)

    def test_the_filters_about_the_product_apply_to_them(self, db) -> None:
        def listed(**params) -> list[int]:
            return keys(products.list_products(db, parse_filter(**params), "titulo", False, 50, 0))

        assert listed(marcas="Kabel") == [73, 77]
        assert listed(stock="erp_con_stock") == [72, 70]
        assert listed(stock="erp_sin_stock") == [73]  # 71 is linked by a variation only: that chip never read it
        assert listed(producto="72") == [72]

    @pytest.mark.parametrize(
        "params", [{"estado": "active,sin_estado"}, {"tipo": "clasica"}, {"q": "MLA1"}, {"sin_producto": True}]
    )
    def test_a_filter_about_the_publications_leaves_them_out(self, db, params) -> None:
        assert not {72, 73, 77} & set(keys(products.list_products(db, parse_filter(**params), "titulo", False, 50, 0)))

    def test_estado_mla_asks_of_the_publications_so_it_leaves_them_out(self, db, store) -> None:
        with store.begin() as conn:
            seed.add_item(conn, "MLA73", status="closed", sub_status=["deleted"])
            seed.add_link(conn, "MLA73", 73)
        for state in ("activa", "pausada"):
            page = products.list_products(db, parse_filter(estado_mla=state), "titulo", False, 50, 0)
            assert not {72, 73, 77} & set(keys(page))

    def test_con_mla_true_lists_only_the_ones_with_publications(self, db) -> None:
        assert keys(products.list_products(db, parse_filter(con_mla=True), "titulo", False, 50, 0)) == [70, 71]

    def test_the_export_and_the_find_read_the_same_rows_in_the_same_order(self, db) -> None:
        ordered = products.ordered_product_keys(db, parse_filter(), "titulo", False, None)
        assert ordered == self.ALL
        page = products.products_for_keys(db, parse_filter(), [73, 70, 74])
        assert (keys(page), page.mla_count) == ([73, 70], 1)  # 74 is banned
        assert keys(products.products_for_keys(db, parse_filter(), [72])) == [72]

    def test_the_bulk_set_never_takes_them_unasked(self, db) -> None:
        """A price write over the filter reaches only products with publications."""
        assert products.product_ids(db, parse_filter()).item_ids == [70, 71]
        assert products.product_ids(db, parse_filter(q="antena")).item_ids == []

    def test_a_pm_and_a_color_keep_theirs_in_the_list_and_in_the_cards(self, db, store) -> None:
        with store.begin() as conn:
            seed.create_presence_tables(conn, with_pricing=True)
            conn.execute(text(seed.MARKUP_DDL))
            conn.execute(
                text("CREATE TABLE marcas_pm (id serial PRIMARY KEY, marca text, categoria text, usuario_id integer)")
            )
            conn.execute(text("UPDATE productos_erp SET categoria = 'Redes' WHERE item_id IN (70, 72)"))
            conn.execute(text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES ('UBIQUITI', 'REDES', 1)"))
        painted = dict(color_ids=frozenset({70, 72}), colored_ids=frozenset({70, 72, 73}), color_per_product=True)
        for f, expected in (
            (parse_filter(pms="1"), [72]),
            (replace(parse_filter(colores="rojo"), **painted), [72, 70]),
            (replace(parse_filter(colores="sin_color"), **painted), [77, 71]),
        ):
            assert keys(products.list_products(db, f, "titulo", False, 50, 0)) == expected
            assert stats.compute(db, f, markups=False, producto_view=True)["total"] == len(expected)
