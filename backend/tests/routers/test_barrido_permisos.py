"""Last login-only routes: each asks for the permission of a screen that calls it (security, same class as #2742).

Callers (frontend; MCP `lectura.py` asks the same; no worker or cron calls them over HTTP):
- Syncs (`/commercial-transactions/sync`, `/ml-catalog/sync-catalog-status`, `/productos/{id}/force-sync`,
  `/sincronizar-subcategorias`): no screen, run by hand -> `admin.sincronizar`, like the other syncs.
- `/commercial-transactions` reads, `/usuarios-erp`, `/ml-catalog/catalog-status`: no screen; MCP `_ADMIN`.
- `/admin/*` reads: the Comisiones and Subcategorías tabs of /admin; `/permisos/catalogo`: its Permisos and Roles tabs.
- `/ventas-fuera-ml/*`, `/rentabilidad-fuera/*`, `/vendedores-excluidos/ids`: /dashboard-ventas-fuera.
- `/mla-banlist`, `/producto-banlist`: /mla-banlist. `/items-sin-mla/*`: /items-sin-mla.
- `/productos`: Productos, Publicaciones ML, /sell-in's pickers, /pedidos-preparacion's search.
  `/productos/precios-listas`: /precios-listas. `/productos/tienda*`: Tienda.
- `/productos/{id}/ofertas-vigentes`: the pricing modal. `/productos/{id}/pricing-stored`: /notificaciones.
- `/usuarios/pms`: the PM filters, /gestion-pm and, for a brand's titular, /mis-sub-pms. `/pms/*`: Productos, Tienda.
- `/config-operaciones/operadores/validar-pin`: the PIN lock of /pedidos-preparacion and the depósito scan of
  /control-deposito.
- `/rma-seguimiento/opciones*`, `/depositos`: /rma. `/administracion/compras/sale-documents`: Compras' Catálogo SD tab.
  `/document-templates/contextos`, `/variables`: /document-designer. `/rrhh/motivos-ausencia`,
  `/rrhh/sanciones/placeholders`: RRHH's Presentismo and Sanciones.

Not gated on purpose: what every logged-in user needs (own data, the Ctrl+P calculator, tickets, alerts, the
filter catalogs), and `/productos/{id}/detalle` and `/mercadolibre`, which blank each block without its permission."""

from __future__ import annotations

import pytest

from app.api.endpoints import _permisos_barrido as p
from app.api.endpoints.pricing import PERMISOS_PRECIOS_CALCULO
from app.models.marca_pm import MarcaPM
from app.models.operador import Operador

ADMIN = [p.PERMISO_ADMIN_PANEL]
SYNC = [p.PERMISO_SINCRONIZAR]
FUERA = [p.PERMISO_VENTAS_FUERA]
BANLIST = [p.PERMISO_BANLIST]
SIN_MLA = [p.PERMISO_ITEMS_SIN_MLA]
RANGO = "from_date=2026-12-01&to_date=2026-12-02"
RENTA = "fecha_desde=2026-12-01&fecha_hasta=2026-12-02"
FECHAS = {"from_date": "2026-12-01", "to_date": "2026-12-01"}

# (method, url, json body, permissions that open it: any of them)
ENDPOINTS: list[tuple[str, str, dict | None, list[str]]] = [
    ("POST", "/api/commercial-transactions/sync", FECHAS, SYNC),
    ("POST", "/api/ml-catalog/sync-catalog-status", None, SYNC),
    ("POST", "/api/productos/1/force-sync", None, SYNC),
    ("POST", "/api/sincronizar-subcategorias", None, SYNC),
    ("GET", "/api/commercial-transactions", None, ADMIN),
    ("GET", "/api/commercial-transactions/stats", None, ADMIN),
    ("GET", "/api/usuarios-erp", None, ADMIN),
    ("GET", "/api/usuarios-erp/1", None, ADMIN),
    ("GET", "/api/ml-catalog/catalog-status", None, ADMIN),
    ("GET", "/api/ml-catalog/catalog-status/MLA1", None, ADMIN),
    ("GET", "/api/admin/comisiones/1", None, ADMIN),
    ("GET", "/api/admin/comision/4/1", None, ADMIN),
    ("GET", "/api/admin/subcategorias-grupos", None, ADMIN),
    ("GET", "/api/admin/grupos-comision", None, ADMIN),
    ("GET", "/api/admin/subcategorias-categorias", None, ADMIN),
    ("GET", "/api/admin/tipo-cambio-actual", None, ADMIN),
    ("GET", "/api/permisos/catalogo", None, ADMIN),
    ("GET", f"/api/ventas-fuera-ml/operaciones?{RANGO}", None, FUERA),
    ("GET", f"/api/ventas-fuera-ml/operaciones/count?{RANGO}", None, FUERA),
    ("GET", f"/api/ventas-fuera-ml?{RANGO}", None, FUERA),
    ("GET", f"/api/ventas-fuera-ml/stats?{RANGO}", None, FUERA),
    ("GET", f"/api/ventas-fuera-ml/por-marca?{RANGO}", None, FUERA),
    ("GET", f"/api/ventas-fuera-ml/top-productos?{RANGO}", None, FUERA),
    ("PUT", "/api/ventas-fuera-ml/metricas/1/costo", {"costo_unitario": 10}, FUERA),
    ("PATCH", "/api/ventas-fuera-ml/metricas/1", {"marca": "ACME"}, FUERA),
    ("GET", "/api/ventas-fuera-ml/metricas/1", None, FUERA),
    ("GET", f"/api/ventas-fuera-ml/overrides?{RANGO}", None, FUERA),
    ("POST", "/api/ventas-fuera-ml/override", {"it_transaction": 1, "marca": "ACME"}, FUERA),
    ("DELETE", "/api/ventas-fuera-ml/override/1", None, FUERA),
    ("GET", "/api/ventas-fuera-ml/jerarquia-productos", None, FUERA),
    ("GET", f"/api/rentabilidad-fuera?{RENTA}", None, FUERA),
    ("GET", f"/api/rentabilidad-fuera/buscar-productos?q=cable&{RENTA}", None, FUERA),
    ("GET", f"/api/rentabilidad-fuera/filtros?{RENTA}", None, FUERA),
    ("GET", "/api/vendedores-excluidos/ids", None, FUERA),
    ("GET", "/api/mla-banlist", None, BANLIST),
    ("POST", "/api/mla-banlist", {"mlas": "MLA123"}, BANLIST),
    ("GET", "/api/mla-banlist/check/MLA123", None, BANLIST),
    ("GET", "/api/producto-banlist", None, BANLIST),
    ("GET", "/api/items-sin-mla/listas-precios", None, SIN_MLA),
    ("GET", "/api/items-sin-mla/tiendas-oficiales", None, SIN_MLA),
    ("GET", "/api/items-sin-mla/marcas", None, SIN_MLA),
    ("GET", "/api/productos", None, p.PERMISOS_LISTA_PRODUCTOS),
    ("GET", "/api/productos/precios-listas", None, [p.PERMISO_PRODUCTOS]),
    ("GET", "/api/productos/tienda", None, [p.PERMISO_TIENDA]),
    ("GET", "/api/productos/tienda/find?find=cable", None, [p.PERMISO_TIENDA]),
    ("GET", "/api/productos/1/ofertas-vigentes", None, PERMISOS_PRECIOS_CALCULO),
    ("GET", "/api/productos/1/pricing-stored", None, [p.PERMISO_NOTIFICACIONES_PRECIO]),
    ("GET", "/api/usuarios/pms", None, p.PERMISOS_LISTA_PMS),
    ("GET", "/api/pms/marcas?pm_ids=1", None, p.PERMISOS_FILTRO_PM),
    ("GET", "/api/pms/subcategorias?pm_ids=1", None, p.PERMISOS_FILTRO_PM),
    ("POST", "/api/config-operaciones/operadores/validar-pin", {"pin": "1234"}, p.PERMISOS_PIN_OPERADOR),
    ("GET", "/api/rma-seguimiento/opciones", None, ["rma.ver"]),
    ("GET", "/api/rma-seguimiento/opciones/categorias", None, ["rma.ver"]),
    ("GET", "/api/rma-seguimiento/depositos", None, ["rma.ver"]),
    ("GET", "/api/administracion/compras/sale-documents", None, ["administracion.ver_ordenes_compra"]),
    ("GET", "/api/document-templates/contextos", None, ["documentos.disenar"]),
    ("GET", "/api/document-templates/variables/no-existe", None, ["documentos.disenar"]),
    ("GET", "/api/rrhh/motivos-ausencia", None, ["rrhh.ver"]),
    ("GET", "/api/rrhh/sanciones/placeholders", None, ["rrhh.ver"]),
]
# Past the gate these need Postgres-only SQL or the network, which the tests do not have; every other route must answer.
FALLAN_SIN_POSTGRES_O_RED = {
    ("POST", "/api/commercial-transactions/sync"),
    ("POST", "/api/productos/1/force-sync"),
    ("GET", "/api/ml-catalog/catalog-status"),
    ("GET", "/api/ventas-fuera-ml/operaciones"),
    ("GET", "/api/ventas-fuera-ml/operaciones/count"),
    ("GET", "/api/ventas-fuera-ml"),
    ("GET", "/api/ventas-fuera-ml/stats"),
    ("POST", "/api/ventas-fuera-ml/override"),
    ("DELETE", "/api/ventas-fuera-ml/override/1"),
    ("GET", "/api/rentabilidad-fuera/buscar-productos"),
}
CASOS = [(m, u, b, permiso) for m, u, b, permisos in ENDPOINTS for permiso in permisos]


@pytest.fixture(autouse=True)
def _sin_red(monkeypatch):
    """The syncs call the ERP and ML live: none leaves the test."""
    import httpx

    from app.scripts import sync_subcategorias

    class SinRed:
        def __init__(self, *args, **kwargs):
            raise httpx.ConnectError("no network in tests")

    monkeypatch.setattr(httpx, "AsyncClient", SinRed)
    monkeypatch.setattr(sync_subcategorias, "sincronizar_subcategorias", lambda: None)


@pytest.mark.parametrize("metodo, url, body, permisos", ENDPOINTS)
def test_a_user_without_any_of_its_screens_gets_403(client, auth_headers, active_user, db, metodo, url, body, permisos):
    active_user.sm_id = 7  # a seller scope of their own is not the permission of the ventas por fuera screen
    db.commit()
    r = client.request(metodo, url, json=body, headers=auth_headers)
    assert r.status_code == 403, (metodo, url, r.status_code, r.text[:200])
    assert r.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"


@pytest.mark.parametrize("metodo, url, body, permiso", CASOS)
def test_each_screen_that_calls_it_keeps_it(
    client, auth_headers, rol_ventas, grant_permiso, metodo, url, body, permiso
):
    grant_permiso(rol_ventas, permiso)
    if permiso == p.PERMISO_VENTAS_FUERA:  # the seller scope and the cost edit are checks of their own
        for otro in ("ventas_fuera.ver_todos_vendedores", "ventas_fuera.ver_costo", "ventas.editar_costo"):
            grant_permiso(rol_ventas, otro)
    r = client.request(metodo, url, json=body, headers=auth_headers)
    esperados = {200, 404}  # 404 with the resource's own message: the test ids do not exist
    if (metodo, url.split("?")[0]) in FALLAN_SIN_POSTGRES_O_RED:
        esperados.add(500)
    assert r.status_code in esperados, (metodo, url, permiso, r.status_code, r.text[:300])


def test_control_deposito_validates_the_operator_pin(client, auth_headers, rol_ventas, grant_permiso, db):
    """The depósito scan of /control-deposito asks for the operator's PIN; its users may not see Preparación."""
    operador = Operador(pin="1234", nombre="Operador Inventado", activo=True)
    db.add(operador)
    db.commit()
    grant_permiso(rol_ventas, "rma.control_deposito")
    url = "/api/config-operaciones/operadores/validar-pin"
    r = client.post(url, json={"pin": "1234"}, headers=auth_headers)
    assert r.status_code == 200, r.text[:300]
    assert r.json() == {"ok": True, "operador_id": operador.id, "nombre": "Operador Inventado"}
    assert client.post(url, json={"pin": "9999"}, headers=auth_headers).json()["ok"] is False


def test_a_brand_titular_without_permissions_still_reads_the_pm_list(client, auth_headers, active_user, db):
    """/mis-sub-pms has no permission of its own: being the titular of a brand opens it."""
    db.add(MarcaPM(marca="ACME", categoria="CABLES", usuario_id=active_user.id))
    db.commit()
    r = client.get("/api/usuarios/pms", headers=auth_headers)
    assert r.status_code == 200, r.text[:200]
    assert active_user.id in [u["id"] for u in r.json()]


@pytest.mark.parametrize(
    "url",
    [
        "/api/calculos",
        "/api/comisiones/calculadas",
        "/api/marcas",
        "/api/categorias",
        "/api/alertas/activas",
        "/api/config-operaciones/tabs",
        "/api/admin/empresas",
        "/api/tn-measurement-profiles",
    ],
)
def test_what_every_user_needs_stays_open(client, auth_headers, url):
    r = client.get(url, headers=auth_headers)
    assert r.status_code not in (401, 403), (url, r.status_code, r.text[:200])
