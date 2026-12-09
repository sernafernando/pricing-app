"""Tienda shows costo SI to every seller; the other costs only with `productos.ver_costos` (found reviewing #2505).

Owner 09/12, verbatim: "los vendedores deben ver el costo SI, ya te lo dije". So `GET /productos/tienda` keeps, for
every `productos.ver_tienda` user (VENTAS included), the costo SI (`costo_si`, its 'lista' fallback too), the
`moneda_costo` and every markup (all over costo SI), and blanks server-side, without `productos.ver_costos`, the costs
that are NOT costo SI: the ERP list cost (`costo`, `costo_ars`) and the ERP weighted-average cost (`ppp`). Sorting by
the list cost is ignored without it (the order would reveal it), and the current-view export leaves its "Costo" (list
cost) column empty. Invented data.
"""

from __future__ import annotations

from datetime import date
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.api.endpoints import productos_listing
from app.models.producto import ProductoERP, ProductoPricing
from app.services.costo_ppp_service import PppSource
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.integration.test_productos_tienda_orden import _guard_incompatible_raw_sql

import app.models.item_cost_list_history  # noqa: F401
import app.models.commercial_transaction  # noqa: F401
import app.models.tb_supplier  # noqa: F401
import app.models.precio_gremio_override  # noqa: F401

pytestmark = pytest.mark.usefixtures("costo_si_lista")

CARO, BARATO = 9811, 9812
VER_COSTOS = "productos.ver_costos"


@pytest.fixture()
def catalogo(db, monkeypatch):
    """Two ARS products (list cost 50,000 and 20,000, no costo SI step: costo SI = 'lista'), both with a PPP."""
    _guard_incompatible_raw_sql(db)
    for item_id, costo in ((CARO, 50_000.0), (BARATO, 20_000.0)):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"TCLP-{item_id}",
                descripcion="Producto",
                marca="MARCA",
                costo=costo,
                moneda_costo="ARS",
                iva=21.0,
                envio=0.0,
                activo=True,
            )
        )
    db.flush()
    for item_id in (CARO, BARATO):
        db.add(ProductoPricing(item_id=item_id, precio_lista_ml=90_000.0, markup_calculado=30.0))
    db.flush()
    monkeypatch.setattr(
        productos_listing,
        "resolver_ppp_batch",
        lambda db, ids: {i: PppSource(costo_ppp=45_000.0, costo_ppp_fecha=date(2026, 12, 1)) for i in ids},
    )


@pytest.fixture()
def vendedor(rol_ventas, grant_permiso):
    """The seller's role as in prod: Tienda without `productos.ver_costos`."""
    grant_permiso(rol_ventas, "productos.ver_tienda")


def _filas(client, headers, query: str = "") -> dict:
    response = client.get(f"/api/productos/tienda?page=1&page_size=20{query}", headers=headers)
    assert response.status_code == 200, response.text
    return {p["item_id"]: p for p in response.json()["productos"]}


def test_a_seller_sees_costo_si_and_markups_but_not_the_other_costs(client, auth_headers, catalogo, vendedor):
    fila = _filas(client, auth_headers)[CARO]

    assert (fila["costo"], fila["costo_ars"], fila["ppp"]) == (None, None, None)
    # Costo SI and everything over it stay (owner 09/12).
    assert fila["costo_si"]["costo"] == 50_000.0
    assert fila["costo_si"]["fuente"] == "lista"
    assert fila["moneda_costo"] == "ARS"
    assert fila["markup"] == 30.0


def test_with_productos_ver_costos_every_cost_is_there(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    fila = _filas(client, auth_headers)[CARO]

    assert (fila["costo"], fila["costo_ars"]) == (50_000.0, 50_000.0)
    assert fila["ppp"] is not None
    assert fila["costo_si"]["costo"] == 50_000.0


def _orden(client, headers, direccion: str) -> list[int]:
    filas = _filas(client, headers, f"&orden_campos=costo&orden_direcciones={direccion}")
    return [i for i in filas if i in (CARO, BARATO)]


def test_sorting_by_the_list_cost_is_ignored_without_productos_ver_costos(client, auth_headers, catalogo, vendedor):
    assert _orden(client, auth_headers, "asc") == _orden(client, auth_headers, "desc")


@pytest.mark.parametrize("direccion", ["asc", "desc"])
@pytest.mark.parametrize("con_permiso", [False, True])
def test_the_find_positions_are_the_lists_with_or_without_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso, direccion, con_permiso
):
    # Without the permission the list ignores the list-cost sort, and so do the positions: they never reveal it.
    if con_permiso:
        grant_permiso(rol_ventas, VER_COSTOS)
    listado = list(_filas(client, auth_headers, f"&orden_campos=costo&orden_direcciones={direccion}"))

    response = client.get(
        f"/api/productos/tienda/find?find=TCLP&orden_campos=costo&orden_direcciones={direccion}", headers=auth_headers
    )

    assert response.status_code == 200, response.text
    assert [(m["index"], int(m["key"])) for m in response.json()["matches"]] == [
        (index, item_id) for index, item_id in enumerate(listado) if item_id in (CARO, BARATO)
    ]


def test_sorting_by_the_list_cost_works_with_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    assert _orden(client, auth_headers, "asc") == [BARATO, CARO]
    assert _orden(client, auth_headers, "desc") == [CARO, BARATO]


def _orden_hallado(client, headers, direccion: str) -> list[int]:
    """The in-table find's order (buscar-en-tabla): the found products by their position in the list."""
    response = client.get(
        f"/api/productos/tienda/find?find=TCLP&orden_campos=costo&orden_direcciones={direccion}", headers=headers
    )
    assert response.status_code == 200, response.text
    matches = sorted(response.json()["matches"], key=lambda m: m["index"])
    return [int(m["key"]) for m in matches if int(m["key"]) in (CARO, BARATO)]


def test_the_find_ignores_sorting_by_the_list_cost_without_productos_ver_costos(
    client, auth_headers, catalogo, vendedor
):
    # Its positions must not reveal the list cost either: the list's own order (item_id), whatever the direction.
    assert _orden_hallado(client, auth_headers, "asc") == [CARO, BARATO]
    assert _orden_hallado(client, auth_headers, "desc") == [CARO, BARATO]


def test_the_find_sorts_by_the_list_cost_with_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, VER_COSTOS)

    assert _orden_hallado(client, auth_headers, "asc") == [BARATO, CARO]
    assert _orden_hallado(client, auth_headers, "desc") == [CARO, BARATO]


def _costo_exportado(client, headers, vista: str = "tienda") -> dict:
    query = f"?vista={vista}" if vista else ""
    response = client.get(f"/api/exportar-vista-actual{query}", headers=headers)
    assert response.status_code == 200, response.text
    hoja = load_workbook(BytesIO(response.content)).active
    encabezados = [c.value for c in hoja[1]]
    col_codigo, col_costo = encabezados.index("Código") + 1, encabezados.index("Costo") + 1
    return {
        hoja.cell(row=r, column=col_codigo).value: hoja.cell(row=r, column=col_costo).value
        for r in range(2, hoja.max_row + 1)
    }


def test_the_current_view_export_leaves_the_list_cost_empty_without_productos_ver_costos(
    client, auth_headers, catalogo, vendedor, rol_ventas, grant_permiso
):
    grant_permiso(rol_ventas, "productos.exportar_vista_actual")

    assert _costo_exportado(client, auth_headers)[f"TCLP-{CARO}"] is None

    grant_permiso(rol_ventas, VER_COSTOS)
    assert _costo_exportado(client, auth_headers)[f"TCLP-{CARO}"] == 50_000.0


def test_the_productos_current_view_export_leaves_the_list_cost_empty_without_productos_ver_costos(
    client, auth_headers, catalogo, rol_ventas, grant_permiso
):
    """Every view is gated: Productos' current view (no `vista`) leaves its Costo column empty too."""
    grant_permiso(rol_ventas, "productos.exportar_vista_actual")

    assert _costo_exportado(client, auth_headers, vista="")[f"TCLP-{CARO}"] is None

    grant_permiso(rol_ventas, VER_COSTOS)
    assert _costo_exportado(client, auth_headers, vista="")[f"TCLP-{CARO}"] == 50_000.0
