# ruff: noqa: F811 - the fixtures of other modules are imported by name
"""The serials of an order made in Pricing (odoo-roadmap N, section D): the same rules as a purchase of today's, and
today's not touched. On Postgres. Invented data."""

from __future__ import annotations

import json
from contextlib import nullcontext
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.combo_componente import ComboComponente
from app.models.configuracion import Configuracion
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.permiso import Permiso, RolPermisoBase
from app.models.proveedor import Proveedor
from app.models.sale_unit import SaleUnit
from app.models.serial_unit import SerialUnit
from app.models.supplier_order import SupplierOrder, SupplierOrderReceipt
from app.models.trial_product import TrialProduct
from app.models.venta_pedido import VentaPedido
from app.scripts import serials_switch
from app.services import serial_loading, serial_units
from app.services.serial_units import NewOrder
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_supplier_order_reception_postgres import (  # noqa: F401 - the fixtures, by name
    RECEIVE,
    on_account,
    receive,
    received,
    units,
)
from tests.routers.test_supplier_orders_postgres import (  # noqa: F401 - the fixtures, by name
    MEMORY,
    SCREEN,
    TRIAL,
    approved,
    call,
    company,
    draft,
)
from tests.routers.test_supplier_orders_postgres import line as product_line

pytestmark = pytest.mark.postgres
SERIALS = "/api/serial-units"
UNDO = "deposito.undo_control_with_serials"
ONLY_TRIAL, ON, OFF = "2026-12-01 trial", "2026-12-01", ""


@pytest.fixture()
def switch(db, receive, rol_ventas, grant_permiso):
    """Turns it on or off. The monitor and the memory need a serial; the mouse doesn't."""
    db.add(ComboComponente(combo_item_id=503, componente_item_id=501, cantidad=Decimal(1)))
    db.query(TrialProduct).filter(TrialProduct.item_id.in_([SCREEN, MEMORY])).update({"needs_serial": True})
    for permission in (serial_loading.PERMISSION, UNDO):
        grant_permiso(rol_ventas, permission)

    def to(value: str) -> None:
        db.merge(Configuracion(clave=serial_loading.SINCE, valor=value))
        db.commit()

    to(ONLY_TRIAL)
    return to


@pytest.fixture()
def seriar(client, auth_headers, switch):
    """`seriar(method, path, status, **what)` in Seriar productos."""

    def _call(method: str, path: str, status: int = 200, **what):
        r = client.request(method, f"{SERIALS}{path}", headers=auth_headers, **what)
        assert r.status_code == status, r.text
        return r.json()

    return _call


@pytest.fixture()
def scan(seriar):
    def _scan(order: dict, line: int, serial: str, status: int = 200) -> dict:
        ln = order["lines"][line]
        where = {"supplier_order_line_id": ln["id"], "item_id": ln["item_id"]}
        return seriar("POST", f"/purchases/N{order['id']}", status, json={"line": where, "serial": serial})

    return _scan


@pytest.fixture()
def count(receive):
    def _count(order: dict, *quantities: int, **more) -> dict:
        return receive("POST", f"/{order['id']}/recepcion/conteos", lines=units(order, *quantities), **more)

    return _count


def _todays(db, company: int, user_id: int, item_id: int, quantity: int, number: int = 1) -> int:
    """A purchase of today's with those units counted now."""
    if db.get(Proveedor, 1) is None:
        db.add(Proveedor(id=1, nombre="Demo de hoy"))
        db.flush()
    oc = {"oc_comp_id": 1, "oc_bra_id": 1, "oc_poh_id": number}
    order = PedidoCompra(
        numero=f"P-{number}", empresa_id=company, proveedor_id=1, moneda="ARS", monto=100, estado="recibido",
        creado_por_id=user_id, **oc,
    )  # fmt: skip
    db.add(order)
    db.flush()
    db.add(
        PedidoCompraIngreso(
            pedido_id=order.id, pod_id=1, item_id=item_id, cantidad_recibida=quantity, usuario_id=user_id, **oc
        )
    )
    db.commit()
    return order.id


def _file(seriar, item_id: int, *serials: str, save: bool = True, **data) -> dict:
    body = {"item_id": item_id, "save": save, **data}
    return seriar("POST", "/file", files={"file": ("a.txt", "\n".join(serials).encode())}, data=body)["columns"][0]


def _kinds(receive, order: dict) -> list[str]:
    return [e["kind"] for e in receive("GET", f"/{order['id']}")["events"]]


def _reception(receive, order: dict) -> tuple:
    """Its state, what it says of the serials and how many each line has."""
    got = receive("GET", f"/{order['id']}/recepcion")
    return got["reception"], got["serials"], [ln["serials"] for ln in got["lines"]]


def _loaded(db) -> int:
    return db.query(SerialUnit).filter(SerialUnit.removed_at.is_(None)).count()


@pytest.mark.parametrize("how", [ONLY_TRIAL, ON])
def test_it_is_controlled_with_the_last_serial(received, receive, switch, seriar, scan, count, db, how) -> None:
    switch(how)
    order = received()
    assert _reception(receive, order) == ("recibido", {"on": True, "loaded": 0, "products": 0}, [0, 0, None])
    seriar("GET", f"/purchases/N{order['id']}", 404)  # nobody counted it yet
    assert count(order, 6, 4, 5)["reception"] == "recibido"
    receive("POST", f"/{order['id']}/recepcion/conteos", 400, lines=[], missing_text="Falta algo")  # it is all here

    (listed,) = seriar("GET", "/purchases")["purchases"]
    assert (listed["id"], listed["number"], listed["supplier"], listed["state"]) == (
        f"N{order['id']}", order["number"], "Proveedor de Prueba 1", "recibido",
    )  # fmt: skip
    assert (listed["products"], listed["missing"]) == (2, 10)
    assert {p["item_id"]: p["missing"] for p in seriar("GET", "/products")} == {SCREEN: 6, MEMORY: 4}

    for n in range(6):
        assert scan(order, 0, f"MON-{n}")["rejected"] is None
    assert "Sobra 1" in str(scan(order, 0, "MON-9", 409))
    for n in range(3):
        assert scan(order, 1, f"MEM-{n}")["purchase"]["state"] == "recibido"
    assert _reception(receive, order)[0] == "recibido"
    last = scan(order, 1, "MEM-3")["purchase"]
    assert (last["state"], last["missing"], [(ln["pending"], len(ln["units"])) for ln in last["lines"]]) == (
        "controlado", 0, [(0, 6), (0, 4)],
    )  # fmt: skip
    assert _reception(receive, order) == ("controlado", {"on": True, "loaded": 10, "products": 2}, [6, 4, None])
    assert serial_units.stock(db, [SCREEN, MEMORY]) == {SCREEN: 6, MEMORY: 4}
    assert _kinds(receive, order)[:2] == ["serials_complete", "recepcion_registrada"]
    # Finished, it leaves the list and is found by its number, to correct a serial.
    assert seriar("GET", "/purchases")["purchases"] == []
    assert [p["id"] for p in seriar("GET", f"/purchases?q={order['number']}")["purchases"]] == [f"N{order['id']}"]

    # Its units leave today's columns empty: the wipe of Compras goes by them.
    unit = db.query(SerialUnit).filter_by(serial="MON-0").one()
    assert (unit.pedido_id, unit.pod_id, unit.supplier_order_id) == (None, None, order["id"])
    assert seriar("DELETE", f"/{unit.id}")["state"] == "recibido"
    assert _kinds(receive, order)[0] == "serials_missing"
    assert serial_units.lines_over(db) == []


def test_off_it_is_as_without_serials(received, receive, switch, seriar, count) -> None:
    switch(OFF)
    order = received()
    assert count(order, 6, 4, 5)["reception"] == "controlado"
    assert _reception(receive, order) == ("controlado", None, [None, None, None])
    assert seriar("GET", "/purchases") == {"enabled": False, "purchases": [], "more": False}


def test_with_units_missing_the_serials_do_not_control_it(received, receive, scan, count) -> None:
    order = received()
    assert count(order, 2, missing_text="Falta casi todo")["reception"] == "con_faltantes"
    for serial in ("A", "B"):
        assert scan(order, 0, serial)["purchase"]["state"] == "con_faltantes"
    # The rest came: it waits for its serials, and nothing is missing any more.
    whole = count(order, 4, 4, 5)
    assert (whole["reception"], whole["missing_text"]) == ("recibido", None)


def test_a_file_takes_the_only_one_that_waits_and_asks_between_two(
    received, receive, seriar, scan, count, db, company, active_user
) -> None:
    order = received()
    count(order, 6, 4, 5)
    column = _file(seriar, SCREEN, "A", "B")
    assert (column["purchase"], column["enters"], column["waiting"]) == (order["number"], 2, 6)

    # One of today's waits for the same product: it is asked, never guessed.
    todays = _todays(db, company, active_user.id, SCREEN, 3)
    column = _file(seriar, SCREEN, "C", "D")
    assert column["enters"] == 0
    assert {(p["pedido_id"], p["number"], p["missing"]) for p in column["purchases"]} == {
        (todays, "P-1", 3),
        (f"N{order['id']}", order["number"], 4),
    }
    for chosen, serial in ((todays, "C"), (f"N{order['id']}", "D")):
        answered = json.dumps({"0": {"pedido_id": chosen}})
        assert _file(seriar, SCREEN, serial, choices=answered)["enters"] == 1
    assert _file(seriar, SCREEN, "E", pedido_id=f"N{order['id']}")["enters"] == 1  # opened from it: no question
    came = {u.serial: (u.pedido_id, u.supplier_order_id) for u in db.query(SerialUnit)}
    assert came == {**dict.fromkeys("ABDE", (None, order["id"])), "C": (todays, None)}
    listed = {p["id"]: p["missing"] for p in seriar("GET", "/purchases")["purchases"]}
    assert listed == {todays: 2, f"N{order['id']}": 6}


def test_two_with_the_same_number_are_two_purchases(received, seriar, scan, count, db, company, active_user) -> None:
    order = received()
    count(order, 6, 4, 5)
    todays = _todays(db, company, active_user.id, SCREEN, 3)
    if todays != order["id"]:  # the same id in each table
        db.add(
            PedidoCompra(
                id=order["id"], numero="P-same", empresa_id=company, proveedor_id=1, moneda="ARS", monto=1,
                estado="recibido", creado_por_id=active_user.id, oc_comp_id=1, oc_bra_id=1, oc_poh_id=9,
            )
        )  # fmt: skip
        db.flush()
        db.query(PedidoCompraIngreso).update({"pedido_id": order["id"]})
        db.commit()
    scan(order, 0, "A")
    assert serial_units.loaded_in(db, NewOrder(order["id"])) == (1, 1)
    assert serial_units.loaded_in(db, order["id"]) == (0, 0)
    (line,) = serial_units.of_purchase(db, order["id"])
    assert (int(line.arrived), line.serials) == (3, 0)
    assert [(u.arrived, u.serials) for u in serial_units.of_purchase(db, NewOrder(order["id"]))] == [
        (6, 1), (4, 0), (5, 0),
    ]  # fmt: skip


def test_undoing_the_count_takes_all_its_serials_out(received, receive, scan, count, db, active_user) -> None:
    order = received()
    path = f"/{order['id']}/recepcion"
    count(order, 6, 4, 5)
    for line, serial in ((0, "A"), (0, "B"), (1, "C")):
        scan(order, line, serial)
    refused = str(receive("POST", f"{path}/revertir-control", 409))
    assert "tiene 3 series cargadas" in refused and "«Deshacer el control y sacar las series»" in refused
    receive("POST", f"{path}/deshacer-recibido", 409)
    assert "ahora son 3" in str(receive("POST", f"{path}/undo-control-with-serials", 409, serials=2))
    assert _loaded(db) == 3
    undone = receive("POST", f"{path}/undo-control-with-serials", serials=3)
    assert (undone["reception"], undone["serials"]["loaded"]) == ("recibido", 0)
    assert [ln["counted"] for ln in undone["lines"]] == [0, 0, 0]
    event = receive("GET", f"/{order['id']}")["events"][0]
    assert (event["kind"], event["data"]["serials"]) == (
        "recepcion_undo_control",
        [{"item_id": SCREEN, "serial": "A"}, {"item_id": SCREEN, "serial": "B"}, {"item_id": MEMORY, "serial": "C"}],
    )
    assert {u.removed_by_id for u in db.query(SerialUnit)} == {active_user.id}
    count(order, 6, 4, 5)
    assert scan(order, 0, "A")["rejected"] is None  # they can be loaded again


@pytest.mark.parametrize("returned", [False, True])
def test_one_that_is_or_was_in_a_sale_stops_all_of_it(received, receive, scan, count, db, active_user, returned):
    order = received()
    count(order, 6, 4, 5)
    for serial in ("A", "B"):
        scan(order, 0, serial)
    sale = VentaPedido(canal="fuera", estado="borrador")
    db.add(sale)
    db.flush()
    unit = db.query(SerialUnit).filter_by(serial="B").one()
    gone = {"returned": True, "removed_at": unit.created_at, "removed_by_id": active_user.id} if returned else {}
    db.add(SaleUnit(sale_id=sale.id, item_id=SCREEN, serial_unit_id=unit.id, **gone))
    db.commit()
    said = str(receive("POST", f"/{order['id']}/recepcion/undo-control-with-serials", 409, serials=2))
    assert f"No se tocó nada: B {'volvió de' if returned else 'está en'} la venta N° {sale.id}" in said
    assert (_loaded(db), db.query(SupplierOrderReceipt).filter_by(step="count").count()) == (2, 3)


def test_undoing_with_serials_asks_for_its_own_permission(
    client, auth_headers, rol_ventas, grant_permiso, company
) -> None:
    for permission in (TRIAL, RECEIVE):
        grant_permiso(rol_ventas, permission)
    path = "/api/administracion/compras-nuevas/pedidos/1/recepcion/undo-control-with-serials"
    r = client.post(path, headers=auth_headers, json={"serials": 1})
    assert r.status_code == 403 and UNDO in r.text


def test_the_same_product_on_two_lines_counts_each_with_its_serials(approved, receive, scan, count) -> None:
    order = approved(lines=[product_line(quantity=2), product_line(quantity=1)])
    receive("POST", f"/{order['id']}/cuenta-corriente")
    receive("POST", f"/{order['id']}/recepcion/recibido")
    count(order, 2, 1)
    scan(order, 1, "A")
    assert _reception(receive, order)[2] == [0, 1]
    assert "Sobra 1" in scan(order, 1, "B", 409)["error"]["message"]
    scan(order, 0, "B")
    assert _reception(receive, order)[2] == [1, 1]


def test_who_does_not_use_trial_products_does_not_see_them(
    received, seriar, scan, count, db, company, active_user
) -> None:
    order = received()
    count(order, 6, 4, 5)
    scan(order, 0, "A")
    todays = _todays(db, company, active_user.id, SCREEN, 3)
    trial = select(Permiso.id).where(Permiso.codigo == TRIAL)
    db.query(RolPermisoBase).filter(RolPermisoBase.permiso_id.in_(trial)).delete()
    db.commit()
    assert [p["id"] for p in seriar("GET", "/purchases")["purchases"]] == [todays]
    assert seriar("GET", f"/purchases?q={order['number']}")["purchases"] == []
    assert {p["item_id"]: p["missing"] for p in seriar("GET", "/products")} == {SCREEN: 3}
    seriar("GET", f"/purchases/N{order['id']}", 404)
    scan(order, 0, "B", 404)
    assert _file(seriar, SCREEN, "C", save=False, pedido_id=f"N{order['id']}")["purchase"] == "P-1"
    seriar("DELETE", f"/{db.query(SerialUnit).one().id}", 404)
    db.expire_all()
    assert _loaded(db) == 1


@pytest.mark.parametrize("wrong", ["N0", "N", "NN1", "n1", "N-1", "x"])
def test_a_purchase_that_is_not_one(seriar, wrong) -> None:
    seriar("GET", f"/purchases/{wrong}", 422)


def test_turned_on_and_off_none_is_stuck(received, receive, switch, seriar, scan, count, db, monkeypatch) -> None:
    switch(OFF)
    done, half = received(), received()
    count(done, 6, 4, 5)  # controlled before it is turned on: its serials are not asked for
    count(half, 6, keep_open=True)
    db.query(SupplierOrderReceipt).update({"created_at": "2026-12-01T12:00:00+00:00"})
    db.commit()
    monkeypatch.setattr(serials_switch, "get_background_db", lambda: nullcontext(db))
    serials_switch.main(["--encender", "--solo-prueba", "--desde", "2026-12-10"])
    assert [p["id"] for p in seriar("GET", "/purchases")["purchases"]] == [f"N{half['id']}"]
    assert "ya estaba controlada" in str(seriar("GET", f"/purchases/N{done['id']}", 404))
    assert _reception(receive, done)[1] is None

    whole = received()
    count(whole, 6, 4, 5)
    not_counted = received()
    scan(whole, 0, "A")
    serials_switch.main(["--apagar"])
    db.expire_all()
    states = {o.id: o.reception for o in db.query(SupplierOrder)}
    assert [states[o["id"]] for o in (done, half, whole, not_counted)] == [
        "controlado", "recibido", "controlado", "recibido",
    ]  # fmt: skip
    assert receive("GET", f"/{whole['id']}")["events"][0]["kind"] == "serials_turned_off"
    assert _reception(receive, whole)[1] == {"on": False, "loaded": 1, "products": 1}
    assert _loaded(db) == 1
