"""What is chosen in a sale goes to Odoo by itself (owner, 28/12: «si lo selecciono debería pasarlo automático a odoo si
no se pasó»), with the rules of the full loads and those turned off. On Postgres, over an in-memory Odoo; every customer
and product is invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.models.configuracion import Configuracion
from app.models.odoo_cliente import ODOO_CREADO, ODOO_PENDIENTE, AltaClienteEnCurso, OdooCliente
from app.models.odoo_producto import OBSERVADO, PENDIENTE, SINCRONIZADO, OdooProducto
from app.services import trial_products
from app.services.odoo import clientes, on_choice, productos
from app.services.odoo import clientes_carga as load
from app.services.odoo.rpc import OdooNoResponde
from app.workers.context import WorkerContext
from app.workers.handlers import odoo_clientes, odoo_on_choice
from sqlalchemy import text

from tests.services.odoo import test_odoo_productos_postgres as catalogue
from tests.services.odoo.test_odoo_clientes_carga_postgres import (  # noqa: F401 - fixtures
    COMPANY,
    CUIT,
    EMPTY,
    OWN,
    PERSON,
    SHOP,
    odoo,
    opened,
)
from tests.services.odoo.test_odoo_productos_postgres import sesion  # noqa: F401 - fixture

pytestmark = pytest.mark.postgres

NO_ANSWER = OdooNoResponde("res.partner.pricing_load_customers", "connection error (ReadTimeout)")


@pytest.fixture()
def rung(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    messages: list[str] = []
    monkeypatch.setattr(
        odoo_on_choice, "crear_notificaciones_para_permisos", lambda _db, *, mensaje, **_: messages.append(mensaje)
    )
    monkeypatch.setattr(clientes, "configurado", lambda: True)
    return messages


@pytest.fixture()
def bells(rung, monkeypatch) -> list[str]:
    """The bells rung, with only the customers' half of the worker."""
    monkeypatch.setattr(productos, "pasar_pendientes", lambda _keep_going: {})
    return rung


def _pass(monkeypatch: pytest.MonkeyPatch, open_session: Any, later: timedelta = timedelta(0)) -> Any:
    """One turn of the worker, `later` from now."""
    now = datetime.now(UTC) + later
    monkeypatch.setattr(odoo_on_choice, "get_background_db", open_session)
    monkeypatch.setattr(odoo_on_choice, "_now", lambda: now)
    monkeypatch.setattr(productos, "_ahora", lambda: now)
    return odoo_on_choice.handler.run(WorkerContext(stop_requested=lambda: False, deadline=now + timedelta(minutes=4)))


def _switch(open_session: Any, value: str = on_choice.ON) -> None:
    with open_session() as db:
        db.merge(Configuracion(clave=on_choice.SWITCH, valor=value, tipo="string"))


def _choose(open_session: Any, cust_id: int) -> bool:
    with open_session() as db:
        return on_choice.ask_customer(db, cust_id)


def _customer(open_session: Any, cust_id: int) -> tuple[Any, str | None]:
    """Its row and what the screen says of it."""
    with open_session() as db:
        row = db.get(OdooCliente, cust_id)
        notice = on_choice.customer_notice(db, cust_id)
        db.expunge_all()
    return row, notice.text if notice else None


# --- Customers -----------------------------------------------------------------------------------------------------


def test_the_customer_chosen_goes_alone_as_the_load_would_send_it(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _switch(opened)
    assert _choose(opened, COMPANY) and _choose(opened, COMPANY)  # two people at once

    row, notice = _customer(opened, COMPANY)
    assert (row.odoo_estado, row.origen, row.documento, notice) == (ODOO_PENDIENTE, "backfill", CUIT, on_choice.PASSING)
    assert _pass(monkeypatch, opened).success

    row, notice = _customer(opened, COMPANY)
    (contact,) = odoo.contacts.values()
    assert (row.odoo_estado, row.odoo_partner_id, notice) == (ODOO_CREADO, contact["id"], None)
    assert (contact["pricing_cust_id"], contact["vat"], contact["email"]) == (COMPANY, CUIT, "demo@example.com")
    # It is of no load: undoing one leaves it. And the full load has nothing to send of it.
    assert (row.load_run, row.sent_hash is not None) == (None, True)
    with opened() as db:
        assert not load.is_on(db)
    assert load.run(apply=True).unchanged == 1
    assert sum(1 for c in odoo.contacts.values() if c["pricing_cust_id"] == COMPANY) == 1


def test_switched_off_nothing_is_written_in_odoo_and_it_waits(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _choose(opened, COMPANY)

    assert _pass(monkeypatch, opened).detail == {"skipped": "off"}
    assert (odoo.contacts, _customer(opened, COMPANY)[1]) == ({}, on_choice.OFF)
    # The queue of the customers created from Pricing does not take it either: it would send it without its CUIT.
    monkeypatch.setattr(odoo_clientes, "get_background_db", opened)
    assert odoo_clientes._reclamar(datetime.now(UTC), set()) == []

    _switch(opened)
    _pass(monkeypatch, opened)
    assert _customer(opened, COMPANY)[1] is None


def test_odoo_down_is_told_and_tried_again_by_itself(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _switch(opened)
    _choose(opened, COMPANY)
    odoo.fail = [NO_ANSWER]

    _pass(monkeypatch, opened)
    row, notice = _customer(opened, COMPANY)
    assert (row.odoo_intentos, "no contesta" in notice) == (1, True)
    _pass(monkeypatch, opened)
    assert _customer(opened, COMPANY)[0].odoo_estado == ODOO_PENDIENTE  # not yet
    _pass(monkeypatch, opened, timedelta(minutes=3))
    assert _customer(opened, COMPANY)[1] is None


def test_it_never_stops_trying_and_rings_the_bell_once(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _switch(opened)
    _choose(opened, COMPANY)
    odoo.fail = [NO_ANSWER] * 10
    for turn in range(11):
        _pass(monkeypatch, opened, timedelta(days=turn))
    assert (len(bells), _customer(opened, COMPANY)[1]) == (1, None)


def test_choosing_it_again_does_not_wait_for_the_next_try(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _switch(opened)
    _choose(opened, COMPANY)
    odoo.fail = [NO_ANSWER]
    _pass(monkeypatch, opened)
    _choose(opened, COMPANY)
    _pass(monkeypatch, opened)
    assert _customer(opened, COMPANY)[1] is None


def test_a_lost_answer_or_the_full_load_at_once_give_one_contact(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _switch(opened)
    _choose(opened, COMPANY)
    _choose(opened, SHOP)
    odoo.lose_answer = True
    _pass(monkeypatch, opened)
    load.run(apply=True)  # while it waits for its next try
    _pass(monkeypatch, opened, timedelta(minutes=3))
    numbers = [c["pricing_cust_id"] for c in odoo.contacts.values()]
    assert len(numbers) == len(set(numbers))
    assert (_customer(opened, COMPANY)[1], _customer(opened, SHOP)[1]) == (None, None)


def test_one_that_breaks_the_run_does_not_hold_the_others(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _switch(opened)
    _choose(opened, COMPANY)
    _choose(opened, PERSON)
    save = load._save

    def broken(sent, started) -> None:
        if any(customer.pricing_cust_id == COMPANY for customer, *_ in sent):
            raise ValueError("demo")
        save(sent, started)

    monkeypatch.setattr(load, "_save", broken)
    _pass(monkeypatch, opened)
    row, notice = _customer(opened, COMPANY)
    assert (row.odoo_intentos, row.odoo_ultimo_error, "no lo aceptó" in notice) == (1, "ValueError", True)
    assert _customer(opened, PERSON)[1] is None


def test_bad_data_goes_and_only_blocks_the_invoice(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _switch(opened)
    _choose(opened, EMPTY)
    _pass(monkeypatch, opened)
    row, notice = _customer(opened, EMPTY)
    assert (row.odoo_estado, row.block_reason, notice) == (ODOO_CREADO, "no_document", None)


def test_a_document_that_a_contact_of_odoo_has_waits_for_a_person(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    _switch(opened)
    odoo.add(name="Cargado a mano", vat=CUIT, active=True)
    _choose(opened, COMPANY)
    _choose(opened, PERSON)
    _pass(monkeypatch, opened)
    assert ("vincular" in _customer(opened, COMPANY)[1], _customer(opened, PERSON)[1]) == (True, None)
    assert (len(odoo.contacts), len(bells)) == (2, 1)
    assert str(COMPANY) in bells[0] and CUIT not in bells[0]


def test_one_created_from_pricing_keeps_its_own_queue(opened, odoo, bells, monkeypatch) -> None:  # noqa: F811
    """That queue has no switch: what is said of it does not speak of this one, nor promises more tries."""
    with opened() as db:
        db.add(
            OdooCliente.desde_gbp(
                COMPANY, nombre="Demo SA", documento_tipo="CUIT", documento=CUIT, condicion_fiscal=None, origen="alta"
            )
        )
    assert (_choose(opened, COMPANY), _customer(opened, COMPANY)[1]) == (True, on_choice.PASSING)
    with opened() as db:
        db.get(OdooCliente, COMPANY).odoo_ultimo_error = "OdooNoResponde res.partner.create"
    assert _customer(opened, COMPANY)[1] == "Todavía no está en Odoo: Odoo no contesta."
    _switch(opened)
    _pass(monkeypatch, opened)
    assert odoo.contacts == {}


def test_who_cannot_be_passed_gets_no_record(opened, odoo, bells) -> None:  # noqa: F811
    with opened() as db:
        db.add(AltaClienteEnCurso(documento=CUIT, datos={}))
    # Being created, our own company, and one that does not exist.
    assert [_choose(opened, i) for i in (COMPANY, OWN, 999)] == [False, False, False]
    with opened() as db:
        assert db.execute(text("SELECT count(*) FROM odoo_clientes")).scalar() == 0


# --- Products ------------------------------------------------------------------------------------------------------


@pytest.fixture()
def products(sesion, rung, monkeypatch) -> catalogue.FakeOdoo:  # noqa: F811
    fake = catalogue.FakeOdoo()
    monkeypatch.setattr(productos, "identidad_sistema", lambda: None)
    monkeypatch.setattr(productos, "cliente", lambda: fake)
    monkeypatch.setattr(odoo_on_choice, "_customers", lambda _ctx: {})
    _switch(sesion)
    for item_id in (1, 2, 3):
        catalogue._item(sesion, item_id)
    return fake


def _choose_product(open_session: Any, *item_ids: int) -> None:
    with open_session() as db:
        on_choice.ask_products(db, item_ids)


def _product(open_session: Any, item_id: int) -> tuple[str, str | None]:
    with open_session() as db:
        notice = on_choice.product_notices(db, [item_id]).get(item_id)
        return db.get(OdooProducto, item_id).estado, notice.text if notice else None


def test_only_the_products_chosen_go(sesion, products, monkeypatch) -> None:  # noqa: F811
    _choose_product(sesion, 1, 2)
    _choose_product(sesion, 1)
    assert _product(sesion, 1) == (PENDIENTE, on_choice.PASSING)

    _pass(monkeypatch, sesion)

    assert sorted(p["pricing_item_id"] for p in products.productos.values()) == [1, 2]
    assert _product(sesion, 1) == (SINCRONIZADO, None)
    with sesion() as db:
        assert not productos.activa(db)  # the load of all of them stays off
        assert db.get(OdooProducto, 3) is None
    resumen = productos.ejecutar(aplicar=True)
    assert (resumen.creados, resumen.sin_cambios) == (1, 2)


def test_a_product_that_cannot_go_says_why(sesion, products, monkeypatch) -> None:  # noqa: F811
    catalogue._item(sesion, 4, ivas=(1, 2))
    catalogue._item(sesion, 5, cat_id=72)
    _choose_product(sesion, 4, 5, 1)
    _pass(monkeypatch, sesion)
    assert [_product(sesion, i)[0] for i in (4, 5, 1)] == [OBSERVADO, OBSERVADO, SINCRONIZADO]
    assert "más de un IVA" in _product(sesion, 4)[1] and "no es para la venta" in _product(sesion, 5)[1]
    # Its IVA corrected in GBP: it goes by itself.
    with sesion() as db:
        db.execute(text("DELETE FROM tb_item_taxes WHERE item_id = 4 AND tax_id = 2"))
    _pass(monkeypatch, sesion, timedelta(minutes=3))
    assert _product(sesion, 4) == (SINCRONIZADO, None)


def test_products_with_odoo_down_are_tried_again(sesion, products, monkeypatch) -> None:  # noqa: F811
    _choose_product(sesion, 1)
    products.fallar["product.product.create"] = [OdooNoResponde("product.product.create", "timeout")]
    _pass(monkeypatch, sesion)
    assert _product(sesion, 1)[0] == PENDIENTE and "no contesta" in _product(sesion, 1)[1]
    writes = len(products.escrituras)
    _pass(monkeypatch, sesion)
    assert len(products.escrituras) == writes  # not yet
    _pass(monkeypatch, sesion, timedelta(minutes=3))
    assert _product(sesion, 1) == (SINCRONIZADO, None)


def test_what_nobody_expected_waits_its_turn_too(sesion, products, monkeypatch) -> None:  # noqa: F811
    _choose_product(sesion, 1)
    monkeypatch.setattr(productos, "_planificar", lambda *_: 1 / 0)
    _pass(monkeypatch, sesion)
    with sesion() as db:
        row = db.get(OdooProducto, 1)
        assert (row.intentos, row.ultimo_error) == (1, "ZeroDivisionError")


def test_the_guard_of_the_full_load_does_not_stop_the_chosen_ones(sesion, products, monkeypatch) -> None:  # noqa: F811
    productos.ejecutar(aplicar=True, limite=2)
    monkeypatch.setattr(productos, "SALTO_MINIMO", 0)
    products.productos.clear()  # the others are not in Odoo any more: a full load asks a person first
    _choose_product(sesion, 3)
    _pass(monkeypatch, sesion)
    assert _product(sesion, 3) == (SINCRONIZADO, None)
    with pytest.raises(productos.CambioSospechoso):
        productos.ejecutar(aplicar=True)


def test_a_run_for_the_chosen_ones_touches_no_other_product(sesion, products, monkeypatch) -> None:  # noqa: F811
    productos.ejecutar(aplicar=True, limite=2)
    catalogue._cambiar(sesion, 1, item_desc="otro nombre")
    catalogue._item(sesion, 6, ivas=())
    products.escrituras.clear()
    _choose_product(sesion, 3)
    _pass(monkeypatch, sesion)
    assert products.por_numero(1)["name"] == "PRODUCTO 1"
    assert (products.escrituras, _product(sesion, 3)[0]) == (["product.product.create"], SINCRONIZADO)
    with sesion() as db:
        assert db.get(OdooProducto, 6) is None


def test_a_trial_product_waits_untouched_until_their_own_switch_is_on(sesion, products, monkeypatch) -> None:  # noqa: F811
    catalogue.add_trial_products(sesion)
    _choose_product(sesion, 1, catalogue.UNIT)
    _pass(monkeypatch, sesion)
    assert [p["pricing_item_id"] for p in products.productos.values()] == [1]
    assert _product(sesion, catalogue.UNIT) == (PENDIENTE, on_choice.TRIAL_OFF)
    with sesion() as db:
        row = db.get(OdooProducto, catalogue.UNIT)
        assert (row.intentos, row.ultimo_error) == (0, None)

    catalogue.switch_trial_products(sesion, trial_products.ODOO_ON)
    assert _product(sesion, catalogue.UNIT) == (PENDIENTE, on_choice.PASSING)
    _pass(monkeypatch, sesion)
    assert _product(sesion, catalogue.UNIT) == (SINCRONIZADO, None)
    assert len(products.productos) == 2  # only the one chosen
