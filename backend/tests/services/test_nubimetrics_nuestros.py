"""Which market models are ours (handoffs/nubimetrics-plan.md, use (a)): a market model is one of our products when
one of its gtins is our EAN (leading zeros do not matter) or its model is our manufacturer code (case, spaces and
dashes do not matter), with the same EAN and model the product's ficha shows: our override first, then the ERP.
Never by title. Our data is read live, never stored with Nubimetrics' answer.
"""

# ruff: noqa: F811 -- the fixtures are imported from the conftest modules and used by name

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.models.producto import ProductoERP
from app.models.producto_propio import ProductoPropio
from app.models.tb_item import TBItem
from app.services import nubimetrics_nuestros as nuestros
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed

pytestmark = pytest.mark.postgres


def _producto(conn, item_id: int, codigo: str, nombre: str, codigo_fabricante: str | None = None) -> None:
    seed.add_product(conn, item_id, codigo, nombre)
    raw = '{"item_vendorCode": "%s"}' % codigo_fabricante if codigo_fabricante else "{}"
    conn.execute(
        text(
            "INSERT INTO tb_item (comp_id, item_id, item_code, item_desc, raw) VALUES (1, :i, :c, :d, CAST(:r AS jsonb))"
        ),
        {"i": item_id, "c": f"C{item_id}", "d": nombre, "r": raw},
    )


@pytest.fixture()
def db(mlpub_pg):
    for model in (ProductoERP, ProductoPropio, TBItem):
        model.__table__.create(bind=mlpub_pg, checkfirst=True)
    with mlpub_pg.begin() as conn:
        # hEX S: its EAN without the leading zero the market shows (0691044647308 vs 691044647308).
        _producto(conn, 101, "691044647308", "ROUTER MIKROTIK HEX S", "E60iUGS")
        # A product whose model comes from our own override, not the ERP.
        _producto(conn, 102, "7790000000001", "ROUTER MIKROTIK HAP AX2", "VIEJO")
        conn.execute(
            text("INSERT INTO productos_propios (item_id, codigo_fabricante) VALUES (102, 'C52iG-5HaxD2HaxD')")
        )
        # Same title words as the market's RB5009, but no common EAN or model: never ours.
        _producto(conn, 103, "7790000000002", "ROUTER MIKROTIK RB5009UG+S+IN", "OTRO")
        # An ERP code that is not an EAN, with the EAN set in our ficha.
        _producto(conn, 104, "TINTA-544", "TINTA EPSON 544 NEGRO")
        conn.execute(text("INSERT INTO productos_propios (item_id, ean) VALUES (104, '0010343960000')"))
        # A code with digits that is not an EAN ("TP-1234-5678" is never 12345678), and a two-letter model.
        _producto(conn, 105, "TP-1234-5678", "SWITCH TP 8 BOCAS", "AX")
        # A 10-digit EAN with leading zeros in our ficha, and an ERP code stored with spaces around it.
        _producto(conn, 106, "CABLE-UTP-5", "CABLE UTP CAT 5")
        conn.execute(text("INSERT INTO productos_propios (item_id, ean) VALUES (106, '0055512345')"))
        _producto(conn, 107, " 7791234567890 ", "MOUSE OPTICO USB")
        # GBP's vendor code from the item's lowest company when two companies list it.
        _producto(conn, 108, "PARLANTE-BT", "PARLANTE BLUETOOTH", "PARLUNO")
        conn.execute(
            text(
                "INSERT INTO tb_item (comp_id, item_id, item_code, item_desc, raw) "
                "VALUES (2, 108, 'C108B', 'PARLANTE', CAST('{\"item_vendorCode\": \"PARLDOS\"}' AS jsonb))"
            )
        )
    session = sessionmaker(bind=mlpub_pg)()
    yield session
    session.close()


def _modelo(modelo: str | None, *gtins: str) -> dict:
    return {"modelo": modelo, "gtins": list(gtins)}


def test_marks_a_market_model_ours_by_ean_ignoring_leading_zeros(db):
    modelos = [_modelo("E60IUGSHEXS2025", "0691044647308", "4752224009753")]

    nuestros.marcar(db, modelos)

    assert modelos[0]["nuestro"] == {"item_id": 101, "codigo": "691044647308", "descripcion": "ROUTER MIKROTIK HEX S"}


def test_marks_by_the_ean_set_in_our_ficha_over_the_erp_code(db):
    modelos = [_modelo("T544120", "10343960000")]

    nuestros.marcar(db, modelos)

    assert modelos[0]["nuestro"] == {"item_id": 104, "codigo": "TINTA-544", "descripcion": "TINTA EPSON 544 NEGRO"}


def test_marks_by_model_with_our_override_first_and_ignores_case_and_dashes(db):
    modelos = [_modelo("c52ig 5haxd2haxd"), _modelo("VIEJO")]

    nuestros.marcar(db, modelos)

    assert modelos[0]["nuestro"]["item_id"] == 102
    # The ERP model our override replaced is no longer ours.
    assert modelos[1]["nuestro"] is None


def test_a_model_we_do_not_sell_is_marked_none_and_the_title_never_matches(db):
    modelos = [_modelo("RB5009UGSIN", "4752224007148"), _modelo(None)]

    nuestros.marcar(db, modelos)

    assert [m["nuestro"] for m in modelos] == [None, None]


def test_the_ean_wins_over_the_model_when_they_name_different_products(db):
    # Market gtin = product 101's EAN, market model = product 103's model.
    modelos = [_modelo("OTRO", "691044647308")]

    nuestros.marcar(db, modelos)

    assert modelos[0]["nuestro"]["item_id"] == 101


def test_no_models_reads_nothing(db):
    modelos: list[dict] = []

    nuestros.marcar(db, modelos)

    assert modelos == []


def test_only_a_code_of_8_to_14_digits_is_an_ean_and_a_model_needs_4_letters_or_digits(db):
    modelos = [_modelo("A-X", "12345678"), _modelo("ax", "0012345678")]

    nuestros.marcar(db, modelos)

    assert [m["nuestro"] for m in modelos] == [None, None]


def test_when_our_side_cannot_be_read_every_model_is_none_and_the_session_still_works(db, monkeypatch, caplog):
    monkeypatch.setattr(nuestros, "_POR_EAN", text("SELECT item_id FROM tabla_que_no_existe"))
    modelos = [_modelo("E60iUGS", "0691044647308")]

    nuestros.marcar(db, modelos)

    assert modelos[0]["nuestro"] is None
    assert "nuestro" in caplog.text
    assert db.execute(text("SELECT count(*) FROM productos_erp")).scalar() == 8


def test_matches_an_ean_of_any_length_from_8_to_14_with_zeros_and_an_erp_code_with_spaces(db):
    modelos = [_modelo("CBLUTP5", "55512345"), _modelo("MOUSEUSB", "7791234567890")]

    nuestros.marcar(db, modelos)

    assert [m["nuestro"]["item_id"] for m in modelos] == [106, 107]


def test_the_vendor_code_comes_from_the_items_lowest_company(db):
    modelos = [_modelo("PARL-UNO"), _modelo("PARLDOS")]

    nuestros.marcar(db, modelos)

    assert [m["nuestro"] and m["nuestro"]["item_id"] for m in modelos] == [108, None]


def test_the_model_lookup_reads_tb_item_once_never_once_per_product(db):
    """A per-row LATERAL (ORDER BY comp_id LIMIT 1) took 28 s at 60k products (CT109, 2026-12-09)."""
    sql = nuestros._POR_MODELO.bindparams(modelos=["E60IUGS"]).compile(compile_kwargs={"literal_binds": True})
    plan = "\n".join(db.execute(text(f"EXPLAIN {sql}")).scalars())

    assert "Limit" not in plan
    assert plan.count("on tb_item") == 1
