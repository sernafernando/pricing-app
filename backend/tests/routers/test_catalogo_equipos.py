"""Notebooks and PCs views of Tienda (catalogo-notebooks-pcs L3-L6): one column per spec, rows grouped by the item
base with its variants under it, and per-component filters that cascade (brand -> model) with a count per option.

Same harness as the product specs router tests: permissions in the SQLite test database, the spec tables and their
sources in a throwaway Postgres schema.
"""

# ruff: noqa: F811 -- the fixtures are imported from the conftest modules and used by name

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.main import app
from app.models.combo_componente import ComboComponente
from app.models.producto import ProductoERP
from app.models.producto_spec import ProductoSpec, ProductoSpecValor
from app.models.tb_item import TBItem
from app.routers import catalogo_equipos
from tests.routers.test_ml_publications_links import grant
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed

pytestmark = pytest.mark.postgres

URL = "/api/catalogo-equipos"
VER_TIENDA = "productos.ver_tienda"


@pytest.fixture()
def pg(client, request):
    engine = request.getfixturevalue("mlpub_pg")
    for model in (ProductoERP, TBItem, ComboComponente, ProductoSpec, ProductoSpecValor):
        model.__table__.create(bind=engine, checkfirst=True)
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[catalogo_equipos.get_catalogo_db] = _db
    yield engine
    app.dependency_overrides.pop(catalogo_equipos.get_catalogo_db, None)


@pytest.fixture()
def seller(db, rol_admin, admin_auth_headers):
    grant(db, rol_admin, VER_TIENDA)
    return admin_auth_headers


def item(conn, item_id: int, name: str, *, cat_id: int = 46, subcat_id: int = 1, stock: int = 1, **specs):
    seed.add_product(conn, item_id, f"C{item_id}", name, marca="LENOVO", stock=stock)
    conn.execute(
        text(
            "INSERT INTO tb_item (comp_id, item_id, item_code, item_desc, cat_id, subcat_id) "
            "VALUES (1, :i, :c, :d, :cat, :sub)"
        ),
        {"i": item_id, "c": f"C{item_id}", "d": name, "cat": cat_id, "sub": subcat_id},
    )
    if cat_id in (46, 47):
        columns = ["item_id", "tipo", *specs]
        conn.execute(
            text(f"INSERT INTO producto_specs ({', '.join(columns)}) VALUES ({', '.join(':' + c for c in columns)})"),
            {"item_id": item_id, "tipo": "notebook" if cat_id == 46 else "pc", **specs},
        )


def variant(conn, combo: int, name: str, base: int, *parts: tuple[int, int], stock: int = 1, **specs):
    """A notebook variant: an ERP combo of the base notebook x1 plus parts (+1) and discounts (-1)."""
    item(conn, combo, name, stock=stock, **specs)
    seed.add_combo(conn, combo, base, 1)
    for part, qty in parts:
        seed.add_combo(conn, combo, part, qty)


@pytest.fixture()
def notebooks(pg):
    """Base 10 (i5, 8 GB) with variants 11 (16 GB) and 12 (1 TB, no stock); base 20 (Ryzen 5) alone; 30 (i7) plain;
    40 an accessory filed as a notebook (excluded subcategory); 50 a disk upgrade part (category 72)."""
    with pg.begin() as conn:
        item(conn, 50, "NB1024 DISCO M2 1TB", cat_id=72)
        nb = dict(cpu_marca="Intel", cpu_modelo="i5-13420H", ram_gb=8, disco_gb=512, so_nombre="FreeDOS")
        item(conn, 10, "NB LENOVO V15 I5 8GB 512GB", **nb)
        variant(conn, 11, "NB LENOVO V15 I5 16GB 512GB", 10, (50, 1), **{**nb, "ram_gb": 16})
        variant(conn, 12, "NB LENOVO V15 I5 8GB 1TB", 10, (50, 1), stock=0, **{**nb, "disco_gb": 1024})
        item(conn, 20, "NB ASUS VIVOBOOK R5", cpu_marca="AMD", cpu_modelo="Ryzen 5 7520U", ram_gb=8)
        item(conn, 30, "NB HP 250 I7", cpu_marca="Intel", cpu_modelo="i7-1355U", ram_gb=16, stock=0)
        item(conn, 40, "FUNDA NOTEBOOK 15", subcat_id=3908)
    return pg


def get(client, headers, query: str = "", tipo: str = "notebook") -> dict:
    response = client.get(f"{URL}?tipo={tipo}{query}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def groups(body: dict) -> list[tuple[int, list[int]]]:
    return [(g["base"]["item_id"], [v["item_id"] for v in g["variantes"]]) for g in body["grupos"]]


def matched(body: dict, base: int) -> dict[int, bool]:
    group = next(g for g in body["grupos"] if g["base"]["item_id"] == base)
    return {v["item_id"]: v["coincide"] for v in group["variantes"]}


def facet(body: dict, campo: str) -> dict:
    found = next(f for f in body["facetas"] if f["campo"] == campo)
    return {o["valor"]: (o["cantidad"], o["seleccionado"]) for o in found["opciones"]}


class TestGrouping:
    def test_variants_are_grouped_under_their_item_base(self, client, notebooks, seller):
        body = get(client, seller)

        assert sorted(groups(body)) == [(10, [11, 12]), (20, []), (30, [])]
        assert body["total"] == 3

    def test_each_row_carries_its_own_spec_columns(self, client, notebooks, seller):
        body = get(client, seller)
        base = next(g for g in body["grupos"] if g["base"]["item_id"] == 10)

        assert base["base"]["specs"]["ram_gb"] == 8
        assert {v["item_id"]: v["specs"]["ram_gb"] for v in base["variantes"]} == {11: 16, 12: 8}
        assert {v["item_id"]: v["specs"]["disco_gb"] for v in base["variantes"]} == {11: 512, 12: 1024}
        assert base["base"]["codigo"] == "C10" and base["base"]["stock"] == 1

    def test_the_columns_are_the_fields_of_the_type(self, client, notebooks, seller):
        notebook_columns = [c["nombre"] for c in get(client, seller)["columnas"]]
        pc_columns = [c["nombre"] for c in get(client, seller, tipo="pc")["columnas"]]

        assert "pantalla_pulgadas" in notebook_columns and "mother_marca" not in notebook_columns
        assert "mother_marca" in pc_columns and "pantalla_pulgadas" not in pc_columns

    def test_a_pc_is_one_row_even_when_built_as_a_combo(self, client, pg, seller):
        with pg.begin() as conn:
            item(conn, 60, "MOTHER ASUS A520", cat_id=50)
            item(conn, 61, "PC ARMADA RYZEN 5", cat_id=47, mother_marca="ASUS", mother_modelo="A520M")
            seed.add_combo(conn, 61, 60, 1)

        body = get(client, seller, tipo="pc")

        assert groups(body) == [(61, [])]
        assert body["grupos"][0]["base"]["specs"]["mother_marca"] == "ASUS"

    def test_the_base_is_the_most_expensive_notebook_of_a_combo_with_two(self, client, pg, seller):
        with pg.begin() as conn:
            item(conn, 70, "NB DELL CARA")
            item(conn, 71, "NB GARANTIA EXTENDIDA")
            seed.add_cost(conn, 70, 900.0, moneda_costo="USD")
            seed.add_cost(conn, 71, 50.0, moneda_costo="USD")
            variant(conn, 72, "NB DELL CARA + GARANTIA", 70, (71, 1))

        assert (70, [72]) in groups(get(client, seller))

    def test_a_variant_built_on_another_variant_goes_under_the_root_base(self, client, notebooks, seller):
        # 13 = variant 11 (16 GB) + Windows: a combo of a combo still belongs to the base notebook 10
        with notebooks.begin() as conn:
            variant(conn, 13, "NB LENOVO V15 I5 16GB 512GB W11", 11, (50, 1), ram_gb=16)

        assert (10, [11, 13, 12]) in groups(get(client, seller))


class TestSearchAndStock:
    def test_a_group_is_listed_when_a_variant_matches_and_says_which_matched(self, client, notebooks, seller):
        body = get(client, seller, "&q=16GB")

        assert groups(body) == [(10, [11, 12])]
        group = body["grupos"][0]
        assert group["base"]["coincide"] is False
        assert {v["item_id"]: v["coincide"] for v in group["variantes"]} == {11: True, 12: False}

    def test_con_stock_keeps_the_items_with_stock(self, client, notebooks, seller):
        body = get(client, seller, "&con_stock=true")

        assert sorted(groups(body)) == [(10, [11, 12]), (20, [])]
        assert matched(body, 10) == {11: True, 12: False}


class TestFilters:
    def test_options_carry_a_count_of_items(self, client, notebooks, seller):
        body = get(client, seller)

        assert facet(body, "cpu_marca") == {"AMD": (1, False), "Intel": (4, False)}
        assert facet(body, "ram_gb") == {8: (3, False), 16: (2, False)}

    def test_picking_a_brand_cascades_the_model_options(self, client, notebooks, seller):
        body = get(client, seller, "&filtro=cpu_marca:Intel")

        assert sorted(groups(body)) == [(10, [11, 12]), (30, [])]
        assert set(facet(body, "cpu_modelo")) == {"i5-13420H", "i7-1355U"}  # no Ryzen left
        # the brand's own options keep every brand, so a second one can be added
        assert facet(body, "cpu_marca") == {"AMD": (1, False), "Intel": (4, True)}

    def test_values_of_one_field_add_up_and_different_fields_narrow(self, client, notebooks, seller):
        both = get(client, seller, "&filtro=cpu_marca:Intel&filtro=cpu_marca:AMD")
        narrowed = get(client, seller, "&filtro=cpu_marca:Intel&filtro=ram_gb:16")

        assert sorted(groups(both)) == [(10, [11, 12]), (20, []), (30, [])]
        assert sorted(groups(narrowed)) == [(10, [11, 12]), (30, [])]
        assert matched(narrowed, 10) == {11: True, 12: False}

    def test_a_picked_value_emptied_by_other_filters_keeps_its_spelling(self, client, notebooks, seller):
        body = get(client, seller, "&filtro=cpu_marca:AMD&filtro=ram_gb:16")

        assert facet(body, "cpu_marca") == {"AMD": (0, True), "Intel": (2, False)}

    def test_a_field_without_data_has_no_filter_block(self, client, notebooks, seller):
        assert "gpu_marca" not in {f["campo"] for f in get(client, seller)["facetas"]}

    def test_a_field_of_the_other_type_or_unknown_is_rejected(self, client, notebooks, seller):
        assert client.get(f"{URL}?tipo=notebook&filtro=mother_marca:ASUS", headers=seller).status_code == 422
        assert client.get(f"{URL}?tipo=notebook&filtro=nada:1", headers=seller).status_code == 422
        assert client.get(f"{URL}?tipo=notebook&filtro=ram_gb:muchos", headers=seller).status_code == 422
        assert client.get(f"{URL}?tipo=notebook&filtro=ram_gb:NaN", headers=seller).status_code == 422
        assert client.get(f"{URL}?tipo=notebook&filtro=ram_gb:Infinity", headers=seller).status_code == 422

    def test_a_number_outside_the_fields_range_or_an_oversized_filter_is_rejected(self, client, notebooks, seller):
        # 1e999999999 is finite: turning it into an int would build a billion-digit number
        assert client.get(f"{URL}?tipo=notebook&filtro=ram_gb:1e999999999", headers=seller).status_code == 422
        assert client.get(f"{URL}?tipo=notebook&filtro=ram_gb:0", headers=seller).status_code == 422
        assert client.get(f"{URL}?tipo=notebook&filtro=cpu_marca:{'x' * 121}", headers=seller).status_code == 422
        many = "".join(f"&filtro=ram_gb:{n}" for n in range(1, 102))
        assert client.get(f"{URL}?tipo=notebook{many}", headers=seller).status_code == 422


class TestPagingAndPermission:
    def test_pages_count_groups(self, client, notebooks, seller):
        first = get(client, seller, "&page=1&page_size=2")
        second = get(client, seller, "&page=2&page_size=2")

        assert first["total"] == 3
        assert len(first["grupos"]) == 2 and len(second["grupos"]) == 1
        assert {g[0] for g in groups(first)} | {g[0] for g in groups(second)} == {10, 20, 30}

    def test_it_needs_the_tienda_permission(self, client, notebooks, admin_auth_headers):
        assert client.get(f"{URL}?tipo=notebook", headers=admin_auth_headers).status_code == 403
