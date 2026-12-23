"""Two people taking a step on the same purchase order at once: the second one waits, reads what the first one left and
is refused, so the supplier's current account moves once. On Postgres, for its locks. Invented data."""

from __future__ import annotations

import threading
import time
from decimal import Decimal
from typing import Callable, Iterator

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.cc_proveedor_movimiento import CCProveedorMovimiento
from app.models.compra_evento import CompraEvento
from app.models.notificacion import Notificacion
from app.models.numeracion_contador import NumeracionContador
from app.models.orden_pago import OrdenPago
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_linea_facturada import PedidoCompraLineaFacturada
from app.models.pedido_compra_linea_facturada_ct import PedidoCompraLineaFacturadaCt
from app.models.tipo_cambio import TipoCambio
from app.models.usuario import Usuario
from app.services import ncs_locales_service, numeracion_service, pedidos_service, recepcion_service
from app.services.sell_in import order_sell_ins
from tests.integration.test_eliminar_compra_relacionados_postgres import _pedido, db, pg  # noqa: F401 - fixtures, by name

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module", autouse=True)
def _numbers(pg: Engine) -> None:  # noqa: F811
    """What these steps also touch. The numbers are already in use: the first one of the year would clash by itself."""
    for model in (
        NumeracionContador,
        TipoCambio,
        PedidoCompraLineaFacturada,
        PedidoCompraLineaFacturadaCt,
        Notificacion,
    ):
        model.__table__.create(pg, checkfirst=True)
    with pg.begin() as conn:
        conn.execute(text("ALTER TABLE proveedores ADD COLUMN supp_id INTEGER DEFAULT 1"))
    with sessionmaker(bind=pg)() as session:
        for tipo in ("pedido", "orden_pago"):
            numeracion_service.generar_siguiente_numero(session, tipo=tipo, empresa_id=1)
        session.commit()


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


def _order(db: Session, estado: str) -> int:  # noqa: F811
    pedido_id = _pedido(db)
    db.get(PedidoCompra, pedido_id).estado = estado
    db.commit()
    return pedido_id


def _at_once(db: Session, pg: Engine, pedido_id: int, first: Callable, second: Callable) -> list[Exception]:  # noqa: F811
    """`second` starts with the order already read, while `first` has not committed. What it was refused with."""
    refused: list[Exception] = []
    started = threading.Event()

    def run() -> None:
        with sessionmaker(bind=pg)() as other:
            other.get(PedidoCompra, pedido_id)
            started.set()
            try:
                second(other, pedido_id)
                other.commit()
            except Exception as exc:  # noqa: BLE001 - the test looks at it
                refused.append(exc)

    first(db, pedido_id)
    thread = threading.Thread(target=run)
    thread.start()
    assert started.wait(10)
    time.sleep(0.5)  # it reaches the lock
    db.commit()
    thread.join(20)
    assert not thread.is_alive()
    db.expire_all()
    return refused


def _cancel(s: Session, pedido_id: int) -> None:
    pedidos_service.transicionar(s, pedido_id=pedido_id, accion="cancelar_aprobado", user_id=1, motivo="no va")


def _correct(s: Session, pedido_id: int) -> None:
    pedidos_service.corregir_pedido(
        s, pedido_original_id=pedido_id, cambios={"observaciones": "otra"}, motivo_correccion="corrige", user_id=1
    )


def _mark(s: Session, pedido_id: int) -> None:
    pedidos_service.marcar_cuenta_corriente(s, pedido_id=pedido_id, user_id=1)


def _unmark(s: Session, pedido_id: int) -> None:
    pedidos_service.revertir_cuenta_corriente(s, pedido_id=pedido_id, motivo="no iba", user_id=1)


def _arrive(s: Session, pedido_id: int) -> None:
    recepcion_service.confirmar_pedido_sin_oc(
        s, s.get(PedidoCompra, pedido_id), s.get(Usuario, 1), recepcion_service.ConfirmarPedidoRequest(completo=True)
    )


def _set_rate(s: Session, pedido_id: int) -> None:
    pedidos_service.actualizar_tipo_cambio_manual(
        s, pedido_id=pedido_id, tipo_cambio=Decimal("1100"), motivo="ajuste", user_id=1
    )


def _edit(s: Session, pedido_id: int) -> None:
    pedidos_service.editar_pedido(s, pedido_id=pedido_id, user_id=1, monto=Decimal("900"))


def _send(s: Session, pedido_id: int) -> None:
    pedidos_service.transicionar(s, pedido_id=pedido_id, accion="enviar_aprobacion", user_id=1)


def _reversals(db: Session, pedido_id: int) -> list[Decimal]:  # noqa: F811
    filas = db.query(CCProveedorMovimiento.monto).filter(CCProveedorMovimiento.origen_id == pedido_id)
    return [Decimal(m) for (m,) in filas]


@pytest.mark.parametrize(
    ("first", "second", "status", "clones"),
    [(_correct, _cancel, 400, 1), (_cancel, _correct, 409, 0), (_correct, _correct, 409, 1)],
)
def test_an_order_corrected_while_someone_takes_it_away_is_reversed_once(
    db: Session,  # noqa: F811
    pg: Engine,  # noqa: F811
    first: Callable,
    second: Callable,
    status: int,
    clones: int,
) -> None:
    pedido_id = _order(db, "aprobado")

    refused = _at_once(db, pg, pedido_id, first, second)

    assert [getattr(e, "status_code", e) for e in refused] == [status]
    assert _reversals(db, pedido_id) == [Decimal("100")]
    assert db.query(PedidoCompra.id).filter(PedidoCompra.corregido_desde_id == pedido_id).count() == clones
    assert db.get(PedidoCompra, pedido_id).estado == "cancelado"


@pytest.mark.parametrize(
    ("first", "second", "status", "final", "ordenes"),
    [
        (_mark, _mark, 409, "en_cuenta_corriente", ["pendiente"]),
        (_mark, _cancel, 400, "en_cuenta_corriente", ["pendiente"]),
        (_cancel, _mark, 409, "cancelado", []),
        (_mark, _correct, 409, "en_cuenta_corriente", ["pendiente"]),
    ],
)
def test_an_order_marked_while_someone_else_takes_a_step_has_one_payment_order_or_none(
    db: Session,  # noqa: F811
    pg: Engine,  # noqa: F811
    first: Callable,
    second: Callable,
    status: int,
    final: str,
    ordenes: list[str],
) -> None:
    pedido_id = _order(db, "aprobado")

    refused = _at_once(db, pg, pedido_id, first, second)

    assert [getattr(e, "status_code", e) for e in refused] == [status]
    assert db.get(PedidoCompra, pedido_id).estado == final
    assert [e for (e,) in db.query(OrdenPago.estado)] == ordenes


@pytest.mark.parametrize(
    ("first", "second", "final", "orden"),
    [
        (_unmark, _unmark, "aprobado", "cancelado"),
        (_unmark, _arrive, "aprobado", "cancelado"),
        (_arrive, _unmark, "recibido", "pendiente"),
    ],
)
def test_undoing_the_mark_takes_turns_with_itself_and_with_the_warehouse(
    db: Session,  # noqa: F811
    pg: Engine,  # noqa: F811
    first: Callable,
    second: Callable,
    final: str,
    orden: str,
) -> None:
    pedido_id = _order(db, "aprobado")
    _mark(db, pedido_id)
    db.commit()

    refused = _at_once(db, pg, pedido_id, first, second)

    assert [getattr(e, "status_code", e) for e in refused] == [409]
    assert db.get(PedidoCompra, pedido_id).estado == final
    assert [e for (e,) in db.query(OrdenPago.estado)] == [orden]


def test_undoing_the_mark_never_cancels_a_payment_order_paid_meanwhile(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    _mark(db, pedido_id)
    db.commit()

    def pay(s: Session, _: int) -> None:
        s.execute(text("UPDATE ordenes_pago SET estado = 'pagado'"))

    refused = _at_once(db, pg, pedido_id, pay, _unmark)

    assert [getattr(e, "status_code", e) for e in refused] == [409]
    assert db.get(PedidoCompra, pedido_id).estado == "en_cuenta_corriente"
    assert [e for (e,) in db.query(OrdenPago.estado)] == ["pagado"]


@pytest.mark.parametrize(
    ("estado", "first", "second", "moneda"),
    [("aprobado", _cancel, _set_rate, "USD"), ("borrador", _send, _edit, "ARS")],
)
def test_an_edit_reads_the_state_the_other_person_left(
    db: Session,  # noqa: F811
    pg: Engine,  # noqa: F811
    estado: str,
    first: Callable,
    second: Callable,
    moneda: str,
) -> None:
    pedido_id = _order(db, estado)
    db.get(PedidoCompra, pedido_id).moneda = moneda
    db.commit()

    refused = _at_once(db, pg, pedido_id, first, second)

    assert [getattr(e, "status_code", e) for e in refused] == [409]
    pedido = db.get(PedidoCompra, pedido_id)
    assert (pedido.monto, pedido.tipo_cambio_manual) == (Decimal("100"), None)


@pytest.fixture()
def seen(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Decimal]]:
    """The amount the exchange-rate variance and the invoice adjustment start from."""
    amounts: list[Decimal] = []

    def variance(_: Session, pedido: PedidoCompra) -> Decimal:
        amounts.append(Decimal(pedido.monto))
        return Decimal("0")

    def invoice(*, pedido: PedidoCompra, **_: object) -> None:
        amounts.append(Decimal(pedido.monto))
        raise HTTPException(status_code=409, detail="read")

    monkeypatch.setattr(pedidos_service, "calcular_varianza_tc", variance)
    monkeypatch.setattr(pedidos_service, "_buscar_ct_vigente_para_proveedor", lambda *a, **k: ("A-1", 250, 1))
    monkeypatch.setattr(pedidos_service, "_validar_moneda_factura_coincide", invoice)
    yield amounts


def _variance(s: Session, pedido_id: int) -> None:
    ncs_locales_service.resolver_varianza_tc(s, pedido_id=pedido_id, user_id=1)


def _adjust(s: Session, pedido_id: int) -> None:
    pedidos_service.ajustar_monto_con_factura(
        s, pedido_id=pedido_id, ct_transaction=1, nuevo_monto=Decimal("300"), motivo="factura", user_id=1
    )


@pytest.mark.parametrize("second", [_variance, _adjust])
def test_an_adjustment_starts_from_the_amount_the_other_person_left(
    db: Session,  # noqa: F811
    pg: Engine,  # noqa: F811
    seen: list[Decimal],
    second: Callable,
) -> None:
    pedido_id = _order(db, "aprobado")

    def first(s: Session, order_id: int) -> None:
        order_sell_ins.lock(s, order_id)
        s.get(PedidoCompra, order_id).monto = Decimal("250")
        s.flush()

    _at_once(db, pg, pedido_id, first, second)

    assert seen == [Decimal("250")]
