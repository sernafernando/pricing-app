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
from app.models.proveedor import OrigenProveedor, Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.usuario import Usuario
from app.schemas.oc_ingreso import SyncOcTripleResult
from app.scripts import sync_purchase_orders_all
from app.services import oc_mirror_sync_service
from app.services.oc_ingresos_service import get_orden_compra_detalle
from app.services.oc_pendiente import oc_pendiente_por_item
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
        estado="controlado",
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


def _row(db, pod_id: int) -> PurchaseOrderDetail | None:
    return db.query(PurchaseOrderDetail).filter_by(**_PK, pod_id=pod_id).one_or_none()


def _cambios(result: dict[str, Any], accion: str) -> list[dict[str, Any]]:
    return [c for c in result["cambios"] if c["accion"] == accion]


@pytest.mark.parametrize("estado", ["controlado", "con_faltantes", "recibido", "pagado"])
def test_s1_refresh_works_in_every_state_and_leaves_state_and_control_alone(db, pedido, active_user, estado) -> None:
    pedido.estado = estado
    db.add(_line(1, item_id=100, qty="5"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="5")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5, price=12)])

    assert result["oc_poh_id"] == 500
    db.refresh(pedido)
    assert pedido.estado == estado
    ingresos = db.query(PedidoCompraIngreso).filter_by(pedido_id=pedido.id).all()
    assert [(i.pod_id, i.cantidad_recibida) for i in ingresos] == [(1, Decimal("5"))]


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


def test_s3_a_line_deleted_in_gbp_with_receipts_keeps_exactly_what_was_received(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="5"))
    db.add(_line(2, item_id=200, qty="10", confirmed="1"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=2, cantidad="2")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5)])

    kept = _row(db, 2)
    assert kept is not None
    assert kept.pod_qty == Decimal("3")  # 1 confirmed in GBP + 2 received in Pricing
    assert kept.pod_isprocessed is True
    ingresos = db.query(PedidoCompraIngreso).filter_by(pedido_id=pedido.id, pod_id=2).all()
    assert [i.cantidad_recibida for i in ingresos] == [Decimal("2")]
    assert _cambios(result, "ajustada_a_recibido") == [
        {
            "accion": "ajustada_a_recibido",
            "pod_id": 2,
            "item_id": 200,
            "antes": {"pod_qty": "10"},
            "despues": {"pod_qty": "3"},
        }
    ]
    assert result["deleted_pod_ids"] == []
    saldos = {linea.pod_id: linea.saldo_pendiente for linea in computar_saldos(db, pedido).lineas}
    assert saldos[2] == Decimal("0")


def test_s3_a_line_with_only_a_partial_receipt_saved_in_deposito_is_never_deleted(db, pedido, active_user) -> None:
    pedido.estado = "recibido"
    db.add(_line(1, item_id=100, qty="5"))
    db.add(_line(2, item_id=200, qty="6"))
    db.flush()
    _arribo(db, pedido, active_user, pod_id=2, cantidad="2")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=5)])

    kept = _row(db, 2)
    assert kept is not None
    assert kept.pod_qty == Decimal("2")
    assert result["deleted_pod_ids"] == []
    assert [c["accion"] for c in result["cambios"]] == ["ajustada_a_recibido"]
    arribos = db.query(PedidoCompraArriboProgreso).filter_by(pedido_id=pedido.id, pod_id=2).all()
    assert [a.cantidad for a in arribos] == [Decimal("2")]


def test_s4_the_floor_counts_partial_receipts_without_adding_them_to_the_control(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _arribo(db, pedido, active_user, pod_id=1, cantidad="3")  # saved in Depósito first
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="2")  # the control counted the same goods later

    _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=1)])

    assert _row(db, 1).pod_qty == Decimal("3")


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


def test_s4_a_quantity_lowered_below_received_stops_at_received(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10", confirmed="1"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")

    result = _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=2, confirmed=1)])

    assert _row(db, 1).pod_qty == Decimal("4")
    assert _cambios(result, "cantidad_bajada") == [
        {
            "accion": "cantidad_bajada",
            "pod_id": 1,
            "item_id": 100,
            "antes": {"pod_qty": "10"},
            "despues": {"pod_qty": "4"},
        }
    ]
    saldos = {linea.pod_id: linea.saldo_pendiente for linea in computar_saldos(db, pedido).lineas}
    assert saldos[1] == Decimal("0")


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


def test_s9_deleted_products_no_longer_show_as_pending_anywhere(db, pedido, active_user) -> None:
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


def test_a_cron_cycle_after_a_gbp_decrease_keeps_the_floor_and_the_balance_never_goes_negative(
    db, pedido, active_user
) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")
    _sync(db, pedido, active_user, [_gbp(1, item_id=100, qty=2)])
    assert _row(db, 1).pod_qty == Decimal("3")

    _FakeAsyncClient.rows = [_gbp(1, item_id=100, qty=2)]
    with patch.object(sync_purchase_orders_all.httpx, "AsyncClient", _FakeAsyncClient):
        asyncio.run(sync_purchase_orders_all.sync_purchase_order_detail(db, days=7))
    db.expire_all()

    assert _row(db, 1).pod_qty == Decimal("3")
    saldos = {linea.pod_id: linea.saldo_pendiente for linea in computar_saldos(db, pedido).lineas}
    assert saldos[1] == Decimal("0")


def test_the_cron_still_writes_gbp_quantities_above_the_floor(db, pedido, active_user) -> None:
    db.add(_line(1, item_id=100, qty="10"))
    db.flush()
    _ingreso(db, pedido, active_user, pod_id=1, cantidad="3")

    _FakeAsyncClient.rows = [_gbp(1, item_id=100, qty=8)]
    with patch.object(sync_purchase_orders_all.httpx, "AsyncClient", _FakeAsyncClient):
        asyncio.run(sync_purchase_orders_all.sync_purchase_order_detail(db, days=7))
    db.expire_all()

    assert _row(db, 1).pod_qty == Decimal("8")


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
