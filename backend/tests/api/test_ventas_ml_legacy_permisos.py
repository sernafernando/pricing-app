"""The old ML dashboard's API answers only with its screen permission, and its cost only with the cost permission
(metricas-vendedor-scope, 09/12).

`/dashboard-ml/*`, `/ventas-ml/*` and `/rentabilidad*` were the API of the old Métricas ML screen
(`/dashboard-metricas-ml`, gated by `ventas_ml.ver_dashboard`, and its Rentabilidad tab, `ventas_ml.ver_rentabilidad`).
They asked only for a login: the brand scope (`pm_scope`) was their only bound, so granting
`ventas_ml.ver_todas_marcas` to a role (the sellers, 09/12) opened every brand's sales, costs and profit to anyone of
it calling the API directly.

- Every endpoint asks the screen's permission, `ventas_ml.ver_dashboard`.
- Every endpoint that returns cost, ganancia or markup also asks `ventas_ml.ver_rentabilidad`.
- `/dashboard-ml/metricas-generales` also feeds the navbar's "facturado hoy", a link to Métricas ML: it takes either
  permission that opens Métricas ML (`ml_metricas.ver` or `ventas_ml.ver_dashboard`, `puedeVerMl`), and its cost,
  ganancia and markup come blank without `ventas_ml.ver_rentabilidad`.
- `POST /ventas-ml/sync` writes (it syncs sales from ML): `admin.sincronizar`.

Tienda Nube's Rentabilidad tab (`/rentabilidad-tienda-nube*`) asks its screen's permission (`ventas_tn.ver_dashboard`)
and blanks its cost figures without `ventas_tn.ver_ganancia` (the tab already shows them as ***).
`/buscar-productos-erp` (a product search five screens use) returns the product's cost only to whoever uses it: the
cost permissions and the screens that read it (`COSTO_ERP`), on Postgres in
`tests/services/metricas_ml_legacy/test_endpoints_http_postgres.py` with the 200 of the Postgres-only reads.
"""

from __future__ import annotations

import pytest

from datetime import datetime, timezone

from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica

DASHBOARD = "ventas_ml.ver_dashboard"
RENTABILIDAD = "ventas_ml.ver_rentabilidad"
VER_ML = "ml_metricas.ver"
SINCRONIZAR = "admin.sincronizar"
TODAS_MARCAS = "ventas_ml.ver_todas_marcas"

PERIODO = {"fecha_desde": "2026-11-01", "fecha_hasta": "2026-11-30"}
PERIODO_VENTAS = {"from_date": "2026-11-01", "to_date": "2026-11-30"}

# The VENTAS role's permissions in prod on 09/12 (read-only query), plus the temporary `ventas_ml.ver_todas_marcas`.
VENTAS_PROD = (
    "clientes.exportar clientes.ver documentos.imprimir envios_flex.ver ml_bot.responder ml_bot.ver ml_metricas.ver "
    "ml_metricas.ver_ganancia ordenes.ver_preparacion pedidos.crear_envio_flex pedidos.ver_pendientes "
    "produccion.ver_prearmadas_stats productos.filtrar_por_auditoria productos.marcar_color productos.marcar_color_lote "
    "productos.ver_filtros_avanzados productos.ver_info_basica productos.ver_info_mercadolibre productos.ver_tienda "
    "rma.control_deposito rma.gestionar rma.ver seguimiento_envios.flag seguimiento_envios.marcar_retornado "
    "seguimiento_envios.ver tickets.crear tickets.ver tienda.exportar_lista_gremio tienda.exportar_lista_sugerido "
    "traza.ver ventas_fuera.ver_costo ventas_fuera.ver_markup ventas_fuera.ver_metricas_pdf "
    "ventas_fuera.ver_operaciones ventas_fuera.ver_todos_vendedores"
).split() + [TODAS_MARCAS]

# (path, params) of the GETs that only the screen permission opens: no cost in them.
GETS_PANTALLA = [
    ("/api/dashboard-ml/por-logistica", PERIODO),
    ("/api/dashboard-ml/marcas-disponibles", PERIODO),
    ("/api/dashboard-ml/categorias-disponibles", PERIODO),
    ("/api/dashboard-ml/mis-marcas", {}),
    ("/api/ventas-ml/stats", {}),
    ("/api/ventas-ml/top-productos", {}),
    ("/api/ventas-ml/por-marca", {}),
]
# (path, params) of the GETs that return cost, ganancia or markup: the screen and the cost permission.
GETS_COSTO = [
    ("/api/dashboard-ml/por-marca", PERIODO),
    ("/api/dashboard-ml/por-categoria", PERIODO),
    ("/api/dashboard-ml/por-dia", PERIODO),
    ("/api/dashboard-ml/top-productos", PERIODO),
    ("/api/ventas-ml", {}),
    ("/api/ventas-ml/detalladas", {}),
    ("/api/ventas-ml/operaciones-con-metricas", PERIODO_VENTAS),
    ("/api/ventas-ml/exportar-operaciones", PERIODO_VENTAS),
    ("/api/rentabilidad", PERIODO),
    ("/api/rentabilidad/filtros", PERIODO),
    ("/api/rentabilidad/buscar-productos", {**PERIODO, "q": "abc"}),
]
GETS = GETS_PANTALLA + GETS_COSTO
GENERALES = "/api/dashboard-ml/metricas-generales"
CIFRAS_GENERALES = ("total_ganancia", "total_costo", "markup_porcentaje")

# Their SQL is Postgres-only (the test client runs on SQLite): here they only prove the gate lets the request
# through; their 200 is `tests/services/metricas_ml_legacy/test_endpoints_http_postgres.py` (TN's search: the
# Rentabilidad tab's own tests).
SOLO_POSTGRES = {
    "/api/rentabilidad-tienda-nube/buscar-productos",
    "/api/dashboard-ml/por-dia",
    "/api/ventas-ml/operaciones-con-metricas",
    "/api/ventas-ml/exportar-operaciones",
}


def _ids(casos: list) -> list:
    return [path for path, _ in casos]


def _abre(resp) -> None:
    """200, or past the gate for a Postgres-only query (`SOLO_POSTGRES`)."""
    if resp.request.url.path in SOLO_POSTGRES:
        assert resp.status_code not in (401, 403), resp.text
    else:
        assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(("path", "params"), GETS, ids=_ids(GETS))
def test_get_without_the_screen_permission_is_403(client, auth_headers, path, params) -> None:
    resp = client.get(path, params=params, headers=auth_headers)

    assert resp.status_code == 403, resp.text
    assert DASHBOARD in resp.text


@pytest.mark.parametrize(("path", "params"), GETS_PANTALLA, ids=_ids(GETS_PANTALLA))
def test_a_get_without_cost_opens_with_the_screen_permission(
    client, auth_headers, rol_ventas, grant_permiso, path, params
) -> None:
    grant_permiso(rol_ventas, DASHBOARD)

    _abre(client.get(path, params=params, headers=auth_headers))


@pytest.mark.parametrize(("path", "params"), GETS_COSTO, ids=_ids(GETS_COSTO))
def test_a_get_with_cost_is_403_with_the_screen_permission_alone(
    client, auth_headers, rol_ventas, grant_permiso, path, params
) -> None:
    grant_permiso(rol_ventas, DASHBOARD)

    resp = client.get(path, params=params, headers=auth_headers)

    assert resp.status_code == 403, resp.text
    assert RENTABILIDAD in resp.text


@pytest.mark.parametrize(("path", "params"), GETS_COSTO, ids=_ids(GETS_COSTO))
def test_a_get_with_cost_opens_with_the_screen_and_the_cost_permission(
    client, auth_headers, rol_ventas, grant_permiso, path, params
) -> None:
    grant_permiso(rol_ventas, DASHBOARD)
    grant_permiso(rol_ventas, RENTABILIDAD)

    _abre(client.get(path, params=params, headers=auth_headers))


SELLER_COST_CASES = [("/api/rentabilidad", PERIODO), ("/api/ventas-ml/operaciones-con-metricas", PERIODO_VENTAS)] + [
    (p, q) for p, q in GETS_COSTO if p.startswith("/api/dashboard-ml/")
]


@pytest.mark.parametrize("con_seed", [False, True], ids=["prod-grants", "prod-grants+repo-seed-ver_dashboard"])
@pytest.mark.parametrize(("path", "params"), SELLER_COST_CASES, ids=_ids(SELLER_COST_CASES))
def test_a_seller_with_every_brand_never_reads_ml_cost(
    client, auth_headers, rol_ventas, grant_permiso, path, params, con_seed
) -> None:
    """The regression of 09/12: a seller holding `ventas_ml.ver_todas_marcas` (and, as the repo's seed grants VENTAS,
    maybe `ventas_ml.ver_dashboard`) still reads no ML cost."""
    for codigo in VENTAS_PROD + ([DASHBOARD] if con_seed else []):
        grant_permiso(rol_ventas, codigo)

    resp = client.get(path, params=params, headers=auth_headers)

    assert resp.status_code == 403, resp.text


def test_metricas_generales_without_any_metricas_permission_is_403(client, auth_headers) -> None:
    resp = client.get(GENERALES, params=PERIODO, headers=auth_headers)

    assert resp.status_code == 403, resp.text


@pytest.mark.parametrize("codigo", [VER_ML, DASHBOARD])
def test_metricas_generales_opens_with_either_metricas_ml_permission_without_its_cost(
    client, auth_headers, rol_ventas, grant_permiso, codigo
) -> None:
    """The navbar's "facturado hoy" keeps showing to whoever opens Métricas ML; the cost, ganancia and markup come
    blank without the cost permission."""
    grant_permiso(rol_ventas, codigo)

    resp = client.get(GENERALES, params=PERIODO, headers=auth_headers)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_ventas_ml"] is not None
    assert {clave: body[clave] for clave in CIFRAS_GENERALES} == dict.fromkeys(CIFRAS_GENERALES)


def test_metricas_generales_keeps_its_cost_with_the_cost_permission(
    client, auth_headers, rol_ventas, grant_permiso
) -> None:
    grant_permiso(rol_ventas, VER_ML)
    grant_permiso(rol_ventas, RENTABILIDAD)

    body = client.get(GENERALES, params=PERIODO, headers=auth_headers).json()

    assert all(body[clave] is not None for clave in CIFRAS_GENERALES), body


def test_sync_without_admin_sincronizar_is_403_even_with_the_screen(
    client, auth_headers, rol_ventas, grant_permiso
) -> None:
    grant_permiso(rol_ventas, DASHBOARD)
    grant_permiso(rol_ventas, RENTABILIDAD)

    resp = client.post("/api/ventas-ml/sync", json={}, headers=auth_headers)

    assert resp.status_code == 403, resp.text
    assert SINCRONIZAR in resp.text


def test_sync_with_admin_sincronizar_passes_the_gate(client, auth_headers, rol_ventas, grant_permiso) -> None:
    """Past the gate the request body is validated (no ML call is made with an invalid one)."""
    grant_permiso(rol_ventas, SINCRONIZAR)

    resp = client.post("/api/ventas-ml/sync", json={"from_date": "no-es-fecha"}, headers=auth_headers)

    assert resp.status_code == 422, resp.text


# ── Tienda Nube's Rentabilidad tab ──

TN_DASHBOARD = "ventas_tn.ver_dashboard"
TN_GANANCIA = "ventas_tn.ver_ganancia"
TN = "/api/rentabilidad-tienda-nube"
GETS_TN = [(TN, PERIODO), (f"{TN}/filtros", PERIODO), (f"{TN}/buscar-productos", {**PERIODO, "q": "abc"})]
PERIODO_TN = {"fecha_desde": "2026-06-01", "fecha_hasta": "2026-06-30"}
CIFRAS_TN = ("costo_total", "ganancia", "markup_promedio", "ganancia_con_offset", "markup_con_offset")


@pytest.mark.parametrize(("path", "params"), GETS_TN, ids=_ids(GETS_TN))
def test_tn_without_its_screen_permission_is_403(client, auth_headers, rol_ventas, grant_permiso, path, params) -> None:
    for codigo in VENTAS_PROD:
        grant_permiso(rol_ventas, codigo)

    resp = client.get(path, params=params, headers=auth_headers)

    assert resp.status_code == 403, resp.text
    assert TN_DASHBOARD in resp.text


@pytest.mark.parametrize(("path", "params"), GETS_TN, ids=_ids(GETS_TN))
def test_tn_opens_with_its_screen_permission(client, auth_headers, rol_ventas, grant_permiso, path, params) -> None:
    grant_permiso(rol_ventas, TN_DASHBOARD)

    _abre(client.get(path, params=params, headers=auth_headers))


@pytest.fixture()
def venta_tn(db) -> None:
    """One Tienda Nube sale of 1000 at cost 600 in June 2026."""
    db.add(
        VentaTiendaNubeMetrica(
            it_transaction=990001,
            item_id=990001,
            codigo="TN-990001",
            descripcion="Producto TN",
            marca="MarcaEj",
            categoria="CategoriaEj",
            fecha_venta=datetime(2026, 6, 15, 12, tzinfo=timezone.utc),
            sd_id=1,
            signo=1,
            cantidad=1,
            monto_unitario=1000.0,
            monto_total=1000.0,
            costo_unitario=600.0,
            costo_total=600.0,
            moneda_costo="ARS",
            comision_porcentaje=0.0,
            comision_monto=0.0,
            ganancia=300.0,
            markup_porcentaje=50.0,
        )
    )
    db.commit()


@pytest.mark.usefixtures("venta_tn")
def test_tn_blanks_its_cost_without_ver_ganancia(client, auth_headers, rol_ventas, grant_permiso) -> None:
    """MARKETING opens the tab today without `ventas_tn.ver_ganancia`: it keeps the tab and its sales, never the cost."""
    grant_permiso(rol_ventas, TN_DASHBOARD)

    body = client.get(TN, params=PERIODO_TN, headers=auth_headers).json()

    for card in [body["totales"], *body["cards"]]:
        assert {clave: card[clave] for clave in CIFRAS_TN} == dict.fromkeys(CIFRAS_TN)
        assert card["monto_venta"] == 1000.0
    assert body["cards"]


@pytest.mark.usefixtures("venta_tn")
def test_tn_keeps_its_cost_with_ver_ganancia(client, auth_headers, rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, TN_DASHBOARD)
    grant_permiso(rol_ventas, TN_GANANCIA)

    totales = client.get(TN, params=PERIODO_TN, headers=auth_headers).json()["totales"]

    assert totales["costo_total"] == 600.0
    assert all(totales[clave] is not None for clave in CIFRAS_TN), totales


def test_tn_blanking_also_blanks_the_brand_breakdown() -> None:
    """`desglose_marcas` (no TN card fills it today: guarded for when one does) loses its ganancia and markup too,
    its sales stay."""
    from app.api.endpoints.rentabilidad_tienda_nube import CardRentabilidad, DesgloseMarca, _sin_costo

    card = CardRentabilidad(
        nombre="MarcaEj",
        tipo="marca",
        total_ventas=1,
        monto_venta=1000.0,
        comision_tn=0.0,
        monto_limpio=1000.0,
        costo_total=600.0,
        ganancia=400.0,
        markup_promedio=66.7,
        offset_total=0.0,
        desglose_marcas=[DesgloseMarca(marca="MarcaEj", monto_venta=1000.0, ganancia=400.0, markup_promedio=66.7)],
    )

    sin = _sin_costo(card)

    assert [(m.monto_venta, m.ganancia, m.markup_promedio) for m in sin.desglose_marcas] == [(1000.0, None, None)]
    assert (sin.monto_venta, sin.ganancia, sin.costo_total) == (1000.0, None, None)
