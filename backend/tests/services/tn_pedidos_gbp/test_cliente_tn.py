"""P2 (tn-pedidos-gbp S5): a TN buyer with a DNI and no customer is created through the existing alta
(`clientes_alta`: claim, duplicate search, GBP create, Pricing row, seller), as Consumidor Final, with the TN channel's
seller; then the TN order is linked to it and the shadow rebuilds it. GBP is a fake; every value is invented."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.core.config import settings
from app.models.cliente_contacto import ClienteVendedor
from app.models.odoo_cliente import AltaClienteEnCurso, OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import TnOrderGbp
from app.services.gbp.clientes import GbpAltaRechazada
from app.services.tn_pedidos_gbp.cliente_tn import ClienteTnError, crear_cliente_para_pedido
from app.services.tn_pedidos_sombra.runner import run_shadow
from app.services import clientes_alta
from tests.api.endpoints.test_clientes_alta import FakeGbp, catalogos  # noqa: F401 - fixture
from tests.services.tn_pedidos_sombra.conftest import NOW, seed_catalog, seed_order

TN_ID = 2_153_740_301
CANAL_SM_ID = 22
NUEVO = 427_901
RAW = {
    "billing_address": "Calle Inventada",
    "billing_number": "123",
    "billing_city": "Ciudad Inventada",
    "billing_zipcode": "1000",
    "billing_province": "Buenos Aires",
}


@pytest.fixture()
def pedido(db, catalogos):  # noqa: F811 - the imported fixture
    seed_catalog(db)
    order = seed_order(
        db,
        TN_ID,
        cliente_id=None,
        cliente_match_source="none",
        billing_document_type="dni",
        contact_identification="30.111.222",
        billing_name="Persona Inventada",
        contact_email="inventada@example.com",
        contact_phone="1155550000",
        tn_created_at=NOW - timedelta(minutes=10),
        raw=RAW,
    )
    run_shadow(db, now=NOW)
    db.flush()
    return order


@pytest.fixture()
def alta_gbp(monkeypatch) -> FakeGbp:
    fake = FakeGbp()
    monkeypatch.setattr(clientes_alta, "crear_cliente_gbp", fake)
    return fake


@pytest.fixture()
def habilitada(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GBP_ALTA_CLIENTES_HABILITADA", True)


def crear(db, order):
    return asyncio.run(crear_cliente_para_pedido(db, order, CANAL_SM_ID, NOW))


def test_a_new_dni_buyer_is_created_as_consumidor_final_with_the_channel_seller_and_linked(
    db,
    pedido,
    alta_gbp,
    habilitada,
) -> None:
    cust_id = crear(db, pedido)

    assert cust_id == NUEVO
    (alta,) = alta_gbp.altas
    assert (alta.nombre, alta.documento_tipo, alta.documento, alta.condicion_fiscal_id) == (
        "Persona Inventada",
        "DNI",
        "30111222",
        2,
    )
    assert (alta.direccion, alta.localidad, alta.codigo_postal, alta.provincia_id) == (
        "Calle Inventada 123",
        "Ciudad Inventada",
        "1000",
        54001,
    )
    db.expire_all()
    assert db.get(OdooCliente, NUEVO).origen == "alta"
    assert db.get(ClienteVendedor, NUEVO).sm_id == CANAL_SM_ID
    assert db.get(TBCustomer, (1, NUEVO)) is not None
    assert db.query(AltaClienteEnCurso).count() == 0
    order = db.get(TnOrder, TN_ID)
    assert (order.cliente_id, order.cliente_match_source) == (NUEVO, "alta_tn")
    # The shadow builds the order again with its customer on its next run.
    shadow = db.get(TnOrderGbp, TN_ID)
    assert shadow.tn_updated_at_seen < order.tn_updated_at
    run_shadow(db, now=NOW)
    assert db.get(TnOrderGbp, TN_ID).payload["cust_id"] == NUEVO


def test_an_existing_customer_with_that_document_is_linked_not_created(
    db,
    pedido,
    alta_gbp,
    habilitada,
) -> None:
    db.add(TBCustomer(comp_id=1, cust_id=600, cust_name="Ya Cargado", cust_taxnumber="30111222"))
    db.flush()

    assert crear(db, pedido) == 600

    assert alta_gbp.altas == []
    assert db.get(TnOrder, TN_ID).cliente_id == 600


def test_two_customers_with_that_document_is_left_for_a_person(db, pedido, alta_gbp, habilitada) -> None:
    db.add_all(
        [
            TBCustomer(comp_id=1, cust_id=600, cust_name="Uno", cust_taxnumber="30111222"),
            TBCustomer(comp_id=1, cust_id=601, cust_name="Dos", cust_taxnumber="30111222"),
        ]
    )
    db.flush()

    with pytest.raises(ClienteTnError) as error:
        crear(db, pedido)

    assert error.value.codigo == "customer_ambiguous"
    assert alta_gbp.altas == [] and db.get(TnOrder, TN_ID).cliente_id is None


def test_with_the_gbp_customer_create_off_nothing_is_created_and_no_claim_is_left(db, pedido, alta_gbp) -> None:
    with pytest.raises(ClienteTnError) as error:
        crear(db, pedido)

    assert error.value.codigo == "customer_alta_disabled"
    assert alta_gbp.altas == []
    assert db.query(AltaClienteEnCurso).count() == 0


def test_a_buyer_without_a_name_is_invalid(db, pedido, alta_gbp, habilitada) -> None:
    pedido.billing_name, pedido.contact_name = None, None
    db.flush()

    with pytest.raises(ClienteTnError) as error:
        crear(db, pedido)

    assert error.value.codigo == "customer_invalid"
    assert alta_gbp.altas == []


def test_a_gbp_refusal_releases_the_claim(db, pedido, alta_gbp, habilitada) -> None:
    alta_gbp.resultado = GbpAltaRechazada("no", codigo=-4)

    with pytest.raises(ClienteTnError) as error:
        crear(db, pedido)

    assert error.value.codigo == "gbp_rechazo"
    assert db.query(AltaClienteEnCurso).count() == 0
    assert db.get(TnOrder, TN_ID).cliente_id is None
