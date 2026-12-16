"""Seriales: traza and buyer messages ask the backend for the screen's permission (security, same class as #2742).

Before, these endpoints only required a login; the screen permission was checked only by the frontend route
(App.jsx: `/traza` → `traza.ver`, `/rma` and `/claims` → `rma.ver`), so any logged-in user could read customers'
serial history, invoices and ML buyers' messages by calling the API. Each endpoint now asks for the permission of
every screen that calls it (any-of), so no current user loses access:

- Traza (`traza.ver`) calls every traza endpoint and, through `TrazaViewer` → `ClaimCards`, the messages ones.
- RMA (`rma.ver`): `ModalRma` looks a serial up (`/traza/{serial}`, `/traza/ml/{id}`) and shows `ClaimCards`;
  the Claims dashboard (`rma.ver`) shows `ClaimCards` too.

The ML attachment proxies stay without login: they only serve URLs signed by these (now gated) messages endpoints.
Invented data; ML is never called.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.routers.seriales_messages as seriales_messages

TRAZA, RMA = "traza.ver", "rma.ver"

ENDPOINTS = [
    ("/api/seriales/traza/SN-INVENTADO-1", [TRAZA, RMA]),
    ("/api/seriales/traza/ml/2000000000001", [TRAZA, RMA]),
    ("/api/seriales/traza/factura?tipo=FV&punto_venta=1&nro_documento=00000001", [TRAZA]),
    ("/api/seriales/traza/factura-detalle/123", [TRAZA]),
    ("/api/seriales/traza/cliente/123", [TRAZA]),
    ("/api/seriales/traza/cliente-dni/20111111112", [TRAZA]),
    ("/api/seriales/traza/cliente-ml/COMPRADOR_INVENTADO", [TRAZA]),
    ("/api/seriales/claims/5000000001/messages", [RMA, TRAZA]),
    ("/api/seriales/orders/2000000000001/messages", [RMA, TRAZA]),
]


class _SinML:
    """httpx.Client stand-in: ML is down, so the messages endpoints answer from what is stored."""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        raise RuntimeError("ML is never called in tests")

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def sin_ml(monkeypatch):
    monkeypatch.setattr(seriales_messages.httpx, "Client", _SinML)


@pytest.mark.parametrize("url", [u for u, _ in ENDPOINTS])
def test_a_logged_in_user_without_the_screen_permission_gets_403(client, auth_headers, url):
    r = client.get(url, headers=auth_headers)
    assert r.status_code == 403, (url, r.status_code, r.text[:200])


@pytest.mark.parametrize("url, permiso", [(u, p) for u, permisos in ENDPOINTS for p in permisos])
def test_each_screen_that_calls_it_keeps_access(client, auth_headers, rol_ventas, grant_permiso, url, permiso):
    grant_permiso(rol_ventas, permiso)
    # Some handlers run Postgres-only SQL: on SQLite they may fail after the gate, which is not what is checked here.
    sin_excepciones = TestClient(client.app, raise_server_exceptions=False)
    r = sin_excepciones.get(url, headers=auth_headers)
    assert r.status_code != 403, (url, permiso, r.text[:200])
