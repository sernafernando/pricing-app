"""Loading serials from a file (`POST /serial-units/file`), on Postgres. Invented data."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.configuracion import Configuracion
from app.models.producto import ProductoERP
from app.models.serial_unit import SerialUnit
from app.models.tb_item_serials import TbItemSerial
from app.models.usuario import Usuario
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_serial_units_postgres import BEFORE, URL, _counted, http  # noqa: F401
from tests.services.test_serial_files import xlsx
from tests.services.test_serial_units_postgres import MONITOR, MOUSE, NOTEBOOK, world  # noqa: F401

pytestmark = pytest.mark.postgres


@pytest.fixture()
def eans(world: Session) -> Session:  # noqa: F811
    for item_id, code in (
        (MONITOR, "779-MON"),
        (NOTEBOOK, "779-NOT"),
        (MOUSE, "779-MOU"),
        (901, "779-TWO"),
        (902, "779-two"),
    ):
        world.add(ProductoERP(item_id=item_id, codigo=code, descripcion=f"Demo {item_id}", activo=True))
    world.commit()
    return world


def _send(http: TestClient, content: bytes, name: str = "a.xlsx", choices: dict | None = None, **data) -> list[dict]:  # noqa: F811
    data = {"operador_id": 1, "choices": json.dumps(choices or {}), **data}
    r = http.post(f"{URL}/file", files={"file": (name, content)}, data=data)
    assert r.status_code == 200, r.text
    assert r.json()["saved"] is bool(data.get("save"))
    return r.json()["columns"]


def _loaded(db: Session) -> dict[str, tuple[int, int]]:
    db.expire_all()
    return {unit.serial: (unit.pedido_id, unit.item_id) for unit in db.query(SerialUnit)}


def test_the_preview_saves_nothing_and_says_what_confirming_does(http: TestClient, eans: Session) -> None:  # noqa: F811
    monitors, notebooks = _counted(eans, 1, (MONITOR, 6)), _counted(eans, 2, (NOTEBOOK, 2))
    _send(http, b"OLD", "a.txt", item_id=MONITOR, save=True)
    _send(http, b"NB", "a.txt", item_id=NOTEBOOK, save=True)
    eans.add(TbItemSerial(comp_id=1, bra_id=1, is_id=1, item_id=NOTEBOOK, is_serial="GBP"))
    eans.commit()
    content = xlsx(["Serie"], ["old"], ["NB"], ["779-mon"], ["N1"], ["n1"], ["GBP"], [123], [12345678901234567])

    (preview,) = _send(http, content, item_id=MONITOR)
    assert set(_loaded(eans)) == {"OLD", "NB"}
    (saved,) = _send(http, content, item_id=MONITOR, save=True)

    assert preview == saved
    assert [(o["serial"], o["code"], o["other_product"]) for o in saved.pop("left_out")] == [
        ("Serie", "title", None),
        ("1,23457E+16", "digits", None),
        ("n1", "repeated", None),
        ("779-mon", "ean", None),
        ("old", "taken", None),
        ("NB", "taken", "NOT-1"),
    ]
    assert saved == {
        "column": None,
        "code": "MON-1",
        "name": "MON-1",
        "purchase": "P-1",
        "found": 9,
        "enters": 3,
        "waiting": 5,
        "numbers": 1,
        "in_gbp": 1,
        "blocked": None,
        "products": [],
        "purchases": [],
    }
    mine = (monitors, MONITOR)
    assert _loaded(eans) == {"OLD": mine, "NB": (notebooks, NOTEBOOK), "N1": mine, "GBP": mine, "123": mine}
    assert {unit.operador_id for unit in eans.query(SerialUnit)} == {1}


def test_a_column_per_product_and_one_that_is_wrong_does_not_stop_the_rest(http: TestClient, eans: Session) -> None:  # noqa: F811
    pedido_id = _counted(eans, 1, (MONITOR, 3), (NOTEBOOK, 1), (MOUSE, 9))
    content = xlsx(
        ["779-mon", "779-NOT", "779-???", "779-MOU", None, "779-MON"],
        ["A", "X", "U", "M", "Z", "C"],
        ["B", "Y", None, None, None, "a"],
    )
    columns = _send(http, content, save=True)
    assert [(c["column"], c["enters"], c["waiting"], len(c["left_out"])) for c in columns] == [
        ("A", 2, 3, 0),
        ("B", 0, 1, 2),
        ("C", 0, 0, 1),
        ("D", 0, 0, 1),
        ("E", 0, 0, 1),
        ("F", 1, 1, 1),
    ]
    assert columns[1]["blocked"].startswith("Sobra 1: trae 2 series nuevas y hay 1 unidades sin serie.")
    assert "no es de ningún producto" in columns[2]["blocked"]
    assert "no lleva serie" in columns[3]["blocked"]
    assert columns[4]["blocked"] == "Falta el EAN en la primera fila."
    assert columns[5]["left_out"][0]["reason"] == "Está repetida: también está en la columna A"
    assert _loaded(eans) == dict.fromkeys("ABC", (pedido_id, MONITOR))


def test_the_columns_of_one_product_count_together(http: TestClient, eans: Session) -> None:  # noqa: F811
    """More serials than units, and none of that product goes in, whichever column brings them."""
    pedido_id = _counted(eans, 1, (MONITOR, 6), (NOTEBOOK, 1))
    rows = [["A1", "X", "B1", "C1"], ["A2", None, "B2"], ["A3", None, "B3"], ["A4", None, "B4"]]
    columns = _send(http, xlsx(["779-MON", "779-NOT", "779-mon", "779-MON"], *rows), save=True)
    assert [(c["enters"], c["waiting"], len(c["left_out"])) for c in columns] == [
        (0, 6, 4),
        (1, 1, 0),
        (0, 6, 4),
        (0, 6, 1),
    ]
    for column in (columns[0], columns[2], columns[3]):
        assert column["blocked"].startswith("Sobran 3: las columnas A, C y D traen 9 series nuevas y hay 6 unidades")
        assert {left["reason"] for left in column["left_out"]} == {column["blocked"]}
    assert _loaded(eans) == {"X": (pedido_id, NOTEBOOK)}


def test_two_purchases_waiting_ask_which_one_and_none_is_guessed(http: TestClient, eans: Session) -> None:  # noqa: F811
    first, second = _counted(eans, 1, (MONITOR, 2)), _counted(eans, 2, (MONITOR, 5))
    _counted(eans, 3, (MONITOR, 1), day=BEFORE)  # controlled before it was turned on: GBP has those
    content = xlsx(["779-MON"], ["A"])

    (asked,) = _send(http, content, save=True)
    assert (asked["enters"], asked["purchase"], asked["left_out"][0]["reason"]) == (0, None, "Falta elegir la compra")
    assert asked["purchases"] == [
        {"pedido_id": first, "number": "P-1", "supplier": "Demo", "missing": 2},
        {"pedido_id": second, "number": "P-2", "supplier": "Demo", "missing": 5},
    ]
    assert _loaded(eans) == {}

    (answered,) = _send(http, content, choices={"0": {"pedido_id": second}})
    assert (answered["purchase"], answered["enters"], answered["waiting"]) == ("P-2", 1, 5)
    (opened,) = _send(http, content, pedido_id=first, save=True)  # the screen was opened from it
    assert opened["purchase"] == "P-1"
    assert _loaded(eans) == {"A": (first, MONITOR)}


def test_an_ean_of_two_products_asks_which_one(http: TestClient, eans: Session) -> None:  # noqa: F811
    _counted(eans, 1, (902, 1))
    content = xlsx(["779-TWO"], ["A"])
    (asked,) = _send(http, content)
    assert [one["item_id"] for one in asked["products"]] == [901, 902]
    (answered,) = _send(http, content, choices={"0": {"item_id": 902}})
    assert (answered["name"], answered["enters"]) == ("Demo 902", 1)
    (other,) = _send(http, content, choices={"0": {"item_id": MONITOR}})  # not one of them
    assert other["enters"] == 0


def test_the_lines_of_one_purchase_fill_in_order(http: TestClient, eans: Session) -> None:  # noqa: F811
    pedido_id = _counted(eans, 1, (MONITOR, 2), (MONITOR, 2))
    (column,) = _send(http, b"A\nB\nC", "a.txt", item_id=MONITOR, save=True)
    assert (column["enters"], column["waiting"]) == (3, 4)
    lines = http.get(f"{URL}/purchases/{pedido_id}").json()["lines"]
    assert [[unit["serial"] for unit in line["units"]] for line in lines] == [["A", "B"], ["C"]]


def test_a_product_of_the_list_can_always_be_loaded(http: TestClient, world: Session) -> None:  # noqa: F811
    """It is found where the list reads it, though the products' own table doesn't have it yet."""
    _counted(world, 1, (MONITOR, 1))
    assert world.query(ProductoERP).count() == 0
    (offered,) = http.get(f"{URL}/products").json()
    (saved,) = _send(http, b"N1", "a.txt", item_id=offered["item_id"], save=True)
    assert (saved["name"], saved["enters"]) == (offered["name"], 1)


def test_the_products_that_wait(http: TestClient, eans: Session) -> None:  # noqa: F811
    _counted(eans, 1, (MONITOR, 2), (MOUSE, 5)), _counted(eans, 2, (MONITOR, 3), (NOTEBOOK, 1))
    found = http.get(f"{URL}/products").json()
    assert [(one["item_id"], one["missing"]) for one in found] == [(MONITOR, 5), (NOTEBOOK, 1)]
    assert [one["item_id"] for one in http.get(f"{URL}/products", params={"q": "not"}).json()] == [NOTEBOOK]


def test_a_file_asks_for_the_permission_the_pin_and_the_switch(http: TestClient, eans: Session) -> None:  # noqa: F811
    _counted(eans, 1, (MONITOR, 2))

    def send(**data) -> tuple[int, str]:
        r = http.post(f"{URL}/file", files={"file": ("a.txt", b"A")}, data={"item_id": MONITOR, "save": True, **data})
        return r.status_code, r.json()["error"]["message"]

    assert send() == (409, "Falta el PIN del operador")
    assert send(operador_id=1, choices="{") == (422, "No se entendió lo elegido")
    assert http.get(f"{URL}/file-example").content[:2] == b"PK"
    eans.query(Configuracion).delete()
    eans.commit()
    assert send(operador_id=1) == (404, "La carga de series todavía no está encendida")
    eans.get(Usuario, 1)._permisos_cache = set()
    assert send(operador_id=1)[0] == 403
    assert http.get(f"{URL}/file-example").status_code == http.get(f"{URL}/products").status_code == 403
    assert _loaded(eans) == {}
