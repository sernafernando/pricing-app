"""MCP `metricas_board_cliente_llamadas`: a read-only proxy of /ml-metricas/board/clientes/llamadas, answered by the REAL
endpoint in process as the connected user, so the app's own permission gates and PM scope apply (anura-etapa1 S3, S6).
No phone number reaches the tool's answer."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.models.anura import AnuraLlamada
from app.models.tb_customer import TBCustomer
from app.routers import ml_metricas
from tests.mcp.conftest import call_tool, connect, tool_text

TOOL = "metricas_board_cliente_llamadas"
ARGS = {"canal": "fuera", "cliente": "c:100"}


@pytest.fixture()
def cliente_con_llamada(db):
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_phone1="11 2345-6789"))
    db.add(
        AnuraLlamada(
            anura_id=1,
            fecha=datetime(2026, 12, 2, 13, 0, tzinfo=UTC),
            direccion="IN",
            numero_externo="1123456789",
            estado="ANSWERED",
            duracion_seg=125,
            segundos_facturados=120,
            grabada=True,
        )
    )
    db.flush()


@pytest.mark.usefixtures("cliente_con_llamada")
def test_without_the_clientes_view_permission_the_app_denies_it(mcp_client, mcp_user):
    conn = connect(mcp_client, mcp_user)
    result = call_tool(mcp_client, conn.headers, TOOL, ARGS)
    assert result["isError"] is True
    assert "Sin permiso" in tool_text(result)


@pytest.mark.usefixtures("cliente_con_llamada")
def test_with_the_permission_it_reads_the_customer_calls(mcp_client, mcp_user, rol_admin, grant_permiso):
    grant_permiso(rol_admin, "ventas_fuera.ver_metricas_pdf")
    grant_permiso(rol_admin, "ventas_fuera.ver_todos_vendedores")
    conn = connect(mcp_client, mcp_user)

    result = call_tool(mcp_client, conn.headers, TOOL, ARGS)

    assert result["isError"] is False, tool_text(result)
    data = json.loads(tool_text(result))
    assert [(c["duracion_seg"], c["grabada"]) for c in data["llamadas"]] == [(125, True)]
    assert "1123456789" not in tool_text(result)


@pytest.mark.usefixtures("cliente_con_llamada")
def test_a_user_without_brands_still_gets_the_calls(mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch):
    """The Clientes view is por fuera's: the brand scope (ML's) never hides a customer's calls (owner 09/12)."""
    grant_permiso(rol_admin, "ventas_fuera.ver_metricas_pdf")
    grant_permiso(rol_admin, "ventas_fuera.ver_todos_vendedores")
    monkeypatch.setattr(ml_metricas, "_scope_pairs", lambda db, user: [])
    conn = connect(mcp_client, mcp_user)

    result = call_tool(mcp_client, conn.headers, TOOL, ARGS)

    assert result["isError"] is False, tool_text(result)
    assert [c["duracion_seg"] for c in json.loads(tool_text(result))["llamadas"]] == [125]
