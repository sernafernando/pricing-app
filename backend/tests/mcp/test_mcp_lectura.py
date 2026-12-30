"""Generic MCP read access (handoffs/mcp-pricing-inventario.md §3, option C): `pricing_catalogo` lists the allowlisted
GET endpoints the connected user can open, `pricing_consultar` runs one of them.

What this pins:
1. App-wide parity: every GET under /api is a curated tool, an allowlist entry, excluded with a reason, or in a module
   still pending its slice. A new module's endpoint fails here until someone decides.
2. Never weaker than the screen: each entry names the permission that opens its screen (`permiso_ui`); without it the
   call is denied BEFORE the app is called, and with it the endpoint still applies its own check as the user.
3. Only allowlisted endpoints, with exactly their OpenAPI parameters, GET only, costs dropped like the curated tools.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import event
from sqlalchemy.orm.attributes import set_committed_value

from app.main import app
from app.mcp import lectura, tools
from app.models.commercial_transaction import CommercialTransaction
from app.models.mcp_oauth import McpToolCall
from tests.mcp.conftest import call_tool, connect, tool_text

OPENAPI = app.openapi()
GETS = {path for path, ops in OPENAPI["paths"].items() if "get" in ops and path.startswith("/api/")}
RRHH_LOGIN_ONLY = {"rrhh_fichaje_mobile_estado"}
# Screens of the web app any signed-in user opens: the top bar (alerts, the bell), the Ctrl+P calculator, Mis sub-PMs.
RESTO_LOGIN_ONLY = {
    "alertas_activas",
    "alertas_configuracion",
    "comisiones_calculadas",
    "tipo_cambio_actual",
    "marcas_pm_mis_titularidades",
    "marcas_pm_sub_pms",
    "marcas_pm_sub_pms_usuario",
    "marcas_pm_sub_pms_scope",
}
LOGIN_ONLY = RRHH_LOGIN_ONLY | RESTO_LOGIN_ONLY
PROVEEDORES = "/api/administracion/proveedores"
PROVEEDOR = "/api/administracion/proveedores/{proveedor_id}"


def _curadas() -> set[str]:
    return {s.path for s in tools.all_specs()} | {p for s in tools.all_specs() for p in s.companions.values()}


def _pendiente(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in lectura.PENDIENTES)


# ---------------------------------------------------------------- 1. parity and allowlist consistency


def test_every_api_get_is_a_tool_an_entry_excluded_or_in_a_pending_module():
    decididas = _curadas() | set(tools.EXCLUDED_ROUTES) | {e.path for e in lectura.LECTURA.values()}
    faltan = sorted(p for p in GETS if p not in decididas and not _pendiente(p))
    assert faltan == [], (
        "GET endpoints the MCP has not decided on: add each to lectura.LECTURA (with its screen permission), to "
        "tools.EXCLUDED_ROUTES with a reason, or, only for a whole new module, its prefix to lectura.PENDIENTES: "
        f"{faltan}"
    )


def test_pending_modules_are_real_prefixes_outside_the_curated_screens():
    assert list(lectura.PENDIENTES) == sorted(set(lectura.PENDIENTES)), "sorted, no repeats"
    for prefijo in lectura.PENDIENTES:
        assert any(p == prefijo or p.startswith(prefijo + "/") for p in GETS), f"no GET under {prefijo}: remove it"
        assert not prefijo.startswith(tools.PARITY_PREFIXES), f"{prefijo} is under a curated parity prefix"


def test_entries_are_real_gets_with_the_permission_of_their_screen():
    curadas = _curadas()
    for clave, entrada in lectura.LECTURA.items():
        assert entrada.path in GETS, f"{clave}: no GET {entrada.path}"
        assert entrada.path not in tools.EXCLUDED_ROUTES and entrada.path not in curadas, clave
        assert not _pendiente(entrada.path), f"{clave}: its module is still in PENDIENTES"
        assert entrada.solo_login == (clave in LOGIN_ONLY), clave
        assert bool(entrada.permiso_ui) != entrada.solo_login, clave
        assert all(lectura.CODIGO.match(c) for c in entrada.permiso_ui + entrada.requiere), clave
        assert "mcp.conectar" not in entrada.permiso_ui, f"{clave}: every MCP user has mcp.conectar"
        assert entrada.modulo.strip() and entrada.descripcion.strip(), clave


def test_a_permission_code_is_dotted_lowercase_segments():
    assert all(
        lectura.CODIGO.match(c) for c in ("administracion.ver_proveedores", "rrhh2.ver_v2", "tickets.triage.ejemplos")
    )
    assert not any(lectura.CODIGO.match(c) for c in ("ver", "a..b", "Admin.ver", "a .b", "a.b."))


def test_each_entry_takes_exactly_its_endpoint_parameters():
    built = lectura.build(OPENAPI)[lectura.CONSULTAR]
    for clave, entrada in lectura.LECTURA.items():
        params = {
            p["name"]
            for p in tools.operation(OPENAPI, entrada.path).get("parameters", [])
            if p["in"] in ("path", "query")
        }
        if entrada.slice_rows is not None:
            params |= {"limit", "offset"}  # the MCP pages these itself; never sent to the endpoint
        assert set(built.lectores[clave].input_schema["properties"]) == params, clave


def test_the_generic_reader_has_no_write_path():
    fuente = Path(lectura.__file__).read_text()
    assert "send_write" not in fuente and "WRITE_ROUTES" not in fuente and "write" not in lectura.__dict__


# ---------------------------------------------------------------- 2-3. the tools, on stand-in entries


@pytest.fixture()
def entradas(monkeypatch):
    """Stand-in allowlist (set before the app starts: the MCP catalog is built at startup)."""
    fake = {
        "proveedores": lectura.Entrada(PROVEEDORES, "Compras", "Suppliers list", ("administracion.ver_proveedores",)),
        "proveedor": lectura.Entrada(PROVEEDOR, "Compras", "One supplier", ("administracion.ver_proveedores",)),
        "proveedores_abierta": lectura.Entrada(
            PROVEEDORES, "Pruebas", "Suppliers list behind a screen permission the user has", ("pruebas.ver",)
        ),
        "proveedores_costos": lectura.Entrada(
            PROVEEDORES, "Pruebas", "Strips costs", ("pruebas.ver",), strip_costs=True
        ),
    }
    fake["doble"] = lectura.Entrada(PROVEEDORES, "Pruebas", "Two gates", ("pruebas.ver",), requiere=("pruebas.panel",))
    monkeypatch.setattr(lectura, "LECTURA", fake)
    return fake


@pytest.fixture()
def recorder(monkeypatch):
    from app.mcp import loopback

    calls: list[dict] = []
    state = {"payload": {"items": []}}

    async def fake_send(path: str, params: dict, headers: dict) -> tuple[int, bytes]:
        calls.append({"path": path, "params": params})
        return 200, json.dumps(state["payload"]).encode()

    monkeypatch.setattr(loopback, "send_request", fake_send)
    return calls, state


def _json(result: dict):
    assert result["isError"] is False, tool_text(result)
    return json.loads(tool_text(result))


def test_both_tools_are_listed_read_only(entradas, mcp_client, mcp_user):
    from tests.mcp.conftest import rpc

    conn = connect(mcp_client, mcp_user)
    listed = {t["name"]: t for t in rpc(mcp_client, conn.headers, "tools/list").json()["result"]["tools"]}
    for name in lectura.NAMES:
        assert listed[name]["annotations"]["readOnlyHint"] is True
    assert set(listed[lectura.CONSULTAR]["inputSchema"]["properties"]["endpoint"]["enum"]) == set(entradas)


def test_the_catalog_lists_only_what_the_user_can_open(entradas, mcp_client, mcp_user, rol_admin, grant_permiso):
    grant_permiso(rol_admin, "pruebas.ver")
    conn = connect(mcp_client, mcp_user)

    data = _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {}))

    assert [f["endpoint"] for f in data["endpoints"]] == ["proveedores_abierta", "proveedores_costos"]
    fila = data["endpoints"][0]
    assert (fila["modulo"], fila["descripcion"]) == (
        "Pruebas",
        "Suppliers list behind a screen permission the user has",
    )
    assert fila["parametros"]["additionalProperties"] is False
    assert _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {"modulo": "Compras"}))["endpoints"] == []
    buscado = _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {"buscar": "STRIPS"}))
    assert [f["endpoint"] for f in buscado["endpoints"]] == ["proveedores_costos"]


def test_without_the_screen_permission_it_is_denied_before_the_app(entradas, recorder, mcp_client, mcp_user, db):
    calls, _ = recorder
    conn = connect(mcp_client, mcp_user)

    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "proveedores"})

    assert result["isError"] is True
    assert "Sin permiso" in tool_text(result) and "administracion.ver_proveedores" in tool_text(result)
    assert calls == []
    log = db.query(McpToolCall).one()
    assert (log.tool, log.status, log.usuario_id) == (lectura.CONSULTAR, "denied", mcp_user.id)
    assert log.args_summary["endpoint"] == "proveedores"


def test_the_endpoint_still_applies_its_own_check_as_the_user(entradas, mcp_client, mcp_user, rol_admin, grant_permiso):
    # The screen permission of the entry is held, the endpoint's own (administracion.ver_proveedores) is not.
    grant_permiso(rol_admin, "pruebas.ver")
    conn = connect(mcp_client, mcp_user)

    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "proveedores_abierta"})

    assert result["isError"] is True and "Sin permiso" in tool_text(result)


def test_with_both_permissions_the_real_endpoint_answers(entradas, mcp_client, mcp_user, rol_admin, grant_permiso):
    grant_permiso(rol_admin, "administracion.ver_proveedores")
    conn = connect(mcp_client, mcp_user)

    data = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "proveedores"}))

    assert isinstance(data, (list, dict))


def test_only_allowlisted_endpoints_with_their_own_parameters(
    entradas, recorder, mcp_client, mcp_user, rol_admin, grant_permiso
):
    calls, _ = recorder
    grant_permiso(rol_admin, "administracion.ver_proveedores")
    conn = connect(mcp_client, mcp_user)

    for arguments in (
        {"endpoint": "/api/administracion/proveedores"},  # a path, not an allowlist key
        {"endpoint": "proveedores", "argumentos": {"no_existe": 1}},
        {"endpoint": "proveedor", "argumentos": {}},  # its path parameter is required
        {"endpoint": "proveedor", "argumentos": {"proveedor_id": "../compras"}},
    ):
        result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, arguments)
        assert result["isError"] is True and "inválid" in tool_text(result), arguments
    assert calls == []

    _json(
        call_tool(
            mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "proveedor", "argumentos": {"proveedor_id": 7}}
        )
    )
    assert calls == [{"path": "/api/administracion/proveedores/7", "params": {}}]


def test_costs_are_dropped_without_the_cost_permission(
    entradas, recorder, mcp_client, mcp_user, rol_admin, grant_permiso
):
    _, state = recorder
    state["payload"] = {"items": [{"nombre": "A", "costo": 10, "costo_usd": 2, "precio": 20}]}
    grant_permiso(rol_admin, "pruebas.ver")
    conn = connect(mcp_client, mcp_user)

    oculto = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "proveedores_costos"}))
    assert oculto == {"items": [{"nombre": "A", "precio": 20}]}
    abierto = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "proveedores_abierta"}))
    assert abierto["items"][0]["costo"] == 10  # an entry without strip_costs returns the endpoint as is

    grant_permiso(rol_admin, "productos.ver_costos")
    visible = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "proveedores_costos"}))
    assert visible["items"][0]["costo"] == 10


# ---------------------------------------------------------------- the real allowlist: denied without its screen


def _sample_arguments(clave: str) -> dict:
    """A value for each path parameter (the call may 404/422; only the permission outcome matters)."""
    built = lectura.build(OPENAPI)[lectura.CONSULTAR].lectores[clave]
    props = built.input_schema["properties"]
    return {p: 1 if props[p].get("type") == "integer" else "x" for p in built.path_params}


@pytest.mark.parametrize("clave", sorted(lectura.LECTURA))
def test_every_real_entry_opens_with_its_screen_permission(clave, mcp_client, mcp_user, rol_admin, grant_permiso, db):
    # The other half of the matrix: a wrong or misspelled permiso_ui (or one weaker than the endpoint's own check)
    # would leave the entry unusable for the very people whose screen shows it.
    for codigo in (*lectura.LECTURA[clave].permiso_ui[:1], *lectura.LECTURA[clave].requiere):
        grant_permiso(rol_admin, codigo)
    if clave == "ventas_fuera_pdf_sin_producto_resumen" or clave.startswith(("ventas_fuera_ml", "rentabilidad_fuera")):
        from app.models.tb_salesman import TBSalesman

        # The screen scopes this endpoint to the connected user's linked GBP seller.
        db.add(TBSalesman(comp_id=1, sm_id=123, sm_name="MCP test seller"))
        mcp_user.sm_id = 123
        db.flush()
    conn = connect(mcp_client, mcp_user)

    result = call_tool(
        mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": _sample_arguments(clave)}
    )

    assert "Sin permiso" not in tool_text(result), (clave, tool_text(result))


def test_every_real_entry_is_denied_without_its_screen_permission(mcp_client, mcp_user):
    conn = connect(mcp_client, mcp_user)  # mcp.conectar only
    for clave in lectura.LECTURA.keys() - LOGIN_ONLY:
        result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": {}})
        assert result["isError"] is True and "Sin permiso" in tool_text(result), clave


# ---------------------------------------------------------------- Compras (PR 2): the first module


COMPRAS = (
    "/api/administracion/compras",
    "/api/administracion/proveedores",
    "/api/administracion/cheques",
    "/api/administracion/impuestos",
)
# Clientes left this list when the owner opted in (inventario 7.2, slice C).
FUERA = (  # RMA was here until slice D decided it (owner 2026-12-16)
    "/api/usuarios/",
    "/api/permisos",
    "/api/mcp",
)


def test_compras_is_decided_and_later_or_sensitive_modules_stay_off():
    compras = [p for p in GETS if p.startswith(COMPRAS)]
    assert compras and not any(_pendiente(p) for p in compras)
    claves = {e.path for e in lectura.LECTURA.values()}
    assert {p for p in compras if p not in claves} == set(tools.EXCLUDED_ROUTES) & set(compras)
    assert not [e.path for e in lectura.LECTURA.values() if e.path.startswith(FUERA)]


def test_cheques_need_the_cheques_permission_only():
    cheques = [e for e in lectura.LECTURA.values() if e.path.startswith("/api/administracion/cheques")]
    assert len(cheques) == 4 and all(e.permiso_ui == ("tesoreria.gestionar_cheques",) for e in cheques)


def test_compras_reader_sees_compras_but_not_cheques(mcp_client, mcp_user, rol_admin, grant_permiso):
    grant_permiso(rol_admin, "administracion.ver_ordenes_compra")
    conn = connect(mcp_client, mcp_user)

    listadas = {f["endpoint"] for f in _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {}))["endpoints"]}
    assert "compras_pedidos" in listadas and not any(k.startswith("cheques_") for k in listadas)

    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "cheques_lista"})
    assert result["isError"] is True and "tesoreria.gestionar_cheques" in tool_text(result)


def test_compras_pedidos_answers_like_the_screen(mcp_client, mcp_user, rol_admin, grant_permiso):
    from tests.mcp.conftest import app_login

    grant_permiso(rol_admin, "administracion.ver_ordenes_compra")
    conn = connect(mcp_client, mcp_user)
    pantalla = mcp_client.get(
        "/api/administracion/compras/pedidos",
        params={"page": 1, "page_size": tools.DEFAULT_PAGE},
        headers=app_login(mcp_client, mcp_user),
    )
    assert pantalla.status_code == 200, pantalla.text

    data = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "compras_pedidos"}))

    assert data == pantalla.json()


@pytest.mark.parametrize("buscar", ["ordenes de compra pendientes", "OC por recibir", "péndientes warehouse"])
def test_catalog_finds_purchase_orders_pending_receipt(mcp_client, mcp_user, rol_admin, grant_permiso, buscar) -> None:
    grant_permiso(rol_admin, "administracion.ver_ordenes_compra")
    conn = connect(mcp_client, mcp_user)
    catalog = _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {"buscar": buscar}))
    entry = next((row for row in catalog["endpoints"] if row["endpoint"] == "compras_pedidos"), None)
    assert entry is not None
    assert "tipo=mercaderia" in entry["descripcion"]
    assert "estado=pagado,en_cuenta_corriente" in entry["descripcion"]


def test_pending_purchase_orders_use_warehouse_screen_filters(
    mcp_client, mcp_user, rol_admin, grant_permiso, db
) -> None:
    from app.models.empresa import Empresa
    from app.models.pedido_compra import PedidoCompra
    from app.models.proveedor import Proveedor
    from tests.mcp.conftest import app_login

    empresa = Empresa(nombre="Test warehouse")
    proveedor = Proveedor(nombre="Test supplier")
    db.add_all([empresa, proveedor])
    db.flush()
    for index, (tipo, estado) in enumerate(
        [
            ("mercaderia", "pagado"),
            ("mercaderia", "en_cuenta_corriente"),
            ("mercaderia", "recibido"),
            ("servicio", "pagado"),
        ],
        start=1,
    ):
        db.add(
            PedidoCompra(
                numero=f"P-TEST-{index}",
                tipo=tipo,
                estado=estado,
                monto=100,
                moneda="ARS",
                empresa_id=empresa.id,
                proveedor_id=proveedor.id,
                creado_por_id=mcp_user.id,
            )
        )
    db.flush()
    grant_permiso(rol_admin, "administracion.ver_ordenes_compra")
    conn = connect(mcp_client, mcp_user)
    filters = {"tipo": "mercaderia", "estado": "pagado,en_cuenta_corriente"}
    screen = mcp_client.get(
        "/api/administracion/compras/pedidos",
        params={**filters, "page_size": tools.DEFAULT_PAGE},
        headers=app_login(mcp_client, mcp_user),
    )
    assert screen.status_code == 200, screen.text
    result = call_tool(
        mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "compras_pedidos", "argumentos": filters}
    )
    data = _json(result)
    assert data == screen.json()
    assert {row["numero"] for row in data["items"]} == {"P-TEST-1", "P-TEST-2"}


# ---------------------------------------------------------------- Productos y precios (slice 3)

PRODUCTOS = (
    "/api/productos",
    "/api/productos-propios",
    "/api/precios",
    "/api/calculos",
    "/api/producto-specs",
    "/api/pxq",
)


def test_productos_is_decided_and_deferred_neighbours_are_excluded():
    productos = [p for p in GETS if p.startswith(PRODUCTOS)]
    assert not [p for p in productos if _pendiente(p)]
    sueltas = {p for p in productos if not _pendiente(p)} - {e.path for e in lectura.LECTURA.values()} - _curadas()
    assert sueltas <= set(tools.EXCLUDED_ROUTES)


def test_product_prices_drop_costs_like_the_curated_tools():
    con_costos = {e.path for e in lectura.LECTURA.values() if e.strip_costs}
    assert {"/api/productos", "/api/productos/{item_id}", "/api/productos/tienda", "/api/calculos"} <= con_costos


def test_a_products_reader_does_not_see_admin_product_screens(mcp_client, mcp_user, rol_admin, grant_permiso):
    grant_permiso(rol_admin, "productos.ver")
    conn = connect(mcp_client, mcp_user)

    listadas = {f["endpoint"] for f in _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {}))["endpoints"]}

    assert "productos" in listadas and "producto_specs" in listadas
    assert not {"productos_pricing_constants", "productos_markups_tienda_config", "productos_mla_banlist"} & listadas


def test_a_screen_behind_two_gates_needs_both(entradas, recorder, mcp_client, mcp_user, rol_admin, grant_permiso):
    # requiere: all of them, on top of one permiso_ui (e.g. a panel inside a page: the page's and the panel's gate).
    calls, _ = recorder
    grant_permiso(rol_admin, "pruebas.ver")
    conn = connect(mcp_client, mcp_user)

    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "doble"})
    assert result["isError"] is True and "pruebas.panel" in tool_text(result) and calls == []
    listadas = {f["endpoint"] for f in _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {}))["endpoints"]}
    assert "doble" not in listadas

    grant_permiso(rol_admin, "pruebas.panel")
    _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "doble"}))
    assert len(calls) == 1


def test_no_entry_makes_a_live_external_call(recorder, mcp_client, mcp_user, rol_admin, grant_permiso):
    # Inventario §3.1 rule 3: the ML detail goes in lite mode (local data only); pxq live is excluded.
    calls, _ = recorder
    assert "/api/pxq/{item_id}/live" in tools.EXCLUDED_ROUTES
    grant_permiso(rol_admin, "productos.ver")
    conn = connect(mcp_client, mcp_user)

    _json(
        call_tool(
            mcp_client,
            conn.headers,
            lectura.CONSULTAR,
            {"endpoint": "productos_mercadolibre", "argumentos": {"item_id": 7}},
        )
    )
    assert calls == [{"path": "/api/productos/7/mercadolibre", "params": {"lite": True}}]

    forzado = {"endpoint": "productos_mercadolibre", "argumentos": {"item_id": 7, "lite": False}}
    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, forzado)
    assert result["isError"] is True and "inválid" in tool_text(result) and len(calls) == 1


# ---------------------------------------------------------------- Ventas / Métricas (slice 4)


def test_ventas_y_metricas_entries_are_gated_by_their_dashboard():
    tplink = [e for e in lectura.LECTURA.values() if e.path.startswith("/api/dashboard-tplink/")]
    assert len(tplink) == 8 and all(e.permiso_ui == ("dashboard_tplink.ver",) for e in tplink)
    # The PDF operations are read through the curated ventas_por_fuera tool (owner: the curated tool wins).
    assert "ventas_fuera_pdf_operaciones_listado" not in lectura.LECTURA
    assert "/api/ventas-fuera-pdf/operaciones/listado" in tools.EXCLUDED_ROUTES
    assert not [
        p for p in GETS if p.startswith(("/api/dashboard-tplink", "/api/tienda-nube-reconcile")) and _pendiente(p)
    ]


def test_the_tn_reconciliation_report_is_excluded():
    # It runs a live GBP SOAP export (report 78) on every call: inventario §3.1 rule 3.
    assert "/api/tienda-nube-reconcile/reporte" in tools.EXCLUDED_ROUTES
    assert "tienda_nube_reconcile_reporte" not in lectura.LECTURA


TN_GATES = {
    "tienda_nube_reconcile_baneados": (
        ("admin.gestionar_tn_reconcile_banlist",),
        ("admin.ver_items_sin_mla", "admin.ver_tn_reconciliacion"),
    ),
    "tienda_nube_reconcile_categorias": (
        ("admin.gestionar_tn_publicacion",),
        ("admin.ver_items_sin_mla", "admin.ver_tn_reconciliacion"),
    ),
    "tienda_nube_reconcile_precio_tn": (
        ("admin.gestionar_tn_publicacion",),
        ("admin.ver_items_sin_mla", "admin.ver_tn_reconciliacion"),
    ),
    "tn_measurement_profiles": (("admin.gestionar_tn_perfiles",), ()),
}


def test_tn_entries_need_the_items_sin_mla_page_and_the_tn_tab():
    # The reconcile lists live in the TN tab (admin.ver_tn_reconciliacion) of /items-sin-mla (admin.ver_items_sin_mla);
    # measurement profiles are the /perfiles-medidas route (admin.gestionar_tn_perfiles).
    reales = {
        k: (e.permiso_ui, e.requiere)
        for k, e in lectura.LECTURA.items()
        if e.path.startswith(("/api/tienda-nube-reconcile", "/api/tn-measurement-profiles"))
    }
    assert reales == TN_GATES
    for screenless in ("/api/tienda-nube-reconcile/excepciones", "/api/tn-measurement-profiles/suggestion"):
        assert screenless in tools.EXCLUDED_ROUTES


# ---------------------------------------------------------------- Logística (slice 5)

CON_DESTINATARIOS = (
    "/api/etiquetas-envio",
    "/api/etiquetas-colecta",
    "/api/pedidos-local",
    "/api/pedidos-simple",
    "/api/turbo/envios",
    "/api/turbo/asignaciones/hoy",
)


CON_DESTINATARIOS_TODAS = (
    *CON_DESTINATARIOS,
    "/api/etiquetas-envio/lookup-pedido",
    "/api/turbo/envios/pendientes",
    "/api/turbo/envios/todos",
)
# Logística slice B: every GET under these prefixes is read with its screen permission or excluded with a reason.
RESTO_B = (*CON_DESTINATARIOS, "/api/codigos-postales", "/api/free-shipping-alerts")


def test_logistics_listings_with_recipients_are_read_with_their_web_gates():
    # Owner opt-in (inventario 7.2, "Sí, igual que en la web"): the recipient listings come back (slice C2). Only
    # pedidos-local stays out, for its live Tienda Nube call.
    con_destinatarios = [p for p in CON_DESTINATARIOS_TODAS if p not in ("/api/turbo/envios", "/api/pedidos-local")]
    leidas = {e.path for e in lectura.LECTURA.values()}
    assert [p for p in con_destinatarios if p not in leidas] == []
    assert not [p for p in con_destinatarios if p in tools.EXCLUDED_ROUTES]
    assert "Tienda Nube" in tools.EXCLUDED_ROUTES["/api/pedidos-local"]
    assert "Clientes" not in tools.EXCLUDED_ROUTES["/api/pedidos-local"]


def test_shipping_cost_files_live_calls_and_staff_activity_stay_excluded():
    assert "envios_flex.config" in tools.EXCLUDED_ROUTES["/api/etiquetas-envio/estadisticas"]
    for path in (
        "/api/etiquetas-envio/export",
        "/api/etiquetas-envio/{shipping_id}/etiqueta",
        "/api/etiquetas-colecta/{shipping_id}/etiqueta",
        "/api/etiquetas-envio/{shipping_id}/etiqueta-manual",
        "/api/pedidos-simple/{soh_id}/etiqueta-zpl",
        "/api/turbo/envios/{shipping_id}/detalle",
        "/api/etiquetas-envio/operaciones-masivas-logistica",
        "/api/etiquetas-envio/{shipping_id}/logistica/historial",
        "/api/etiquetas-envio/pistoleado/stats",
    ):
        assert path in tools.EXCLUDED_ROUTES, path


def test_slice_b_modules_are_decided():
    gets = [p for p in GETS if p.startswith(RESTO_B)]
    # 37: + the "Generar PDF" download of Envíos Flex and the label of Checkeo Colecta (excluded: files).
    assert len(gets) == 37 and not [p for p in gets if _pendiente(p)]
    decididas = _curadas() | set(tools.EXCLUDED_ROUTES) | {e.path for e in lectura.LECTURA.values()}
    assert sorted(p for p in gets if p not in decididas) == []


def test_seguimiento_de_envios_reads_the_colecta_days_without_the_preparation_screen(
    mcp_client, mcp_user, rol_admin, grant_permiso
):
    # /seguimiento-envios shows the same colecta calendar as the Checkeo colecta tab, behind its own route gate.
    for codigo in ("seguimiento_envios.ver", "envios_flex.ver"):
        grant_permiso(rol_admin, codigo)
    conn = connect(mcp_client, mcp_user)

    result = call_tool(
        mcp_client,
        conn.headers,
        lectura.CONSULTAR,
        {
            "endpoint": "logistica_etiquetas_colecta_estadisticas_por_dia",
            "argumentos": {"fecha_desde": "2026-12-01", "fecha_hasta": "2026-12-15"},
        },
    )

    assert result["isError"] is False, tool_text(result)


def test_logistics_entries_take_the_screen_permission_not_the_weaker_backend_gate():
    assert lectura.LECTURA["logistica_gestion_full_package"].permiso_ui == ("gestion_full.gestor",)
    assert lectura.LECTURA["logistica_pedidos_preparacion_resumen"].permiso_ui == ("produccion.ver_combos",)
    assert "/api/turbo/motoqueros" in tools.EXCLUDED_ROUTES
    assert not [
        p for p in GETS if p.startswith(("/api/gestion-full", "/api/prearmado", "/api/turbo/zonas")) and _pendiente(p)
    ]


PREP = ("ordenes.ver_preparacion",)
TURBO_GATE = ("ordenes.gestionar_turbo_routing",)
PREP_O_SEGUIMIENTO = ("ordenes.ver_preparacion", "seguimiento_envios.ver")
# Every Logística entry's gates (permiso_ui any-of, requiere all-of), read from the screens and endpoints (§4.4).
LOGISTICA_GATES = {
    "logistica_asignaciones_items_sin_mla": (("admin.ver_items_sin_mla",), ()),
    "logistica_asignaciones_usuarios_asignables": (
        ("admin.asignar_items_sin_mla", "admin.gestionar_asignaciones"),
        ("admin.ver_items_sin_mla",),
    ),
    "logistica_colectas": (("envios_flex.ver",), PREP),
    "logistica_colectas_siguiente_numero": (("envios_flex.ver",), PREP),
    "logistica_preparacion_etiquetas_ml": (("preparacion.etiquetas_ml",), PREP),
    "logistica_preparacion_etiquetas_ml_proximo_dia": (("preparacion.etiquetas_ml",), PREP),
    "logistica_equipos": (("productos.ver", "ml_ops.ver"), ()),
    "logistica_equipos_usuarios_disponibles": (("productos.ver", "ml_ops.ver"), ()),
    "logistica_equipos_miembros": (("productos.ver", "ml_ops.ver"), ()),
    "logistica_gestion_full": (("gestion_full.ver",), ()),
    "logistica_gestion_full_envios": (("gestion_full.ver",), ()),
    "logistica_gestion_full_envios_item": (("gestion_full.ver",), ()),
    "logistica_gestion_full_package": (("gestion_full.gestor",), ("gestion_full.ver",)),
    "logistica_gestion_full_unidades_caja_pendientes": (("gestion_full.depositos",), ("gestion_full.ver",)),
    "logistica_logisticas": (
        ("envios_flex.ver", "envios_flex.pistoleado", "pedidos.ver_pendientes", "envios_flex.config"),
        PREP,
    ),
    "logistica_transportes": (("envios_flex.ver", "pedidos.ver_pendientes", "envios_flex.config"), PREP),
    "logistica_pedidos_preparacion_resumen": (("produccion.ver_combos",), PREP),
    "logistica_pedidos_preparacion_tipos_envio": (("produccion.ver_combos",), ()),
    "logistica_pedidos_preparacion_componentes_item": (("produccion.ver_combos",), ()),
    "logistica_prearmado": (("produccion.prearmar_combos",), ()),
    "logistica_prearmado_combos_search": (("produccion.prearmar_combos",), ()),
    "logistica_prearmado_componentes_item": (("produccion.prearmar_combos",), ()),
    "logistica_prearmado_item": (("produccion.prearmar_combos",), ()),
    "logistica_prearmados_stats_armadas": (("produccion.ver_prearmadas_stats",), ()),
    "logistica_turbo_banlist": (TURBO_GATE, ()),
    "logistica_turbo_estadisticas": (TURBO_GATE, ()),
    "logistica_turbo_zonas": (TURBO_GATE, ()),
    # slice B
    "logistica_codigos_postales": (("envios_flex.ver_codigos_postales",), PREP),
    "logistica_codigos_postales_estadisticas": (("envios_flex.ver_codigos_postales",), PREP),
    "logistica_zonas": (("envios_flex.ver_codigos_postales",), PREP),
    "logistica_zonas_historial": (("envios_flex.ver_codigos_postales",), PREP),
    "logistica_etiquetas_colecta_estadisticas": (("envios_flex.ver",), PREP),
    "logistica_etiquetas_colecta_lotes": (("envios_flex.ver",), PREP),
    "logistica_etiquetas_colecta_estadisticas_por_dia": (PREP_O_SEGUIMIENTO, ("envios_flex.ver",)),
    "logistica_etiquetas_colecta_items": (PREP_O_SEGUIMIENTO, ("envios_flex.ver",)),
    "logistica_etiquetas_envio_check_updates": (PREP_O_SEGUIMIENTO, ("envios_flex.ver",)),
    "logistica_etiquetas_envio_estadisticas_por_dia": (("envios_flex.ver",), PREP),
    "logistica_etiquetas_envio_lotes": (("envios_flex.ver",), PREP),
    "logistica_etiquetas_envio_items": (("envios_flex.ver",), PREP),
    "logistica_canceladas_en_viaje": (("seguimiento_envios.ver",), ()),
    "logistica_pedidos_local_estadisticas": (("pedidos.ver_pendientes",), PREP),
    "logistica_pedidos_local_provincias": (("pedidos.ver_pendientes",), PREP),
    "logistica_pedidos_local_vendedores": (("pedidos.ver_pendientes",), PREP),
    "logistica_pedidos_simple_estadisticas": (("pedidos.ver_pendientes",), PREP),
    "logistica_pedidos_simple_provincias": (("pedidos.ver_pendientes",), PREP),
    "logistica_pedidos_simple_vendedores": (("pedidos.ver_pendientes",), PREP),
    # Slice C2: the listings with recipients (owner opt-in, inventario 7.2).
    "logistica_etiquetas_colecta": (PREP_O_SEGUIMIENTO, ("envios_flex.ver",)),
    "logistica_etiquetas_envio": (PREP_O_SEGUIMIENTO, ("envios_flex.ver",)),
    "logistica_etiquetas_envio_lookup_pedido": (("envios_flex.subir_etiquetas", "pedidos.crear_envio_flex"), PREP),
    "logistica_pedidos_simple": (("pedidos.ver_pendientes",), PREP),
    "logistica_turbo_asignaciones_hoy": (TURBO_GATE, ()),
    "logistica_turbo_envios_pendientes": (TURBO_GATE, ()),
    "logistica_turbo_envios_todos": (TURBO_GATE, ()),
}


def test_every_logistics_entry_has_the_gates_of_its_screen():
    reales = {k: (e.permiso_ui, e.requiere) for k, e in lectura.LECTURA.items() if e.modulo == "Logística"}
    assert reales == LOGISTICA_GATES
    assert "/api/turbo/asignaciones/resumen" in tools.EXCLUDED_ROUTES  # courier names: staff personal data


@pytest.mark.parametrize("clave", sorted(k for k, e in lectura.LECTURA.items() if e.requiere))
def test_a_two_gate_entry_is_denied_with_only_its_tab_permission(clave, mcp_client, mcp_user, rol_admin, grant_permiso):
    for codigo in lectura.LECTURA[clave].permiso_ui:
        grant_permiso(rol_admin, codigo)
    conn = connect(mcp_client, mcp_user)

    result = call_tool(
        mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": _sample_arguments(clave)}
    )

    assert result["isError"] is True and "Sin permiso: esta consulta" in tool_text(result), clave


def test_logistica_gestion_full_answers_like_the_screen(mcp_client, mcp_user, rol_admin, grant_permiso):
    from tests.mcp.conftest import app_login

    grant_permiso(rol_admin, "gestion_full.ver")
    conn = connect(mcp_client, mcp_user)
    pantalla = mcp_client.get("/api/gestion-full/envios", headers=app_login(mcp_client, mcp_user))
    assert pantalla.status_code == 200, pantalla.text

    data = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "logistica_gestion_full_envios"}))

    assert data == pantalla.json()


# ---------------------------------------------------------------- Tickets (owner allowed, own permissions)

TV = ("tickets.ver",)
TICKETS_GATES = {
    "tickets_tickets": (TV, ()),
    "tickets_tickets_board": (TV, ()),
    "tickets_tickets_mis_pendientes_count": (TV, ()),
    "tickets_tickets_item": (TV, ()),
    "tickets_tickets_adjuntos": (TV, ()),
    "tickets_tickets_historial": (TV, ()),
    "tickets_tickets_comentarios": (TV, ()),
    "tickets_tickets_propuestas": (TV, ()),
    "tickets_tickets_asignables": (TV, ("tickets.gestionar",)),
    "tickets_tickets_triage_ejemplos": (("tickets.triage.ejemplos",), ()),
    "tickets_sectores": (TV, ()),
    "tickets_sectores_tipos_ticket": (TV, ()),
    "tickets_sectores_workflows": (TV, ()),
    "tickets_sectores_usuarios": (("tickets.admin",), ("tickets.ver",)),
}


def test_every_tickets_entry_has_the_gates_of_its_screen():
    reales = {k: (e.permiso_ui, e.requiere) for k, e in lectura.LECTURA.items() if e.modulo == "Tickets"}
    assert reales == TICKETS_GATES
    assert not [p for p in GETS if p.startswith("/api/tickets/") and _pendiente(p)]


@pytest.fixture
def mcp_ticket_scope(db, mcp_user) -> tuple[int, int]:
    from app.tickets.models.sector_usuario import SectorUsuario
    from tests.tickets.test_board_endpoint import _make_ticket, _make_workflow

    sector, _, states, kind, _ = _make_workflow(db)
    other_sector, _, other_states, other_kind, creator = _make_workflow(db)
    db.add(SectorUsuario(sector_id=sector.id, usuario_id=mcp_user.id, activo=True))
    visible = _make_ticket(db, sector, kind, states[0], creator)
    hidden = _make_ticket(db, other_sector, other_kind, other_states[0], creator)
    return visible.id, hidden.id


def test_tickets_list_answers_like_the_screen(mcp_client, mcp_user, rol_admin, grant_permiso, mcp_ticket_scope) -> None:
    # The backend scopes which tickets a user sees; the MCP returns exactly that scope.
    from tests.mcp.conftest import app_login

    grant_permiso(rol_admin, "tickets.ver")
    conn = connect(mcp_client, mcp_user)
    pantalla = mcp_client.get(
        "/api/tickets/tickets", params={"page_size": tools.DEFAULT_PAGE}, headers=app_login(mcp_client, mcp_user)
    )
    assert pantalla.status_code == 200, pantalla.text

    data = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "tickets_tickets"}))

    assert data == pantalla.json()
    visible, hidden = mcp_ticket_scope
    ids = {ticket["id"] for ticket in data["items"]}
    assert visible in ids and hidden not in ids


TICKET_ID_ENTRIES = [
    pytest.param(key, entry, id=key)
    for key, entry in lectura.LECTURA.items()
    if entry.modulo == "Tickets" and "{ticket_id}" in entry.path
]


@pytest.mark.parametrize("key,entry", TICKET_ID_ENTRIES)
def test_mcp_per_ticket_entries_share_screen_visibility(
    mcp_client, mcp_user, rol_admin, grant_permiso, mcp_ticket_scope, key: str, entry: lectura.Entrada
) -> None:
    from tests.mcp.conftest import app_login

    grant_permiso(rol_admin, "tickets.ver")
    for permiso in entry.requiere:
        grant_permiso(rol_admin, permiso)
    conn = connect(mcp_client, mcp_user)
    headers = app_login(mcp_client, mcp_user)
    visible_id, hidden_id = mcp_ticket_scope

    def call(ticket_id: int) -> tuple:
        screen = mcp_client.get(entry.path.format(ticket_id=ticket_id), headers=headers)
        mcp = call_tool(
            mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": key, "argumentos": {"ticket_id": ticket_id}}
        )
        return screen, mcp

    visible_screen, visible_mcp = call(visible_id)
    assert visible_screen.status_code == 200
    assert _json(visible_mcp) == visible_screen.json()

    for ticket_id in (hidden_id, max(visible_id, hidden_id) + 1):
        screen, mcp = call(ticket_id)
        # Both cases echo the supplied ID in the same generic 404, never ticket data.
        expected = f"Ticket {ticket_id} no encontrado"
        assert screen.status_code == 404
        assert screen.json()["error"] == {"code": "NOT_FOUND", "message": expected}
        assert mcp["isError"] is True
        assert tool_text(mcp) == f"No encontrado: {expected}"


# ---------------------------------------------------------------- RRHH (owner allowed, own permissions)

RV = ("rrhh.ver",)
RHE = ("rrhh.ver_horas_extras",)
RRHH_GATES = {
    "rrhh_cumpleanos": (("cumpleanos.ver",), ()),
    "rrhh_cumpleanos_hoy": (("cumpleanos.ver",), ()),
    "rrhh_fichaje_mobile_estado": ((), ()),
    "rrhh_empleados": (RV, ()),
    "rrhh_empleados_contadores": (RV, ()),
    "rrhh_empleados_filtros_opciones": (RV, ()),
    "rrhh_empleados_item": (RV, ()),
    "rrhh_empleados_documentos": (RV, ()),
    "rrhh_empleados_historial": (RV, ()),
    "rrhh_empleados_datos_bancarios": (RV, ()),
    "rrhh_tipos_documento": (RV, ()),
    "rrhh_schema_legajo": (RV, ()),
    "rrhh_motivos_baja": (RV, ()),
    "rrhh_cuenta_corriente": (RV, ()),
    "rrhh_herramientas_item": (RV, ()),
    "rrhh_presentismo": (RV, ()),
    "rrhh_motivos_ausencia": (RV, ()),
    "rrhh_art": (RV, ()),
    "rrhh_art_item": (RV, ()),
    "rrhh_sanciones": (RV, ()),
    "rrhh_sanciones_item": (RV, ()),
    "rrhh_tipos_sancion": (RV, ()),
    "rrhh_textos_predefinidos_sancion": (RV, ()),
    "rrhh_sanciones_placeholders": (RV, ()),
    "rrhh_vacaciones_periodos": (RV, ()),
    "rrhh_vacaciones_solicitudes": (RV, ()),
    "rrhh_fichadas": (RV, ()),
    "rrhh_horarios": (RV, ()),
    "rrhh_horarios_excepciones": (RV, ()),
    "rrhh_horarios_empleados": (RV, ()),
    "rrhh_empleados_horarios": (RV, ()),
    "rrhh_hikvision_users_cache": (RV, ("rrhh.gestionar",)),
    "rrhh_horas_extras": (RHE, ()),
    "rrhh_horas_extras_alertas": (RHE, ()),
    "rrhh_horas_extras_resumen": (RHE, ()),
    "rrhh_horas_extras_item": (RHE, ()),
    "rrhh_horas_extras_historial_item": (RHE, ()),
    "rrhh_reportes_presentismo_mensual": (RV, ()),
    "rrhh_reportes_sanciones_periodo": (RV, ()),
    "rrhh_reportes_vacaciones_resumen": (RV, ()),
    "rrhh_reportes_cuenta_corriente_resumen": (RV, ()),
    "rrhh_reportes_horas_trabajadas": (RV, ()),
    "rrhh_reportes_horarios_documento": (RV, ("documentos.imprimir",)),
}


def test_every_rrhh_entry_has_the_gates_of_its_screen():
    reales = {k: (e.permiso_ui, e.requiere) for k, e in lectura.LECTURA.items() if e.modulo == "RRHH"}
    assert reales == RRHH_GATES


def test_rrhh_side_effects_live_calls_and_monthly_birthdays_stay_out():
    # The employee account GET creates the account and commits; the Hikvision users GET calls the device live.
    assert "/api/rrhh/cuenta-corriente/{empleado_id}" in tools.EXCLUDED_ROUTES
    assert "/api/rrhh/hikvision/usuarios" in tools.EXCLUDED_ROUTES
    assert "/api/odoo/calendario/cumpleanos" in tools.EXCLUDED_ROUTES
    assert not [p for p in GETS if p.startswith("/api/rrhh/") and _pendiente(p)]


def test_rrhh_employees_answer_like_the_screen(mcp_client, mcp_user, rol_admin, grant_permiso):
    from tests.mcp.conftest import app_login

    grant_permiso(rol_admin, "rrhh.ver")
    conn = connect(mcp_client, mcp_user)
    pantalla = mcp_client.get(
        "/api/rrhh/empleados", params={"page_size": tools.DEFAULT_PAGE}, headers=app_login(mcp_client, mcp_user)
    )
    assert pantalla.status_code == 200, pantalla.text

    data = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "rrhh_empleados"}))

    assert data == pantalla.json()


@pytest.fixture
def rrhh_login_employees(db, mcp_user, active_user):
    from datetime import date

    from app.models.rrhh_empleado import RRHHEmpleado

    today = date.today()
    own = RRHHEmpleado(
        nombre="Test",
        apellido="Caller",
        dni="100",
        legajo="100",
        usuario_id=mcp_user.id,
        fecha_ingreso=today,
        fecha_nacimiento=today,
        area="Private test area",
    )
    other = RRHHEmpleado(
        nombre="Another",
        apellido="Employee",
        dni="200",
        legajo="200",
        usuario_id=active_user.id,
        fecha_ingreso=today,
    )
    db.add_all([own, other])
    db.flush()
    return own, other


@pytest.mark.parametrize("endpoint", sorted(RRHH_LOGIN_ONLY))
def test_rrhh_login_only_entries_require_an_authenticated_connection(mcp_client, endpoint):
    from tests.mcp.conftest import rpc

    assert endpoint in lectura.LECTURA
    response = rpc(mcp_client, {}, "tools/call", {"name": lectura.CONSULTAR, "arguments": {"endpoint": endpoint}})
    assert response.status_code == 401


def test_rrhh_birthday_badge_only_returns_names_and_day(
    mcp_client, mcp_user, rol_admin, grant_permiso, rrhh_login_employees
):
    own, _ = rrhh_login_employees
    grant_permiso(rol_admin, "cumpleanos.ver")
    conn = connect(mcp_client, mcp_user)
    catalog = _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {"modulo": "RRHH"}))
    assert "rrhh_cumpleanos_hoy" in {row["endpoint"] for row in catalog["endpoints"]}
    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "rrhh_cumpleanos_hoy"})
    assert _json(result) == {
        "empleados": [{"nombre": own.nombre, "apellido": own.apellido, "dia": own.fecha_nacimiento.day}]
    }


def test_rrhh_month_birthdays_only_return_names_day_and_month(
    mcp_client, mcp_user, rol_admin, grant_permiso, rrhh_login_employees
):
    # The Cumpleaños screen (back 2026-12-15) needs only its own cumpleanos.ver; no legajo, birth year or age leaves.
    own, _ = rrhh_login_employees
    grant_permiso(rol_admin, "cumpleanos.ver")
    conn = connect(mcp_client, mcp_user)
    catalog = _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {"modulo": "RRHH"}))
    assert "rrhh_cumpleanos" in {row["endpoint"] for row in catalog["endpoints"]}
    mes = own.fecha_nacimiento.month
    result = call_tool(
        mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "rrhh_cumpleanos", "argumentos": {"mes": mes}}
    )
    assert _json(result) == {
        "empleados": [{"nombre": own.nombre, "apellido": own.apellido, "dia": own.fecha_nacimiento.day, "mes": mes}]
    }


def test_rrhh_mobile_status_only_reads_the_connected_users_employee(
    mcp_client, mcp_user, active_user, rrhh_login_employees, db
):
    from datetime import datetime

    from app.models.rrhh_fichada import RRHHFichada
    from app.routers.rrhh_fichaje_mobile import ART_TZ
    from tests.mcp.conftest import app_login

    own, other = rrhh_login_employees
    db.add(RRHHFichada(empleado_id=other.id, timestamp=datetime.now(ART_TZ), tipo="entrada", origen="mobile"))
    db.flush()
    path = "/api/rrhh/fichaje-mobile/estado"
    other_screen = mcp_client.get(path, headers=app_login(mcp_client, active_user))
    assert other_screen.status_code == 200, other_screen.text
    assert other_screen.json()["empleado_id"] == other.id
    assert other_screen.json()["fichadas_hoy"] == 1

    conn = connect(mcp_client, mcp_user)
    args = {"endpoint": "rrhh_fichaje_mobile_estado"}
    screen = mcp_client.get(path, headers=app_login(mcp_client, mcp_user))
    assert screen.status_code == 200, screen.text
    result = _json(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, args))
    assert result == screen.json()
    assert result["empleado_id"] == own.id
    assert result["fichadas_hoy"] == 0 and result["ultima_fichada"] is None

    for key, value in (("empleado_id", other.id), ("usuario_id", active_user.id)):
        denied = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {**args, "argumentos": {key: value}})
        assert denied["isError"] is True and "Argumentos inválidos" in tool_text(denied)


def test_whatsapp_chats_are_never_read_by_the_mcp():
    """Chats are personal data and some are familiar (handoffs/whatsapp-familiar-plan.md #27): every /api/whatsapp GET
    is excluded with a reason, none is a generic-reader entry, and the module is no longer pending."""
    whatsapp = {p for p in GETS if p.startswith("/api/whatsapp/")}
    assert whatsapp and not any(_pendiente(p) for p in whatsapp)
    assert whatsapp <= set(tools.EXCLUDED_ROUTES), sorted(whatsapp - set(tools.EXCLUDED_ROUTES))
    assert not [e.path for e in lectura.LECTURA.values() if e.path.startswith("/api/whatsapp")]


# ---------------------------------------------------------------- Sell in / sell out (owner: "acceso a todo")

SELL = (
    "/api/costo-si",
    "/api/dashboard-ml",
    "/api/ml-ventas-ops",
    "/api/rentabilidad-fuera",
    "/api/rentabilidad-tienda-nube",
    "/api/sell-in",
    "/api/sell-out",
    "/api/tacticals",
    "/api/ventas-fuera-ml",
    "/api/ventas-ml",
    "/api/ventas-tienda-nube",
)
SELL_ENTRADAS = sorted(k for k, e in lectura.LECTURA.items() if e.path.startswith(SELL))
# Files, not data: the screen downloads them; the MCP reads the same rows through the listing entries.
SELL_EXCLUIDAS = {
    "/api/ventas-ml/exportar-operaciones",
    "/api/ml-ventas-ops/sales/export",
    "/api/tacticals/{tactical_id}/cobranza/adjuntos/{adjunto_id}",
}


def test_sell_in_and_sell_out_are_decided_every_get_an_entry_or_a_file_export():
    sell = {p for p in GETS if p.startswith(SELL)}
    assert sell and not [p for p in sell if _pendiente(p)]
    assert not [p for p in lectura.PENDIENTES if p.startswith(SELL)]
    leidas = {e.path for e in lectura.LECTURA.values()} | _curadas()
    assert sell - leidas == SELL_EXCLUIDAS
    assert SELL_EXCLUIDAS <= set(tools.EXCLUDED_ROUTES)


def test_sell_entries_use_the_permission_of_their_screen():
    por_path = {e.path: e for e in lectura.LECTURA.values()}
    # /sell-in (App.jsx:152) holds sell in, sell out, tacticals and costo SI: sell_in.ver always.
    for prefijo in ("/api/sell-in", "/api/sell-out", "/api/tacticals", "/api/costo-si"):
        for path, e in por_path.items():
            if path.startswith(prefijo):
                assert "sell_in.ver" in (*e.permiso_ui, *e.requiere), path
    assert por_path["/api/sell-out/campanas"].permiso_ui == ("sell_out.ver",)
    assert por_path["/api/sell-in/compras/prefill"].permiso_ui == ("sell_in.gestionar",)
    assert por_path["/api/ventas-ml/stats"].permiso_ui == ("ventas_ml.ver_dashboard",)
    assert por_path["/api/ventas-ml"].requiere == ("ventas_ml.ver_rentabilidad",)
    assert por_path["/api/ventas-fuera-ml/stats"].permiso_ui == ("ventas_fuera.ver_dashboard",)
    assert por_path["/api/rentabilidad-fuera"].permiso_ui == ("ventas_fuera.ver_dashboard",)
    assert por_path["/api/ventas-tienda-nube/stats"].permiso_ui == ("ventas_tn.ver_dashboard",)
    assert por_path["/api/rentabilidad-tienda-nube"].permiso_ui == ("ventas_tn.ver_dashboard",)
    assert por_path["/api/ml-ventas-ops/packs/{pack_id}"].permiso_ui == ("ml_ops.ver",)
    # Costs leave like the curated tools when the endpoint does not mask them by its own permission.
    for path in (
        "/api/sell-in/compras/{compra_id}",
        "/api/costo-si/{item_id}",
        "/api/ventas-ml",
        "/api/ml-ventas-ops/packs/{pack_id}",
    ):
        assert por_path[path].strip_costs, path


@pytest.mark.parametrize("clave", SELL_ENTRADAS)
def test_each_sell_entry_is_403_without_its_screen_permission(clave, recorder, mcp_client, mcp_user):
    calls, _ = recorder
    conn = connect(mcp_client, mcp_user)  # mcp.conectar only
    result = call_tool(
        mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": _sample_arguments(clave)}
    )
    assert result["isError"] is True and "Sin permiso" in tool_text(result), clave
    assert calls == []  # denied before the app is called


def test_sell_out_needs_the_sell_in_screen_too(recorder, mcp_client, mcp_user, rol_admin, grant_permiso):
    calls, _ = recorder
    grant_permiso(rol_admin, "sell_out.ver")  # the endpoint would answer; the /sell-in screen would not open
    conn = connect(mcp_client, mcp_user)
    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "sell_out_campanas", "argumentos": {}})
    assert result["isError"] is True and "Sin permiso" in tool_text(result)
    assert calls == []


def test_sell_in_reader_lists_its_purchases(mcp_client, mcp_user, rol_admin, grant_permiso):
    grant_permiso(rol_admin, "sell_in.ver")
    conn = connect(mcp_client, mcp_user)
    result = call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "sell_in_compras", "argumentos": {}})
    assert result["isError"] is False, tool_text(result)
    catalogo = _json(call_tool(mcp_client, conn.headers, lectura.CATALOGO, {}))
    assert "sell_in_compras" in json.dumps(catalogo) and "ventas_ml_stats" not in json.dumps(catalogo)


# ---------------------------------------------------------------- The rest of the app, slice A


RESTO_A = (
    "/api/admin/",
    "/api/alertas",
    "/api/auditoria",
    "/api/auth/",
    "/api/buscar-productos-catalogo",
    "/api/comisiones/",
    "/api/commercial-transactions",
    "/api/document-templates",
    "/api/gbp-parser",
    "/api/marcas-pm/",
    "/api/mcp/",
    "/api/ml-catalog/",
    "/api/ml-ops/",
    "/api/notificaciones",
    "/api/oauth/",
    "/api/offset",
    "/api/permisos/",
    "/api/productos/{producto_id}/auditoria",
    "/api/roles",
    "/api/sounds",
    "/api/sse/",
    "/api/sync-ml/",
    "/api/tienda-nube/ordenes/clientes-reporte",
    "/api/tipo-cambio/",
    "/api/usuarios",
    "/api/vendedores-excluidos",
    "/api/weather/",
)
# Off on purpose (orchestrator 2026-12-15): session, transport, MCP and user administration, and the settings store.
SIEMPRE_FUERA = (
    "/api/auth/",
    "/api/oauth/",
    "/api/mcp/",
    "/api/admin/mcp/",
    "/api/sse/",
    "/api/sounds",
    "/api/weather/",
    "/api/gbp-parser",
    "/api/permisos/",
    "/api/roles",
    "/api/admin/configuracion",
)


def test_slice_a_modules_are_decided():
    gets = [p for p in GETS if p.startswith(RESTO_A)]
    assert gets and not [p for p in gets if _pendiente(p)]
    decididas = _curadas() | set(tools.EXCLUDED_ROUTES) | {e.path for e in lectura.LECTURA.values()}
    assert sorted(p for p in gets if p not in decididas) == []


def test_session_transport_and_user_admin_stay_excluded():
    # /api/usuarios/pms is the PM picker of the curated promo tools (promos_bulk), not user administration.
    usuarios = [p for p in GETS if p == "/api/usuarios" or p.startswith("/api/usuarios/")]
    fuera = [p for p in GETS if p.startswith(SIEMPRE_FUERA)] + [p for p in usuarios if p not in _curadas()]
    assert fuera and all(p in tools.EXCLUDED_ROUTES for p in fuera), [
        p for p in fuera if p not in tools.EXCLUDED_ROUTES
    ]
    assert not [e.path for e in lectura.LECTURA.values() if e.path in fuera]


def test_login_only_entries_are_the_screens_every_user_opens(mcp_client, mcp_user):
    conn = connect(mcp_client, mcp_user)  # mcp.conectar only
    for clave in sorted(RESTO_LOGIN_ONLY):
        result = call_tool(
            mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": _sample_arguments(clave)}
        )
        assert "Sin permiso" not in tool_text(result), (clave, tool_text(result))


def test_a_pm_searches_the_catalogue_only_within_their_brands(mcp_client, mcp_user, rol_ventas, grant_permiso, db):
    from app.models.marca_pm import MarcaPM
    from app.models.producto import ProductoERP

    db.add(ProductoERP(item_id=7101, codigo="DEMO-1", descripcion="Router demo", marca="TPLINK", categoria="Redes"))
    db.add(ProductoERP(item_id=7102, codigo="DEMO-2", descripcion="Parlante demo", marca="GAUSS", categoria="Audio"))
    db.add(MarcaPM(marca="TPLINK", categoria="Redes", usuario_id=mcp_user.id))
    # A PM, not an admin: ADMIN sees every brand (pm_scope.FULL_VIEW_CODIGOS).
    mcp_user.rol_id = rol_ventas.id
    db.flush()
    db.expire(mcp_user)
    for codigo in ("mcp.conectar", "sell_in.ver"):
        grant_permiso(rol_ventas, codigo)
    conn = connect(mcp_client, mcp_user)

    result = call_tool(
        mcp_client,
        conn.headers,
        lectura.CONSULTAR,
        {"endpoint": "buscar_productos_catalogo", "argumentos": {"q": "demo"}},
    )

    assert result["isError"] is False, tool_text(result)
    assert [p["codigo"] for p in json.loads(tool_text(result))] == ["DEMO-1"]


def test_notifications_are_the_callers_own_and_drop_costs_without_the_cost_permission(
    mcp_client, mcp_user, active_user, rol_admin, grant_permiso, db
):
    from app.models.notificacion import Notificacion

    db.add(Notificacion(user_id=mcp_user.id, tipo="markup_bajo", mensaje="Mine", costo_operacion=900, costo_actual=950))
    db.add(Notificacion(user_id=active_user.id, tipo="markup_bajo", mensaje="Someone else's", costo_operacion=10))
    db.flush()
    grant_permiso(rol_admin, "reportes.ver_notificaciones")
    grant_permiso(rol_admin, "notificaciones.ver")

    def leer() -> list[dict]:
        conn = connect(mcp_client, mcp_user)
        result = call_tool(
            mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": "notificaciones", "argumentos": {}}
        )
        assert result["isError"] is False, tool_text(result)
        cuerpo = json.loads(tool_text(result))
        return cuerpo["items"] if isinstance(cuerpo, dict) else cuerpo

    filas = leer()
    assert [f["mensaje"] for f in filas] == ["Mine"]
    assert not [k for f in filas for k in f if k.startswith("costo")], filas

    grant_permiso(rol_admin, "productos.ver_costos")
    assert leer()[0]["costo_operacion"] == 900


def _claves(valor) -> set[str]:
    if isinstance(valor, dict):
        return set(valor) | {k for v in valor.values() for k in _claves(v)}
    if isinstance(valor, list):
        return {k for v in valor for k in _claves(v)}
    return set()


def test_audit_rows_through_mcp_hide_the_same_costs_the_web_hides(mcp_client, mcp_user, rol_admin, grant_permiso, db):
    # One rule for the web and the AI: the endpoints mask the rows (services.auditoria_costos), the reader adds none.
    from app.models.auditoria import Auditoria, TipoAccion

    venta = {"origen": "metrica", "metrica_id": 1, "tipo_comprobante": "FB", "numero_comprobante": "0001-1"}
    db.add(
        Auditoria(
            item_id=7201,
            usuario_id=mcp_user.id,
            tipo_accion=TipoAccion.VENTA_COSTO_EDITADO,
            valores_anteriores={"venta": venta, "costo_unitario": "100.00", "costo_total": "200.00"},
            valores_nuevos={"venta": venta, "costo_unitario": "120.00", "costo_total": "240.00"},
        )
    )
    db.add(
        Auditoria(
            item_id=7201,
            usuario_id=mcp_user.id,
            tipo_accion=TipoAccion.MODIFICAR_PRECIO_CLASICA,
            valores_anteriores={"precio": 1000, "costo": 10.5, "costo_si": 8.1, "markup": 20, "detalle": {"ppp": 9.8}},
            valores_nuevos={"precio": 1100, "costo_ars": 12000, "costo_si": 8.2, "markup": 25, "detalle": {"ppp": 9.9}},
        )
    )
    db.flush()
    for codigo in ("productos.ver", "productos.ver_auditoria"):
        grant_permiso(rol_admin, codigo)
    lecturas = {
        "producto_auditoria": {"producto_id": 7201},
        "auditoria_ultimos_cambios": {},
        "auditoria": {"item_id": 7201},
    }
    ocultas = {"costo", "costo_ars", "ppp", "costo_unitario", "costo_total"}

    def leer(clave: str):
        conn = connect(mcp_client, mcp_user)
        result = call_tool(
            mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": lecturas[clave]}
        )
        assert result["isError"] is False, (clave, tool_text(result))
        return json.loads(tool_text(result))

    for clave in lecturas:
        claves = _claves(leer(clave))
        # The rows are there, with what the web shows every user (costo SI, markup), and no cost it hides.
        assert {"precio", "venta", "costo_si", "markup"} <= claves, (clave, claves)
        assert not claves & ocultas, (clave, claves)

    grant_permiso(rol_admin, "productos.ver_costos")
    grant_permiso(rol_admin, "ventas_fuera.ver_costo")
    for clave in lecturas:
        claves = _claves(leer(clave))
        assert ocultas <= claves, (clave, claves)


# ---------------------------------------------------------------- Clientes, cuentas corrientes, consultas, caja (slice C)

# Every GET under these prefixes is read with its web screen gate or excluded with a reason.
RESTO_C = (
    "/api/clientes",
    "/api/cuentas-corrientes",
    "/api/consultas",
    "/api/administracion-caja",
    "/api/administracion/bancos",
)
_CLIENTES = (("clientes.ver",), ())
_CTAS_CTES = (("reportes.ver_cuentas_corrientes",), ())
_RANKING = (("consultas.ver_ranking", "consultas.ver_mi_ranking"), ())
_CAJA = (("administracion.ver_caja",), ())
# The backend asks only a login for /api/clientes and /api/cuentas-corrientes; the MCP takes the screen's gate.
SLICE_C_GATES = {
    "/api/clientes": _CLIENTES,
    "/api/clientes/{cust_id}": _CLIENTES,
    "/api/clientes/campos-disponibles": _CLIENTES,
    "/api/clientes/filtros/provincias": _CLIENTES,
    "/api/clientes/filtros/condiciones-fiscales": _CLIENTES,
    "/api/clientes/filtros/sucursales": _CLIENTES,
    "/api/clientes/filtros/vendedores": _CLIENTES,
    "/api/clientes/alta/opciones": (("clientes.crear",), ()),
    "/api/clientes/alta/buscar": (("clientes.crear",), ()),
    "/api/clientes/asignacion/vendedores": (("clientes.asignar_vendedor",), ()),
    "/api/cuentas-corrientes/sucursales": _CTAS_CTES,
    "/api/cuentas-corrientes/proveedores": _CTAS_CTES,
    "/api/cuentas-corrientes/clientes": _CTAS_CTES,
    "/api/consultas/ranking": _RANKING,
    "/api/consultas/ranking/stock-status": _RANKING,
    "/api/consultas/ranking/resumen": _RANKING,
    "/api/consultas/ranking/kpis": _RANKING,
    "/api/consultas/ranking/facets": _RANKING,
    "/api/administracion-caja/cajas": _CAJA,
    "/api/administracion-caja/cajas/{caja_id}": _CAJA,
    "/api/administracion-caja/cajas/{caja_id}/movimientos": _CAJA,
    "/api/administracion-caja/categorias": _CAJA,
    "/api/administracion-caja/tipo-documentos": _CAJA,
    "/api/administracion-caja/movimientos/{mov_id}/documentos": _CAJA,
    "/api/administracion-caja/tags": _CAJA,
    "/api/administracion/bancos": _CAJA,
    "/api/administracion/bancos/{banco_id}": _CAJA,
    "/api/administracion/bancos/{banco_id}/movimientos": _CAJA,
}
SLICE_C_ARCHIVOS = ("/api/cuentas-corrientes/exportar", "/api/administracion-caja/archivos/{archivo_id}")
# Live calls to an outside service stay out (§3.1 rule 3): the ARCA A13 prefill of a new DNI customer.
SLICE_C_VIVOS = ("/api/clientes/alta/padron",)


def test_slice_c_modules_are_decided():
    gets = [p for p in GETS if p.startswith(RESTO_C)]
    assert sorted(gets) == sorted([*SLICE_C_GATES, *SLICE_C_ARCHIVOS, *SLICE_C_VIVOS])
    assert not [p for p in gets if _pendiente(p)]


def test_slice_c_entries_take_the_web_screen_gate():
    reales = {e.path: (e.permiso_ui, e.requiere) for e in lectura.LECTURA.values() if e.path.startswith(RESTO_C)}
    assert reales == SLICE_C_GATES


def test_slice_c_files_stay_excluded():
    for path in SLICE_C_ARCHIVOS:
        assert "file" in tools.EXCLUDED_ROUTES.get(path, ""), path


def test_slice_c_live_calls_stay_excluded():
    for path in SLICE_C_VIVOS:
        assert "live call" in tools.EXCLUDED_ROUTES.get(path, ""), path


def _clave(path: str) -> str:
    return next(k for k, e in lectura.LECTURA.items() if e.path == path)


def test_customer_contact_data_is_read_as_the_clientes_screen_shows_it(
    mcp_client, mcp_user, rol_admin, grant_permiso, db
):
    # Owner (inventario 7.2): customer contact data through the MCP exactly when the web shows it.
    from app.models.tb_customer import TBCustomer

    db.add(
        TBCustomer(
            comp_id=1,
            cust_id=900001,
            cust_name="MCP Test Customer",
            cust_taxnumber="20-00000000-0",
            cust_address="Calle Falsa 123",
            cust_email="mcp.customer@example.com",
            cust_cellphone="000-TEST",
        )
    )
    db.flush()
    pedido = {"endpoint": _clave("/api/clientes"), "argumentos": {}}

    sin = call_tool(mcp_client, connect(mcp_client, mcp_user).headers, lectura.CONSULTAR, pedido)
    assert sin["isError"] is True and "Sin permiso" in tool_text(sin)

    grant_permiso(rol_admin, "clientes.ver")
    con = call_tool(mcp_client, connect(mcp_client, mcp_user).headers, lectura.CONSULTAR, pedido)
    texto = tool_text(con)
    assert con["isError"] is False, texto
    for dato in ("mcp.customer@example.com", "000-TEST", "Calle Falsa 123", "20-00000000-0"):
        assert dato in texto, dato


@pytest.mark.parametrize(("permiso", "propio"), [("consultas.ver_mi_ranking", True), ("consultas.ver_ranking", False)])
def test_ranking_through_mcp_keeps_the_calling_users_scope(
    permiso, propio, mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch
):
    # A ver_mi_ranking user sees only their own PM rows on the web; the MCP calls the endpoint as that user.
    from app.routers import consultas

    vistos: list = []
    real = consultas._scope_user_id

    def espia(current_user, db):
        vistos.append(real(current_user, db))
        return vistos[-1]

    monkeypatch.setattr(consultas, "_scope_user_id", espia)
    grant_permiso(rol_admin, permiso)
    conn = connect(mcp_client, mcp_user)

    call_tool(
        mcp_client,
        conn.headers,
        lectura.CONSULTAR,
        {"endpoint": _clave("/api/consultas/ranking/facets"), "argumentos": {}},
    )

    assert vistos == [mcp_user.id if propio else None]


# ---------------------------------------------------------------- Logística recipients (slice C2)


def test_the_envios_flex_listing_hides_shipping_cost_like_the_web(
    mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch
):
    # The web hides costo_envio/costo_override behind envios_flex.config (TabEnviosFlex.jsx:118); the backend sends
    # them to every envios_flex.ver holder, so the MCP drops them on that same permission, not productos.ver_costos.
    async def _get(path, params, username):
        return [{"shipping_id": 1, "mlreceiver_name": "Destinatario", "costo_envio": 4500.0, "costo_override": None}]

    monkeypatch.setattr(tools, "_get", _get)
    for codigo in ("ordenes.ver_preparacion", "envios_flex.ver", "productos.ver_costos"):
        grant_permiso(rol_admin, codigo)
    pedido = {"endpoint": "logistica_etiquetas_envio", "argumentos": {}}

    sin = tool_text(call_tool(mcp_client, connect(mcp_client, mcp_user).headers, lectura.CONSULTAR, pedido))
    assert "Destinatario" in sin and "costo_envio" not in sin and "costo_override" not in sin

    grant_permiso(rol_admin, "envios_flex.config")
    con = tool_text(call_tool(mcp_client, connect(mcp_client, mcp_user).headers, lectura.CONSULTAR, pedido))
    assert "costo_envio" in con and "4500" in con


def test_the_cost_permission_of_other_entries_is_still_productos_ver_costos():
    otras = {e.permiso_costos for k, e in lectura.LECTURA.items() if k != "logistica_etiquetas_envio"}
    assert otras == {lectura.PERMISO_VER_COSTOS}
    assert "envios_flex.config" in lectura.codigos()


@pytest.mark.parametrize(
    ("clave", "respuesta", "del_personal"),
    [
        (
            "logistica_turbo_asignaciones_hoy",
            [
                {
                    "motoquero_id": 7,
                    "nombre": "Courier Name",
                    "activo": True,
                    "envios": [{"destinatario": "Destinatario"}],
                }
            ],
            ("nombre", "activo"),
        ),
        (
            "logistica_turbo_envios_pendientes",
            [{"mlshippingid": "1", "mlreceiver_name": "Destinatario", "motoquero_nombre": "Courier Name"}],
            ("motoquero_nombre",),
        ),
        (
            "logistica_turbo_envios_todos",
            {"envios": [{"mlshippingid": "1", "destinatario": "Destinatario", "asignado_a": "Courier Name"}]},
            ("asignado_a",),
        ),
    ],
)
def test_turbo_listings_show_recipients_but_not_courier_names(
    clave, respuesta, del_personal, mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch
):
    # The owner opted in to customer data, not staff data: courier names stay out (as /turbo/motoqueros and
    # /turbo/asignaciones/resumen, excluded as staff personal data).
    async def _get(path, params, username):
        return respuesta

    monkeypatch.setattr(tools, "_get", _get)
    grant_permiso(rol_admin, "ordenes.gestionar_turbo_routing")
    conn = connect(mcp_client, mcp_user)

    texto = tool_text(call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": {}}))

    assert "Destinatario" in texto and "Courier Name" not in texto
    assert lectura.LECTURA[clave].drop_keys == del_personal


def test_the_envios_flex_listing_drops_staff_names(mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch):
    # Who scanned, flagged, returned or created a shipment is staff data, not in the customer-data opt-in.
    personal = ("pistoleado_operador_nombre", "flag_envio_usuario_nombre", "retornado_usuario_nombre")
    personal += ("creado_por_usuario_nombre", "visita_cobrada_usuario_nombre")

    async def _get(path, params, username):
        return [{"shipping_id": 1, "mlreceiver_name": "Destinatario", **dict.fromkeys(personal, "Staff Name")}]

    monkeypatch.setattr(tools, "_get", _get)
    for codigo in ("ordenes.ver_preparacion", "envios_flex.ver"):
        grant_permiso(rol_admin, codigo)
    pedido = {"endpoint": "logistica_etiquetas_envio", "argumentos": {}}

    texto = tool_text(call_tool(mcp_client, connect(mcp_client, mcp_user).headers, lectura.CONSULTAR, pedido))

    assert "Destinatario" in texto and "Staff Name" not in texto
    assert set(personal) <= set(lectura.LECTURA["logistica_etiquetas_envio"].drop_keys)


def test_cancelled_in_transit_drops_who_scanned_or_marked_it():
    # The same people Envíos Flex drops, here inside each mark.
    mark = {"at": "2026-12-30", "by": "Persona Demo"}
    parcel = {"shipping_id": "1", "scanned_by": "Persona Demo", "lost": mark, "back": {**mark, "was_lost": mark}}
    board = {"parcels": [parcel], "loose": [{"id": 1, **mark}], "total": 1}
    seen = tools.drop_keys(board, lectura.LECTURA["logistica_canceladas_en_viaje"].drop_keys)
    assert "Persona Demo" not in str(seen)
    assert seen["parcels"][0]["back"]["was_lost"] == {"at": "2026-12-30"}


def _colecta(n):
    return [{"shipping_id": i, "mlreceiver_name": f"Destinatario {i}"} for i in range(n)]


def _asignaciones(por_motoquero):
    return {
        "fecha": "2026-12-16",
        "total_asignaciones": sum(por_motoquero),
        "motoqueros": [
            {"motoquero_id": m, "total_envios": n, "envios": [{"mlshippingid": f"{m}-{i}"} for i in range(n)]}
            for m, n in enumerate(por_motoquero)
        ],
    }


@pytest.mark.parametrize(
    ("clave", "permisos", "respuesta"),
    [
        ("logistica_etiquetas_colecta", ("ordenes.ver_preparacion", "envios_flex.ver"), _colecta(120)),
        ("logistica_turbo_asignaciones_hoy", ("ordenes.gestionar_turbo_routing",), _asignaciones([30, 60, 30])),
    ],
)
def test_unpaged_recipient_listings_are_sliced_by_the_mcp(
    clave, permisos, respuesta, mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch
):
    # These endpoints have no limit/page_size, so the MCP pages the answer itself: 50 rows at most, offset paging,
    # with total and has_more so the assistant knows there is more.
    async def _get(path, params, username):
        assert "limit" not in params and "offset" not in params  # never forwarded to the endpoint
        return respuesta

    monkeypatch.setattr(tools, "_get", _get)
    for codigo in permisos:
        grant_permiso(rol_admin, codigo)
    headers = connect(mcp_client, mcp_user).headers

    def leer(argumentos):
        texto = tool_text(
            call_tool(mcp_client, headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": argumentos})
        )
        return json.loads(texto)

    def filas(r):
        if "items" in r:
            return r["items"]
        return [e for m in r["motoqueros"] for e in m["envios"]]

    primera = leer({"limit": 50})
    assert len(filas(primera)) == 50 and primera["total"] == 120 and primera["has_more"] is True
    ultima = leer({"limit": 50, "offset": 100})
    assert len(filas(ultima)) == 20 and ultima["has_more"] is False
    assert len(filas(leer({}))) == tools.DEFAULT_PAGE
    assert "limit" in tool_text(
        call_tool(mcp_client, headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": {"limit": 51}})
    )
    if clave == "logistica_turbo_asignaciones_hoy":
        # The window crosses couriers: 30 of the first, 20 of the second; empty groups are left out.
        assert [len(m["envios"]) for m in primera["motoqueros"]] == [30, 20]
        assert [len(m["envios"]) for m in ultima["motoqueros"]] == [20]


# ---------------------------------------------------------------- slice D: RMA, claims, seriales, ml-ads, ml-bot

RESTO_D = (
    "/api/claims-dashboard",
    "/api/ml-ads",
    "/api/ml-bot",
    "/api/rma-control-deposito",
    "/api/rma-proveedores",
    "/api/rma-seguimiento",
    "/api/seriales",
)
_RMA = (("rma.ver",), ())
_RMA_ENVIOS = (("rma.ver",), ("rma.gestionar",))  # tabs behind puedeGestionar inside /rma (Rma.jsx:234,243)
_ADS = (("ml_ads.ver",), ("ml_metricas.ver_ganancia",))  # route ml_ads.ver (its own), every tab ver_ganancia
_CUPONES = (("ml_ads.ver_cupones",), ())  # ML Ads > Cupones: its own permission (owner 21/12)
_BOT = (("ml_bot.ver",), ())
_BOT_MENSAJES = (("ml_bot.ver",), ("ml_bot.messages.ver",))
_BOT_PENDIENTES = (("ml_bot.ver",), ("ml_bot.admin_pending.ver",))
_TRAZA = (("traza.ver",), ())
_RS = "/api/rma-seguimiento"
SLICE_D_GATES = {
    "/api/claims-dashboard": _RMA,
    "/api/claims-dashboard/stats": _RMA,
    "/api/ml-ads/by-mla": _ADS,
    "/api/ml-ads/by-product": _ADS,
    "/api/ml-ads/account-level": _ADS,
    "/api/ml-ads/display": _ADS,
    "/api/ml-ads/cupones": _CUPONES,
    "/api/ml-ads/cupones/campanias": _CUPONES,
    "/api/ml-ads/cupones/pagados-ml": _CUPONES,
    "/api/ml-ads/campaigns": _ADS,
    "/api/ml-ads/contributions": _ADS,
    "/api/ml-ads/contributions/{contribution_id}/history": _ADS,
    "/api/ml-ads/contributions/preview": _ADS,
    "/api/ml-bot/questions/fallback-reason-counts": _BOT,
    "/api/ml-bot/questions": _BOT,
    "/api/ml-bot/questions/{question_id}/buyer-history": _BOT,
    "/api/ml-bot/status": _BOT,
    "/api/ml-bot/messages": _BOT_MENSAJES,
    "/api/ml-bot/messages/order-context": _BOT_MENSAJES,
    "/api/ml-bot/examples": (("ml_bot.ver",), ("ml_bot.config",)),
    "/api/ml-bot/admin-pending": _BOT_PENDIENTES,
    "/api/ml-bot/admin-pending/{request_id}": _BOT_PENDIENTES,
    "/api/rma-control-deposito/": (("rma.control_deposito",), ()),
    "/api/rma-control-deposito/stats": (("rma.control_deposito",), ()),
    "/api/rma-proveedores": _RMA,
    "/api/rma-proveedores/{proveedor_id}": _RMA,
    f"{_RS}/opciones": _RMA,
    f"{_RS}/opciones/categorias": (("rma.ver",), ("rma.admin_opciones",)),
    f"{_RS}/depositos": _RMA,
    f"{_RS}/productos/buscar": _RMA,
    _RS: _RMA,
    f"{_RS}/para-borrar": _RMA,
    f"{_RS}/{{caso_id}}": _RMA,
    f"{_RS}/{{caso_id}}/historial": _RMA,
    f"{_RS}/stats/resumen": _RMA,
    f"{_RS}/stats/detallado": _RMA,
    f"{_RS}/stats/drill-down": _RMA,
    f"{_RS}/envios-proveedor/pendientes": _RMA_ENVIOS,
    f"{_RS}/envios-cliente/pendientes": _RMA_ENVIOS,
    "/api/seriales/traza/cliente/{cust_id}": _TRAZA,
    "/api/seriales/traza/cliente-dni/{taxnumber}": _TRAZA,
    "/api/seriales/traza/cliente-ml/{nickname}": _TRAZA,
    "/api/seriales/traza/factura": _TRAZA,
    "/api/seriales/traza/factura-detalle/{ct_transaction}": _TRAZA,
}
# Live calls that also write in a GET, binary proxies and the bot's free key/value settings.
SLICE_D_EXCLUIDAS = {
    "/api/claims-dashboard/{claim_id}": "live",
    "/api/seriales/traza/{serial}": "live",
    "/api/seriales/traza/ml/{ml_id}": "live",
    "/api/seriales/claims/{claim_id}/messages": "live",
    "/api/seriales/orders/{order_id}/messages": "live",
    "/api/seriales/ml-attachment": "file",
    "/api/seriales/ml-claim-attachment": "file",
    "/api/ml-bot/config": "key/value",
}


def test_slice_d_modules_are_decided():
    gets = [p for p in GETS if p.startswith(RESTO_D)]
    assert sorted(gets) == sorted([*SLICE_D_GATES, *SLICE_D_EXCLUIDAS])
    assert lectura.PENDIENTES == ()


def test_slice_d_entries_take_the_web_screen_gate():
    reales = {e.path: (e.permiso_ui, e.requiere) for e in lectura.LECTURA.values() if e.path.startswith(RESTO_D)}
    assert reales == SLICE_D_GATES


def test_slice_d_live_calls_files_and_settings_stay_excluded():
    for path, motivo in SLICE_D_EXCLUIDAS.items():
        assert motivo in tools.EXCLUDED_ROUTES.get(path, ""), path


@pytest.mark.parametrize(
    ("path", "permisos", "respuesta", "staff"),
    [
        (
            _RS,
            ("rma.ver",),
            {"items": [{"id": 1, "cliente_nombre": "Cliente Final", "creado_por_nombre": "Staff Name"}]},
            "creado_por_nombre",
        ),
        (
            f"{_RS}/{{caso_id}}/historial",
            ("rma.ver",),
            [{"estado": "recibido", "usuario_nombre": "Staff Name", "cliente_nombre": "Cliente Final"}],
            "usuario_nombre",
        ),
        (
            f"{_RS}/para-borrar",
            ("rma.ver",),
            {"items": [{"cliente_nombre": "Cliente Final", "borrar_revisado_por_nombre": "Staff Name"}]},
            "borrar_revisado_por_nombre",
        ),
        (
            f"{_RS}/stats/drill-down",
            ("rma.ver",),
            {"equipos": [{"cliente_nombre": "Cliente Final", "timeline": [{"usuario_nombre": "Staff Name"}]}]},
            "usuario_nombre",
        ),
        (
            "/api/ml-ads/contributions",
            ("ml_metricas.ver", "ml_metricas.ver_ganancia", "ml_ads.ver"),
            {"contributions": [{"id": 1, "brand": "Cliente Final", "loaded_by": "Staff Name", "edited_by": "X"}]},
            "loaded_by",
        ),
        (
            "/api/ml-ads/contributions/{contribution_id}/history",
            ("ml_metricas.ver", "ml_metricas.ver_ganancia", "ml_ads.ver"),
            {"events": [{"action": "Cliente Final", "user": "Staff Name"}]},
            "user",
        ),
    ],
)
def test_slice_d_drops_staff_names_and_keeps_what_the_web_shows(
    path, permisos, respuesta, staff, mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch
):
    # Owner (slice D): staff names are dropped by default, as in C2; customer data stays as the web shows it.
    async def _get(p, params, username):
        return respuesta

    monkeypatch.setattr(tools, "_get", _get)
    for codigo in permisos:
        grant_permiso(rol_admin, codigo)
    clave = _clave(path)
    argumentos = {k: 1 for k in ("caso_id", "contribution_id") if f"{{{k}}}" in path}
    if path == "/api/ml-ads/contributions":
        argumentos |= {"date_from": "2026-12-01", "date_to": "2026-12-15"}
    if path.endswith("/drill-down"):
        argumentos |= {"dimension": "proveedor", "valor": "1"}
    pedido = {"endpoint": clave, "argumentos": argumentos}

    texto = tool_text(call_tool(mcp_client, connect(mcp_client, mcp_user).headers, lectura.CONSULTAR, pedido))

    assert "Cliente Final" in texto and "Staff Name" not in texto
    assert staff in lectura.LECTURA[clave].drop_keys


def test_unpaged_slice_d_lists_inside_a_dict_are_sliced_by_the_mcp(
    mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch
):
    # /ml-ads/campaigns has no limit/page_size and answers {"campaigns": [...], ...}: 50 rows at most per call.
    async def _get(path, params, username):
        assert "limit" not in params and "offset" not in params
        return {"date_from": "2026-12-01", "campaigns": [{"campaign_id": i} for i in range(120)]}

    monkeypatch.setattr(tools, "_get", _get)
    for codigo in ("ml_metricas.ver", "ml_metricas.ver_ganancia", "ml_ads.ver"):
        grant_permiso(rol_admin, codigo)
    headers = connect(mcp_client, mcp_user).headers
    fechas = {"date_from": "2026-12-01", "date_to": "2026-12-15"}

    def leer(extra):
        pedido = {"endpoint": _clave("/api/ml-ads/campaigns"), "argumentos": {**fechas, **extra}}
        return json.loads(tool_text(call_tool(mcp_client, headers, lectura.CONSULTAR, pedido)))

    primera = leer({"limit": 50})
    assert len(primera["campaigns"]) == 50 and primera["total"] == 120 and primera["has_more"] is True
    assert primera["date_from"] == "2026-12-01"
    ultima = leer({"limit": 50, "offset": 100})
    assert len(ultima["campaigns"]) == 20 and ultima["has_more"] is False


def test_slice_rows_pages_a_list_under_one_key():
    pagina = tools.slice_rows({"x": 1, "rows": list(range(7))}, "rows", 5, 5)
    assert pagina == {"x": 1, "rows": [5, 6], "total": 7, "offset": 5, "has_more": False}
    assert tools.slice_rows({"otra": []}, "rows", 0, 5) == {"otra": []}


def test_the_rma_case_history_is_sliced_by_the_mcp(mcp_client, mcp_user, rol_admin, grant_permiso, monkeypatch):
    # /rma-seguimiento/{caso_id}/historial answers a bare list with no limit: the MCP pages it, 50 rows at most.
    async def _get(path, params, username):
        assert "limit" not in params and "offset" not in params
        return [{"estado": f"e{i}", "usuario_nombre": "Staff Name"} for i in range(70)]

    monkeypatch.setattr(tools, "_get", _get)
    grant_permiso(rol_admin, "rma.ver")
    headers = connect(mcp_client, mcp_user).headers

    def leer(extra):
        pedido = {"endpoint": "rma_caso_historial", "argumentos": {"caso_id": 1, **extra}}
        return tool_text(call_tool(mcp_client, headers, lectura.CONSULTAR, pedido))

    primera = json.loads(leer({"limit": 50}))
    assert len(primera["items"]) == 50 and primera["total"] == 70 and primera["has_more"] is True
    ultima = json.loads(leer({"limit": 50, "offset": 50}))
    assert len(ultima["items"]) == 20 and ultima["has_more"] is False
    assert "Staff Name" not in leer({})
    assert "limit" in leer({"limit": 51})


@pytest.fixture()
def guid_de_postgres():
    """SQLite has no UUID type: the row is stored without its `ct_guid` and read with one, like Postgres gives it."""
    guid = uuid.uuid4()

    def _con_guid(fila, *_) -> None:
        set_committed_value(fila, "ct_guid", guid)

    for evento in ("load", "refresh"):
        event.listen(CommercialTransaction, evento, _con_guid)
    yield guid
    for evento in ("load", "refresh"):
        event.remove(CommercialTransaction, evento, _con_guid)


def test_erp_transactions_answer_through_the_mcp_with_the_admin_panel_permission(
    db, mcp_client, mcp_user, rol_admin, grant_permiso, guid_de_postgres
):
    """The assistant is their only caller: the endpoints ask for the same permission as these entries, and a stored
    `ct_guid` (a UUID on every synced row) comes back as text."""
    db.add(CommercialTransaction(comp_id=1, ct_transaction=7101, ct_date=datetime(2026, 12, 1)))
    db.commit()
    conn = connect(mcp_client, mcp_user)

    def consultar(clave: str) -> dict:
        return call_tool(mcp_client, conn.headers, lectura.CONSULTAR, {"endpoint": clave, "argumentos": {}})

    assert "Sin permiso" in tool_text(consultar("commercial_transactions"))

    grant_permiso(rol_admin, "admin.ver_panel")
    filas, stats = consultar("commercial_transactions"), consultar("commercial_transactions_stats")

    assert filas["isError"] is False, tool_text(filas)
    assert f'"ct_guid":"{guid_de_postgres}"' in tool_text(filas).replace(": ", ":")
    assert stats["isError"] is False, tool_text(stats)
    assert '"total_transacciones":1' in tool_text(stats).replace(": ", ":")
