"""The old ML dashboard's endpoints answer only with its screen permission (metricas-vendedor-scope, 09/12).

`/dashboard-ml/*`, `/ventas-ml/*` and `/rentabilidad*` were the API of the old Métricas ML screen
(`/dashboard-metricas-ml`, gated by `ventas_ml.ver_dashboard`, and its Rentabilidad tab). They asked only for a
login: the brand scope (`pm_scope`) was their only bound, so granting `ventas_ml.ver_todas_marcas` to a role (the
sellers, 09/12) opened every brand's sales, costs and profit to anyone of it calling the API directly.

Each endpoint now asks for the screen's permission, `ventas_ml.ver_dashboard`. Two exceptions:
- `/dashboard-ml/metricas-generales` also feeds the navbar's "facturado hoy", a link to Métricas ML: it takes
  either permission that opens Métricas ML (`ml_metricas.ver` or `ventas_ml.ver_dashboard`, `puedeVerMl`).
- `POST /ventas-ml/sync` writes (it syncs sales from ML): `admin.sincronizar`.
"""

from __future__ import annotations

import pytest

DASHBOARD = "ventas_ml.ver_dashboard"
VER_ML = "ml_metricas.ver"
SINCRONIZAR = "admin.sincronizar"

PERIODO = {"fecha_desde": "2026-11-01", "fecha_hasta": "2026-11-30"}
PERIODO_VENTAS = {"from_date": "2026-11-01", "to_date": "2026-11-30"}

# (path, params) of every GET that only the screen permission opens.
GETS_DASHBOARD = [
    ("/api/dashboard-ml/por-marca", PERIODO),
    ("/api/dashboard-ml/por-categoria", PERIODO),
    ("/api/dashboard-ml/por-logistica", PERIODO),
    ("/api/dashboard-ml/por-dia", PERIODO),
    ("/api/dashboard-ml/top-productos", PERIODO),
    ("/api/dashboard-ml/marcas-disponibles", PERIODO),
    ("/api/dashboard-ml/categorias-disponibles", PERIODO),
    ("/api/dashboard-ml/mis-marcas", {}),
    ("/api/ventas-ml", {}),
    ("/api/ventas-ml/stats", {}),
    ("/api/ventas-ml/top-productos", {}),
    ("/api/ventas-ml/por-marca", {}),
    ("/api/ventas-ml/detalladas", {}),
    ("/api/ventas-ml/operaciones-con-metricas", PERIODO_VENTAS),
    ("/api/ventas-ml/exportar-operaciones", PERIODO_VENTAS),
    ("/api/rentabilidad", PERIODO),
    ("/api/rentabilidad/filtros", PERIODO),
    ("/api/rentabilidad/buscar-productos", {**PERIODO, "q": "abc"}),
]
GENERALES = "/api/dashboard-ml/metricas-generales"


@pytest.mark.parametrize(("path", "params"), GETS_DASHBOARD, ids=[path for path, _ in GETS_DASHBOARD])
def test_get_without_the_screen_permission_is_403(client, auth_headers, path, params) -> None:
    resp = client.get(path, params=params, headers=auth_headers)

    assert resp.status_code == 403, resp.text
    assert DASHBOARD in resp.text


# Their SQL is Postgres-only (the test client runs on SQLite): here they only prove the gate lets the request
# through; their 200 is the `_postgres` suites' (metricas_ml_legacy).
SOLO_POSTGRES = {
    "/api/dashboard-ml/por-dia",
    "/api/ventas-ml/operaciones-con-metricas",
    "/api/ventas-ml/exportar-operaciones",
}
GETS_SQLITE = [(path, params) for path, params in GETS_DASHBOARD if path not in SOLO_POSTGRES]
GETS_POSTGRES = [(path, params) for path, params in GETS_DASHBOARD if path in SOLO_POSTGRES]


@pytest.mark.parametrize(("path", "params"), GETS_SQLITE, ids=[path for path, _ in GETS_SQLITE])
def test_get_with_the_screen_permission_is_200(client, auth_headers, rol_ventas, grant_permiso, path, params) -> None:
    grant_permiso(rol_ventas, DASHBOARD)

    resp = client.get(path, params=params, headers=auth_headers)

    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(("path", "params"), GETS_POSTGRES, ids=[path for path, _ in GETS_POSTGRES])
def test_postgres_only_get_with_the_screen_permission_passes_the_gate(
    client, auth_headers, rol_ventas, grant_permiso, path, params
) -> None:
    grant_permiso(rol_ventas, DASHBOARD)

    resp = client.get(path, params=params, headers=auth_headers)

    assert resp.status_code not in (401, 403), resp.text


def test_metricas_generales_without_any_metricas_permission_is_403(client, auth_headers) -> None:
    resp = client.get(GENERALES, params=PERIODO, headers=auth_headers)

    assert resp.status_code == 403, resp.text


@pytest.mark.parametrize("codigo", [VER_ML, DASHBOARD])
def test_metricas_generales_opens_with_either_metricas_ml_permission(
    client, auth_headers, rol_ventas, grant_permiso, codigo
) -> None:
    """The navbar's "facturado hoy" keeps showing to whoever opens Métricas ML."""
    grant_permiso(rol_ventas, codigo)

    resp = client.get(GENERALES, params=PERIODO, headers=auth_headers)

    assert resp.status_code == 200, resp.text


def test_sync_without_admin_sincronizar_is_403_even_with_the_screen(
    client, auth_headers, rol_ventas, grant_permiso
) -> None:
    grant_permiso(rol_ventas, DASHBOARD)

    resp = client.post("/api/ventas-ml/sync", json={}, headers=auth_headers)

    assert resp.status_code == 403, resp.text
    assert SINCRONIZAR in resp.text


def test_sync_with_admin_sincronizar_passes_the_gate(client, auth_headers, rol_ventas, grant_permiso) -> None:
    """Past the gate the request body is validated (no ML call is made with an invalid one)."""
    grant_permiso(rol_ventas, SINCRONIZAR)

    resp = client.post("/api/ventas-ml/sync", json={"from_date": "no-es-fecha"}, headers=auth_headers)

    assert resp.status_code == 422, resp.text
