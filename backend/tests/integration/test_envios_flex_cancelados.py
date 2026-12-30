"""Envíos Flex: what a cancelled Flex shipment costs, and the tick "fueron hasta la casa del cliente"
(flex-cancelled-shipping-tick S2-S6). The column, the card and the Excel must give the same money. Invented data."""

from __future__ import annotations

import io
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.mcp.lectura import LECTURA
from app.mcp.tools import drop_costs
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentOps
from app.models.operador import Operador
from app.models.operador_actividad import OperadorActividad

BASE = "/api/etiquetas-envio"
DIA = date(2026, 12, 1)
RANGO = {"fecha_desde": DIA.isoformat(), "fecha_hasta": DIA.isoformat()}
VISITA = "2026-12-01T15:20:00.000-03:00"
VISITADO, SIN_VISITA, ENTREGADO, VIVO, MANUAL = "950001", "950002", "950003", "950004", "MAN_950005"
COSTO = 1500.0


@pytest.fixture
def permisos(monkeypatch) -> set:
    codigos = {"envios_flex.ver", "envios_flex.config", "envios_flex.exportar"}
    servicio = "app.services.permisos_service.PermisosService"
    monkeypatch.setattr(f"{servicio}.tiene_permiso", lambda self, user, codigo: codigo in codigos)
    monkeypatch.setattr(f"{servicio}.obtener_permisos_usuario", lambda self, user: codigos)
    return codigos


def _venta(db, shipping_id: str, *, orden: str, envio: str, visita: str | None) -> None:
    order_id = int(shipping_id) + 1_000_000
    db.add(
        MlOrdersOps(
            order_id=order_id,
            status=orden,
            seller_id=999,
            shipping_id=int(shipping_id),
            ml_last_updated=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
    )
    db.add(
        MlShipmentOps(
            shipment_id=int(shipping_id),
            logistic_type="self_service",
            status=envio,
            raw_shipment={"status_history": {"date_first_visit": visita}},
        )
    )
    devuelto = Decimal("1000") if orden == "cancelled" else Decimal("0")
    db.add(
        MlPaymentOps(
            payment_id=order_id,
            order_id=order_id,
            status="refunded" if devuelto else "approved",
            transaction_amount=Decimal("1000"),
            transaction_amount_refunded=devuelto,
        )
    )


@pytest.fixture
def envios(db, permisos) -> int:
    """Five labels of the day at $1,500 each. Returns the operator's id."""
    _venta(db, VISITADO, orden="cancelled", envio="cancelled", visita=VISITA)
    _venta(db, SIN_VISITA, orden="cancelled", envio="cancelled", visita=None)
    _venta(db, ENTREGADO, orden="cancelled", envio="delivered", visita=VISITA)
    _venta(db, VIVO, orden="paid", envio="shipped", visita=None)
    for sid in (VISITADO, SIN_VISITA, ENTREGADO, VIVO, MANUAL):
        db.add(
            EtiquetaEnvio(
                shipping_id=sid,
                fecha_envio=DIA,
                costo_override=Decimal("1500"),
                es_manual=sid == MANUAL,
            )
        )
    operador = Operador(pin="1234", nombre="Operador Test", activo=True)
    db.add(operador)
    db.flush()
    return operador.id


def _lista(client, headers, **extra) -> dict:
    r = client.get(BASE, params={**RANGO, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    filas = r.json() if isinstance(r.json(), list) else r.json()["items"]
    return {fila["shipping_id"]: fila for fila in filas}


def _excel(client, headers) -> dict:
    r = client.get(f"{BASE}/export", params={**RANGO, "columnas": "shipping_id,costo_envio"}, headers=headers)
    assert r.status_code == 200, r.text
    filas = load_workbook(io.BytesIO(r.content)).active.iter_rows(min_row=2, values_only=True)
    return {str(sid): costo for sid, costo in filas}


def _tarjeta(client, headers) -> float:
    r = client.get(f"{BASE}/estadisticas", params=RANGO, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["costo_total"]


def _tildar(client, headers, sid: str, valor: bool, operador_id: int):
    return client.put(
        f"{BASE}/{sid}/visita-cobrada", json={"visita_cobrada": valor, "operador_id": operador_id}, headers=headers
    )


def _costos(client, headers) -> dict:
    """The cost per shipment, checked equal in the plain list, the paged one, the Excel and the card."""
    costos = {sid: fila["costo_envio"] for sid, fila in _lista(client, headers).items()}
    assert {sid: fila["costo_envio"] for sid, fila in _lista(client, headers, page=1).items()} == costos
    assert _excel(client, headers) == costos
    assert _tarjeta(client, headers) == sum(costos.values())
    return costos


def test_only_the_cancelled_one_nobody_visited_costs_nothing(client, auth_headers, envios) -> None:
    assert _costos(client, auth_headers) == {
        VISITADO: COSTO,
        SIN_VISITA: 0,
        ENTREGADO: COSTO,
        VIVO: COSTO,
        MANUAL: COSTO,
    }


def test_the_list_says_which_can_be_ticked_and_who_decided(client, auth_headers, envios) -> None:
    filas = _lista(client, auth_headers)
    campos = ("flex_cancelado", "visita_cobrada", "visita_ml_at", "visita_cobrada_at", "costo_si_se_cobra")
    assert [filas[VISITADO][c] for c in campos] == [True, True, VISITA, None, COSTO]
    assert [filas[SIN_VISITA][c] for c in campos] == [True, False, None, None, COSTO]
    for sid in (ENTREGADO, VIVO, MANUAL):
        assert [filas[sid][c] for c in campos] == [False, None, None, None, None]


def test_tick_change_and_back_to_what_ml_says(client, auth_headers, envios, db) -> None:
    def guardado(sid):
        db.expire_all()
        e = db.query(EtiquetaEnvio).filter_by(shipping_id=sid).one()
        return e.visita_cobrada, e.visita_cobrada_at is not None, e.visita_cobrada_usuario_id is not None

    r = _tildar(client, auth_headers, SIN_VISITA, True, envios)
    assert r.status_code == 200, r.text
    assert r.json()["visita_cobrada"] is True
    dicho = {c: r.json()[c] for c in ("visita_cobrada_at", "visita_cobrada_usuario_nombre")}
    assert guardado(SIN_VISITA) == (True, True, True)
    assert _costos(client, auth_headers)[SIN_VISITA] == COSTO
    fila = _lista(client, auth_headers)[SIN_VISITA]
    assert fila["visita_cobrada_at"] and fila["visita_cobrada_usuario_nombre"]
    assert {c: fila[c] for c in dicho} == dicho

    # Back to ML's own answer: nobody decided, so a later visit counts by itself.
    assert _tildar(client, auth_headers, SIN_VISITA, False, envios).json()["visita_cobrada"] is False
    assert guardado(SIN_VISITA) == (None, False, False)

    _tildar(client, auth_headers, VISITADO, False, envios)
    assert guardado(VISITADO) == (False, True, True)
    assert _costos(client, auth_headers)[VISITADO] == 0

    historial = [
        (a.accion, a.detalle)
        for a in db.query(OperadorActividad).filter_by(accion="visita_cobrada").order_by(OperadorActividad.id)
    ]
    assert historial == [
        ("visita_cobrada", {"shipping_id": SIN_VISITA, "anterior": False, "nuevo": True}),
        ("visita_cobrada", {"shipping_id": SIN_VISITA, "anterior": True, "nuevo": False}),
        ("visita_cobrada", {"shipping_id": VISITADO, "anterior": True, "nuevo": False}),
    ]


def test_the_same_answer_twice_leaves_one_record(client, auth_headers, envios, db) -> None:
    for _ in range(2):
        assert _tildar(client, auth_headers, SIN_VISITA, True, envios).status_code == 200
    assert db.query(OperadorActividad).filter_by(accion="visita_cobrada").count() == 1


@pytest.mark.parametrize("sid", [ENTREGADO, VIVO, MANUAL])
def test_a_shipment_out_of_the_rule_cannot_be_ticked(client, auth_headers, envios, db, sid) -> None:
    assert _tildar(client, auth_headers, sid, True, envios).status_code == 409
    assert db.query(EtiquetaEnvio).filter(EtiquetaEnvio.visita_cobrada.isnot(None)).count() == 0


def test_who_can_tick(client, auth_headers, envios, permisos, db) -> None:
    assert _tildar(client, auth_headers, "959999", True, envios).status_code == 404
    assert _tildar(client, auth_headers, SIN_VISITA, True, envios + 999).status_code == 404
    permisos.discard("envios_flex.config")
    assert _tildar(client, auth_headers, SIN_VISITA, True, envios).status_code == 403
    assert db.query(OperadorActividad).count() == 0


def test_the_mcp_tool_hides_the_same_money_and_people() -> None:
    assert drop_costs([{"costo_envio": 0, "costo_si_se_cobra": 1500, "flex_cancelado": True}]) == [
        {"flex_cancelado": True}
    ]
    entrada = LECTURA["logistica_etiquetas_envio"]
    assert entrada.permiso_costos == "envios_flex.config"
    assert "visita_cobrada_usuario_nombre" in entrada.drop_keys
