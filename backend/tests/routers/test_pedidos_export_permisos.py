"""Pedidos pendientes (export): the `/pedidos-simple` and `/pedidos-local` routes only asked for a login; they now ask
for the permission of the only screen that calls them (security, same class as #2742).

Callers: the Export tab of /pedidos-preparacion (`TabPedidosExport.jsx`; the route asks `ordenes.ver_preparacion`, the
tab `pedidos.ver_pendientes`) reads the orders, totals, filters and Envíos Flex, syncs, edits bultos / domicilio and the
shipping address override, and downloads the ZPL labels. The MCP reads (`lectura.py`, `_EXPORT`) ask the same
`pedidos.ver_pendientes`. No script, worker or cron calls them over HTTP. The writes have no permission of their own:
they take the tab's (flagged in the PR).

The allowed side, with a real 200, is in `test_pedidos_export_permisos_postgres.py`."""

from __future__ import annotations

import pytest

from app.api.endpoints.pedidos_export_simple import PERMISO_PEDIDOS_PENDIENTES
from app.main import app

SOH = 990101

# (method, url, json body). `{soh}` is a seeded order on Postgres.
ENDPOINTS: list[tuple[str, str, dict | None]] = [
    ("GET", "/api/pedidos-simple", None),
    ("GET", "/api/pedidos-simple/estadisticas", None),
    ("GET", "/api/pedidos-simple/usuarios-disponibles", None),
    ("GET", "/api/pedidos-simple/provincias-disponibles", None),
    ("PUT", "/api/pedidos-simple/{soh}/bultos-domicilio?num_bultos=2", None),
    ("PUT", "/api/pedidos-simple/{soh}/override-shipping", {"direccion": "Calle Inventada 123"}),
    ("DELETE", "/api/pedidos-simple/{soh}/override-shipping", None),
    ("GET", "/api/pedidos-simple/{soh}/etiqueta-zpl", None),
    ("GET", "/api/pedidos-local?ssos_id=20", None),
    ("GET", "/api/pedidos-local/usuarios-disponibles", None),
    ("GET", "/api/pedidos-local/provincias-disponibles", None),
    ("POST", "/api/pedidos-local/envios-flex", {"soh_ids": ["{soh}"]}),
    ("GET", "/api/pedidos-local/estadisticas", None),
    ("POST", "/api/pedidos-local/sincronizar", None),
]


def llamar(client, headers, metodo: str, url: str, body: dict | None, soh: int):
    if body is not None:
        body = {k: ([soh] if v == ["{soh}"] else v) for k, v in body.items()}
    return client.request(metodo, url.format(soh=soh), json=body, headers=headers)


@pytest.mark.parametrize("metodo, url, body", ENDPOINTS)
def test_a_user_without_the_tab_permission_gets_403(client, auth_headers, metodo, url, body):
    r = llamar(client, auth_headers, metodo, url, body, SOH)
    assert r.status_code == 403, (metodo, url, r.status_code, r.text[:200])
    assert r.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"


def test_the_dead_sync_of_pedidos_simple_is_gone():
    """It called its own API without a token and always answered 500; the tab syncs with `/pedidos-local/sincronizar`."""
    rutas = app.openapi()["paths"]
    assert "post" in rutas["/api/pedidos-local/sincronizar"]
    assert "/api/pedidos-simple/sincronizar" not in rutas


def test_the_gate_is_the_tab_permission():
    assert PERMISO_PEDIDOS_PENDIENTES == "pedidos.ver_pendientes"
