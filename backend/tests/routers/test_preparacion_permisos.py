"""Preparación / Envíos: the routes that only asked for a login now ask for the permission of a screen that calls them
(security, same class as #2742). The allowed side, with a real 200 per permission, is in
`test_preparacion_permisos_postgres.py`.

Callers (frontend; MCP `lectura.py` keeps the same permissions; no script, worker or cron calls them over HTTP):
- `/pedidos-preparacion/*`: /pedidos-preparacion loads summary, shipping types and totals on mount
  (`ordenes.ver_preparacion`); its Preparación tab (`produccion.ver_preparacion`) and /produccion
  (`produccion.ver_combos`) read them and sync; components on click.
- `/produccion-banlist` (GET), `/produccion-prearmado` (GET): /pedidos-preparacion on mount; the MCP asks
  `ordenes.ver_preparacion`. Marking pre-armed: the tab's button, `produccion.marcar_prearmado`. The banlist writes
  already asked for an admin.
- `/codigos-postales/*`: the Códigos postales tab (`envios_flex.ver_codigos_postales`), which also edits and imports.
- `/logisticas-zonas`: the same tab's matrix; written by whoever manages the logísticas.
- `/logisticas`, `/transportes`: read by the Envíos Flex, Etiquetas ML, Export and Pistoleado tabs and
  /config-operaciones; written by Envíos Flex's Logísticas modal (`envios_flex.gestionar_logisticas`) and
  /config-operaciones (`envios_flex.config`).
- `/sounds/*`: no screen calls them (Pistoleado plays the static files); MCP excludes them: admin only.
- `/pedidos-export/*`, `/pedidos-export-v2/*`: no screen calls them; MCP excludes them. They are the Export orders,
  so they take the Export tab's `pedidos.ver_pendientes`.
- `/buscar-productos-erp`: Ventas fuera (Editar costo, Asignar producto), Tienda's Setup Markups, Envíos Flex's
  Remito manual, Publicaciones ML's Vincular producto."""

from __future__ import annotations

import pytest

from app.api.endpoints._permisos_preparacion import (
    PERMISO_CODIGOS_POSTALES,
    PERMISO_PEDIDOS_EXPORT,
    PERMISO_PREARMADO,
    PERMISOS_LOGISTICAS_ESCRITURA,
    PERMISOS_LOGISTICAS_LECTURA,
    PERMISOS_PREPARACION_LECTURA,
    PERMISOS_PREPARACION_SYNC,
    PERMISOS_TRANSPORTES_LECTURA,
)
from app.api.endpoints.offsets_ganancia._permisos import PERMISOS_BUSCAR_PRODUCTOS_ERP
from app.main import app

ADMIN = "admin"  # only an admin (`get_current_admin`)
PENDIENTES = [PERMISO_PEDIDOS_EXPORT]

# (method, url, json body, permissions that open it). The `{...}` ids are seeded on Postgres.
ENDPOINTS: list[tuple[str, str, dict | None, list[str] | str]] = [
    ("GET", "/api/buscar-productos-erp?q=ab", None, PERMISOS_BUSCAR_PRODUCTOS_ERP),
    ("GET", "/api/pedidos-preparacion/resumen", None, PERMISOS_PREPARACION_LECTURA),
    ("GET", "/api/pedidos-preparacion/estadisticas", None, PERMISOS_PREPARACION_LECTURA),
    ("GET", "/api/pedidos-preparacion/tipos-envio", None, PERMISOS_PREPARACION_LECTURA),
    ("GET", "/api/pedidos-preparacion/componentes/{item}", None, PERMISOS_PREPARACION_LECTURA),
    ("POST", "/api/pedidos-preparacion/sync", {}, PERMISOS_PREPARACION_SYNC),
    ("GET", "/api/produccion-banlist", None, PERMISOS_PREPARACION_LECTURA),
    ("GET", "/api/produccion-prearmado", None, PERMISOS_PREPARACION_LECTURA),
    ("POST", "/api/produccion-prearmado/{item}", {"cantidad": 2}, [PERMISO_PREARMADO]),
    ("DELETE", "/api/produccion-prearmado/{item_marcado}", None, [PERMISO_PREARMADO]),
    ("GET", "/api/codigos-postales", None, [PERMISO_CODIGOS_POSTALES]),
    ("GET", "/api/codigos-postales/estadisticas", None, [PERMISO_CODIGOS_POSTALES]),
    ("PUT", "/api/codigos-postales/{cp}/cordon", {"cordon": "CABA"}, [PERMISO_CODIGOS_POSTALES]),
    (
        "PUT",
        "/api/codigos-postales/barrio",
        {"codigos_postales": ["1000"], "barrio": "Balvanera"},
        [PERMISO_CODIGOS_POSTALES],
    ),
    ("GET", "/api/logisticas-zonas", None, [PERMISO_CODIGOS_POSTALES]),
    ("GET", "/api/logisticas-zonas/historial", None, [PERMISO_CODIGOS_POSTALES]),
    (
        "PUT",
        "/api/logisticas-zonas/{logistica}",
        {"codigos_postales": ["1000"], "hace": False},
        PERMISOS_LOGISTICAS_ESCRITURA,
    ),
    ("GET", "/api/logisticas", None, PERMISOS_LOGISTICAS_LECTURA),
    ("POST", "/api/logisticas", {"nombre": "Logistica Nueva"}, PERMISOS_LOGISTICAS_ESCRITURA),
    ("PUT", "/api/logisticas/{logistica}", {"pistoleado_asigna": True}, PERMISOS_LOGISTICAS_ESCRITURA),
    ("DELETE", "/api/logisticas/{logistica}", None, PERMISOS_LOGISTICAS_ESCRITURA),
    ("GET", "/api/transportes", None, PERMISOS_TRANSPORTES_LECTURA),
    ("POST", "/api/transportes", {"nombre": "Transporte Nuevo"}, PERMISOS_LOGISTICAS_ESCRITURA),
    ("PUT", "/api/transportes/{transporte}", {"nombre": "Transporte Editado"}, PERMISOS_LOGISTICAS_ESCRITURA),
    ("DELETE", "/api/transportes/{transporte}", None, PERMISOS_LOGISTICAS_ESCRITURA),
    ("GET", "/api/sounds", None, ADMIN),
    ("POST", "/api/sounds/generate", {"text": "Caja uno", "filename": "zz_test_caja_1"}, ADMIN),
    ("POST", "/api/sounds/generate-range", {"from_num": 1, "to_num": 1, "prefix": "zz_test_"}, ADMIN),
    ("DELETE", "/api/sounds/zz_test_caja_1", None, ADMIN),
    ("POST", "/api/sounds/generate-logisticas", None, ADMIN),
    ("GET", "/api/pedidos-export/por-export/80", None, PENDIENTES),
    ("GET", "/api/pedidos-export/estadisticas/80", None, PENDIENTES),
    ("POST", "/api/pedidos-export/asignar-codigo-envio/{soh}?codigo=INVENTADO1", None, PENDIENTES),
    ("GET", "/api/pedidos-export/todos", None, PENDIENTES),
    ("POST", "/api/pedidos-export/sincronizar-export-80", None, PENDIENTES),
    ("GET", "/api/pedidos-export/{soh}/items", None, PENDIENTES),
    ("GET", "/api/pedidos-export/estadisticas-sincronizacion", None, PENDIENTES),
    ("GET", "/api/pedidos-export-v2", None, PENDIENTES),
    ("GET", "/api/pedidos-export-v2/estadisticas", None, PENDIENTES),
    ("POST", "/api/pedidos-export-v2/sincronizar", None, PENDIENTES),
    ("POST", "/api/pedidos-export-v2/enriquecer-tiendanube", None, PENDIENTES),
]

IDS_FALSOS = {"item": 1, "item_marcado": 2, "cp": "1000", "logistica": 1, "transporte": 1, "soh": 1}


def llamar(client, headers, metodo: str, url: str, body: dict | None, ids: dict):
    return client.request(metodo, url.format(**ids), json=body, headers=headers)


@pytest.mark.parametrize("metodo, url, body, permisos", ENDPOINTS)
def test_a_user_without_any_of_its_screens_gets_403(client, auth_headers, metodo, url, body, permisos):
    r = llamar(client, auth_headers, metodo, url, body, IDS_FALSOS)
    assert r.status_code == 403, (metodo, url, r.status_code, r.text[:200])
    assert r.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"


def test_the_unreachable_prearmado_cleanup_is_gone():
    """`POST /produccion-prearmado/{item_id}` took its path (422) and no screen, script or cron called it."""
    rutas = app.openapi()["paths"]
    assert "post" in rutas["/api/produccion-prearmado/{item_id}"]
    assert "/api/produccion-prearmado/limpiar-desaparecidos" not in rutas


def test_the_cp_import_asks_the_tab_permission_too(client, auth_headers):
    r = client.post(
        "/api/codigos-postales/import-xlsx",
        files={"file": ("cps.xlsx", b"x", "application/octet-stream")},
        headers=auth_headers,
    )
    assert r.status_code == 403, r.text[:200]
