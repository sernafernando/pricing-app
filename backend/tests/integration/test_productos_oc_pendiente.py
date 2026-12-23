"""D3d: each Productos and Tienda row carries its product's units still pending on open purchase orders
(`oc_pendiente`, Daniela: "así saber si es algo que va a ingresar"); None when nothing is pending."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.api.endpoints.productos_listing import listar_productos, listar_productos_tienda
from app.models.empresa import Empresa
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.proveedor import OrigenProveedor, Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.services.tienda_filtros import FiltrosTienda
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (fixture)
from tests.integration.test_productos_official_store_filter import _make_producto, _patch_tienda_nube
from tests.integration.test_productos_tienda_orden import _guard_incompatible_raw_sql

pytestmark = pytest.mark.usefixtures("costo_si_lista")


@pytest.fixture
def tres(db, active_user):
    for item_id in (1, 2, 3):
        db.add(_make_producto(item_id))
    # Only OCs linked to a Pricing pedido count (owner, 22/12): every OC of these tests is linked to this one.
    db.add(Empresa(id=20, nombre="EmpresaOC", activo=True, orden=0))
    db.add(Proveedor(id=55, nombre="PROV_OC", supp_id=55, comp_id=1, activo=True, origen=OrigenProveedor.ERP.value))
    db.flush()
    db.add(
        PedidoCompra(
            id=900,
            numero="P-OC-00900",
            empresa_id=20,
            proveedor_id=55,
            moneda="ARS",
            monto=Decimal("1000"),
            estado="aprobado",
            requiere_envio=False,
            creado_por_id=active_user.id,
        )
    )
    db.commit()
    _patch_tienda_nube(db)


def _oc(db, pod_id: int, item_id: int, pedido: str, confirmado: str | None = None, procesada: bool = False) -> None:
    db.add(PedidoCompraOc(pedido_id=900, oc_comp_id=1, oc_bra_id=1, oc_poh_id=pod_id))
    db.add(
        PurchaseOrderDetail(
            comp_id=1,
            bra_id=1,
            poh_id=pod_id,
            pod_id=pod_id,
            item_id=item_id,
            pod_qty=Decimal(pedido),
            pod_confirmedqty=None if confirmado is None else Decimal(confirmado),
            pod_isprocessed=procesada,
        )
    )
    db.commit()


def _usuario() -> SimpleNamespace:
    # No permissions: the Tienda list asks for `productos.ver_costos` (PermisosService reads these two attributes).
    return SimpleNamespace(id=1, es_superadmin=False, _permisos_cache=set())


def test_each_productos_row_carries_its_units_pending_on_open_purchase_orders(db, tres) -> None:
    _oc(db, 1, 1, "10")
    _oc(db, 2, 1, "5", confirmado="2")
    _oc(db, 3, 2, "8", procesada=True)  # processed in GBP: nothing pending

    result = listar_productos(db=db, current_user=_usuario(), page=1, page_size=50)

    assert {p.item_id: p.oc_pendiente for p in result.productos} == {1: 13.0, 2: None, 3: None}


def test_each_tienda_row_carries_its_units_pending_on_open_purchase_orders(db, tres) -> None:
    _oc(db, 1, 2, "4")
    _guard_incompatible_raw_sql(db)

    result = listar_productos_tienda(
        db=db, current_user=_usuario(), page=1, page_size=50, filtros=FiltrosTienda.desde_parametros({})
    )

    assert {p.item_id: p.oc_pendiente for p in result.productos} == {1: None, 2: 4.0, 3: None}
