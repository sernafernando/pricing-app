"""Cancelling or rejecting a Compras operation voids its sell in and correcting it moves the sell in to the operation
that replaces it (owner 23/12: "Que anule el sell in"), `order_sell_ins` on Postgres with the live triggers. The
endpoints: `tests/routers/test_sell_in_pedidos_anulados.py`. Invented data, the world of `test_tacticals_postgres.py`."""

from __future__ import annotations

import threading
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.models.pedido_compra import PedidoCompra
from app.models.tactical import TacticalCobranza
from app.services import tacticals as service
from app.services.sell_in import bonos, order_sell_ins
from tests.services.sell_in import _bono_world as bw
from tests.services.test_tacticals_aprobacion_postgres import APROBADOR, db, engine  # noqa: F401 - fixtures, by name
from tests.services.test_tacticals_pedidos_anulados_postgres import _linea, _sell_in
from tests.services.test_tacticals_postgres import USUARIO, _sql

pytestmark = pytest.mark.postgres

FECHA = date(2026, 10, 10)
ITEM = 2964


def _cargar(db, *lineas: dict, aprobado: bool = True) -> int:  # noqa: F811
    tactical_id = service.crear(db, _sell_in(*lineas), USUARIO).id
    if aprobado:
        service.aprobar(db, tactical_id, APROBADOR)
    return tactical_id


def _correr(db, *pedidos: int) -> None:  # noqa: F811
    """What the `sell_in.bono` worker does with these operations."""
    service.aplicar_facturas_pendientes(db, pedidos)
    bonos.reconciliar(db, pedido_ids=pedidos)
    db.commit()


def _sacar(db, pedido_id: int, estado: str = "cancelado") -> dict:  # noqa: F811
    pedido = db.get(PedidoCompra, pedido_id)
    pedido.estado = estado
    db.flush()
    salida = order_sell_ins.void_for_order(db, pedido, APROBADOR, "no se compra")
    db.commit()
    return salida


def _cobrar(db, tactical_id: int) -> None:  # noqa: F811
    db.add(TacticalCobranza(tactical_id=tactical_id, fecha_cobro=FECHA, usuario_id=USUARIO))
    db.commit()


def _lineas(db, tactical_id: int) -> list[tuple]:  # noqa: F811
    db.expire_all()
    leido = service.serializar(db, [db.get(service.Tactical, tactical_id)])[0]
    return [(h["linea"], h["pedido_compra_id"], h["estado"]) for h in sorted(leido["lineas"], key=lambda h: h["linea"])]


def _estado(engine, tactical_id: int) -> str:  # noqa: F811
    return _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical_id}")[0][0]


def _vivos(engine, pedido_id: int) -> int:  # noqa: F811
    vivas = "estado IN ('activa', 'pendiente')"
    return _sql(
        engine,
        f"SELECT (SELECT count(*) FROM sell_in_bonos_marca WHERE pedido_id = {pedido_id} AND {vivas}) "
        "+ (SELECT count(*) FROM sell_in_compras c JOIN sell_in_compra_pedidos p ON p.compra_id = c.id "
        f"WHERE p.pedido_compra_id = {pedido_id} AND c.{vivas}) "
        f"+ (SELECT count(*) FROM tactical_facturas_pendientes WHERE pedido_id = {pedido_id} AND {vivas})",
    )[0][0]


@pytest.mark.parametrize("estado", ["cancelado", "rechazado"])
@pytest.mark.parametrize("aprobado", [True, False])
@pytest.mark.parametrize(("modo", "fecha"), [("por_unidad", FECHA), ("monto_total", FECHA), ("monto_total", None)])
def test_a_tactical_with_only_that_operation_is_voided_whole(db, engine, modo, fecha, aprobado, estado) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, fecha)
    tactical_id = _cargar(db, _linea(pedido, modo), aprobado=aprobado)
    _correr(db, pedido)
    assert _vivos(engine, pedido)

    salida = _sacar(db, pedido, estado)

    assert _vivos(engine, pedido) == 0
    assert _estado(engine, tactical_id) == "anulado"
    assert [s["tactical_id"] for s in salida["anulados"]] == [tactical_id]
    assert salida["a_revisar"] == []
    motivos = {m for (m,) in _sql(engine, "SELECT comentario FROM auditoria WHERE tipo_accion::text ILIKE '%anulad%'")}
    assert motivos == {f"Pedido OC-{pedido} {estado}: no se compra"}
    _correr(db, pedido)  # the worker's turn changes nothing
    assert _vivos(engine, pedido) == 0


def test_the_other_operations_of_a_tactical_keep_theirs(db, engine) -> None:  # noqa: F811
    primero, medio, ultimo, espera = (bw.pedido(engine, {ITEM: 10}, f) for f in (FECHA, FECHA, FECHA, None))
    tactical_id = _cargar(
        db,
        _linea(primero, "monto_total"),
        _linea(medio),
        _linea(ultimo),
        _linea(espera, "monto_total"),
    )
    _correr(db, primero, medio, ultimo)
    antes = [f for f in bw.generadas(engine) if f[1] == ultimo]

    _sacar(db, medio)

    assert _estado(engine, tactical_id) == "activo"  # nothing that stays changed: no new approval
    assert _lineas(db, tactical_id) == [(1, primero, "activa"), (2, ultimo, "activa"), (3, espera, "activa")]
    assert [f for f in bw.generadas(engine) if f[1] == ultimo] == antes
    assert [f[2] for f in bw.generadas(engine) if f[1] == medio] == ["anulada"]

    _sacar(db, primero)
    _sacar(db, espera)
    assert _lineas(db, tactical_id) == [(1, ultimo, "activa")]
    _sacar(db, ultimo)
    assert _estado(engine, tactical_id) == "anulado"


def test_what_was_collected_is_not_touched_even_by_the_worker(db, engine) -> None:  # noqa: F811
    con_factura, por_total, espera = (bw.pedido(engine, {ITEM: 10}, f) for f in (FECHA, FECHA, None))
    tactical_id = _cargar(db, _linea(con_factura), _linea(por_total, "monto_total"), _linea(espera, "monto_total"))
    _correr(db, con_factura, por_total)
    _cobrar(db, tactical_id)
    antes = (bw.generadas(engine), _lineas(db, tactical_id))

    for pedido in (con_factura, por_total, espera):
        salida = _sacar(db, pedido)
        assert salida["anulados"] == []
        assert len(salida["a_revisar"]) == 1
        assert [s.review_reason for s in order_sell_ins.of_order(db, pedido)] == ["collected"]
    _correr(db, con_factura, por_total, espera)

    assert (bw.generadas(engine), _lineas(db, tactical_id)) == antes
    assert _estado(engine, tactical_id) == "activo"


def test_a_brand_bonus_loses_only_that_operations_part(db, engine) -> None:  # noqa: F811
    bono = bw.bono(engine)
    uno, otro = (bw.pedido(engine, {ITEM: 10}, FECHA) for _ in range(2))
    _correr(db, uno, otro)

    salida = _sacar(db, uno)

    assert [(s["kind"], s["id"]) for s in salida["anulados"]] == [("generated", bw.compra_id(engine, bono, uno))]
    assert {f[1]: f[2] for f in bw.generadas(engine)} == {uno: "anulada", otro: "activa"}
    assert _sql(engine, f"SELECT estado FROM sell_in_bonos_marca WHERE id = {bono}") == [("activa",)]


@pytest.mark.parametrize("cobrado", [False, True])
def test_a_correction_moves_it_to_the_new_operation(db, engine, cobrado) -> None:  # noqa: F811
    viejo, espera = bw.pedido(engine, {ITEM: 10}, FECHA), bw.pedido(engine, {ITEM: 10}, None)
    tactical_id = _cargar(db, _linea(viejo), _linea(viejo, "monto_total", "500"), _linea(espera, "monto_total", "700"))
    _correr(db, viejo)
    if cobrado:
        _cobrar(db, tactical_id)
    ids = _sql(engine, "SELECT id, estado, monto_total FROM sell_in_compras ORDER BY id")
    clon, clon_espera = bw.pedido(engine, {ITEM: 10}, FECHA), bw.pedido(engine, {ITEM: 10}, None)

    for original, nuevo in ((viejo, clon), (espera, clon_espera)):
        pedido = db.get(PedidoCompra, original)
        pedido.estado = "cancelado"
        db.flush()
        assert order_sell_ins.move_to_order(db, pedido, db.get(PedidoCompra, nuevo), APROBADOR, "monto")
        db.commit()
    _correr(db, viejo, espera, clon, clon_espera)

    assert _lineas(db, tactical_id) == [(1, clon, "activa"), (2, clon, "activa"), (3, clon_espera, "activa")]
    assert _sql(engine, "SELECT id, estado, monto_total FROM sell_in_compras ORDER BY id") == ids  # the same ones
    assert _vivos(engine, viejo) == _vivos(engine, espera) == 0


def _esperar_bloqueado(engine, hilo: threading.Thread) -> None:  # noqa: F811
    """Until the other session waits for a lock this one holds."""
    for _ in range(200):
        with engine.connect() as conn:
            if conn.execute(text("SELECT count(*) FROM pg_locks WHERE NOT granted")).scalar():
                break
        hilo.join(0.05)
    assert hilo.is_alive()


def test_a_load_running_at_the_same_time_never_ends_on_a_cancelled_operation(db, engine) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    order_sell_ins.lock(db, pedido)
    fila = db.get(PedidoCompra, pedido)
    fila.estado = "cancelado"
    db.flush()  # the cancellation is still open
    resultado: list = []

    def cargar() -> None:
        with sessionmaker(bind=engine)() as otra:
            try:
                resultado.append(service.crear(otra, _sell_in(_linea(pedido)), USUARIO))
            except service.TacticalError as exc:
                resultado.append(str(exc))

    hilo = threading.Thread(target=cargar)
    hilo.start()
    _esperar_bloqueado(engine, hilo)
    order_sell_ins.void_for_order(db, fila, APROBADOR, None)
    db.commit()
    hilo.join(10)

    assert resultado == [f"El pedido OC-{pedido} está cancelado: no puede llevar sell in"]


def test_a_cancellation_waits_for_an_open_load_and_voids_what_it_saved(db, engine) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    tactical_id = service._crear(db, _sell_in(_linea(pedido)), USUARIO).id  # saved, not committed

    def cancelar() -> None:
        with sessionmaker(bind=engine)() as otra:
            order_sell_ins.lock(otra, pedido)
            fila = otra.get(PedidoCompra, pedido)
            fila.estado = "cancelado"
            otra.flush()
            order_sell_ins.void_for_order(otra, fila, APROBADOR, None)
            otra.commit()

    hilo = threading.Thread(target=cancelar)
    hilo.start()
    _esperar_bloqueado(engine, hilo)
    db.commit()
    hilo.join(10)

    assert _vivos(engine, pedido) == 0
    assert _estado(engine, tactical_id) == "anulado"
