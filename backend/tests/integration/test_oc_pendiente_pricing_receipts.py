"""The product card's `oc_pendiente` (Ale, 22/12: "Ya estan recibidas pero sigue figurando 290u en OC no se porque").

- It subtracts what Pricing already received on each OC line. Pricing never writes receipts back to GBP, so an OC
  received in Depósito keeps its GBP line open and unconfirmed; received = GBP confirmed + max(control ingresos,
  Depósito partial receipts), as the rest of Compras reads it (`app.services.oc_recibido`).
- Only OCs linked to a Pricing pedido that is not cancelled count (owner, 22/12: "pero la que no se vincula no debería
  computar")."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.empresa import Empresa
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.proveedor import OrigenProveedor, Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.services.oc_pendiente import oc_pendiente_por_item

C310 = 71  # CAMARA IP WIFI TP LINK TAPO C310 EXT, SKU 6935364010911


@pytest.fixture
def nuevo_pedido(db, active_user):
    db.add(Empresa(id=20, nombre="EmpresaOC", activo=True, orden=0))
    db.add(Proveedor(id=55, nombre="PROV_OC", supp_id=55, comp_id=1, activo=True, origen=OrigenProveedor.ERP.value))
    db.flush()
    numeros = iter(range(1, 100))

    def crear(estado: str = "aprobado") -> PedidoCompra:
        p = PedidoCompra(
            numero=f"P-OC-{next(numeros):05d}",
            empresa_id=20,
            proveedor_id=55,
            moneda="ARS",
            monto=Decimal("1000"),
            estado=estado,
            requiere_envio=False,
            creado_por_id=active_user.id,
        )
        db.add(p)
        db.flush()
        return p

    return crear


@pytest.fixture
def pedido(nuevo_pedido) -> PedidoCompra:
    return nuevo_pedido("recibido")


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


def _vincular(db, pedido: PedidoCompra, poh_id: int) -> None:
    db.add(PedidoCompraOc(pedido_id=pedido.id, oc_comp_id=1, oc_bra_id=1, oc_poh_id=poh_id))


def _linea_vinculada(db, pedido: PedidoCompra, poh_id: int, item_id: int, qty: str, confirmado: str | None = None):
    _linea(db, poh_id, item_id, qty, confirmado)
    _vincular(db, pedido, poh_id)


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


class TestPricingReceipts:
    def test_four_orders_fully_received_in_pricing_leave_nothing_pending(self, db, pedido) -> None:
        for poh_id, qty in ((1, "100"), (2, "80"), (3, "60"), (4, "50")):  # 290 u, the shape Ale reported
            _linea_vinculada(db, pedido, poh_id, C310, qty)
            _ingreso(db, pedido, poh_id, qty)
        db.commit()

        assert oc_pendiente_por_item(db, [C310]) == {}

    def test_partial_receipts_leave_the_rest_pending(self, db, pedido) -> None:
        _linea_vinculada(db, pedido, 1, 11, "10")
        _arribo(db, pedido, 1, "4")  # saved in Depósito, not yet controlled
        _linea_vinculada(db, pedido, 2, 11, "20", confirmado="5")
        _ingreso(db, pedido, 2, "3")  # GBP confirmed 5 + Pricing received 3
        db.commit()

        assert oc_pendiente_por_item(db, [11]) == {11: Decimal("18")}

    def test_control_and_depósito_count_the_same_goods_once(self, db, pedido) -> None:
        _linea_vinculada(db, pedido, 1, 11, "10")
        _arribo(db, pedido, 1, "4")
        _ingreso(db, pedido, 1, "6")  # arribo first, control later: the larger counts, they are not added
        db.commit()

        assert oc_pendiente_por_item(db, [11]) == {11: Decimal("4")}

    def test_a_line_received_over_its_quantity_does_not_lower_another_line(self, db, pedido) -> None:
        _linea_vinculada(db, pedido, 1, 11, "5")
        _ingreso(db, pedido, 1, "8")  # sobrante of 3 on this line
        _linea_vinculada(db, pedido, 2, 11, "10")
        db.commit()

        assert oc_pendiente_por_item(db, [11]) == {11: Decimal("10")}

    def test_receipts_of_another_order_line_do_not_count(self, db, pedido) -> None:
        _linea_vinculada(db, pedido, 1, 11, "10")
        _linea_vinculada(db, pedido, 2, 12, "7")
        _ingreso(db, pedido, 2, "7")
        db.commit()

        assert oc_pendiente_por_item(db, [11, 12]) == {11: Decimal("10")}


class TestLinkedToAPedido:
    def test_the_c310_open_ocs_nobody_linked_leave_nothing_pending(self, db, nuevo_pedido) -> None:
        # Prod, 22/12: OCs 220 (250 u) and 488 (40 u) open in GBP, no Pricing pedido; 489 processed, linked to 302
        _linea(db, 220, C310, "250")
        _linea(db, 488, C310, "40")
        db.add(
            PurchaseOrderDetail(
                comp_id=1, bra_id=1, poh_id=489, pod_id=4890, item_id=C310, pod_qty=Decimal("40"), pod_isprocessed=True
            )
        )
        _vincular(db, nuevo_pedido("controlado"), 489)
        db.commit()

        assert oc_pendiente_por_item(db, [C310]) == {}

    def test_an_oc_linked_to_a_cancelled_pedido_does_not_count(self, db, nuevo_pedido) -> None:
        _linea_vinculada(db, nuevo_pedido("cancelado"), 1, 11, "10")
        _linea_vinculada(db, nuevo_pedido("aprobado"), 2, 11, "3")
        db.commit()

        assert oc_pendiente_por_item(db, [11]) == {11: Decimal("3")}

    def test_an_oc_linked_to_a_rejected_pedido_does_not_count(self, db, nuevo_pedido) -> None:
        # owner, 22/12: "y a caso práctico cancelado y rechazado es lo mismo"
        _linea_vinculada(db, nuevo_pedido("rechazado"), 1, 11, "10")
        _linea_vinculada(db, nuevo_pedido("aprobado"), 2, 11, "3")
        db.commit()

        assert oc_pendiente_por_item(db, [11]) == {11: Decimal("3")}

    def test_every_oc_a_pedido_links_counts(self, db, nuevo_pedido) -> None:
        pedido = nuevo_pedido("pagado")
        _linea_vinculada(db, pedido, 1, 11, "4")
        _linea_vinculada(db, pedido, 2, 11, "6")  # one pedido, several OCs (D-MULTI)
        db.commit()

        assert oc_pendiente_por_item(db, [11]) == {11: Decimal("10")}
