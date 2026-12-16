"""Clientes and cuentas corrientes endpoints ask the backend for the permission the web uses, not only a login.

Before, only the frontend route gated /clientes (clientes.ver) and /cuentas-corrientes (reportes.ver_cuentas_corrientes):
any logged-in user could call the APIs directly. Screens that legitimately call a Clientes endpoint with another
permission keep access through that permission (any-of): the manual shipment forms of Envíos Flex
(envios_flex.subir_etiquetas) and Pedidos (pedidos.crear_envio_flex), the remito manual (documentos.imprimir) and the
Admin GBP WS sellers panel (gbp.ws_vendedores). Editing a customer's main data (the card's Editar) asks clientes.editar,
seeded wherever clientes.ver was granted (migration 20270153)."""

from __future__ import annotations

import pytest

from app.models.tb_customer import TBCustomer

CLIENTES = "clientes.ver"
CTAS_CTES = "reportes.ver_cuentas_corrientes"

# (method, path, kwargs) -> the permissions that open it (any of them).
ENDPOINTS = [
    ("get", "/api/clientes", {}, (CLIENTES,)),
    ("get", "/api/clientes/campos-disponibles", {}, (CLIENTES,)),
    (
        "get",
        "/api/clientes/101",
        {"params": {"comp_id": 1}},
        (CLIENTES, "envios_flex.subir_etiquetas", "pedidos.crear_envio_flex", "documentos.imprimir"),
    ),
    ("get", "/api/clientes/filtros/provincias", {}, (CLIENTES,)),
    ("get", "/api/clientes/filtros/condiciones-fiscales", {}, (CLIENTES,)),
    (
        "get",
        "/api/clientes/filtros/sucursales",
        {},
        (CLIENTES, "envios_flex.subir_etiquetas", "pedidos.crear_envio_flex"),
    ),
    ("get", "/api/clientes/filtros/vendedores", {}, (CLIENTES, "gbp.ws_vendedores")),
    ("post", "/api/clientes/exportar", {"json": {"campos": ["cust_id"]}}, (CLIENTES,)),
    (
        "patch",
        "/api/clientes/101",
        {"params": {"comp_id": 1}, "json": {"cust_city": "Rosario"}},
        ("clientes.editar",),
    ),
    ("get", "/api/cuentas-corrientes/sucursales", {}, (CTAS_CTES,)),
    ("get", "/api/cuentas-corrientes/proveedores", {}, (CTAS_CTES,)),
    ("get", "/api/cuentas-corrientes/clientes", {}, (CTAS_CTES,)),
    ("get", "/api/cuentas-corrientes/exportar", {"params": {"tipo": "clientes"}}, (CTAS_CTES,)),
    ("post", "/api/cuentas-corrientes/sync", {"params": {"tipo": "clientes"}}, (CTAS_CTES,)),
]
_IDS = [f"{m} {p}" for m, p, _, _ in ENDPOINTS]


@pytest.fixture(autouse=True)
def _sin_erp(monkeypatch):
    """The sync calls the ERP (gbp-parser) live: an empty export stands in for it."""
    from app.api.endpoints import cuentas_corrientes

    async def _vacio(export_id: int) -> list[dict]:
        return []

    monkeypatch.setattr(cuentas_corrientes, "_fetch_from_erp", _vacio)


@pytest.fixture()
def cliente(db):
    db.add(TBCustomer(comp_id=1, cust_id=101, cust_name="FERRETERIA UNO", cust_city="Springfield"))
    db.flush()


def _call(client, headers, method, path, kwargs):
    return getattr(client, method)(path, headers=headers, **kwargs)


@pytest.mark.parametrize(("method", "path", "kwargs", "permisos"), ENDPOINTS, ids=_IDS)
def test_a_logged_in_user_without_the_screen_permission_is_denied(
    client, auth_headers, cliente, method, path, kwargs, permisos
):
    r = _call(client, auth_headers, method, path, kwargs)

    assert r.status_code == 403, r.text


@pytest.mark.parametrize(
    ("method", "path", "kwargs", "permiso"),
    [(m, p, k, c) for m, p, k, cs in ENDPOINTS for c in cs],
    ids=[f"{m} {p} {c}" for m, p, _, cs in ENDPOINTS for c in cs],
)
def test_each_screen_that_calls_the_endpoint_still_opens_it(
    client, auth_headers, active_user, rol_ventas, grant_permiso, cliente, method, path, kwargs, permiso
):
    grant_permiso(rol_ventas, permiso)

    r = _call(client, auth_headers, method, path, kwargs)

    assert r.status_code not in (401, 403), r.text
