# ruff: noqa: F811 - the fixtures of other modules are imported by name
"""Seriar productos turned on only for the trial products: a purchase of theirs goes all the way, and a real one does
what it does with it off. On Postgres. Invented data."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy.orm import Session

from app.models.configuracion import Configuracion
from app.models.pedido_compra import PedidoCompra
from app.models.producto import ProductoERP
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.serial_unit import SerialUnit
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.scripts import serials_switch
from app.services import recepcion_service, serial_loading, serial_units
from app.services.oc_mirror_sync_service import recalcular_estado_controlado
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_serial_units_postgres import URL, _message, http  # noqa: F401
from tests.routers.test_serials_reception_postgres import COMPRAS, _allow, _count, _events, _serials, _state
from tests.services.test_serial_units_postgres import MONITOR, MOUSE, NOTEBOOK, _purchase, world  # noqa: F401

pytestmark = pytest.mark.postgres

SCREEN, MICE, MEMORY = (FIRST_TRIAL_ITEM + n for n in range(3))
EAN = {SCREEN: "2900000000018", MICE: "2900000000025", MEMORY: "2900000000063"}
OFF, TRIAL, ON = "", "2026-12-01 trial", "2026-12-01"


@pytest.fixture()
def switch(http: TestClient, world: Session) -> Callable[[str], None]:
    """Leaves it off, on for the trial products or on for everything, with the permissions of the reception."""
    for item_id, name, needs in ((SCREEN, "Monitor demo", True), (MICE, "Mouse demo", False), (MEMORY, "RAM", True)):
        world.add(
            TrialProduct(
                item_id=item_id,
                code=f"T{item_id}",
                name=name,
                ean=EAN[item_id],
                vat=21,
                cost=1,
                price=2,
                needs_serial=needs,
            )  # fmt: skip
        )
    _allow(world, serial_loading.PERMISSION, recepcion_service.PERMISO_RECEPCION)

    def to(value: str) -> None:
        world.merge(Configuracion(clave=serial_loading.SINCE, valor=value))
        world.commit()

    to(TRIAL)
    return to


def _arrived(db: Session, number: int, *lines: tuple[int, int]) -> int:
    """A purchase that is here and nobody counted, with those units ordered."""
    pedido_id = _purchase(db, number, "recibido")
    for pod_id, (item_id, units) in enumerate(lines, start=1):
        db.add(PurchaseOrderDetail(comp_id=1, bra_id=1, poh_id=number, pod_id=pod_id, item_id=item_id, pod_qty=units))
    db.commit()
    return pedido_id


def _scan(http: TestClient, order: int, number: int, item_id: int, serial: str, pod_id: int = 1):
    line = {"oc_comp_id": 1, "oc_bra_id": 1, "oc_poh_id": number, "pod_id": pod_id, "item_id": item_id}
    return http.post(f"{URL}/purchases/{order}", json={"line": line, "serial": serial, "operador_id": 1})


def _file(http: TestClient, name: str, content: bytes, **data):
    return http.post(f"{URL}/file", files={"file": (name, content)}, data={"operador_id": 1, "save": True, **data})


# --- The purchase of trial products ------------------------------------------------------------------------------


def test_a_trial_purchase_goes_all_the_way(http: TestClient, world: Session, switch) -> None:
    order = _arrived(world, 1, (SCREEN, 3), (MICE, 5), (MEMORY, 2))
    # Before anybody counts: the reception already asks for serials, with the name and the EAN of the trial products.
    assert _serials(http, order) == ({"on": True, "loaded": 0, "products": 0}, [0, None, 0])
    lines = http.get(f"{COMPRAS}/{order}/recepcion/saldos").json()["lineas"]
    assert [(line["item_code"], line["item_nombre"]) for line in lines] == [
        (EAN[SCREEN], "Monitor demo"),
        (EAN[MICE], "Mouse demo"),
        (EAN[MEMORY], "RAM"),
    ]
    assert _count(http, order, 3, 5, 2) == "recibido"
    (waiting,) = http.get(f"{URL}/purchases").json()["purchases"]
    assert (waiting["number"], waiting["products"], waiting["missing"]) == ("P-1", 2, 5)  # the mice need none
    shown = http.get(f"{URL}/purchases/{order}").json()["lines"]
    assert [(line["code"], line["name"]) for line in shown] == [(EAN[SCREEN], "Monitor demo"), (EAN[MEMORY], "RAM")]

    # By scan: the EAN is not a serial, and a repeated one says whose it is.
    assert _scan(http, order, 1, SCREEN, "S-1").json()["rejected"] is None
    wrong = _scan(http, order, 1, SCREEN, EAN[SCREEN]).json()["rejected"]
    assert (wrong["code"], wrong["reason"]) == ("ean", "Es el EAN de Monitor demo, no una serie")
    assert "Es de Monitor demo: la cargó Pat" in _scan(http, order, 1, MEMORY, "S-1", 3).json()["rejected"]["reason"]

    # From a TXT, choosing the product in the list, and from an Excel with an EAN per column.
    offered = http.get(f"{URL}/products").json()
    assert [(p["item_id"], p["code"], p["name"], p["missing"]) for p in offered] == [
        (SCREEN, EAN[SCREEN], "Monitor demo", 2),
        (MEMORY, EAN[MEMORY], "RAM", 2),
    ]
    assert [p["item_id"] for p in http.get(f"{URL}/products", params={"q": EAN[MEMORY]}).json()] == [MEMORY]
    (txt,) = _file(http, "a.txt", b"S-2", item_id=SCREEN).json()["columns"]
    assert (txt["name"], txt["code"], txt["enters"]) == ("Monitor demo", EAN[SCREEN], 1)
    book, content = Workbook(), BytesIO()
    for row in ((EAN[SCREEN], EAN[MEMORY], EAN[MICE]), ("S-3", "R-1", "X"), (None, "R-2", None)):
        book.active.append(row)
    book.save(content)
    columns = _file(http, "a.xlsx", content.getvalue()).json()["columns"]
    assert [(c["name"], c["enters"]) for c in columns] == [("Monitor demo", 1), ("RAM", 2), ("Mouse demo", 0)]
    assert columns[2]["blocked"].startswith("Este producto no lleva serie")
    assert _state(world, order) == "controlado"

    # Undone all together.
    _allow(world, recepcion_service.PERMISSION_UNDO_WITH_SERIALS)
    undone = http.post(f"{COMPRAS}/{order}/recepcion/undo-control-with-serials", json={"serials": 5}).json()
    assert (undone["estado_nuevo"], undone["serials_taken_out"]) == ("recibido", 5)


def test_a_new_purchase_asks_for_its_serials_before_it_is_counted(http: TestClient, world: Session, switch) -> None:
    """Turned on for everything: the scan of the EAN and "Guardar y seguir después" are for the first count."""
    switch(ON)
    order = _arrived(world, 1, (MONITOR, 2), (MOUSE, 1))
    assert _serials(http, order) == ({"on": True, "loaded": 0, "products": 0}, [0, None])
    # One GBP says is all here, without a count of ours: its serials are in GBP.
    world.get(PedidoCompra, order).estado = "controlado"
    world.commit()
    assert _serials(http, order) == (None, [None, None])


def test_before_the_first_count_it_depends_on_the_order_and_the_state(world: Session, switch) -> None:
    """Without an order of GBP nobody knows the units of each product; one short in GBP is still to be counted here."""
    switch(ON)
    order = _arrived(world, 1, (MONITOR, 2))
    purchase = world.get(PedidoCompra, order)
    purchase.estado = "con_faltantes"
    world.commit()
    assert serial_loading.takes(world, order) is True
    purchase.oc_comp_id = purchase.oc_bra_id = purchase.oc_poh_id = None
    world.commit()
    assert serial_loading.takes(world, order) is False


# --- A real one: the same with it off and with it only for the trial products --------------------------------------


@pytest.fixture(params=[OFF, TRIAL], ids=["off", "only-trial"])
def as_off(request: pytest.FixtureRequest, switch) -> None:
    switch(request.param)


def test_real_the_reception_does_not_ask_for_serials(http: TestClient, world: Session, as_off) -> None:
    order = _arrived(world, 1, (MONITOR, 2), (NOTEBOOK, 1), (MOUSE, 5))
    assert _serials(http, order) == (None, [None, None, None])
    assert _count(http, order, 2, 1, 5) == "controlado"
    assert _serials(http, order) == (None, [None, None, None])
    assert _events(world, order) == ["recepcion_registrada"]


def test_real_the_count_is_not_saved_half_way(http: TestClient, world: Session, as_off) -> None:
    order = _arrived(world, 1, (MONITOR, 2))
    data = {"lineas": [{"pod_id": 1, "cantidad_recibida": 1}], "keep_open": True}
    assert http.post(f"{COMPRAS}/{order}/recepcion/ingresos", json=data).status_code == 422  # say what is missing
    assert _count(http, order, 0, faltantes_texto="Falta todo") == "recibido"  # nothing counted: nothing happens
    assert _count(http, order, 1, faltantes_texto="Falta uno") == "con_faltantes"


def test_real_the_control_is_undone_as_always(http: TestClient, world: Session, as_off) -> None:
    order = _arrived(world, 1, (MONITOR, 2))
    assert _count(http, order, 2) == "controlado"
    undo = f"{COMPRAS}/{order}/recepcion/revertir-control"
    assert http.post(undo).json()["estado_nuevo"] == "recibido"
    assert http.post(undo).status_code == 409
    _count(http, order, 2)
    # Received and counted: a purchase of several orders with one of them complete.
    world.get(PedidoCompra, order).estado = "recibido"
    world.commit()
    assert http.post(undo).status_code == 409
    assert http.post(f"{COMPRAS}/{order}/recepcion/deshacer-recibido").json()["estado_nuevo"] == "pagado"


def test_real_a_change_in_the_order_controls_it_again(http: TestClient, world: Session, as_off) -> None:
    order = _arrived(world, 1, (MONITOR, 2), (NOTEBOOK, 1))
    assert _count(http, order, 2, 0, faltantes_texto="Falta la notebook") == "con_faltantes"
    world.query(PurchaseOrderDetail).filter_by(pod_id=2).update({"pod_qty": 0})
    assert recalcular_estado_controlado(world, world.get(PedidoCompra, order))["despues"] == "controlado"


def test_real_no_serial_is_loaded(http: TestClient, world: Session, as_off) -> None:
    order = _arrived(world, 1, (MONITOR, 2))
    _count(http, order, 2)
    assert http.get(f"{URL}/purchases").json()["purchases"] == []
    assert http.get(f"{URL}/purchases", params={"q": "P-1"}).json()["purchases"] == []
    off = (404, "La carga de series todavía no está encendida")
    assert _message(http.get(f"{URL}/purchases/{order}")) == off
    assert _message(_scan(http, order, 1, MONITOR, "A")) == off
    # Neither from a file, nor by choosing it: it isn't among the products that wait.
    products, loaded = http.get(f"{URL}/products"), _file(http, "a.txt", b"A", item_id=MONITOR)
    assert products.status_code == 404 or products.json() == []
    assert loaded.status_code == 404 or loaded.json()["columns"][0]["enters"] == 0
    assert world.query(SerialUnit).count() == 0


def test_real_one_loaded_while_it_was_on_is_not_taken_out(http: TestClient, world: Session, switch) -> None:
    switch(ON)
    order = _arrived(world, 1, (MONITOR, 1))
    _count(http, order, 1)
    unit = _scan(http, order, 1, MONITOR, "A").json()["purchase"]["lines"][0]["units"][0]["id"]
    for value in (OFF, TRIAL):
        switch(value)
        assert http.delete(f"{URL}/{unit}", params={"operador_id": 1}).status_code == 404
        assert _serials(http, order) == ({"on": False, "loaded": 1, "products": 1}, [None])
    assert world.query(SerialUnit).filter(SerialUnit.removed_at.is_(None)).count() == 1


def test_real_no_stock_moves(http: TestClient, world: Session, switch) -> None:
    world.add(ProductoERP(item_id=MONITOR, codigo="MON-1", descripcion="MON-1", stock=7))
    order = _arrived(world, 1, (SCREEN, 1))
    _count(http, order, 1)
    _scan(http, order, 1, SCREEN, "S-1")
    world.expire_all()
    assert world.get(ProductoERP, MONITOR).stock == 7
    assert serial_units.stock(world, [MONITOR, SCREEN]) == {MONITOR: 0, SCREEN: 1}


# --- The switch --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "2026-12-01 Trial",
        "2026-12-01 prueba",
        "2026-12-01  trial",
        "2026-12-01 trial ",
        "2026-12-01 ",
        " 2026-12-01",
        "2026-12-01trial",
        "trial",
        "2026-13-01",
        "20261201",
    ],
)
def test_a_value_nobody_knows_is_off(http: TestClient, world: Session, switch, value: str) -> None:
    switch(value)
    real, trial = _arrived(world, 1, (MONITOR, 1)), _arrived(world, 2, (SCREEN, 1))
    assert serial_loading.switch(world) is None
    for order in (real, trial):
        assert _serials(http, order) == (None, [None])
        assert _count(http, order, 1) == "controlado"


def test_the_third_position(http: TestClient, world: Session, switch, monkeypatch, capsys) -> None:
    monkeypatch.setattr(serials_switch, "get_background_db", lambda: nullcontext(world))

    def run(*args: str) -> str:
        assert serials_switch.main(args) == 0
        return capsys.readouterr().out.strip()

    trial = "Seriar productos: ENCENDIDO SOLO PARA LOS PRODUCTOS DE PRUEBA desde el 01/12/2026."
    switch(OFF)
    assert run("--encender", "--solo-prueba", "--desde", "2026-12-01") == trial
    assert run() == trial
    assert run("--encender", "--solo-prueba") == trial  # already so: the same day
    real, waiting = _arrived(world, 1, (MONITOR, 1)), _arrived(world, 2, (SCREEN, 1))
    assert (_count(http, real, 1), _count(http, waiting, 1)) == ("controlado", "recibido")

    # From one to the other it goes through off, which settles what was waiting.
    for args in (("--encender",), ("--apagar", "--solo-prueba"), ("--solo-prueba",)):
        with pytest.raises(SystemExit):
            serials_switch.main(args)
    assert run() == trial
    assert run("--apagar") == "Seriar productos: APAGADO."
    assert (_state(world, real), _state(world, waiting)) == ("controlado", "controlado")
    assert run("--encender", "--desde", "2026-12-01") == "Seriar productos: ENCENDIDO desde el 01/12/2026."
    with pytest.raises(SystemExit):
        serials_switch.main(["--encender", "--solo-prueba"])
    assert run() == "Seriar productos: ENCENDIDO desde el 01/12/2026."
