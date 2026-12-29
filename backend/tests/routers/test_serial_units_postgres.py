"""Seriar productos over HTTP (`routers/serial_units`): off until its switch, by scan, with the operator's PIN."""

from __future__ import annotations

import importlib.util
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.main import app
from app.models.configuracion import Configuracion
from app.models.operador import Operador
from app.models.operador_config_tab import OperadorConfigTab
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.producto import ProductoERP
from app.models.serial_unit import SerialUnit
from app.models.tb_item_serials import TbItemSerial
from app.models.usuario import Usuario
from app.scripts import serials_switch
from app.services import serial_loading
from tests.migrations.test_migration_mail_buzones_postgres import _DDL
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.services.sell._schema import throwaway_schema
from tests.services.test_serial_units_postgres import (  # noqa: F401
    COMBO,
    MONITOR,
    MOUSE,
    NOTEBOOK,
    _arrive,
    _purchase,
    world,
)

pytestmark = pytest.mark.postgres

URL = "/api/serial-units"
MIGRATION = Path(__file__).parents[2] / "alembic" / "versions" / "20270208_load_serials_permission.py"


@pytest.fixture()
def http(world: Session, client: TestClient) -> Iterator[TestClient]:  # noqa: F811
    """Turned on since 10/01/2027, asking for the PIN; Pat's is operator 1."""
    user = world.get(Usuario, 1)
    user._permisos_cache = {serial_loading.PERMISSION}
    app.dependency_overrides[get_current_user] = lambda: user
    world.add(Configuracion(clave=serial_loading.SINCE, valor="2027-01-10"))
    world.add(OperadorConfigTab(tab_key="scan", page_path="/seriar-productos", label="Seriar", timeout_minutos=15))
    # Committed (inside the test's transaction): a refusal rolls back, and would take the test's data with it.
    world.commit()
    return client


BEFORE = "2027-01-10T02:59:00+00:00"  # the day before it was turned on, 23:59


def _counted(
    db: Session,
    number: int,
    *units: tuple[int, int],
    day: str = "2027-01-10T03:00:00+00:00",
    state: str = "controlado",
) -> int:
    """A purchase counted at that moment (by default, the first minute of the day it was turned on). One from before and
    not controlled was still open when it was turned on."""
    pedido_id = _purchase(db, number, state)
    for pod_id, (item_id, arrived) in enumerate(units, start=1):
        _arrive(db, pedido_id, arrived, item_id, pod_id)
    db.query(PedidoCompraIngreso).filter_by(pedido_id=pedido_id).update({"created_at": datetime.fromisoformat(day)})
    if day == BEFORE and state != "controlado":
        db.merge(Configuracion(clave=serial_loading.OPEN, valor=str(pedido_id)))
    db.commit()
    return pedido_id


def _list(http: TestClient, **params: str) -> list[tuple]:
    r = http.get(f"{URL}/purchases", params=params)
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True
    return [(p["number"], p["products"], p["missing"]) for p in r.json()["purchases"]]


def _scan(http: TestClient, pedido_id: int, item_id: int, serial: str, pod_id: int = 1, operador_id: int | None = 1):
    line = {"oc_comp_id": 1, "oc_bra_id": 1, "oc_poh_id": 1, "pod_id": pod_id, "item_id": item_id}
    return http.post(f"{URL}/purchases/{pedido_id}", json={"line": line, "serial": serial, "operador_id": operador_id})


def _message(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["message"]


def test_the_purchases_that_wait_for_serials(http: TestClient, world: Session) -> None:  # noqa: F811
    _counted(world, 1, (MONITOR, 6), (MOUSE, 50), (COMBO, 1), (NOTEBOOK, 2))
    _counted(world, 2, (MOUSE, 5))  # nothing with serial
    _counted(world, 3, (MONITOR, 1), day=BEFORE)  # already controlled: its serials are in GBP
    _counted(world, 4, (MONITOR, 1), day="2027-01-12T12:00:00+00:00")
    assert _list(http) == [("P-4", 1, 1), ("P-1", 2, 8)]
    assert _list(http, q="p-1") == [("P-1", 2, 8)]
    assert _list(http, q="demo") == [("P-4", 1, 1), ("P-1", 2, 8)]
    assert _list(http, q="%") == []


def test_one_scan_one_unit_until_the_purchase_is_done(http: TestClient, world: Session) -> None:  # noqa: F811
    pedido_id = _counted(world, 1, (MONITOR, 2), (MOUSE, 5))
    r = _scan(http, pedido_id, MONITOR, " SN-1 ")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rejected"] is None
    purchase = body["purchase"]
    assert {k: purchase[k] for k in ("number", "supplier", "arrived_on", "state", "products", "missing")} == {
        "number": "P-1",
        "supplier": "Demo",
        "arrived_on": "2027-01-10",
        "state": "recibido",  # it is controlled again with the last serial
        "products": 1,
        "missing": 1,
    }
    (line,) = purchase["lines"]
    assert (line["code"], line["name"], line["arrived"], line["pending"]) == ("MON-1", "MON-1", 2, 1)
    assert [u["serial"] for u in line["units"]] == ["SN-1"]
    unit = world.query(SerialUnit).one()
    assert (unit.usuario_id, unit.operador_id) == (1, 1)

    assert _scan(http, pedido_id, MONITOR, "SN-2").json()["purchase"]["state"] == "controlado"
    assert _list(http) == []
    assert http.get(f"{URL}/purchases/{pedido_id}").json()["lines"][0]["pending"] == 0
    assert _message(_scan(http, pedido_id, MONITOR, "SN-3")) == (409, "Sobra 1: llegaron 2 y ya tienen serie 2")


def test_a_wrong_scan_says_why_and_loads_nothing(http: TestClient, world: Session) -> None:  # noqa: F811
    world.add(ProductoERP(item_id=MOUSE, codigo="7790000000017", descripcion="Mouse demo", activo=True))
    pedido_id = _counted(world, 1, (MONITOR, 2))
    _scan(http, pedido_id, MONITOR, "SN-1")

    taken = _scan(http, pedido_id, MONITOR, "sn-1").json()
    assert (taken["rejected"]["code"], taken["purchase"]["missing"]) == ("taken", 1)
    assert taken["rejected"]["reason"].startswith("Es de MON-1: la cargó Pat el ")
    ean = _scan(http, pedido_id, MONITOR, "7790000000017").json()["rejected"]
    assert (ean["code"], ean["reason"]) == ("ean", "Es el EAN de Mouse demo, no una serie")
    assert world.query(SerialUnit).count() == 1


@pytest.mark.parametrize("state", ["recibido", "con_faltantes"])
def test_a_purchase_not_controlled_yet_when_it_was_turned_on_comes_in(
    http: TestClient,  # noqa: F811
    world: Session,  # noqa: F811
    state: str,
) -> None:
    pedido_id = _counted(world, 1, (MONITOR, 2), day=BEFORE, state=state)
    assert _list(http) == [("P-1", 1, 2)]
    # The rest arrives and it ends controlled: it stays, with what was counted before too.
    line = _arrive(world, pedido_id, 1, MONITOR, 1)
    world.query(PedidoCompraIngreso).filter_by(pedido_id=pedido_id, cantidad_recibida=1).update(
        {"created_at": datetime.fromisoformat("2027-01-15T12:00:00+00:00")}
    )
    world.get(PedidoCompra, pedido_id).estado = "controlado"
    world.commit()
    assert _list(http) == [("P-1", 1, 3)]
    assert _scan(http, pedido_id, line.item_id, "A").status_code == 200


def test_a_finished_purchase_is_found_by_searching_and_can_be_corrected(http: TestClient, world: Session) -> None:  # noqa: F811
    pedido_id = _counted(world, 1, (MONITOR, 1))
    _counted(world, 2, (MOUSE, 5))  # nothing with serial: there is nothing to correct
    _counted(world, 3, (MONITOR, 1), day=BEFORE)
    unit = _scan(http, pedido_id, MONITOR, "WRONG").json()["purchase"]["lines"][0]["units"][0]["id"]
    assert _list(http) == []
    assert _list(http, q="demo") == [("P-1", 1, 0)]
    assert http.delete(f"{URL}/{unit}", params={"operador_id": 1}).json()["missing"] == 1
    assert _list(http) == [("P-1", 1, 1)]


def test_a_purchase_that_cannot_be_serialised_says_why(http: TestClient, world: Session) -> None:  # noqa: F811
    no_order, not_counted = _purchase(world, 1), _purchase(world, 2)
    order = world.get(PedidoCompra, no_order)
    order.oc_comp_id = order.oc_bra_id = order.oc_poh_id = None
    world.commit()
    for pedido_id, why in ((no_order, "no tiene orden en GBP"), (not_counted, "todavía no contó"), (999, "no existe")):
        status, message = _message(http.get(f"{URL}/purchases/{pedido_id}"))
        assert (status, why in message) == (404, True), message


def test_a_serial_gbp_has_comes_with_a_notice(http: TestClient, world: Session) -> None:  # noqa: F811
    pedido_id = _counted(world, 1, (MONITOR, 2))
    world.add(TbItemSerial(comp_id=1, bra_id=1, is_id=1, item_id=NOTEBOOK, is_serial="G-1"))
    world.commit()
    first, second = (_scan(http, pedido_id, MONITOR, serial).json() for serial in ("G-1", "NEW"))
    assert (first["rejected"], first["notice"]) == (None, "En GBP esta serie es de otro producto: NOT-1")
    assert (second["notice"], second["purchase"]["missing"]) == (None, 0)


def test_a_cross_takes_the_unit_out(http: TestClient, world: Session) -> None:  # noqa: F811
    pedido_id = _counted(world, 1, (MONITOR, 1))
    unit_id = _scan(http, pedido_id, MONITOR, "SN-1").json()["purchase"]["lines"][0]["units"][0]["id"]
    assert _message(http.delete(f"{URL}/{unit_id}")) == (409, "Falta el PIN del operador")

    r = http.delete(f"{URL}/{unit_id}", params={"operador_id": 1})
    assert (r.status_code, r.json()["missing"], r.json()["lines"][0]["units"]) == (200, 1, [])
    assert world.get(SerialUnit, unit_id).removed_operador_id == 1
    assert http.delete(f"{URL}/{unit_id}", params={"operador_id": 1}).status_code == 409


def test_a_purchase_with_serials_loaded_here_stays_here(http: TestClient, world: Session) -> None:  # noqa: F811
    """Counted before it was turned on, and controlled after without counting anything else."""
    pedido_id = _counted(world, 1, (MONITOR, 2), day=BEFORE, state="con_faltantes")
    unit = _scan(http, pedido_id, MONITOR, "A").json()["purchase"]["lines"][0]["units"][0]["id"]
    world.get(PedidoCompra, pedido_id).estado = "controlado"
    world.commit()
    assert _list(http) == [("P-1", 1, 1)]
    assert http.delete(f"{URL}/{unit}", params={"operador_id": 1}).json()["missing"] == 2
    assert _scan(http, pedido_id, MONITOR, "B").status_code == 200


def test_the_list_says_when_there_are_more(  # noqa: F811
    http: TestClient,
    world: Session,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(serial_loading, "MAX_PURCHASES", 2)
    for number in (1, 2):
        _counted(world, number, (MONITOR, 1))
    assert http.get(f"{URL}/purchases").json()["more"] is False
    _counted(world, 3, (MONITOR, 1))
    answer = http.get(f"{URL}/purchases").json()
    assert (len(answer["purchases"]), answer["more"]) == (2, True)


def test_turning_it_on_again_keeps_its_day(world: Session, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(serials_switch, "get_background_db", lambda: nullcontext(world))
    serials_switch.main(["--encender", "--desde", "2026-12-01"])
    serials_switch.main(["--encender"])
    assert serial_loading.since(world).isoformat() == "2026-12-01"


def test_the_pin_while_the_screen_asks_for_it(http: TestClient, world: Session) -> None:  # noqa: F811
    world.add(Operador(id=2, pin="9999", nombre="Gone", activo=False))
    pedido_id = _counted(world, 1, (MONITOR, 2))
    assert _message(_scan(http, pedido_id, MONITOR, "A", operador_id=None)) == (409, "Falta el PIN del operador")
    for unknown in (2, 77):
        assert _scan(http, pedido_id, MONITOR, "A", operador_id=unknown).status_code == 409
    assert world.query(SerialUnit).count() == 0
    world.query(OperadorConfigTab).update({"activo": False})
    world.commit()
    assert _scan(http, pedido_id, MONITOR, "A", operador_id=None).status_code == 200


@pytest.mark.parametrize("value", [None, ""])
def test_nothing_while_it_is_off(http: TestClient, world: Session, value: str | None) -> None:  # noqa: F811
    pedido_id = _counted(world, 1, (MONITOR, 1))
    unit_id = _scan(http, pedido_id, MONITOR, "A").json()["purchase"]["lines"][0]["units"][0]["id"]
    switch = world.query(Configuracion).filter_by(clave=serial_loading.SINCE)
    switch.delete() if value is None else switch.update({"valor": value})
    world.commit()
    assert http.get(f"{URL}/purchases").json() == {"enabled": False, "purchases": [], "more": False}
    assert http.get(f"{URL}/purchases/{pedido_id}").status_code == 404
    assert _scan(http, pedido_id, MONITOR, "B").status_code == 404
    assert http.delete(f"{URL}/{unit_id}", params={"operador_id": 1}).status_code == 404
    assert world.query(SerialUnit).filter(SerialUnit.removed_at.is_(None)).count() == 1


def test_a_purchase_from_before_is_not_of_this_screen(http: TestClient, world: Session) -> None:  # noqa: F811
    pedido_id = _counted(world, 1, (MONITOR, 1), day=BEFORE)
    status, message = _message(http.get(f"{URL}/purchases/{pedido_id}"))
    assert (status, "ya estaba controlada" in message) == (404, True)
    assert _scan(http, pedido_id, MONITOR, "A").status_code == 404
    assert http.get(f"{URL}/purchases/999").status_code == 404


def test_every_route_asks_for_the_permission(http: TestClient, world: Session) -> None:  # noqa: F811
    pedido_id = _counted(world, 1, (MONITOR, 1))
    world.get(Usuario, 1)._permisos_cache = {"deposito.recibir_mercaderia"}
    for r in (
        http.get(f"{URL}/purchases"),
        http.get(f"{URL}/purchases/{pedido_id}"),
        _scan(http, pedido_id, MONITOR, "A"),
        http.delete(f"{URL}/1"),
    ):
        assert r.status_code == 403
    assert world.query(SerialUnit).count() == 0


def test_the_switch(world: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:  # noqa: F811
    monkeypatch.setattr(serials_switch, "get_background_db", lambda: nullcontext(world))

    def run(*args: str) -> str:
        assert serials_switch.main(args) == 0
        return capsys.readouterr().out.strip()

    assert run() == "Seriar productos: APAGADO."
    assert world.get(Configuracion, serial_loading.SINCE) is None
    assert run("--encender", "--desde", "2027-01-10") == "Seriar productos: ENCENDIDO desde el 10/01/2027."
    assert run() == "Seriar productos: ENCENDIDO desde el 10/01/2027."
    assert run("--apagar") == "Seriar productos: APAGADO."
    today = datetime.now(UTC)
    assert run("--encender") != "Seriar productos: APAGADO."
    assert abs((serial_loading.since(world) - today.date()).days) <= 1


def test_turning_it_on_takes_the_ones_still_open(world: Session, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The one that is controlled that day has its serials in GBP; one opened later was counted since."""
    monkeypatch.setattr(serials_switch, "get_background_db", lambda: nullcontext(world))
    waiting, _done = (
        _counted(world, n, (MONITOR, 1), day=BEFORE, state=s) for n, s in ((1, "recibido"), (2, "controlado"))
    )
    world.query(Configuracion).delete()
    serials_switch.main(["--encender", "--desde", "2027-01-10"])
    assert world.get(Configuracion, serial_loading.OPEN).valor == str(waiting)
    _counted(world, 3, (MONITOR, 1), day=BEFORE)
    world.query(PedidoCompra).update({"estado": "con_faltantes"})
    serials_switch.main(["--encender"])  # already on: the same ones
    assert [p.id for p in serial_loading.purchases(world).purchases] == [waiting]


def _step(eng: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("load_serials_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with eng.connect() as conn:
        context = MigrationContext.configure(conn)
        with context.begin_transaction(), Operations.context(context):
            getattr(module, step)()


def test_the_migration_gives_it_to_admin_only_and_asks_for_the_pin() -> None:
    setup = [
        _DDL,
        "INSERT INTO roles (id, codigo) VALUES (2, 'ADMIN')",
        "CREATE TABLE product_serials (id SERIAL PRIMARY KEY, item_id INT, serial TEXT UNIQUE, sold BOOL DEFAULT false, created_at TIMESTAMPTZ)",
        "INSERT INTO product_serials (item_id, serial, sold, created_at) VALUES (900000001, 'P-1', false, '2026-12-28'), (900000001, 'P-2', false, '2026-12-28'), (900000001, 'P-3', true, '2026-12-28')",
        "CREATE TABLE serial_units (id SERIAL, item_id INT, serial TEXT, created_at TIMESTAMPTZ, usuario_id INT NOT NULL, removed_at TIMESTAMPTZ)",
        "INSERT INTO serial_units (item_id, serial, usuario_id) VALUES (501, 'REAL', 1)",
    ]
    with throwaway_schema("load_serials", [OperadorConfigTab.__table__], setup) as eng:
        _step(eng, "upgrade")
        _step(eng, "upgrade")  # twice leaves it the same
        kept = "SELECT serial FROM product_serials ORDER BY 1"
        units = "SELECT serial, usuario_id, created_at IS NULL FROM serial_units ORDER BY 1"
        with eng.connect() as conn:
            assert conn.execute(text(kept)).scalars().all() == ["P-3"]  # the one already sold
            assert conn.execute(text(units)).all() == [("P-1", None, False), ("P-2", None, False), ("REAL", 1, True)]
            roles = "SELECT r.codigo, p.codigo FROM roles_permisos_base b JOIN roles r ON r.id = b.rol_id JOIN permisos p ON p.id = b.permiso_id"
            assert sorted(conn.execute(text(roles)).all()) == [
                ("ADMIN", "deposito.load_serials"),
                ("ADMIN", "deposito.undo_control_with_serials"),
            ]
            tabs = "SELECT tab_key, page_path, activo FROM operador_config_tab"
            assert conn.execute(text(tabs)).all() == [(*serial_loading.PIN_TAB, True)]
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) SELECT 1, id, true FROM permisos"
                )
            )
            conn.execute(text("UPDATE serial_units SET removed_at = now() WHERE serial = 'P-2'"))
        _step(eng, "downgrade")
        with eng.connect() as conn:
            assert conn.execute(text(kept)).scalars().all() == ["P-1", "P-3"]
            assert conn.execute(text(units)).all() == [("REAL", 1, True)]
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override", "operador_config_tab"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0, table
