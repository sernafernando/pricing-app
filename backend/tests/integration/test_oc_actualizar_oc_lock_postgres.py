"""Actualizar OC and the purchase-order cron vs receipts saved at the same time (verify #2708, item g).

Receipts go through the real ``recepcion_service.registrar_ingresos`` (only its faltantes alerts are stubbed: they
write banners/notifications outside what this pins).

Both writers lock the OC's pedidos (the row receipt entry locks, SELECT ... FOR UPDATE) BEFORE reading what was
received and hold it until they commit. A receipt committed while the refresh talks to GBP is read, so its line is
neither deleted nor lowered below it; a receipt that starts after the lock waits for the commit. Invented data.
"""

from __future__ import annotations

import asyncio
import threading
import time
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.compra_evento import CompraEvento
from app.models.configuracion import Configuracion
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.pedido_compra_sobrante import PedidoCompraSobrante
from app.models.producto import ProductoERP
from app.models.purchase_order_header import PurchaseOrderHeader
from app.models.tb_storage import TbStorage
from app.schemas.recepcion import IngresoLinea, RegistrarIngresosRequest
from app.scripts import sync_purchase_orders_all
from app.services import oc_mirror_sync_service, recepcion_service
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY)",
    "CREATE TABLE empresas (id INTEGER PRIMARY KEY)",
    "CREATE TABLE proveedores (id INTEGER PRIMARY KEY)",
    "CREATE TABLE ordenes_pago (id INTEGER PRIMARY KEY)",
    "INSERT INTO usuarios (id) VALUES (1)",
    "INSERT INTO empresas (id) VALUES (1)",
    "INSERT INTO proveedores (id) VALUES (1)",
    # A receipt takes the order's turn first, which looks for its sell in: none here.
    "CREATE TABLE tacticals (id INTEGER PRIMARY KEY)",
    "CREATE TABLE sell_in_bonos_marca (tactical_id INTEGER, pedido_id INTEGER)",
    "CREATE TABLE sell_in_compras (id INTEGER PRIMARY KEY, tactical_id INTEGER)",
    "CREATE TABLE sell_in_compra_pedidos (compra_id INTEGER, pedido_compra_id INTEGER)",
    "CREATE TABLE tactical_facturas_pendientes (tactical_id INTEGER, pedido_id INTEGER)",
]
TABLES = [
    PedidoCompra.__table__,
    PedidoCompraOc.__table__,
    PedidoCompraIngreso.__table__,
    PedidoCompraArriboProgreso.__table__,
    PurchaseOrderHeader.__table__,
    PurchaseOrderDetail.__table__,
    CompraEvento.__table__,
    PedidoCompraSobrante.__table__,
    TbStorage.__table__,
    ProductoERP.__table__,
    Configuracion.__table__,
]
PK = {"comp_id": 1, "bra_id": 45, "poh_id": 500}
HEADER = {**PK, "supp_id": 99, "poh_total": 1500, "poh_cd": "2026-03-10T12:00:00"}
USER = SimpleNamespace(id=1, es_superadmin=True)  # passes the controlled-pedido permission


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("oc_actualizar_lock", TABLES, STUBS) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _limpiar(pg: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for alerta in (
        "_asignar_responsable_en_faltantes",
        "_alertar_faltantes_si_corresponde",
        "_retractar_faltantes_si_ya_no_admite",
    ):
        monkeypatch.setattr(recepcion_service, alerta, lambda *args, **kwargs: None)
    yield
    with pg.begin() as conn:
        for tabla in (
            "compras_eventos",
            "pedido_compra_ingresos",
            "pedido_compra_arribo_progreso",
            "pedido_compra_ocs",
            "pedidos_compra",
            "tb_purchase_order_detail",
            "tb_purchase_order_header",
        ):
            conn.execute(text(f"DELETE FROM {tabla}"))


def _sembrar(engine: Engine, lines: dict[int, str]) -> int:
    with sessionmaker(bind=engine)() as db:
        pedido = PedidoCompra(
            numero="P-01-2026-00555",
            empresa_id=1,
            proveedor_id=1,
            moneda="ARS",
            monto=Decimal("100.00"),
            estado="recibido",
            creado_por_id=1,
            oc_comp_id=1,
            oc_bra_id=45,
            oc_poh_id=500,
        )
        db.add(pedido)
        db.flush()
        db.add(PedidoCompraOc(pedido_id=pedido.id, oc_comp_id=1, oc_bra_id=45, oc_poh_id=500))
        db.add(PurchaseOrderHeader(**PK, supp_id=99))
        for pod_id, qty in lines.items():
            db.add(
                PurchaseOrderDetail(
                    **PK,
                    pod_id=pod_id,
                    item_id=pod_id * 100,
                    pod_qty=Decimal(qty),
                    pod_confirmedqty=Decimal("0"),
                    pod_isprocessed=False,
                )
            )
        db.commit()
        return int(pedido.id)


def _gbp(pod_id: int, qty: int) -> dict[str, Any]:
    return {**PK, "pod_id": pod_id, "item_id": pod_id * 100, "pod_qty": qty, "pod_confirmedQTY": 0}


def _registrar_ingreso(db: Session, pedido_id: int, pod_id: int, cantidad: str) -> None:
    """Depósito registers a receipt (the real service; the caller commits)."""
    db.execute(text("SET LOCAL lock_timeout = '10s'"))
    pedido = db.get(PedidoCompra, pedido_id)
    recepcion_service.registrar_ingresos(
        db,
        pedido,
        USER,
        RegistrarIngresosRequest(
            lineas=[IngresoLinea(pod_id=pod_id, cantidad_recibida=Decimal(cantidad))], faltantes_texto="pendiente"
        ),
    )
    db.flush()


def _ingreso_en_hilo(engine: Engine, pedido_id: int, pod_id: int, cantidad: str) -> threading.Thread:
    def run() -> None:
        with sessionmaker(bind=engine)() as other:
            _registrar_ingreso(other, pedido_id, pod_id, cantidad)
            other.commit()

    hilo = threading.Thread(target=run)
    hilo.start()
    return hilo


def _qty(engine: Engine, pod_id: int) -> Decimal | None:
    with sessionmaker(bind=engine)() as db:
        row = db.query(PurchaseOrderDetail).filter_by(**PK, pod_id=pod_id).one_or_none()
        return None if row is None else row.pod_qty


def test_a_receipt_committed_during_a_refresh_keeps_its_line_and_a_later_one_waits_for_the_commit(pg: Engine) -> None:
    pedido_id = _sembrar(pg, {1: "5", 2: "4"})  # GBP deleted line 2; nothing received on it yet

    def _fetch(params: dict[str, Any]) -> list[dict[str, Any]]:
        if params.get("strScriptLabel") == "scriptPurchaseOrderHeader":
            return [HEADER]
        # While the refresh talks to GBP, Depósito saves 2 units of line 2 and commits.
        with sessionmaker(bind=pg)() as deposito:
            _registrar_ingreso(deposito, pedido_id, 2, "2")
            deposito.commit()
        return [_gbp(1, 5)]

    with sessionmaker(bind=pg)() as refresh:
        with patch.object(oc_mirror_sync_service, "_fetch_gbp", side_effect=_fetch):
            result = oc_mirror_sync_service.sync_ocs_for_pedido(refresh, pedido_id=pedido_id, usuario=USER)
        assert result[0]["deleted_pod_ids"] == []

        # A receipt that starts now waits: the refresh holds the pedido lock until it commits.
        hilo = _ingreso_en_hilo(pg, pedido_id, 1, "1")
        time.sleep(0.5)
        assert hilo.is_alive()
        refresh.commit()
    hilo.join(timeout=10)
    assert not hilo.is_alive()

    assert _qty(pg, 2) == Decimal("0")  # deleted in GBP, kept because it has a receipt
    with sessionmaker(bind=pg)() as db:
        assert db.query(PedidoCompraIngreso).filter_by(pedido_id=pedido_id).count() == 2
        assert db.query(PedidoCompraSobrante).filter_by(pod_id=2).one().cantidad == Decimal("2")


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


def test_the_cron_waits_for_a_receipt_in_progress_and_counts_it_in_the_sobrante(pg: Engine, monkeypatch) -> None:
    monkeypatch.setattr(sync_purchase_orders_all, "get_system_user_id", lambda db: USER.id)
    pedido_id = _sembrar(pg, {1: "10"})
    with sessionmaker(bind=pg)() as db:
        _registrar_ingreso(db, pedido_id, 1, "3")
        db.commit()

    _FakeAsyncClient.rows = [_gbp(1, 1)]  # GBP lowered the line below what was received
    with sessionmaker(bind=pg)() as deposito:
        _registrar_ingreso(deposito, pedido_id, 1, "2")  # in progress, holding the pedido lock

        def run_cron() -> None:
            with sessionmaker(bind=pg)() as cron_db:
                with patch.object(sync_purchase_orders_all.httpx, "AsyncClient", _FakeAsyncClient):
                    asyncio.run(sync_purchase_orders_all.sync_purchase_order_detail(cron_db, days=7))

        hilo = threading.Thread(target=run_cron)
        hilo.start()
        time.sleep(0.5)
        assert hilo.is_alive()
        deposito.commit()
    hilo.join(timeout=10)
    assert not hilo.is_alive()

    assert _qty(pg, 1) == Decimal("1")  # GBP's quantity
    with sessionmaker(bind=pg)() as db:
        # 3 + 2 received over an OC of 1: the receipt that waited is counted, the balance stays at 0
        assert db.query(PedidoCompraSobrante).filter_by(pod_id=1).one().cantidad == Decimal("4")
        assert db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").count() == 1


def test_the_cron_gives_up_on_an_oc_whose_pedido_stays_locked_and_goes_on(pg: Engine, monkeypatch) -> None:
    """A receipt transaction left hanging never pins the cron: past the lock timeout it skips that OC, keeps going."""
    from app.services import oc_recibido

    monkeypatch.setattr(sync_purchase_orders_all, "get_system_user_id", lambda db: USER.id)
    monkeypatch.setattr(oc_recibido, "LOCK_TIMEOUT", "500ms")
    pedido_id = _sembrar(pg, {1: "10"})
    with sessionmaker(bind=pg)() as db:
        db.add(PurchaseOrderDetail(comp_id=1, bra_id=45, poh_id=777, pod_id=9, item_id=900, pod_qty=Decimal("4")))
        db.commit()
    _FakeAsyncClient.rows = [_gbp(1, 6), {**_gbp(9, 2), "poh_id": 777}]

    with sessionmaker(bind=pg)() as colgada:
        _registrar_ingreso(colgada, pedido_id, 1, "1")  # never commits during the cron
        with sessionmaker(bind=pg)() as cron_db:
            with patch.object(sync_purchase_orders_all.httpx, "AsyncClient", _FakeAsyncClient):
                nuevos, actualizados, errores = asyncio.run(
                    sync_purchase_orders_all.sync_purchase_order_detail(cron_db, days=7)
                )
        colgada.rollback()

    assert errores == 1
    assert _qty(pg, 1) == Decimal("10")  # skipped: its pedido was locked
    with sessionmaker(bind=pg)() as db:
        assert db.query(PurchaseOrderDetail).filter_by(comp_id=1, bra_id=45, poh_id=777, pod_id=9).one().pod_qty == 2


def test_a_receipt_validated_during_a_refresh_waits_and_rechecks_against_the_new_quantity(pg: Engine) -> None:
    """Depósito must not validate against the old quantity while a refresh lowers it: it waits for the pedido lock,
    then the over-receipt check sees GBP's new quantity, so the balance never goes negative."""
    pedido_id = _sembrar(pg, {1: "10"})
    resultado: dict[str, Any] = {}

    with sessionmaker(bind=pg)() as refresh:
        with patch.object(
            oc_mirror_sync_service,
            "_fetch_gbp",
            side_effect=lambda p: [HEADER] if "Header" in p["strScriptLabel"] else [_gbp(1, 2)],
        ):
            oc_mirror_sync_service.sync_ocs_for_pedido(refresh, pedido_id=pedido_id, usuario=USER)

        def recibir_8() -> None:
            with sessionmaker(bind=pg)() as deposito:
                try:
                    _registrar_ingreso(deposito, pedido_id, 1, "8")
                    deposito.commit()
                    resultado["ok"] = True
                except HTTPException as exc:
                    deposito.rollback()
                    resultado["status"] = exc.status_code

        hilo = threading.Thread(target=recibir_8)
        hilo.start()
        time.sleep(0.5)
        assert hilo.is_alive()
        refresh.commit()
    hilo.join(timeout=10)

    assert resultado == {"status": 409}
    assert _qty(pg, 1) == Decimal("2")
    with sessionmaker(bind=pg)() as db:
        assert db.query(PedidoCompraIngreso).filter_by(pedido_id=pedido_id).count() == 0


def test_two_identical_refreshes_with_a_long_gbp_price_change_nothing_and_audit_nothing(pg: Engine) -> None:
    """Postgres stores Numeric(18, 6) rounding half up (10.1234565 -> 10.123457): comparing at that same rounding,
    a price GBP sends with more decimals is not a change on every refresh."""
    pedido_id = _sembrar(pg, {1: "5"})
    linea = {**_gbp(1, 5), "pod_price": "10.1234565"}
    fetch = {"side_effect": lambda p: [HEADER] if "Header" in p["strScriptLabel"] else [linea]}
    resultados = []
    for _ in range(3):
        with sessionmaker(bind=pg)() as refresh:
            with patch.object(oc_mirror_sync_service, "_fetch_gbp", **fetch):
                resultados.append(
                    oc_mirror_sync_service.sync_ocs_for_pedido(refresh, pedido_id=pedido_id, usuario=USER)[0]["cambios"]
                )
            refresh.commit()

    assert [c["accion"] for c in resultados[0]] == ["actualizada"]  # NULL price -> 10.123457
    assert resultados[1] == [] and resultados[2] == []
    with sessionmaker(bind=pg)() as db:
        assert db.query(CompraEvento).filter_by(tipo="oc_actualizada_desde_gbp").count() == 1
        assert db.query(PurchaseOrderDetail).filter_by(**PK, pod_id=1).one().pod_price == Decimal("10.123457")


def test_a_pedido_controlled_while_gbp_answers_needs_the_permission_checked_under_the_lock(pg: Engine) -> None:
    """The permission is decided on the state read under the pedido lock, not on the one read before talking to GBP."""
    pedido_id = _sembrar(pg, {1: "5"})  # recibido: refreshable without the permission

    def _fetch(params: dict[str, Any]) -> list[dict[str, Any]]:
        if params.get("strScriptLabel") == "scriptPurchaseOrderHeader":
            return [HEADER]
        with sessionmaker(bind=pg)() as deposito:  # Depósito finishes the control meanwhile
            deposito.query(PedidoCompra).filter_by(id=pedido_id).update({"estado": "controlado"})
            deposito.commit()
        return [_gbp(1, 9)]

    with sessionmaker(bind=pg)() as refresh:
        with (
            patch.object(oc_mirror_sync_service, "_fetch_gbp", side_effect=_fetch),
            patch("app.services.permisos_service.PermisosService.tiene_permiso", return_value=False),
        ):
            with pytest.raises(HTTPException) as exc:
                oc_mirror_sync_service.sync_ocs_for_pedido(refresh, pedido_id=pedido_id, usuario=USER)
        refresh.rollback()

    assert exc.value.status_code == 403
    assert _qty(pg, 1) == Decimal("5")
    with sessionmaker(bind=pg)() as db:
        assert db.query(CompraEvento).count() == 0
