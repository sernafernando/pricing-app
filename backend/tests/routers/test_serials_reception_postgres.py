"""The reception of a purchase that needs serials, and undoing it with all of them, on Postgres. Invented data."""

from __future__ import annotations

from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.combo_componente import ComboComponente
from app.models.compra_evento import CompraEvento
from app.models.configuracion import Configuracion
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.sale_unit import SaleUnit
from app.models.serial_unit import SerialUnit
from app.models.usuario import Usuario
from app.models.venta_pedido import VentaPedido
from app.scripts import serials_switch
from app.services import recepcion_service, serial_loading
from app.services.oc_mirror_sync_service import recalcular_estado_controlado
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_serial_units_postgres import BEFORE, URL, _counted, _message, _scan, http  # noqa: F401
from tests.services.test_serial_units_postgres import MONITOR, MOUSE, NOTEBOOK, _purchase, world  # noqa: F401

pytestmark = pytest.mark.postgres

COMPRAS = "/api/administracion/compras/pedidos"


@pytest.fixture()
def order(http: TestClient, world: Session) -> int:  # noqa: F811
    """It arrived and nobody counted it: 2 monitors, 1 notebook, 5 mice (no serial)."""
    _allow(world, serial_loading.PERMISSION, recepcion_service.PERMISO_RECEPCION)
    pedido_id = _purchase(world, 1, "recibido")
    for pod_id, (item_id, units) in enumerate(((MONITOR, 2), (NOTEBOOK, 1), (MOUSE, 5)), start=1):
        world.add(PurchaseOrderDetail(comp_id=1, bra_id=1, poh_id=1, pod_id=pod_id, item_id=item_id, pod_qty=units))
    return _still_open(world, pedido_id)


def _still_open(db: Session, pedido_id: int) -> int:
    """Not controlled when it was turned on: the counts of these tests are of today, before the day of the switch."""
    known = db.get(Configuracion, serial_loading.OPEN)
    ids = [known.valor] if known else []
    db.merge(Configuracion(clave=serial_loading.OPEN, valor=",".join([*ids, str(pedido_id)])))
    db.commit()
    return pedido_id


def _purchase_with_lines(db: Session, number: int) -> int:
    pedido_id = _purchase(db, number, "recibido")
    db.add(PurchaseOrderDetail(comp_id=1, bra_id=1, poh_id=number, pod_id=11, item_id=MOUSE, pod_qty=2))
    return _still_open(db, pedido_id)


def _allow(db: Session, *permissions: str) -> None:
    db.get(Usuario, 1)._permisos_cache = set(permissions)


def _count(http: TestClient, order: int, *units: int, **data) -> str:  # noqa: F811
    """Counts those units of each line; the state it is left in."""
    lines = [{"pod_id": pod_id, "cantidad_recibida": n} for pod_id, n in enumerate(units, start=1)]
    r = http.post(f"{COMPRAS}/{order}/recepcion/ingresos", json={"lineas": lines, **data})
    assert r.status_code == 201, r.text
    return r.json()["estado_nuevo"]


def _state(db: Session, order: int) -> str:
    db.expire_all()
    return db.get(PedidoCompra, order).estado


def _serials(http: TestClient, order: int) -> tuple[dict | None, list[int | None]]:  # noqa: F811
    body = http.get(f"{COMPRAS}/{order}/recepcion/saldos").json()
    return body["serials"], [line["serials"] for line in body["lineas"]]


def _events(db: Session, order: int) -> list[str]:
    return [e.tipo for e in db.query(CompraEvento).filter_by(entidad_id=order).order_by(CompraEvento.id)]


def test_it_is_controlled_with_the_last_serial(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    assert _serials(http, order) == ({"on": True, "loaded": 0, "products": 0}, [0, 0, None])
    assert _count(http, order, 2, 1, 5) == "recibido"
    for item_id, serial, pod_id in ((MONITOR, "A", 1), (MONITOR, "B", 1)):
        assert _scan(http, order, item_id, serial, pod_id).status_code == 200
    assert _state(world, order) == "recibido"
    assert _scan(http, order, NOTEBOOK, "C", 2).json()["purchase"]["state"] == "controlado"
    assert _state(world, order) == "controlado"
    assert _serials(http, order) == ({"on": True, "loaded": 3, "products": 2}, [2, 1, None])
    assert _events(world, order) == ["recepcion_registrada", "recepcion_registrada"]


def test_a_file_with_the_last_ones_controls_it_too(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    _count(http, order, 2, 1, 5)
    for item_id, content, state in ((MONITOR, b"A\nB", "recibido"), (NOTEBOOK, b"C", "controlado")):
        data = {"operador_id": 1, "item_id": item_id, "save": True}
        assert http.post(f"{URL}/file", files={"file": ("a.txt", content)}, data=data).status_code == 200
        assert _state(world, order) == state


def test_taking_one_out_leaves_it_without_control(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    _count(http, order, 2, 1, 5)
    for item_id, serial, pod_id in ((MONITOR, "A", 1), (MONITOR, "B", 1), (NOTEBOOK, "C", 2)):
        _scan(http, order, item_id, serial, pod_id)
    unit = world.query(SerialUnit).filter_by(serial="B").one().id
    assert http.delete(f"{URL}/{unit}", params={"operador_id": 1}).json()["state"] == "recibido"
    assert _state(world, order) == "recibido"
    _scan(http, order, MONITOR, "B2")
    assert _state(world, order) == "controlado"


def test_saving_to_go_on_later_does_not_say_anything_is_missing(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    assert _count(http, order, 1, 0, 5, keep_open=True) == "recibido"
    _scan(http, order, MONITOR, "A")
    assert _state(world, order) == "recibido"  # every counted one has its serial, and units are still to arrive
    # Units missing can be said with serials to load.
    assert _count(http, order, 1, 0, 0, faltantes_texto="Falta la notebook") == "con_faltantes"
    _scan(http, order, MONITOR, "B")
    assert _state(world, order) == "con_faltantes"
    assert _count(http, order, 0, 1, 0) == "recibido"
    _scan(http, order, NOTEBOOK, "C", 2)
    assert _state(world, order) == "controlado"


def test_what_is_missing_can_be_said_after_saving_the_count(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    assert _count(http, order, 2, 0, 5, keep_open=True) == "recibido"
    assert _count(http, order, 0, 0, 0) == "recibido"  # nothing counted and nothing said: nothing happens
    assert _count(http, order, 0, 0, 0, faltantes_texto="Falta la notebook") == "con_faltantes"
    assert _events(world, order) == ["recepcion_registrada", "recepcion_con_faltantes"]


def test_saving_to_go_on_later_keeps_what_was_said_missing(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    assert _count(http, order, 1, 0, 0, faltantes_texto="Falta el resto") == "con_faltantes"
    assert _count(http, order, 0, 0, 2, keep_open=True) == "con_faltantes"


def test_turned_off_nothing_changes(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    world.query(Configuracion).filter_by(clave=serial_loading.SINCE).delete()
    world.commit()
    assert _serials(http, order) == (None, [None, None, None])
    assert _count(http, order, 2, 1, 5) == "controlado"
    missing = http.post(
        f"{COMPRAS}/{_purchase_with_lines(world, 2)}/recepcion/ingresos",
        json={"lineas": [{"pod_id": 11, "cantidad_recibida": 1}], "keep_open": True},
    )
    assert missing.status_code == 422  # what is missing has to be said, as always
    assert http.post(f"{COMPRAS}/{order}/recepcion/revertir-control").json()["estado_nuevo"] == "recibido"
    assert http.post(f"{COMPRAS}/{order}/recepcion/revertir-control").status_code == 409


def test_without_the_combos_the_purchase_can_still_be_seen(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    _count(http, order, 1, 0, 0, keep_open=True)
    _scan(http, order, MONITOR, "A")
    world.query(ComboComponente).delete()
    world.commit()
    assert _serials(http, order) == ({"on": False, "loaded": 1, "products": 1}, [None, None, None])
    world.query(SerialUnit).delete()
    world.commit()
    assert _serials(http, order) == (None, [None, None, None])


def test_a_count_that_waits_for_its_serials_can_be_undone(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    _count(http, order, 2, 1, 5)
    refused = _message(http.post(f"{COMPRAS}/{order}/recepcion/deshacer-recibido"))
    assert (refused[0], "«Revertir control»" in refused[1]) == (409, True)
    r = http.post(f"{COMPRAS}/{order}/recepcion/revertir-control").json()
    assert (r["estado_nuevo"], r["ingresos_eliminados"]) == ("recibido", 3)
    assert http.post(f"{COMPRAS}/{order}/recepcion/revertir-control").status_code == 409  # nothing counted any more


@pytest.mark.parametrize("last", ["C", None])  # controlled, or waiting for one serial
def test_undoing_the_control_with_all_its_serials(
    http: TestClient,  # noqa: F811
    world: Session,  # noqa: F811
    order: int,
    last: str | None,
) -> None:
    _count(http, order, 2, 1, 5)
    for item_id, serial, pod_id in ((MONITOR, "A", 1), (MONITOR, "B", 1), (NOTEBOOK, last, 2)):
        if serial:
            _scan(http, order, item_id, serial, pod_id)
    loaded = 3 if last else 2
    undo = f"{COMPRAS}/{order}/recepcion/undo-control-with-serials"

    # The usual buttons say how it is done and by whom, and touch nothing.
    for action in ["revertir-control"] + ([] if last else ["deshacer-recibido"]):
        refused = http.post(f"{COMPRAS}/{order}/recepcion/{action}")
        status, message = _message(refused)
        assert (status, f"tiene {loaded} series cargadas" in message) == (409, True), message
        assert "«Deshacer el control y sacar las series»" in message and "un administrador" in message
    assert http.post(undo, json={"serials": loaded}).status_code == 403

    _allow(world, recepcion_service.PERMISSION_UNDO_WITH_SERIALS)
    assert http.post(undo, json={"serials": loaded - 1}).status_code == 409  # not what the person was told
    assert world.query(SerialUnit).filter(SerialUnit.removed_at.is_(None)).count() == loaded
    r = http.post(undo, json={"serials": loaded}).json()
    assert (r["estado_nuevo"], r["ingresos_eliminados"], r["serials_taken_out"]) == ("recibido", 3, loaded)

    world.expire_all()
    assert world.query(PedidoCompraIngreso).filter_by(pedido_id=order).count() == 0
    assert {(u.removed_at is None, u.removed_by_id) for u in world.query(SerialUnit)} == {(False, 1)}
    event = world.query(CompraEvento).filter_by(entidad_id=order, tipo="recepcion_undo_control").one()
    expected = [(MONITOR, "A"), (MONITOR, "B"), (NOTEBOOK, "C")][:loaded]
    assert (event.usuario_id, [(s["item_id"], s["serial"]) for s in event.payload["serials"]]) == (1, expected)
    # They can be loaded again.
    _allow(world, serial_loading.PERMISSION, recepcion_service.PERMISO_RECEPCION)
    _count(http, order, 2, 1, 5)
    assert _scan(http, order, MONITOR, "A").json()["rejected"] is None


def test_a_change_in_the_order_does_not_control_it_without_its_serials(
    http: TestClient,  # noqa: F811
    world: Session,  # noqa: F811
    order: int,
) -> None:
    """Compras lowers a quantity in GBP, or corrects what was left over: nothing is missing any more but the serials."""
    _count(http, order, 2, 0, 5, faltantes_texto="Falta la notebook")
    world.query(PurchaseOrderDetail).filter_by(pod_id=2).update({"pod_qty": 0})
    assert recalcular_estado_controlado(world, world.get(PedidoCompra, order))["despues"] == "recibido"
    # One controlled before it was turned on has its serials in GBP: it stays.
    old = world.get(PedidoCompra, _counted(world, 2, (MONITOR, 1), day=BEFORE))
    assert recalcular_estado_controlado(world, old) is None
    assert old.estado == "controlado"


def test_an_old_one_that_gbp_reopens_for_a_moment_is_controlled_again(http: TestClient, world: Session) -> None:  # noqa: F811
    """Controlled before it was turned on: its serials are in GBP. GBP raises the line and puts it back."""
    old = world.get(PedidoCompra, _counted(world, 1, (MONITOR, 3), day=BEFORE))
    world.add(PurchaseOrderDetail(comp_id=1, bra_id=1, poh_id=1, pod_id=1, item_id=MONITOR, pod_qty=4))
    world.flush()
    assert recalcular_estado_controlado(world, old)["despues"] == "con_faltantes"
    world.commit()
    assert http.get(f"{URL}/purchases").json()["purchases"] == []
    world.query(PurchaseOrderDetail).filter_by(pod_id=1).update({"pod_qty": 3})
    assert recalcular_estado_controlado(world, old)["despues"] == "controlado"


def test_turning_it_off_half_way_leaves_no_purchase_stuck(
    http: TestClient,  # noqa: F811
    world: Session,  # noqa: F811
    order: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each one ends as the count alone says, as if it had never been on, and can be undone as always."""
    _count(http, order, 2, 1, 5)
    half = _purchase_with_lines(world, 2)
    lines = [{"pod_id": 11, "cantidad_recibida": 1}]
    r = http.post(f"{COMPRAS}/{half}/recepcion/ingresos", json={"lineas": lines, "keep_open": True})
    not_counted = _purchase_with_lines(world, 3)
    assert (r.json()["estado_nuevo"], _state(world, order)) == ("recibido", "recibido")
    monkeypatch.setattr(serials_switch, "get_background_db", lambda: nullcontext(world))
    serials_switch.main(["--apagar"])
    assert [_state(world, i) for i in (order, half, not_counted)] == ["controlado", "con_faltantes", "recibido"]
    assert _events(world, order)[-1] == "recepcion_registrada"
    for pedido_id in (order, half):
        assert http.post(f"{COMPRAS}/{pedido_id}/recepcion/revertir-control").json()["estado_nuevo"] == "recibido"


def _sell(db: Session, *serials: str) -> int:
    sale = VentaPedido(canal="fuera", estado="borrador")
    db.add(sale)
    db.flush()
    for unit in db.query(SerialUnit).filter(SerialUnit.serial.in_(serials)):
        db.add(SaleUnit(sale_id=sale.id, item_id=unit.item_id, serial_unit_id=unit.id))
    db.commit()
    return sale.id


def test_serials_that_are_in_a_sale_do_not_come_out(http: TestClient, world: Session, order: int) -> None:  # noqa: F811
    """It says which ones and in which sale, and touches nothing."""
    _count(http, order, 2, 1, 5)
    for item_id, serial, pod_id in ((MONITOR, "A", 1), (MONITOR, "B", 1), (NOTEBOOK, "C", 2)):
        _scan(http, order, item_id, serial, pod_id)
    one, other = _sell(world, "A", "C"), _sell(world, "B")
    _allow(world, recepcion_service.PERMISSION_UNDO_WITH_SERIALS)
    r = http.post(f"{COMPRAS}/{order}/recepcion/undo-control-with-serials", json={"serials": 3})
    assert r.status_code == 409
    assert (
        f"No se tocó nada: A, C están en la venta N° {one}; B está en la venta N° {other}. "
        "Las series que ya pasaron por una venta no se pueden sacar." in r.text
    )
    assert _state(world, order) == "controlado"
    assert world.query(SerialUnit).filter(SerialUnit.removed_at.is_(None)).count() == 3
    _allow(world, serial_loading.PERMISSION)
    unit = world.query(SerialUnit).filter_by(serial="B").one().id
    refused = _message(http.delete(f"{URL}/{unit}", params={"operador_id": 1}))
    assert refused == (409, f"No se puede sacar: B está en la venta N° {other}. Primero sacala de la venta")
    # Annulled, its units are free and come out again.
    world.query(SaleUnit).update({"removed_at": "2027-01-11"})
    world.commit()
    assert http.delete(f"{URL}/{unit}", params={"operador_id": 1}).status_code == 200
