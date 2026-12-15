"""The web audit endpoints hide sale costs and what they can be worked back from (markup, margin, profit) from a user
without `productos.ver_costos` (handoffs/auditoria-costos-web-bug-tarea.md). The row itself stays: who, when and
what kind of change; only the values go.

Covers GET /api/productos/{id}/auditoria, /api/auditoria/ultimos-cambios and /api/auditoria."""

from datetime import datetime

import pytest

from app.models.auditoria import Auditoria, TipoAccion

VER_COSTOS = "productos.ver_costos"
ITEM = 4509
FECHA = datetime(2026, 12, 1, 12, 0, 0)
HIDDEN = ("costo_unitario", "costo_total", "markup", "markup_porcentaje", "margen", "ganancia", "Costo")

ANTES = {
    "venta": {"id": 77, "costo_unitario": 900, "detalle": {"ganancia": 50, "nota": "x"}},
    "costo_unitario": 1000,
    "costo_total": 2000,
}
DESPUES = {
    "venta": {"id": 77, "costo_unitario": 1100, "detalle": {"ganancia": 40, "nota": "x"}},
    "costo_unitario": 1100,
    "costo_total": 2200,
    "lineas": [{"markup_porcentaje": 12.5, "margen": 3, "Costo": 9, "precio": 150}],
}

ENDPOINTS = {
    "producto": lambda c, h: c.get(f"/api/productos/{ITEM}/auditoria", headers=h).json(),
    "ultimos": lambda c, h: c.get("/api/auditoria/ultimos-cambios", headers=h).json(),
    "general": lambda c, h: c.get("/api/auditoria", headers=h).json()["registros"],
}


@pytest.fixture()
def fila_costo(db, admin_user):
    fila = Auditoria(
        item_id=ITEM,
        usuario_id=admin_user.id,
        tipo_accion=TipoAccion.VENTA_COSTO_EDITADO,
        valores_anteriores=ANTES,
        valores_nuevos=DESPUES,
        comentario="factura corregida",
        fecha=FECHA,
    )
    db.add(fila)
    db.flush()
    return fila


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def _row(rows, fila):
    return next(r for r in rows if r["id"] == fila.id)


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_without_ver_costos_no_cost_or_margin_value_at_any_depth(client, auth_headers, fila_costo, endpoint):
    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila_costo)

    leaked = (_keys(row["valores_anteriores"]) | _keys(row["valores_nuevos"])) & set(HIDDEN)
    assert leaked == set()
    # The change itself stays visible, and so do the values that are no cost.
    assert row["tipo_accion"] == TipoAccion.VENTA_COSTO_EDITADO.value
    assert row["comentario"] == "factura corregida"
    assert row["valores_nuevos"]["venta"] == {"id": 77, "detalle": {"nota": "x"}}
    assert row["valores_nuevos"]["lineas"] == [{"precio": 150}]


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_with_ver_costos_the_values_come_whole(client, auth_headers, rol_ventas, grant_permiso, fila_costo, endpoint):
    grant_permiso(rol_ventas, VER_COSTOS)

    row = _row(ENDPOINTS[endpoint](client, auth_headers), fila_costo)

    assert row["valores_anteriores"] == ANTES
    assert row["valores_nuevos"] == DESPUES
