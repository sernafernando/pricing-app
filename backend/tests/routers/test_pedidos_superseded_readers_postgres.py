"""Readers of the sale order mirror sum only live lines (odd/tasks/pedidos-doblados.md S3, S4, S5, S8).

The sync flags the lines GBP replaced when an order was re-saved (`sod_superseded_at`, never deleted). Every reader
of `sod_qty` / the order lines skips them, so the 304647 shape (5 items 10/10/10/5/5 saved twice) shows 10, not 20.
Each endpoint also keeps its previous answer for a clean order. `/pedidos-local` adds per order `en_edicion` (a live
line is being edited in GBP) and `lineas_superan_total` (Σ live qty·price above soh_total, which includes IVA).

Postgres (`tests/routers/_pg_app`): `/pedidos-local` uses DISTINCT ON and the export 80 processing a `::text` cast.
Invented data only.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from app.api.endpoints import pedidos_export
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.models.tb_customer import TBCustomer
from app.models.tb_item import TBItem
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name

pytestmark = pytest.mark.postgres


@pytest.fixture(autouse=True)
def _permiso_pendientes(rol_admin, grant_permiso):
    """The /pedidos-simple and /pedidos-local routes ask for the Export tab's permission (same class as #2742)."""
    grant_permiso(rol_admin, "pedidos.ver_pendientes")


COMP, BRA = 1, 7
RESAVED, CLEAN, STALE, EDITING, NO_TOTAL, ZERO_TOTAL, OLD_EDIT = 880001, 880002, 880003, 880004, 880005, 880006, 880007
CUST = 77001
FLAG = datetime(2026, 11, 30, 15, 20)
PRICE = Decimal("100")


def _header(db, soh_id, soh_total, **extra):
    db.add(
        SaleOrderHeader(
            comp_id=COMP,
            bra_id=BRA,
            soh_id=soh_id,
            soh_cd=datetime.now() - timedelta(days=2),
            ssos_id=20,
            soh_total=soh_total,
            cust_id=CUST,
            export_id=80,
            export_activo=True,
            **extra,
        )
    )


def _line(db, soh_id, sod_id, item_id, qty, priority, superseded=False, editing=None):
    db.add(
        SaleOrderDetail(
            comp_id=COMP,
            bra_id=BRA,
            soh_id=soh_id,
            sod_id=sod_id,
            item_id=item_id,
            sod_qty=qty,
            sod_price=PRICE,
            sod_priority=priority,
            sod_isediting=editing,
            sod_superseded_at=FLAG if superseded else None,
        )
    )


SHAPE = [(11, 10), (12, 10), (13, 10), (14, 5), (15, 5)]  # 304647: 40 units, 4000 + IVA


@pytest.fixture()
def orders(db):
    db.add(TBCustomer(comp_id=COMP, cust_id=CUST, cust_name="Cliente Inventado"))
    for item_id, _ in SHAPE:
        db.add(TBItem(comp_id=COMP, item_id=item_id, item_code=f"SKU{item_id}", item_desc=f"Item {item_id}"))
    # Re-saved order: old generation flagged by the sync, new generation live.
    _header(db, RESAVED, Decimal("4420"))
    for n, (item_id, qty) in enumerate(SHAPE, start=1):
        _line(db, RESAVED, 100 + n, item_id, qty, n, superseded=True)
        _line(db, RESAVED, 110 + n, item_id, qty, n)
    # Clean order.
    _header(db, CLEAN, Decimal("553"))
    _line(db, CLEAN, 201, 11, 2, 1)
    _line(db, CLEAN, 202, 12, 3, 2)
    # Stale lines the backfill has not flagged yet: Σ 8000 > 4420.
    _header(db, STALE, Decimal("4420"))
    for n, (item_id, qty) in enumerate(SHAPE, start=1):
        _line(db, STALE, 300 + n, item_id, qty, n)
        _line(db, STALE, 310 + n, item_id, qty, n)
    # Order being edited in GBP: a live line has isEditing.
    _header(db, EDITING, Decimal("110.5"))
    _line(db, EDITING, 401, 11, 1, 1, editing=True)
    # No total / zero total: never flagged.
    _header(db, NO_TOTAL, None)
    _line(db, NO_TOTAL, 501, 11, 50, 1)
    _header(db, ZERO_TOTAL, Decimal("0"))
    _line(db, ZERO_TOTAL, 601, 11, 50, 1)
    # Only the superseded line had isEditing: not in edition any more.
    _header(db, OLD_EDIT, Decimal("110.5"))
    _line(db, OLD_EDIT, 701, 11, 1, 1, superseded=True, editing=True)
    _line(db, OLD_EDIT, 702, 11, 1, 1, editing=False)
    db.flush()


@pytest.fixture()
def con_permisos():
    with (
        patch("app.services.permisos_service.PermisosService.tiene_permiso", return_value=True),
        patch(
            "app.services.permisos_service.PermisosService.obtener_permisos_usuario", return_value={"envios_flex.ver"}
        ),
    ):
        yield


def _pedidos_local(client, headers) -> dict:
    resp = client.get("/api/pedidos-local", params={"ssos_id": 20}, headers=headers)
    assert resp.status_code == 200, resp.text
    return {p["soh_id"]: p for p in resp.json()}


# ── /pedidos-local (Preparación) ───────────────────────────────────────────


def test_pedidos_local_sums_only_live_lines(client, admin_auth_headers, orders):
    pedido = _pedidos_local(client, admin_auth_headers)[RESAVED]

    assert pedido["total_items"] == 40
    assert {i["item_id"]: i["cantidad"] for i in pedido["items"]} == {11: 10, 12: 10, 13: 10, 14: 5, 15: 5}


def test_pedidos_local_keeps_a_clean_order_as_before(client, admin_auth_headers, orders):
    pedido = _pedidos_local(client, admin_auth_headers)[CLEAN]

    assert pedido["total_items"] == 5
    assert {i["item_id"]: i["cantidad"] for i in pedido["items"]} == {11: 2, 12: 3}
    assert {i["item_code"] for i in pedido["items"]} == {"SKU11", "SKU12"}
    assert pedido["soh_total"] == 553
    assert pedido["en_edicion"] is False
    assert pedido["lineas_superan_total"] is False


def test_pedidos_local_flags_orders_being_edited(client, admin_auth_headers, orders):
    pedidos = _pedidos_local(client, admin_auth_headers)

    assert pedidos[EDITING]["en_edicion"] is True
    assert pedidos[OLD_EDIT]["en_edicion"] is False  # only its superseded line had isEditing
    assert pedidos[RESAVED]["en_edicion"] is False


def test_pedidos_local_flags_lines_above_the_order_total(client, admin_auth_headers, orders):
    pedidos = _pedidos_local(client, admin_auth_headers)

    assert pedidos[STALE]["lineas_superan_total"] is True  # 8000 > 4420 · 1.005
    assert pedidos[RESAVED]["lineas_superan_total"] is False  # 4000 live vs 4420 with IVA
    assert pedidos[EDITING]["lineas_superan_total"] is False
    assert pedidos[NO_TOTAL]["lineas_superan_total"] is False
    assert pedidos[ZERO_TOTAL]["lineas_superan_total"] is False


def test_pedidos_local_estadisticas_counts_only_live_lines(client, admin_auth_headers, orders):
    resp = client.get("/api/pedidos-local/estadisticas", params={"ssos_id": 20}, headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    # 40 re-saved + 5 clean + 80 stale (not flagged) + 1 editing + 50 + 50 + 1
    assert resp.json()["total_items"] == 40 + 5 + 80 + 1 + 50 + 50 + 1


# ── /pedidos-simple ────────────────────────────────────────────────────────


def test_pedidos_simple_lists_only_live_lines(client, admin_auth_headers, orders):
    resp = client.get("/api/pedidos-simple", params={"limit": 500}, headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    pedidos = {p["soh_id"]: p for p in resp.json()}
    assert sorted((i["item_id"], i["cantidad"]) for i in pedidos[RESAVED]["items"]) == [
        (11, 10),
        (12, 10),
        (13, 10),
        (14, 5),
        (15, 5),
    ]
    assert sorted((i["item_id"], i["cantidad"]) for i in pedidos[CLEAN]["items"]) == [(11, 2), (12, 3)]


def test_pedidos_simple_estadisticas_counts_only_live_lines(client, admin_auth_headers, orders):
    resp = client.get("/api/pedidos-simple/estadisticas", headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    # lines: 5 re-saved + 2 clean + 10 stale + 1 editing + 1 + 1 + 1 (old edit: one live)
    assert resp.json()["total_items"] == 5 + 2 + 10 + 1 + 1 + 1 + 1


def test_pedidos_simple_label_counts_only_live_lines(client, admin_auth_headers, orders):
    resaved = client.get(f"/api/pedidos-simple/{RESAVED}/etiqueta-zpl", headers=admin_auth_headers)
    clean = client.get(f"/api/pedidos-simple/{CLEAN}/etiqueta-zpl", headers=admin_auth_headers)

    assert resaved.status_code == 200, resaved.text
    assert clean.status_code == 200, clean.text
    assert '^FD"40"^FS' in resaved.text
    assert resaved.text.count("SKU11") == clean.text.count("SKU11")  # each SKU once, not once per generation
    assert '^FD"5"^FS' in clean.text


# ── /pedidos-export ────────────────────────────────────────────────────────


def test_pedidos_export_items_lists_only_live_lines(client, admin_auth_headers, orders):
    resaved = client.get(f"/api/pedidos-export/{RESAVED}/items", headers=admin_auth_headers)
    clean = client.get(f"/api/pedidos-export/{CLEAN}/items", headers=admin_auth_headers)

    assert resaved.status_code == 200, resaved.text
    assert sorted(i["cantidad"] for i in resaved.json()) == [5, 5, 10, 10, 10]
    assert sorted((i["item_id"], i["cantidad"], i["precio_unitario"]) for i in clean.json()) == [
        (11, 2, 100),
        (12, 3, 100),
    ]


def test_export_80_ignores_superseded_lines_when_excluding_service_only_orders(db, orders):
    """An order whose only live line is a shipping item (2953) is excluded even if a superseded line held a product;
    a clean order stays valid as before."""
    service_only = 880099
    _header(db, service_only, Decimal("10"))
    _line(db, service_only, 901, 11, 1, 1, superseded=True)
    _line(db, service_only, 902, 2953, 1, 2)
    db.flush()
    data = [{"IDPedido": CLEAN}, {"IDPedido": service_only}]

    with patch.object(pedidos_export, "enriquecer_pedidos_tiendanube", return_value=None):
        result = asyncio.run(pedidos_export.procesar_pedidos_export_80_async(data, db))

    assert result["excluidos"] == 1
    assert result["actualizados"] == 1


# ── etiquetas-envio manual label ───────────────────────────────────────────


def test_manual_label_counts_only_live_lines(client, admin_auth_headers, orders, db, con_permisos):
    for shipping_id, soh_id in (("MAN_TEST_RESAVED", RESAVED), ("MAN_TEST_CLEAN", CLEAN)):
        db.add(
            EtiquetaEnvio(
                shipping_id=shipping_id,
                fecha_envio=date.today(),
                es_manual=True,
                manual_soh_id=soh_id,
                manual_bra_id=BRA,
                manual_receiver_name="Destinatario Inventado",
            )
        )
    db.flush()

    resaved = client.get("/api/etiquetas-envio/MAN_TEST_RESAVED/etiqueta-manual", headers=admin_auth_headers)
    clean = client.get("/api/etiquetas-envio/MAN_TEST_CLEAN/etiqueta-manual", headers=admin_auth_headers)

    assert resaved.status_code == 200, resaved.text
    assert '^FD"40"^FS' in resaved.text
    assert clean.status_code == 200, clean.text
    assert '^FD"5"^FS' in clean.text


# ── seriales: traza por cliente ────────────────────────────────────────────


def test_traza_cliente_lists_only_live_order_lines(client, admin_auth_headers, orders, rol_admin, grant_permiso):
    grant_permiso(rol_admin, "traza.ver")  # the backend asks for Traza's permission too (same class as #2742)
    resp = client.get(f"/api/seriales/traza/cliente/{CUST}", headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    pedidos = {p["soh_id"]: p for p in resp.json()["pedidos"]}
    assert [line["sod_id"] for line in pedidos[RESAVED]["lineas"]] == [111, 112, 113, 114, 115]
    assert [(line["sod_id"], line["cantidad"]) for line in pedidos[CLEAN]["lineas"]] == [(201, 2.0), (202, 3.0)]
