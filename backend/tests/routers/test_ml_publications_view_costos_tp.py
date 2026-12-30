"""The "Costos TP" tick of Publicaciones ML (owner, 30/12): the TP store's publications over their Costo TP, the rest
over the costo SI; off, every figure is the one of always. The Costo TP itself is `costos_hoy`'s (stubbed here; its
rules are pinned in `test_tp_costs_today.py`)."""

# ruff: noqa: F811 -- the fixtures are imported from the markup test module and used by name

from __future__ import annotations

import csv
import io

import pytest

from app.models.ml_tienda_oficial import MlTiendaOficial
from app.services.combos.componentes import CombosNoSincronizados
from app.services.ml_orders_ingestion.tp_cost_resolver import CostoTpHoy
from app.services.ml_publications.view import costo_tp
from app.services.ml_publications.view.markup import unit_markup
from tests.costo_si_lista import costo_si_lista  # noqa: F401 -- the SQLite pricing db reads lote.actuales
from tests.routers.test_ml_publications_view import seed_rows
from tests.routers.test_ml_publications_view_markup import analyst, pg, pricing, reader, view_pg  # noqa: F401
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed
from tests.services.ml_publications.view.test_unit_markup import make_ctx, make_inputs

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("costo_si_lista")]

VIEW = "/api/ml-publications/view"
TP, GAUSS = 2645, 57997
SI = {70: 40000.0, 71: 40000.0}
TP_COST = 60000.0  # makes a markup negative that the costo SI leaves positive


def _markup(cost: float) -> float:
    return round(unit_markup(make_ctx(), make_inputs(producto_item_id=70, costo=cost), {}).value, 2)


def fill(conn) -> None:
    """MLA1 (TP) and MLA2 (Gauss) sell product 70; MLA3 (TP) sells 71, without a Costo TP; MLA4 has no store; MLA5
    (TP) has a variation of each product."""
    for item_id, cost in SI.items():
        seed.add_product(conn, item_id, f"C{item_id}", f"Producto {item_id}", subcategoria_id=3845)
        seed.add_cost(conn, item_id, cost)
    for number, store in ((1, TP), (2, GAUSS), (3, TP), (4, None), (5, TP)):
        seed.add_item(
            conn,
            f"MLA{number}",
            title=f"Aviso {number}",
            listing_type_id="gold_pro",
            tags=["9x_campaign"],
            price=90000,
            official_store_id=store,
        )
        seed.add_sale_price(conn, f"MLA{number}", 100000)
    for mla, product in (("MLA1", 70), ("MLA2", 70), ("MLA3", 71), ("MLA4", 70)):
        seed.add_link(conn, mla, product)
    for variation, product in ((11, 70), (12, 71)):
        seed.add_variation(conn, "MLA5", variation)
        seed.add_link(conn, "MLA5", product, variation_id=variation)


@pytest.fixture()
def stores(db):
    db.add(MlTiendaOficial(store_id=TP, nombre="TP-Link", clave="tplink", orden=1, activa=True))
    db.flush()


@pytest.fixture()
def costos(monkeypatch, stores):
    """What `costos_hoy` answers, and the products each call asked for."""
    calls: list[set[int]] = []

    def fake(db, item_ids):
        calls.append(set(item_ids))
        found = {70: CostoTpHoy(TP_COST, "ARS", None, TP_COST, "lista_gbp")}
        return {i: found[i] for i in item_ids if i in found}

    monkeypatch.setattr(costo_tp, "costos_hoy", fake)
    return calls


def rows(client, headers, **params) -> dict[str, dict]:
    response = client.get(f"{VIEW}/items", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return {row["item_id"]: row for row in response.json()["items"]}


def test_only_the_tp_store_goes_over_its_costo_tp(client, pg, analyst, pricing, costos) -> None:
    seed_rows(pg, fill)
    off, on = rows(client, analyst), rows(client, analyst, costos_tp="true")

    assert on["MLA1"]["markup"]["worst"] == _markup(TP_COST) < 0 < _markup(SI[70])
    assert on["MLA1"]["costo_tp"] == {
        "estado": "ok",
        "amount": TP_COST,
        "currency": "ARS",
        "tipo_cambio": None,
        "costo_ars": TP_COST,
        "es_lista_gbp": True,
    }
    assert off["MLA1"]["markup_siso"]["worst"] == _markup(SI[70])  # no sell in / sell out here: the plain markup
    assert on["MLA1"]["markup_siso"]["worst"] == _markup(TP_COST)
    assert on["MLA1"]["costo"] == off["MLA1"]["costo"]  # the costo SI stays in view
    for mla in ("MLA2", "MLA4"):  # the same product in Gauss's store, and without a store
        assert on[mla] == off[mla]
        assert "costo_tp" not in on[mla]
    assert len(costos) == 1  # one read for the page


def test_a_usd_costo_tp_is_priced_at_the_rate_its_cell_shows(client, pg, analyst, pricing, costos, monkeypatch) -> None:
    usd = CostoTpHoy(40, "USD", 1500, 60000, "lista8")  # the screen's own rate is another one
    monkeypatch.setattr(costo_tp, "costos_hoy", lambda db, ids: {70: usd})
    seed_rows(pg, fill)
    seed_rows(pg, lambda conn: seed.add_usd_rate(conn, 900, "2026-01-01"))
    row = rows(client, analyst, costos_tp="true")["MLA1"]
    assert (row["costo_tp"]["tipo_cambio"], row["costo_tp"]["costo_ars"]) == (1500, 60000)
    assert row["markup"]["worst"] == _markup(60000)
    detail = client.get(f"{VIEW}/items/MLA1", headers=analyst, params={"costos_tp": "true"}).json()
    breakdown = detail["markup_breakdown"]
    assert (breakdown["costo_ars"], breakdown["tipo_cambio"], breakdown["moneda_costo"]) == (60000, 1500, "USD")


def test_the_store_decides_never_the_brand(client, pg, analyst, pricing, stores, monkeypatch) -> None:
    """Both products have a Costo TP and are sold in both stores: only the TP store's publications go over it."""
    tp = CostoTpHoy(TP_COST, "ARS", None, TP_COST, "lista8")
    monkeypatch.setattr(costo_tp, "costos_hoy", lambda db, ids: {i: tp for i in ids})

    def crossed(conn) -> None:
        for product, brand in ((80, "TP-LINK"), (81, "EPSON")):
            seed.add_product(conn, product, f"C{product}", f"Producto {product}", marca=brand, subcategoria_id=3845)
            seed.add_cost(conn, product, SI[70])
            for store, name in ((TP, "TP"), (GAUSS, "GAUSS")):
                mla = f"MLA-{brand}-{name}"
                seed.add_item(
                    conn,
                    mla,
                    listing_type_id="gold_pro",
                    tags=["9x_campaign"],
                    price=90000,
                    official_store_id=store,
                )
                seed.add_sale_price(conn, mla, 100000)
                seed.add_link(conn, mla, product)

    seed_rows(pg, crossed)
    found = rows(client, analyst, costos_tp="true")
    over = {mla: ("costo_tp" in row, row["markup"]["worst"]) for mla, row in found.items()}
    assert over == {
        "MLA-TP-LINK-TP": (True, _markup(TP_COST)),
        "MLA-EPSON-TP": (True, _markup(TP_COST)),
        "MLA-TP-LINK-GAUSS": (False, _markup(SI[70])),
        "MLA-EPSON-GAUSS": (False, _markup(SI[70])),
    }


def test_without_the_tick_nothing_changes_nor_is_read(client, pg, analyst, pricing, costos) -> None:
    seed_rows(pg, fill)
    found = rows(client, analyst)
    assert found["MLA1"]["markup"]["worst"] == _markup(SI[70])
    assert all("costo_tp" not in row for row in found.values())
    assert costos == []


def test_a_product_without_a_costo_tp_has_no_markup_and_says_so(client, pg, analyst, pricing, costos) -> None:
    seed_rows(pg, fill)
    row = rows(client, analyst, costos_tp="true")["MLA3"]
    assert row["costo_tp"]["estado"] == "sin_costo"
    assert row["markup"]["worst"] is None and row["markup"]["reason"] == "sin_costo_tp"
    assert row["markup_siso"]["worst"] is None


def test_a_cost_that_cannot_be_read_is_not_a_product_without_one(
    client, pg, analyst, pricing, stores, monkeypatch
) -> None:
    def unsynced(db, item_ids):
        raise CombosNoSincronizados

    monkeypatch.setattr(costo_tp, "costos_hoy", unsynced)
    seed_rows(pg, fill)
    found = rows(client, analyst, costos_tp="true")
    assert found["MLA1"]["costo_tp"]["estado"] == "no_leido"
    assert found["MLA1"]["markup"]["reason"] == "costo_tp_no_leido"
    assert found["MLA2"]["markup"]["worst"] == _markup(SI[70])


def test_the_sort_and_the_filter_use_the_markup_on_show(client, pg, analyst, pricing, costos) -> None:
    seed_rows(pg, fill)
    assert set(rows(client, analyst, markup_neg="true")) == set()
    assert set(rows(client, analyst, markup_neg="true", costos_tp="true")) == {"MLA1", "MLA5"}
    first = client.get(
        f"{VIEW}/items", headers=analyst, params={"orden": "markup", "dir": "asc", "limit": 1, "costos_tp": "true"}
    )
    assert first.json()["items"][0]["item_id"] in {"MLA1", "MLA5"}
    ids = client.get(f"{VIEW}/product-ids", headers=analyst, params={"markup_neg": "true", "costos_tp": "true"})
    assert ids.json()["item_ids"] == [70]


def test_the_panel_the_variations_the_tree_and_the_export_agree_with_the_row(
    client, pg, analyst, pricing, costos
) -> None:
    seed_rows(pg, fill)
    on = {"costos_tp": "true"}
    detail = client.get(f"{VIEW}/items/MLA1", headers=analyst, params=on).json()
    assert detail["row"]["markup"]["worst"] == _markup(TP_COST)
    assert detail["row"]["costo_tp"]["amount"] == TP_COST
    assert detail["markup_breakdown"]["markup"] == pytest.approx(_markup(TP_COST), abs=0.01)

    variations = client.get(f"{VIEW}/items/MLA5/variations", headers=analyst, params=on).json()["variations"]
    by_id = {v["variation_id"]: v["markup"] for v in variations}
    assert by_id[11]["value"] == _markup(TP_COST)
    assert by_id[12] == {"value": None, "reason": "sin_costo_tp"}
    costs = {v["variation_id"]: v["costo_tp"] for v in variations}
    assert (costs[11]["amount"], costs[12]) == (TP_COST, {"estado": "sin_costo"})
    # its variations sell two products: the publication has no single Costo TP to show
    assert rows(client, analyst, **on)["MLA5"]["costo_tp"] == {"estado": "por_variacion"}

    # the brand's node counts the same negatives as the list filtered with the tick
    nodes = client.get(f"{VIEW}/groups", headers=analyst, params=on).json()["nodes"]
    assert sum(n["negative_count"] for n in nodes) == 2
    plain = client.get(f"{VIEW}/groups", headers=analyst).json()["nodes"]
    assert sum(n["negative_count"] for n in plain) == 0

    text = client.get(f"{VIEW}/items/export", headers=analyst, params=on).text.lstrip("\ufeff")
    lines = {
        row["Publicación"]: row for row in csv.DictReader(io.StringIO(text), delimiter=";" if ";" in text else ",")
    }
    assert float(lines["MLA1"]["Markup actual"].replace(",", ".")) == _markup(TP_COST)
    assert float(lines["MLA1"]["Costo TP"].replace(",", ".")) == TP_COST
    assert (lines["MLA1"]["Moneda Costo TP"], lines["MLA1"]["Markup sobre"]) == ("ARS", "Costo TP")
    assert (lines["MLA2"]["Costo TP"], lines["MLA2"]["Markup sobre"]) == ("", "Costo SI")
    assert lines["MLA3"]["Costo TP"] == "sin costo TP"


def test_the_export_without_the_tick_keeps_its_columns(client, pg, analyst, pricing, costos) -> None:
    seed_rows(pg, fill)
    header = client.get(f"{VIEW}/items/export", headers=analyst).text.splitlines()[0]
    assert "Costo TP" not in header and "Markup sobre" not in header


@pytest.mark.parametrize(
    "path", ["items", "items/export", "groups", "product-ids", "items/MLA1", "items/MLA1/variations"]
)
def test_the_tick_needs_ver_ganancia(client, pg, reader, pricing, costos, path) -> None:
    seed_rows(pg, fill)
    response = client.get(f"{VIEW}/{path}", headers=reader, params={"costos_tp": "true"})
    assert response.status_code == 403
    assert "ml_metricas.ver_ganancia" in response.json()["error"]["message"]
    assert costos == []


def test_no_tp_store_configured_is_an_error_not_a_costo_si_figure(client, pg, analyst, pricing) -> None:
    seed_rows(pg, fill)
    assert client.get(f"{VIEW}/items", headers=analyst, params={"costos_tp": "true"}).status_code == 503
