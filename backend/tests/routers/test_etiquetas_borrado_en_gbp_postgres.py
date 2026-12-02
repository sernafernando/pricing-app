"""Etiquetas / colectas readers hide orders flagged as gone from GBP (`soh_borrado_en_gbp_at`).

`sync_archived_orders` used to DELETE the header (and its lines) of an order GBP no longer returns; now it flags the
header. Every reader of the labels screens must behave exactly as if the flagged header (and its lines) did not
exist: the ERP status of a shipping falls back to the next most recent present order, or to the history-table
"Facturado" check when no present order is left; lookups by (bra_id, soh_id) answer 404; line sums skip its lines.

Shape seeded by `pedidos` (invented data):
- SHIP_PRESENT: one present order in status EN_PREP.
- SHIP_SUPERSEDED: an older present order (status PREVIO) and a newer flagged one (status EN_PREP) for the same
  mlo_id: the ERP status is PREVIO, as if the newer one had been deleted.
- SHIP_FACTURADO: only a flagged order (EN_PREP) plus an invoiced history row: "Facturado" where the history fallback
  applies, no ERP status where it does not.

Postgres (`tests/routers/_pg_app`): the readers use window functions over the Postgres mirror.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest

from app.models.colecta import Colecta
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.operador import Operador
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.models.sale_order_header_history import SaleOrderHeaderHistory
from app.models.sale_order_status import SaleOrderStatus
from app.models.tb_customer import TBCustomer
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name

pytestmark = pytest.mark.postgres

COMP, BRA, OTRA_BRA = 1, 7, 8
FECHA = date(2026, 11, 30)
FLAG = datetime(2026, 12, 1, 3, 0)
CUST_PRESENTE, CUST_BORRADO = 77101, 77102

PREVIO, EN_PREP = 9101, 9102  # EN_PREP is named "En Preparación" (pistoleado stats count it)
SOH_PRESENTE, SOH_PREVIO, SOH_NUEVO_BORRADO, SOH_BORRADO = 960001, 960002, 960003, 960004
MLO_PRESENTE, MLO_SUPERSEDED, MLO_FACTURADO = 700001, 700002, 700003
SHIP_PRESENTE, SHIP_SUPERSEDED, SHIP_FACTURADO = "SHIP_PRESENTE", "SHIP_SUPERSEDED", "SHIP_FACTURADO"
MAN_PRESENTE, MAN_BORRADO = "MAN_PRESENTE", "MAN_BORRADO"


def _header(db, bra_id, soh_id, mlo_id, ssos_id, cust_id, dias_atras, borrado=False):
    db.add(
        SaleOrderHeader(
            comp_id=COMP,
            bra_id=bra_id,
            soh_id=soh_id,
            mlo_id=mlo_id,
            soh_cd=datetime(2026, 11, 29) - timedelta(days=dias_atras),
            ssos_id=ssos_id,
            cust_id=cust_id,
            soh_total=Decimal("100"),
            soh_borrado_en_gbp_at=FLAG if borrado else None,
        )
    )


@pytest.fixture()
def pedidos(db):
    db.add(SaleOrderStatus(ssos_id=PREVIO, ssos_name="Estado Previo", ssos_color="#111111"))
    db.add(SaleOrderStatus(ssos_id=EN_PREP, ssos_name="En Preparación", ssos_color="#222222"))
    db.add(TBCustomer(comp_id=COMP, cust_id=CUST_PRESENTE, cust_name="Cliente Presente"))
    db.add(TBCustomer(comp_id=COMP, cust_id=CUST_BORRADO, cust_name="Cliente Borrado"))

    _header(db, BRA, SOH_PRESENTE, MLO_PRESENTE, EN_PREP, CUST_PRESENTE, dias_atras=1)
    _header(db, BRA, SOH_PREVIO, MLO_SUPERSEDED, PREVIO, CUST_PRESENTE, dias_atras=5)
    _header(db, OTRA_BRA, SOH_NUEVO_BORRADO, MLO_SUPERSEDED, EN_PREP, CUST_PRESENTE, dias_atras=1, borrado=True)
    _header(db, BRA, SOH_BORRADO, MLO_FACTURADO, EN_PREP, CUST_BORRADO, dias_atras=1, borrado=True)
    db.add(
        SaleOrderHeaderHistory(
            comp_id=COMP,
            bra_id=BRA,
            soh_id=SOH_BORRADO,
            sohh_id=1,
            mlo_id=MLO_FACTURADO,
            sohh_cd=datetime(2026, 11, 29),
            ct_transaction=555001,
        )
    )
    for mlm_id, (mlo_id, ship) in enumerate(
        ((MLO_PRESENTE, SHIP_PRESENTE), (MLO_SUPERSEDED, SHIP_SUPERSEDED), (MLO_FACTURADO, SHIP_FACTURADO)),
        start=880001,
    ):
        db.add(
            MercadoLibreOrderShipping(
                comp_id=COMP, mlm_id=mlm_id, mlo_id=mlo_id, mlshippingid=ship, mlstatus="ready_to_ship"
            )
        )
    db.flush()


@pytest.fixture()
def con_permisos():
    with (
        patch("app.services.permisos_service.PermisosService.tiene_permiso", return_value=True),
        patch(
            "app.services.permisos_service.PermisosService.obtener_permisos_usuario",
            return_value={
                "envios_flex.ver",
                "envios_flex.subir_etiquetas",
                "envios_flex.pistoleado",
                "pedidos.crear_envio_flex",
            },
        ),
        patch("app.api.endpoints.etiquetas_manual._geocode_envio_manual", new=AsyncMock()),
    ):
        yield


@pytest.fixture()
def colecta(db, pedidos):
    c = Colecta(fecha=FECHA, numero=1, estado=Colecta.ESTADO_PENDIENTE)
    db.add(c)
    db.flush()
    for ship in (SHIP_PRESENTE, SHIP_SUPERSEDED, SHIP_FACTURADO):
        db.add(EtiquetaColecta(shipping_id=ship, fecha_carga=FECHA, colecta_id=c.id))
    db.flush()
    return c


@pytest.fixture()
def logistica(db):
    log = Logistica(nombre="Logistica Inventada", activa=True, pistoleado_asigna=False)
    db.add(log)
    db.flush()
    return log


@pytest.fixture()
def operador(db):
    op = Operador(pin="9911", nombre="Operador Inventado", activo=True)
    db.add(op)
    db.flush()
    return op


@pytest.fixture()
def etiquetas_envio(db, pedidos, logistica):
    for ship in (SHIP_PRESENTE, SHIP_SUPERSEDED, SHIP_FACTURADO):
        db.add(EtiquetaEnvio(shipping_id=ship, fecha_envio=FECHA, logistica_id=logistica.id))
    for ship, soh_id in ((MAN_PRESENTE, SOH_PRESENTE), (MAN_BORRADO, SOH_BORRADO)):
        db.add(
            EtiquetaEnvio(
                shipping_id=ship,
                fecha_envio=FECHA,
                es_manual=True,
                manual_soh_id=soh_id,
                manual_bra_id=BRA,
                manual_receiver_name="Destinatario Inventado",
            )
        )
    db.flush()


# ── colectas ───────────────────────────────────────────────────────────────


def test_colectas_breakdown_ignores_flagged_orders(client, admin_auth_headers, colecta, con_permisos):
    resp = client.get("/api/colectas", headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    [fila] = [c for c in resp.json() if c["id"] == colecta.id]
    assert fila["total_etiquetas"] == 3
    assert {e["nombre"]: e["cantidad"] for e in fila["por_estado_erp"]} == {
        "En Preparación": 1,
        "Estado Previo": 1,
        "Facturado": 1,
    }


# ── etiquetas-colecta ──────────────────────────────────────────────────────


def test_etiquetas_colecta_listing_ignores_flagged_orders(client, admin_auth_headers, colecta, con_permisos):
    resp = client.get("/api/etiquetas-colecta", params={"colecta_id": colecta.id}, headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    filas = {e["shipping_id"]: (e["ssos_id"], e["ssos_name"]) for e in resp.json()}
    assert filas == {
        SHIP_PRESENTE: (EN_PREP, "En Preparación"),
        SHIP_SUPERSEDED: (PREVIO, "Estado Previo"),
        SHIP_FACTURADO: (None, "Facturado"),
    }


def test_etiquetas_colecta_stats_ignore_flagged_orders(client, admin_auth_headers, colecta, con_permisos):
    stats = client.get(
        "/api/etiquetas-colecta/estadisticas",
        params={"fecha_desde": str(FECHA), "fecha_hasta": str(FECHA)},
        headers=admin_auth_headers,
    )
    por_dia = client.get(
        "/api/etiquetas-colecta/estadisticas-por-dia",
        params={"fecha_desde": str(FECHA), "fecha_hasta": str(FECHA)},
        headers=admin_auth_headers,
    )
    filtrado = client.get(
        "/api/etiquetas-colecta/estadisticas",
        params={"fecha_desde": str(FECHA), "fecha_hasta": str(FECHA), "ssos_id": EN_PREP},
        headers=admin_auth_headers,
    )

    assert stats.status_code == 200, stats.text
    assert stats.json()["total"] == 3
    assert stats.json()["por_estado_erp"] == {"En Preparación": 1, "Estado Previo": 1}
    assert por_dia.status_code == 200, por_dia.text
    [dia] = por_dia.json()["dias"]
    assert dia["total"] == 3
    assert dia["por_estado_erp"] == {"En Preparación": 1, "Estado Previo": 1}
    assert filtrado.json()["total"] == 1


# ── etiquetas-envio listing (shared ML + manual status subqueries) ─────────


def test_etiquetas_envio_listing_ignores_flagged_orders(client, admin_auth_headers, etiquetas_envio, con_permisos):
    resp = client.get("/api/etiquetas-envio", params={"fecha_envio": str(FECHA)}, headers=admin_auth_headers)

    assert resp.status_code == 200, resp.text
    filas = {e["shipping_id"]: (e["ssos_id"], e["ssos_name"]) for e in resp.json()}
    assert filas == {
        SHIP_PRESENTE: (EN_PREP, "En Preparación"),
        SHIP_SUPERSEDED: (PREVIO, "Estado Previo"),
        SHIP_FACTURADO: (None, "Facturado"),
        MAN_PRESENTE: (EN_PREP, "En Preparación"),
        MAN_BORRADO: (None, "Facturado"),
    }


# ── pistoleado ─────────────────────────────────────────────────────────────


def test_pistolear_reports_erp_status_ignoring_flagged_orders(
    client, admin_auth_headers, etiquetas_envio, logistica, operador, con_permisos
):
    logistica_id, operador_id = logistica.id, operador.id  # the endpoint commits
    estados = {}
    for ship in (SHIP_PRESENTE, SHIP_SUPERSEDED, SHIP_FACTURADO):
        resp = client.post(
            "/api/etiquetas-envio/pistolear",
            json={"shipping_id": ship, "caja": "CAJA 1", "logistica_id": logistica_id, "operador_id": operador_id},
            headers=admin_auth_headers,
        )
        assert resp.status_code == 200, resp.text
        estados[ship] = resp.json()["estado_erp"]

    assert estados == {SHIP_PRESENTE: "En Preparación", SHIP_SUPERSEDED: "Estado Previo", SHIP_FACTURADO: None}


def test_pistoleado_stats_en_preparacion_ignores_flagged_orders(
    client, admin_auth_headers, db, etiquetas_envio, logistica, con_permisos
):
    db.query(EtiquetaEnvio).filter(EtiquetaEnvio.shipping_id.like("SHIP_%")).update(
        {EtiquetaEnvio.pistoleado_at: datetime(2026, 11, 30, 10, 0)}, synchronize_session=False
    )
    db.flush()

    resp = client.get(
        "/api/etiquetas-envio/pistoleado/stats",
        params={"fecha": str(FECHA), "logistica_id": logistica.id},
        headers=admin_auth_headers,
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["pistoleadas"] == 3
    assert resp.json()["en_preparacion"] == 1


# ── manual shipments: order lookups by (bra_id, soh_id) ────────────────────


def test_lookup_pedido_answers_404_for_a_flagged_order(client, admin_auth_headers, pedidos, con_permisos):
    presente = client.get(
        "/api/etiquetas-envio/lookup-pedido", params={"soh_id": SOH_PRESENTE, "bra_id": BRA}, headers=admin_auth_headers
    )
    borrado = client.get(
        "/api/etiquetas-envio/lookup-pedido", params={"soh_id": SOH_BORRADO, "bra_id": BRA}, headers=admin_auth_headers
    )

    assert presente.status_code == 200, presente.text
    assert presente.json()["cust_id"] == CUST_PRESENTE
    assert presente.json()["cust_name"] == "Cliente Presente"
    assert borrado.status_code == 404, borrado.text
    assert borrado.json()["error"]["message"] == f"Pedido {SOH_BORRADO} no encontrado en sucursal {BRA}"


def _payload(soh_id: int, **extra) -> dict:
    return {
        "fecha_envio": str(FECHA),
        "soh_id": soh_id,
        "bra_id": BRA,
        "receiver_name": "Destinatario Inventado",
        "street_name": "Calle Inventada",
        "street_number": "123",
        "zip_code": "1000",
        "city_name": "Ciudad Inventada",
        "status": "ready_to_ship",
        **extra,
    }


def _manual_cust_id(db, shipping_id: str):
    db.expire_all()
    return db.query(EtiquetaEnvio.manual_cust_id).filter(EtiquetaEnvio.shipping_id == shipping_id).scalar()


def test_crear_desde_pedido_answers_404_for_a_flagged_order(client, admin_auth_headers, db, pedidos, con_permisos):
    borrado = client.post("/api/etiquetas-envio/desde-pedido", json=_payload(SOH_BORRADO), headers=admin_auth_headers)
    presente = client.post("/api/etiquetas-envio/desde-pedido", json=_payload(SOH_PRESENTE), headers=admin_auth_headers)

    assert borrado.status_code == 404, borrado.text
    assert borrado.json()["error"]["message"] == f"Pedido {SOH_BORRADO} no encontrado en sucursal {BRA}"
    assert presente.status_code == 200, presente.text
    assert _manual_cust_id(db, presente.json()["shipping_id"]) == CUST_PRESENTE


def test_crear_envio_manual_answers_404_for_a_flagged_order(
    client, admin_auth_headers, db, pedidos, operador, con_permisos
):
    operador_id = operador.id  # the endpoint commits and closes the session
    borrado = client.post(
        "/api/etiquetas-envio/manual-envio",
        json=_payload(SOH_BORRADO, operador_id=operador_id),
        headers=admin_auth_headers,
    )
    presente = client.post(
        "/api/etiquetas-envio/manual-envio",
        json=_payload(SOH_PRESENTE, operador_id=operador_id),
        headers=admin_auth_headers,
    )

    assert borrado.status_code == 404, borrado.text
    assert borrado.json()["error"]["message"] == f"Pedido {SOH_BORRADO} no encontrado en sucursal {BRA}"
    assert presente.status_code == 200, presente.text
    assert _manual_cust_id(db, presente.json()["shipping_id"]) == CUST_PRESENTE


def test_editar_envio_manual_answers_404_for_a_flagged_order(
    client, admin_auth_headers, db, etiquetas_envio, operador, con_permisos
):
    operador_id = operador.id  # the endpoint commits and closes the session
    borrado = client.put(
        f"/api/etiquetas-envio/manual-envio/{MAN_BORRADO}",
        json=_payload(SOH_BORRADO, operador_id=operador_id),
        headers=admin_auth_headers,
    )
    presente = client.put(
        f"/api/etiquetas-envio/manual-envio/{MAN_PRESENTE}",
        json=_payload(SOH_PRESENTE, operador_id=operador_id),
        headers=admin_auth_headers,
    )

    assert borrado.status_code == 404, borrado.text
    assert borrado.json()["error"]["message"] == f"Pedido {SOH_BORRADO} no encontrado en sucursal {BRA}"
    assert presente.status_code == 200, presente.text
    assert _manual_cust_id(db, MAN_PRESENTE) == CUST_PRESENTE


# ── manual label ZPL: order lines ──────────────────────────────────────────


def test_manual_label_skips_lines_of_a_flagged_order(client, admin_auth_headers, db, etiquetas_envio, con_permisos):
    for sod_id, soh_id, qty in ((1, SOH_PRESENTE, 3), (2, SOH_PRESENTE, 4), (3, SOH_BORRADO, 9)):
        db.add(
            SaleOrderDetail(
                comp_id=COMP,
                bra_id=BRA,
                soh_id=soh_id,
                sod_id=sod_id,
                item_id=11,
                sod_qty=qty,
                sod_price=Decimal("10"),
                sod_priority=sod_id,
            )
        )
    db.flush()

    presente = client.get(f"/api/etiquetas-envio/{MAN_PRESENTE}/etiqueta-manual", headers=admin_auth_headers)
    borrado = client.get(f"/api/etiquetas-envio/{MAN_BORRADO}/etiqueta-manual", headers=admin_auth_headers)

    assert presente.status_code == 200, presente.text
    assert '^FD"7"^FS' in presente.text
    assert borrado.status_code == 200, borrado.text
    assert '^FD"0"^FS' in borrado.text
    assert '^FD"9"^FS' not in borrado.text
