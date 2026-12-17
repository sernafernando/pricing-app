"""The `/precios/*` calculators expose the ERP list cost only with `productos.ver_costos`.

Same rule as Tienda (#2519, owner 09/12: "los vendedores deben ver el costo SI"): the raw ERP list cost
(`producto.costo`) and a `costo_ars` that is the list-cost fallback (no costo SI step, fuente 'lista') are blanked
server-side for a caller without the permission. A costo SI-sourced `costo_ars` stays for everyone, and the prices and
markups are computed exactly as before. Invented data.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.models.comision_versionada import ComisionAdicionalCuota, ComisionBase, ComisionVersion
from app.models.producto import ProductoERP, ProductoPricing
from app.services.costo_si import lote
from tests.costo_si_lista import actuales_lista, costo_si_lista  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def _pantallas_de_productos(rol_ventas, rol_admin, grant_permiso):
    """Audit, price calculators and stats ask for the permission of a screen that calls them (#2742 sweep):
    Productos, /ultimos-cambios, /test-stats-dinamicos. The test roles get them; cost visibility is unchanged."""
    for rol in (rol_ventas, rol_admin):
        for codigo in ("productos.ver", "productos.ver_auditoria", "admin.sincronizar"):
            grant_permiso(rol, codigo)


pytestmark = [*globals().get("pytestmark", []), pytest.mark.usefixtures("costo_si_lista")]

ITEM = 9831
COSTO_LISTA = 50_000.0
COSTO_SI = 40_000.0
VER_COSTOS = "productos.ver_costos"


@pytest.fixture()
def producto(db):
    version = ComisionVersion(nombre="Test", fecha_desde=date(2000, 1, 1), activo=True)
    db.add(version)
    db.flush()
    db.add(ComisionBase(version_id=version.id, grupo_id=1, comision_base=12.0))
    db.add(ComisionAdicionalCuota(version_id=version.id, cuotas=3, adicional=5.0))
    db.add(
        ProductoERP(
            item_id=ITEM,
            codigo="PCCP-1",
            descripcion="Producto calc costo permiso",
            marca="MARCA",
            costo=COSTO_LISTA,
            moneda_costo="ARS",
            iva=21.0,
            envio=0.0,
            activo=True,
        )
    )
    db.flush()


@pytest.fixture()
def con_costo_si(monkeypatch):
    """The product has its own costo SI step (40,000, not the list cost): fuente 'costo_si'."""

    def actuales(db, item_ids, *, tipo_cambio=None):
        out = actuales_lista(db, item_ids, tipo_cambio=tipo_cambio)
        return {
            i: replace(c, costo=Decimal(str(COSTO_SI)), costo_ars=Decimal(str(COSTO_SI)), fuente=lote.FUENTE_COSTO_SI)
            for i, c in out.items()
        }

    monkeypatch.setattr(lote, "actuales", actuales)


def _completo(client, headers) -> dict:
    response = client.post(
        "/api/precios/calcular-completo", json={"item_id": ITEM, "markup_objetivo": 30.0}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _calculadoras(client, headers) -> dict:
    """`costo_ars` and the computed price/markup of each single-result calculator."""
    por_markup = client.post(
        "/api/precios/calcular-por-markup",
        json={"item_id": ITEM, "pricelist_id": 4, "markup_objetivo": 30.0},
        headers=headers,
    )
    markup_get = client.get(f"/api/precios/calcular-markup?item_id={ITEM}&precio=120000", headers=headers)
    por_precio = client.post(
        "/api/precios/calcular-por-precio",
        json={"item_id": ITEM, "pricelist_id": 4, "precio_manual": 120_000.0},
        headers=headers,
    )
    for r in (por_markup, markup_get, por_precio):
        assert r.status_code == 200, r.text
    return {
        "por_markup": (por_markup.json()["costo_ars"], por_markup.json()["precio"]),
        "markup_get": (markup_get.json()["costo_ars"], markup_get.json()["markup"]),
        "por_precio": (por_precio.json()["costo_ars"], por_precio.json()["markup_resultante"]),
    }


def test_calcular_completo_blanks_the_list_cost_without_productos_ver_costos(client, auth_headers, producto):
    body = _completo(client, auth_headers)

    assert body["producto"]["costo"] is None
    assert body["producto"]["moneda_costo"] == "ARS"
    # The cost the prices were computed with is the list-cost fallback: blank too, the prices stay.
    assert body["clasica"]["costo_ars"] is None
    assert body["clasica"]["precio"] > 0 and body["clasica"]["markup_real"] is not None
    assert body["cuotas"]["3_cuotas"]["costo_ars"] is None
    assert body["cuotas"]["3_cuotas"]["precio"] > 0


def test_calcular_completo_shows_every_cost_with_productos_ver_costos(
    client, auth_headers, producto, rol_ventas, grant_permiso
):
    sin_permiso = _completo(client, auth_headers)
    grant_permiso(rol_ventas, VER_COSTOS)

    body = _completo(client, auth_headers)

    assert body["producto"]["costo"] == COSTO_LISTA
    assert body["clasica"]["costo_ars"] == COSTO_LISTA
    assert body["cuotas"]["3_cuotas"]["costo_ars"] == COSTO_LISTA
    # Same prices with or without the permission: only the exposed cost changes.
    assert body["clasica"]["precio"] == sin_permiso["clasica"]["precio"]
    assert body["cuotas"]["3_cuotas"]["precio"] == sin_permiso["cuotas"]["3_cuotas"]["precio"]


def test_calcular_completo_keeps_a_costo_si_cost_without_productos_ver_costos(
    client, auth_headers, producto, con_costo_si
):
    body = _completo(client, auth_headers)

    assert body["producto"]["costo"] is None  # the raw ERP list cost is never costo SI
    assert body["clasica"]["costo_ars"] == COSTO_SI
    assert body["cuotas"]["3_cuotas"]["costo_ars"] == COSTO_SI


def test_the_calculators_blank_the_list_cost_fallback_without_productos_ver_costos(client, auth_headers, producto):
    resultados = _calculadoras(client, auth_headers)

    for nombre, (costo_ars, calculado) in resultados.items():
        assert costo_ars is None, nombre
        assert calculado is not None, nombre


def test_the_calculators_show_the_list_cost_with_productos_ver_costos(
    client, auth_headers, producto, rol_ventas, grant_permiso
):
    sin_permiso = _calculadoras(client, auth_headers)
    grant_permiso(rol_ventas, VER_COSTOS)

    resultados = _calculadoras(client, auth_headers)

    for nombre, (costo_ars, calculado) in resultados.items():
        assert costo_ars == COSTO_LISTA, nombre
        assert calculado == sin_permiso[nombre][1], nombre


def test_the_calculators_keep_a_costo_si_cost_without_productos_ver_costos(
    client, auth_headers, producto, con_costo_si
):
    for nombre, (costo_ars, calculado) in _calculadoras(client, auth_headers).items():
        assert costo_ars == COSTO_SI, nombre
        assert calculado is not None, nombre


def _variantes(client, headers, monkeypatch) -> dict:
    from app.services import envio_real_service

    monkeypatch.setattr(envio_real_service, "_query_list_cost_by_mla", lambda mla_ids: {})  # no mlwebhook in tests
    response = client.get(f"/api/precios/variantes-envio?item_id={ITEM}&precio=120000", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_variantes_envio_blanks_the_list_cost_fallback_without_productos_ver_costos(
    client, auth_headers, producto, monkeypatch
):
    body = _variantes(client, auth_headers, monkeypatch)

    assert body["costo_ars"] is None
    assert body["actual"]["markup_pct"] is not None  # still computed with the real cost


def test_variantes_envio_shows_the_list_cost_with_productos_ver_costos(
    client, auth_headers, producto, monkeypatch, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    assert _variantes(client, auth_headers, monkeypatch)["costo_ars"] == COSTO_LISTA


def test_variantes_envio_keeps_a_costo_si_cost_without_productos_ver_costos(
    client, auth_headers, producto, con_costo_si, monkeypatch
):
    assert _variantes(client, auth_headers, monkeypatch)["costo_ars"] == COSTO_SI


@pytest.fixture()
def editor(producto, db, rol_ventas, grant_permiso):
    """A price editor without `productos.ver_costos` (none active in prod, but the response must not depend on it)."""
    grant_permiso(rol_ventas, "productos.editar_precio_clasica")
    grant_permiso(rol_ventas, "productos.editar_precio_cuotas")
    db.add(ProductoPricing(item_id=ITEM, precio_lista_ml=110_000.0))
    db.flush()


def _set(client, headers) -> tuple[dict, dict]:
    rapido = client.post(
        f"/api/precios/set-rapido?item_id={ITEM}&precio=120000&recalcular_cuotas=false", headers=headers
    )
    cuota = client.post(f"/api/precios/set-cuota?item_id={ITEM}&tipo_cuota=3&precio=130000", headers=headers)
    assert rapido.status_code == 200, rapido.text
    assert cuota.status_code == 200, cuota.text
    return rapido.json(), cuota.json()


def test_the_set_endpoints_blank_the_list_cost_fallback_without_productos_ver_costos(client, auth_headers, editor):
    rapido, cuota = _set(client, auth_headers)

    assert rapido["costo_ars"] is None and rapido["markup"] is not None
    assert cuota["costo_ars"] is None


def test_the_set_endpoints_show_the_list_cost_with_productos_ver_costos(
    client, auth_headers, editor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    rapido, cuota = _set(client, auth_headers)

    assert rapido["costo_ars"] == COSTO_LISTA
    assert cuota["costo_ars"] == COSTO_LISTA


def test_the_set_endpoints_keep_a_costo_si_cost_without_productos_ver_costos(client, auth_headers, editor, request):
    """#2540 follow-up: a costo SI-sourced `costo_ars` stays visible on set-rapido and set-cuota to an editor without
    `productos.ver_costos`, and the markups are computed with that real cost (40,000), not the list cost (50,000)."""
    rapido_lista, cuota_lista = _set(client, auth_headers)
    request.getfixturevalue("con_costo_si")

    rapido, cuota = _set(client, auth_headers)

    assert rapido["costo_ars"] == COSTO_SI
    assert cuota["costo_ars"] == COSTO_SI
    # Same prices, lower cost: the markups rise above the list-cost ones.
    assert rapido["markup"] > rapido_lista["markup"]
    assert cuota["markup_3_cuotas"] > cuota_lista["markup_3_cuotas"]


def test_the_set_endpoints_compute_the_same_costo_si_markup_with_or_without_productos_ver_costos(
    client, auth_headers, editor, con_costo_si, rol_ventas, grant_permiso
):
    sin_permiso = _set(client, auth_headers)
    grant_permiso(rol_ventas, VER_COSTOS)

    rapido, cuota = _set(client, auth_headers)

    assert (rapido["costo_ars"], cuota["costo_ars"]) == (COSTO_SI, COSTO_SI)
    assert rapido["markup"] == sin_permiso[0]["markup"]
    assert cuota["markup_3_cuotas"] == sin_permiso[1]["markup_3_cuotas"]
