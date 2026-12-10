"""MCP `metricas_board_cliente_llamadas`: a read-only proxy of /ml-metricas/board/clientes/llamadas, answered by the REAL
endpoint in process as the connected user, so the app's own permission gates and PM scope apply (anura-etapa1 S3, S6).
No phone number reaches the tool's answer."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.models.anura import AnuraLlamada
from app.models.tb_customer import TBCustomer
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappPhone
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


@pytest.mark.usefixtures("cliente_con_llamada")
def test_a_familiar_chat_is_never_the_customer_last_contact(db, mcp_client, mcp_user, rol_admin, grant_permiso):
    """A familiar chat is seen only by its line's owner (handoffs/whatsapp-familiar-plan.md #22): its last message,
    newer than the call, is not the customer's last contact the tool answers. Invented number. (The SQL filter
    itself is pinned on Postgres in test_whatsapp_familiares_postgres; this pins the tool's path to it.)"""
    linea = WhatsappPhone(session="Vendedor_Prueba", label="Vendedor", owner_usuario_id=mcp_user.id)
    db.add(linea)
    db.flush()
    db.add(
        WhatsappChat(
            phone_id=linea.id,
            chat_key="5491123456789@c.us",
            jid="5491123456789@c.us",
            peer_phone="5491123456789",
            is_group=False,
            last_message_at=datetime(2026, 12, 5, 13, 0, tzinfo=UTC),
        )
    )
    db.add(WhatsappFamiliar(phone_id=linea.id, numero="5491123456789"))
    db.flush()
    grant_permiso(rol_admin, "ventas_fuera.ver_metricas_pdf")
    grant_permiso(rol_admin, "ventas_fuera.ver_todos_vendedores")
    conn = connect(mcp_client, mcp_user)

    result = call_tool(mcp_client, conn.headers, TOOL, ARGS)

    assert result["isError"] is False, tool_text(result)
    data = json.loads(tool_text(result))
    assert (data["ultimo_contacto_canal"], data["ultimo_contacto"][:10]) == ("llamada", "2026-12-02")
