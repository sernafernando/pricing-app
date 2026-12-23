"""Actualizar OC re-pulls an OC from GBP in every state without losing receipts.

Owner (Compras, 14/12): "modificaron una OC que figura pendientes productos que borraron de la oc y nunca van a
entrar, el actualizar tiene que borrar esos que se borraron o bajaron la cantidad." A line deleted in GBP goes away
unless it has receipts; then it keeps only what was received. A quantity never drops below what was received, and
the nightly/4-minute cron keeps that same floor.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

from app.models.compra_evento import CompraEvento
from app.models.empresa import Empresa
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.pedido_compra_sobrante import PedidoCompraSobrante
from app.models.proveedor import OrigenProveedor, Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.schemas.oc_ingreso import SyncOcTripleResult
from app.scripts import sync_purchase_orders_all
from app.services import oc_mirror_sync_service
from app.services.oc_ingresos_service import get_orden_compra_detalle
from app.services.oc_pendiente import oc_pendiente_por_item
from app.services.oc_recibido import PERMISO_ACTUALIZAR_OC_CONTROLADA
from app.services.recepcion_service import computar_saldos

_PK = {"comp_id": 1, "bra_id": 45, "poh_id": 500}
_HEADER = {**_PK, "supp_id": 99, "poh_total": 1500, "poh_cd": "2026-03-10T12:00:00"}


@pytest.fixture
def pedido(db, active_user: Usuario) -> PedidoCompra:
    db.add(Empresa(id=1, nombre="Empresa OC", activo=True, orden=0))
    db.add(Proveedor(id=1, nombre="Acme OC", activo=True, origen=OrigenProveedor.ERP.value, supp_id=99))
    db.flush()
    ped = PedidoCompra(
        numero="P-01-2026-00777",
        empresa_id=1,
        proveedor_id=1,
        moneda="ARS",
        monto=Decimal("100.00"),
        estado="recibido",
        creado_por_id=active_user.id,
        oc_comp_id=1,
        oc_bra_id=45,
        oc_poh_id=500,
    )
    db.add(ped)
    db.flush()
    db.add(PedidoCompraOc(pedido_id=ped.id, oc_comp_id=1, oc_bra_id=45, oc_poh_id=500))
    db.flush()
    return ped


def _line(pod_id: int, *, item_id: int, qty: str, confirmed: str = "0", price: str = "10") -> PurchaseOrderDetail:
    return PurchaseOrderDetail(
        **_PK,
        pod_id=pod_id,
        item_id=item_id,
        pod_qty=Decimal(qty),
        pod_confirmedqty=Decimal(confirmed),
        pod_price=Decimal(price),
        pod_isprocessed=False,
    )


def _gbp(pod_id: int, *, item_id: int, qty: int, confirmed: int = 0, price: int = 10) -> dict[str, Any]:
    return {
        **_PK,
        "pod_id": pod_id,
        "item_id": item_id,
        "pod_qty": qty,
        "pod_confirmedQTY": confirmed,
        "pod_price": price,
        "pod_isProcessed": False,
    }


def _ingreso(db, pedido: PedidoCompra, user: Usuario, *, pod_id: int, cantidad: str) -> None:
    db.add(
        PedidoCompraIngreso(
            pedido_id=pedido.id,
            oc_comp_id=1,
            oc_bra_id=45,
            oc_poh_id=500,
            pod_id=pod_id,
            cantidad_recibida=Decimal(cantidad),
            usuario_id=user.id,
        )
    )
    db.flush()


def _arribo(db, pedido: PedidoCompra, user: Usuario, *, pod_id: int, cantidad: str) -> None:
    """A partial receipt saved in Depósito ("Guardar esta recepción")."""
    db.add(
        PedidoCompraArriboProgreso(
            pedido_id=pedido.id,
            oc_comp_id=1,
            oc_bra_id=45,
            oc_poh_id=500,
            pod_id=pod_id,
            cantidad=Decimal(cantidad),
            usuario_id=user.id,
        )
    )
    db.flush()


def _sync(db, pedido: PedidoCompra, user: Usuario, details: list[dict[str, Any]]) -> dict[str, Any]:
    def _fake_fetch(params: dict[str, Any]) -> list[dict[str, Any]]:
        if params.get("strScriptLabel") == "scriptPurchaseOrderHeader":
            return [_HEADER]
        return details

    with patch.object(oc_mirror_sync_service, "_fetch_gbp", side_effect=_fake_fetch):
        synced = oc_mirror_sync_service.sync_ocs_for_pedido(db, pedido_id=pedido.id, usuario=user)
    db.flush()
    return synced[0]


def _puede_actualizar_controladas(grant_permiso, rol_ventas) -> None:
    grant_permiso(rol_ventas, PERMISO_ACTUALIZAR_OC_CONTROLADA)


def _sobrante(db, pod_id: int) -> Decimal | None:
    fila = db.query(PedidoCompraSobrante).filter_by(oc_comp_id=1, oc_bra_id=45, oc_poh_id=500, pod_id=pod_id).first()
    return fila.cantidad if fila else None


def _saldo(db, pedido: PedidoCompra, pod_id: int) -> Decimal:
    return {linea.pod_id: linea.saldo_pendiente for linea in computar_saldos(db, pedido).lineas}[pod_id]


def _row(db, pod_id: int) -> PurchaseOrderDetail | None:
    return db.query(PurchaseOrderDetail).filter_by(**_PK, pod_id=pod_id).one_or_none()


def _cambios(result: dict[str, Any], accion: str) -> list[dict[str, Any]]:
    return [c for c in result["cambios"] if c["accion"] == accion]


@pytest.mark.parametrize("estado", ["controlado", "con_faltantes"])
def test_s10_without_the_permission_a_controlled_pedido_stays_blocked(db, pedido, active_user, estado) -> None:
    pedido.estado = estado
    db.add(_line(1, item_id=100, qty="5"))
    db.flush()

    with pytest.raises(HTTPException) as exc:
        _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=9)])

    assert exc.value.status_code == 403
    assert _row(db, 1).pod_qty == Decimal("5")
    assert db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").count() == 0


@pytest.mark.parametrize("estado", ["controlado", "con_faltantes"])
def test_s10_with_the_permission_a_controlled_pedido_is_refreshed(
    db, pedido, active_user, grant_permiso, rol_ventas, estado
) -> None:
    _puede_actualizar_controladas(grant_permiso, rol_ventas)
    pedido.estado = estado
    db.add(_line(1, item_id=100, qty="5"))
    db.flush()

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5, price=12)])

    assert [c["accion"] for c in result["cambios"]] == ["actualizada"]
    assert _row(db, 1).pod_price == Decimal("12")


@pytest.mark.parametrize("estado", ["recibido", "pagado", "en_cuenta_corriente"])
def test_s10_a_pedido_not_controlled_refreshes_without_the_permission(db, pedido, active_user, estado) -> None:
    pedido.estado = estado
    db.add(_line(1, item_id=100, qty="5"))
    db.flush()

    _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5, price=12)])

    db.refresh(pedido)
    assert pedido.estado == estado
    assert _row(db, 1).pod_price == Decimal("12")


def test_s11_a_line_that_did_not_change_is_not_written(db, pedido, active_user) -> None:
    from sqlalchemy import event

    db.add(_line(1, item_id=100, qty="5", price="10.123457"))
    db.add(_line(2, item_id=200, qty="3"))
    db.flush()
    escrituras: list[str] = []

    def _anotar(conn, cursor, statement, parameters, context, executemany) -> None:  # noqa: ANN001
        if statement.lstrip().upper().startswith(("UPDATE TB_PURCHASE_ORDER_DETAIL", "DELETE FROM TB_PURCHASE")):
            escrituras.append(f"{statement} {parameters}")

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _anotar)
    try:
        linea_1 = {**_gbp(1, item_id=100, qty=5), "pod_price": "10.1234565"}
        result = _sync(db, pedido, active_user, [linea_1, _gbp(2, item_id=200, qty=4)])
    finally:
        event.remove(engine, "before_cursor_execute", _anotar)

    assert [c["pod_id"] for c in result["cambios"]] == [2]
    assert len(escrituras) == 1 and "pod_qty" in escrituras[0]
    assert _row(db, 1).pod_price == Decimal("10.123457")


def test_s12_an_increase_becomes_pending_and_the_control_is_never_lowered(
    db, pedido, active_user, grant_permiso, rol_ventas
) -> None:
    _puede_actualizar_controladas(grant_permiso, rol_ventas)
    pedido.estado = "controlado"
    db.add(_line(1, item_id=100, qty="5"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="5")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=8)])

    assert _row(db, 1).pod_qty == Decimal("8")
    assert _saldo(db, pedido, 1) == Decimal("3")
    ingresos = db.query(PedidoCompraIngreso).filter_by(pedido_id=pedido.id).all()
    assert [(i.pod_id, i.cantidad_recibida) for i in ingresos] == [(1, Decimal("5"))]
    db.refresh(pedido)
    assert pedido.estado == "con_faltantes"  # receptive again: Depósito receives the 3 extra units normally
    assert _cambios(result, "cantidad_subida") == [
        {
            "accion": "cantidad_subida",
            "pod_id": 1,
            "item_id": 100,
            "antes": {"pod_qty": "5"},
            "despues": {"pod_qty": "8"},
        }
    ]
    assert _sobrante(db, 1) is None


def test_s13_a_decrease_still_at_or_above_received_only_lowers_pending(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="6")

    _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=6)])

    assert _row(db, 1).pod_qty == Decimal("6")
    assert _saldo(db, pedido, 1) == Decimal("0")
    assert _sobrante(db, 1) is None


def test_s13_a_decrease_below_received_takes_gbp_and_marks_the_excess_as_sobrante(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10", confirmed="1"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=2, confirmed=1)])

    assert _row(db, 1).pod_qty == Decimal("2")
    assert _sobrante(db, 1) == Decimal("2")  # received 1 + 3, OC now 2
    assert _saldo(db, pedido, 1) == Decimal("0")
    assert [i.cantidad_recibida for i in db.query(PedidoCompraIngreso).filter_by(pod_id=1)] == [Decimal("3")]
    assert _cambios(result, "cantidad_bajada") == [
        {
            "accion": "cantidad_bajada",
            "pod_id": 1,
            "item_id": 100,
            "antes": {"pod_qty": "10"},
            "despues": {"pod_qty": "2"},
        }
    ]
    assert _cambios(result, "sobrante") == [
        {"accion": "sobrante", "pod_id": 1, "item_id": 100, "antes": {"sobrante": "0"}, "despues": {"sobrante": "2"}}
    ]
    evento = db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").one()
    assert {c["accion"] for c in evento.payload["cambios"]} == {"cantidad_bajada", "sobrante"}


def test_s13_partial_receipts_saved_in_deposito_count_once_for_the_sobrante(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _arribo(db, pedido, active_user, pod_id=1, cantidad="3")  # saved in Depósito first
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="2")  # the control counted part of the same goods later

    _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=1)])

    assert _row(db, 1).pod_qty == Decimal("1")
    assert _sobrante(db, 1) == Decimal("2")
    assert _saldo(db, pedido, 1) == Decimal("1")  # the arrived unit not yet controlled still gets controlled


def test_s13_a_line_deleted_in_gbp_with_receipts_goes_to_0_and_everything_received_is_sobrante(
    db, pedido, active_user
) -> None:
    db.add(_line(1, item_id=100, qty="5"))
    db.add(_line(2, item_id=200, qty="10", confirmed="1"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=2, cantidad="2")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5)])

    kept = _row(db, 2)
    assert kept.pod_qty == Decimal("0")
    assert kept.pod_isprocessed is True
    assert _sobrante(db, 2) == Decimal("3")
    assert _saldo(db, pedido, 2) == Decimal("0")
    assert [i.cantidad_recibida for i in db.query(PedidoCompraIngreso).filter_by(pod_id=2)] == [Decimal("2")]
    assert result["deleted_pod_ids"] == []
    assert [c["accion"] for c in result["cambios"]] == ["quitada_con_recepcion", "sobrante"]


def test_s13_a_line_with_only_partial_receipts_deleted_in_gbp_keeps_them_as_sobrante(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="5"))
    db.add(_line(2, item_id=200, qty="6"))
    db.flush()
    _arribo(db, pedido, active_user, pod_id=2, cantidad="2")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5)])

    assert _row(db, 2).pod_qty == Decimal("0")
    assert _sobrante(db, 2) == Decimal("2")
    assert result["deleted_pod_ids"] == []
    assert [a.cantidad for a in db.query(PedidoCompraArriboProgreso).filter_by(pod_id=2)] == [Decimal("2")]


def test_s13_raising_a_line_back_above_received_clears_its_sobrante(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="4")
    _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=1)])
    assert _sobrante(db, 1) == Decimal("3")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=6)])

    assert _sobrante(db, 1) is None
    assert _saldo(db, pedido, 1) == Decimal("2")
    assert _cambios(result, "sobrante")[0]["despues"] == {"sobrante": "0"}


def test_s2_a_line_deleted_in_gbp_without_receipts_is_removed(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="5"))
    db.add(_line(2, item_id=200, qty="3"))
    db.flush()

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5)])

    assert _row(db, 2) is None
    assert _row(db, 1) is not None
    assert _cambios(result, "quitada") == [
        {"accion": "quitada", "pod_id": 2, "item_id": 200, "antes": {"pod_qty": "3"}, "despues": {}}
    ]


def test_f_a_gbp_failure_partway_leaves_the_oc_unchanged(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10", price="10"))
    db.add(_line(2, item_id=200, qty="3"))
    db.flush()

    def _fails_on_detail(params: dict[str, Any]) -> list[dict[str, Any]]:
        if params.get("strScriptLabel") == "scriptPurchaseOrderHeader":
            return [_HEADER]
        raise HTTPException(status_code=502, detail="No se pudo sincronizar la OC desde el ERP (gbp-parser).")

    with patch.object(oc_mirror_sync_service, "_fetch_gbp", side_effect=_fails_on_detail):
        with pytest.raises(HTTPException) as exc:
            oc_mirror_sync_service.sync_ocs_for_pedido(db, pedido_id=pedido.id, usuario=active_user)
    db.flush()

    assert exc.value.status_code == 502
    lines = {int(r.pod_id): (r.pod_qty, r.pod_price) for r in db.query(PurchaseOrderDetail).filter_by(**_PK).all()}
    assert lines == {1: (Decimal("10"), Decimal("10")), 2: (Decimal("3"), Decimal("10"))}
    assert db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").count() == 0


def test_s4_a_lowered_quantity_is_taken(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="2")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=6)])

    assert _row(db, 1).pod_qty == Decimal("6")
    assert _cambios(result, "cantidad_bajada") == [
        {
            "accion": "cantidad_bajada",
            "pod_id": 1,
            "item_id": 100,
            "antes": {"pod_qty": "10"},
            "despues": {"pod_qty": "6"},
        }
    ]
    saldos = {linea.pod_id: linea.saldo_pendiente for linea in computar_saldos(db, pedido).lineas}
    assert saldos[1] == Decimal("4")


def test_s5_a_line_added_in_gbp_is_added(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="5"))
    db.flush()

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5), _gbp(3, item_id=300, qty=7)])

    assert _row(db, 3).pod_qty == Decimal("7")
    assert _cambios(result, "agregada") == [
        {"accion": "agregada", "pod_id": 3, "item_id": 300, "antes": {}, "despues": {"pod_qty": "7"}}
    ]


def test_s6_other_fetched_fields_are_updated(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="5", price="10"))
    db.flush()

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5, price=12)])

    assert _row(db, 1).pod_price == Decimal("12")
    assert _cambios(result, "actualizada") == [
        {
            "accion": "actualizada",
            "pod_id": 1,
            "item_id": 100,
            "antes": {"pod_price": "10"},
            "despues": {"pod_price": "12"},
        }
    ]


def test_s7_the_result_carries_the_summary_through_the_response_model(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.add(_line(2, item_id=200, qty="3"))
    db.flush()

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=6), _gbp(3, item_id=300, qty=1)])

    validated = SyncOcTripleResult.model_validate(result)
    assert sorted(c.accion for c in validated.cambios) == ["agregada", "cantidad_bajada", "quitada"]


def test_s8_every_change_is_audited_with_who_line_before_and_after(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.add(_line(2, item_id=200, qty="3"))
    db.flush()

    _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=6)])

    eventos = (
        db.query(CompraEvento)
        .filter_by(entidad_tipo=CompraEvento.ENTIDAD_TIPO_PEDIDO, entidad_id=pedido.id, tipo="oc_actualizada_desde_gbp")
        .all()
    )
    assert len(eventos) == 1
    assert eventos[0].usuario_id == active_user.id
    assert eventos[0].payload["oc"] == {"comp_id": 1, "bra_id": 45, "poh_id": 500}
    assert sorted((c["accion"], c["pod_id"], c["antes"]["pod_qty"]) for c in eventos[0].payload["cambios"]) == [
        ("cantidad_bajada", 1, "10"),
        ("quitada", 2, "3"),
    ]


def test_s8_a_refresh_with_no_change_writes_no_event(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="5"))
    db.flush()

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5)])

    assert result["cambios"] == []
    assert db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").count() == 0


def test_s9_deleted_products_no_longer_show_as_pending_anywhere(
    db, pedido, active_user, grant_permiso, rol_ventas
) -> None:
    _puede_actualizar_controladas(grant_permiso, rol_ventas)
    pedido.estado = "con_faltantes"
    db.add(_line(1, item_id=100, qty="5"))
    db.add(_line(2, item_id=200, qty="4"))  # deleted in GBP, never arrived
    db.add(_line(3, item_id=300, qty="6"))  # deleted in GBP, 2 already received
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="5")
    _ingreso(db, pedido, active_user, pod_id=3, cantidad="2")

    _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5)])

    saldos = {linea.pod_id: linea.saldo_pendiente for linea in computar_saldos(db, pedido).lineas}
    assert 2 not in saldos
    assert saldos[3] == Decimal("0")
    detalle = {linea.pod_id: linea.saldo_pendiente for linea in get_orden_compra_detalle(db, pedido_id=pedido.id).lines}
    assert 2 not in detalle
    assert detalle[3] == Decimal("0")
    pendientes = oc_pendiente_por_item(db, [200, 300])
    assert pendientes == {}


class _FakeResponse:
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self._data = data

    def raise_for_status(self) -> None:
        return None

    def json(self) -> list[dict[str, Any]]:
        return self._data


class _FakeAsyncClient:
    rows: list[dict[str, Any]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def __aenter__(self) -> _FakeAsyncClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def get(self, url: str, params: dict[str, Any]) -> _FakeResponse:
        return _FakeResponse(self.rows)


@pytest.fixture
def sistema(db, rol_ventas) -> Usuario:
    user = Usuario(
        username="sistema",
        email="sistema@example.com",
        nombre="Sistema",
        password_hash="x",
        rol=RolUsuario.VENTAS,
        rol_id=rol_ventas.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


def _ciclo_cron(db, filas: list[dict[str, Any]]) -> None:
    _FakeAsyncClient.rows = filas
    with patch.object(sync_purchase_orders_all.httpx, "AsyncClient", _FakeAsyncClient):
        asyncio.run(sync_purchase_orders_all.sync_purchase_order_detail(db, days=7))
    db.expire_all()


def test_s14_a_cron_cycle_after_a_decrease_below_received_marks_the_sobrante_and_audits_it(
    db, pedido, active_user, sistema
) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")

    _ciclo_cron(db, [_gbp(1, item_id=100, qty=2)])

    assert _row(db, 1).pod_qty == Decimal("2")
    assert _sobrante(db, 1) == Decimal("1")
    assert _saldo(db, pedido, 1) == Decimal("0")
    evento = db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").one()
    assert (evento.entidad_id, evento.usuario_id) == (pedido.id, sistema.id)
    assert evento.payload["cambios"] == [
        {"accion": "sobrante", "pod_id": 1, "item_id": 100, "antes": {"sobrante": "0"}, "despues": {"sobrante": "1"}}
    ]


def test_s14_a_second_identical_cron_cycle_changes_nothing(db, pedido, active_user, sistema) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")
    _ciclo_cron(db, [_gbp(1, item_id=100, qty=2)])

    _ciclo_cron(db, [_gbp(1, item_id=100, qty=2)])

    assert _sobrante(db, 1) == Decimal("1")
    assert db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").count() == 1


def test_s14_a_refresh_after_the_cron_does_not_mark_the_sobrante_twice(db, pedido, active_user, sistema) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")
    _ciclo_cron(db, [_gbp(1, item_id=100, qty=2)])

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=2)])

    assert result["cambios"] == []
    assert _sobrante(db, 1) == Decimal("1")


def test_s14_a_cron_cycle_that_raises_a_quantity_reopens_a_controlled_pedido_and_audits_it(
    db, pedido, active_user, sistema
) -> None:
    pedido.estado = "controlado"
    db.add(_line(1, item_id=100, qty="5"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="5")

    _ciclo_cron(db, [_gbp(1, item_id=100, qty=8)])

    assert _row(db, 1).pod_qty == Decimal("8")
    db.refresh(pedido)
    assert pedido.estado == "con_faltantes"  # Depósito receives the 3 extra units normally
    assert _saldo(db, pedido, 1) == Decimal("3")
    evento = db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").one()
    assert evento.usuario_id == sistema.id
    assert evento.payload["estado"] == {"antes": "controlado", "despues": "con_faltantes"}
    assert [c["accion"] for c in evento.payload["cambios"]] == ["cantidad_subida"]


def test_s13_a_gbp_line_without_confirmed_keeps_the_stored_one_for_the_sobrante(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10", confirmed="2"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")
    linea = _gbp(1, item_id=100, qty=4)
    del linea["pod_confirmedQTY"]

    _sync(db, pedido, active_user, [linea])

    assert _sobrante(db, 1) == Decimal("1")  # 2 confirmed + 3 received over an OC of 4


def test_the_cron_still_writes_gbp_quantities_above_received(db, pedido, active_user, sistema) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")

    _ciclo_cron(db, [_gbp(1, item_id=100, qty=8)])

    assert _row(db, 1).pod_qty == Decimal("8")
    assert _sobrante(db, 1) is None
    assert db.query(CompraEvento).count() == 0


def test_every_oc_is_fetched_from_gbp_before_any_pedido_is_locked(db, pedido, active_user) -> None:
    """With several OCs, no pedido lock is held while GBP answers (a receipt in Depósito never waits on HTTP)."""
    db.add(PedidoCompraOc(pedido_id=pedido.id, oc_comp_id=1, oc_bra_id=45, oc_poh_id=501))
    db.flush()
    llamadas: list[str] = []
    header_501 = {**_HEADER, "poh_id": 501}

    def _fetch(params: dict[str, Any]) -> list[dict[str, Any]]:
        llamadas.append("gbp")
        if params.get("strScriptLabel") == "scriptPurchaseOrderHeader":
            return [_HEADER, header_501]
        return [_gbp(1, item_id=100, qty=5), {**_gbp(1, item_id=100, qty=5), "poh_id": 501}]

    real_lock = oc_mirror_sync_service.bloquear_pedidos_de_ocs

    def _lock(db_: Any, triples: Any) -> list[int]:
        llamadas.append(f"lock {sorted(triples)}")
        return real_lock(db_, triples)

    with patch.object(oc_mirror_sync_service, "_fetch_gbp", side_effect=_fetch):
        with patch.object(oc_mirror_sync_service, "bloquear_pedidos_de_ocs", side_effect=_lock):
            oc_mirror_sync_service.sync_ocs_for_pedido(db, pedido_id=pedido.id, usuario=active_user)

    # One lock for the pedidos of every OC, in id order (two crossed refreshes cannot deadlock), after all of GBP.
    assert llamadas == ["gbp", "gbp", "gbp", "gbp", "lock [(1, 45, 500), (1, 45, 501)]"]


def test_a_pedido_held_by_depósito_past_the_lock_timeout_answers_409_and_changes_nothing(
    db, pedido, active_user
) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()

    def _timeout(*args: Any, **kwargs: Any) -> list[int]:
        raise OperationalError("SELECT ... FOR UPDATE", {}, Exception("canceling statement due to lock timeout"))

    with patch.object(
        oc_mirror_sync_service,
        "_fetch_gbp",
        side_effect=lambda p: [_HEADER] if "Header" in p["strScriptLabel"] else [_gbp(1, item_id=100, qty=2)],
    ):
        with patch.object(oc_mirror_sync_service, "bloquear_pedidos_de_ocs", side_effect=_timeout):
            with pytest.raises(HTTPException) as exc:
                oc_mirror_sync_service.sync_ocs_for_pedido(db, pedido_id=pedido.id, usuario=active_user)

    assert exc.value.status_code == 409
    assert "Depósito" in exc.value.detail
    assert _row(db, 1).pod_qty == Decimal("10")


def test_a_gbp_price_with_more_decimals_than_stored_is_not_a_change_every_time(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="5", price="10"))
    db.flush()
    line = {**_gbp(1, item_id=100, qty=5), "pod_price": "12.3456789"}

    first = _sync(db, pedido, active_user, [line])
    db.expire_all()
    second = _sync(db, pedido, active_user, [line])

    assert [c["accion"] for c in first["cambios"]] == ["actualizada"]
    assert second["cambios"] == []
    assert db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").count() == 1
