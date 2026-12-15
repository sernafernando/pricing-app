"""Creating a customer from Pricing (cargador-clientes PR3, S1-S3, S7, S9a, S10): `/api/clientes/alta/opciones`,
`/api/clientes/alta/buscar` and `POST /api/clientes/alta`, all behind `clientes.crear`.

GBP first (it gives the number), then the Odoo partner with the same number. GBP and Odoo are faked; no real call is
made. Every customer here is invented."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.config import settings
from app.models.odoo_cliente import ODOO_CREADO, ODOO_PENDIENTE, OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_state import TBState
from app.services import clientes_alta
from app.services.erp_worker_client import ERPWorkerClient
from app.services.gbp.clientes import GbpAltaIncierta, GbpAltaRechazada
from tests.services.odoo.test_odoo_clientes_partner import FakeOdoo, instalar

URL = "/api/clientes/alta"
PERMISO = "clientes.crear"
NUEVO = 427_901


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


@pytest.fixture()
def habilitada(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GBP_ALTA_CLIENTES_HABILITADA", True)


class FakeGbp:
    def __init__(self) -> None:
        self.altas: list[Any] = []
        self.resultado: int | Exception = NUEVO

    async def __call__(self, alta) -> int:
        self.altas.append(alta)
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
    assert db.query(OdooCliente).count() == 0
    assert db.query(TBCustomer).filter(TBCustomer.cust_id == NUEVO).first() is None


# --- permission and routing --------------------------------------------------------------------------------------


class TestPermiso:
    @pytest.mark.parametrize(
        "metodo,ruta",
        [("get", f"{URL}/opciones"), ("get", f"{URL}/buscar?documento=123"), ("post", URL)],
    )
    def test_every_route_needs_clientes_crear(self, client, auth_headers, metodo, ruta, gbp) -> None:
        kwargs = {"json": _cuerpo()} if metodo == "post" else {}

        r = getattr(client, metodo)(ruta, headers=auth_headers, **kwargs)

        assert r.status_code == 403, r.text
        assert gbp.altas == []

    def test_existing_customer_card_route_still_answers(self, client, db, auth_headers) -> None:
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
            "existentes": [
                {"cust_id": 10, "nombre": "Cliente Pricing", "documento": "20123456789"},
                {"cust_id": 11, "nombre": "CLIENTE DUPLICADO GBP", "documento": "20123456789"},
                {"cust_id": 20, "nombre": "Solo En Pricing", "documento": "20123456789"},
            ],
        }

    def test_no_match_answers_an_empty_list(self, client, auth_headers, con_permiso) -> None:
        r = client.get(f"{URL}/buscar", params={"documento": "99.999.999"}, headers=auth_headers)

        assert r.status_code == 200, r.text
        assert r.json() == {"documento": "99999999", "existentes": []}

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
    def test_reconcile_finds_the_customer_by_document_and_goes_on_with_its_id(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp
    ) -> None:
        gbp.resultado = GbpAltaIncierta("timeout")
        erp.filas = [
            {"comp_id": 1, "cust_id": NUEVO, "cust_taxNumber": "12345678", "cust_name": "CLIENTE INVENTADO"},
            {"comp_id": 1, "cust_id": 5, "cust_taxNumber": "20-99999999-9", "cust_name": "OTRO"},
        ]

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 201, r.text
        assert r.json() == {
            "cust_id": NUEVO,
            "nombre": "Cliente Inventado",
            "documento": "12345678",
            "odoo_estado": ODOO_CREADO,
        }
        assert len(gbp.altas) == 1
        assert len(erp.llamadas) == 1
        script, params = erp.llamadas[0]
        assert script == "scriptCustomer" and set(params) == {"lastUpdate"}
        desde = datetime.strptime(params["lastUpdate"], "%Y-%m-%d %H:%M:%S")
        assert 14 * 60 <= (datetime.now() - desde).total_seconds() <= 16 * 60
        assert db.get(OdooCliente, NUEVO).odoo_partner_id == 800

    @pytest.mark.parametrize(
        "filas",
        [
            [],
            [{"Column1": "sin datos"}],
            [
                {"comp_id": 1, "cust_id": NUEVO, "cust_taxNumber": "12345678"},
                {"comp_id": 1, "cust_id": NUEVO + 1, "cust_taxNumber": "12.345.678"},
            ],
            RuntimeError("gbp-parser caído"),
        ],
        ids=["none", "no-changes", "several", "failure"],
    )
    def test_503_and_nothing_written_when_the_reconcile_is_not_exactly_one(
        self, client, db, auth_headers, con_permiso, catalogos, habilitada, gbp, odoo, erp, filas
    ) -> None:
        gbp.resultado = GbpAltaIncierta("timeout")
        erp.filas = filas

        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert r.status_code == 503, r.text
        assert r.json() == {
            "codigo": "gbp_incierto",
            "detail": "No se pudo confirmar el alta en GBP. Esperá unos minutos y buscá el documento antes de reintentar.",
        }
        assert odoo.llamadas == []
        _nada_escrito(db)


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
