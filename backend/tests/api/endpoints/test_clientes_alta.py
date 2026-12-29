"""Creating a customer from Pricing (cargador-clientes PR3, S1-S3, S7, S9a, S10): `/api/clientes/alta/opciones`,
`/api/clientes/alta/buscar` and `POST /api/clientes/alta`, all behind `clientes.crear`.

GBP first (it gives the number), then the Odoo partner with the same number. GBP and Odoo are faked; no real call is
made. Every customer here is invented.

The seller (owner 17/12): the create logs into GBP as the general WS user, whose cliente base gives every new
customer the seller "Pricing"; the customer's REAL seller is kept in Pricing (`cliente_vendedor`), for the order to
use later. A creator with a seller of their own and without `clientes.asignar_vendedor` always gets theirs; anyone
else picks an enabled person."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Iterator, Optional

import httpx
import pytest

from app.core.config import settings
from app.core.secretos import SecretosNoConfigurados
from app.models.odoo_cliente import (
    ALTA_EN_CURSO,
    ALTA_INCIERTA,
    ODOO_CREADO,
    ODOO_PENDIENTE,
    AltaClienteEnCurso,
    OdooCliente,
)
from app.models.cliente_contacto import ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_state import TBState
from app.services import afip_service, cliente_contacto, clientes_alta
from app.services.erp_worker_client import ERPWorkerClient
from app.services.gbp.clientes import GbpAltaIncierta, GbpAltaRechazada
from app.services.odoo import clientes as partner
from app.services.odoo import own_key
from app.services.odoo.credenciales import SinCredencialOdoo, SinPermisoOdoo
from app.services.odoo.rpc import Identidad
from tests.services.odoo.test_odoo_clientes_partner import FakeOdoo, instalar

URL = "/api/clientes/alta"
PERMISO = "clientes.crear"
PERMISO_VENDEDOR = "clientes.asignar_vendedor"
NUEVO = 427_901
# Sellers: 7, 12 and 9 are enabled people, 8 is disabled. 99 plays GBP's "Pricing" seller of the webhook's base.
VENDEDORA, OTRO, DESHABILITADO, TERCERO, PRICING_GBP = 7, 12, 8, 9, 99


@pytest.fixture()
def con_permiso(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, PERMISO)


@pytest.fixture()
def catalogos(db) -> None:
    db.add_all(
        [
            TBFiscalClass(fc_id=1, fc_desc="IVA Responsable Inscripto"),
            TBFiscalClass(fc_id=2, fc_desc="Consumidor Final"),
            TBFiscalClass(fc_id=3, fc_desc="Monotributo"),
            TBFiscalClass(fc_id=4, fc_desc="Exento"),
            TBState(country_id=54, state_id=54002, state_desc="Catamarca"),
            TBState(country_id=54, state_id=54001, state_desc="Buenos Aires"),
            # Another country's state is never a choice.
            TBState(country_id=55, state_id=55001, state_desc="Acre"),
        ]
    )
    db.flush()


@pytest.fixture(autouse=True)
def vendedores(db) -> None:
    db.add_all(
        [
            TBSalesman(comp_id=1, sm_id=VENDEDORA, sm_name="Vendedora Inventada"),
            TBSalesman(comp_id=1, sm_id=DESHABILITADO, sm_name="Vendedor Baja", sm_disabled=True),
            TBSalesman(comp_id=1, sm_id=TERCERO, sm_name="Vendedor Tercero"),
            TBSalesman(comp_id=1, sm_id=OTRO, sm_name="Ana Otra"),
        ]
    )
    db.flush()


@pytest.fixture()
def habilitada(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GBP_ALTA_CLIENTES_HABILITADA", True)


class FakeGbp:
    def __init__(self) -> None:
        self.altas: list[Any] = []
        self.resultado: int | Exception = NUEVO
        # Runs inside the GBP call, to look at the session while GBP is awaited (S12).
        self.al_llamar: Optional[Callable[[], None]] = None

    # Only the customer: the create logs in as the general WS user, never a seller's (owner 17/12).
    async def __call__(self, alta) -> int:
        self.altas.append(alta)
        if self.al_llamar is not None:
            self.al_llamar()
        if isinstance(self.resultado, Exception):
            raise self.resultado
        return self.resultado


@pytest.fixture()
def gbp(monkeypatch) -> FakeGbp:
    fake = FakeGbp()
    monkeypatch.setattr(clientes_alta, "crear_cliente_gbp", fake)
    return fake


class FakeErp:
    """The gbp-parser `scriptCustomer` read the hybrid customer sync uses."""

    def __init__(self) -> None:
        self.llamadas: list[tuple[str, dict]] = []
        self.filas: list[dict] | Exception = []

    # Set on the class, a callable instance is not bound: it gets the call's arguments without the client itself.
    async def __call__(self, script_label: str, params: dict | None = None) -> list[dict]:
        self.llamadas.append((script_label, dict(params or {})))
        if isinstance(self.filas, Exception):
            raise self.filas
        return self.filas


@pytest.fixture()
def erp(monkeypatch) -> FakeErp:
    fake = FakeErp()
    monkeypatch.setattr(ERPWorkerClient, "_fetch", fake)
    return fake


@pytest.fixture()
def odoo(monkeypatch) -> FakeOdoo:
    return instalar(monkeypatch, FakeOdoo(nuevo_id=800))


def _cuerpo(**cambios) -> dict:
    datos = {
        "documento_tipo": "DNI",
        "documento": "12.345.678",
        "nombre": "  Cliente Inventado  ",
        "condicion_fiscal_id": 2,
        "para_envio": False,
        "direccion": None,
        "localidad": None,
        "codigo_postal": None,
        "provincia_id": None,
        "telefono": "11 0000-0000",
        "email": "cliente@example.com",
        "sm_id": VENDEDORA,
    }
    datos.update(cambios)
    return datos


def _envio(**cambios) -> dict:
    return _cuerpo(
        para_envio=True,
        direccion="Calle Falsa 123",
        localidad="Ciudad Inventada",
        codigo_postal="1000",
        provincia_id=54001,
        **cambios,
    )


def _nada_escrito(db) -> None:
    """No customer, no mirror, and no claim left on the document."""
    assert db.query(OdooCliente).count() == 0
    assert db.query(TBCustomer).filter(TBCustomer.cust_id == NUEVO).first() is None
    assert db.query(AltaClienteEnCurso).count() == 0


def _reclamo(db, estado: str = ALTA_EN_CURSO, hace: timedelta = timedelta(0)) -> AltaClienteEnCurso:
    """A claim of the document of `_cuerpo()`, as another request (or a crashed one) left it."""
    momento = datetime.now(UTC) - hace
    fila = AltaClienteEnCurso(documento="12345678", estado=estado, datos={}, creado_el=momento, actualizado_el=momento)
    db.add(fila)
    db.commit()
    return fila


def _utc(valor: datetime) -> datetime:
    return valor if valor.tzinfo else valor.replace(tzinfo=UTC)


# --- permission and routing --------------------------------------------------------------------------------------


class TestPermiso:
    @pytest.mark.parametrize(
        "metodo,ruta",
        [
            ("get", f"{URL}/opciones"),
            ("get", f"{URL}/buscar?documento=123"),
            ("get", f"{URL}/padron?documento=12345678"),
            ("post", URL),
            ("post", f"{URL}/odoo-key"),
            ("post", f"{URL}/pendiente/revisar"),
            ("post", f"{URL}/pendiente/resolver"),
        ],
    )
    def test_every_route_needs_clientes_crear(self, client, auth_headers, metodo, ruta, gbp) -> None:
        kwargs = {"json": _cuerpo()} if metodo == "post" else {}

        r = getattr(client, metodo)(ruta, headers=auth_headers, **kwargs)

        assert r.status_code == 403, r.text
        assert gbp.altas == []

    def test_existing_customer_card_route_still_answers(
        self, client, db, auth_headers, rol_ventas, grant_permiso
    ) -> None:
        grant_permiso(rol_ventas, "clientes.ver")  # the card asks the Clientes screen's permission
        db.add(TBCustomer(comp_id=1, cust_id=555, cust_name="CLIENTE EXISTENTE"))
        db.flush()

        r = client.get("/api/clientes/555", headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json()["cust_id"] == 555

    def test_alta_paths_are_not_taken_by_the_customer_card_route(self, client, auth_headers, con_permiso, catalogos):
        r = client.get(f"{URL}/opciones", headers=auth_headers)

        assert r.status_code == 200, r.text
        assert "tipos_documento" in r.json()


# --- opciones ----------------------------------------------------------------------------------------------------


class TestOpciones:
    def test_lists_documents_fiscal_classes_provinces_and_the_flag(
        self, client, auth_headers, con_permiso, catalogos, monkeypatch
    ) -> None:
        monkeypatch.setattr(settings, "GBP_ALTA_CLIENTES_HABILITADA", False)

        r = client.get(f"{URL}/opciones", headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json() == {
            "tipos_documento": ["DNI", "CUIT", "CUIL"],
            "condiciones_fiscales": [
                {"fc_id": 1, "fc_desc": "IVA Responsable Inscripto"},
                {"fc_id": 2, "fc_desc": "Consumidor Final"},
                {"fc_id": 3, "fc_desc": "Monotributo"},
                {"fc_id": 4, "fc_desc": "Exento"},
            ],
            "provincias": [
                {"state_id": 54001, "state_desc": "Buenos Aires"},
                {"state_id": 54002, "state_desc": "Catamarca"},
            ],
            "condicion_fiscal_dni": 2,
            "habilitada": False,
            "access_problem": None,
            "largos": {"nombre": 100, "direccion": 500, "localidad": 255, "codigo_postal": 20, "telefono": 100},
            # Every enabled person, by name; this creator has no seller and picks one.
            "vendedores": [
                {"sm_id": OTRO, "nombre": "Ana Otra"},
                {"sm_id": TERCERO, "nombre": "Vendedor Tercero"},
                {"sm_id": VENDEDORA, "nombre": "Vendedora Inventada"},
            ],
            "vendedor": None,
            "vendedor_editable": True,
        }

    def test_habilitada_follows_the_setting(self, client, auth_headers, con_permiso, catalogos, habilitada) -> None:
        assert client.get(f"{URL}/opciones", headers=auth_headers).json()["habilitada"] is True


# --- buscar ------------------------------------------------------------------------------------------------------


class TestBuscar:
    def test_normalizes_and_finds_in_both_tables_deduplicated(self, client, db, auth_headers, con_permiso) -> None:
        db.add_all(
            [
                TBCustomer(comp_id=1, cust_id=10, cust_name="CLIENTE GBP", cust_taxnumber="20-12345678-9"),
                TBCustomer(comp_id=1, cust_id=11, cust_name="CLIENTE DUPLICADO GBP", cust_taxnumber="20 12345678 9"),
                # Another company: not ours.
                TBCustomer(comp_id=2, cust_id=12, cust_name="OTRA EMPRESA", cust_taxnumber="20123456789"),
                # Same digits inside a longer document: not an exact match.
                TBCustomer(comp_id=1, cust_id=13, cust_name="OTRO", cust_taxnumber="20-12345678-90"),
                OdooCliente.desde_gbp(
                    10, origen="backfill", nombre="Cliente Pricing", documento_tipo="CUIT", documento="20123456789"
                ),
                OdooCliente.desde_gbp(
                    20, origen="alta", nombre="Solo En Pricing", documento_tipo="CUIT", documento="20123456789"
                ),
            ]
        )
        db.flush()

        r = client.get(f"{URL}/buscar", params={"documento": "20-12345678-9"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json() == {
            "documento": "20123456789",
            "alta_pendiente": False,
            "existentes": [
                {"cust_id": 10, "nombre": "Cliente Pricing", "documento": "20123456789"},
                {"cust_id": 11, "nombre": "CLIENTE DUPLICADO GBP", "documento": "20123456789"},
                {"cust_id": 20, "nombre": "Solo En Pricing", "documento": "20123456789"},
            ],
        }

    def test_no_match_answers_an_empty_list(self, client, auth_headers, con_permiso) -> None:
        r = client.get(f"{URL}/buscar", params={"documento": "99.999.999"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json() == {"documento": "99999999", "existentes": [], "alta_pendiente": False}

    def test_at_most_20(self, client, db, auth_headers, con_permiso) -> None:
        db.add_all(
            [TBCustomer(comp_id=1, cust_id=100 + i, cust_name=f"C{i}", cust_taxnumber="30111111") for i in range(25)]
        )
        db.flush()

        r = client.get(f"{URL}/buscar", params={"documento": "30111111"}, headers=auth_headers)

        assert [e["cust_id"] for e in r.json()["existentes"]] == list(range(100, 120))

    def test_400_without_digits(self, client, auth_headers, con_permiso) -> None:
        r = client.get(f"{URL}/buscar", params={"documento": "sin números"}, headers=auth_headers)

        assert r.status_code == 400, r.text
        assert r.json() == {"codigo": "documento_invalido", "detail": "El documento tiene que tener números."}


# --- validation --------------------------------------------------------------------------------------------------


class TestValidacion:
    @pytest.mark.parametrize(
        "cambios,mensaje",
        [
            ({"nombre": "   "}, "El nombre es obligatorio."),
            ({"nombre": None}, "El nombre es obligatorio."),
            ({"nombre": "x" * 101}, "El nombre puede tener hasta 100 caracteres."),
            ({"documento_tipo": "PAS"}, "El tipo de documento tiene que ser DNI, CUIT o CUIL."),
            ({"documento": "sin números"}, "El documento tiene que tener números."),
            ({"documento": "123456"}, "El DNI tiene que tener 7 u 8 dígitos."),
            ({"documento": "123456789"}, "El DNI tiene que tener 7 u 8 dígitos."),
            ({"documento_tipo": "CUIT", "documento": "20-1234567-9"}, "El CUIT tiene que tener 11 dígitos."),
            ({"documento_tipo": "CUIL", "documento": "201234567890"}, "El CUIL tiene que tener 11 dígitos."),
            ({"email": "no-es-un-mail"}, "El email no es válido."),
            # Longer than Pricing's columns: GBP would create it and the local save would fail (review #2829 R5-2).
            ({"codigo_postal": "1" * 21}, "El código postal puede tener hasta 20 caracteres."),
            ({"telefono": "1" * 101}, "El teléfono puede tener hasta 100 caracteres."),
            ({"direccion": "x" * 501}, "La dirección puede tener hasta 500 caracteres."),
            ({"localidad": "x" * 256}, "La localidad puede tener hasta 255 caracteres."),
            ({"condicion_fiscal_id": None}, "La condición fiscal es obligatoria."),
            ({"condicion_fiscal_id": 99}, "La condición fiscal no existe."),
            ({"provincia_id": 55001}, "La provincia no existe."),
        ],
    )
    def test_rejects_with_400_and_calls_nobody(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, cambios, mensaje
    ) -> None:
        r = client.post(URL, json=_cuerpo(**cambios), headers=auth_headers)

        assert r.status_code == 400, r.text
        assert r.json() == {"codigo": "datos_invalidos", "detail": mensaje}
        assert gbp.altas == [] and odoo.llamadas == []
        _nada_escrito(db)

    def test_the_longest_values_that_fit_are_created_as_typed(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo
    ) -> None:
        largos = {"codigo_postal": "1" * 20, "telefono": "1" * 100, "direccion": "x" * 500, "localidad": "y" * 255}

        # The spaces around a value are not part of it.
        r = client.post(URL, json=_cuerpo(**{k: f" {v} " for k, v in largos.items()}), headers=auth_headers)

        assert r.status_code == 201, r.text
        fila = db.get(OdooCliente, NUEVO)
        assert {campo: getattr(fila, campo) for campo in largos} == largos
        assert {campo: getattr(gbp.altas[0], campo) for campo in largos} == largos

    @pytest.mark.parametrize("falta", ["direccion", "localidad", "codigo_postal", "provincia_id"])
    def test_shipping_needs_street_city_zip_and_province(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, falta
    ) -> None:
        cuerpo = _envio()
        cuerpo[falta] = None if falta == "provincia_id" else "  "

        r = client.post(URL, json=cuerpo, headers=auth_headers)

        assert r.status_code == 400, r.text
        assert r.json() == {
            "codigo": "datos_invalidos",
            "detail": "Para envío, calle, localidad, CP y provincia son obligatorios",
        }
        assert gbp.altas == []
        _nada_escrito(db)

    @pytest.mark.parametrize(
        "cambios",
        [{"documento": "1234567"}, {"documento_tipo": "CUIT", "documento": "20-12345678-9"}, {"email": None}],
    )
    def test_address_phone_and_email_are_optional_when_not_shipping(
        self, client, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, cambios
    ) -> None:
        r = client.post(URL, json=_cuerpo(telefono=None, **cambios), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert len(gbp.altas) == 1


# --- duplicates, flag and GBP outcomes ---------------------------------------------------------------------------


class TestAntesDeGbp:
    def test_409_when_the_document_is_in_odoo_clientes_and_gbp_is_not_called(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo
    ) -> None:
        db.add(
            OdooCliente.desde_gbp(30, origen="alta", nombre="Ya Cargado", documento_tipo="DNI", documento="12345678")
        )
        db.flush()

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 409, r.text
        assert r.json() == {
            "codigo": "documento_existente",
            "detail": "Ya existe un cliente con ese documento",
            "existentes": [{"cust_id": 30, "nombre": "Ya Cargado", "documento": "12345678"}],
        }
        assert gbp.altas == [] and odoo.llamadas == []
        assert db.query(OdooCliente).count() == 1
        assert db.query(AltaClienteEnCurso).count() == 0

    def test_409_when_the_document_is_in_tb_customer_and_gbp_is_not_called(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo
    ) -> None:
        db.add(TBCustomer(comp_id=1, cust_id=31, cust_name="EN GBP", cust_taxnumber="12.345.678"))
        db.flush()

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 409, r.text
        assert r.json()["codigo"] == "documento_existente"
        assert r.json()["existentes"] == [{"cust_id": 31, "nombre": "EN GBP", "documento": "12345678"}]
        assert gbp.altas == [] and odoo.llamadas == []
        assert db.query(OdooCliente).count() == 0
        assert db.query(AltaClienteEnCurso).count() == 0

    def test_503_when_the_gbp_write_is_off_and_gbp_is_not_called(
        self, client, db, auth_headers, con_permiso, catalogos, gbp, odoo, monkeypatch
    ) -> None:
        monkeypatch.setattr(settings, "GBP_ALTA_CLIENTES_HABILITADA", False)

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 503, r.text
        assert r.json()["codigo"] == "alta_deshabilitada"
        assert r.json()["detail"]
        assert gbp.altas == [] and odoo.llamadas == []
        _nada_escrito(db)

    def test_502_when_gbp_refuses_and_nothing_is_written(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        gbp.resultado = GbpAltaRechazada("GBP no creó el cliente (código -4).", codigo=-4)

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 502, r.text
        assert r.json()["codigo"] == "gbp_rechazo"
        assert r.json()["detail"]
        assert len(gbp.altas) == 1
        assert odoo.llamadas == [] and erp.llamadas == []
        _nada_escrito(db)


class TestIncierta:
    def test_a_normal_create_never_depends_on_the_customers_read(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        """Review #2829 R4-1 only touches the unknown-outcome check: a clear GBP answer creates the customer as ever,
        even while GBP's customers cannot be read."""
        erp.filas = [{"error": "No se encontró el tag result"}]

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert (r.json()["cust_id"], r.json()["odoo_estado"]) == (NUEVO, ODOO_CREADO)
        assert len(gbp.altas) == 1 and erp.llamadas == []
        assert db.get(OdooCliente, NUEVO).nombre == "Cliente Inventado"
        assert db.query(AltaClienteEnCurso).count() == 0

    def test_reconcile_finds_the_customer_by_document_and_goes_on_with_its_id(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        gbp.resultado = GbpAltaIncierta("timeout")
        erp.filas = [
            {
                "comp_id": 1,
                "cust_id": NUEVO,
                "cust_taxNumber": "12345678",
                "cust_name": "CLIENTE INVENTADO",
                # GBP gives it the webhook base's "Pricing" seller, not the real one.
                "sm_id": PRICING_GBP,
            },
            {"comp_id": 1, "cust_id": 5, "cust_taxNumber": "20-99999999-9", "cust_name": "OTRO", "sm_id": 3},
        ]

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert r.json() == {
            "cust_id": NUEVO,
            "nombre": "Cliente Inventado",
            "documento": "12345678",
            "odoo_estado": ODOO_CREADO,
            "chat_vinculado": None,
        }
        assert len(gbp.altas) == 1
        assert len(erp.llamadas) == 1
        script, params = erp.llamadas[0]
        assert script == "scriptCustomer" and set(params) == {"lastUpdate"}
        desde = datetime.strptime(params["lastUpdate"], "%Y-%m-%d %H:%M:%S")
        assert 24 * 3600 - 60 <= (datetime.now() - desde).total_seconds() <= 24 * 3600 + 60  # a full day of margin
        assert db.get(OdooCliente, NUEVO).odoo_partner_id == 800
        assert db.query(AltaClienteEnCurso).count() == 0

    @pytest.mark.parametrize(
        "filas",
        [
            [],
            [{"Column1": "sin datos"}],
            [
                {"comp_id": 1, "cust_id": NUEVO, "cust_taxNumber": "12345678"},
                {"comp_id": 1, "cust_id": NUEVO + 1, "cust_taxNumber": "12.345.678"},
            ],
            # The one match is a number Pricing already holds: another customer, never this one.
            [{"comp_id": 1, "cust_id": 30, "cust_taxNumber": "12345678", "sm_id": VENDEDORA}],
            RuntimeError("gbp-parser caído"),
            # Never half a read: a match next to an error row is not a confirmation.
            [{"cust_id": NUEVO, "cust_taxNumber": "12345678"}, {"error": "No se encontró el tag result"}],
        ],
        ids=["none", "no-changes", "several", "held", "failure", "error-row"],
    )
    def test_503_and_the_document_stays_claimed_as_incierto_when_the_check_is_not_exactly_one_new(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, filas, active_user
    ) -> None:
        """S11: an unconfirmed outcome is persisted, never forgotten: the worker confirms it with a live GBP read."""
        db.add(OdooCliente.desde_gbp(30, origen="backfill", nombre="Otro", documento_tipo="DNI", documento="1"))
        db.commit()
        gbp.resultado = GbpAltaIncierta("timeout")
        erp.filas = filas
        antes = datetime.now(UTC)

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 503, r.text
        assert r.json() == {
            "codigo": "gbp_incierto",
            "detail": "No se pudo confirmar el alta en GBP. Se va a verificar automáticamente: no la repitas. "
            "Buscá el documento en unos minutos.",
        }
        assert len(erp.llamadas) == 1
        assert odoo.llamadas == []
        assert db.query(OdooCliente).count() == 1  # only the pre-existing one
        assert db.query(TBCustomer).filter(TBCustomer.cust_id == NUEVO).first() is None
        reclamo = db.query(AltaClienteEnCurso).one()
        assert (reclamo.documento, reclamo.estado, reclamo.creado_por_usuario_id) == (
            "12345678",
            ALTA_INCIERTA,
            active_user.id,
        )
        assert reclamo.ultimo_error == "GbpAltaIncierta"
        assert _utc(reclamo.proximo_intento_el) > antes
        assert reclamo.datos["nombre"] == "Cliente Inventado"
        assert (reclamo.datos["documento_tipo"], reclamo.datos["documento"]) == ("DNI", "12345678")
        assert (reclamo.datos["condicion_fiscal_id"], reclamo.datos["condicion_fiscal"]) == (2, "Consumidor Final")
        assert (reclamo.datos["email"], reclamo.datos["telefono"]) == ("cliente@example.com", "11 0000-0000")

    def test_a_retry_after_an_unconfirmed_outcome_is_refused_without_calling_gbp(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        """S11, the verifier's scenario: the local copy does not show the customer yet, so only the claim stops a
        second GBP customer."""
        gbp.resultado = GbpAltaIncierta("timeout")
        assert client.post(URL, json=_cuerpo(), headers=auth_headers).status_code == 503
        gbp.resultado = NUEVO

        r = client.post(URL, json=_cuerpo(nombre="Otro Intento"), headers=auth_headers)

        assert r.status_code == 409, r.text
        assert r.json() == {
            "codigo": "alta_por_confirmar",
            "detail": "Se está confirmando en GBP un alta anterior de este documento. Probá de nuevo en unos minutos.",
        }
        assert len(gbp.altas) == 1 and len(erp.llamadas) == 1
        assert odoo.llamadas == []
        assert db.query(OdooCliente).count() == 0
        assert db.query(AltaClienteEnCurso).one().estado == ALTA_INCIERTA


# --- the per-document claim (S11, S12) ---------------------------------------------------------------------------


class TestReclamo:
    def test_a_create_in_progress_answers_409_alta_en_curso_and_gbp_is_not_called(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        _reclamo(db, hace=timedelta(minutes=2))

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 409, r.text
        assert r.json() == {"codigo": "alta_en_curso", "detail": "Otro usuario está dando de alta este documento"}
        assert gbp.altas == [] and erp.llamadas == [] and odoo.llamadas == []
        assert db.query(AltaClienteEnCurso).one().estado == ALTA_EN_CURSO
        assert db.query(OdooCliente).count() == 0

    def test_a_stale_create_in_progress_becomes_incierto_and_answers_409_alta_por_confirmar(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        """A request that died mid-create may have created the customer in GBP: never assume it did not."""
        _reclamo(db, hace=timedelta(minutes=11))

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 409, r.text
        assert r.json()["codigo"] == "alta_por_confirmar"
        assert gbp.altas == [] and erp.llamadas == [] and odoo.llamadas == []
        db.expire_all()
        reclamo = db.query(AltaClienteEnCurso).one()
        assert reclamo.estado == ALTA_INCIERTA
        assert _utc(reclamo.proximo_intento_el) <= datetime.now(UTC)
        assert db.query(OdooCliente).count() == 0

    def test_an_incierto_claim_answers_409_alta_por_confirmar(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        _reclamo(db, estado=ALTA_INCIERTA)

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 409, r.text
        assert r.json()["codigo"] == "alta_por_confirmar"
        assert gbp.altas == [] and erp.llamadas == []

    def test_no_transaction_is_open_while_gbp_is_awaited(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo
    ) -> None:
        """S12: the document is held by its committed claim row, not by a lock pinning a pooled connection."""
        visto: dict[str, Any] = {}

        def mirar() -> None:
            visto["transaccion"] = db.in_transaction()
            visto["reclamo"] = db.query(AltaClienteEnCurso.estado).scalar()
            db.rollback()  # the look itself must not leave a transaction behind

        gbp.al_llamar = mirar

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert visto == {"transaccion": False, "reclamo": ALTA_EN_CURSO}
        assert db.query(AltaClienteEnCurso).count() == 0

    def test_the_claim_goes_in_the_same_commit_as_the_customer(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, monkeypatch
    ) -> None:
        """When the customer cannot be saved after GBP made it, the claim is not released either: it is left
        `incierto`, so the worker finds the customer in GBP and saves it."""
        from sqlalchemy.exc import OperationalError

        from app.core.database import release_connection

        def guardar_falla(sesion) -> None:
            if gbp.altas:
                raise OperationalError("COMMIT", {}, Exception("conexión perdida"))
            release_connection(sesion)

        monkeypatch.setattr(clientes_alta, "release_connection", guardar_falla)

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 500, r.text
        assert r.json()["codigo"] == "registro_local_fallido"
        assert odoo.llamadas == []
        assert db.query(OdooCliente).count() == 0
        assert db.query(TBCustomer).filter(TBCustomer.cust_id == NUEVO).first() is None
        assert db.query(AltaClienteEnCurso).one().estado == ALTA_INCIERTA


# --- the happy path and Odoo -------------------------------------------------------------------------------------


class TestAlta:
    def test_creates_in_gbp_then_odoo_with_the_same_number(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, active_user
    ) -> None:
        r = client.post(
            URL,
            json=_envio(documento_tipo="CUIT", documento="20-12345678-9", condicion_fiscal_id=3),
            headers=auth_headers,
        )

        assert r.status_code == 201, r.text
        assert r.json() == {
            "cust_id": NUEVO,
            "nombre": "Cliente Inventado",
            "documento": "20123456789",
            "odoo_estado": ODOO_CREADO,
            "chat_vinculado": None,
        }
        alta = gbp.altas[0]
        assert (alta.nombre, alta.documento_tipo, alta.documento, alta.condicion_fiscal_id) == (
            "Cliente Inventado",
            "CUIT",
            "20123456789",
            3,
        )
        assert (alta.direccion, alta.localidad, alta.codigo_postal, alta.provincia_id) == (
            "Calle Falsa 123",
            "Ciudad Inventada",
            "1000",
            54001,
        )
        assert (alta.email, alta.telefono) == ("cliente@example.com", "11 0000-0000")
        assert erp.llamadas == []

        fila = db.get(OdooCliente, NUEVO)
        assert fila.gbp_cust_id == NUEVO
        assert (fila.origen, fila.creado_por_usuario_id) == ("alta", active_user.id)
        assert (fila.nombre, fila.documento_tipo, fila.documento) == ("Cliente Inventado", "CUIT", "20123456789")
        assert (fila.provincia, fila.condicion_fiscal) == ("Buenos Aires", "Monotributo")
        assert (fila.odoo_estado, fila.odoo_partner_id, fila.odoo_ultimo_error) == (ODOO_CREADO, 800, None)

        espejo = db.query(TBCustomer).filter(TBCustomer.comp_id == 1, TBCustomer.cust_id == NUEVO).one()
        assert (espejo.cust_name, espejo.cust_taxnumber, espejo.tnt_id, espejo.fc_id) == (
            "Cliente Inventado",
            "20123456789",
            1,
            3,
        )
        assert (espejo.cust_address, espejo.cust_city, espejo.cust_zip, espejo.state_id, espejo.country_id) == (
            "Calle Falsa 123",
            "Ciudad Inventada",
            "1000",
            54001,
            54,
        )
        assert (espejo.cust_email, espejo.cust_cellphone) == ("cliente@example.com", "11 0000-0000")
        assert espejo.cust_cd is not None and espejo.cust_gbpcomunityid is None
        # GBP gives it "Pricing": the mirror waits for the sync; the real seller is Pricing's own.
        assert espejo.sm_id is None
        vendedor = db.get(ClienteVendedor, NUEVO)
        assert (vendedor.sm_id, vendedor.asignado_por) == (VENDEDORA, active_user.id)

        assert db.query(AltaClienteEnCurso).count() == 0

        assert odoo.metodos() == ["res.partner.search", "res.partner.create"]
        assert odoo.llamadas[0][3] == [[("pricing_cust_id", "=", NUEVO)]]
        valores = odoo.llamadas[1][3][0]
        assert valores["ref"] == str(NUEVO) and valores["pricing_cust_id"] == NUEVO
        assert valores["name"] == "Cliente Inventado"
        assert "vat" not in valores

    def test_the_new_customer_is_found_by_the_search_right_away(
        self, client, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo
    ) -> None:
        assert client.post(URL, json=_cuerpo(), headers=auth_headers).status_code == 201

        r = client.get(f"{URL}/buscar", params={"documento": "12345678"}, headers=auth_headers)

        assert r.json()["existentes"] == [{"cust_id": NUEVO, "nombre": "Cliente Inventado", "documento": "12345678"}]

    def test_odoo_failure_answers_201_pending_with_the_error_recorded(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, monkeypatch
    ) -> None:
        odoo = instalar(monkeypatch, FakeOdoo(fallar=("create",)))
        antes = datetime.now(UTC)

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert r.json()["odoo_estado"] == ODOO_PENDIENTE
        assert odoo.metodos() == ["res.partner.search", "res.partner.create"]
        fila = db.get(OdooCliente, NUEVO)
        assert (fila.odoo_estado, fila.odoo_partner_id, fila.odoo_intentos) == (ODOO_PENDIENTE, None, 1)
        assert fila.odoo_ultimo_error == "OdooNoResponde res.partner.create"
        proximo = fila.odoo_proximo_intento_el
        proximo = proximo if proximo.tzinfo else proximo.replace(tzinfo=UTC)
        assert proximo > antes
        assert db.query(TBCustomer).filter(TBCustomer.cust_id == NUEVO).count() == 1

    def test_with_own_keys_on_it_goes_with_the_one_of_who_creates_it(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, own_keys, monkeypatch
    ) -> None:
        own_keys(Identidad(31, "clave-de-prueba-no-real"))
        monkeypatch.setattr(partner, "get_background_db", lambda: nullcontext(db))

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert (r.status_code, r.json()["odoo_estado"]) == (201, ODOO_CREADO)
        assert [(quien.uid, metodo) for quien, _, metodo, *_ in odoo.llamadas] == [(31, "pricing_new_customer")]

    def test_unconfigured_odoo_answers_201_pending(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, monkeypatch
    ) -> None:
        instalar(monkeypatch, configurado=False)

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert r.json()["odoo_estado"] == ODOO_PENDIENTE
        fila = db.get(OdooCliente, NUEVO)
        assert fila.odoo_intentos == 1 and fila.odoo_ultimo_error == "SistemaNoConfigurado"

    def test_an_existing_odoo_partner_is_linked_not_created_again(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, monkeypatch
    ) -> None:
        odoo = instalar(monkeypatch, FakeOdoo(existentes=[777]))

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert r.json()["odoo_estado"] == ODOO_CREADO
        assert odoo.metodos() == ["res.partner.search"]
        assert db.get(OdooCliente, NUEVO).odoo_partner_id == 777

    def test_logs_carry_the_number_and_document_type_only(
        self, client, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, caplog
    ) -> None:
        caplog.set_level("DEBUG", logger="app.services.clientes_alta")

        assert client.post(URL, json=_cuerpo(), headers=auth_headers).status_code == 201

        texto = "\n".join(r.getMessage() for r in caplog.records if r.name == "app.services.clientes_alta")
        assert str(NUEVO) in texto and "DNI" in texto
        for dato in ("12345678", "Cliente Inventado", "cliente@example.com", "0000-0000"):
            assert dato not in texto


# --- the seller (gbp-ws-vendedores S1, S7) -------------------------------------------------------------------------


def _con_vendedor(db, usuario, sm_id: int) -> None:
    usuario.sm_id = sm_id
    db.commit()


def _sin_nada(db, gbp, erp) -> None:
    assert gbp.altas == [] and erp.llamadas == []
    assert db.query(AltaClienteEnCurso).count() == 0
    assert db.query(OdooCliente).count() == 0


class TestVendedor:
    def test_opciones_of_a_creator_with_a_seller_and_no_asignar_is_their_own_read_only(
        self, client, db, auth_headers, con_permiso, catalogos, active_user
    ) -> None:
        _con_vendedor(db, active_user, VENDEDORA)

        r = client.get(f"{URL}/opciones", headers=auth_headers)

        assert r.status_code == 200, r.text
        assert (r.json()["vendedor"], r.json()["vendedor_editable"]) == (
            {"sm_id": VENDEDORA, "nombre": "Vendedora Inventada"},
            False,
        )

    def test_opciones_with_asignar_defaults_to_their_own_and_lets_them_change_it(
        self, client, db, auth_headers, con_permiso, catalogos, active_user, rol_ventas, grant_permiso
    ) -> None:
        grant_permiso(rol_ventas, PERMISO_VENDEDOR)
        _con_vendedor(db, active_user, OTRO)

        cuerpo = client.get(f"{URL}/opciones", headers=auth_headers).json()

        assert (cuerpo["vendedor"], cuerpo["vendedor_editable"]) == ({"sm_id": OTRO, "nombre": "Ana Otra"}, True)

    def test_a_creator_with_a_seller_gets_theirs_without_sending_it(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, active_user
    ) -> None:
        _con_vendedor(db, active_user, OTRO)

        r = client.post(URL, json=_cuerpo(sm_id=None), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert len(gbp.altas) == 1
        assert db.get(ClienteVendedor, NUEVO).sm_id == OTRO

    def test_the_card_shows_the_real_seller_once_gbp_has_pricing(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, active_user
    ) -> None:
        """After the sync brings GBP's "Pricing" seller, the customer's seller is still the real one (Pricing's)."""
        _con_vendedor(db, active_user, OTRO)
        client.post(URL, json=_cuerpo(sm_id=None), headers=auth_headers)
        db.add(TBSalesman(comp_id=1, sm_id=PRICING_GBP, sm_name="Pricing"))
        db.query(TBCustomer).filter(TBCustomer.cust_id == NUEVO).update({TBCustomer.sm_id: PRICING_GBP})
        db.commit()

        vendedor = cliente_contacto.datos_clientes(db, [NUEVO])[NUEVO].vendedor

        assert (vendedor.sm_id, vendedor.nombre, vendedor.fuente) == (OTRO, "Ana Otra", "pricing")
        assert (vendedor.gbp_sm_id, vendedor.gbp_nombre) == (PRICING_GBP, "Pricing")

    def test_a_creator_with_a_seller_and_no_asignar_cannot_pick_another(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, active_user
    ) -> None:
        _con_vendedor(db, active_user, OTRO)

        r = client.post(URL, json=_cuerpo(sm_id=VENDEDORA), headers=auth_headers)

        assert r.status_code == 403, r.text
        assert r.json() == {
            "codigo": "vendedor_no_permitido",
            "detail": "Solo podés crear clientes con tu propio vendedor.",
        }
        _sin_nada(db, gbp, erp)

    def test_with_asignar_any_seller_can_be_picked(
        self,
        client,
        db,
        auth_headers,
        con_permiso,
        catalogos,
        habilitada,
        gbp,
        odoo,
        erp,
        active_user,
        rol_ventas,
        grant_permiso,
    ) -> None:
        grant_permiso(rol_ventas, PERMISO_VENDEDOR)
        _con_vendedor(db, active_user, OTRO)

        r = client.post(URL, json=_cuerpo(sm_id=VENDEDORA), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert db.get(ClienteVendedor, NUEVO).sm_id == VENDEDORA

    def test_without_a_seller_of_their_own_any_enabled_seller_can_be_picked(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        """No WS user per seller any more: a seller who never had one is fine."""
        r = client.post(URL, json=_cuerpo(sm_id=TERCERO), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert db.get(ClienteVendedor, NUEVO).sm_id == TERCERO

    def test_without_a_seller_of_their_own_one_must_be_picked(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        r = client.post(URL, json=_cuerpo(sm_id=None), headers=auth_headers)

        assert r.status_code == 400, r.text
        assert r.json() == {"codigo": "datos_invalidos", "detail": "Elegí el vendedor."}
        _sin_nada(db, gbp, erp)

    @pytest.mark.parametrize("sm_id", [DESHABILITADO, 999], ids=["disabled", "unknown"])
    def test_a_disabled_or_unknown_seller_is_400_before_anything_is_claimed(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, sm_id
    ) -> None:
        r = client.post(URL, json=_cuerpo(sm_id=sm_id), headers=auth_headers)

        assert r.status_code == 400, r.text
        assert r.json() == {"codigo": "datos_invalidos", "detail": "Vendedor inexistente o deshabilitado"}
        _sin_nada(db, gbp, erp)

    def test_the_claim_keeps_the_seller_for_the_worker(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        gbp.resultado = GbpAltaIncierta("timeout")
        erp.filas = []

        r = client.post(URL, json=_cuerpo(sm_id=OTRO), headers=auth_headers)

        assert r.status_code == 503, r.text
        assert db.query(AltaClienteEnCurso).one().datos["sm_id"] == OTRO


# --- a DNI is Consumidor Final; ARCA A13 prefill only (cargador-dni-consumidor-final) ---------------------------
#
# Owner 21/12: "si se pone un DNI no te cargue como monotributista sino com cons. final" and "si consultás A13 pero
# no A5 en DNI?". ARCA is faked at the HTTP level: every request is recorded, none leaves the test.

A13_NS = "http://a13.soap.ws.server.puc.sr/"
CUIT_1, CUIT_2 = "20123456786", "27123456780"


def _soap(inner: str) -> str:
    return (
        '<?xml version="1.0"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        f"<soap:Body>{inner}</soap:Body></soap:Envelope>"
    )


def _lista(*cuits: str) -> str:
    ids = "".join(f"<idPersona>{c}</idPersona>" for c in cuits)
    return _soap(
        f'<ns:getIdPersonaListByDocumentoResponse xmlns:ns="{A13_NS}"><idPersonaListReturn>'
        f"<metadata><servidor>x</servidor></metadata>{ids}</idPersonaListReturn>"
        "</ns:getIdPersonaListByDocumentoResponse>"
    )


def _persona(apellido: str, nombre: str, provincia: str) -> str:
    return _soap(
        f'<ns:getPersonaResponse xmlns:ns="{A13_NS}"><personaReturn><persona>'
        f"<apellido>{apellido}</apellido><nombre>{nombre}</nombre><estadoClave>ACTIVO</estadoClave>"
        "<tipoPersona>FISICA</tipoPersona>"
        "<domicilio><tipoDomicilio>FISCAL</tipoDomicilio><direccion>CALLE INVENTADA 742</direccion>"
        f"<localidad>VILLA INVENTADA</localidad><codPostal>1406</codPostal><descripcionProvincia>{provincia}"
        "</descripcionProvincia><idProvincia>0</idProvincia></domicilio>"
        "</persona></personaReturn></ns:getPersonaResponse>"
    )


def _fault(texto: str) -> str:
    return _soap(f"<soap:Fault><faultcode>soap:Server</faultcode><faultstring>{texto}</faultstring></soap:Fault>")


class FakeArca:
    """ARCA over HTTP: WSAA is skipped (a cached TA), every padrón request is recorded and answered from `respuestas`
    by SOAP operation and, for getPersona, by CUIT."""

    def __init__(self) -> None:
        self.pedidos: list[tuple[str, str]] = []
        self.lista: str | Exception = _lista(CUIT_1)
        self.personas: dict[str, tuple[int, str]] = {
            CUIT_1: (200, _persona("PEREZ", "JUAN CARLOS", "CIUDAD AUTONOMA BUENOS AIRES")),
            CUIT_2: (200, _persona("PEREZ", "JUANA", "CORDOBA")),
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        cuerpo = request.content.decode()
        self.pedidos.append((str(request.url), cuerpo))
        if "getIdPersonaListByDocumento" in cuerpo:
            if isinstance(self.lista, Exception):
                raise self.lista
            return httpx.Response(200, text=self.lista)
        for cuit, (status, texto) in self.personas.items():
            if f"<idPersona>{cuit}</idPersona>" in cuerpo:
                return httpx.Response(status, text=texto)
        return httpx.Response(500, text=_fault("La Clave (CUIT/CUIL) consultada es inexistente"))

    @property
    def operaciones(self) -> list[str]:
        return ["lista" if "getIdPersonaListByDocumento" in c else "persona" for _, c in self.pedidos]


@pytest.fixture()
def arca(monkeypatch) -> Iterator[FakeArca]:
    fake = FakeArca()
    monkeypatch.setattr(settings, "AFIP_CUIT", "30712345671")
    monkeypatch.setattr(settings, "AFIP_ENVIRONMENT", "prod")
    monkeypatch.setattr(settings, "AFIP_CERT", "cert-inventado")
    monkeypatch.setattr(settings, "AFIP_KEY", "clave-inventada")
    monkeypatch.setattr(afip_service, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    afip_service._ta_cache.clear()
    lejos = datetime.now(UTC).timestamp() + 3600
    for wsid in ("ws_sr_padron_a13", "ws_sr_padron_a4", "ws_sr_constancia_inscripcion"):
        afip_service._ta_cache[wsid] = {"token": "TK", "sign": "SG", "expires_at": lejos}
    yield fake
    afip_service._ta_cache.clear()


@pytest.fixture()
def provincias_ar(db) -> None:
    db.add_all(
        [
            TBState(country_id=54, state_id=54019, state_desc="Ciudad Autónoma de Buenos Aires"),
            TBState(country_id=54, state_id=54001, state_desc="Córdoba"),
        ]
    )
    db.flush()


def _solo_a13(arca: FakeArca) -> None:
    """Every ARCA request went to Padrón A13: never the Constancia (A5) nor A4."""
    assert arca.pedidos
    assert all(url.endswith("/personaServiceA13") for url, _ in arca.pedidos), [u for u, _ in arca.pedidos]
    assert not any("getPersona_v2" in c for _, c in arca.pedidos)


class TestPadronDni:
    def test_dni_searches_a13_by_document_then_get_persona_and_never_a5(
        self, client, auth_headers, con_permiso, arca, provincias_ar
    ) -> None:
        r = client.get(f"{URL}/padron", params={"documento": "12.345.678"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json() == {
            "documento": "12345678",
            "personas": [
                {
                    "cuit": CUIT_1,
                    "nombre": "PEREZ JUAN CARLOS",
                    "direccion": "CALLE INVENTADA 742",
                    "localidad": "VILLA INVENTADA",
                    "codigo_postal": "1406",
                    "provincia_id": 54019,
                }
            ],
            "motivo": None,
        }
        # No fiscal condition comes back: a DNI customer stays Consumidor Final.
        assert "condicion_fiscal_id" not in r.text
        assert arca.operaciones == ["lista", "persona"]
        _solo_a13(arca)
        busqueda = arca.pedidos[0][1]
        assert "<documento>12345678</documento>" in busqueda
        assert "<cuitRepresentada>30712345671</cuitRepresentada>" in busqueda
        assert "<token>TK</token>" in busqueda and "<sign>SG</sign>" in busqueda
        assert f"<idPersona>{CUIT_1}</idPersona>" in arca.pedidos[1][1]

    def test_several_cuits_come_back_for_the_user_to_choose(
        self, client, auth_headers, con_permiso, arca, provincias_ar
    ) -> None:
        arca.lista = _lista(CUIT_1, CUIT_2)

        r = client.get(f"{URL}/padron", params={"documento": "12345678"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        personas = r.json()["personas"]
        assert [(p["cuit"], p["nombre"], p["provincia_id"]) for p in personas] == [
            (CUIT_1, "PEREZ JUAN CARLOS", 54019),
            (CUIT_2, "PEREZ JUANA", 54001),
        ]
        assert arca.operaciones == ["lista", "persona", "persona"]
        _solo_a13(arca)

    def test_nobody_with_that_dni_answers_no_personas_and_a_reason(self, client, auth_headers, con_permiso, arca):
        arca.lista = _fault("No existe persona con ese documento")

        r = client.get(f"{URL}/padron", params={"documento": "12345678"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json() == {
            "documento": "12345678",
            "personas": [],
            "motivo": "ARCA no tiene datos para ese DNI. Cargalos a mano.",
        }
        assert arca.operaciones == ["lista"]

    def test_a13_failing_answers_no_personas_so_the_data_is_loaded_by_hand(
        self, client, auth_headers, con_permiso, arca
    ) -> None:
        arca.lista = httpx.ConnectError("caído")

        r = client.get(f"{URL}/padron", params={"documento": "12345678"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json() == {
            "documento": "12345678",
            "personas": [],
            "motivo": "No se pudo consultar ARCA. Cargá los datos a mano.",
        }

    def test_get_persona_failing_after_the_search_answers_the_error_reason(
        self, client, auth_headers, con_permiso, arca
    ) -> None:
        arca.personas[CUIT_1] = (500, _fault("Error interno"))

        r = client.get(f"{URL}/padron", params={"documento": "12345678"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json()["personas"] == []
        assert r.json()["motivo"] == "No se pudo consultar ARCA. Cargá los datos a mano."
        _solo_a13(arca)

    def test_arca_not_configured_answers_the_error_reason_without_calling(
        self, client, auth_headers, con_permiso, arca, monkeypatch
    ) -> None:
        monkeypatch.setattr(settings, "AFIP_CERT", "")

        r = client.get(f"{URL}/padron", params={"documento": "12345678"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json()["personas"] == [] and r.json()["motivo"] == "No se pudo consultar ARCA. Cargá los datos a mano."
        assert arca.pedidos == []

    def test_a_cuit_is_looked_up_directly_and_never_brings_a_fiscal_condition(
        self, client, auth_headers, con_permiso, arca, provincias_ar
    ) -> None:
        r = client.get(f"{URL}/padron", params={"documento": "20-12345678-6"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert [(p["cuit"], p["nombre"], p["provincia_id"]) for p in r.json()["personas"]] == [
            (CUIT_1, "PEREZ JUAN CARLOS", 54019)
        ]
        assert "condicion_fiscal_id" not in r.text
        assert arca.operaciones == ["persona"]
        _solo_a13(arca)

    @pytest.mark.parametrize(
        "documento,respuesta,motivo,llamadas",
        [
            ("20123456786", _fault("La Clave (CUIT/CUIL) consultada es inexistente"), "sin_datos", 1),
            ("20123456786", _fault("Error interno"), "error", 1),
            # Wrong check digit: ARCA is not asked.
            ("20123456789", None, "invalido", 0),
        ],
    )
    def test_a_cuit_without_data_answers_the_reason(
        self, client, auth_headers, con_permiso, arca, documento, respuesta, motivo, llamadas
    ) -> None:
        if respuesta:
            arca.personas[CUIT_1] = (500, respuesta)

        r = client.get(f"{URL}/padron", params={"documento": documento}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json()["personas"] == []
        assert (
            r.json()["motivo"]
            == {
                "sin_datos": "ARCA no tiene datos para ese CUIT/CUIL. Cargalos a mano.",
                "error": "No se pudo consultar ARCA. Cargá los datos a mano.",
                "invalido": "El CUIT/CUIL no es válido: revisá el número.",
            }[motivo]
        )
        assert len(arca.pedidos) == llamadas

    @pytest.mark.parametrize("documento", ["123456", "123456789", "sin números"])
    def test_only_a_dni_or_a_cuit_is_looked_up(self, client, auth_headers, con_permiso, arca, documento) -> None:
        r = client.get(f"{URL}/padron", params={"documento": documento}, headers=auth_headers)

        assert r.status_code == 400, r.text
        assert r.json()["codigo"] == "documento_invalido"
        assert arca.pedidos == []


class TestAltaDniConsumidorFinal:
    def test_options_default_a_dni_to_consumidor_final(self, client, auth_headers, con_permiso, catalogos) -> None:
        r = client.get(f"{URL}/opciones", headers=auth_headers)

        assert r.json()["condicion_fiscal_dni"] == 2

    def test_a_dni_create_sends_consumidor_final_and_dni_to_gbp_and_never_calls_arca(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, arca
    ) -> None:
        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 201, r.text
        alta = gbp.altas[0]
        assert (alta.documento_tipo, alta.documento, alta.condicion_fiscal_id) == ("DNI", "12345678", 2)
        assert arca.pedidos == []
        assert db.query(OdooCliente).one().condicion_fiscal == "Consumidor Final"

    def test_a_manual_condition_on_a_dni_is_kept(
        self, client, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, arca
    ) -> None:
        r = client.post(URL, json=_cuerpo(condicion_fiscal_id=3), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert gbp.altas[0].condicion_fiscal_id == 3
        assert arca.pedidos == []

    def test_consumidor_final_is_accepted_for_a_cuit_too(
        self, client, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, arca
    ) -> None:
        r = client.post(
            URL,
            json=_cuerpo(documento_tipo="CUIT", documento="20-12345678-6", condicion_fiscal_id=2),
            headers=auth_headers,
        )

        assert r.status_code == 201, r.text
        assert (gbp.altas[0].documento_tipo, gbp.altas[0].condicion_fiscal_id) == ("CUIT", 2)


# --- each one's own Odoo key (owner, 29/12: nobody without a key creates a customer) -----------------------------


@pytest.fixture()
def own_keys(monkeypatch):
    """The switch on, and what the person's key is: an `Identidad`, or the error of not having one."""

    def answers(answer) -> None:
        def identity(db, user) -> Identidad:
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(own_key, "identidad_de", identity)

    monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", True)
    return answers


KEY_PROBLEMS = [
    (SinCredencialOdoo("no Odoo key"), "no_key", 403),
    (SinPermisoOdoo("demo"), "no_permission", 403),
    (SecretosNoConfigurados("demo"), "not_configured", 503),
]


@pytest.mark.parametrize(("error", "problem", "status"), KEY_PROBLEMS)
@pytest.mark.parametrize("chat", [None, 5])  # also from WhatsApp
def test_without_a_valid_key_nothing_is_written_and_the_form_says_it_first(
    client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, own_keys, error, problem, status, chat
) -> None:
    own_keys(error)
    told = client.get(f"{URL}/opciones", headers=auth_headers).json()["access_problem"]
    assert told["problem"] == problem and "clave de Odoo" in told["message"]

    r = client.post(URL, json=_cuerpo(whatsapp_chat_id=chat), headers=auth_headers)

    assert (r.status_code, r.json()["codigo"], r.json()["detail"]) == (status, "sin_clave_odoo", told["message"])
    assert r.json()["problem"] == problem  # the form offers the button with it
    assert (gbp.altas, odoo.llamadas) == ([], [])
    _nada_escrito(db)


def test_with_a_key_or_with_the_switch_off_the_form_asks_for_nothing(
    client, auth_headers, con_permiso, own_keys, monkeypatch
) -> None:
    own_keys(Identidad(31, "clave-de-prueba-no-real"))
    assert client.get(f"{URL}/opciones", headers=auth_headers).json()["access_problem"] is None
    own_keys(SinCredencialOdoo("no Odoo key"))
    monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", False)
    assert client.get(f"{URL}/opciones", headers=auth_headers).json()["access_problem"] is None


@pytest.mark.parametrize(("issued", "status"), [(True, 204), (False, 503)])
def test_the_key_is_asked_for_in_the_form(client, auth_headers, con_permiso, own_keys, monkeypatch, issued, status):
    own_keys(SinCredencialOdoo("no Odoo key"))
    asked: list[int] = []

    def issue(db, user) -> bool:
        asked.append(user.id)
        if issued:
            own_keys(Identidad(31, "clave-de-prueba-no-real"))
        return issued

    monkeypatch.setattr(clientes_alta, "renovar_clave", issue)

    r = client.post(f"{URL}/odoo-key", headers=auth_headers)

    assert (r.status_code, len(asked)) == (status, 1)
    if not issued:
        assert r.json()["codigo"] == "clave_odoo_no_emitida"


@pytest.mark.parametrize(
    ("answer", "status"),
    [(Identidad(31, "clave-de-prueba-no-real"), 204), (SinPermisoOdoo("demo"), 403)],
)
def test_no_key_is_issued_to_who_has_one_or_may_not(
    client, auth_headers, con_permiso, own_keys, monkeypatch, answer, status
) -> None:
    """A new one kills the one they have."""
    own_keys(answer)
    monkeypatch.setattr(clientes_alta, "renovar_clave", lambda db, user: pytest.fail("a key was issued"))
    assert client.post(f"{URL}/odoo-key", headers=auth_headers).status_code == status
