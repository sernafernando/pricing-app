"""The `mercadopago_transferencias` tool: same permission as the endpoint, asks for the missing report by itself and
says it is being prepared, and the audit row carries no answer."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from app.core.config import settings
from app.main import app
from app.mcp import loopback, mercadopago, tools
from app.models.mcp_oauth import McpToolCall
from app.models.mercadopago import MpInforme
from app.services.mercadopago import cliente, informes
from tests.mcp.conftest import call_tool, connect, tool_text

TOOL = "mercadopago_transferencias"
FECHAS = {"desde": "2026-01-01", "hasta": "2026-01-03"}


@pytest.fixture(autouse=True)
def sin_pagos(monkeypatch):
    monkeypatch.setattr(settings, "ML_USER_ID", "123")
    monkeypatch.setattr(cliente, "_load_token_from_mlwebhook", lambda: {"access_token": "x"})
    transporte = httpx.MockTransport(lambda _r: httpx.Response(200, json={"results": [], "paging": {"total": 0}}))
    monkeypatch.setattr(cliente, "TRANSPORTE", transporte)


def test_without_the_permission_it_is_denied_and_asks_for_nothing(mcp_client, mcp_user, db):
    conn = connect(mcp_client, mcp_user)
    resultado = call_tool(mcp_client, conn.headers, TOOL, FECHAS)
    assert resultado["isError"] is True and "Sin permiso" in tool_text(resultado)
    assert db.query(MpInforme).count() == 0
    assert db.query(McpToolCall).one().status == "denied"


def test_missing_days_are_asked_for_once_and_said_to_be_in_preparation(
    mcp_client, mcp_user, rol_admin, grant_permiso, db
):
    grant_permiso(rol_admin, "mercadopago.ver_transferencias")
    conn = connect(mcp_client, mcp_user)
    for _ in range(2):
        resultado = call_tool(mcp_client, conn.headers, TOOL, FECHAS)
        assert not resultado.get("isError"), tool_text(resultado)
        assert "en preparación" in tool_text(resultado) and "falta pedir" not in tool_text(resultado)
        assert "puede tardar varias horas" in tool_text(resultado) and "pedido el " in tool_text(resultado)
    informe = db.query(MpInforme).one()
    assert informe.pedido_por_id == mcp_user.id
    assert {c.args_summary["desde"] for c in db.query(McpToolCall)} == {"2026-01-01"}


def test_days_held_without_the_columns_are_asked_again_and_it_is_said(
    mcp_client, mcp_user, rol_admin, grant_permiso, db
):
    grant_permiso(rol_admin, "mercadopago.ver_transferencias")
    for dia, columnas in (((1, 3), ["DATE"]), ((5, 5), ["DATE", "PAYOUT_BANK_ACCOUNT_NUMBER"])):
        hecho = datetime(2026, 1, 10, dia[0], tzinfo=UTC)
        db.add(
            MpInforme(
                desde=date(2026, 1, dia[0]),
                hasta=date(2026, 1, dia[1]),
                corte_at=hecho,
                estado="listo",
                columnas=columnas,
                pedido_por_id=mcp_user.id,
                pedido_at=hecho,
                terminado_at=hecho,
            )
        )
    db.commit()
    conn = connect(mcp_client, mcp_user)
    texto = tool_text(call_tool(mcp_client, conn.headers, TOOL, FECHAS))
    assert "Se pidió de nuevo" in texto and "varias horas" in texto and "en unos minutos" not in texto
    assert "Se pidió de nuevo" not in tool_text(call_tool(mcp_client, conn.headers, TOOL, FECHAS))
    assert db.query(MpInforme).count() == 3


def test_a_failure_tells_the_day_and_hour_in_argentina_to_ask_again(
    mcp_client, mcp_user, rol_admin, grant_permiso, db, monkeypatch
):
    grant_permiso(rol_admin, "mercadopago.ver_transferencias")
    momento = datetime(2026, 1, 11, 1, 0, tzinfo=UTC)  # 22:00 of the 10th in Argentina
    monkeypatch.setattr(informes, "ahora", lambda: momento.astimezone(informes.AR))
    corte = datetime(2026, 1, 4, 2, 59, 59, tzinfo=UTC)
    for _ in range(2):
        db.add(
            MpInforme(
                desde=date(2026, 1, 1),
                hasta=date(2026, 1, 3),
                corte_at=corte,
                estado="fallo",
                error="Mercado Pago no hizo el informe",
                pedido_por_id=mcp_user.id,
                pedido_at=momento,
                generado_at=momento,
                terminado_at=momento - timedelta(minutes=30),
            )
        )
    db.commit()
    conn = connect(mcp_client, mcp_user)
    texto = tool_text(call_tool(mcp_client, conn.headers, TOOL, FECHAS))
    assert (
        "Del 01/01 al 03/01 no se pudieron traer las enviadas: Mercado Pago no hizo el informe. "
        "Se puede volver a pedir desde el 10/01 a las 23:30 (hora argentina)."
    ) in texto
    assert "2026-01-10T23:30:00-03:00" in texto and db.query(MpInforme).count() == 2


def test_the_notice_of_one_day_and_of_days_without_their_destination():
    tramo = {"desde": "2026-01-01", "hasta": "2026-01-01", "estado": "listo", "motivo": "X", "reintentar_desde": None}
    assert mercadopago.avisos_de_espera([tramo]) == []
    (aviso,) = mercadopago.avisos_de_espera([{**tramo, "reintentar_desde": "2026-01-10T23:30:00-03:00"}])
    assert aviso.startswith("El 01/01 no se pudieron completar la cuenta de destino y la referencia: X. ")
    assert "asked again" in mercadopago.SPECS[0].description


def test_the_assistant_is_told_when_to_ask_again(monkeypatch):
    monkeypatch.setattr(mercadopago, "ahora", lambda: datetime(2026, 12, 28, 16, 55, tzinfo=informes.AR))
    tramo = {"desde": "2026-11-01", "hasta": "2026-11-04", "estado": "en preparación"}
    (aviso,) = mercadopago.en_preparacion([{**tramo, "pedido_at": "2026-12-28T19:41:00Z"}])
    assert "Del 01/11 al 04/11" in aviso and "pedido el 28/12 a las 16:41" in aviso
    assert "puede tardar varias horas" in aviso and "antes del 28/12 a las 19:41" in aviso
    (aviso,) = mercadopago.en_preparacion([{**tramo, "pedido_at": "2026-12-28T12:00:00Z"}])  # over 3 hours ago
    assert "antes del 28/12 a las 17:55" in aviso
    (aviso,) = mercadopago.en_preparacion([{**tramo, "pedido_at": None}])  # already made: only being read
    assert "varias horas" not in aviso and "unos minutos" in aviso
    assert mercadopago.en_preparacion([{**tramo, "estado": "listo", "pedido_at": None}]) == []
    assert "Do NOT call again" in mercadopago.SPECS[0].description


def test_only_received_never_asks_for_a_report(mcp_client, mcp_user, rol_admin, grant_permiso, db):
    grant_permiso(rol_admin, "mercadopago.ver_transferencias")
    conn = connect(mcp_client, mcp_user)
    call_tool(mcp_client, conn.headers, TOOL, {**FECHAS, "sentido": "recibidas"})
    assert db.query(MpInforme).count() == 0


def test_over_the_limit_it_answers_what_there_is_and_why(
    mcp_client, mcp_user, rol_admin, grant_permiso, db, monkeypatch
):
    grant_permiso(rol_admin, "mercadopago.ver_transferencias")
    monkeypatch.setattr(settings, "MP_REPORTS_PER_USER_PER_DAY", 0)
    conn = connect(mcp_client, mcp_user)
    resultado = call_tool(mcp_client, conn.headers, TOOL, FECHAS)
    assert not resultado.get("isError") and "No se pidió el informe" in tool_text(resultado)
    assert db.query(MpInforme).count() == 0


def test_the_tool_pages_like_the_rest_and_only_that_post_is_open():
    esquema = tools.build_catalog(app.openapi())[TOOL].input_schema
    assert esquema["properties"]["limit"]["maximum"] == tools.MAX_PAGE
    assert loopback.write_allowed("POST", "/api/mercadopago/informes")
    assert not loopback.write_allowed("POST", "/api/mercadopago/informes/config")
