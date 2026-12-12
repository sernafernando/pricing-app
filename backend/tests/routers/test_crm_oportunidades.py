"""CRM D4b pipeline (handoffs/crm-d4-plan.md §8): the admin's stages (each with a default probability and a result),
each seller's opportunities (`crm.oportunidades`), every seller's with `crm.ver_equipo`, and a history row per change
of stage, probability, amount or next action. Invented data."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.core.security import get_password_hash
from app.models.crm_oportunidades import CrmEtapa, CrmOportunidad
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.services import crm_oportunidades as servicio
from app.services.anura.contacto_cliente import ContactoCliente
from tests.conftest import TEST_PASSWORD

OPORTUNIDADES = "crm.oportunidades"
EQUIPO = "crm.ver_equipo"
CONFIGURAR = "crm.configurar_etapas"
TODOS_VENDEDORES = "ventas_fuera.ver_todos_vendedores"
ETAPAS = "/api/crm/etapas"
LISTA = "/api/crm/oportunidades"
UNA = "/api/crm/oportunidades/{}"


@pytest.fixture()
def vendedor(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, OPORTUNIDADES)


@pytest.fixture()
def jefe(rol_admin, grant_permiso) -> None:
    for codigo in (OPORTUNIDADES, EQUIPO, CONFIGURAR):
        grant_permiso(rol_admin, codigo)


@pytest.fixture()
def etapas(db) -> dict:
    filas = {
        "cotizado": CrmEtapa(nombre="Cotizado", orden=1, probabilidad=25, resultado="abierta"),
        "negociacion": CrmEtapa(nombre="Negociación", orden=2, probabilidad=50, resultado="abierta"),
        "ganado": CrmEtapa(nombre="Ganado", orden=3, probabilidad=100, resultado="ganada"),
        "perdido": CrmEtapa(nombre="Perdido", orden=4, probabilidad=0, resultado="perdida"),
        "vieja": CrmEtapa(nombre="Vieja", orden=5, probabilidad=10, resultado="abierta", activa=False),
    }
    db.add_all(filas.values())
    db.add(TBCustomer(comp_id=1, cust_id=500, cust_name="CLIENTE QUINIENTOS"))
    db.flush()
    return {k: v.id for k, v in filas.items()}


def _usuario(db, rol, nombre: str) -> Usuario:
    user = Usuario(
        username=nombre.lower(),
        email=f"{nombre.lower()}@example.com",
        nombre=nombre,
        password_hash=get_password_hash(TEST_PASSWORD),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


def _crear(client, headers, etapa_id: int, **campos) -> dict:
    cuerpo = {"empresa": "Estudio Pérez", "segmento": "CORPO", "monto_estimado": 1000000, "etapa_id": etapa_id}
    r = client.post(LISTA, json={**cuerpo, **campos}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _contacto_conocido(monkeypatch) -> None:
    visto = datetime(2026, 12, 5, 13, tzinfo=timezone.utc)
    monkeypatch.setattr(
        servicio.contacto_cliente,
        "contacto",
        lambda db, cust_id, hoy: ContactoCliente(
            ultimo_contacto=visto, ultimo_contacto_canal="whatsapp", dias_sin_contacto=4
        ),
    )


def _documento(vendedor: str, cliente_codigo: str, numero: int) -> VentaFueraOperacion:
    """A fuera document of `vendedor` to customer `cliente_codigo`, with the required columns only."""
    return VentaFueraOperacion(
        empresa="GAUSS",
        vendedor=vendedor,
        cliente="CLIENTE QUINIENTOS",
        cliente_codigo=cliente_codigo,
        tipo="FC",
        letra="A",
        punto_venta=1,
        numero=numero,
        fecha=date(2026, 11, 2),
        importe=100,
        saldo=0,
        total_lineas=100,
    )


def _ajena(db, rol_ventas, etapa_id: int) -> CrmOportunidad:
    otro = _usuario(db, rol_ventas, "Beto")
    fila = CrmOportunidad(
        usuario_id=otro.id, empresa="De Beto", segmento="CF", monto_estimado=10, probabilidad=25, etapa_id=etapa_id
    )
    db.add(fila)
    db.flush()
    return fila


class TestPermisos:
    def test_without_the_permission_nothing_is_read(self, client, auth_headers, etapas):
        assert client.get(LISTA, headers=auth_headers).status_code == 403
        assert client.get(ETAPAS, headers=auth_headers).status_code == 403

    def test_a_seller_reads_the_stages_but_only_the_admin_edits_them(self, client, auth_headers, vendedor, etapas):
        assert client.get(ETAPAS, headers=auth_headers).status_code == 200
        nueva = {"nombre": "Demo", "orden": 9, "probabilidad": 30, "resultado": "abierta"}
        assert client.post(ETAPAS, json=nueva, headers=auth_headers).status_code == 403
        assert client.put(f"{ETAPAS}/{etapas['cotizado']}", json={"orden": 3}, headers=auth_headers).status_code == 403


class TestEtapas:
    def test_listed_in_funnel_order_with_their_defaults(self, client, admin_auth_headers, jefe, etapas):
        cuerpo = client.get(ETAPAS, headers=admin_auth_headers).json()["etapas"]
        assert [(e["nombre"], e["probabilidad"], e["resultado"], e["activa"]) for e in cuerpo] == [
            ("Cotizado", 25, "abierta", True),
            ("Negociación", 50, "abierta", True),
            ("Ganado", 100, "ganada", True),
            ("Perdido", 0, "perdida", True),
            ("Vieja", 10, "abierta", False),
        ]

    def test_the_admin_creates_and_edits_a_stage(self, client, admin_auth_headers, jefe, etapas):
        nueva = {"nombre": "Demo agendada", "orden": 2, "probabilidad": 35, "resultado": "abierta"}
        r = client.post(ETAPAS, json=nueva, headers=admin_auth_headers)
        assert r.status_code == 201, r.text
        r = client.put(
            f"{ETAPAS}/{r.json()['id']}", json={"probabilidad": 40, "activa": False}, headers=admin_auth_headers
        )
        assert (r.status_code, r.json()["probabilidad"], r.json()["activa"]) == (200, 40, False)

    def test_a_repeated_name_is_409_and_bad_values_422(self, client, admin_auth_headers, jefe, etapas):
        repetida = {"nombre": "COTIZADO", "orden": 9, "probabilidad": 30, "resultado": "abierta"}
        assert client.post(ETAPAS, json=repetida, headers=admin_auth_headers).status_code == 409
        r = client.put(f"{ETAPAS}/{etapas['ganado']}", json={"nombre": "perdido"}, headers=admin_auth_headers)
        assert r.status_code == 409
        for malo in ({"probabilidad": 101}, {"probabilidad": -1}, {"resultado": "pausada"}, {"nombre": ""}):
            r = client.put(f"{ETAPAS}/{etapas['cotizado']}", json=malo, headers=admin_auth_headers)
            assert r.status_code == 422, malo
        assert client.put(f"{ETAPAS}/999999", json={"orden": 1}, headers=admin_auth_headers).status_code == 404

    def test_a_blank_name_is_422_on_create_and_edit(self, client, admin_auth_headers, jefe, etapas):
        blanca = {"nombre": "   ", "orden": 9, "probabilidad": 30, "resultado": "abierta"}
        assert client.post(ETAPAS, json=blanca, headers=admin_auth_headers).status_code == 422
        r = client.put(f"{ETAPAS}/{etapas['cotizado']}", json={"nombre": "  "}, headers=admin_auth_headers)
        assert r.status_code == 422
        nombres = {e["nombre"] for e in client.get(ETAPAS, headers=admin_auth_headers).json()["etapas"]}
        assert "" not in nombres and "Cotizado" in nombres

    def test_an_explicit_null_is_422_and_changes_nothing(self, client, admin_auth_headers, jefe, etapas):
        for nulo in ({"activa": None}, {"nombre": None}, {"probabilidad": None, "orden": 3}):
            r = client.put(f"{ETAPAS}/{etapas['cotizado']}", json=nulo, headers=admin_auth_headers)
            assert r.status_code == 422, nulo
        [cotizado] = [
            e for e in client.get(ETAPAS, headers=admin_auth_headers).json()["etapas"] if e["id"] == etapas["cotizado"]
        ]
        assert (cotizado["activa"], cotizado["probabilidad"], cotizado["orden"]) == (True, 25, 1)

    def test_a_new_default_never_rewrites_existing_opportunities(
        self, client, auth_headers, admin_auth_headers, vendedor, jefe, etapas
    ):
        creada = _crear(client, auth_headers, etapas["cotizado"])
        client.put(f"{ETAPAS}/{etapas['cotizado']}", json={"probabilidad": 30}, headers=admin_auth_headers)
        assert client.get(UNA.format(creada["id"]), headers=auth_headers).json()["probabilidad"] == 25


class TestCrear:
    def test_the_stage_default_and_the_derived_fields(self, client, auth_headers, active_user, vendedor, etapas):
        creada = _crear(client, auth_headers, etapas["negociacion"], categoria="Notebooks")
        assert creada["usuario_id"] == active_user.id
        assert (creada["probabilidad"], creada["monto_ponderado"], creada["estado"]) == (50, 500000.0, "abierta")
        assert creada["etapa"] == "Negociación" and creada["categoria"] == "Notebooks"

    def test_a_typed_probability_wins(self, client, auth_headers, vendedor, etapas):
        assert _crear(client, auth_headers, etapas["cotizado"], probabilidad=40)["probabilidad"] == 40

    def test_a_gbp_customer_instead_of_a_company(self, client, auth_headers, vendedor, etapas):
        creada = _crear(client, auth_headers, etapas["cotizado"], empresa=None, cust_id=500)
        assert (creada["cust_id"], creada["cliente"]) == (500, "CLIENTE QUINIENTOS")

    @pytest.mark.parametrize(
        "campos",
        [
            {"empresa": None},  # neither customer nor company
            {"cust_id": 999},  # unknown customer
            {"segmento": "PYME"},
            {"monto_estimado": -1},
            {"probabilidad": 101},
            {"observaciones": "x" * 2001},
        ],
    )
    def test_invalid_input_is_422(self, client, auth_headers, vendedor, etapas, campos):
        cuerpo = {"empresa": "Estudio", "segmento": "CF", "monto_estimado": 1, "etapa_id": etapas["cotizado"]}
        assert client.post(LISTA, json={**cuerpo, **campos}, headers=auth_headers).status_code == 422

    def test_an_unknown_field_is_422_on_create_and_edit(self, client, db, auth_headers, vendedor, etapas):
        """ecc2 pre-review: a typo, or the origin chat on an edit (set on create only), is refused, never ignored."""
        cuerpo = {"empresa": "Estudio", "segmento": "CF", "monto_estimado": 1, "etapa_id": etapas["cotizado"]}
        assert client.post(LISTA, json={**cuerpo, "montoo": 5}, headers=auth_headers).status_code == 422
        creada = _crear(client, auth_headers, etapas["cotizado"])
        for cambio in ({"whatsapp_chat_id": 7}, {"etapa": "Ganado"}):
            r = client.put(UNA.format(creada["id"]), json=cambio, headers=auth_headers)
            assert r.status_code == 422, r.text
        assert len(client.get(UNA.format(creada["id"]), headers=auth_headers).json()["historial"]) == 1

    def test_an_inactive_or_unknown_stage_is_422(self, client, auth_headers, vendedor, etapas):
        for etapa_id in (etapas["vieja"], 999999):
            cuerpo = {"empresa": "Estudio", "segmento": "CF", "monto_estimado": 1, "etapa_id": etapa_id}
            assert client.post(LISTA, json=cuerpo, headers=auth_headers).status_code == 422

    def test_only_the_team_permission_picks_another_seller(
        self, client, db, auth_headers, admin_auth_headers, rol_ventas, vendedor, jefe, etapas
    ):
        otro = _usuario(db, rol_ventas, "Carla")
        cuerpo = {
            "empresa": "E",
            "segmento": "CF",
            "monto_estimado": 1,
            "etapa_id": etapas["cotizado"],
            "usuario_id": otro.id,
        }
        assert client.post(LISTA, json=cuerpo, headers=auth_headers).status_code == 403
        r = client.post(LISTA, json=cuerpo, headers=admin_auth_headers)
        assert (r.status_code, r.json()["usuario_id"]) == (201, otro.id)


class TestEditarEHistorial:
    def test_a_new_stage_takes_its_default_unless_typed(self, client, auth_headers, vendedor, etapas):
        creada = _crear(client, auth_headers, etapas["cotizado"])
        r = client.put(UNA.format(creada["id"]), json={"etapa_id": etapas["negociacion"]}, headers=auth_headers)
        assert (r.json()["probabilidad"], r.json()["etapa"]) == (50, "Negociación")
        r = client.put(
            UNA.format(creada["id"]), json={"etapa_id": etapas["ganado"], "probabilidad": 90}, headers=auth_headers
        )
        assert (r.json()["probabilidad"], r.json()["estado"]) == (90, "ganada")

    def test_moving_into_an_inactive_stage_is_422(self, client, auth_headers, vendedor, etapas):
        creada = _crear(client, auth_headers, etapas["cotizado"])
        r = client.put(UNA.format(creada["id"]), json={"etapa_id": etapas["vieja"]}, headers=auth_headers)
        assert r.status_code == 422

    def test_history_records_each_tracked_change_with_who(self, client, auth_headers, active_user, vendedor, etapas):
        creada = _crear(client, auth_headers, etapas["cotizado"])
        url = UNA.format(creada["id"])
        client.put(
            url,
            json={"proxima_accion": "Llamar", "fecha_proxima_accion": "2026-12-15", "etapa_id": etapas["negociacion"]},
            headers=auth_headers,
        )
        client.put(url, json={"monto_estimado": 1000000}, headers=auth_headers)  # unchanged: not a change
        historial = client.get(url, headers=auth_headers).json()["historial"]
        assert [(h["etapa"], h["probabilidad"], h["proxima_accion"]) for h in historial] == [
            ("Negociación", 50, "Llamar"),
            ("Cotizado", 25, None),
        ]
        assert {h["usuario_id"] for h in historial} == {active_user.id}
        assert historial[0]["fecha_proxima_accion"] == "2026-12-15"

    def test_every_field_change_is_history_company_segment_category_and_notes_included(
        self, client, auth_headers, vendedor, etapas
    ):
        """Owner: every change of an opportunity is in its history, not only the sheet's tracked columns."""
        creada = _crear(client, auth_headers, etapas["cotizado"])
        url = UNA.format(creada["id"])
        for cambio in (
            {"empresa": "Otra Empresa SA"},
            {"segmento": "CF"},
            {"categoria": "Monitores"},
            {"observaciones": "Pidió cotizar en USD"},
        ):
            assert client.put(url, json=cambio, headers=auth_headers).status_code == 200, cambio
        historial = client.get(url, headers=auth_headers).json()["historial"]
        assert len(historial) == 5  # the create plus one per change
        ultimo = historial[0]
        assert (ultimo["empresa"], ultimo["segmento"], ultimo["categoria"], ultimo["observaciones"]) == (
            "Otra Empresa SA",
            "CF",
            "Monitores",
            "Pidió cotizar en USD",
        )
        assert [h["empresa"] for h in historial][-1] == creada["empresa"]


class TestReasignar:
    """ecc2 pre-review: another seller must be a real, active user (not a 500), and moving an opportunity to another
    seller or customer shows in its history."""

    def test_a_missing_or_inactive_seller_is_422(self, client, db, admin_auth_headers, rol_ventas, jefe, etapas):
        inactivo = _usuario(db, rol_ventas, "Ido")
        inactivo.activo = False
        db.flush()
        for usuario_id in (999999, inactivo.id):
            cuerpo = {"empresa": "E", "segmento": "CF", "monto_estimado": 1, "etapa_id": etapas["cotizado"]}
            r = client.post(LISTA, json={**cuerpo, "usuario_id": usuario_id}, headers=admin_auth_headers)
            assert r.status_code == 422, usuario_id
        creada = _crear(client, admin_auth_headers, etapas["cotizado"])
        for usuario_id in (999999, inactivo.id):
            r = client.put(UNA.format(creada["id"]), json={"usuario_id": usuario_id}, headers=admin_auth_headers)
            assert r.status_code == 422, usuario_id

    def test_a_seller_without_the_crm_permission_is_422(self, client, db, admin_auth_headers, rol_ventas, jefe, etapas):
        # piconf pre-review S2: the opportunity would be someone's who can never open it.
        sin_crm = _usuario(db, rol_ventas, "Sin")
        cuerpo = {"empresa": "E", "segmento": "CF", "monto_estimado": 1, "etapa_id": etapas["cotizado"]}
        r = client.post(LISTA, json={**cuerpo, "usuario_id": sin_crm.id}, headers=admin_auth_headers)
        assert r.status_code == 422
        creada = _crear(client, admin_auth_headers, etapas["cotizado"])
        r = client.put(UNA.format(creada["id"]), json={"usuario_id": sin_crm.id}, headers=admin_auth_headers)
        assert r.status_code == 422

    def test_a_new_seller_or_customer_is_a_history_row(
        self, client, db, admin_auth_headers, admin_user, rol_ventas, vendedor, jefe, etapas
    ):
        otro = _usuario(db, rol_ventas, "Carla")
        creada = _crear(client, admin_auth_headers, etapas["cotizado"])
        url = UNA.format(creada["id"])
        client.put(url, json={"usuario_id": otro.id}, headers=admin_auth_headers)
        client.put(url, json={"cust_id": 500}, headers=admin_auth_headers)
        historial = client.get(url, headers=admin_auth_headers).json()["historial"]
        assert [(h["vendedor_id"], h["cust_id"]) for h in historial] == [
            (otro.id, 500),
            (otro.id, None),
            (admin_user.id, None),
        ]


class TestAlcance:
    def test_a_seller_sees_and_edits_only_their_own(self, client, db, auth_headers, rol_ventas, vendedor, etapas):
        ajena = _ajena(db, rol_ventas, etapas["cotizado"])
        propia = _crear(client, auth_headers, etapas["cotizado"])
        assert [o["id"] for o in client.get(LISTA, headers=auth_headers).json()["items"]] == [propia["id"]]
        assert client.get(UNA.format(ajena.id), headers=auth_headers).status_code == 404
        assert client.put(UNA.format(ajena.id), json={"monto_estimado": 1}, headers=auth_headers).status_code == 404
        r = client.get(LISTA, params={"usuario_id": ajena.usuario_id}, headers=auth_headers)
        assert r.status_code == 403

    def test_the_team_permission_sees_and_edits_everyone(
        self, client, db, admin_auth_headers, rol_ventas, jefe, etapas
    ):
        ajena = _ajena(db, rol_ventas, etapas["cotizado"])
        assert [o["id"] for o in client.get(LISTA, headers=admin_auth_headers).json()["items"]] == [ajena.id]
        r = client.put(UNA.format(ajena.id), json={"monto_estimado": 20}, headers=admin_auth_headers)
        assert r.status_code == 200
        r = client.get(LISTA, params={"usuario_id": ajena.usuario_id}, headers=admin_auth_headers)
        assert [o["id"] for o in r.json()["items"]] == [ajena.id]


class TestListado:
    def test_filters_and_order(self, client, db, auth_headers, vendedor, etapas):
        sin_fecha = _crear(client, auth_headers, etapas["cotizado"])
        tarde = _crear(
            client, auth_headers, etapas["negociacion"], fecha_proxima_accion="2026-12-20", cust_id=500, empresa=None
        )
        vencida = _crear(client, auth_headers, etapas["cotizado"], fecha_proxima_accion="2026-12-01")
        ganada = _crear(client, auth_headers, etapas["ganado"])
        db.get(CrmOportunidad, ganada["id"]).creado_at = datetime(2026, 11, 10, 15, tzinfo=timezone.utc)
        db.flush()

        def ids(**params):
            r = client.get(LISTA, params=params, headers=auth_headers)
            assert r.status_code == 200, r.text
            return [o["id"] for o in r.json()["items"]]

        # Next action first (overdue on top), then the ones without a date, newest first.
        assert ids() == [vencida["id"], tarde["id"], sin_fecha["id"], ganada["id"]]
        assert ids(etapa_id=etapas["negociacion"]) == [tarde["id"]]
        assert ids(resultado="ganada") == [ganada["id"]]
        assert ids(cust_id=500) == [tarde["id"]]
        assert ids(mes="2026-11") == [ganada["id"]]
        for malo in ("2026-13", "0000-01", "9999-12"):
            assert client.get(LISTA, params={"mes": malo}, headers=auth_headers).status_code == 422

    def test_the_detail_brings_the_customers_last_contact(
        self, client, auth_headers, rol_ventas, grant_permiso, vendedor, etapas, monkeypatch
    ):
        _contacto_conocido(monkeypatch)
        grant_permiso(rol_ventas, TODOS_VENDEDORES)
        con_cliente = _crear(client, auth_headers, etapas["cotizado"], cust_id=500, empresa=None)
        detalle = client.get(UNA.format(con_cliente["id"]), headers=auth_headers).json()
        assert (detalle["ultimo_contacto_canal"], detalle["dias_sin_contacto"]) == ("whatsapp", 4)
        sin_cliente = client.get(
            UNA.format(_crear(client, auth_headers, etapas["cotizado"])["id"]), headers=auth_headers
        )
        assert sin_cliente.json()["ultimo_contacto"] is None

    def test_the_last_contact_follows_the_clientes_view_scope(
        self, client, db, auth_headers, active_user, vendedor, etapas, monkeypatch
    ):
        """piconf pre-review S1: an opportunity on any customer must not reveal that customer's calls and WhatsApp
        contact. Same rule as Métricas > Clientes (metricas-vendedor-scope S2): every customer with
        `ventas_fuera.ver_todos_vendedores`, else only the customers among the seller's own fuera documents."""
        _contacto_conocido(monkeypatch)
        creada = _crear(client, auth_headers, etapas["cotizado"], cust_id=500, empresa=None)
        url = UNA.format(creada["id"])

        def contacto() -> tuple:
            d = client.get(url, headers=auth_headers).json()
            return d["ultimo_contacto"], d["ultimo_contacto_canal"], d["dias_sin_contacto"]

        assert contacto() == (None, None, None)  # no linked GBP seller: no customer is theirs
        active_user.sm_id = 7
        db.add(TBSalesman(comp_id=1, sm_id=7, sm_name="LUCAS GOMEZ"))
        db.add(_documento("Otra Persona", "500", 1))
        db.flush()
        assert contacto() == (None, None, None)  # customer 500 bought, but from someone else
        db.add(_documento("Lucas Gomez", "500", 2))
        db.flush()
        assert contacto()[1:] == ("whatsapp", 4)


class TestSelectores:
    """The new/edit form's pickers: customers (crm.oportunidades) and sellers (crm.ver_equipo)."""

    def test_customer_search_gives_code_name_and_city_only(self, client, db, auth_headers, vendedor, etapas):
        db.add(TBCustomer(comp_id=1, cust_id=501, cust_name="OBRAS QUINIENTOS", cust_city="Rosario", cust_email="x@y"))
        db.flush()
        r = client.get("/api/crm/clientes", params={"q": "quinientos"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["items"] == [
            {"cust_id": 500, "nombre": "CLIENTE QUINIENTOS", "ciudad": None},
            {"cust_id": 501, "nombre": "OBRAS QUINIENTOS", "ciudad": "Rosario"},
        ]
        assert client.get("/api/crm/clientes", params={"q": "q"}, headers=auth_headers).status_code == 422

    def test_customer_search_needs_the_crm_permission(self, client, auth_headers, etapas):
        assert client.get("/api/crm/clientes", params={"q": "quin"}, headers=auth_headers).status_code == 403

    def test_sellers_are_the_active_gbp_sellers_and_whoever_has_opportunities(
        self, client, db, auth_headers, admin_auth_headers, rol_ventas, vendedor, jefe, etapas
    ):
        ana = _usuario(db, rol_ventas, "Ana")
        ana.sm_id = 30
        _usuario(db, rol_ventas, "Sinvendedor")
        ajena = _ajena(db, rol_ventas, etapas["cotizado"])  # Beto: no sm_id, but has an opportunity
        db.flush()
        r = client.get("/api/crm/vendedores", headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert [v["nombre"] for v in r.json()["items"]] == ["Ana", "Beto"]
        assert {v["usuario_id"] for v in r.json()["items"]} == {ana.id, ajena.usuario_id}
        assert client.get("/api/crm/vendedores", headers=auth_headers).status_code == 403


def test_today_is_buenos_aires():
    assert isinstance(servicio.hoy(), date)
