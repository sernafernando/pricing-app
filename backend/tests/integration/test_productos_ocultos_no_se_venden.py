"""A product hidden from sale (`productos_erp.oculto_por_categoria`: its GBP category moved to PRODUCCIÓN, #2738) is not
offered anywhere a product is put up for sale: the Productos and Tienda lists, the price lists, the list exports, the
filter options and the stats. Owner: "deberían ocultarse si pasaron a producción, porque la idea es que no los vendan".

Invented catalog: 20 is for sale; 21 is hidden, and alone in its brand and category so the facets show it too.
"""

from __future__ import annotations

from datetime import date
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.models.producto import ProductoERP, ProductoPricing
from app.models.tipo_cambio import TipoCambio
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.integration.test_productos_tienda_orden import _guard_incompatible_raw_sql

import app.models.item_cost_list_history  # noqa: F401
import app.models.commercial_transaction  # noqa: F401
import app.models.tb_supplier  # noqa: F401
import app.models.precio_gremio_override  # noqa: F401


@pytest.fixture(autouse=True)
def _pantallas_de_productos(rol_ventas, rol_admin, grant_permiso):
    """Audit, price calculators and stats ask for the permission of a screen that calls them (#2742 sweep):
    Productos, /ultimos-cambios, /test-stats-dinamicos. The test roles get them; cost visibility is unchanged."""
    for rol in (rol_ventas, rol_admin):
        for codigo in ("productos.ver", "productos.ver_tienda", "productos.ver_auditoria", "admin.sincronizar"):
            grant_permiso(rol, codigo)


pytestmark = pytest.mark.usefixtures("costo_si_lista")

VISIBLE, OCULTO = 20, 21


@pytest.fixture()
def catalogo(db):
    _guard_incompatible_raw_sql(db)
    for item_id, codigo, marca, categoria, oculto in (
        (VISIBLE, "VIS20", "MARCA VISIBLE", "MEMORIAS RAM", False),
        (OCULTO, "OCU21", "MARCA OCULTA", "PRODUCCIÓN", True),
    ):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=codigo,
                descripcion=f"Memoria {codigo}",
                marca=marca,
                categoria=categoria,
                oculto_por_categoria=oculto,
                stock=5,
                costo=100.0,
                moneda_costo="ARS",
                iva=21.0,
                envio=0.0,
            )
        )
    db.flush()
    for item_id in (VISIBLE, OCULTO):
        db.add(
            ProductoPricing(
                item_id=item_id,
                precio_lista_ml=1000.0,
                participa_web_transferencia=True,
                precio_web_transferencia=1200.0,
            )
        )
    db.add(TipoCambio(fecha=date.today(), moneda="USD", compra=1000.0, venta=1000.0))
    db.commit()


def _get(client, headers, path: str, **params) -> dict:
    response = client.get(f"/api/{path}", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_productos_list_leaves_it_out(client, auth_headers, catalogo):
    body = _get(client, auth_headers, "productos", page=1, page_size=50)

    assert [p["item_id"] for p in body["productos"]] == [VISIBLE]


def test_the_tienda_list_leaves_it_out(client, auth_headers, catalogo):
    body = _get(client, auth_headers, "productos/tienda", page=1, page_size=50)

    assert [p["item_id"] for p in body["productos"]] == [VISIBLE]


def test_the_price_lists_leave_it_out(client, auth_headers, catalogo):
    body = _get(client, auth_headers, "productos/precios-listas", page=1, page_size=50)

    assert [p["item_id"] for p in body["productos"]] == [VISIBLE]


def test_the_filter_options_leave_out_its_brand_and_category(client, auth_headers, catalogo):
    assert _get(client, auth_headers, "categorias")["categorias"] == ["MEMORIAS RAM"]
    assert _get(client, auth_headers, "marcas")["marcas"] == ["MARCA VISIBLE"]


@pytest.mark.parametrize("path", ["stats", "stats-dinamicos"])
def test_the_stats_do_not_count_it(client, auth_headers, catalogo, path):
    assert _get(client, auth_headers, path)["total_productos"] == 1


@pytest.mark.parametrize(
    "path, permiso",
    [
        ("exportar-lista-gremio", "tienda.exportar_lista_gremio"),
        ("exportar-lista-sugerido", "tienda.exportar_lista_sugerido"),
        ("exportar-lista-web-transferencia", "tienda.exportar_lista_tienda"),
    ],
    ids=["gremio", "sugerido", "web_transferencia"],
)
def test_the_list_exports_leave_it_out(client, auth_headers, catalogo, grant_permiso, rol_ventas, path, permiso):
    grant_permiso(rol_ventas, permiso)

    response = client.get(f"/api/{path}", headers=auth_headers)

    assert response.status_code == 200, response.text
    celdas = {
        str(c) for fila in load_workbook(BytesIO(response.content)).active.iter_rows(values_only=True) for c in fila
    }
    assert "VIS20" in celdas
    assert "OCU21" not in celdas


def test_an_inactive_product_is_not_for_sale_either(client, auth_headers, catalogo, db):
    """`en_venta` is `activo` and not `oculto_por_categoria`: an inactive row is left out of the sale lists too."""
    db.query(ProductoERP).filter(ProductoERP.item_id == VISIBLE).update({ProductoERP.activo: False})
    db.commit()

    assert _get(client, auth_headers, "productos", page=1, page_size=50)["productos"] == []


# --- Purchase pickers (sell-in bonus, sell-out campaigns/reparto, groups) still find them -----------------------------


def test_the_purchase_pickers_find_a_hidden_product(client, auth_headers, catalogo):
    """Sell-in/sell-out pick from the whole catalog: a PRODUCCIÓN product is bought and billed, so it is offered."""
    body = _get(client, auth_headers, "productos", page=1, page_size=50, incluir_fuera_de_venta="true")

    assert sorted(p["item_id"] for p in body["productos"]) == [VISIBLE, OCULTO]


def test_the_purchase_pickers_still_leave_banned_products_out(client, auth_headers, catalogo, db):
    from app.models.producto_banlist import ProductoBanlist

    db.add(ProductoBanlist(item_id=OCULTO, activo=True))
    db.commit()

    body = _get(client, auth_headers, "productos", page=1, page_size=50, incluir_fuera_de_venta="true")

    assert [p["item_id"] for p in body["productos"]] == [VISIBLE]


def test_the_purchase_category_options_include_the_hidden_category(client, auth_headers, catalogo):
    body = _get(client, auth_headers, "categorias", incluir_fuera_de_venta="true")

    assert body["categorias"] == ["MEMORIAS RAM", "PRODUCCIÓN"]
