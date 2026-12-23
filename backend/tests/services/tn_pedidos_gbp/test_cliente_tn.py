"""P2 (tn-pedidos-gbp S5): a TN buyer with a DNI and no customer is created through the existing alta
(`clientes_alta`: claim, duplicate search, GBP create, Pricing row, seller), as Consumidor Final, with the TN channel's
seller; then the TN order is linked to it and the shadow rebuilds it. GBP is a fake; every value is invented."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.models.cliente_contacto import ClienteVendedor
from app.models.odoo_cliente import AltaClienteEnCurso, OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import TnOrderGbp
from app.services.afip_service import AfipServiceError
from app.services.gbp.clientes import GbpAltaRechazada
from app.services.tn_pedidos_gbp.cliente_tn import ClienteTnError, crear_cliente_para_pedido
from app.services.tn_pedidos_sombra.runner import run_shadow
from app.services import clientes_alta
from app.services import clientes_condicion_iva as condicion_iva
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


def test_buyer_data_longer_than_pricing_can_save_is_trimmed_before_gbp(db, pedido, alta_gbp, habilitada) -> None:
    pedido.contact_phone = "1" * 150
    pedido.raw = {
        **RAW,
        "billing_address": "C" * 600,
        "billing_city": "L" * 300,
        "billing_zipcode": "CP 1000, timbre 2, portón",
    }
    db.flush()

    assert crear(db, pedido) == NUEVO

    (alta,) = alta_gbp.altas
    fila = db.get(OdooCliente, NUEVO)
    for campo, largo in (("telefono", 100), ("direccion", 500), ("localidad", 255), ("codigo_postal", 20)):
        assert len(getattr(alta, campo)) <= largo, campo
        assert getattr(fila, campo) == getattr(alta, campo), campo
    assert alta.codigo_postal == "CP 1000, timbre 2, p"


@pytest.mark.parametrize("error", [SQLAlchemyError("Persona Inventada"), ValueError("Persona Inventada")])
def test_a_customer_created_in_gbp_but_not_saved_keeps_its_claim_for_the_worker(
    db, pedido, alta_gbp, habilitada, monkeypatch, caplog, error
) -> None:
    def falla(*args, **kwargs):
        raise error

    monkeypatch.setattr(clientes_alta, "agregar_cliente", falla)

    with pytest.raises(ClienteTnError) as fallo:
        crear(db, pedido)

    assert fallo.value.codigo == "registro_local_fallido"
    reclamo = db.get(AltaClienteEnCurso, "30111222")
    assert (reclamo.estado, reclamo.proximo_intento_el is not None) == ("incierto", True)
    # The number GBP gave stays in the claim, so an empty GBP read never releases the document (review #2834 A1).
    assert reclamo.datos["gbp_cust_id"] == NUEVO
    assert str(NUEVO) in caplog.text and "Persona Inventada" not in caplog.text
    # Asked again before the worker saves it: never created twice.
    with pytest.raises(ClienteTnError) as otra:
        crear(db, db.get(TnOrder, TN_ID))
    assert otra.value.codigo == "customer_claimed"
    assert len(alta_gbp.altas) == 1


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


# --- CUIT buyers (owner 22/12: "que cree los clientes con CUIT también para qué hicimos el módulo de afip?") ---------
# ARCA is a fake with the shapes `AfipService.get_persona` maps (tests/services/test_proveedores_consultar_afip.py);
# names, CUIT and address are invented. The CUIT has a valid check digit.

CUIT = "30712345671"
DOMICILIO = [
    {
        "tipoDomicilio": "FISCAL",
        "direccion": "AV INVENTADA 500",
        "localidad": "LOCALIDAD INVENTADA",
        "codPostal": "1900",
        "descripcionProvincia": "BUENOS AIRES",
    }
]
SOLO_GENERALES = {
    "estadoClave": "ACTIVO",
    "razonSocial": "EMPRESA INVENTADA SA",
    "tipoPersona": "JURIDICA",
    "impuesto": [],
    "domicilio": DOMICILIO,
    "constancia": {"regimenGeneral": False, "monotributo": False, "errores": []},
}
RI = {
    **SOLO_GENERALES,
    "impuesto": [{"idImpuesto": 30, "estado": "ACTIVO", "estadoImpuesto": "AC"}],
    "constancia": {"regimenGeneral": True, "monotributo": False, "errores": []},
}


class FakeArca:
    def __init__(self, respuesta) -> None:
        self.respuesta = respuesta
        self.consultas: list[str] = []

    async def get_persona(self, cuit: str):
        self.consultas.append(cuit)
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return dict(self.respuesta), "ws_sr_constancia_inscripcion"


@pytest.fixture()
def pedido_cuit(db, catalogos):  # noqa: F811 - the imported fixture
    seed_catalog(db)
    order = seed_order(
        db,
        TN_ID,
        cliente_id=None,
        cliente_match_source="none",
        billing_document_type="cuit",
        contact_identification="30-71234567-1",
        billing_name="Nombre En Tienda Nube",
        contact_email="empresa@example.com",
        tn_created_at=NOW - timedelta(minutes=10),
        raw=RAW,
    )
    run_shadow(db, now=NOW)
    db.flush()
    return order


def arca(monkeypatch, respuesta) -> FakeArca:
    fake = FakeArca(respuesta)
    monkeypatch.setattr(condicion_iva, "AfipService", lambda: fake)
    return fake


def test_a_cuit_buyer_is_created_with_arcas_name_address_and_iva_condition(
    db, pedido_cuit, alta_gbp, habilitada, monkeypatch, caplog
) -> None:
    consultado = arca(monkeypatch, RI)
    caplog.set_level(logging.DEBUG)

    assert crear(db, pedido_cuit) == NUEVO

    assert consultado.consultas == [CUIT]
    (alta,) = alta_gbp.altas
    assert (alta.nombre, alta.documento_tipo, alta.documento, alta.condicion_fiscal_id) == (
        "EMPRESA INVENTADA SA",
        "CUIT",
        CUIT,
        1,  # IVA Responsable Inscripto
    )
    assert (alta.direccion, alta.localidad, alta.codigo_postal, alta.provincia_id) == (
        "AV INVENTADA 500",
        "LOCALIDAD INVENTADA",
        "1900",
        54001,
    )
    db.expire_all()
    assert db.get(ClienteVendedor, NUEVO).sm_id == CANAL_SM_ID
    assert db.get(TnOrder, TN_ID).cliente_id == NUEVO
    assert all(CUIT not in r.getMessage() for r in caplog.records)


def test_an_active_cuit_with_no_taxes_is_consumidor_final(db, pedido_cuit, alta_gbp, habilitada, monkeypatch) -> None:
    arca(monkeypatch, SOLO_GENERALES)

    crear(db, pedido_cuit)

    assert alta_gbp.altas[0].condicion_fiscal_id == 2


@pytest.mark.parametrize(
    ("respuesta", "codigo"),
    [
        (AfipServiceError("No se encontró persona en AFIP"), "sin_persona_arca"),
        (AfipServiceError("Error consultando AFIP", detail="timeout"), "error_arca"),
        ({**RI, "constanciaError": "caída"}, "error_arca"),
        ({**RI, "estadoClave": "INACTIVO"}, "sin_dato_arca"),
    ],
)
def test_when_arca_cannot_tell_the_buyer_is_left_for_a_person(
    db, pedido_cuit, alta_gbp, habilitada, monkeypatch, respuesta, codigo
) -> None:
    arca(monkeypatch, respuesta)

    with pytest.raises(ClienteTnError) as error:
        crear(db, pedido_cuit)

    assert error.value.codigo == codigo
    assert alta_gbp.altas == []
    assert db.query(AltaClienteEnCurso).count() == 0
    assert db.get(TnOrder, TN_ID).cliente_id is None


def test_an_arca_error_that_repeats_the_cuit_never_reaches_the_logs(
    db, pedido_cuit, alta_gbp, habilitada, monkeypatch, caplog
) -> None:
    arca(monkeypatch, AfipServiceError(f"Falló la consulta de {CUIT}", detail=f"CUIT {CUIT} no autorizado"))
    caplog.set_level(logging.DEBUG)

    with pytest.raises(ClienteTnError) as error:
        crear(db, pedido_cuit)

    assert error.value.codigo == "error_arca"
    assert CUIT not in str(error.value)
    assert any("ARCA did not answer" in r.getMessage() for r in caplog.records)
    assert all(CUIT not in r.getMessage() for r in caplog.records)


def test_without_afip_configured_the_buyer_is_retried_like_an_outage(
    db, pedido_cuit, alta_gbp, habilitada, monkeypatch
) -> None:
    monkeypatch.setattr("app.core.config.settings.AFIP_CUIT", None)

    with pytest.raises(ClienteTnError) as error:
        crear(db, pedido_cuit)

    assert error.value.codigo == "error_arca"
    assert alta_gbp.altas == []


def test_an_existing_customer_with_that_cuit_is_linked_without_asking_arca(
    db, pedido_cuit, alta_gbp, habilitada, monkeypatch
) -> None:
    consultado = arca(monkeypatch, RI)
    db.add(TBCustomer(comp_id=1, cust_id=600, cust_name="Ya Cargada", cust_taxnumber=CUIT))
    db.flush()

    assert crear(db, pedido_cuit) == 600

    assert consultado.consultas == [] and alta_gbp.altas == []


def test_a_cuit_with_a_wrong_check_digit_is_invalid(db, pedido_cuit, alta_gbp, habilitada, monkeypatch) -> None:
    consultado = arca(monkeypatch, RI)
    pedido_cuit.contact_identification = "30712345672"
    db.flush()

    with pytest.raises(ClienteTnError) as error:
        crear(db, pedido_cuit)

    assert error.value.codigo == "customer_invalid"
    assert consultado.consultas == []
