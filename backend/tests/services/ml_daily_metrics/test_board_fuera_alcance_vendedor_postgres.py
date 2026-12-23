"""metricas-vendedor-scope S2 (verbatim): "Each seller sees ONLY their own metrics. A Pricing user linked to a GBP
seller (#2461 usuarios.sm_id) who lacks the "see all sellers" permission is forced, on the backend, to their own
sm_id. The filter shows only themselves. Totals, exports, the "Por vendedor" view, clients and the MCP all follow the
same scope. A user without the permission and without a linked seller sees nothing (empty state with an
explanation), never everything."

Documents store the salesperson as GBP prints it (cut to 12 characters); the user's seller is its company-1
`tb_salesman` row: a stored name is theirs when it is the start of their name and of no other seller's. Real Postgres
through the HTTP API. Every name, customer and amount here is INVENTED."""

# ruff: noqa: F811 -- the fixtures imported below are pytest parameters of the tests
from __future__ import annotations

import csv
import io
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.api.deps import get_current_user
from tests.services.ml_daily_metrics.test_board_canal_postgres import (  # noqa: F401 -- fixtures
    PERMISOS,
    URL,
    _client,
    _env,
    _get,
    client,
    conn,
    db,
    fuera_engine,
)
from tests.services.ml_daily_metrics.test_board_fuera_clientes_postgres import mirror_tables  # noqa: F401 -- fixture
from tests.services.ml_daily_metrics.test_board_fuera_vendedores_postgres import DOS, _seed

pytestmark = pytest.mark.postgres

TODOS = "ventas_fuera.ver_todos_vendedores"
SIN_LINK = "Tu usuario no tiene un vendedor de GBP vinculado (Admin > Usuarios)"


# Incident 11/12 A4: a row shows its seller by the GBP salesman's name (the stored PDF name is the start of it); the
# seller scope still matches the stored name.
UNO_GBP, DOS_GBP = "Vendedor Uno Ejemplo", "Vendedor Dos Ejemplo"


def _salesmen(db, *nombres: tuple[int, str]) -> None:
    for sm_id, nombre in nombres:
        db.execute(
            text("INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, :id, :n)"), {"id": sm_id, "n": nombre}
        )
    # A seller of another company never counts.
    db.execute(text("INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (2, 1, 'Vendedor Dos Otra Empresa')"))
    db.flush()


def _vendedor(conn, monkeypatch, sm_id, permisos=PERMISOS - {TODOS}):
    c = _client(conn, monkeypatch, permisos)
    c.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=7, es_superadmin=False, activo=True, sm_id=sm_id, _permisos_cache=set(permisos)
    )
    return c


def _nombres(body: dict) -> set:
    return {row["vendedor"] for row in body["rows"]}


def test_a_linked_seller_sees_only_their_own_sales_everywhere(conn, db, monkeypatch):
    _seed(db)
    _salesmen(db, (1, "Vendedor Uno Ejemplo"), (2, "Vendedor Dos Ejemplo"))
    c = _vendedor(conn, monkeypatch, 1)

    board = _get(c, canal="fuera")
    resumen = _get(c, f"{URL}/vendedores", canal="fuera")
    otro = _get(c, f"{URL}/vendedores", canal="fuera", vendedores=DOS)
    export = c.get(f"{URL}/export", params={"canal": "fuera", "group_by": "product"})

    assert board["facets"]["vendedores"] == [UNO_GBP]
    assert set(board["facets"]["vendedor_documentos"]) == {UNO_GBP}
    assert _nombres(resumen) == {UNO_GBP} and resumen["total"]["operaciones"] == 2
    assert otro["rows"] == [] and otro["total"]["operaciones"] == 0
    assert export.status_code == 200, export.text
    assert DOS not in export.text
    rows = list(csv.reader(io.StringIO(export.text.lstrip("﻿")), delimiter=";"))
    assert len(rows) > 1


def test_the_find_of_a_linked_seller_answers_their_own_board_positions(conn, db, monkeypatch):
    """buscar-en-tabla: the find reads the seller's own board (their sales only), so each row is found at the index
    their board shows it, and nothing beyond it."""
    _seed(db)
    _salesmen(db, (1, "Vendedor Uno Ejemplo"), (2, "Vendedor Dos Ejemplo"))
    c = _vendedor(conn, monkeypatch, 1)
    rows = _get(c, canal="fuera", group_by="product")["rows"]
    assert rows

    for index, row in enumerate(rows):
        body = _get(c, f"{URL}/find", canal="fuera", group_by="product", find=row["title"])
        assert {"index": index, "key": row["key"]} in body["matches"]
        assert all(rows[m["index"]]["key"] == m["key"] for m in body["matches"])


def test_the_clients_view_follows_the_same_scope(conn, db, monkeypatch):
    _seed(db)
    _salesmen(db, (1, "Vendedor Uno Ejemplo"), (2, "Vendedor Dos Ejemplo"))
    c = _vendedor(conn, monkeypatch, 2)
    resp = c.get(f"{URL}/clientes", params={"canal": "fuera"})
    assert resp.status_code == 200, resp.text
    rows = resp.json()["rows"]
    # Vendedor Dos sold to customers 100 and 200; Vendedor Uno's sales to 100 are not counted.
    assert {row["nombre"] for row in rows} == {"CLIENTE A", "CLIENTE B"}
    assert {v for row in rows for v in row["vendedores"]} == {DOS_GBP}


@pytest.mark.parametrize("endpoint", [URL, f"{URL}/vendedores", f"{URL}/export"])
def test_without_a_linked_seller_nothing_is_shown(conn, db, monkeypatch, endpoint):
    _seed(db)
    resp = _vendedor(conn, monkeypatch, None).get(endpoint, params={"canal": "fuera"})
    assert resp.status_code == 403
    assert SIN_LINK in resp.text


def test_a_stored_name_that_starts_two_sellers_names_is_nobodys(conn, db, monkeypatch):
    """Fail closed: "Vendedor Uno" starts both names, so it is not the user's (the board is empty, never everyone's)."""
    _seed(db)
    _salesmen(db, (1, "Vendedor Uno Ejemplo"), (3, "Vendedor Uno Bis"))
    body = _get(_vendedor(conn, monkeypatch, 1), f"{URL}/vendedores", canal="fuera")
    assert body["rows"] == [] and body["total"]["operaciones"] == 0


def test_the_ml_channel_and_the_see_all_permission_are_not_scoped(conn, db, monkeypatch):
    _seed(db)
    _salesmen(db, (1, "Vendedor Uno Ejemplo"), (2, "Vendedor Dos Ejemplo"))
    assert _vendedor(conn, monkeypatch, None).get(URL, params={"canal": "ml"}).status_code == 200
    todos = _get(_vendedor(conn, monkeypatch, 1, PERMISOS), f"{URL}/vendedores", canal="fuera")
    assert _nombres(todos) == {UNO_GBP, DOS_GBP}


def _llamadas_de_cualquiera(monkeypatch) -> None:
    """Every customer "has" one recorded call: what decides the answer is only whether the user may see the customer."""
    from datetime import datetime

    from app.routers import ml_metricas
    from app.services.anura import reproduccion
    from app.services.anura.contacto_cliente import ContactoCliente, Llamada

    llamada = Llamada(
        anura_id=1,
        fecha=datetime(2026, 9, 20, 10, 0),
        entrante=False,
        atendida=True,
        duracion_seg=60,
        quien="X",
        grabada=True,
        suelta=False,
    )
    monkeypatch.setattr(ml_metricas.contacto_cliente, "contacto", lambda db, cust_id, hoy: ContactoCliente([llamada]))
    monkeypatch.setattr(ml_metricas.contacto_cliente, "llamada_grabada", lambda db, cust_id, anura_id: True)
    monkeypatch.setattr(reproduccion.acceso, "configurado", lambda: False)


def test_a_seller_reads_the_calls_and_recordings_only_of_their_own_customers(conn, db, monkeypatch):
    """Customer 200 bought only from Vendedor Dos: Vendedor Uno never gets its calls nor its recordings (customer 100
    bought from both, so it is Uno's too). The MCP's metricas_board_cliente_llamadas reads this endpoint."""
    _seed(db)
    _salesmen(db, (1, "Vendedor Uno Ejemplo"), (2, "Vendedor Dos Ejemplo"))
    _llamadas_de_cualquiera(monkeypatch)
    c = _vendedor(conn, monkeypatch, 1, PERMISOS - {TODOS} | {"clientes.escuchar_llamadas"})

    def llamadas(cliente: str) -> list:
        resp = c.get(f"{URL}/clientes/llamadas", params={"canal": "fuera", "cliente": cliente})
        assert resp.status_code == 200, resp.text
        return resp.json()["llamadas"]

    def grabacion(cliente: str) -> int:
        return c.get(f"{URL}/clientes/llamadas/1/grabacion", params={"canal": "fuera", "cliente": cliente}).status_code

    assert len(llamadas("c:100")) == 1 and llamadas("c:200") == []
    # 503: visible, and then Anura is not configured here; 404: not this seller's customer.
    assert (grabacion("c:100"), grabacion("c:200")) == (503, 404)
