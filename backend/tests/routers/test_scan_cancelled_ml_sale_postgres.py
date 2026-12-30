# ruff: noqa: F811 - the fixtures of the shipments' tests are imported by name
"""Scanning the departure of a ML sale that was cancelled is refused, like that of an annulled venta por fuera (owner,
30/12: "eso ya se debería estar haciendo"). Invented data."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.operador import Operador
from app.models.operador_actividad import OperadorActividad
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_ventas_fuera_pedidos_postgres import client, db, usuario  # noqa: F401 - fixtures

pytestmark = pytest.mark.postgres

DAY = date(2026, 12, 30)
SID = 48000000001


@pytest.fixture()
def scan(client, db, usuario):
    usuario._permisos_cache = {"envios_flex.pistoleado"}
    carrier = Logistica(nombre="Mensajería Demo", activa=True, pistoleado_asigna=True)
    operator = Operador(pin="1234", nombre="Operador Demo", activo=True)
    db.add_all([carrier, operator])
    db.flush()

    def _scan(shipping_id=SID, **more):
        data = {"shipping_id": str(shipping_id), "caja": "CAJA 1", "logistica_id": carrier.id}
        return client.post("/api/etiquetas-envio/pistolear", json={**data, "operador_id": operator.id, **more})

    return _scan


def _label(db, shipping_id=SID, **more) -> None:
    db.add(EtiquetaEnvio(shipping_id=str(shipping_id), fecha_envio=DAY, **more))
    db.flush()


def _in_ml(db, status, orders, shipping_id=SID) -> None:
    db.add(MlShipmentOps(shipment_id=shipping_id, status=status, logistic_type="self_service"))
    now = datetime.now(UTC)
    for n, order in enumerate(orders):
        order_id = shipping_id * 10 + n
        db.add(MlOrdersOps(order_id=order_id, shipping_id=shipping_id, status=order, seller_id=1, ml_last_updated=now))
    db.flush()


def _row(db, shipping_id=SID) -> EtiquetaEnvio:
    query = select(EtiquetaEnvio).where(EtiquetaEnvio.shipping_id == str(shipping_id))
    return db.scalar(query.execution_options(populate_existing=True))


def _refused(db, r) -> None:
    assert r.status_code == 410, r.text
    error = r.json()["error"]
    assert error["code"] == "VENTA_ANULADA"
    assert error["message"] == f"Venta cancelada en Mercado Libre: el paquete {SID} no se despacha. Separalo."
    row = _row(db)
    assert (row.pistoleado_at, row.logistica_id) == (None, None)
    assert db.scalars(select(OperadorActividad)).all() == []


@pytest.mark.parametrize(
    ("shipment", "orders"),
    [
        ("cancelled", ["cancelled"]),
        # The order is cancelled before its shipment says so.
        ("ready_to_ship", ["cancelled"]),
        ("ready_to_ship", ["cancelled", "cancelled"]),
        # A pack split: that label is of no parcel anymore.
        ("cancelled", ["paid"]),
        ("cancelled", []),
    ],
)
def test_it_is_refused_and_nothing_is_stored(db, scan, shipment, orders) -> None:
    _label(db)
    _in_ml(db, shipment, orders)
    _refused(db, scan())
    _refused(db, scan(forzar_asignacion=True))


def test_one_only_in_the_copy_of_gbp(db, scan) -> None:
    _label(db)
    db.add(MercadoLibreOrderShipping(mlm_id=1, mlshippingid=str(SID), mlstatus="cancelled"))
    db.flush()
    _refused(db, scan())


@pytest.mark.parametrize(
    ("shipment", "orders"),
    [("ready_to_ship", ["paid"]), ("ready_to_ship", ["cancelled", "paid"]), ("shipped", ["paid"]), (None, [])],
)
def test_the_others_are_scanned_as_before(db, scan, shipment, orders) -> None:
    _label(db)
    _in_ml(db, shipment, orders)
    # Our own copy is fresher than GBP's.
    if orders:
        db.add(MercadoLibreOrderShipping(mlm_id=1, mlshippingid=str(SID), mlstatus="cancelled"))
        db.flush()
    assert scan().status_code == 200
    assert _row(db).pistoleado_at is not None


def test_one_nobody_knows_and_one_loaded_by_hand(db, scan) -> None:
    _label(db)
    _label(db, "MAN_DEMO_1", es_manual=True)
    assert [scan().status_code, scan("MAN_DEMO_1").status_code] == [200, 200]


def test_one_scanned_before_it_was_cancelled_reads_as_before(db, scan) -> None:
    _label(db)
    assert scan().status_code == 200
    _in_ml(db, "cancelled", ["cancelled"])
    r = scan()
    assert (r.status_code, r.json()["error"]["code"]) == (409, "YA_PISTOLEADA")


def test_it_is_not_counted_as_left_to_scan(client, db, scan) -> None:
    """Otherwise the messenger's day never reads as complete."""
    _label(db)
    _label(db, SID + 1)
    _label(db, SID + 2)
    assert scan(SID + 1).status_code == 200
    assert scan(SID + 2).status_code == 200
    _in_ml(db, "cancelled", ["cancelled"])
    # Already scanned: it still counts as scanned.
    _in_ml(db, "cancelled", ["cancelled"], SID + 2)
    r = client.get("/api/etiquetas-envio/pistoleado/stats", params={"fecha": str(DAY)}).json()
    assert (r["total_etiquetas"], r["pistoleadas"], r["pendientes"], r["porcentaje"]) == (2, 2, 0, 100.0)
