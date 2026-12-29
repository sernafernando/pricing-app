"""Receiving an order made in Pricing (odoo-roadmap N, PR 4): cuenta corriente, arrival, count, missing units and the
trash. The rules are today's of Compras. Invented data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core.config import settings
from app.models.notificacion import EstadoNotificacion, Notificacion
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.supplier_order import SupplierOrder, SupplierOrderReceipt
from app.models.trial_product import FIRST_TRIAL_ITEM
from app.services import supplier_order_odoo, supplier_order_reception, supplier_orders
from app.services.permisos_service import PermisosService
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_supplier_orders_postgres import (  # noqa: F401 - the fixtures, by name
    APPROVE,
    MANAGE,
    RATE,
    SEE,
    TRIAL,
    URL,
    approved,
    call,
    company,
    draft,
    line,
)

pytestmark = pytest.mark.postgres
RECEIVE = "deposito.recibir_mercaderia"
DELETE = "administracion.eliminar_compras_basura"


@pytest.fixture()
def receive(call, rol_ventas, grant_permiso):  # noqa: F811
    for permission in (RECEIVE, DELETE):
        grant_permiso(rol_ventas, permission)
    return call


@pytest.fixture()
def on_account(approved, receive):  # noqa: F811
    """An order of 6, 4 and 5 units that can be received. The answer has its lines."""

    def _on_account() -> dict:
        order = approved()
        return receive("POST", f"/{order['id']}/cuenta-corriente")

    return _on_account


def units(order: dict, *quantities: int) -> list[dict]:
    return [{"line_id": ln["id"], "quantity": n} for ln, n in zip(order["lines"], quantities, strict=False) if n]


@pytest.fixture()
def received(on_account, receive):
    def _received() -> dict:
        order = on_account()
        receive("POST", f"/{order['id']}/recepcion/recibido")
        return order

    return _received


def test_cuenta_corriente_opens_the_reception_and_is_undone_with_a_reason(approved, draft, receive):  # noqa: F811
    order = approved()
    path = f"/{order['id']}"
    assert (order["process"], order["reception"]) == (None, None)
    receive("POST", f"{path}/recepcion/recibido", 409)  # neither paid nor on account
    marked = receive("POST", f"{path}/cuenta-corriente")
    assert (marked["status"], marked["process"]) == ("en_cuenta_corriente", "por_recibir")
    assert marked["events"][0]["kind"] == "cuenta_corriente_marcada"
    receive("POST", f"{path}/cuenta-corriente", 409)
    receive("POST", f"{path}/cuenta-corriente/revertir", 422)
    back = receive("POST", f"{path}/cuenta-corriente/revertir", reason="Se paga antes")
    assert (back["status"], back["process"]) == ("aprobado", None)
    assert (back["events"][0]["kind"], back["events"][0]["data"]) == (
        "cuenta_corriente_revertida",
        {"reason": "Se paga antes"},
    )
    receive("POST", f"/{draft()['id']}/cuenta-corriente", 409)


def test_a_paid_order_can_be_received_too(approved, receive, monkeypatch):  # noqa: F811
    """What is paid is Odoo's to say: there is one place that asks."""
    order = approved()
    monkeypatch.setattr(supplier_order_odoo, "paid", lambda _db, _user, orders, now=False: {o.id for o in orders})
    assert receive("GET", f"/{order['id']}")["process"] == "por_recibir"
    assert [o["id"] for o in receive("GET", "?process=por_recibir")["items"]] == [order["id"]]
    assert receive("POST", f"/{order['id']}/recepcion/recibido")["reception"] == "recibido"


@pytest.mark.parametrize(
    ("code", "why"), [(503, "Odoo no contestó"), (403, "No tenés una clave de Odoo"), (422, "Falta la sucursal")]
)
def test_when_it_is_not_known_if_they_are_paid_the_orders_are_still_seen_and_it_says_why(
    approved, on_account, received, receive, monkeypatch, code, why  # noqa: F811
):  # fmt: skip
    unknown, account, done = approved(), on_account(), received()

    def _down(_db, _user, _orders, now=False):
        raise HTTPException(code, why)

    monkeypatch.setattr(supplier_order_odoo, "paid", _down)
    seen = {o["id"]: (o["process"], o["payment_unknown"]) for o in receive("GET", "")["items"]}
    assert seen == {
        unknown["id"]: (None, why),
        account["id"]: ("por_recibir", None),
        done["id"]: ("recibido", None),
    }
    assert receive("GET", f"/{unknown['id']}")["payment_unknown"] == why
    receive("GET", "?process=recibido")
    # What depends on it is not guessed.
    # What is on account does not need Odoo; of the others, it says why they are not there.
    waiting = receive("GET", "?process=por_recibir")
    assert ([o["id"] for o in waiting["items"]], waiting["notice"]) == ([account["id"]], why)
    assert receive("GET", "?process=recibido")["notice"] is None
    assert receive("POST", f"/{unknown['id']}/recepcion/recibido", code)["error"]["message"] == why
    assert receive("POST", f"/{account['id']}/recepcion/recibido")["reception"] == "recibido"


def test_it_arrives_in_parts_and_only_whole_is_received(on_account, receive):
    order = on_account()
    path = f"/{order['id']}/recepcion"
    got = receive("POST", f"{path}/arribos", lines=units(order, 4, 4))
    assert [(ln["ordered"], ln["arrived"], ln["counted"]) for ln in got["lines"]] == [(6, 4, 0), (4, 4, 0), (5, 0, 0)]
    assert (got["reception"], got["lines"][0]["warehouse_name"], len(got["lines"][0]["ean"])) == (None, "Central", 13)
    listed = receive("GET", "?process=por_recibir")["items"][0]
    assert (listed["receiving"], listed["line_count"], listed["units"]) == (True, 3, 15)
    receive("POST", f"{path}/recibido", 409)  # 7 are missing
    receive("POST", f"{path}/arribos", 409, lines=units(order, 3))  # 7 of 6
    receive("POST", f"{path}/arribos", lines=units(order, 2, 0, 5))
    done = receive("POST", f"{path}/recibido")
    assert (done["reception"], done["process"]) == ("recibido", "recibido")
    receive("POST", f"{path}/arribos", 409, lines=units(order, 1))
    receive("POST", f"{path}/recibido", 409)
    kinds = [e["kind"] for e in receive("GET", f"/{order['id']}")["events"]]
    assert kinds[:3] == ["recepcion_arribo", "recepcion_arribo_parcial", "recepcion_arribo_parcial"]


def test_undoing_the_arrival_starts_clean(on_account, receive):
    order = on_account()
    path = f"/{order['id']}/recepcion"
    receive("POST", f"{path}/deshacer-recibido", 409)
    receive("POST", f"{path}/arribos", lines=units(order, 6, 4, 5))
    receive("POST", f"{path}/recibido")
    undone = receive("POST", f"{path}/deshacer-recibido")
    assert (undone["reception"], undone["process"], [ln["arrived"] for ln in undone["lines"]]) == (
        None,
        "por_recibir",
        [0, 0, 0],
    )
    assert receive("GET", f"/{order['id']}")["status"] == "en_cuenta_corriente"


def test_a_part_that_arrived_by_mistake_is_undone(on_account, receive):
    """If not, an order that never ends arriving could not be cancelled nor corrected."""
    order = on_account()
    path = f"/{order['id']}"
    receive("POST", f"{path}/recepcion/arribos", lines=units(order, 4))
    receive("POST", f"{path}/cuenta-corriente/revertir", 409, reason="No llega")
    undone = receive("POST", f"{path}/recepcion/deshacer-recibido")
    assert [ln["arrived"] for ln in undone["lines"]] == [0, 0, 0]
    assert receive("POST", f"{path}/cuenta-corriente/revertir", reason="No llega")["status"] == "aprobado"


def test_an_order_closed_with_units_missing_does_not_lose_its_arrival(on_account, receive):
    """From a list read before: nothing was counted, and somebody already said that nothing came."""
    order = on_account()
    path = f"/{order['id']}/recepcion"
    receive("POST", f"{path}/arribos", lines=units(order, 6, 4, 5))
    receive("POST", f"{path}/recibido")
    receive("POST", f"{path}/conteos", lines=[], missing_text="Cajas vacías")
    receive("POST", f"{path}/deshacer-recibido", 409)
    assert receive("GET", path)["missing_text"] == "Cajas vacías"


def test_the_same_units_sent_twice_are_saved_once(on_account, received, receive):
    """The answer of the first one was lost, and the screen sends them again with what it had read."""
    for order, step, side, more in (
        (on_account(), "arribos", "arrived", {}),
        (received(), "conteos", "counted", {"keep_open": True}),
    ):
        path = f"/{order['id']}/recepcion"
        lines = [{**one, "already": 0} for one in units(order, 2)]
        receive("POST", f"{path}/{step}", lines=lines, **more)
        assert "cambió" in str(receive("POST", f"{path}/{step}", 409, lines=lines, **more))
        assert receive("GET", path)["lines"][0][side] == 2
        receive("POST", f"{path}/{step}", lines=[{**lines[0], "already": 2}], **more)
        assert receive("GET", path)["lines"][0][side] == 4


def test_to_go_on_later_and_missing_units_are_not_said_together(received, receive):
    order = received()
    path = f"/{order['id']}/recepcion/conteos"
    receive("POST", path, 422, lines=units(order, 1), keep_open=True, missing_text="Faltan 2")


def test_who_follows_them_already_can_go_on(received, receive, active_user, monkeypatch):
    """Nobody else was chosen: who made the order stays, even without managing purchases any more."""
    order = received()
    monkeypatch.setattr(supplier_order_reception, "responsibles", lambda _db: [])
    path = f"/{order['id']}/recepcion/conteos"
    data = {"lines": units(order, 1), "missing_text": "Faltan 5", "responsible_id": active_user.id}
    assert receive("POST", path, **data)["responsible_id"] == active_user.id


def test_counting_everything_leaves_it_controlled(received, on_account, receive):
    order = received()
    path = f"/{order['id']}/recepcion/conteos"
    done = receive("POST", path, lines=units(order, 6, 4, 5), notes="Caja golpeada")
    assert (done["reception"], [ln["counted"] for ln in done["lines"]]) == ("controlado", [6, 4, 5])
    receive("POST", path, 409, lines=units(order, 1))
    other = on_account()
    receive("POST", f"/{other['id']}/recepcion/conteos", 409, lines=units(other, 6))  # not received yet


def test_what_cannot_be_counted(received, on_account, receive, db):
    order, other = received(), on_account()
    path = f"/{order['id']}/recepcion/conteos"
    receive("POST", path, 409, lines=units(order, 7, 1), missing_text="x")
    receive("POST", path, 400, lines=units(other, 1), missing_text="x")  # a line of another order
    receive("POST", path, 422, lines=units(order, 1) * 2, missing_text="x")
    receive("POST", path, 422, lines=[{"line_id": order["lines"][0]["id"], "quantity": -1}])
    receive("POST", path, 400, lines=units(order, 6))  # there are some missing and it doesn't say which
    receive("POST", path, 400, lines=[])
    assert db.query(SupplierOrderReceipt).count() == 0


def test_the_count_is_saved_half_way(received, receive):
    order = received()
    path = f"/{order['id']}/recepcion"
    half = receive("POST", f"{path}/conteos", lines=units(order, 6), keep_open=True)
    assert (half["reception"], half["lines"][0]["counted"]) == ("recibido", 6)
    receive("POST", f"{path}/deshacer-recibido", 409)  # the count is undone first
    assert receive("POST", f"{path}/conteos", lines=units(order, 0, 4, 5))["reception"] == "controlado"


def test_missing_units_are_said_followed_and_resolved(received, receive, db, active_user):
    order = received()
    path = f"/{order['id']}/recepcion"
    missing = receive("POST", f"{path}/conteos", lines=units(order, 4, 4, 5), missing_text="Faltan 2 monitores")
    assert (missing["reception"], missing["process"]) == ("con_faltantes", "faltantes_sin_res")
    assert (missing["missing_text"], missing["resolution"]) == ("Faltan 2 monitores", None)
    # Nothing of the order changes: neither its amount nor its lines.
    detail = receive("GET", f"/{order['id']}")
    assert (detail["total"], detail["lines"]) == (order["total"], order["lines"])
    # Who made it is told, with a kind of its own: today's looks for the order among today's.
    notices = db.query(Notificacion).filter(Notificacion.tipo.like("compras%")).all()
    assert [(n.tipo, n.user_id, n.item_id) for n in notices] == [
        ("compras.nuevas_faltantes", active_user.id, order["id"])
    ]
    assert "Faltan 2 monitores" in notices[0].mensaje
    receive("POST", f"{path}/resolver-faltantes", 422, text="  ")
    solved = receive("POST", f"{path}/resolver-faltantes", text="Los manda el jueves")
    assert (solved["reception"], solved["process"]) == ("con_faltantes", "faltantes_con_res")
    assert (solved["missing_text"], solved["resolution"]) == ("Faltan 2 monitores", "Los manda el jueves")
    receive("POST", f"{path}/resolver-faltantes", 409, text="Otra vez")
    db.expire_all()
    assert db.get(Notificacion, notices[0].id).estado == EstadoNotificacion.DESCARTADA
    # They arrive later.
    assert receive("POST", f"{path}/conteos", lines=units(order, 2))["reception"] == "controlado"


def test_nothing_arrived_can_be_said(received, receive):
    order = received()
    got = receive("POST", f"/{order['id']}/recepcion/conteos", lines=[], missing_text="La caja vino vacía")
    assert (got["reception"], [ln["counted"] for ln in got["lines"]]) == ("con_faltantes", [0, 0, 0])


def test_undoing_the_count_deletes_all_of_it(received, receive):
    order = received()
    path = f"/{order['id']}/recepcion"
    receive("POST", f"{path}/revertir-control", 409)
    receive("POST", f"{path}/conteos", lines=units(order, 4), missing_text="Falta")
    receive("POST", f"{path}/resolver-faltantes", text="Ya está")
    undone = receive("POST", f"{path}/revertir-control")
    assert (undone["reception"], undone["process"], [ln["counted"] for ln in undone["lines"]]) == (
        "recibido",
        "recibido",
        [0, 0, 0],
    )
    # Said missing again, it waits for an answer again.
    again = receive("POST", f"{path}/conteos", lines=units(order, 4), missing_text="Falta")
    assert again["process"] == "faltantes_sin_res"


def test_who_follows_the_missing_units(received, receive, db, active_user, admin_user):
    admin_user.rol_id = active_user.rol_id  # manages purchases too
    db.flush()
    order = received()
    path = f"/{order['id']}/recepcion/conteos"
    offered = receive("GET", "/responsables")
    assert active_user.id in {u["id"] for u in offered}
    receive("POST", path, 400, lines=units(order, 1), missing_text="x", responsible_id=999_999)
    chosen = next(u["id"] for u in offered if u["id"] != active_user.id)
    got = receive("POST", path, lines=units(order, 1), missing_text="x", responsible_id=chosen)
    assert got["responsible_id"] == chosen
    assert db.query(Notificacion).filter(Notificacion.tipo == "compras.nuevas_faltantes").one().user_id == chosen


def test_with_something_received_it_is_not_changed_nor_undone(on_account, approved, receive, monkeypatch):  # noqa: F811
    order = on_account()
    path = f"/{order['id']}"
    receive("POST", f"{path}/recepcion/arribos", lines=units(order, 1))
    receive("POST", f"{path}/cuenta-corriente/revertir", 409, reason="x")
    receive("POST", f"{path}/cancelar", 409, reason="x")
    paid = approved()
    monkeypatch.setattr(supplier_order_odoo, "paid", lambda _db, _user, orders, now=False: {o.id for o in orders})
    receive("POST", f"/{paid['id']}/recepcion/arribos", lines=units(paid, 1))
    receive("POST", f"/{paid['id']}/cancelar", 409, reason="x")
    receive("POST", f"/{paid['id']}/corregir", 409, reason="Me equivoqué")
    receive("POST", f"/{paid['id']}/recepcion/arribos", lines=units(paid, 5, 4, 5))
    receive("POST", f"/{paid['id']}/recepcion/recibido")
    receive("POST", f"/{paid['id']}/cuenta-corriente", 409)


def test_the_list_by_process(on_account, received, approved, receive):  # noqa: F811
    waiting, arrived, _ = on_account(), received(), approved()
    missing, done = received(), received()
    receive("POST", f"/{missing['id']}/recepcion/conteos", lines=units(missing, 1), missing_text="x")
    receive("POST", f"/{done['id']}/recepcion/conteos", lines=units(done, 6, 4, 5))
    for process, order in (
        ("por_recibir", waiting),
        ("recibido", arrived),
        ("faltantes_sin_res", missing),
        ("controlado", done),
    ):
        listed = receive("GET", f"?process={process}")
        assert [(o["id"], o["process"]) for o in listed["items"]] == [(order["id"], process)], process
    assert receive("GET", "?process=faltantes_con_res")["total"] == 0
    receive("GET", "?process=otro", 422)


def test_todays_reception_is_not_touched(received, receive, db):
    order = received()
    receive("POST", f"/{order['id']}/recepcion/conteos", lines=units(order, 6, 4, 5))
    assert db.query(PedidoCompraIngreso).count() == 0


def test_every_step_takes_the_orders_turn(received, receive, monkeypatch):
    taken: list[int] = []
    take = supplier_orders.take
    monkeypatch.setattr(supplier_orders, "take", lambda s, i: taken.append(i) or take(s, i))
    order = received()
    path = f"/{order['id']}"
    for step, body in (
        ("/recepcion/deshacer-recibido", {}),
        ("/recepcion/arribos", {"lines": units(order, 6, 4, 5)}),
        ("/recepcion/recibido", {}),
        ("/recepcion/conteos", {"lines": units(order, 1), "missing_text": "x"}),
        ("/recepcion/resolver-faltantes", {"text": "x"}),
        ("/recepcion/revertir-control", {}),
        ("/recepcion/deshacer-recibido", {}),
        ("/cuenta-corriente/revertir", {"reason": "x"}),
        ("/cuenta-corriente", {}),
    ):
        taken.clear()
        receive("POST", path + step, **body)
        assert taken == [order["id"]], step


# ---------------------------------------------------------------------------------------------------------- the trash


@pytest.fixture()
def trash(client, auth_headers):
    url = URL.removesuffix("/pedidos") + "/papelera"

    def _trash(more: str = "", status: int = 200):
        r = client.get(url + more, headers=auth_headers)
        assert r.status_code == status, r.text
        return r.json()

    return _trash


def test_a_draft_goes_to_the_trash_with_everything_it_had(  # noqa: F811
    draft,  # noqa: F811
    receive,
    trash,
    client,
    auth_headers,
    db,
    tmp_path,
    monkeypatch,
    active_user,
):
    monkeypatch.setattr(settings, "COMPRAS_UPLOADS_DIR", str(tmp_path))
    order = draft(notes="Una nota")
    file = {"file": ("a.pdf", b"%PDF-1.4 invented", "application/pdf")}
    client.post(f"{URL}/{order['id']}/adjuntos", headers=auth_headers, files=file)
    receive("DELETE", f"/{order['id']}", 422, reason=" ")
    kept = receive("DELETE", f"/{order['id']}", reason="Cargado dos veces")
    assert (kept["number"], kept["status"], kept["reason"], kept["deleted_by_name"]) == (
        order["number"],
        "borrador",
        "Cargado dos veces",
        active_user.nombre,
    )
    receive("GET", f"/{order['id']}", 404)
    assert [f for f in tmp_path.rglob("*") if f.is_file()] == []
    listed = trash()
    assert (listed["total"], listed["items"]) == (1, [kept])
    snapshot = trash(f"/{kept['id']}")["snapshot"]
    assert (snapshot["notes"], len(snapshot["lines"]), snapshot["attachments"]) == ("Una nota", 3, ["a.pdf"])
    assert snapshot["events"][0]["kind"] == "creado"
    trash("/999999", 404)


def test_what_cannot_be_deleted(draft, approved, receive, db):  # noqa: F811
    once_approved = approved()
    receive("DELETE", f"/{once_approved['id']}", 409, reason="x")
    receive("POST", f"/{once_approved['id']}/cancelar", reason="x")
    receive("DELETE", f"/{once_approved['id']}", 409, reason="x")
    # A cancelled one waits 30 days, as today.
    order = draft()
    receive("POST", f"/{order['id']}/cancelar")
    assert receive("GET", f"/{order['id']}")["can_delete"] is False
    assert "30" in str(receive("DELETE", f"/{order['id']}", 409, reason="x"))
    old = datetime.now(UTC) - timedelta(days=31)
    db.execute(text("UPDATE supplier_orders SET updated_at = :old WHERE id = :id"), {"old": old, "id": order["id"]})
    db.expire_all()
    assert receive("GET", f"/{order['id']}")["can_delete"] is True
    receive("DELETE", f"/{order['id']}", reason="x")
    assert db.query(SupplierOrder).count() == 1


ROUTES = [
    ("POST", "/1/cuenta-corriente", {MANAGE}),
    ("POST", "/1/cuenta-corriente/revertir", {MANAGE}),
    ("GET", "/1/recepcion", {RECEIVE}),
    ("GET", "/responsables", {RECEIVE}),
    ("POST", "/1/recepcion/arribos", {RECEIVE}),
    ("POST", "/1/recepcion/recibido", {RECEIVE}),
    ("POST", "/1/recepcion/deshacer-recibido", {RECEIVE}),
    ("POST", "/1/recepcion/conteos", {RECEIVE}),
    ("POST", "/1/recepcion/revertir-control", {RECEIVE}),
    ("POST", "/1/recepcion/undo-control-with-serials", {"deposito.undo_control_with_serials"}),
    ("DELETE", "/1", {DELETE}),
    ("GET", "/../papelera", {DELETE}),
    ("GET", "/../papelera/1", {DELETE}),
    ("GET", "/opciones", {SEE, RECEIVE}),
    ("GET", "", {SEE, RECEIVE}),  # either, as today: Depósito has its own list
]


@pytest.mark.parametrize("method, path, own", ROUTES)
def test_each_step_asks_for_its_permission(  # noqa: F811
    client, auth_headers, rol_ventas, grant_permiso, method, path, own
):
    for other in {SEE, MANAGE, APPROVE, RATE, RECEIVE, DELETE, TRIAL} - own:
        grant_permiso(rol_ventas, other)
    assert client.request(method, f"{URL}{path}", headers=auth_headers).status_code == 403


def test_the_missing_units_are_resolved_by_who_manages_or_follows_them(
    client,
    auth_headers,
    rol_ventas,
    grant_permiso,
    company,  # noqa: F811
    db,
    active_user,
    admin_user,
):
    """As today: Depósito alone can't."""
    grant_permiso(rol_ventas, TRIAL)
    grant_permiso(rol_ventas, RECEIVE)
    order = SupplierOrder(
        number="N-9", company_id=company, supplier_id=FIRST_TRIAL_ITEM, status="en_cuenta_corriente", currency="ARS",
        net=1, vat=0, total=1, created_by_id=admin_user.id, reception="con_faltantes",
    )  # fmt: skip
    db.add(order)
    db.flush()
    path = f"{URL}/{order.id}/recepcion/resolver-faltantes"
    assert client.post(path, headers=auth_headers, json={"text": "x"}).status_code == 403
    order.responsible_id = active_user.id
    db.flush()
    assert client.post(path, headers=auth_headers, json={"text": "x"}).status_code == 200


def test_a_number_too_big_is_not_a_failure_of_the_server(receive):
    huge = 10**20
    receive("GET", f"/{huge}", 422)
    receive("GET", f"/{huge}/adjuntos", 422)
    receive("GET", f"?supplier_id={huge}", 422)
    receive("GET", f"?page={huge}", 422)
    receive("GET", f"/{huge}/recepcion", 422)


def test_who_only_receives_sees_only_what_is_received(  # as today
    draft,  # noqa: F811
    approved,  # noqa: F811
    on_account,
    received,
    receive,
    monkeypatch,
):
    draft(), approved()
    seen = {on_account()["id"], received()["id"]}
    assert receive("GET", "")["total"] == 4
    tiene = PermisosService.tiene_permiso
    monkeypatch.setattr(PermisosService, "tiene_permiso", lambda s, u, code: code != SEE and tiene(s, u, code))
    some = PermisosService.tiene_algun_permiso
    monkeypatch.setattr(
        PermisosService, "tiene_algun_permiso", lambda s, u, codes: some(s, u, [c for c in codes if c != SEE])
    )
    assert {o["id"] for o in receive("GET", "")["items"]} == seen
    assert receive("GET", "?status=borrador")["total"] == 0
    assert receive("GET", "/opciones")["creators"]

    def _fails(*_: object, **__: object) -> set[int]:
        raise HTTPException(503, "Odoo no contestó")

    monkeypatch.setattr(supplier_order_odoo, "paid", _fails)
    listed = receive("GET", "")
    assert ({o["id"] for o in listed["items"]}, listed["notice"]) == (seen, "Odoo no contestó")


def test_the_filters_of_deposito(on_account, receive, db):
    order = on_account()
    ean = receive("GET", f"/{order['id']}/recepcion")["lines"][0]["ean"]
    for found in ("supplier=PRUEBA", f"company={order['company_name'][:4].lower()}", f"product={ean}"):
        assert receive("GET", f"?process=por_recibir&{found}")["total"] == 1, found
    for missing in ("supplier=zzz", "company=zzz", f"product={ean[:-1]}"):
        assert receive("GET", f"?process=por_recibir&{missing}")["total"] == 0, missing
    assert receive("GET", "?process=por_recibir&exclude_status=en_cuenta_corriente")["total"] == 0
