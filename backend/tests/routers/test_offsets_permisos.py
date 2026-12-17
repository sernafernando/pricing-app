"""Offsets: the reads that only asked for a login now ask for the permission of a screen that calls them (security,
same class as #2742). The writes already checked `config.editar_constantes` inside, and `aprobar` `tacticals.aprobar`.

Callers (frontend, MCP `lectura.py`), so nobody who reads them today loses them:
- Productos (`productos.ver`): offsets vigentes, tipo de cambio, filtros of a group (`useProductosOffsets`).
- Publicaciones ML (`productos.ver` or `ml_ops.ver`): offsets vigentes and filtros (`useOffsetsVigentes`, `useListOffsets`).
- Ventas fuera / Tienda Nube dashboards (`ventas_fuera.ver_dashboard`, `ventas_tn.ver_dashboard`): Gestionar Offsets
  (`ModalOffset`), which reads groups, filtros, options, offsets and searches the catalog; also the MCP consumo reads.
- Sell in (`sell_in.ver`): Grupos tab, Sell out campaigns, tacticals (groups, options, catalog search);
  `grupos.ver` / `config.editar_constantes` show and edit the groups.

The allowed side, with a real 200 per permission, is in `test_offsets_permisos_postgres.py`."""

from __future__ import annotations

import pytest

from app.api.endpoints.offsets_ganancia._permisos import PERMISOS_BUSCAR_CATALOGO, PERMISOS_LECTURA

# (url template, permissions that open it). `{grupo}` / `{offset}` are filled with seeded ids on Postgres.
ENDPOINTS: list[tuple[str, list[str]]] = [
    ("/api/offset-grupos", PERMISOS_LECTURA),
    ("/api/offset-grupos/{grupo}/filtros", PERMISOS_LECTURA),
    ("/api/offset-filtros-opciones", PERMISOS_LECTURA),
    ("/api/offset-grupos/{grupo}/consumo", PERMISOS_LECTURA),
    ("/api/offset-grupos-resumen", PERMISOS_LECTURA),
    ("/api/offset-individuales-resumen", PERMISOS_LECTURA),
    ("/api/offsets/{offset}/consumo", PERMISOS_LECTURA),
    ("/api/offsets-con-limites-resumen", PERMISOS_LECTURA),
    ("/api/offsets-ganancia", PERMISOS_LECTURA),
    ("/api/tipo-cambio-hoy", PERMISOS_LECTURA),
    ("/api/buscar-productos-catalogo?q=ab", PERMISOS_BUSCAR_CATALOGO),
]


@pytest.mark.parametrize("url", [u for u, _ in ENDPOINTS])
def test_a_user_without_any_of_its_screens_gets_403(client, auth_headers, url):
    r = client.get(url.format(grupo=1, offset=1), headers=auth_headers)
    assert r.status_code == 403, (url, r.status_code, r.text[:200])
    assert r.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"


def test_the_gates_match_the_screens_that_call_them():
    assert set(PERMISOS_LECTURA) == {
        "productos.ver",
        "ml_ops.ver",
        "ventas_fuera.ver_dashboard",
        "ventas_tn.ver_dashboard",
        "sell_in.ver",
        "grupos.ver",
        "config.editar_constantes",
    }
    assert set(PERMISOS_BUSCAR_CATALOGO) == {"ventas_fuera.ver_dashboard", "ventas_tn.ver_dashboard", "sell_in.ver"}
