"""Pedidos export readers hide orders flagged as gone from GBP (`soh_borrado_en_gbp_at`).

`sync_archived_orders` used to DELETE the header and lines of an order GBP stopped returning; now it flags the header.
Every reader of /pedidos-export, /pedidos-local and /pedidos-simple must answer exactly as if the flagged order (and its
lines) did not exist, and keep the present order unchanged. Besides a flagged order with its own `soh_id`, a flagged
"twin" of another branch shares the present order's `soh_id`: readers that look lines or headers up by `soh_id` only
must not leak it.

Postgres (`tests/routers/_pg_app`). Invented data only.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from app.api.endpoints import pedidos_export
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.models.tb_item import TBItem
from app.models.tienda_nube_order import TiendaNubeOrder
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name

pytestmark = pytest.mark.postgres


@pytest.fixture(autouse=True)
def _permiso_pendientes(rol_admin, grant_permiso):
    """The /pedidos-simple and /pedidos-local routes ask for the Export tab's permission (same class as #2742)."""
    grant_permiso(rol_admin, "pedidos.ver_pendientes")


COMP, BRA, TWIN_BRA = 1, 7, 8
PRESENT, FLAGGED = 890001, 890002
USER_P, USER_F = 990001, 990002
PROV_P, PROV_F = "Provincia Presente", "Provincia Borrada"
GONE = datetime(2026, 11, 30, 3, 0)
UPDATED_P = datetime(2026, 11, 20, 10, 0)
UPDATED_F = datetime(2026, 11, 29, 10, 0)


def _header(db, soh_id, bra_id, user_id, province, *, flagged, **extra):
    fields = dict(
        comp_id=COMP,
        bra_id=bra_id,
        soh_id=soh_id,
        soh_cd=datetime.now() - timedelta(days=2),
        ssos_id=20,
        soh_total=Decimal("1000"),
        user_id=user_id,
        export_id=80,
        export_activo=True,
        mlo_id=555,
        soh_mlid=f"ML{soh_id}{bra_id}",
        ws_internalid=f"WS{soh_id}{bra_id}",
        override_shipping_province=province,
        soh_packagesqty=5,
        soh_lastupdate=UPDATED_F,
        soh_borrado_en_gbp_at=GONE if flagged else None,
    )
    fields.update(extra)
    db.add(SaleOrderHeader(**fields))


def _line(db, soh_id, bra_id, sod_id, item_id, qty):
    db.add(
        SaleOrderDetail(
            comp_id=COMP,
            bra_id=bra_id,
            soh_id=soh_id,
            sod_id=sod_id,
            item_id=item_id,
            sod_qty=qty,
            sod_price=Decimal("100"),
            sod_priority=1,
        )
    )


@pytest.fixture()
def orders(db):
    for item_id in (11, 12):
        db.add(TBItem(comp_id=COMP, item_id=item_id, item_code=f"SKU{item_id}", item_desc=f"Item {item_id}"))
    # Present order: 2 units of item 11.
    _header(db, PRESENT, BRA, USER_P, PROV_P, flagged=False, soh_packagesqty=2, soh_lastupdate=UPDATED_P)
    _line(db, PRESENT, BRA, 1, 11, 2)
    # Flagged order, same shape, its own soh_id; it already holds a shipping code.
    _header(db, FLAGGED, BRA, USER_F, PROV_F, flagged=True, codigo_envio_interno="COD-F")
    _line(db, FLAGGED, BRA, 2, 11, 3)
    # Flagged twin: another branch, same soh_id as the present order (a TN order waiting for enrichment).
    _header(
        db,
        PRESENT,
        TWIN_BRA,
        50021,
        PROV_F,
        flagged=True,
        ws_internalid=None,
        tiendanube_number="TN-TWIN",
        soh_internalannotation="Orden: 5 (123456)",
    )
    _line(db, PRESENT, TWIN_BRA, 3, 12, 7)
    for tno_id, soh_id, bra_id in ((1, PRESENT, BRA), (2, FLAGGED, BRA), (3, PRESENT, TWIN_BRA)):
        db.add(TiendaNubeOrder(comp_id=COMP, tno_id=tno_id, tno_orderid=7000 + tno_id, bra_id=bra_id, soh_id=soh_id))
    db.flush()


def _get(client, headers, url, **params):
    resp = client.get(url, params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _keys(rows):
    return [(r["soh_id"], r["bra_id"]) for r in rows]


# ── /pedidos-export ────────────────────────────────────────────────────────


def test_por_export_lists_only_present_orders(client, admin_auth_headers, orders):
    rows = _get(client, admin_auth_headers, "/api/pedidos-export/por-export/80")

    assert _keys(rows) == [(PRESENT, BRA)]


def test_estadisticas_export_ignore_flagged_orders(client, admin_auth_headers, orders):
    stats = _get(client, admin_auth_headers, "/api/pedidos-export/estadisticas/80")

    assert stats["total_pedidos"] == 1
    assert stats["total_bultos"] == 2
    assert stats["pendientes_etiqueta"] == 1
    assert stats["con_ml"] == 1
    assert stats["con_tiendanube"] == 1
    assert datetime.fromisoformat(stats["ultima_actualizacion"]) == UPDATED_P


def test_asignar_codigo_envio_treats_flagged_orders_as_absent(client, admin_auth_headers, orders, db):
    gone = client.post(
        f"/api/pedidos-export/asignar-codigo-envio/{FLAGGED}", params={"codigo": "X"}, headers=admin_auth_headers
    )
    # The flagged order's code is free, as it was once the row was deleted.
    ok = client.post(
        f"/api/pedidos-export/asignar-codigo-envio/{PRESENT}", params={"codigo": "COD-F"}, headers=admin_auth_headers
    )

    assert gone.status_code == 404
    assert ok.status_code == 200, ok.text
    present = db.get(SaleOrderHeader, (COMP, BRA, PRESENT))
    twin = db.get(SaleOrderHeader, (COMP, TWIN_BRA, PRESENT))
    db.refresh(present)
    db.refresh(twin)
    assert present.codigo_envio_interno == "COD-F"
    assert twin.codigo_envio_interno is None


def test_todos_lists_only_present_orders(client, admin_auth_headers, orders):
    rows = _get(client, admin_auth_headers, "/api/pedidos-export/todos")

    assert _keys(rows) == [(PRESENT, BRA)]


def test_items_hide_lines_of_flagged_orders(client, admin_auth_headers, orders):
    present = _get(client, admin_auth_headers, f"/api/pedidos-export/{PRESENT}/items")
    flagged = _get(client, admin_auth_headers, f"/api/pedidos-export/{FLAGGED}/items")

    assert [(i["item_id"], i["cantidad"]) for i in present] == [(11, 2)]
    assert flagged == []


def test_estadisticas_sincronizacion_ignore_flagged_orders(client, admin_auth_headers, orders):
    stats = _get(client, admin_auth_headers, "/api/pedidos-export/estadisticas-sincronizacion")

    assert (stats["total_pedidos"], stats["activos"], stats["archivados"]) == (1, 1, 0)


def test_export_80_processing_treats_flagged_orders_as_absent(db, orders):
    """The flagged order is not "in our DB"; a flagged twin neither gives lines to its present namesake nor gets a
    shipping code, a TN order id from its note, or counts as enriched."""
    service_only = 890003
    _header(db, service_only, BRA, USER_P, PROV_P, flagged=False)
    _line(db, service_only, BRA, 4, 2953, 1)
    _header(db, service_only, TWIN_BRA, USER_F, PROV_F, flagged=True)
    _line(db, service_only, TWIN_BRA, 5, 11, 1)
    # Without its TN row the twin's order id can only come from its internal note (the reader under test); the raw
    # tno_orderid UPDATE is a writer and is out of scope.
    db.query(TiendaNubeOrder).filter(TiendaNubeOrder.bra_id == TWIN_BRA).delete()
    db.flush()
    data = [{"IDPedido": PRESENT}, {"IDPedido": FLAGGED}, {"IDPedido": service_only}]

    with patch.object(pedidos_export, "enriquecer_pedidos_tiendanube", return_value=None):
        result = asyncio.run(pedidos_export.procesar_pedidos_export_80_async(data, db))

    assert result["actualizados"] == 1
    assert result["excluidos"] == 1
    assert result["tn_enriquecidos"] == 0
    twin = db.get(SaleOrderHeader, (COMP, TWIN_BRA, PRESENT))
    db.refresh(twin)
    assert twin.codigo_envio_interno is None
    assert twin.ws_internalid is None
    present = db.get(SaleOrderHeader, (COMP, BRA, PRESENT))
    db.refresh(present)
    assert present.codigo_envio_interno == f"{BRA}-{PRESENT}"


# ── /pedidos-local ─────────────────────────────────────────────────────────


def test_pedidos_local_lists_only_present_orders(client, admin_auth_headers, orders):
    rows = _get(client, admin_auth_headers, "/api/pedidos-local", ssos_id=20)

    assert _keys(rows) == [(PRESENT, BRA)]
    assert [(i["item_id"], i["cantidad"]) for i in rows[0]["items"]] == [(11, 2)]


def test_pedidos_local_usuarios_y_provincias_ignore_flagged_orders(client, admin_auth_headers, orders):
    usuarios = _get(client, admin_auth_headers, "/api/pedidos-local/usuarios-disponibles", ssos_id=20)
    provincias = _get(client, admin_auth_headers, "/api/pedidos-local/provincias-disponibles", ssos_id=20)

    assert [u["user_id"] for u in usuarios] == [USER_P]
    assert provincias == [PROV_P]


def test_pedidos_local_estadisticas_ignore_flagged_orders(client, admin_auth_headers, orders):
    stats = _get(client, admin_auth_headers, "/api/pedidos-local/estadisticas", ssos_id=20)

    assert stats["total_pedidos"] == 1
    assert stats["total_items"] == 2
    assert stats["con_tiendanube"] == 1
    assert stats["con_mercadolibre"] == 1
    assert stats["sin_direccion"] == 1


# ── /pedidos-simple ────────────────────────────────────────────────────────


def test_pedidos_simple_lists_only_present_orders(client, admin_auth_headers, orders):
    rows = _get(client, admin_auth_headers, "/api/pedidos-simple", limit=500)

    assert _keys(rows) == [(PRESENT, BRA)]
    assert [(i["item_id"], i["cantidad"]) for i in rows[0]["items"]] == [(11, 2)]


def test_pedidos_simple_estadisticas_ignore_flagged_orders(client, admin_auth_headers, orders):
    stats = _get(client, admin_auth_headers, "/api/pedidos-simple/estadisticas")

    assert stats["total_pedidos"] == 1
    assert stats["total_items"] == 1
    assert stats["con_tiendanube"] == 1
    assert stats["con_mercadolibre"] == 1
    assert stats["sin_direccion"] == 1
    assert datetime.fromisoformat(stats["ultima_sync"]) == UPDATED_P


def test_pedidos_simple_usuarios_y_provincias_ignore_flagged_orders(client, admin_auth_headers, orders):
    usuarios = _get(client, admin_auth_headers, "/api/pedidos-simple/usuarios-disponibles")
    provincias = _get(client, admin_auth_headers, "/api/pedidos-simple/provincias-disponibles")

    assert [u["user_id"] for u in usuarios] == [USER_P]
    assert provincias == [PROV_P]


def test_pedidos_simple_updates_treat_flagged_orders_as_absent(client, admin_auth_headers, orders, db):
    bultos = client.put(
        f"/api/pedidos-simple/{FLAGGED}/bultos-domicilio", params={"num_bultos": 3}, headers=admin_auth_headers
    )
    override = client.put(
        f"/api/pedidos-simple/{FLAGGED}/override-shipping", json={"direccion": "Calle 1"}, headers=admin_auth_headers
    )
    borrar = client.delete(f"/api/pedidos-simple/{FLAGGED}/override-shipping", headers=admin_auth_headers)
    present = client.put(
        f"/api/pedidos-simple/{PRESENT}/bultos-domicilio", params={"num_bultos": 3}, headers=admin_auth_headers
    )

    assert (bultos.status_code, override.status_code, borrar.status_code) == (404, 404, 404)
    assert present.status_code == 200, present.text
    row = db.get(SaleOrderHeader, (COMP, BRA, PRESENT))
    twin = db.get(SaleOrderHeader, (COMP, TWIN_BRA, PRESENT))
    db.refresh(row)
    db.refresh(twin)
    assert row.override_num_bultos == 3
    assert twin.override_num_bultos is None


def test_pedidos_simple_label_ignores_flagged_orders(client, admin_auth_headers, orders):
    flagged = client.get(f"/api/pedidos-simple/{FLAGGED}/etiqueta-zpl", headers=admin_auth_headers)
    present = client.get(f"/api/pedidos-simple/{PRESENT}/etiqueta-zpl", headers=admin_auth_headers)

    assert flagged.status_code == 404
    assert present.status_code == 200, present.text
    assert '^FD"2"^FS' in present.text
    assert "SKU12" not in present.text
