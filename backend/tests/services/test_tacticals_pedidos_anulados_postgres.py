"""A tactical's invoice lines take no cancelled or rejected Compras operation (owner 23/12: "en sellin te deja aplicar
sellins a pedidos anulados o rechazados"): the load, the full edit and the approval are refused naming every one, with
nothing saved, and a total that waits for its invoice stays waiting. A live line left on
an operation cancelled later (written here straight to the table; Compras voids it, `test_order_sell_ins_postgres.py`)
does not block editing the rest of the tactical. Invented data, the world of `test_tacticals_postgres.py`."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from app.services import tacticals as service
from tests.services.sell_in import _bono_world as bw
from tests.services.test_tacticals_aprobacion_postgres import APROBADOR, db, engine  # noqa: F401 - fixtures, by name
from tests.services.test_tacticals_postgres import USUARIO, _contar, _sql, _tactical

pytestmark = pytest.mark.postgres

FECHA = date(2026, 10, 10)
MODOS = pytest.mark.parametrize("modo", ["por_unidad", "monto_total"])


def _linea(pedido: int, modo: str = "por_unidad", valor: str = "20") -> dict:
    return {"alcance": "factura", "pedido_compra_id": pedido, "modo_monto": modo, "valor": valor}


def _sell_in(*lineas: dict, **cabecera):
    return _tactical("sell_in", list(lineas), fecha_desde=None, fecha_hasta=None, **cabecera)


def _estado(engine, tactical_id: int) -> str:  # noqa: F811
    return _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical_id}")[0][0]


def test_a_load_names_every_one_and_saves_nothing(db, engine) -> None:  # noqa: F811
    vivo = bw.pedido(engine, {2964: 10}, FECHA)
    cancelado = bw.pedido(engine, {2964: 10}, FECHA, estado="cancelado")
    rechazado = bw.pedido(engine, {2964: 10}, None, estado="rechazado")

    with pytest.raises(service.TacticalError) as error:
        service.crear(db, _sell_in(_linea(vivo), _linea(cancelado), _linea(rechazado, "monto_total")), USUARIO)

    assert str(error.value) == (
        f"Estos pedidos no pueden llevar sell in: OC-{cancelado} (cancelado), OC-{rechazado} (rechazado)"
    )
    for tabla in ("tacticals", "sell_in_bonos_marca", "sell_in_compras", "tactical_facturas_pendientes"):
        assert _contar(engine, tabla) == 0


@MODOS
def test_a_full_edit_cannot_bring_one_in(db, engine, modo) -> None:  # noqa: F811
    vivo = bw.pedido(engine, {2964: 10}, FECHA)
    cancelado = bw.pedido(engine, {2964: 10}, FECHA, estado="cancelado")
    tactical_id = service.crear(db, _sell_in(_linea(vivo)), USUARIO).id

    with pytest.raises(service.TacticalError, match=f"OC-{cancelado} está cancelado"):
        service.reemplazar(db, tactical_id, _sell_in(_linea(vivo), _linea(cancelado, modo)), USUARIO)

    lineas = service.serializar(db, [db.get(service.Tactical, tactical_id)])[0]["lineas"]
    assert [linea["pedido_compra_id"] for linea in lineas] == [vivo]


@MODOS
def test_a_line_cancelled_later_does_not_block_editing_the_rest(db, engine, modo) -> None:  # noqa: F811
    uno, otro = (bw.pedido(engine, {2964: 10}, FECHA) for _ in range(2))
    tactical_id = service.crear(db, _sell_in(_linea(uno, modo), _linea(otro)), USUARIO).id
    bw.update_pedido(engine, uno, estado="cancelado")

    # Its own amount too: an invoice total is then loaded again on the same operation.
    service.reemplazar(db, tactical_id, _sell_in(_linea(uno, modo, "30"), _linea(otro, valor="7")), USUARIO)

    lineas = service.serializar(db, [db.get(service.Tactical, tactical_id)])[0]["lineas"]
    assert sorted((linea["pedido_compra_id"], int(linea["valor"])) for linea in lineas) == sorted(
        [(uno, 30), (otro, 7)]
    )


@pytest.mark.parametrize(("modo", "fecha"), [("por_unidad", FECHA), ("monto_total", FECHA), ("monto_total", None)])
def test_the_approval_is_refused_whole(db, engine, modo, fecha) -> None:  # noqa: F811
    vivo = bw.pedido(engine, {2964: 10}, FECHA)
    pedido = bw.pedido(engine, {2964: 10}, fecha)
    tactical_id = service.crear(db, _sell_in(_linea(vivo), _linea(pedido, modo)), USUARIO).id
    bw.update_pedido(engine, pedido, estado="rechazado")

    with pytest.raises(service.TacticalError, match=f"El pedido OC-{pedido} está rechazado: no puede llevar sell in"):
        service.aprobar(db, tactical_id, APROBADOR)

    assert _estado(engine, tactical_id) == "pendiente"
    assert {r[0] for r in _sql(engine, "SELECT estado FROM sell_in_bonos_marca")} == {"pendiente"}
    bw.update_pedido(engine, pedido, estado="aprobado")  # reopened and approved again
    assert service.aprobar(db, tactical_id, APROBADOR).estado == "activo"


@pytest.mark.parametrize(("modo", "fecha"), [("por_unidad", FECHA), ("monto_total", FECHA), ("monto_total", None)])
def test_an_edited_tactical_is_approved_again_once_the_line_is_out(db, engine, modo, fecha) -> None:  # noqa: F811
    vivo = bw.pedido(engine, {2964: 10}, FECHA)
    pedido = bw.pedido(engine, {2964: 10}, fecha)
    tactical_id = service.crear(db, _sell_in(_linea(vivo), _linea(pedido, modo)), USUARIO).id
    service.aprobar(db, tactical_id, APROBADOR)
    bw.update_pedido(engine, pedido, estado="cancelado")

    service.reemplazar(db, tactical_id, _sell_in(_linea(vivo, valor="7"), _linea(pedido, modo)), USUARIO)
    assert _estado(engine, tactical_id) == "pendiente"  # a money change
    with pytest.raises(service.TacticalError, match=f"OC-{pedido} está cancelado"):
        service.aprobar(db, tactical_id, APROBADOR)

    service.reemplazar(db, tactical_id, _sell_in(_linea(vivo, valor="7")), USUARIO)
    assert service.aprobar(db, tactical_id, APROBADOR).estado == "activo"


def test_a_waiting_total_does_not_apply_while_its_operation_is_out(db, engine) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {2964: 10}, None)
    tactical_id = service.crear(db, _sell_in(_linea(pedido, "monto_total", "15000")), USUARIO).id
    service.aprobar(db, tactical_id, APROBADOR)
    bw.update_pedido(engine, pedido, estado="rechazado", fecha_factura=FECHA)

    assert service.aplicar_facturas_pendientes(db, [pedido]) == 0
    db.commit()
    assert _contar(engine, "sell_in_compras") == 0
    assert _sql(engine, "SELECT estado FROM tactical_facturas_pendientes")[0][0] == "pendiente"

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM sell_in_bono_dirty"))
    bw.update_pedido(engine, pedido, estado="aprobado")
    assert _sql(engine, "SELECT tipo, ref FROM sell_in_bono_dirty") == [("pedido", pedido)]  # the worker is told
    assert service.aplicar_facturas_pendientes(db, [pedido]) == 1
