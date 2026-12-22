"""The product card's `oc_pendiente` subtracts what Pricing already received on each OC line (Ale, 22/12: "Ya estan
recibidas pero sigue figurando 290u en OC no se porque"). Pricing never writes receipts back to GBP, so an OC received
in Depósito keeps its GBP line open and unconfirmed; received = GBP confirmed + max(control ingresos, Depósito partial
receipts), as the rest of Compras reads it (`app.services.oc_recibido`)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.empresa import Empresa
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.proveedor import OrigenProveedor, Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.services.oc_pendiente import oc_pendiente_por_item

C310 = 6935364


@pytest.fixture
def pedido(db, active_user) -> PedidoCompra:
    db.add(Empresa(id=20, nombre="EmpresaOC", activo=True, orden=0))
    db.add(Proveedor(id=55, nombre="PROV_OC", supp_id=55, comp_id=1, activo=True, origen=OrigenProveedor.ERP.value))
    db.flush()
    p = PedidoCompra(
        numero="P-OC-00001",
        empresa_id=20,
        proveedor_id=55,
        moneda="ARS",
        monto=Decimal("1000"),
        estado="recibido",
        requiere_envio=False,
        creado_por_id=active_user.id,
    )
    db.add(p)
    db.flush()
    return p


def _linea(db, poh_id: int, item_id: int, qty: str, confirmado: str | None = None) -> None:
    db.add(
        PurchaseOrderDetail(
            comp_id=1,
            bra_id=1,
            poh_id=poh_id,
            pod_id=poh_id * 10,
            item_id=item_id,
            pod_qty=Decimal(qty),
            pod_confirmedqty=None if confirmado is None else Decimal(confirmado),
            pod_isprocessed=False,
        )
    )


def _ingreso(db, pedido: PedidoCompra, poh_id: int, cantidad: str) -> None:
    db.add(
        PedidoCompraIngreso(
            pedido_id=pedido.id,
            oc_comp_id=1,
            oc_bra_id=1,
            oc_poh_id=poh_id,
            pod_id=poh_id * 10,
            cantidad_recibida=Decimal(cantidad),
            usuario_id=pedido.creado_por_id,
        )
    )


def _arribo(db, pedido: PedidoCompra, poh_id: int, cantidad: str) -> None:
    db.add(
        PedidoCompraArriboProgreso(
            pedido_id=pedido.id,
            oc_comp_id=1,
            oc_bra_id=1,
            oc_poh_id=poh_id,
            pod_id=poh_id * 10,
            cantidad=Decimal(cantidad),
            usuario_id=pedido.creado_por_id,
        )
    )


def test_four_orders_fully_received_in_pricing_leave_nothing_pending(db, pedido) -> None:
    # 290 u, the shape Ale reported for the C310 (on prod its 290 came from two open duplicate OCs instead: out of scope)
    for poh_id, qty in ((1, "100"), (2, "80"), (3, "60"), (4, "50")):
        _linea(db, poh_id, C310, qty)
        _ingreso(db, pedido, poh_id, qty)
    db.commit()

    assert oc_pendiente_por_item(db, [C310]) == {}


def test_partial_receipts_leave_the_rest_pending(db, pedido) -> None:
    _linea(db, 1, 11, "10")
    _arribo(db, pedido, 1, "4")  # saved in Depósito, not yet controlled
    _linea(db, 2, 11, "20", confirmado="5")
    _ingreso(db, pedido, 2, "3")  # GBP confirmed 5 + Pricing received 3
    db.commit()

    assert oc_pendiente_por_item(db, [11]) == {11: Decimal("18")}


def test_control_and_depósito_count_the_same_goods_once(db, pedido) -> None:
    _linea(db, 1, 11, "10")
    _arribo(db, pedido, 1, "4")
    _ingreso(db, pedido, 1, "6")  # arribo first, control later: the larger counts, they are not added
    db.commit()

    assert oc_pendiente_por_item(db, [11]) == {11: Decimal("4")}


def test_a_line_received_over_its_quantity_does_not_lower_another_line(db, pedido) -> None:
    _linea(db, 1, 11, "5")
    _ingreso(db, pedido, 1, "8")  # sobrante of 3 on this line
    _linea(db, 2, 11, "10")
    db.commit()

    assert oc_pendiente_por_item(db, [11]) == {11: Decimal("10")}


def test_receipts_of_another_order_line_do_not_count(db, pedido) -> None:
    _linea(db, 1, 11, "10")
    _linea(db, 2, 12, "7")
    _ingreso(db, pedido, 2, "7")
    db.commit()

    assert oc_pendiente_por_item(db, [11, 12]) == {11: Decimal("10")}
