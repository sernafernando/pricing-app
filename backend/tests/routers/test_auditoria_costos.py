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


@pytest.fixture(autouse=True)
def _pantallas_de_productos(rol_ventas, rol_admin, grant_permiso):
    """Audit, price calculators and stats ask for the permission of a screen that calls them (#2742 sweep):
    Productos, /ultimos-cambios, /test-stats-dinamicos. The test roles get them; cost visibility is unchanged."""
    for rol in (rol_ventas, rol_admin):
        for codigo in ("productos.ver", "productos.ver_auditoria", "admin.sincronizar"):
            grant_permiso(rol, codigo)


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


# --- A sale cost edit hides what ITS screen hides: Ventas por fuera or Tienda Nube, by `venta.origen`. ---

VER_GANANCIA_VENTA = "ventas_fuera.ver_ganancia"
VER_MARKUP_VENTA = "ventas_fuera.ver_markup"
VER_GANANCIA_TN = "ventas_tn.ver_ganancia"
FIGURAS = {"costo_unitario": 1100, "costo_total": 2200, "ganancia": 300, "markup_porcentaje": 13.6}


def _venta(db, admin_user, origen):
    venta = {"origen": origen, "it_transaction": 99} if origen else {"it_transaction": 99}
    fila = Auditoria(
        item_id=ITEM,
        usuario_id=admin_user.id,
        tipo_accion=TipoAccion.VENTA_COSTO_EDITADO,
        valores_anteriores={"venta": venta, **FIGURAS},
        valores_nuevos={"venta": venta, **FIGURAS},
        fecha=FECHA,
    )
    db.add(fila)
    db.flush()
    return fila, venta


@pytest.mark.parametrize("origen", ["tn_metrica", "tn_override"])
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_a_tienda_nube_sale_hides_cost_ganancia_and_markup_without_its_ganancia_permission(
    client, auth_headers, rol_ventas, grant_permiso, db, admin_user, origen, endpoint
):
    # The Ventas por fuera permissions do not open a Tienda Nube sale: the TN web hides them with ver_ganancia only.
    for codigo in (VER_COSTO_VENTA, VER_GANANCIA_VENTA, VER_MARKUP_VENTA, VER_COSTOS):
        grant_permiso(rol_ventas, codigo)
    fila, venta = _venta(db, admin_user, origen)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila)

    assert row["valores_nuevos"] == {"venta": venta}


@pytest.mark.parametrize("origen", ["tn_metrica", "tn_override"])
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_a_tienda_nube_sale_comes_whole_with_its_ganancia_permission(
    client, auth_headers, rol_ventas, grant_permiso, db, admin_user, origen, endpoint
):
    grant_permiso(rol_ventas, VER_GANANCIA_TN)
    fila, venta = _venta(db, admin_user, origen)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila)

    assert row["valores_nuevos"] == {"venta": venta, **FIGURAS}


@pytest.mark.parametrize(
    ("permiso", "visibles"),
    [
        (VER_COSTO_VENTA, {"costo_unitario", "costo_total"}),
        (VER_GANANCIA_VENTA, {"ganancia"}),
        (VER_MARKUP_VENTA, {"markup_porcentaje"}),
    ],
)
@pytest.mark.parametrize("origen", ["metrica", "override"])
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_a_ventas_por_fuera_sale_shows_each_figure_by_its_own_permission(
    client, auth_headers, rol_ventas, grant_permiso, db, admin_user, permiso, visibles, origen, endpoint
):
    grant_permiso(rol_ventas, VER_GANANCIA_TN)  # the Tienda Nube permission does not open it
    grant_permiso(rol_ventas, permiso)
    fila, venta = _venta(db, admin_user, origen)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila)

    assert row["valores_nuevos"] == {"venta": venta, **{k: v for k, v in FIGURAS.items() if k in visibles}}


@pytest.mark.parametrize("origen", [None, "otro"])
@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_a_sale_of_unknown_origin_hides_every_figure_even_with_every_permission(
    client, auth_headers, rol_ventas, grant_permiso, db, admin_user, origen, endpoint
):
    for codigo in (VER_COSTO_VENTA, VER_GANANCIA_VENTA, VER_MARKUP_VENTA, VER_GANANCIA_TN, VER_COSTOS):
        grant_permiso(rol_ventas, codigo)
    fila, venta = _venta(db, admin_user, origen)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila)

    assert row["valores_nuevos"] == {"venta": venta}


# --- A PDF line's manual cost (`ventas_fuera_pdf.overrides`, origen "linea_pdf"): what the PDF operations screen
# hides, the same ventas_fuera.* permissions over its own keys (`visibilidad.CLAVES`: the line's `precio_costo` too).

PDF_VENTA = {"origen": "linea_pdf", "linea_id": 5, "operacion_id": 9}
PDF_FIGURAS = {"costo_unitario": 1100, "precio_costo": 950}


def _venta_pdf(db, admin_user):
    fila = Auditoria(
        item_id=ITEM,
        usuario_id=admin_user.id,
        tipo_accion=TipoAccion.VENTA_COSTO_EDITADO,
        valores_anteriores={"venta": PDF_VENTA, "costo_unitario": None, "precio_costo": 950},
        valores_nuevos={"venta": PDF_VENTA, **PDF_FIGURAS},
        fecha=FECHA,
    )
    db.add(fila)
    db.flush()
    return fila


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_a_pdf_line_hides_its_manual_and_pdf_cost_without_the_sales_cost_permission(
    client, auth_headers, rol_ventas, grant_permiso, db, admin_user, endpoint
):
    for codigo in (VER_GANANCIA_VENTA, VER_MARKUP_VENTA, VER_GANANCIA_TN, VER_COSTOS):
        grant_permiso(rol_ventas, codigo)
    fila = _venta_pdf(db, admin_user)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila)

    assert row["valores_anteriores"] == {"venta": PDF_VENTA}
    assert row["valores_nuevos"] == {"venta": PDF_VENTA}


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_a_pdf_line_comes_whole_with_the_sales_cost_permission(
    client, auth_headers, rol_ventas, grant_permiso, db, admin_user, endpoint
):
    grant_permiso(rol_ventas, VER_COSTO_VENTA)
    fila = _venta_pdf(db, admin_user)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila)

    assert row["valores_anteriores"] == {"venta": PDF_VENTA, "costo_unitario": None, "precio_costo": 950}
    assert row["valores_nuevos"] == {"venta": PDF_VENTA, **PDF_FIGURAS}


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_a_sale_of_unknown_origin_hides_the_pdf_cost_keys_too(
    client, auth_headers, rol_ventas, grant_permiso, db, admin_user, endpoint
):
    for codigo in (VER_COSTO_VENTA, VER_GANANCIA_VENTA, VER_MARKUP_VENTA, VER_GANANCIA_TN, VER_COSTOS):
        grant_permiso(rol_ventas, codigo)
    venta = {"origen": "otro"}
    fila = Auditoria(
        item_id=ITEM,
        usuario_id=admin_user.id,
        tipo_accion=TipoAccion.VENTA_COSTO_EDITADO,
        valores_nuevos={"venta": venta, "precio_costo": 950, "precio_costo_pp": 940, "total_gauss": 10},
        fecha=FECHA,
    )
    db.add(fila)
    db.flush()

    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila)

    assert row["valores_nuevos"] == {"venta": venta}
