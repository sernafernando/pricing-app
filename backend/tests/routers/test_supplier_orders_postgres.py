"""Purchase orders made in Pricing (odoo-roadmap N, PR 1): making, approving and correcting them. Invented data."""

from __future__ import annotations

import ast
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

import pytest
from sqlalchemy import event

from app.models.empresa import Empresa
from app.models.pedido_compra import PedidoCompra
from app.models.supplier_order import SupplierOrder, SupplierOrderLine, TrialSupplier
from app.models.tb_storage import TbStorage
from app.models.tipo_cambio import TipoCambio
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.services.numeracion_service import TZ_ARGENTINA
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name

pytestmark = pytest.mark.postgres
URL = "/api/administracion/compras-nuevas/pedidos"
SCREEN, MEMORY, MOUSE, RETIRED = (FIRST_TRIAL_ITEM + n for n in range(4))
SUPPLIER, OTHER, OLD_SUPPLIER = (FIRST_TRIAL_ITEM + n for n in range(3))
CENTRAL, CLOSED = 1, 2
TRIAL = "ventas_fuera.use_trial_products"
SEE, MANAGE, APPROVE = (
    f"administracion.{p}" for p in ("ver_ordenes_compra", "gestionar_ordenes_compra", "aprobar_ordenes_compra")
)
RATE = "administracion.ajustar_cc_proveedor_manual"
YEAR = datetime.now(TZ_ARGENTINA).year


@pytest.fixture()
def company(db) -> int:
    row = Empresa(nombre="Empresa Demo")
    db.add_all(
        [
            row,
            TrialSupplier(id=SUPPLIER, name="Proveedor de Prueba 1"),
            TrialSupplier(id=OTHER, name="Proveedor de Prueba 2"),
            TrialSupplier(id=OLD_SUPPLIER, name="Proveedor viejo", active=False),
            TbStorage(comp_id=1, stor_id=CENTRAL, stor_desc="Central", stor_disabled=False),
            TbStorage(comp_id=1, stor_id=CLOSED, stor_desc="Cerrado", stor_disabled=True),
        ]
    )
    for item_id, code, name, vat in (
        (SCREEN, "PRUEBA-MON", "Monitor de prueba", "10.5"),
        (MEMORY, "PRUEBA-MEM", "Memoria de prueba", "10.5"),
        (MOUSE, "PRUEBA-MOUSE", "Mouse de prueba", "21"),
        (RETIRED, "PRUEBA-VIEJO", "Monitor viejo de prueba", "21"),
    ):
        db.add(
            TrialProduct(
                item_id=item_id, code=code, name=name, ean=f"29{item_id:011d}", vat=vat, cost=1, price=2,
                active=item_id != RETIRED,
            )
        )  # fmt: skip
    db.flush()
    return row.id


@pytest.fixture()
def call(client, auth_headers, rol_ventas, grant_permiso, company):
    """`call(method, path, **json)` as somebody with every permission; the answer has to be `status`."""
    for permission in (TRIAL, SEE, MANAGE, APPROVE, RATE):
        grant_permiso(rol_ventas, permission)

    def _call(method: str, path: str = "", status: int = 200, **json):
        body = {} if method == "GET" else {"json": json}
        r = client.request(method, f"{URL}{path}", headers=auth_headers, **body)
        assert r.status_code == status, r.text
        return r.json()

    return _call


def line(item_id: int = SCREEN, quantity: int = 6, unit_cost: str = "95", discount: str = "0", **more) -> dict:
    return {
        "item_id": item_id,
        "warehouse_id": CENTRAL,
        "quantity": quantity,
        "unit_cost": unit_cost,
        "discount": discount,
        **more,
    }


THREE = [line(), line(MEMORY, 4, "22.5", "5"), line(MOUSE, 5, "6.4")]


@pytest.fixture()
def draft(call, company):
    def _draft(**changes) -> dict:
        body = {"company_id": company, "supplier_id": SUPPLIER, "currency": "USD", "exchange_rate": "1450"}
        return call("POST", status=201, **{**body, "lines": THREE, **changes})

    return _draft


@pytest.fixture()
def approved(call, draft):
    def _approved(**changes) -> dict:
        order = draft(**changes)
        call("POST", f"/{order['id']}/enviar-aprobacion")
        return call("POST", f"/{order['id']}/aprobar")

    return _approved


def test_the_total_is_the_sum_of_its_products_with_their_vat(draft, call, active_user):
    order = draft(payment_terms="30 días")
    assert (order["number"], order["status"]) == (f"N-{order['company_id']:02d}-{YEAR}-00001", "borrador")
    # 6 x 95 = 570; 4 x 22.5 - 5 % = 85.50; 5 x 6.4 = 32. VAT 59.85 + 8.98 (10.5 %) and 6.72 (21 %).
    assert [ln["net"] for ln in order["lines"]] == ["570.00", "85.50", "32.00"]
    assert (order["net"], order["vat"], order["total"]) == ("687.50", "75.55", "763.05")
    assert order["vat_by_rate"] == [{"rate": "10.50", "amount": "68.83"}, {"rate": "21.00", "amount": "6.72"}]
    assert (order["lines"][0]["code"], order["lines"][0]["warehouse_name"]) == ("PRUEBA-MON", "Central")
    assert (order["company_name"], order["supplier_name"]) == ("Empresa Demo", "Proveedor de Prueba 1")
    assert [(e["kind"], e["user_name"]) for e in order["events"]] == [("creado", active_user.nombre)]
    assert call("GET", f"/{order['id']}") == order
    assert draft()["number"].endswith("-00002")


def test_a_draft_changes_whole_and_its_total_with_it(draft, call):
    order = draft()
    changed = call(
        "PUT",
        f"/{order['id']}",
        supplier_id=OTHER,
        currency="ARS",
        exchange_rate=None,
        lines=[line(MOUSE, 1, "100")],
        notes="Nota",
    )
    assert (changed["supplier_id"], changed["currency"], changed["exchange_rate"]) == (OTHER, "ARS", None)
    assert (changed["total"], changed["notes"], len(changed["lines"])) == ("121.00", "Nota", 1)
    assert changed["number"] == order["number"]
    # What is not sent stays; what is sent empty is cleared.
    again = call("PUT", f"/{order['id']}", notes=None)
    assert (again["notes"], again["total"]) == (None, "121.00")
    assert [e["kind"] for e in again["events"]] == ["editado", "editado", "creado"]
    # The same again changes nothing, and says nothing.
    same = call("PUT", f"/{order['id']}", notes=None, lines=[line(MOUSE, 1, "100")])
    assert (len(same["events"]), same["lines"]) == (3, again["lines"])


def test_a_draft_passed_to_another_company_takes_a_number_of_it(draft, call, db):
    other = Empresa(nombre="Otra Demo")
    db.add(other)
    db.flush()
    order = draft()
    assert call("PUT", f"/{order['id']}", company_id=other.id)["number"] == f"N-{other.id:02d}-{YEAR}-00001"


def test_dollars_take_the_rate_of_the_day_and_pesos_none(draft, call, db, company):
    assert draft(exchange_rate=None)["exchange_rate"] is None  # not loaded yet: the order is made all the same
    db.add(TipoCambio(moneda="USD", fecha=datetime.now(TZ_ARGENTINA).date(), compra=1400.0, venta=1450.5))
    db.flush()
    order = draft(exchange_rate=None)
    assert Decimal(order["exchange_rate"]) == Decimal("1450.5")
    assert call("PUT", f"/{order['id']}", currency="ARS")["exchange_rate"] is None
    assert Decimal(call("PUT", f"/{order['id']}", currency="USD")["exchange_rate"]) == Decimal("1450.5")
    body = {"company_id": company, "supplier_id": SUPPLIER, "currency": "ARS", "lines": THREE}
    call("POST", status=400, exchange_rate="1450", **body)


@pytest.mark.parametrize(
    "wrong, status",
    [
        ({"lines": []}, 422),
        ({"lines": [line(quantity=0)]}, 422),
        ({"lines": [line(unit_cost="-1")]}, 422),
        ({"lines": [line(discount="100.01")]}, 422),
        ({"lines": [line(unit_cost="100000000.01")]}, 422),
        ({"lines": [line(3_000_000_000)]}, 422),
        ({"lines": [line(unit_cost="0")]}, 400),  # an order of nothing
        ({"lines": [line(7001)]}, 400),  # not a trial one
        ({"lines": [line(RETIRED)]}, 400),
        ({"lines": [line(warehouse_id=CLOSED)]}, 400),
        ({"lines": [line(warehouse_id=99)]}, 400),
        ({"supplier_id": OLD_SUPPLIER}, 400),
        ({"supplier_id": 1}, 400),
        ({"company_id": 999999}, 400),
        ({"currency": "EUR"}, 422),
        ({"total": "1"}, 422),  # the total is never typed
    ],
)
def test_what_cannot_be_ordered(call, company, db, wrong, status):
    body = {"company_id": company, "supplier_id": SUPPLIER, "currency": "USD", "exchange_rate": "1450", "lines": THREE}
    call("POST", status=status, **{**body, **wrong})
    assert db.query(SupplierOrder).count() == 0


def test_the_biggest_order_fits(draft):
    order = draft(lines=[line(MOUSE, 100_000, "100000000")] * 200)
    assert order["total"] == "2420000000000000.00"


def test_every_change_takes_the_orders_turn(draft, call, engine):  # noqa: F811
    """Two at once on the same order (approving and editing it) go one after the other."""
    path, said = f"/{draft()['id']}", []

    def listen(_conn, _cursor, statement, *_rest) -> None:
        said.append(statement)

    event.listen(engine, "before_cursor_execute", listen)
    try:
        for method, action, body in (
            ("PUT", "", {"notes": "x"}),
            ("POST", "/enviar-aprobacion", {}),
            ("POST", "/aprobar", {}),
            ("POST", "/corregir", {"status": 201, "reason": "Me equivoqué"}),
        ):
            said.clear()
            call(method, path + action, **body)
            assert any("FROM supplier_orders" in s and "FOR UPDATE" in s for s in said), action
        said.clear()
        call("POST", f"/{draft()['id']}/cancelar")
        assert any("FROM supplier_orders" in s and "FOR UPDATE" in s for s in said)
    finally:
        event.remove(engine, "before_cursor_execute", listen)


def test_the_way_to_approval_and_back(draft, call, active_user):
    path = f"/{draft()['id']}"
    call("POST", f"{path}/aprobar", 409)  # nobody sent it
    assert call("POST", f"{path}/enviar-aprobacion")["status"] == "pendiente_aprobacion"
    call("PUT", path, 409, notes="Tarde")
    call("POST", f"{path}/rechazar", 422, action="devolver_a_borrador", reason="  ")
    assert call("POST", f"{path}/rechazar", action="devolver_a_borrador", reason="Está caro")["status"] == "rechazado"
    assert call("POST", f"{path}/reabrir")["status"] == "borrador"
    call("POST", f"{path}/enviar-aprobacion")
    order = call("POST", f"{path}/aprobar", payment_date="2027-01-28")
    assert (order["status"], order["payment_date"]) == ("aprobado", "2027-01-28")
    assert order["approved_by_name"] == active_user.nombre
    assert [e["kind"] for e in order["events"]] == [
        "aprobado",
        "enviado_aprobacion",
        "reabierto",
        "rechazado",
        "enviado_aprobacion",
        "creado",
    ]
    assert order["events"][3]["data"]["reason"] == "Está caro"


def test_once_approved_only_the_papers_change(approved, call):
    order = approved()
    path = f"/{order['id']}"
    for change in ({"lines": [line()]}, {"supplier_id": OTHER}, {"exchange_rate": "1"}, {"payment_terms": "Contado"}):
        call("PUT", path, 409, **change)
    changed = call("PUT", path, invoice_number="0001-00000001", payment_date="2027-02-01", notes="Llega el lunes")
    assert (changed["invoice_number"], changed["total"]) == ("0001-00000001", order["total"])
    assert changed["lines"] == order["lines"]


def test_cancelling(draft, approved, call):
    one = draft()
    assert call("POST", f"/{one['id']}/cancelar")["status"] == "cancelado"
    call("POST", f"/{one['id']}/cancelar", 409)
    two = approved()
    call("POST", f"/{two['id']}/cancelar", 400)  # an approved one says why
    assert call("POST", f"/{two['id']}/cancelar", reason="No hay stock")["status"] == "cancelado"
    three = draft()
    call("POST", f"/{three['id']}/enviar-aprobacion")
    call("POST", f"/{three['id']}/cancelar", 409)  # as today: whoever approves cancels it
    rejected = call("POST", f"/{three['id']}/rechazar", action="cancelar_definitivo", reason="No va")
    assert rejected["status"] == "cancelado"
    four = draft()
    call("POST", f"/{four['id']}/enviar-aprobacion")
    call("POST", f"/{four['id']}/rechazar", action="devolver_a_borrador", reason="Revisar")
    assert call("POST", f"/{four['id']}/cancelar")["status"] == "cancelado"


@pytest.mark.parametrize(
    "changes, status",
    [
        ({"notes": "Otra nota", "payment_terms": "60 días"}, "aprobado"),
        ({"lines": THREE}, "aprobado"),
        ({"lines": list(reversed(THREE))}, "aprobado"),
        ({"lines": [line(quantity=8), *THREE[1:]]}, "pendiente_aprobacion"),  # more
        ({"lines": THREE[:2]}, "pendiente_aprobacion"),  # less
        ({"lines": [line(MEMORY), line(SCREEN, 4, "22.5", "5"), THREE[2]]}, "pendiente_aprobacion"),  # same total
    ],
)
def test_a_correction_is_approved_again_when_the_products_change(approved, call, changes, status):
    order = approved(notes="Nota", payment_terms="30 días", needs_pickup=True)
    new = call("POST", f"/{order['id']}/corregir", 201, reason="Me equivoqué", **changes)
    assert (new["status"], new["corrects_number"]) == (status, order["number"])
    assert new["number"] != order["number"]
    assert new["approved_by_name"] == (order["approved_by_name"] if status == "aprobado" else None)
    assert (new["supplier_id"], new["exchange_rate"], new["needs_pickup"]) == (SUPPLIER, order["exchange_rate"], True)
    assert new["notes"] == changes.get("notes", "Nota")
    assert set(new["events"][0]["data"]["changes"]) == (set() if changes == {"lines": THREE} else set(changes))
    old = call("GET", f"/{order['id']}")
    assert (old["status"], old["corrected_by_number"], old["lines"]) == ("cancelado", new["number"], order["lines"])
    assert {e["data"]["reason"] for e in (old["events"][0], new["events"][0])} == {"Me equivoqué"}
    call("POST", f"/{order['id']}/corregir", 409, reason="Otra vez", notes="x")


def test_what_a_correction_cannot_change(approved, draft, call):
    order = approved()
    path = f"/{order['id']}/corregir"
    for wrong in ({"currency": "ARS"}, {"supplier_id": OTHER}, {"company_id": 999999}):
        detail = call("POST", path, 400, reason="Me equivoqué", **wrong)
        assert "Cancelá el pedido y creá uno nuevo" in str(detail)
    call("POST", path, 422, reason="abc", notes="x")
    call("POST", path, 422, reason="Me equivoqué", exchange_rate="1")
    call("POST", f"/{draft()['id']}/corregir", 409, reason="Me equivoqué")
    assert call("GET", f"/{order['id']}")["status"] == "aprobado"


def test_a_retired_product_already_ordered_can_still_be_corrected(approved, call, db):
    order = approved()
    db.get(TrialProduct, SCREEN).active = False
    db.flush()
    lines = [line(quantity=1), *THREE[1:]]
    assert call("POST", f"/{order['id']}/corregir", 201, reason="Menos", lines=lines)["lines"][0]["quantity"] == 1


def test_a_product_whose_vat_changed_is_said_in_the_history(draft, approved, call, db):
    one, two = draft(), approved()
    db.get(TrialProduct, SCREEN).vat = Decimal("21")
    db.flush()
    edited = call("PUT", f"/{one['id']}", lines=THREE)
    corrected = call("POST", f"/{two['id']}/corregir", 201, reason="Me equivoqué", lines=THREE)
    for order in (edited, corrected):
        assert order["total"] == "822.90"  # 59.85 more: 570 at 21 % and not at 10.5 %
        assert set(order["events"][0]["data"]["changes"]) == {"lines"}
    assert corrected["status"] == "pendiente_aprobacion"


def test_the_list_by_state_company_and_supplier(draft, approved, call, company):
    one, two = draft(), approved(supplier_id=OTHER)
    page = call("GET")
    assert ([o["id"] for o in page["items"]], page["total"]) == ([two["id"], one["id"]], 2)
    assert page["items"][0]["supplier_name"] == "Proveedor de Prueba 2"
    assert [o["id"] for o in call("GET", "?status=borrador")["items"]] == [one["id"]]
    assert [o["id"] for o in call("GET", f"?supplier_id={OTHER}")["items"]] == [two["id"]]
    assert call("GET", f"?company_id={company + 1}")["total"] == 0
    second = call("GET", "?page=2&page_size=1")
    assert ([o["id"] for o in second["items"]], second["total"]) == ([one["id"]], 2)
    call("GET", "/999999", 404)
    call("POST", "/999999/aprobar", 404)


def test_the_lists_filters(draft, approved, call, db, company, active_user):
    one = draft(invoice_number="0001-00000077", lines=[line(MOUSE)])
    two = approved(invoice_documents="0002-00000088")
    call("POST", f"/{one['id']}/cancelar")
    db.get(SupplierOrder, one["id"]).created_at = datetime(2026, 12, 28, 23, 30, tzinfo=TZ_ARGENTINA)
    db.get(SupplierOrder, two["id"]).created_at = datetime(2026, 12, 29, 0, 30, tzinfo=TZ_ARGENTINA)
    db.flush()

    def found(**params) -> list[int]:
        return [o["id"] for o in call("GET", f"?{urlencode(params)}")["items"]]

    assert found(exclude_status="cancelado") == [two["id"]]
    assert found(number=one["number"][-3:]) == [one["id"]]
    assert found(product="mouse") == [two["id"], one["id"]]
    assert found(product="PRUEBA-MON") == [two["id"]]
    assert found(product="%") == []  # typed as it is, not a pattern
    assert found(invoice="0077") == [one["id"]]
    assert found(invoice="0088") == [two["id"]]
    assert found(date_to="2026-12-28") == [one["id"]]  # the day of here, not UTC's
    assert found(date_from="2026-12-29") == [two["id"]]
    assert found(created_by_id=active_user.id) == [two["id"], one["id"]]
    assert found(created_by_id=active_user.id + 1000) == []


def test_what_the_form_offers(draft, call, company, active_user):
    assert call("GET", "/opciones")["creators"] == []
    draft()
    options = call("GET", "/opciones")
    assert options["creators"] == [{"id": active_user.id, "name": active_user.nombre}]
    assert options["companies"] == [{"id": company, "name": "Empresa Demo"}]
    assert options["suppliers"] == [
        {"id": SUPPLIER, "name": "Proveedor de Prueba 1"},
        {"id": OTHER, "name": "Proveedor de Prueba 2"},
    ]
    assert options["warehouses"] == [{"id": CENTRAL, "name": "Central"}]
    assert call("GET", "/productos?q=monitor") == [
        {"item_id": SCREEN, "code": "PRUEBA-MON", "name": "Monitor de prueba", "vat_rate": "10.50"}
    ]


def test_what_is_printed_names_the_company(draft, db, company):
    row = db.get(Empresa, company)
    row.razon_social, row.cuit, row.direccion = "Demo SA", "30-00000000-7", "Calle Demo 123"
    db.flush()
    order = draft()
    names = ("company_legal_name", "company_tax_id", "company_address")
    assert [order[name] for name in names] == ["Demo SA", "30-00000000-7", "Calle Demo 123"]


def test_the_rate_of_an_approved_order_is_set_with_a_reason(draft, approved, call):
    order = approved(exchange_rate=None)
    path = f"/{order['id']}/tipo-cambio"
    assert order["exchange_rate"] is None
    call("PUT", path, 422, exchange_rate="1450", reason="  ")
    call("PUT", path, 422, exchange_rate="0", reason="Faltaba")
    set_ = call("PUT", path, exchange_rate="1450.5", reason="Faltaba")
    assert (Decimal(set_["exchange_rate"]), set_["status"]) == (Decimal("1450.5"), "aprobado")
    assert (set_["total"], set_["events"][0]["kind"]) == (order["total"], "tc_manual_actualizado")
    assert set_["events"][0]["data"] == {
        "reason": "Faltaba",
        "changes": {"exchange_rate": {"before": None, "after": "1450.5"}},
    }
    call(
        "PUT", f"/{approved(currency='ARS', exchange_rate=None)['id']}/tipo-cambio", 400, exchange_rate="1", reason="x"
    )
    call("PUT", f"/{draft()['id']}/tipo-cambio", 409, exchange_rate="1", reason="x")  # a draft is just edited


def test_a_character_the_database_refuses_is_said(draft, call, company):
    body = {"company_id": company, "supplier_id": SUPPLIER, "currency": "ARS", "lines": THREE}
    call("POST", status=422, notes="a\x00b", **body)
    call("POST", f"/{draft()['id']}/cancelar", 422, reason="a\x00b")
    call("POST", status=422, invoice_number="1" * 51, **body)  # nor what doesn't fit
    call("GET", f"?number={'1' * 101}", 422)
    call("GET", "?number=%00", 422)
    call("GET", "?date_to=9999-12-31", 422)
    call("GET", "/productos?q=%00", 422)


ROUTES = [
    ("GET", "", SEE),
    ("GET", "/1/adjuntos", SEE),
    ("POST", "/1/adjuntos", MANAGE),
    ("GET", "/../adjuntos/1/descargar", SEE),
    ("DELETE", "/../adjuntos/1", MANAGE),
    ("GET", "/opciones", SEE),
    ("GET", "/productos?q=x", MANAGE),
    ("PUT", "/1/tipo-cambio", RATE),
    ("GET", "/1", SEE),
    ("POST", "", MANAGE),
    ("PUT", "/1", MANAGE),
    ("POST", "/1/enviar-aprobacion", MANAGE),
    ("POST", "/1/aprobar", APPROVE),
    ("POST", "/1/rechazar", APPROVE),
    ("POST", "/1/reabrir", MANAGE),
    ("POST", "/1/cancelar", MANAGE),
    ("POST", "/1/corregir", MANAGE),
]


@pytest.mark.parametrize("method, path, permission", ROUTES)
def test_each_action_asks_for_its_permission_and_the_trial_one(
    client, auth_headers, rol_ventas, grant_permiso, method, path, permission
):
    def status() -> int:
        return client.request(method, f"{URL}{path}", headers=auth_headers).status_code

    assert client.request(method, f"{URL}{path}").status_code in (401, 403)
    for other in {SEE, MANAGE, APPROVE, RATE} - {permission}:
        grant_permiso(rol_ventas, other)
    grant_permiso(rol_ventas, TRIAL)
    assert status() == 403  # without its own


@pytest.mark.parametrize("method, path, permission", ROUTES)
def test_todays_permission_alone_does_not_open_it(
    client, auth_headers, rol_ventas, grant_permiso, method, path, permission
):
    for one in (SEE, MANAGE, APPROVE, RATE):
        grant_permiso(rol_ventas, one)
    r = client.request(method, f"{URL}{path}", headers=auth_headers)
    assert r.status_code == 403 and TRIAL in r.text


def test_todays_compras_is_not_touched(approved, call, db):
    call("POST", f"/{approved()['id']}/corregir", 201, reason="Me equivoqué", lines=[line()])
    assert db.query(PedidoCompra).count() == 0
    assert db.query(SupplierOrderLine).count() == 4


def test_the_new_module_uses_nothing_of_todays_compras():
    """Neither its rules nor its money: a change in one can't move the other."""
    forbidden = {
        "pedidos_service",
        "recepcion_service",
        "ordenes_pago_service",
        "imputaciones_service",
        "cc_proveedor_service",
        "administracion_compras",
        "pedido_compra",
    }
    app_dir = Path(__file__).parents[2] / "app"
    for file in (
        "services/supplier_orders.py",
        "services/supplier_order_attachments.py",
        "services/supplier_order_reception.py",
        "services/supplier_order_trash.py",
        "routers/supplier_orders.py",
        "routers/supplier_order_attachments.py",
        "routers/supplier_order_reception.py",
        "models/supplier_order.py",
        "services/supplier_order_odoo.py",
        "routers/supplier_order_money.py",
        "schemas/supplier_order_money.py",
    ):
        used = set()
        for node in ast.walk(ast.parse((app_dir / file).read_text())):
            if isinstance(node, ast.ImportFrom):
                used |= {*(node.module or "").split("."), *(a.name for a in node.names)}
            elif isinstance(node, ast.Import):
                used |= {part for a in node.names for part in a.name.split(".")}
        assert not used & forbidden, file
