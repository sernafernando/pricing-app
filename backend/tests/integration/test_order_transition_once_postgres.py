"""Two people cancelling (or approving) the same purchase order at once: the second one waits, reads the new state and
is refused, so the supplier's current account moves once. On Postgres, for its locks. Invented data."""

from __future__ import annotations

import threading
import time
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models.cc_proveedor_movimiento import CCProveedorMovimiento
from app.models.compra_evento import CompraEvento
from app.models.pedido_compra import PedidoCompra
from app.services import pedidos_service
from tests.integration.test_eliminar_compra_relacionados_postgres import _pedido, db, pg  # noqa: F401 - fixtures, by name

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize(
    ("estado", "accion", "final"),
    [("aprobado", "cancelar_aprobado", "cancelado"), ("pendiente_aprobacion", "aprobar", "aprobado")],
)
def test_the_same_step_twice_at_once_moves_the_account_once(db: Session, pg: Engine, estado, accion, final) -> None:  # noqa: F811
    pedido_id = _pedido(db)
    db.get(PedidoCompra, pedido_id).estado = estado
    db.commit()
    refused: list[HTTPException] = []

    def second() -> None:
        with sessionmaker(bind=pg)() as other:
            assert other.get(PedidoCompra, pedido_id).estado == estado  # read before the first one commits
            started.set()
            try:
                pedidos_service.transicionar(other, pedido_id=pedido_id, accion=accion, user_id=1, motivo="dos veces")
                other.commit()
            except HTTPException as exc:
                refused.append(exc)

    started = threading.Event()
    pedidos_service.transicionar(db, pedido_id=pedido_id, accion=accion, user_id=1, motivo="una vez")
    thread = threading.Thread(target=second)
    thread.start()
    assert started.wait(10)
    time.sleep(0.5)  # it reaches the lock
    db.commit()
    thread.join(20)

    assert not thread.is_alive()
    assert [e.status_code for e in refused] == [400]
    db.expire_all()
    assert db.get(PedidoCompra, pedido_id).estado == final
    movimientos = db.query(CCProveedorMovimiento.monto).filter(CCProveedorMovimiento.origen_id == pedido_id).all()
    assert [Decimal(m) for (m,) in movimientos] == [Decimal("100")]
    assert db.query(CompraEvento.id).filter(CompraEvento.entidad_id == pedido_id).count() == 1
