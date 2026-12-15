"""The web audit endpoints show a user exactly the figures the web shows them (handoffs/auditoria-costos-web-bug-tarea.md,
rule: "see exactly what the web shows"). The row itself stays: who, when and what kind of change; only the values the
web hides go.

- A product change hides what Productos, Tienda and the product detail hide without `productos.ver_costos`: the ERP
  list cost (`costo`, `costo_ars`) and the weighted average (`ppp`). Costo SI and markups stay, as in the listings.
- A sale cost edit (`VENTA_COSTO_EDITADO`) hides what Ventas por fuera hides: its cost without
  `ventas_fuera.ver_costo`, its ganancia without `ver_ganancia`, its markup without `ver_markup`.

Covers GET /api/productos/{id}/auditoria, /api/auditoria/ultimos-cambios and /api/auditoria."""

from datetime import datetime

import pytest

from app.models.auditoria import Auditoria, TipoAccion

VER_COSTOS = "productos.ver_costos"
VER_COSTO_VENTA = "ventas_fuera.ver_costo"
ITEM = 4509
FECHA = datetime(2026, 12, 1, 12, 0, 0)

PRODUCTO_ANTES = {"costo": 10.5, "costo_ars": 12000, "ppp": 9.8, "costo_si": 8.1, "markup": 10, "precio": 150}
PRODUCTO_DESPUES = {"lineas": [{"costo": 11, "ppp": 9.9, "costo_si": 8.2, "markup": 12, "precio": 160}]}
VENTA = {"origen": "metrica", "metrica_id": 77}
VENTA_ANTES = {"venta": VENTA, "costo_unitario": 1000, "costo_total": 2000}
VENTA_DESPUES = {"venta": VENTA, "costo_unitario": 1100, "costo_total": 2200}

ENDPOINTS = {
    "producto": lambda c, h: c.get(f"/api/productos/{ITEM}/auditoria", headers=h).json(),
    "ultimos": lambda c, h: c.get("/api/auditoria/ultimos-cambios", headers=h).json(),
    "general": lambda c, h: c.get("/api/auditoria", headers=h).json()["registros"],
}


@pytest.fixture()
def filas(db, admin_user):
    """A product change carrying list cost, ppp, costo SI and markup, and a sale cost edit."""
    producto = Auditoria(
        item_id=ITEM,
        usuario_id=admin_user.id,
        tipo_accion=TipoAccion.MODIFICACION_MASIVA,
        valores_anteriores=PRODUCTO_ANTES,
        valores_nuevos=PRODUCTO_DESPUES,
        comentario="ajuste",
        fecha=FECHA,
    )
    venta = Auditoria(
        item_id=ITEM,
        usuario_id=admin_user.id,
        tipo_accion=TipoAccion.VENTA_COSTO_EDITADO,
        valores_anteriores=VENTA_ANTES,
        valores_nuevos=VENTA_DESPUES,
        comentario="factura corregida",
        fecha=FECHA,
    )
    db.add_all([producto, venta])
    db.flush()
    return {"producto": producto, "venta": venta}


def _row(rows, fila):
    return next(r for r in rows if r["id"] == fila.id)


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_without_ver_costos_a_product_change_hides_the_list_cost_and_ppp_only(client, auth_headers, filas, endpoint):
    row = _row(ENDPOINTS[endpoint](client, auth_headers), filas["producto"])

    assert row["valores_anteriores"] == {"costo_si": 8.1, "markup": 10, "precio": 150}
    assert row["valores_nuevos"] == {"lineas": [{"costo_si": 8.2, "markup": 12, "precio": 160}]}
    assert row["tipo_accion"] == TipoAccion.MODIFICACION_MASIVA.value
    assert row["comentario"] == "ajuste"


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_with_ver_costos_a_product_change_comes_whole(client, auth_headers, rol_ventas, grant_permiso, filas, endpoint):
    grant_permiso(rol_ventas, VER_COSTOS)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), filas["producto"])

    assert row["valores_anteriores"] == PRODUCTO_ANTES
    assert row["valores_nuevos"] == PRODUCTO_DESPUES


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_without_the_sales_cost_permission_a_sale_cost_edit_hides_its_cost(
    client, auth_headers, rol_ventas, grant_permiso, filas, endpoint
):
    # productos.ver_costos does not open a sale's cost: Ventas por fuera hides it with its own permission.
    grant_permiso(rol_ventas, VER_COSTOS)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), filas["venta"])

    assert row["valores_anteriores"] == {"venta": VENTA}
    assert row["valores_nuevos"] == {"venta": VENTA}
    assert row["tipo_accion"] == TipoAccion.VENTA_COSTO_EDITADO.value
    assert row["comentario"] == "factura corregida"


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_with_the_sales_cost_permission_a_sale_cost_edit_comes_whole(
    client, auth_headers, rol_ventas, grant_permiso, filas, endpoint
):
    grant_permiso(rol_ventas, VER_COSTO_VENTA)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), filas["venta"])

    assert row["valores_anteriores"] == VENTA_ANTES
    assert row["valores_nuevos"] == VENTA_DESPUES
