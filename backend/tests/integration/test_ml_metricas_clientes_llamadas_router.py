"""`GET /ml-metricas/board/clientes/llamadas` (anura-etapa1 S3, S6): a customer's calls and last contact for the
customer detail of the Clientes view, behind the same permission as that view. No number or name in the answer."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models.anura import AnuraLlamada
from app.models.tb_customer import TBCustomer
from app.routers import ml_metricas
from tests.integration.test_ml_metricas_board_router import _grant

URL = "/api/ml-metricas/board/clientes/llamadas"
FUERA = "ventas_fuera.ver_metricas_pdf"
# Every salesperson's customers (metricas-vendedor-scope S2); the seller scope has its own tests.
TODOS = "ventas_fuera.ver_todos_vendedores"


@pytest.fixture()
def cliente_con_llamada(db):
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_phone1="11 2345-6789"))
    db.add(
        AnuraLlamada(
            anura_id=1,
            fecha=datetime(2026, 12, 2, 13, 0, tzinfo=UTC),
            direccion="OUT",
            numero_externo="1123456789",
            estado="ANSWERED",
            duracion_seg=125,
            segundos_facturados=120,
            cuenta_nombre="Interno 201",
            grabada=True,
        )
    )
    db.flush()


@pytest.mark.usefixtures("cliente_con_llamada")
def test_without_the_clientes_view_permission_is_403(client, admin_auth_headers):
    resp = client.get(URL, params={"canal": "fuera", "cliente": "c:100"}, headers=admin_auth_headers)
    assert resp.status_code == 403


@pytest.mark.usefixtures("cliente_con_llamada")
@pytest.mark.parametrize("params", [{"cliente": "c:100"}, {"canal": "ml", "cliente": "c:100"}])
def test_the_ml_permission_alone_never_reads_calls(client, admin_auth_headers, db, rol_admin, params):
    # The Clientes view is por fuera only: without canal (defaults to ml) or with canal=ml, a user holding only
    # ml_metricas.ver must not read any customer's calls.
    _grant(db, rol_admin, "ml_metricas.ver")
    resp = client.get(URL, params=params, headers=admin_auth_headers)
    assert resp.status_code == 422
    assert "llamadas" not in resp.json()


@pytest.mark.usefixtures("cliente_con_llamada")
@pytest.mark.parametrize("canal", ["fuera", "todo"])
def test_tplink_solo_never_reads_calls(client, admin_auth_headers, db, rol_admin, canal):
    # Like the Clientes view: tplink.solo is 403 on por fuera even with the fuera permission.
    _grant(db, rol_admin, FUERA, TODOS, "ml_metricas.ver", "tplink.solo")
    db.commit()
    resp = client.get(URL, params={"canal": canal, "cliente": "c:100"}, headers=admin_auth_headers)
    assert resp.status_code == 403
    assert "tplink.solo" in resp.text


@pytest.mark.usefixtures("cliente_con_llamada")
def test_the_calls_and_last_contact_of_a_customer(client, admin_auth_headers, db, rol_admin, monkeypatch):
    _grant(db, rol_admin, FUERA, TODOS)
    monkeypatch.setattr(ml_metricas, "_hoy_contacto", lambda: datetime(2026, 12, 5).date())

    resp = client.get(URL, params={"canal": "fuera", "cliente": "c:100"}, headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["llamadas"] == [
        {
            "anura_id": 1,
            "fecha": "2026-12-02T13:00:00Z",
            "entrante": False,
            "atendida": True,
            "duracion_seg": 125,
            "cuenta": "Interno 201",
            "grabada": True,
        }
    ]
    assert body["ultimo_contacto"] == "2026-12-02T13:00:00Z"
    assert (body["ultimo_contacto_canal"], body["dias_sin_contacto"]) == ("llamada", 3)
    assert "1123456789" not in resp.text


VACIO = {"llamadas": [], "ultimo_contacto": None, "ultimo_contacto_canal": None, "dias_sin_contacto": None}


@pytest.mark.usefixtures("cliente_con_llamada")
def test_a_pm_without_the_customer_in_scope_sees_no_calls(client, admin_auth_headers, db, rol_admin, monkeypatch):
    # Same PM visibility as /board/clientes/compras: a scoped PM whose brands the customer never bought sees nothing.
    _grant(db, rol_admin, FUERA, TODOS)
    monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda db, user: [("MARCAX", "CATX")])
    vistos: list = []

    def compras(self, cliente):
        vistos.append((cliente, self.scope_pairs, self.f.date_from))
        return []

    monkeypatch.setattr(ml_metricas.board.Board, "fuera_compras_cliente", compras)

    resp = client.get(URL, params={"canal": "fuera", "cliente": "c:100"}, headers=admin_auth_headers)

    assert resp.status_code == 200
    assert resp.json() == VACIO
    # Asked over the whole history, with the caller's scope.
    assert vistos == [("c:100", [("MARCAX", "CATX")], ml_metricas.HISTORIA_CONTACTO_DESDE)]


@pytest.mark.usefixtures("cliente_con_llamada")
def test_a_pm_with_an_empty_scope_sees_no_calls(client, admin_auth_headers, db, rol_admin, monkeypatch):
    # The real Board query over the whole history, failing closed on an empty scope.
    _grant(db, rol_admin, FUERA, TODOS)
    monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda db, user: [])
    resp = client.get(URL, params={"canal": "fuera", "cliente": "c:100"}, headers=admin_auth_headers)
    assert resp.status_code == 200
    assert resp.json() == VACIO


@pytest.mark.usefixtures("cliente_con_llamada")
def test_a_pm_with_the_customer_in_scope_sees_its_calls(client, admin_auth_headers, db, rol_admin, monkeypatch):
    _grant(db, rol_admin, FUERA, TODOS)
    monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda db, user: [("MARCAX", "CATX")])
    monkeypatch.setattr(ml_metricas.board.Board, "fuera_compras_cliente", lambda self, cliente: [object()])

    resp = client.get(URL, params={"canal": "fuera", "cliente": "c:100"}, headers=admin_auth_headers)

    assert resp.status_code == 200
    assert [c["duracion_seg"] for c in resp.json()["llamadas"]] == [125]


@pytest.mark.parametrize("cliente", ["n:CONSUMIDOR", "c:abc"])
def test_a_customer_without_a_gbp_code_has_no_calls(client, admin_auth_headers, db, rol_admin, cliente):
    _grant(db, rol_admin, FUERA, TODOS)
    resp = client.get(URL, params={"canal": "fuera", "cliente": cliente}, headers=admin_auth_headers)
    assert resp.status_code == 200
    assert resp.json() == {
        "llamadas": [],
        "ultimo_contacto": None,
        "ultimo_contacto_canal": None,
        "dias_sin_contacto": None,
    }
