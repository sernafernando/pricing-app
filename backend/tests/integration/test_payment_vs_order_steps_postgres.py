"""Paying a purchase order while someone cancels or corrects it: they take turns, so no money lands on an order that is
no longer there and no payment is reversed twice. On Postgres, for its locks. Invented data."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Callable

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.caja import Caja
from app.models.cheque import Cheque
from app.models.imputacion import Imputacion
from app.models.nota_credito_local import NotaCreditoLocal
from app.models.orden_pago import OrdenPago
from app.models.pedido_compra import PedidoCompra
from app.models.proveedor import Proveedor
from app.services import imputaciones_service, ordenes_pago_service, pedidos_service
from tests.integration.test_eliminar_compra_relacionados_postgres import db, pg  # noqa: F401 - fixtures, by name
from tests.integration.test_order_transition_once_postgres import (  # noqa: F401 - `_numbers` is a fixture
    _at_once,
    _cancel,
    _correct,
    _numbers,
    _order,
)

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module", autouse=True)
def _whole_tables(pg: Engine, _numbers: None) -> None:  # noqa: F811
    """The columns that the borrowed schema leaves out of the tables a payment reads."""
    with pg.begin() as conn:
        for table in (Proveedor.__table__, Caja.__table__, Cheque.__table__):
            for column in table.columns:
                kind = column.type.compile(conn.dialect)
                conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN IF NOT EXISTS {column.name} {kind}"))
        conn.execute(text("UPDATE cajas SET moneda = 'ARS', empresa_id = 1"))
        conn.execute(text("UPDATE proveedores SET nombre = 'Proveedor Demo'"))
    NotaCreditoLocal.__table__.create(pg, checkfirst=True)


@pytest.fixture(autouse=True)
def _no_cash_box(monkeypatch: pytest.MonkeyPatch) -> None:
    """The cash box has its own tests: here, only what the payment does to the order."""
    monkeypatch.setattr(ordenes_pago_service, "_registrar_egreso_en_fuente", lambda *a, **k: (None, None))


def _payment_order(db: Session, pedido_id: int | None, amount: int = 100, number: int = 7) -> int:  # noqa: F811
    op = OrdenPago(
        numero=f"OP-01-2026-0000{number}",
        empresa_id=1,
        proveedor_id=1,
        moneda="ARS",
        monto_total=Decimal(amount),
        modo_imputacion="especifica" if pedido_id else "a_cuenta",
        estado="pendiente",
        creado_por_id=1,
    )
    db.add(op)
    db.flush()
    if pedido_id:
        ordenes_pago_service._registrar_evento(
            db,
            op_id=op.id,
            tipo=ordenes_pago_service.EVENTO_ITEMS_REGISTRADOS,
            usuario_id=1,
            payload={"items": [{"tipo": "pedido_compra", "id": pedido_id, "monto": str(amount)}]},
        )
    db.commit()
    return int(op.id)


def _pay(op_id: int) -> Callable[[Session, int], None]:
    def step(s: Session, _: int) -> None:
        ordenes_pago_service.ejecutar_pago(
            s, orden_pago_id=op_id, caja_id=1, fecha_pago_real=date(2026, 12, 23), user_id=1
        )
        s.execute(text("UPDATE ordenes_pago SET caja_id = NULL WHERE id = :id"), {"id": op_id})  # nothing went out

    return step


def _paid(db: Session, pedido_id: int) -> int:  # noqa: F811
    op_id = _payment_order(db, pedido_id)
    _pay(op_id)(db, pedido_id)
    db.commit()
    db.expire_all()
    return op_id


def _void(op_id: int) -> Callable[[Session, int], None]:
    return lambda s, _: ordenes_pago_service.anular(s, orden_pago_id=op_id, motivo="no iba", user_id=1) and None


def _statuses(refused: list[Exception]) -> list[object]:
    return [getattr(e, "status_code", e) for e in refused]


def _on(db: Session, pedido_id: int) -> list[bool]:  # noqa: F811
    """What was put on the order, in order: False a payment, True its reversal."""
    rows = db.query(Imputacion.es_reversal).filter(
        Imputacion.destino_tipo == "pedido_compra", Imputacion.destino_id == pedido_id
    )
    return [r for (r,) in rows.order_by(Imputacion.id)]


def _clone(db: Session, pedido_id: int) -> PedidoCompra:  # noqa: F811
    return db.query(PedidoCompra).filter(PedidoCompra.corregido_desde_id == pedido_id).one()


@pytest.mark.parametrize("gone", [_cancel, _correct])
def test_an_order_taken_away_meanwhile_is_not_paid(db: Session, pg: Engine, gone: Callable) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    op_id = _payment_order(db, pedido_id)

    refused = _at_once(db, pg, pedido_id, gone, _pay(op_id))

    assert _statuses(refused) == [409]
    assert "está cancelado" in refused[0].detail
    assert (db.get(PedidoCompra, pedido_id).estado, _on(db, pedido_id)) == ("cancelado", [])
    assert db.get(OrdenPago, op_id).estado == "pendiente"


def test_an_order_paid_meanwhile_is_not_cancelled(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")

    refused = _at_once(db, pg, pedido_id, _pay(_payment_order(db, pedido_id)), _cancel)

    assert _statuses(refused) == [400]
    assert (db.get(PedidoCompra, pedido_id).estado, _on(db, pedido_id)) == ("pagado", [False])


def test_an_order_paid_meanwhile_takes_its_payment_to_the_corrected_one(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")

    assert _at_once(db, pg, pedido_id, _pay(_payment_order(db, pedido_id)), _correct) == []

    clone = _clone(db, pedido_id)
    assert (_on(db, pedido_id), _on(db, clone.id), clone.estado) == ([False, True], [False], "pagado")


def test_two_payments_at_once_leave_the_order_paid(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    one, other = (_payment_order(db, pedido_id, 50, number) for number in (7, 8))

    assert _at_once(db, pg, pedido_id, _pay(one), _pay(other)) == []

    assert db.get(PedidoCompra, pedido_id).estado == "pagado"


def _undo_one(s: Session, pedido_id: int) -> None:
    imputacion = s.query(Imputacion).filter(Imputacion.destino_id == pedido_id).order_by(Imputacion.id).first()
    imputaciones_service.desimputar(s, imputacion_id=imputacion.id, user_id=1)


@pytest.mark.parametrize("first_corrects", [True, False])
@pytest.mark.parametrize("undo", ["payment", "allocation"])
def test_a_payment_undone_while_its_order_is_corrected_is_reversed_once(
    db: Session,  # noqa: F811
    pg: Engine,  # noqa: F811
    undo: str,
    first_corrects: bool,
) -> None:
    pedido_id = _order(db, "aprobado")
    op_id = _paid(db, pedido_id)
    undoing = _void(op_id) if undo == "payment" else _undo_one

    refused = _at_once(db, pg, pedido_id, *((_correct, undoing) if first_corrects else (undoing, _correct)))

    # What the correction already moved is not undone again: it is on the new order now, and is undone from there.
    assert _statuses(refused) == ([409] if first_corrects else [])
    clone = _clone(db, pedido_id)
    assert _on(db, pedido_id) == [False, True]
    assert clone.estado == ("pagado" if first_corrects else "aprobado")
    assert db.get(PedidoCompra, pedido_id).estado == "cancelado"


def test_an_allocation_undone_while_the_corrected_order_is_approved_is_reversed_once(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    _paid(db, pedido_id)
    pedidos_service.corregir_pedido(
        db, pedido_original_id=pedido_id, cambios={"monto": Decimal("90")}, motivo_correccion="precio", user_id=1
    )
    db.commit()
    clone_id = _clone(db, pedido_id).id

    def approve(s: Session, _: int) -> None:
        pedidos_service.transicionar(s, pedido_id=clone_id, accion="aprobar", user_id=1)

    assert _statuses(_at_once(db, pg, pedido_id, _undo_one, approve)) == []

    assert (_on(db, pedido_id), _on(db, clone_id)) == ([False, True], [])


def test_undoing_an_allocation_twice_is_refused(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    _paid(db, pedido_id)

    assert _statuses(_at_once(db, pg, pedido_id, _undo_one, _undo_one)) == [409]

    assert _on(db, pedido_id) == [False, True]


def _on_account(db: Session) -> tuple[int, int]:  # noqa: F811
    """A paid payment order whose whole amount is on account: no purchase order whose turn to wait for."""
    op_id = _payment_order(db, None)
    imputaciones_service.distribuir_fifo(db, orden_pago_id=op_id, user_id=1)
    db.get(OrdenPago, op_id).estado = "pagado"
    db.commit()
    return op_id, int(db.query(Imputacion.id).filter(Imputacion.origen_id == op_id).scalar())


def _undo(imputacion_id: int) -> Callable[[Session, int], None]:
    return lambda s, _: imputaciones_service.desimputar(s, imputacion_id=imputacion_id, user_id=1) and None


def _move(imputacion_id: int, order_id: int) -> Callable[[Session, int], None]:
    def step(s: Session, _: int) -> None:
        imputaciones_service.reimputar(
            s,
            imputacion_id=imputacion_id,
            nuevo_destino_tipo="pedido_compra",
            nuevo_destino_id=order_id,
            user_id=1,
        )

    return step


@pytest.mark.parametrize(
    ("first", "second", "status"),
    [("undo", "undo", 409), ("undo", "void", 409), ("void", "undo", 409), ("move", "undo", 409), ("undo", "move", 400)],
)
def test_money_on_account_is_taken_off_once(
    db: Session,  # noqa: F811
    pg: Engine,  # noqa: F811
    first: str,
    second: str,
    status: int,
) -> None:
    op_id, imputacion_id = _on_account(db)
    pedido_id = _order(db, "aprobado")
    steps = {"undo": _undo(imputacion_id), "void": _void(op_id), "move": _move(imputacion_id, pedido_id)}

    refused = _at_once(db, pg, pedido_id, steps[first], steps[second])

    assert _statuses(refused) == [status]
    reversals = db.query(Imputacion.id).filter(Imputacion.origen_id == op_id, Imputacion.es_reversal.is_(True))
    assert reversals.count() == 1


def test_money_on_account_is_moved_to_one_order(db: Session, pg: Engine) -> None:  # noqa: F811
    _, imputacion_id = _on_account(db)
    one, other = _order(db, "aprobado"), _order_number(db, "P-01-2026-00435")

    refused = _at_once(db, pg, one, _move(imputacion_id, one), _move(imputacion_id, other))

    assert _statuses(refused) == [400]
    assert (_on(db, one), _on(db, other)) == ([False], [])


def test_voiding_the_payment_of_an_order_being_corrected_does_not_bring_it_back(db: Session) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    op_id = _paid(db, pedido_id)
    pedidos_service.corregir_pedido(
        db, pedido_original_id=pedido_id, cambios={"monto": Decimal("90")}, motivo_correccion="precio", user_id=1
    )
    db.commit()

    _void(op_id)(db, pedido_id)
    db.commit()

    assert (_on(db, pedido_id), db.get(PedidoCompra, pedido_id).estado) == ([False, True], "cancelado")


def test_nothing_is_moved_to_a_cancelled_order(db: Session, pg: Engine) -> None:  # noqa: F811
    paid = _order(db, "aprobado")
    _paid(db, paid)
    pedido_id = _order_number(db, "P-01-2026-00435")

    def move(s: Session, order_id: int) -> None:
        imputacion = s.query(Imputacion).filter(Imputacion.destino_id == paid).one()
        imputaciones_service.reimputar(
            s,
            imputacion_id=imputacion.id,
            nuevo_destino_tipo="pedido_compra",
            nuevo_destino_id=order_id,
            user_id=1,
        )

    assert _statuses(_at_once(db, pg, pedido_id, _cancel, move)) == [409]

    assert (_on(db, pedido_id), _on(db, paid)) == ([], [False])


def _order_number(db: Session, number: str) -> int:  # noqa: F811
    pedido = PedidoCompra(
        numero=number,
        empresa_id=1,
        proveedor_id=1,
        moneda="ARS",
        monto=Decimal("100"),
        estado="aprobado",
        creado_por_id=1,
    )
    db.add(pedido)
    db.commit()
    return int(pedido.id)


def test_money_on_account_is_not_shared_out_to_a_cancelled_order(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    op_id = _payment_order(db, None)

    def share_out(s: Session, _: int) -> None:
        imputaciones_service.distribuir_fifo(s, orden_pago_id=op_id, user_id=1)

    assert _at_once(db, pg, pedido_id, _cancel, share_out) == []

    put = db.query(Imputacion.destino_tipo).filter(Imputacion.origen_id == op_id)
    assert [t for (t,) in put] == ["saldo"]


def test_a_credit_note_is_not_put_on_an_order_cancelled_meanwhile(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    nc = NotaCreditoLocal(
        numero="NC-01-2026-00001",
        empresa_id=1,
        proveedor_id=1,
        moneda="ARS",
        monto=Decimal("40"),
        fecha_emision=date(2026, 12, 23),
        motivo="demo",
        estado="aprobado",
        creado_por_id=1,
    )
    db.add(nc)
    db.commit()
    nc_id = int(nc.id)

    def pay_with_note(s: Session, order_id: int) -> None:
        ordenes_pago_service.crear(
            s,
            proveedor_id=1,
            empresa_id=1,
            moneda="ARS",
            monto_total=Decimal("60"),
            modo_imputacion="especifica",
            items=[{"tipo": "pedido_compra", "id": order_id, "monto": "60"}],
            creado_por_id=1,
            confirmar_duplicado=True,
            ncs_aplicadas=[{"nc_id": nc_id, "monto": "40"}],
        )

    assert _statuses(_at_once(db, pg, pedido_id, _cancel, pay_with_note)) == [422]

    assert (_on(db, pedido_id), db.query(OrdenPago).count()) == ([], 0)


def test_a_payment_order_paid_while_it_is_voided_starts_over(db: Session, pg: Engine) -> None:  # noqa: F811
    """Voiding did not know that order when it asked for the turns."""
    pedido_id = _order(db, "aprobado")
    op_id = _payment_order(db, pedido_id)

    refused = _at_once(db, pg, pedido_id, _pay(op_id), _void(op_id))

    assert (_statuses(refused), "Reintentá" in refused[0].detail) == ([409], True)
    assert (db.get(OrdenPago, op_id).estado, _on(db, pedido_id)) == ("pagado", [False])


def test_an_order_approved_while_money_is_shared_out_waits_for_the_next_time(
    db: Session,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pedido_id = _order(db, "pendiente_aprobacion")
    op_id = _payment_order(db, None)

    def approved_meanwhile(s: Session, _: object) -> None:
        s.get(PedidoCompra, pedido_id).estado = "aprobado"
        s.flush()

    monkeypatch.setattr(pedidos_service, "take_payment_turn", approved_meanwhile)
    imputaciones_service.distribuir_fifo(db, orden_pago_id=op_id, user_id=1)
    db.commit()

    assert _on(db, pedido_id) == []


def test_a_payment_order_edited_while_it_is_paid_is_read_again(
    db: Session,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It waited for the orders it had; with others in it now, it starts over instead of paying without their turn."""
    pedido_id = _order(db, "aprobado")
    op_id = _payment_order(db, pedido_id)
    answers = iter([[], [{"tipo": "pedido_compra", "id": pedido_id, "monto": "100"}]])
    monkeypatch.setattr(ordenes_pago_service, "_leer_items_de_op", lambda *a: next(answers))

    with pytest.raises(HTTPException) as refused:
        _pay(op_id)(db, pedido_id)

    assert (refused.value.status_code, "Reintentá" in refused.value.detail) == (409, True)


def _share(op_id: int) -> Callable[[Session, int], None]:
    return lambda s, _: imputaciones_service.distribuir_fifo(s, orden_pago_id=op_id, user_id=1) and None


def _allocated(db: Session, op_id: int) -> Decimal:  # noqa: F811
    rows = db.query(Imputacion.monto_origen, Imputacion.es_reversal).filter(Imputacion.origen_id == op_id)
    return sum((-m if back else m for m, back in rows), Decimal("0"))


def test_a_second_click_shares_nothing_out(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id, op_id = _order(db, "aprobado"), _payment_order(db, None, 150)

    refused = _at_once(db, pg, pedido_id, _share(op_id), _share(op_id))

    assert (_statuses(refused), "ya está distribuida" in refused[0].detail) == ([409], True)
    assert (_on(db, pedido_id), _allocated(db, op_id)) == ([False], 150)


def test_without_orders_a_second_click_waits_too(db: Session, pg: Engine) -> None:  # noqa: F811
    op_id = _payment_order(db, None)

    refused = _at_once(db, pg, _order(db, "borrador"), _share(op_id), _share(op_id))

    assert (_statuses(refused), _allocated(db, op_id)) == ([409], 100)


def test_what_was_undone_can_be_shared_out_again(db: Session) -> None:  # noqa: F811
    op_id = _payment_order(db, None, 150)
    pedido_id = _order(db, "aprobado")
    _share(op_id)(db, 0)
    _undo_one(db, pedido_id)

    _share(op_id)(db, 0)
    db.commit()

    assert (_on(db, pedido_id), _allocated(db, op_id)) == ([False, True, False], 150)


@pytest.mark.parametrize("state", ["pagado", "cancelado", "anulado"])
def test_only_a_pending_payment_order_is_shared_out(db: Session, state: str) -> None:  # noqa: F811
    op_id = _payment_order(db, None)
    db.get(OrdenPago, op_id).estado = state
    db.commit()

    with pytest.raises(HTTPException) as refused:
        _share(op_id)(db, 0)

    assert (refused.value.status_code, _allocated(db, op_id)) == (409, 0)


def _shared_or_paid(db: Session) -> tuple[int, int]:  # noqa: F811
    pedido_id = _order(db, "aprobado")
    op_id = _payment_order(db, pedido_id, 40)
    db.get(OrdenPago, op_id).modo_imputacion = "mixta"
    db.commit()
    return pedido_id, op_id


def test_a_shared_out_payment_order_is_paid_only_after_undoing_it(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id, op_id = _shared_or_paid(db)

    refused = _at_once(db, pg, pedido_id, _share(op_id), _pay(op_id))

    assert (_statuses(refused), "ya está distribuida" in refused[0].detail) == ([409], True)
    assert (db.get(OrdenPago, op_id).estado, _allocated(db, op_id)) == ("pendiente", 40)

    _undo_one(db, pedido_id)
    _pay(op_id)(db, pedido_id)
    db.commit()
    assert (db.get(OrdenPago, op_id).estado, _allocated(db, op_id)) == ("pagado", 40)


def test_a_payment_order_paid_meanwhile_is_not_shared_out(db: Session, pg: Engine) -> None:  # noqa: F811
    pedido_id, op_id = _shared_or_paid(db)

    refused = _at_once(db, pg, pedido_id, _pay(op_id), _share(op_id))

    assert (_statuses(refused), _allocated(db, op_id)) == ([409], 40)


def test_a_payment_order_with_part_still_shared_out_is_not_paid(db: Session) -> None:  # noqa: F811
    op_id, pedido_id = _payment_order(db, None, 150), _order(db, "aprobado")
    _share(op_id)(db, 0)
    _undo_one(db, pedido_id)  # the 50 on account stay
    db.commit()

    with pytest.raises(HTTPException) as refused:
        _pay(op_id)(db, pedido_id)

    assert (refused.value.status_code, "ya está distribuida" in refused.value.detail) == (409, True)
    assert _allocated(db, op_id) == 50


def _drop(op_id: int) -> Callable[[Session, int], None]:
    """Cancel a payment order that was never paid."""
    return lambda s, _: ordenes_pago_service.cancelar_pendiente(s, op_id=op_id, motivo="no va", user_id=1) and None


def test_cancelling_a_shared_out_payment_order_gives_everything_back(db: Session) -> None:  # noqa: F811
    op_id, pedido_id = _payment_order(db, None, 150), _order(db, "aprobado")
    before = db.execute(text("SELECT coalesce(max(id), 0) FROM cc_proveedor_movimientos")).scalar_one()
    _share(op_id)(db, 0)
    db.commit()

    _drop(op_id)(db, 0)
    db.commit()

    assert (db.get(OrdenPago, op_id).estado, _allocated(db, op_id)) == ("cancelado", 0)
    assert (_on(db, pedido_id), db.get(PedidoCompra, pedido_id).estado) == ([False, True], "aprobado")
    event = text("SELECT payload FROM compras_eventos WHERE entidad_id = :op AND tipo = :tipo ORDER BY id DESC LIMIT 1")
    told = db.execute(event, {"op": op_id, "tipo": ordenes_pago_service.EVENTO_OP_CANCELADA_PENDIENTE}).scalar_one()
    assert (told["pedidos_afectados"], len(told["imputaciones_revertidas"])) == ([pedido_id], 2)
    moved = text("SELECT tipo, sum(monto) FROM cc_proveedor_movimientos WHERE id > :before GROUP BY tipo")
    account = db.execute(moved, {"before": before}).all()
    assert dict(map(tuple, account)) == {"haber": 150, "debe": 150}


def test_a_payment_order_is_not_cancelled_when_its_money_cannot_be_given_back(
    db: Session,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    op_id, _ = _payment_order(db, None, 150), _order(db, "aprobado")
    _share(op_id)(db, 0)
    db.commit()
    undo, done = imputaciones_service.desimputar, []

    def fails_on_the_second(*args: object, **kwargs: object) -> object:
        if done:
            raise RuntimeError("boom")
        done.append(1)
        return undo(*args, **kwargs)

    monkeypatch.setattr(imputaciones_service, "desimputar", fails_on_the_second)
    with pytest.raises(RuntimeError):
        _drop(op_id)(db, 0)
    db.rollback()

    assert (db.get(OrdenPago, op_id).estado, _allocated(db, op_id)) == ("pendiente", 150)


@pytest.mark.parametrize("first", ["share", "drop", "undo"])
def test_cancelling_a_payment_order_waits_for_whoever_moves_its_money(
    db: Session,  # noqa: F811
    pg: Engine,  # noqa: F811
    first: str,
) -> None:
    op_id, pedido_id = _payment_order(db, None, 150), _order(db, "aprobado")
    if first == "undo":
        _share(op_id)(db, 0)
        db.commit()
    steps = {
        "share": (_share(op_id), _drop(op_id)),
        "drop": (_drop(op_id), _share(op_id)),
        "undo": (_undo_one, _drop(op_id)),
    }

    refused = _at_once(db, pg, pedido_id, *steps[first])

    # Shared out meanwhile: it did not have those orders' turn, so it asks to retry.
    expected = {"share": ([409], "pendiente", 150), "drop": ([409], "cancelado", 0), "undo": ([], "cancelado", 0)}
    assert (_statuses(refused), db.get(OrdenPago, op_id).estado, _allocated(db, op_id)) == expected[first]
