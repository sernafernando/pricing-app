# ruff: noqa: F811 - the fixtures imported from the neighbour test modules are taken as parameters
"""A cancelled or rejected Compras operation takes no sell in (owner 23/12: "en sellin te deja aplicar sellins a
pedidos anulados o rechazados"). It is not offered, and every load, change and approval that would put one on it is
refused naming the operation and its state, with nothing saved. One cancelled or rejected AFTER it got its sell in has it
voided, and one corrected hands it to its replacement (owner: "Que anule el sell in"). Tacticals: `tests/services/test_tacticals_pedidos_anulados_postgres.py`.
"""

from __future__ import annotations

import pytest

from app.models.pedido_compra import PedidoCompra
from app.models.sell_in import SellInBonoMarca, SellInCompra
from app.services import pedidos_service
from tests.routers.test_sell_in_operaciones import (  # noqa: F401 - fixtures
    _body,
    _message,
    gestor,
    nuevo_pedido,
    productos,
    proveedores,
)

COMPRAS = "/api/sell-in/compras"
BONOS = "/api/sell-in/bonos"
ANULADOS = pytest.mark.parametrize("estado", ["cancelado", "rechazado"])


@pytest.fixture()
def aprobador(rol_admin, grant_permiso, gestor):
    grant_permiso(rol_admin, "tacticals.aprobar")
    return gestor


@pytest.fixture()
def pedidos(db, proveedores, nuevo_pedido):
    """`_con(estado, ...)`: one operation per state, all of the same supplier."""

    def _con(*estados: str) -> list[PedidoCompra]:
        filas = [nuevo_pedido(proveedores[0]) for _ in estados]
        for fila, estado in zip(filas, estados, strict=True):
            fila.estado = estado
        db.flush()
        return filas

    return _con


def _bono(pedido_id: int, **overrides) -> dict:
    return {
        "alcance": "factura",
        "pedido_id": pedido_id,
        "tipo": "por_unidad",
        "monto_unit": "2.50",
        "moneda": "ARS",
        "fecha_desde": "2026-10-01",
        "fecha_hasta": "2026-12-31",
        **overrides,
    }


def test_the_picker_leaves_them_out_even_when_typed(client, gestor, pedidos) -> None:
    estados = ("aprobado", "cancelado", "rechazado", "borrador", "pendiente_aprobacion", "pagado")
    filas = pedidos(*estados)

    ofrecidos = client.get(f"{COMPRAS}/operaciones", headers=gestor).json()["items"]
    assert sorted(o["estado"] for o in ofrecidos) == ["aprobado", "borrador", "pagado", "pendiente_aprobacion"]
    tipeado = client.get(f"{COMPRAS}/operaciones", params={"q": filas[1].numero}, headers=gestor)
    assert tipeado.json()["items"] == []


@ANULADOS
def test_a_purchase_on_one_is_refused_and_not_saved(client, db, gestor, productos, pedidos, estado) -> None:
    vivo, anulado = pedidos("aprobado", estado)
    mensaje = f"El pedido {anulado.numero} está {estado}: no puede llevar sell in"

    for ids in ([anulado.id], [vivo.id, anulado.id]):
        r = client.post(COMPRAS, json=_body(pedido_compra_ids=ids), headers=gestor)
        assert (r.status_code, _message(r)) == (422, mensaje)
    r = client.post(COMPRAS, json=_body(pedido_compra_id=anulado.id), headers=gestor)
    assert (r.status_code, _message(r)) == (422, mensaje)
    assert db.query(SellInCompra).count() == 0

    r = client.get(f"{COMPRAS}/prefill", params={"pedido_compra_ids": [anulado.id]}, headers=gestor)
    assert (r.status_code, _message(r)) == (422, mensaje)
    assert client.post(COMPRAS, json=_body(pedido_compra_ids=[vivo.id]), headers=gestor).status_code == 201


def test_several_are_all_named_with_the_one_that_replaces_each(client, db, gestor, productos, pedidos) -> None:
    corregido, rechazado, otra_vez, clon = pedidos("cancelado", "rechazado", "cancelado", "aprobado")
    corregido.corregido_a_id, otra_vez.corregido_a_id = otra_vez.id, clon.id  # corrected twice: the last one counts
    db.flush()

    r = client.post(COMPRAS, json=_body(pedido_compra_ids=[corregido.id, rechazado.id]), headers=gestor)

    assert (r.status_code, _message(r)) == (
        422,
        f"Estos pedidos no pueden llevar sell in: {corregido.numero} (cancelado, lo reemplaza {clon.numero}), "
        f"{rechazado.numero} (rechazado)",
    )


def test_a_replacement_that_is_out_too_is_not_suggested(client, db, gestor, productos, pedidos) -> None:
    corregido, clon = pedidos("cancelado", "rechazado")
    corregido.corregido_a_id = clon.id
    db.flush()

    r = client.post(COMPRAS, json=_body(pedido_compra_ids=[corregido.id]), headers=gestor)

    assert _message(r) == f"El pedido {corregido.numero} está cancelado: no puede llevar sell in"


@ANULADOS
def test_an_invoice_bonus_on_one_is_refused(client, db, gestor, productos, pedidos, estado) -> None:
    vivo, anulado = pedidos("aprobado", estado)
    mensaje = f"El pedido {anulado.numero} está {estado}: no puede llevar sell in"

    r = client.post(BONOS, json=_bono(anulado.id), headers=gestor)
    assert (r.status_code, _message(r)) == (422, mensaje)
    assert db.query(SellInBonoMarca).count() == 0

    bono_id = client.post(BONOS, json=_bono(vivo.id), headers=gestor).json()["id"]
    r = client.put(f"{BONOS}/{bono_id}", json=_bono(anulado.id), headers=gestor)
    assert (r.status_code, _message(r)) == (422, mensaje)
    assert client.get(f"{BONOS}/{bono_id}", headers=gestor).json()["pedido_id"] == vivo.id


def test_a_bonus_whose_operation_is_cancelled_later_can_still_be_edited(client, db, gestor, productos, pedidos) -> None:
    (pedido,) = pedidos("aprobado")
    bono_id = client.post(BONOS, json=_bono(pedido.id), headers=gestor).json()["id"]
    pedido.estado = "cancelado"
    db.flush()

    r = client.put(f"{BONOS}/{bono_id}", json=_bono(pedido.id, descripcion="Acuerdo de octubre"), headers=gestor)

    assert (r.status_code, r.json().get("descripcion")) == (200, "Acuerdo de octubre")


@ANULADOS
def test_a_pending_load_is_not_approved_once_its_operation_is_out(
    client, db, aprobador, productos, pedidos, estado
) -> None:
    (pedido,) = pedidos("aprobado")
    compra_id = client.post(COMPRAS, json=_body(pedido_compra_ids=[pedido.id]), headers=aprobador).json()["id"]
    bono_id = client.post(BONOS, json=_bono(pedido.id), headers=aprobador).json()["id"]
    pedido.estado = estado
    db.commit()

    for url in (f"{COMPRAS}/{compra_id}", f"{BONOS}/{bono_id}"):
        r = client.post(f"{url}/aprobar", headers=aprobador)
        assert (r.status_code, _message(r)) == (
            409,
            f"El pedido {pedido.numero} está {estado}: no puede llevar sell in",
        )
        assert client.get(url, headers=aprobador).json()["estado"] == "pendiente"
        assert client.post(f"{url}/anular", json={}, headers=aprobador).status_code == 200  # it can still be voided


# --- an operation cancelled, rejected or corrected with its sell in already loaded --------------------------------

PEDIDOS = "/api/administracion/compras/pedidos"


@pytest.fixture()
def compras(rol_admin, grant_permiso, gestor):
    for permiso in ("ver_ordenes_compra", "gestionar_ordenes_compra", "aprobar_ordenes_compra"):
        grant_permiso(rol_admin, f"administracion.{permiso}")
    return gestor


@pytest.mark.parametrize(
    ("estado", "accion", "cuerpo", "final"),
    [
        ("borrador", "cancelar", {}, "cancelado"),
        ("aprobado", "cancelar", {"motivo": "no se compra"}, "cancelado"),
        ("pendiente_aprobacion", "rechazar", {"accion": "devolver_a_borrador", "motivo": "caro"}, "rechazado"),
        ("pendiente_aprobacion", "rechazar", {"accion": "cancelar_definitivo", "motivo": "caro"}, "cancelado"),
    ],
)
def test_every_way_out_shows_the_sell_ins_and_voids_them(
    client, db, compras, productos, pedidos, estado, accion, cuerpo, final
) -> None:
    (pedido,) = pedidos(estado)
    compra = client.post(COMPRAS, json=_body(pedido_compra_ids=[pedido.id]), headers=compras).json()["id"]
    bono = client.post(BONOS, json=_bono(pedido.id), headers=compras).json()["id"]

    antes = client.get(f"{PEDIDOS}/{pedido.id}", headers=compras).json()["sell_ins"]
    assert [(s["kind"], s["id"], s["amount"], s["currency"], s["review_reason"]) for s in antes] == [
        ("bonus", bono, None, "ARS", None),
        ("purchase", compra, "1000.00", "ARS", None),
    ]
    r = client.post(f"{PEDIDOS}/{pedido.id}/{accion}", json=cuerpo, headers=compras)
    assert (r.status_code, r.json()["estado"]) == (200, final)

    db.expire_all()
    assert (db.get(SellInCompra, compra).estado, db.get(SellInBonoMarca, bono).estado) == ("anulada", "anulada")
    detalle = client.get(f"{PEDIDOS}/{pedido.id}", headers=compras).json()
    assert detalle["sell_ins"] == []
    guardado = next(e["payload"]["sell_in"] for e in detalle["eventos"] if "sell_in" in (e["payload"] or {}))
    assert ([s["id"] for s in guardado["anulados"]], guardado["a_revisar"]) == ([bono, compra], [])


def test_a_purchase_shared_with_a_live_operation_is_left_to_review(client, db, compras, productos, pedidos) -> None:
    uno, otro = pedidos("borrador", "borrador")
    compra = client.post(COMPRAS, json=_body(pedido_compra_ids=[uno.id, otro.id]), headers=compras).json()["id"]

    client.post(f"{PEDIDOS}/{uno.id}/cancelar", json={}, headers=compras)
    db.expire_all()
    assert db.get(SellInCompra, compra).estado != "anulada"
    quedan = client.get(f"{PEDIDOS}/{uno.id}", headers=compras).json()["sell_ins"]
    assert [(s["id"], s["review_reason"]) for s in quedan] == [(compra, "other_orders")]

    client.post(f"{PEDIDOS}/{otro.id}/cancelar", json={}, headers=compras)
    db.expire_all()
    assert db.get(SellInCompra, compra).estado == "anulada"  # none of its operations is alive


def test_a_corrected_operation_hands_its_sell_in_to_the_new_one(client, db, compras, productos, pedidos) -> None:
    (original,) = pedidos("aprobado")
    compra = client.post(COMPRAS, json=_body(pedido_compra_ids=[original.id]), headers=compras).json()["id"]
    bono = client.post(BONOS, json=_bono(original.id), headers=compras).json()["id"]

    r = client.post(
        f"{PEDIDOS}/{original.id}/corregir",
        json={"observaciones": "otra", "motivo_correccion": "estaba mal cargado"},
        headers=compras,
    )
    assert r.status_code in (200, 201), r.text
    clon = r.json()["id"]

    db.expire_all()
    assert db.get(SellInCompra, compra).estado != "anulada"
    assert db.get(SellInBonoMarca, bono).pedido_id == clon
    en_clon = client.get(f"{PEDIDOS}/{clon}", headers=compras).json()["sell_ins"]
    assert [s["id"] for s in en_clon] == [bono, compra]
    assert client.get(f"{PEDIDOS}/{original.id}", headers=compras).json()["sell_ins"] == []


def test_a_deadlock_with_another_writer_asks_to_retry(client, db, compras, pedidos, monkeypatch) -> None:
    from sqlalchemy.exc import OperationalError

    class Deadlock(Exception):
        pgcode = "40P01"

    def abortado(*_args, **_kwargs):
        raise OperationalError("UPDATE", {}, Deadlock())

    (pedido,) = pedidos("borrador")
    db.commit()
    monkeypatch.setattr("app.services.pedidos_service.order_sell_ins.void_for_order", abortado)
    r = client.post(f"{PEDIDOS}/{pedido.id}/cancelar", json={}, headers=compras)
    assert (r.status_code, "Reintentá" in _message(r)) == (409, True)


def test_who_only_reads_orders_does_not_get_their_sell_in(
    client, rol_admin, grant_permiso, gestor, admin_user, productos, pedidos, db
) -> None:
    vigente, cancelado, corregido = pedidos("aprobado", "aprobado", "aprobado")
    for pedido in (vigente, cancelado, corregido):
        client.post(COMPRAS, json=_body(pedido_compra_ids=[pedido.id], monto_total="7654.00"), headers=gestor)
    pedidos_service.transicionar(
        db, pedido_id=cancelado.id, accion="cancelar_aprobado", user_id=admin_user.id, motivo="no va"
    )
    pedidos_service.corregir_pedido(
        db,
        pedido_original_id=corregido.id,
        cambios={"observaciones": "otra"},
        motivo_correccion="estaba mal",
        user_id=admin_user.id,
    )
    db.commit()
    grant_permiso(rol_admin, "administracion.ver_ordenes_compra")

    for pedido in (vigente, cancelado, corregido):
        r = client.get(f"{PEDIDOS}/{pedido.id}", headers=gestor)
        assert (r.status_code, r.json()["sell_ins"]) == (200, [])
        assert "7654" not in r.text  # nor in the events, which name the sell in without its values
