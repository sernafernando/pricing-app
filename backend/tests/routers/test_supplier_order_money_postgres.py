"""The invoice and the payments of the purchases made in Pricing (odoo-roadmap N). Odoo is a stand-in that keeps the
orders as the addon does; nothing leaves the test. Invented data."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.core.config import settings
from app.models.odoo_credencial import OdooCredencial
from app.models.supplier_order import SupplierOrder
from app.services import supplier_order_odoo as service
from app.services import supplier_order_reception as reception
from app.services.odoo import credenciales, provision, sync
from app.services.odoo.rpc import (
    OdooCredencialesInvalidas,
    OdooError,
    OdooMetodoInexistente,
    OdooNoResponde,
    OdooPermiso,
    OdooValidacion,
)
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_supplier_orders_postgres import (  # noqa: F401 - fixtures, by name
    MANAGE,
    MOUSE,
    SEE,
    SUPPLIER,
    TRIAL,
    URL,
    approved,
    call,
    company,
    draft,
    line,
)

pytestmark = pytest.mark.postgres
PAY = "administracion.ejecutar_pagos"
SOURCES = "/api/administracion/compras-nuevas/fuentes-de-fondos"
KEY = "invented-key"
SECRET = Fernet.generate_key().decode()
DAY = "2026-12-01"
BILL = {"number": "1-23", "date": DAY}
PESOS = {"currency": "ARS", "exchange_rate": None, "lines": [line(MOUSE, 1, "100")]}  # 121 with its VAT
ADDON = Path(__file__).resolve().parents[3] / "odoo_addons/pricing_bridge_purchases/models/purchase_order.py"


def _addon_methods() -> dict[str, list[str]]:
    """The names and arguments of the real addon's calls, `self` out."""
    return {
        node.name: [a.arg for a in node.args.args[1:]]
        for node in ast.walk(ast.parse(ADDON.read_text()))
        if isinstance(node, ast.FunctionDef) and node.name.startswith("pricing_")
    }


class Odoo:
    """`fails`: the next call raises it. `loses`: it does the next one, and its answer never arrives."""

    def __init__(self) -> None:
        self.orders: dict[str, dict] = {}
        self.calls: list[str] = []
        self.fails: Exception | None = None
        self.loses = False
        self.key = KEY
        self.methods = _addon_methods()

    def execute_kw(self, who, model, method, args=(), kwargs=None, timeout=None):
        assert (who.uid, model) == (77, "purchase.order")  # never another one than the person's
        assert who.key == self.key
        assert len(args) == len(self.methods[method]), f"{method} does not take that"
        self.calls.append(method)
        self.waits = timeout
        if self.fails:
            error, self.fails = self.fails, None
            raise error
        answer = getattr(self, method)(*args)
        if self.loses:
            self.loses = False
            raise OdooNoResponde(method, "timeout")
        return answer

    def _refuse(self, text: str):
        raise OdooValidacion("purchase.order", text)

    def _state(self, key: str) -> dict:
        order = self.orders.get(key) or self._refuse("La compra todavía no está en Odoo.")
        paid = sum((Decimal(p["amount"]) for p in order["payments"] if not p["undone"]), Decimal(0))
        owed = Decimal(order["total"]) - paid
        bills = [{"number": n, "date": d, "total": order["total"], "owed": str(owed)} for n, d in order["bills"]]
        return {**order, "bills": bills, "owed": str(owed), "paid": owed <= 0}

    def pricing_send(self, key, fingerprint, content):
        new = {"id": 1, "name": "P00001", "state": "purchase", "total": content["total"], "bills": [], "payments": []}
        order = self.orders.setdefault(key, {**new, "fingerprint": fingerprint, "content": content})
        if order["fingerprint"] != fingerprint:
            self._refuse("Esa compra ya está en Odoo con otro contenido.")
        return self._state(key)

    def pricing_read(self, keys):
        return {key: self._state(key) for key in keys if key in self.orders}

    def pricing_bill(self, key, number, date):
        if (number, date) not in self.orders[key]["bills"]:
            self.orders[key]["bills"].append((number, date))
        return self._state(key)

    def pricing_undo_bill(self, key, number):
        self.orders[key]["bills"] = [b for b in self.orders[key]["bills"] if b[0] != number]
        return self._state(key)

    def pricing_pay(self, key, position, journal_id, amount, date):
        if Decimal(amount) > Decimal(self._state(key)["owed"]) and position > len(self.orders[key]["payments"]):
            self._refuse("El pago es mayor que lo que falta pagar.")
        if position > len(self.orders[key]["payments"]):
            row = {"position": position, "source": "Caja Demo", "amount": amount, "date": date, "undone": False}
            self.orders[key]["payments"].append(row)
        return self._state(key)

    def pricing_undo_payment(self, key, position):
        self.orders[key]["payments"][position - 1]["undone"] = True
        return self._state(key)

    def pricing_cancel(self, key):
        if key not in self.orders:
            return {"state": "absent"}
        if self._state(key)["bills"] or any(not p["undone"] for p in self.orders[key]["payments"]):
            self._refuse("La compra tiene una factura o un pago. Primero hay que anularlos.")
        self.orders[key]["state"] = "cancel"
        return self._state(key)

    def pricing_sources(self):
        row = {"id": 46, "name": "Caja Demo", "type": "cash", "currency": "ARS", "balance": "500.00", "ready": True}
        return [row]


@pytest.fixture(autouse=True)
def odoo(monkeypatch, db, active_user, rol_ventas, grant_permiso) -> Odoo:
    """Odoo, and the person's own key of it."""
    fake = Odoo()
    monkeypatch.setattr(credenciales, "cliente", lambda: fake)
    monkeypatch.setattr(settings, "ODOO_PURCHASES_ON", True)
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", SECRET)
    monkeypatch.setattr(service, "_asleep_until", 0.0)
    monkeypatch.setattr(service, "_refused_until", {})
    grant_permiso(rol_ventas, credenciales.PERMISO_USAR)
    credenciales.guardar_credencial(db, active_user.id, 77, KEY, None)
    db.commit()
    return fake


@pytest.fixture()
def buy(approved, grant_permiso, rol_ventas):  # noqa: F811
    """An approved order in pesos, by somebody who can pay."""
    grant_permiso(rol_ventas, PAY)
    return lambda **changes: approved(**{**PESOS, **changes})


@pytest.fixture()
def refused(call, db):  # noqa: F811
    """The text of a call that fails. As in the app, what it had changed is lost when its session closes."""

    def _refused(path: str, status: int, **body) -> str:
        text = call("POST", path, status, **body)["error"]["message"]
        db.rollback()
        return text

    return _refused


def _kinds(order: dict) -> list[str]:
    return [e["kind"] for e in order["events"]]


def test_an_approved_order_goes_to_odoo_by_itself(buy, call, odoo):  # noqa: F811
    order = buy()
    assert (order["status"], _kinds(order)[:2]) == ("aprobado", ["enviado_a_odoo", "aprobado"])
    sent = odoo.orders[order["number"]]["content"]
    assert (sent["supplier_id"], sent["currency"], sent["total"]) == (SUPPLIER, "ARS", "121.00")
    assert sent["lines"] == [
        {
            "item_id": MOUSE,
            "name": "[PRUEBA-MOUSE] Mouse de prueba",
            "quantity": 1,
            "unit_cost": "100.0000",
            "discount": "0.00",
            "vat": "21.00",
        }
    ]
    money = call("GET", f"/{order['id']}/odoo")
    assert (money["status"], money["name"], money["owed"], money["paid"]) == ("present", "P00001", "121.00", False)


@pytest.mark.parametrize("failure", ["fails", "loses"])
def test_if_odoo_does_not_answer_the_order_stays_approved_and_can_be_sent_again(buy, call, odoo, failure):  # noqa: F811
    setattr(odoo, failure, OdooNoResponde("x", "timeout") if failure == "fails" else True)
    order = buy()
    assert (order["status"], _kinds(order)[:2]) == ("aprobado", ["sin_respuesta_de_odoo", "aprobado"])
    if failure == "fails":
        assert call("GET", f"/{order['id']}/odoo")["status"] == "absent"
    for _again in range(2):
        assert call("POST", f"/{order['id']}/odoo")["status"] == "present"
    assert _kinds(call("GET", f"/{order['id']}")).count("enviado_a_odoo") == 1
    assert len(odoo.orders) == 1


def test_the_invoice_and_two_payments_leave_it_paid(buy, call, odoo):  # noqa: F811
    path = f"/{buy()['id']}"
    money = call("POST", f"{path}/factura", **BILL)
    assert money["bills"] == [{"number": "00001-00000023", "date": DAY, "total": "121.00", "owed": "121.00"}]
    first = {"position": 1, "source_id": 46, "amount": "100", "date": DAY}
    assert call("POST", f"{path}/pagos", **first)["owed"] == "21.00"
    money = call("POST", f"{path}/pagos", **{**first, "position": 2, "amount": "21"})
    assert (money["owed"], money["paid"], len(money["payments"])) == ("0.00", True, 2)
    events = call("GET", path)["events"]
    assert [e["kind"] for e in events][:3] == ["pagado", "pagado", "factura_cargada"]
    assert events[0]["data"] == {"position": 2, "amount": "21", "source": "Caja Demo", "date": DAY}


def test_a_payment_whose_answer_was_lost_is_made_once(buy, call, odoo):  # noqa: F811
    order = buy()
    body = {"position": 1, "source_id": 46, "amount": "121", "date": DAY}
    odoo.loses = True
    assert "no se sabe" in call("POST", f"/{order['id']}/pagos", 503, **body)["error"]["message"]
    lost = call("GET", f"/{order['id']}")["events"][0]  # who tried it, even if nobody repeats it
    assert (lost["kind"], lost["data"]) == (
        "sin_respuesta_de_odoo",
        {"tried": "pagado", "position": 1, "amount": "121", "date": DAY},
    )
    for _again in range(2):
        assert call("POST", f"/{order['id']}/pagos", **body)["paid"] is True
    assert len(odoo.orders[order["number"]]["payments"]) == 1
    assert _kinds(call("GET", f"/{order['id']}")).count("pagado") == 1


def test_undoing_lets_it_be_cancelled(buy, call, refused, odoo):  # noqa: F811
    order = buy()
    path = f"/{order['id']}"
    call("POST", f"{path}/factura", **BILL)
    call("POST", f"{path}/pagos", position=1, source_id=46, amount="121", date=DAY)
    for step in ("cancelar", "corregir"):
        assert "Primero hay que anularlos" in refused(f"{path}/{step}", 422, reason="Me equivoqué")
        assert call("GET", path)["status"] == "aprobado"
    assert call("POST", f"{path}/pagos/1/anular", reason="Error")["payments"][0]["undone"] is True
    assert call("POST", f"{path}/factura/anular", number="1-23", reason="Error")["bills"] == []
    call("POST", f"{path}/factura", **BILL)  # the same number again, and it is written again
    call("POST", f"{path}/factura/anular", number="1-23", reason="Error")
    done = call("POST", f"{path}/cancelar", reason="No va")
    assert (done["status"], odoo.orders[order["number"]]["state"]) == ("cancelado", "cancel")
    assert _kinds(done)[:6] == [
        "cancelado", "factura_anulada", "factura_cargada", "factura_anulada", "pago_anulado", "pagado",
    ]  # fmt: skip
    call("POST", f"{path}/pagos", 409, position=2, source_id=46, amount="1", date=DAY)
    assert call("GET", f"{path}/odoo")["status"] == "cancelled"


def test_a_correction_cancels_the_old_one_in_odoo(buy, call, odoo):  # noqa: F811
    old = buy()
    new = call("POST", f"/{old['id']}/corregir", 201, reason="Más cantidad", lines=[line(MOUSE, 2, "100")])
    assert (new["status"], list(odoo.orders)) == ("pendiente_aprobacion", [old["number"]])
    assert odoo.orders[old["number"]]["state"] == "cancel"
    call("POST", f"/{new['id']}/aprobar")
    assert odoo.orders[new["number"]]["total"] == "242.00"
    # Only the papers: it is born approved, and goes at once.
    same = call("POST", f"/{new['id']}/corregir", 201, reason="Otra nota", notes="Nota")
    assert (same["status"], odoo.orders[same["number"]]["state"]) == ("aprobado", "purchase")


def test_if_odoo_does_not_answer_it_is_not_cancelled(buy, call, refused, odoo):  # noqa: F811
    order = buy()
    odoo.loses = True
    refused(f"/{order['id']}/cancelar", 503, reason="No va")
    assert call("GET", f"/{order['id']}")["status"] == "aprobado"
    assert call("POST", f"/{order['id']}/cancelar", reason="No va")["status"] == "cancelado"


def test_a_draft_never_asks_odoo(draft, call, odoo):  # noqa: F811
    order = draft(**PESOS)
    call("POST", f"/{order['id']}/odoo", 409)
    call("POST", f"/{order['id']}/cancelar")
    assert odoo.calls == []


def test_dollars_are_not_sent(approved, call, odoo):  # noqa: F811
    order = approved()
    assert call("GET", f"/{order['id']}/odoo")["status"] == "dollars"
    assert "dólares" in call("POST", f"/{order['id']}/odoo", 409)["error"]["message"]
    call("POST", f"/{order['id']}/cancelar", reason="No va")
    assert odoo.calls == []


@pytest.mark.parametrize("loses", [False, True])
def test_one_that_may_be_in_odoo_is_not_cancelled_with_the_connection_off(buy, call, refused, odoo, monkeypatch, loses):  # noqa: F811
    odoo.loses = loses
    order = buy()
    monkeypatch.setattr(settings, "ODOO_PURCHASES_ON", False)
    for step in ("cancelar", "corregir"):
        assert refused(f"/{order['id']}/{step}", 503, reason="Me equivoqué") == service.OFF_BUT_SENT
    assert call("GET", f"/{order['id']}")["status"] == "aprobado"


def test_without_its_settings_everything_works_as_before(buy, call, odoo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "ODOO_PURCHASES_ON", False)
    order = buy()
    assert call("GET", f"/{order['id']}/odoo")["status"] == "off"
    call("POST", f"/{order['id']}/odoo", 503)
    assert call("POST", f"/{order['id']}/cancelar", reason="No va")["status"] == "cancelado"
    assert odoo.calls == []


@pytest.mark.parametrize(
    ("error", "status", "text"),
    [
        (OdooValidacion("x", "La fecha no puede ser futura."), 422, "La fecha no puede ser futura."),
        (OdooPermiso("x", "internal detail"), 503, service.NO_PERMISSION),
        (OdooMetodoInexistente("x", "internal detail"), 503, service.FAILED),
        (OdooError("x", "internal detail"), 503, service.FAILED),
    ],
)
def test_only_the_reasons_for_the_person_are_shown(buy, call, odoo, error, status, text):  # noqa: F811
    path = f"/{buy()['id']}"
    odoo.fails = error
    assert call("POST", f"{path}/factura", status, **BILL)["error"]["message"] == text
    assert "factura_cargada" not in _kinds(call("GET", path))


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("factura", {**BILL, "number": "123"}),
        ("factura", {**BILL, "number": "1-123456789"}),
        ("pagos", {"position": 1, "source_id": 46, "amount": "0", "date": DAY}),
        ("pagos", {"position": 1, "source_id": 46, "amount": "1.001", "date": DAY}),
        ("pagos", {"position": 0, "source_id": 46, "amount": "1", "date": DAY}),
        ("pagos/1/anular", {"reason": " "}),
    ],
)
def test_what_is_wrong_never_reaches_odoo(buy, call, odoo, path, body):  # noqa: F811
    order = buy()
    before = len(odoo.calls)
    call("POST", f"/{order['id']}/{path}", 422, **body)
    assert len(odoo.calls) == before


def test_who_can_do_each_thing(client, auth_headers, rol_ventas, grant_permiso, db, active_user, company):  # noqa: F811
    order = SupplierOrder(
        number="N-DEMO", company_id=company, supplier_id=SUPPLIER, status="aprobado", currency="ARS",
        net=100, vat=21, total=121, created_by_id=active_user.id,
    )  # fmt: skip
    db.add(order)
    db.flush()
    base = f"/api/administracion/compras-nuevas/pedidos/{order.id}"
    payment = {"position": 1, "source_id": 46, "amount": "1", "date": DAY}
    calls = (
        ("GET", f"{base}/odoo", None, SEE),
        ("POST", f"{base}/odoo", None, MANAGE),
        ("POST", f"{base}/factura", BILL, MANAGE),
        ("POST", f"{base}/factura/anular", {"number": "1-23", "reason": "x"}, MANAGE),
        ("GET", SOURCES, None, PAY),
        ("POST", f"{base}/pagos", payment, PAY),
        ("POST", f"{base}/pagos/1/anular", {"reason": "x"}, PAY),
    )
    for permission in (None, TRIAL, SEE, MANAGE, PAY):
        if permission:
            grant_permiso(rol_ventas, permission)
        granted = (TRIAL, SEE, MANAGE, PAY)[: (TRIAL, SEE, MANAGE, PAY).index(permission) + 1] if permission else ()
        for method, url, body, needs in calls:
            answer = client.request(method, url, headers=auth_headers, json=body)
            assert (answer.status_code != 403) == (TRIAL in granted and needs in granted), (permission, url)


def test_the_paid_ones_are_asked_all_at_once(buy, draft, approved, call, odoo, db, active_user, monkeypatch):  # noqa: F811
    whole, part, dollars, waiting = buy(), buy(), approved(), draft(**PESOS)
    for order, amount in ((whole, "121"), (part, "100")):
        call("POST", f"/{order['id']}/pagos", position=1, source_id=46, amount=amount, date=DAY)
    orders = [db.get(SupplierOrder, o["id"]) for o in (whole, part, dollars, waiting)]
    odoo.calls.clear()
    assert (service.paid(db, active_user, orders), odoo.calls) == ({whole["id"]}, ["pricing_read"])
    odoo.fails = OdooNoResponde("x", "timeout")
    with pytest.raises(HTTPException) as error:
        service.paid(db, active_user, orders)
    assert (error.value.status_code, error.value.detail) == (503, service.UNREAD)
    assert odoo.waits == 5  # the list of orders waits for it
    odoo.calls.clear()
    with pytest.raises(HTTPException, match="No se pudo leer Odoo"):
        service.paid(db, active_user, orders)
    assert odoo.calls == []  # and the next ones don't, for a while
    monkeypatch.setattr(service, "monotonic", lambda: service._asleep_until + 1)
    assert service.paid(db, active_user, orders) == {whole["id"]}
    monkeypatch.setattr(settings, "ODOO_PURCHASES_ON", False)
    assert service.paid(db, active_user, orders) == set()


def test_one_on_account_is_sent_billed_and_paid_too(buy, call, odoo, db, active_user):  # noqa: F811
    """ "Cuenta corriente", that comes with the reception, is an approved order to be paid later."""
    odoo.fails = OdooNoResponde("x", "timeout")
    path = f"/{buy()['id']}"
    order = db.get(SupplierOrder, int(path[1:]))
    order.status = "en_cuenta_corriente"
    db.commit()
    assert call("GET", f"{path}/odoo")["status"] == "absent"
    service.send_if_on(db, order, active_user)
    assert call("GET", f"{path}/odoo")["status"] == "present"
    assert len(call("POST", f"{path}/factura", **BILL)["bills"]) == 1
    assert service.paid(db, active_user, [order]) == set()
    assert call("POST", f"{path}/pagos", position=1, source_id=46, amount="121", date=DAY)["paid"] is True
    assert service.paid(db, active_user, [order]) == {order.id}
    assert call("POST", f"{path}/pagos/1/anular", reason="Mal cargado")["paid"] is False
    assert order.status == "en_cuenta_corriente"


def test_deposito_receives_it_once_it_is_paid(buy, call, odoo, rol_ventas, grant_permiso):  # noqa: F811
    grant_permiso(rol_ventas, "deposito.recibir_mercaderia")
    order, other = buy(), buy()
    path = f"/{order['id']}"

    def waiting() -> list[int]:
        return [o["id"] for o in call("GET", "?process=por_recibir")["items"]]

    call("POST", f"{path}/pagos", position=1, source_id=46, amount="100", date=DAY)
    assert waiting() == []
    call("POST", f"{path}/recepcion/recibido", 409)
    call("POST", f"{path}/pagos", position=2, source_id=46, amount="21", date=DAY)
    assert waiting() == [order["id"]]
    odoo.calls.clear()
    seen = {o["id"]: o["process"] for o in call("GET", "")["items"]}
    assert (seen, odoo.calls) == ({order["id"]: "por_recibir", other["id"]: None}, ["pricing_read"])
    odoo.fails = OdooNoResponde("x", "timeout")
    assert {o["payment_unknown"] for o in call("GET", "")["items"]} == {service.UNREAD}
    odoo.calls.clear()
    assert call("GET", "?process=por_recibir")["notice"] == service.UNREAD
    assert odoo.calls == []  # the lists wait, but receiving one always asks
    odoo.fails = OdooNoResponde("x", "timeout")
    call("POST", f"{path}/recepcion/recibido", 503)
    assert call("POST", f"{path}/recepcion/recibido")["process"] == "recibido"
    assert odoo.calls == ["pricing_read", "pricing_read"]
    call("POST", f"{path}/cancelar", 409, reason="x")


def test_only_a_read_without_answer_makes_the_lists_wait_and_any_answer_ends_it(buy, call, odoo, db, active_user):  # noqa: F811
    order = buy()
    orders = [db.get(SupplierOrder, order["id"])]
    odoo.loses = True
    call("POST", f"/{order['id']}/factura", 503, **BILL)
    assert service.paid(db, active_user, orders) == set()  # a slow step: the list still asks
    odoo.fails = OdooNoResponde("x", "timeout")
    call("GET", f"/{order['id']}/odoo", 503)
    with pytest.raises(HTTPException, match="No se pudo leer Odoo"):
        service.paid(db, active_user, orders)
    assert service.paid(db, active_user, orders, now=True) == set()  # receiving one always asks
    odoo.fails = OdooNoResponde("x", "timeout")
    call("GET", f"/{order['id']}/odoo", 503)
    odoo.fails = OdooValidacion("x", "No.")
    call("POST", f"/{order['id']}/factura", 422, **BILL)
    assert service.paid(db, active_user, orders) == set()


def _without_key(db, user) -> None:
    credenciales.revocar_credencial(db, user.id)
    db.commit()


def _expired(db, user) -> None:
    db.get(OdooCredencial, user.id).vence_el = datetime.now(UTC) - timedelta(days=1)
    db.commit()


@pytest.mark.parametrize("spoil", [_without_key, _expired])
def test_without_a_key_of_ones_own_nothing_is_done(buy, call, refused, odoo, db, active_user, spoil):  # noqa: F811
    order = buy()
    path = f"/{order['id']}"
    spoil(db, active_user)
    odoo.calls.clear()
    payment = {"position": 1, "source_id": 46, "amount": "1", "date": DAY}
    for step, body in (
        ("factura", BILL),
        ("pagos", payment),
        ("cancelar", {"reason": "Me equivoqué"}),
        ("corregir", {"reason": "Me equivoqué"}),
    ):
        assert refused(f"{path}/{step}", 403, **body) == service.NO_KEY
    call("GET", f"{path}/odoo", 403)
    with pytest.raises(HTTPException, match="clave de Odoo"):
        service.paid(db, active_user, [db.get(SupplierOrder, order["id"])])
    left = call("GET", path)
    assert (left["status"], _kinds(left)[0], odoo.calls) == ("aprobado", "enviado_a_odoo", [])


def test_what_arrived_stays_in_deposito_when_its_payment_is_undone(
    buy, call, odoo, db, active_user, rol_ventas, grant_permiso, monkeypatch  # noqa: F811
):  # fmt: skip
    grant_permiso(rol_ventas, "deposito.recibir_mercaderia")
    order = buy(lines=[line(MOUSE, 2, "50")])  # 121 with its VAT
    path = f"/{order['id']}"
    units = {"lines": [{"line_id": order["lines"][0]["id"], "quantity": 1}]}

    def seen() -> list[tuple]:
        """In each list that shows it: its step, whether it began to arrive, and why it can't go on."""
        lists = [call("GET", query)["items"] for query in ("?process=por_recibir", "")]
        return [(o["process"], o["receiving"], o["arrival_stopped"]) for one in lists for o in one]

    call("POST", f"{path}/pagos", position=1, source_id=46, amount="121", date=DAY)
    call("POST", f"{path}/recepcion/arribos", **units)
    assert seen() == [("por_recibir", True, None)] * 2
    call("POST", f"{path}/cuenta-corriente", 409)  # paid: what is missing can already come
    call("POST", f"{path}/pagos/1/anular", reason="Caja equivocada")
    assert seen() == [("por_recibir", True, reception.PAYMENT_GONE)] * 2
    assert call("GET", f"{path}/recepcion")["arrival_stopped"] == reception.PAYMENT_GONE
    for more, body in (("arribos", units), ("recibido", {})):
        call("POST", f"{path}/recepcion/{more}", 409, **body)
    # Without an answer it is still there: only why it can't go on is not known.
    odoo.fails = OdooNoResponde("x", "timeout")
    assert seen() == [("por_recibir", True, None)] * 2
    odoo.fails = OdooNoResponde("x", "timeout")  # each one fails once
    call("POST", f"{path}/cuenta-corriente", 503)
    monkeypatch.setattr(service, "_asleep_until", 0.0)
    monkeypatch.setattr(settings, "ODOO_PURCHASES_ON", False)
    assert seen() == [("por_recibir", True, service.OFF)] * 2
    monkeypatch.setattr(settings, "ODOO_PURCHASES_ON", True)
    # On account it goes on, and that is not taken back with something received.
    assert call("POST", f"{path}/cuenta-corriente")["arrival_stopped"] is None
    call("POST", f"{path}/recepcion/arribos", **units)
    call("POST", f"{path}/cuenta-corriente/revertir", 409, reason="x")


def test_what_arrived_can_be_undone_after_its_payment(buy, call, odoo, rol_ventas, grant_permiso):  # noqa: F811
    grant_permiso(rol_ventas, "deposito.recibir_mercaderia")
    order = buy()
    path = f"/{order['id']}"
    call("POST", f"{path}/pagos", position=1, source_id=46, amount="121", date=DAY)
    call("POST", f"{path}/recepcion/arribos", lines=[{"line_id": order["lines"][0]["id"], "quantity": 1}])
    call("POST", f"{path}/pagos/1/anular", reason="Caja equivocada")
    assert call("POST", f"{path}/recepcion/deshacer-recibido")["process"] is None
    assert call("GET", "?process=por_recibir")["items"] == []
    undone = call("GET", path)["events"][0]
    assert (undone["kind"], undone["data"]) == ("recepcion_undo_recibido", {"units": 1})
    assert call("POST", f"{path}/cancelar", reason="No va")["status"] == "cancelado"


def test_who_has_no_key_sees_every_order_and_reads_why(
    buy, call, odoo, db, active_user, rol_ventas, grant_permiso  # noqa: F811
):  # fmt: skip
    grant_permiso(rol_ventas, "deposito.recibir_mercaderia")
    order, account = buy(), buy()
    call("POST", f"/{account['id']}/cuenta-corriente")
    call("POST", f"/{order['id']}/pagos", position=1, source_id=46, amount="121", date=DAY)
    _without_key(db, active_user)
    seen = {o["id"]: (o["process"], o["payment_unknown"]) for o in call("GET", "")["items"]}
    assert seen == {order["id"]: (None, service.NO_KEY), account["id"]: ("por_recibir", None)}
    receive = f"/{order['id']}/recepcion/recibido"
    waiting = call("GET", "?process=por_recibir")
    assert ([o["id"] for o in waiting["items"]], waiting["notice"]) == ([account["id"]], service.NO_KEY)
    assert call("POST", receive, 403)["error"]["message"] == service.NO_KEY
    assert call("POST", f"/{account['id']}/recepcion/recibido")["process"] == "recibido"
    credenciales.guardar_credencial(db, active_user.id, 77, KEY, None)
    assert call("POST", receive)["process"] == "recibido"


def _told(order: dict) -> tuple[str, str]:
    return order["events"][0]["kind"], order["events"][0]["data"]["reason"]


def test_an_approval_that_does_not_get_to_odoo_says_why(buy, call, odoo, db, active_user):  # noqa: F811
    odoo.fails = OdooValidacion("x", "El proveedor: no está en Odoo.")
    order = buy()
    assert (order["status"], _told(order)) == ("aprobado", ("no_enviado_a_odoo", "El proveedor: no está en Odoo."))
    _without_key(db, active_user)
    order = buy()
    assert (order["status"], _told(order)) == ("aprobado", ("no_enviado_a_odoo", service.NO_KEY))
    credenciales.guardar_credencial(db, active_user.id, 77, KEY, None)
    assert call("POST", f"/{order['id']}/odoo")["status"] == "present"


@pytest.mark.parametrize("renewed", [True, False])
def test_a_refused_key_is_renewed_and_nothing_is_left_half_done(
    buy, call, refused, odoo, db, active_user, monkeypatch, renewed  # noqa: F811
):  # fmt: skip
    path = f"/{buy()['id']}"
    asked = []

    def issue(user_id, days):
        asked.append(user_id)
        if not renewed:
            raise OdooNoResponde("x", "timeout")
        odoo.key = "another-key"
        return {"key": odoo.key, "expiration": None}

    monkeypatch.setattr(provision, "pricing_upsert_user", lambda *_args: 77)
    monkeypatch.setattr(provision, "pricing_issue_key", issue)
    monkeypatch.setattr(sync, "_partner_del_gemelo", lambda *_args: 1)
    odoo.fails = OdooCredencialesInvalidas("x", "internal detail")
    text = call("POST", f"{path}/cancelar", 503, reason="No va")["error"]["message"]
    assert (text, asked) == (service.KEY_RENEWED if renewed else service.KEY_REFUSED, [active_user.id])
    db.expire_all()
    left = call("GET", path)
    assert (left["status"], _kinds(left)[0]) == ("aprobado", "enviado_a_odoo")  # the new key was saved, and only that
    if renewed:
        assert call("POST", f"{path}/cancelar", reason="No va")["status"] == "cancelado"


def test_a_key_that_could_not_be_renewed_is_not_tried_by_every_list(buy, odoo, db, active_user, monkeypatch):  # noqa: F811
    orders = [db.get(SupplierOrder, buy()["id"])]
    tries = []
    monkeypatch.setattr(service, "renovar_clave", lambda _db, user: tries.append(user.id))
    odoo.key = "another-key"  # Odoo refuses the one the person has
    monkeypatch.setattr(odoo, "execute_kw", _refuses(odoo, odoo.execute_kw))
    for _again in range(3):
        with pytest.raises(HTTPException) as error:
            service.paid(db, active_user, orders)
        assert error.value.detail == service.KEY_REFUSED
    assert tries == [active_user.id]
    service._refused_until[active_user.id + 1] = service._refused_until.pop(active_user.id)
    odoo.key = KEY  # the pause of somebody else is not mine
    assert service.paid(db, active_user, orders) == set()
    odoo.key = "another-key"
    with pytest.raises(HTTPException):
        service.paid(db, active_user, orders)
    odoo.key = KEY
    assert service.paid(db, active_user, orders, now=True) == set()  # a step always asks, and it ends the pause
    assert active_user.id not in service._refused_until
    odoo.key = "another-key"
    with pytest.raises(HTTPException):
        service.paid(db, active_user, orders)
    monkeypatch.setattr(service, "renovar_clave", lambda *_args: True)
    with pytest.raises(HTTPException, match="ya se generó una nueva"):
        service.paid(db, active_user, orders, now=True)
    assert active_user.id not in service._refused_until  # nor after getting a new one


def _refuses(odoo, real):
    def execute_kw(who, *args, **kwargs):
        if who.key != odoo.key:
            raise OdooCredencialesInvalidas("x", "internal detail")
        return real(who, *args, **kwargs)

    return execute_kw


def test_the_sources_are_those_of_odoo(buy, client, auth_headers):
    buy()
    (source,) = client.get(SOURCES, headers=auth_headers).json()
    assert (source["id"], source["name"], source["balance"], source["ready"]) == (46, "Caja Demo", "500.00", True)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "odoo"),
        ("POST", "odoo"),
        ("POST", "factura"),
        ("POST", "factura/anular"),
        ("POST", "pagos"),
        ("POST", "pagos/1/anular"),
    ],
)
def test_a_number_the_column_cannot_hold_is_refused(
    call,  # noqa: F811
    client,
    auth_headers,
    grant_permiso,
    rol_ventas,
    method,
    path,
):
    grant_permiso(rol_ventas, "administracion.ejecutar_pagos")
    for number in (0, 2**63):
        r = client.request(method, f"{URL}/{number}/{path}", headers=auth_headers)
        assert r.status_code == 422, r.text
        assert ["path", "order_id"] in [e["loc"] for e in r.json()["detail"]]
