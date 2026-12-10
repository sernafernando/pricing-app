"""Nubimetrics market data in the Pricing MCP (handoffs/nubimetrics-plan.md PR-MCP, owner L5): curated read-only tools
over GET /api/nubimetrics/mercado, cache first (they never ask to refresh), and every failure but a missing permission
or a bad argument answers "Sin datos de mercado" so the model goes on without market data.

The in-process call is replaced by a stand-in answering the endpoint's shape; the endpoint itself (permission, budget,
per-user cap, cache) is covered in tests/routers/test_nubimetrics.py.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.main import app
from app.mcp import loopback, tools

CATALOG = tools.build_catalog(app.openapi())


def _modelo(modelo: str, unidades: int, gtins: list[str]) -> dict:
    return {
        "modelo": modelo,
        "publicaciones": 2,
        "vendedores": 2,
        "unidades": unidades,
        "unidades_por_dia": round(unidades / 38, 2),
        "precio_min": 100.0,
        "precio_max": 120.0,
        "precio_mediana": 110.0,
        "gtins": gtins,
        # The hEX S is ours (the endpoint reads our products by EAN/model); the rest we do not sell.
        "nuestro": {"item_id": 455, "codigo": "691044647308", "descripcion": "ROUTER MIKROTIK HEX S"}
        if modelo == "E60IUGSHEXS2025"
        else None,
    }


def _publicacion(modelo: str, gtin: str | None, unidades: int) -> dict:
    return {
        "titulo": f"Router {modelo}",
        "unidades": unidades,
        "unidades_por_dia": round(unidades / 38, 2),
        "unidades_acumuladas": unidades * 3,
        "precio": 110.0,
        "vendedor": "VENDEDOR",
        "catalogo": False,
        "full": True,
        "envio_gratis": True,
        "marca": "MIKROTIK",
        "modelo": modelo,
        "sku": None,
        "gtin": gtin,
        "categoria": "Routers",
        "categoria_path": "Computación > Redes > Routers",
        "creada": "2025-01-10",
    }


MERCADO = {
    "desde": "2026-11-01",
    "hasta": "2026-12-08",
    "dias": 38,
    "total_publicaciones": 98,
    "publicaciones": [_publicacion("E60IUGSHEXS2025", "4752224009753", 27)]
    + [_publicacion(f"OTRO{i}", None, 20 - i) for i in range(19)]
    + [_publicacion("RB750GR3", "0691044647308", 1)],
    "modelos": [_modelo("E60IUGSHEXS2025", 88, ["4752224009753"]), _modelo("RB750GR3", 30, ["691044647308"])]
    + [_modelo(f"OTRO{i}", 20 - i, []) for i in range(19)],
    "obtenido_en": "2026-12-09T12:00:00Z",
    "aproximado": True,
}


@pytest.fixture()
def endpoint(monkeypatch):
    """The in-process GET answers `state` and records what was asked."""
    calls: list[dict] = []
    state = {"status": 200, "payload": MERCADO}

    async def fake_send(path: str, params: dict, headers: dict) -> tuple[int, bytes]:
        calls.append({"path": path, "params": params})
        return state["status"], json.dumps(state["payload"]).encode()

    monkeypatch.setattr(loopback, "send_request", fake_send)
    return calls, state


def _run(name: str, arguments: dict):
    return asyncio.run(tools.run_tool(CATALOG[name], arguments, "someone", can_see_costs=True))


def test_mercado_buscar_asks_the_mercado_endpoint_and_never_asks_to_refresh(endpoint):
    calls, _ = endpoint
    assert "actualizar" not in CATALOG["mercado_buscar"].input_schema["properties"]
    with pytest.raises(tools.ToolCallError):
        _run("mercado_buscar", {"titulo": "hex s", "actualizar": True})
    _run("mercado_buscar", {"titulo": "hex s", "marca": "MIKROTIK", "categoria": "MLA430901"})
    assert calls == [
        {
            "path": "/api/nubimetrics/mercado",
            "params": {"titulo": "hex s", "marca": "MIKROTIK", "categoria": "MLA430901"},
        }
    ]


def test_mercado_buscar_answers_the_window_and_the_top_models_and_listings_as_approximate(endpoint):
    r = _run("mercado_buscar", {"titulo": "hex s"})
    assert r["aproximado"] is True and "aprox" in r["nota"]
    assert r["ventana"] == {"desde": "2026-11-01", "hasta": "2026-12-08", "dias": 38}
    assert r["total_publicaciones"] == 98
    assert len(r["modelos"]) == 15 and r["modelos"][0]["modelo"] == "E60IUGSHEXS2025"
    assert len(r["publicaciones"]) == 15 and r["publicaciones"][0]["unidades"] == 27
    assert r["obtenido_en"] == "2026-12-09T12:00:00Z"


def test_mercado_buscar_says_which_models_we_sell_and_its_description_tells_the_model_so(endpoint):
    r = _run("mercado_buscar", {"titulo": "hex s"})
    assert r["modelos"][0]["nuestro"]["item_id"] == 455
    assert r["modelos"][1]["nuestro"] is None
    descripcion = CATALOG["mercado_buscar"].spec.description
    assert "`nuestro`" in descripcion and "do not sell" in descripcion


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (503, "Nubimetrics está apagado (lo apagó un administrador); las búsquedas ya hechas siguen disponibles"),
        (503, "Nubimetrics no está configurado"),
        (429, "Llegaste a 10 búsquedas nuevas en Nubimetrics por usuario en esta hora; las búsquedas ya hechas"),
        (429, "Se usó el cupo diario de pedidos a Nubimetrics; las búsquedas ya hechas siguen disponibles"),
        (502, "Nubimetrics no pudo responder la consulta. Probá de nuevo más tarde"),
        (500, None),
    ],
)
@pytest.mark.parametrize("tool", ["mercado_buscar", "mercado_producto"])
def test_every_failure_answers_sin_datos_de_mercado_with_the_reason(endpoint, status, message, tool):
    _, state = endpoint
    state["status"] = status
    state["payload"] = {"error": {"message": message}} if message else {}
    producto = {"ean": "4752224009753"} if tool == "mercado_producto" else {}
    r = _run(tool, {"titulo": "hex s", **producto})
    assert r["mensaje"] == "Sin datos de mercado"
    assert r["motivo"] == (message or "Nubimetrics no respondió")


def test_without_nubimetrics_ver_the_tool_is_denied_not_sin_datos(endpoint):
    _, state = endpoint
    state["status"] = 403
    state["payload"] = {"error": {"message": "No tenés permiso"}}
    with pytest.raises(tools.ToolCallError) as error:
        _run("mercado_buscar", {"titulo": "hex s"})
    assert error.value.status == "denied"


def test_a_bad_argument_is_an_error_the_model_can_fix(endpoint):
    _, state = endpoint
    state["status"] = 422
    state["payload"] = {"error": {"message": "El título tiene que tener al menos 2 caracteres"}}
    with pytest.raises(tools.ToolCallError) as error:
        _run("mercado_buscar", {"titulo": "  x"})
    assert "al menos 2 caracteres" in str(error.value)


@pytest.mark.parametrize(
    ("arguments", "modelos"),
    [
        ({"ean": "4752224009753"}, ["E60IUGSHEXS2025"]),
        # Leading zeros of an EAN-13 / UPC do not matter.
        ({"ean": "0691044647308"}, ["RB750GR3"]),
        ({"modelo": " e60iugshexs 2025 "}, ["E60IUGSHEXS2025"]),
        ({"ean": "0691044647308", "modelo": "E60IUGSHEXS2025"}, ["E60IUGSHEXS2025", "RB750GR3"]),
    ],
)
def test_mercado_producto_keeps_the_models_matching_the_ean_or_the_model(endpoint, arguments, modelos):
    r = _run("mercado_producto", {"titulo": "mikrotik", **arguments})
    assert [m["modelo"] for m in r["coincidencias"]] == modelos
    assert {p["modelo"] for p in r["publicaciones"]} == set(modelos)
    assert r["aproximado"] is True and r["ventana"]["dias"] == 38


def test_mercado_producto_says_when_nothing_matches(endpoint):
    r = _run("mercado_producto", {"titulo": "mikrotik", "ean": "7790000000000"})
    assert r["coincidencias"] == [] and r["publicaciones"] == []
    assert "Ningún modelo" in r["aviso"]
    assert len(r["otros_modelos"]) == 5


def test_mercado_producto_needs_an_ean_or_a_model(endpoint):
    calls, _ = endpoint
    with pytest.raises(tools.ToolCallError):
        _run("mercado_producto", {"titulo": "mikrotik"})
    with pytest.raises(tools.ToolCallError):
        _run("mercado_producto", {"titulo": "mikrotik", "ean": "12AB"})
    assert calls == []
