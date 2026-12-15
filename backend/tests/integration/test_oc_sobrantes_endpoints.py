"""Sobrantes of an OC line (Compras, owner 15/12, S13): visible in the OC and in Depósito, editable or deletable only
with ``administracion.actualizar_oc_controlada`` ("pero que depósito no las pueda borrar")."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest

from app.models.compra_evento import CompraEvento
from app.models.empresa import Empresa
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_sobrante import PedidoCompraSobrante
from app.models.proveedor import OrigenProveedor, Proveedor
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.services.oc_recibido import PERMISO_ACTUALIZAR_OC_CONTROLADA

BASE = "/api/administracion/compras"
_DEPOSITO = {
    "deposito.recibir_mercaderia",
    "administracion.gestionar_ordenes_compra",
    "administracion.ver_ordenes_compra",
}


def _permisos(codigos: set[str]):
    def _fake(self, user, codigo):  # noqa: ANN001, ANN202
        return codigo in codigos

    return (
        patch("app.services.permisos_service.PermisosService.tiene_permiso", new=_fake),
        patch("app.services.permisos_service.PermisosService.obtener_permisos_usuario", return_value=codigos),
    )


@pytest.fixture
def como_deposito():
    a, b = _permisos(_DEPOSITO)
    with a, b:
        yield


@pytest.fixture
def con_permiso_sobrantes():
    a, b = _permisos(_DEPOSITO | {PERMISO_ACTUALIZAR_OC_CONTROLADA})
    with a, b:
        yield


@pytest.fixture
def pedido(db, active_user) -> PedidoCompra:
    db.add(Empresa(id=1, nombre="Empresa OC", activo=True, orden=0))
    db.add(Proveedor(id=1, nombre="Acme OC", activo=True, origen=OrigenProveedor.ERP.value, supp_id=99))
    db.flush()
    ped = PedidoCompra(
        numero="P-SOB-001",
        empresa_id=1,
        proveedor_id=1,
        moneda="ARS",
        monto=Decimal("100"),
        estado="controlado",
        creado_por_id=active_user.id,
        oc_comp_id=1,
        oc_bra_id=45,
        oc_poh_id=500,
    )
    db.add(ped)
    db.flush()
    db.add(PurchaseOrderDetail(comp_id=1, bra_id=45, poh_id=500, pod_id=1, item_id=100, pod_qty=Decimal("2")))
    db.add(
        PedidoCompraIngreso(
            pedido_id=ped.id,
            oc_comp_id=1,
            oc_bra_id=45,
            oc_poh_id=500,
            pod_id=1,
            cantidad_recibida=Decimal("5"),
            usuario_id=active_user.id,
        )
    )
    db.add(
        PedidoCompraSobrante(oc_comp_id=1, oc_bra_id=45, oc_poh_id=500, pod_id=1, item_id=100, cantidad=Decimal("3"))
    )
    db.commit()
    return ped


def _sobrante(db) -> PedidoCompraSobrante | None:
    db.expire_all()
    return db.query(PedidoCompraSobrante).filter_by(pod_id=1).one_or_none()


def test_deposito_cannot_edit_or_delete_a_sobrante(client, auth_headers, db, pedido, como_deposito) -> None:
    sob = _sobrante(db)

    editar = client.patch(f"{BASE}/pedidos/{pedido.id}/sobrantes/{sob.id}", json={"cantidad": 1}, headers=auth_headers)
    borrar = client.delete(f"{BASE}/pedidos/{pedido.id}/sobrantes/{sob.id}", headers=auth_headers)

    assert (editar.status_code, borrar.status_code) == (403, 403)
    assert _sobrante(db).cantidad == Decimal("3")


def test_with_the_permission_a_sobrante_is_raised_audited_and_the_extra_goes_back_to_pending(
    client, auth_headers, db, pedido, active_user, con_permiso_sobrantes
) -> None:
    sob = _sobrante(db)  # OC 2, received 5: excess 3

    r = client.patch(f"{BASE}/pedidos/{pedido.id}/sobrantes/{sob.id}", json={"cantidad": 4}, headers=auth_headers)

    assert r.status_code == 200, r.text
    assert Decimal(str(r.json()["cantidad"])) == Decimal("4")
    assert _sobrante(db).cantidad == Decimal("4")
    saldos = client.get(f"{BASE}/pedidos/{pedido.id}/recepcion/saldos", headers=auth_headers).json()
    assert Decimal(str(saldos["lineas"][0]["saldo_pendiente"])) == Decimal("1")
    db.refresh(pedido)
    assert pedido.estado == "con_faltantes"  # receptive again: Depósito receives the unit declared surplus
    evento = db.query(CompraEvento).filter_by(tipo="sobrante_modificado").one()
    assert (evento.entidad_id, evento.usuario_id) == (pedido.id, active_user.id)
    assert evento.payload["cambios"] == [
        {"accion": "sobrante", "pod_id": 1, "item_id": 100, "antes": {"sobrante": "3"}, "despues": {"sobrante": "4"}}
    ]
    assert evento.payload["estado"] == {"antes": "controlado", "despues": "con_faltantes"}


@pytest.mark.parametrize(
    ("metodo", "cantidad", "mensaje"),
    [
        ("patch", 2, "no puede ser menor a 3"),
        ("delete", None, "no puede ser menor a 3"),
        ("patch", 6, "no puede superar"),
    ],
)
def test_a_sobrante_cannot_leave_the_balance_negative_nor_exceed_what_was_received(
    client, auth_headers, db, pedido, con_permiso_sobrantes, metodo, cantidad, mensaje
) -> None:
    sob = _sobrante(db)
    url = f"{BASE}/pedidos/{pedido.id}/sobrantes/{sob.id}"

    r = (
        client.patch(url, json={"cantidad": cantidad}, headers=auth_headers)
        if metodo == "patch"
        else client.delete(url, headers=auth_headers)
    )

    assert r.status_code == 422
    assert mensaje in r.json()["error"]["message"]
    assert _sobrante(db).cantidad == Decimal("3")
    assert db.query(CompraEvento).filter_by(tipo="sobrante_modificado").count() == 0


def test_with_the_permission_a_sobrante_with_no_excess_left_is_deleted_and_audited(
    client, auth_headers, db, pedido, con_permiso_sobrantes
) -> None:
    db.query(PurchaseOrderDetail).filter_by(pod_id=1).update({"pod_qty": Decimal("8")})  # GBP raised it back
    db.commit()
    sob = _sobrante(db)

    r = client.delete(f"{BASE}/pedidos/{pedido.id}/sobrantes/{sob.id}", headers=auth_headers)

    assert r.status_code == 204, r.text
    assert _sobrante(db) is None
    evento = db.query(CompraEvento).filter_by(tipo="sobrante_modificado").one()
    assert evento.payload["cambios"][0]["despues"] == {"sobrante": "0"}


@pytest.mark.parametrize("cantidad", [0, -1, 1.5])
def test_a_sobrante_cannot_be_set_to_zero_negative_or_fractional(
    client, auth_headers, db, pedido, con_permiso_sobrantes, cantidad
) -> None:
    sob = _sobrante(db)

    r = client.patch(
        f"{BASE}/pedidos/{pedido.id}/sobrantes/{sob.id}", json={"cantidad": cantidad}, headers=auth_headers
    )

    assert r.status_code == 422
    assert _sobrante(db).cantidad == Decimal("3")


def test_a_sobrante_of_an_oc_not_linked_to_the_pedido_is_404(
    client, auth_headers, db, pedido, con_permiso_sobrantes
) -> None:
    ajeno = PedidoCompraSobrante(oc_comp_id=1, oc_bra_id=45, oc_poh_id=999, pod_id=7, cantidad=Decimal("1"))
    db.add(ajeno)
    db.commit()

    r = client.delete(f"{BASE}/pedidos/{pedido.id}/sobrantes/{ajeno.id}", headers=auth_headers)

    assert r.status_code == 404
    db.expire_all()
    assert db.get(PedidoCompraSobrante, ajeno.id) is not None


def test_the_oc_detail_and_the_deposito_saldos_show_the_sobrante(
    client, auth_headers, db, pedido, como_deposito
) -> None:
    sob = _sobrante(db)

    detalle = client.get(f"{BASE}/pedidos/{pedido.id}/orden-compra/detalle", headers=auth_headers)
    saldos = client.get(f"{BASE}/pedidos/{pedido.id}/recepcion/saldos", headers=auth_headers)

    assert detalle.status_code == 200, detalle.text
    linea = detalle.json()["lines"][0]
    assert (Decimal(str(linea["sobrante"])), linea["sobrante_id"]) == (Decimal("3"), sob.id)
    assert saldos.status_code == 200, saldos.text
    linea = saldos.json()["lineas"][0]
    assert Decimal(str(linea["sobrante"])) == Decimal("3")
    assert Decimal(str(linea["saldo_pendiente"])) == Decimal("0")


@pytest.mark.parametrize("metodo", ["patch", "delete"])
def test_a_pedido_held_by_deposito_answers_409_and_changes_nothing(
    client, auth_headers, db, pedido, con_permiso_sobrantes, metodo
) -> None:
    from sqlalchemy.exc import OperationalError

    from app.services import oc_sobrantes_service

    sob = _sobrante(db)

    def _bloqueado(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise OperationalError("SELECT ... FOR UPDATE", {}, Exception("lock timeout"))

    with patch.object(oc_sobrantes_service, "bloquear_pedidos_de_oc", side_effect=_bloqueado):
        url = f"{BASE}/pedidos/{pedido.id}/sobrantes/{sob.id}"
        r = (
            client.patch(url, json={"cantidad": 1}, headers=auth_headers)
            if metodo == "patch"
            else client.delete(url, headers=auth_headers)
        )

    assert r.status_code == 409
    assert "Reintentá" in r.json()["error"]["message"]
    assert _sobrante(db).cantidad == Decimal("3")
    assert db.query(CompraEvento).filter_by(tipo="sobrante_modificado").count() == 0


def test_putting_a_sobrante_back_to_the_real_excess_closes_the_pedido_again(
    client, auth_headers, db, pedido, con_permiso_sobrantes
) -> None:
    sob = _sobrante(db)  # OC 2, received 5: excess 3
    url = f"{BASE}/pedidos/{pedido.id}/sobrantes/{sob.id}"
    assert client.patch(url, json={"cantidad": 4}, headers=auth_headers).status_code == 200
    db.refresh(pedido)
    assert pedido.estado == "con_faltantes"

    r = client.patch(url, json={"cantidad": 3}, headers=auth_headers)

    assert r.status_code == 200, r.text
    db.refresh(pedido)
    assert pedido.estado == "controlado"  # saldo back to 0
    eventos = db.query(CompraEvento).filter_by(tipo="sobrante_modificado").order_by(CompraEvento.id).all()
    assert eventos[-1].payload["estado"] == {"antes": "con_faltantes", "despues": "controlado"}
