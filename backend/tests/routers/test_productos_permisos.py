"""Productos / admin: the routes that only asked for a login now ask for the permission of a screen that calls them
(security, same class as #2742). The allowed side, with a real 200 per permission, is in
`test_productos_permisos_allow.py`.

Callers (frontend; MCP `lectura.py`; no script, worker or cron calls them over HTTP):
- `/productos/{id}/auditoria`, `/auditoria/tipos-accion`, `/auditoria/usuarios`: the history of Productos
  (`productos.ver`), Tienda (`productos.ver_tienda`) and Publicaciones ML's Auditoría tab (`ml_ops.ver`); MCP
  `_AUDITORIA_FILTROS`. `/auditoria/ultimos-cambios`: /ultimos-cambios (`productos.ver_auditoria`); `/auditoria` has
  no screen, MCP asks the same.
- `/comisiones/*` reads (versions, the current one, groups): /admin's Comisiones and Subcategorías tabs
  (`admin.ver_panel`, MCP `_ADMIN`). Creating / editing / deleting a version already asked for the ADMIN role inside. `/comisiones/calculadas` is NOT gated: the Ctrl+P
  calculator (App.jsx) is open to every logged-in user.
- `/precios/calcular-*`: the pricing modal (Productos, Tienda, Publicaciones ML), Productos' inline markup and
  Publicaciones ML's prices panel; the MCP write tools read the markup as a price editor. `/precios/historial` and
  `/precios/variantes-envio` have no screen (MCP excludes them): they take the same gate.
- `/stats-dinamicos`: the Productos and Tienda lists; `/stats` and both: /test-stats-dinamicos (`admin.sincronizar`).
- Not changed: the color writes (`/productos/{id}/color*`, `/actualizar-color*-lote`) already authorize by layer
  (`puede_escribir_layer`: a team member paints their team's layer without the global permission)."""

from __future__ import annotations

import pytest

from app.api.endpoints._permisos_productos import (
    PERMISO_ADMIN_PANEL,
    PERMISO_AUDITORIA,
    PERMISO_STATS,
    PERMISOS_AUDITORIA_PRODUCTO,
    PERMISOS_PRECIOS_CALCULO,
    PERMISOS_STATS_DINAMICOS,
)

ADMIN_PANEL = [PERMISO_ADMIN_PANEL]

# (method, url, json body, permissions that open it). `{item}` / `{version}` are seeded on Postgres.
ENDPOINTS: list[tuple[str, str, dict | None, list[str]]] = [
    ("GET", "/api/productos/{item}/auditoria", None, PERMISOS_AUDITORIA_PRODUCTO),
    ("GET", "/api/auditoria/tipos-accion", None, PERMISOS_AUDITORIA_PRODUCTO),
    ("GET", "/api/auditoria/usuarios", None, PERMISOS_AUDITORIA_PRODUCTO),
    ("GET", "/api/auditoria/ultimos-cambios", None, [PERMISO_AUDITORIA]),
    ("GET", "/api/auditoria", None, [PERMISO_AUDITORIA]),
    ("GET", "/api/comisiones/versiones", None, ADMIN_PANEL),
    ("GET", "/api/comisiones/version/{version}", None, ADMIN_PANEL),
    ("GET", "/api/comisiones/vigente", None, ADMIN_PANEL),
    ("GET", "/api/comisiones/grupos", None, ADMIN_PANEL),
    (
        "POST",
        "/api/precios/calcular-por-markup",
        {"item_id": "{item}", "pricelist_id": 4, "markup_objetivo": 30.0},
        PERMISOS_PRECIOS_CALCULO,
    ),
    ("GET", "/api/precios/calcular-markup?item_id={item}&precio=120000", None, PERMISOS_PRECIOS_CALCULO),
    ("GET", "/api/precios/variantes-envio?item_id={item}&precio=120000", None, PERMISOS_PRECIOS_CALCULO),
    (
        "POST",
        "/api/precios/calcular-por-precio",
        {"item_id": "{item}", "pricelist_id": 4, "precio_manual": 120_000.0},
        PERMISOS_PRECIOS_CALCULO,
    ),
    ("GET", "/api/precios/historial/{item}", None, PERMISOS_PRECIOS_CALCULO),
    (
        "POST",
        "/api/precios/calcular-completo",
        {"item_id": "{item}", "markup_objetivo": 30.0},
        PERMISOS_PRECIOS_CALCULO,
    ),
    ("GET", "/api/stats", None, [PERMISO_STATS]),
    ("GET", "/api/stats-dinamicos", None, PERMISOS_STATS_DINAMICOS),
]

IDS_FALSOS = {"item": 1, "version": 1}


def llamar(client, headers, metodo: str, url: str, body: dict | None, ids: dict):
    if body is not None:
        body = {k: (ids["item"] if v == "{item}" else v) for k, v in body.items()}
    return client.request(metodo, url.format(**ids), json=body, headers=headers)


@pytest.mark.parametrize("metodo, url, body, permisos", ENDPOINTS)
def test_a_user_without_any_of_its_screens_gets_403(client, auth_headers, metodo, url, body, permisos):
    r = llamar(client, auth_headers, metodo, url, body, IDS_FALSOS)
    assert r.status_code == 403, (metodo, url, r.status_code, r.text[:200])
    assert r.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"


def test_the_ctrl_p_calculator_stays_open_to_every_user(client, auth_headers):
    r = client.get("/api/comisiones/calculadas", headers=auth_headers)
    assert r.status_code != 403, r.text[:200]
