"""Cancelling or rejecting a Compras operation voids its sell in and correcting it moves the sell in to the operation
that replaces it (owner 23/12: "Que anule el sell in"), `order_sell_ins` on Postgres with the live triggers. The
endpoints: `tests/routers/test_sell_in_pedidos_anulados.py`. Invented data, the world of `test_tacticals_postgres.py`."""

from __future__ import annotations

import threading
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.models.compra_evento import CompraEvento
from app.models.pedido_compra import PedidoCompra
from app.models.sell_in import SellInCompra, SellInCompraItem, SellInCompraPedido
from app.models.tactical import TacticalCobranza
from app.services import tacticals as service
from app.services.sell_in import bonos, order_sell_ins
from app.services.sell_in.aprobacion import PedidoAnulado, aprobar_linea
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


def _sacar(db, pedido_id: int) -> dict:  # noqa: F811
    pedido = db.get(PedidoCompra, pedido_id)
    pedido.estado = "cancelado"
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


@pytest.mark.parametrize("aprobado", [True, False])
@pytest.mark.parametrize(("modo", "fecha"), [("por_unidad", FECHA), ("monto_total", FECHA), ("monto_total", None)])
def test_a_tactical_with_only_that_operation_is_voided_whole(db, engine, modo, fecha, aprobado) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, fecha)
    tactical_id = _cargar(db, _linea(pedido, modo), aprobado=aprobado)
    _correr(db, pedido)
    assert _vivos(engine, pedido)

    salida = _sacar(db, pedido)

    assert _vivos(engine, pedido) == 0
    assert _estado(engine, tactical_id) == "anulado"
    assert [s["tactical_id"] for s in salida["anulados"]] == [tactical_id]
    assert salida["a_revisar"] == []
    motivos = {m for (m,) in _sql(engine, "SELECT comentario FROM auditoria WHERE tipo_accion::text ILIKE '%anulad%'")}
    assert motivos == {f"Pedido OC-{pedido} cancelado: no se compra"}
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


def _compra_compartida(db, *pedidos: int) -> int:  # noqa: F811
    """A purchase loaded by hand on several operations: no tactical, one amount for all."""
    compra = SellInCompra(
        origen="manual",
        tipo="monto",
        descripcion="acuerdo",
        monto_total=1000,
        moneda="ARS",
        fecha_compra=FECHA,
        usuario_id=USUARIO,
    )
    db.add(compra)
    db.flush()
    db.add_all([SellInCompraPedido(compra_id=compra.id, pedido_compra_id=p) for p in pedidos])
    db.commit()
    return compra.id


def test_two_operations_sharing_a_purchase_cancelled_at_once_void_it(db, engine) -> None:  # noqa: F811
    uno, otro = (bw.pedido(engine, {ITEM: 10}, FECHA) for _ in range(2))
    compra_id = _compra_compartida(db, uno, otro)
    order_sell_ins.lock(db, uno)
    fila = db.get(PedidoCompra, uno)
    fila.estado = "cancelado"
    db.flush()
    salida = order_sell_ins.void_for_order(db, fila, APROBADOR, None)
    assert [s["id"] for s in salida["a_revisar"]] == [compra_id]  # the other one is still alive; not committed

    def cancelar() -> None:
        with sessionmaker(bind=engine)() as otra:
            order_sell_ins.lock(otra, otro)
            segunda = otra.get(PedidoCompra, otro)
            segunda.estado = "cancelado"
            otra.flush()
            order_sell_ins.void_for_order(otra, segunda, APROBADOR, None)
            otra.commit()

    hilo = threading.Thread(target=cancelar)
    hilo.start()
    _esperar_bloqueado(engine, hilo)
    db.commit()
    hilo.join(10)

    assert _sql(engine, f"SELECT estado FROM sell_in_compras WHERE id = {compra_id}") == [("anulada",)]


# --- sent back to be corrected (owner 23/12: "si es para modificarlo no debería perderse, hay que actualizarlo y ver que
# aplique realmente") ----------------------------------------------------------------------------------------------


def _evento(db, pedido_id: int, tipo: str, sell_in: dict) -> None:  # noqa: F811
    payload = {"sell_in": sell_in}
    db.add(
        CompraEvento(
            entidad_tipo="pedido_compra", entidad_id=pedido_id, tipo=tipo, usuario_id=APROBADOR, payload=payload
        )
    )


def _devolver(db, pedido_id: int) -> dict:  # noqa: F811
    """Rejected and reopened, as `pedidos_service.transicionar` does: it ends as a draft."""
    pedido = db.get(PedidoCompra, pedido_id)
    pedido.estado = "rechazado"
    db.flush()
    salida = order_sell_ins.pause(db, pedido, APROBADOR, "corregir")
    _evento(db, pedido_id, "rechazado", salida)
    pedido.estado = "borrador"
    db.commit()
    return salida


def _previa(db, pedido_id: int) -> list[tuple]:  # noqa: F811
    filas = order_sell_ins.preview(db, db.get(PedidoCompra, pedido_id), APROBADOR)
    db.commit()
    return [(f.kind, f.check, f.check_reason, f.amount) for f in filas]


def _aprobar(db, pedido_id: int) -> dict:  # noqa: F811
    db.expire_all()
    pedido = db.get(PedidoCompra, pedido_id)
    leido = order_sell_ins.fingerprint(order_sell_ins.preview(db, pedido, APROBADOR))
    pedido.estado = "aprobado"
    db.flush()
    filas, salida = order_sell_ins.recheck(db, pedido, APROBADOR)
    assert order_sell_ins.fingerprint(filas) == leido  # nothing changed since it was read: it is never refused
    _evento(db, pedido_id, "aprobado", salida)
    db.commit()
    _correr(db, pedido_id)  # the worker's turn changes nothing
    return salida


def _activas(engine, pedido_id: int) -> list[tuple]:  # noqa: F811
    """What counts for costo SI and the amount owed: `(item, units, amount)` of the active purchases."""
    return _sql(
        engine,
        "SELECT i.item_id, i.cantidad, i.monto_asignado::float FROM sell_in_compra_items i "
        "JOIN sell_in_compras c ON c.id = i.compra_id JOIN sell_in_compra_pedidos p ON p.compra_id = c.id "
        f"WHERE c.estado = 'activa' AND p.pedido_compra_id = {pedido_id} ORDER BY 1, 3",
    )


def _facturar(engine, pedido_id: int, lineas: dict[int, int]) -> None:  # noqa: F811
    with engine.begin() as conn:
        conn.execute(text(f"DELETE FROM pedido_compra_lineas_facturadas WHERE pedido_id = {pedido_id}"))
        for item_id, cantidad in lineas.items():
            conn.execute(
                text("INSERT INTO pedido_compra_lineas_facturadas (pedido_id, item_id, cantidad) VALUES (:p, :i, :c)"),
                {"p": pedido_id, "i": item_id, "c": cantidad},
            )


@pytest.mark.parametrize("factura", [{ITEM: 4}, {950: 10}, {}])
def test_an_invoice_that_changes_after_it_was_read_changes_the_fingerprint(db, engine, factura) -> None:  # noqa: F811
    pedido_id = bw.pedido(engine, {ITEM: 10}, FECHA)
    _cargar(db, _linea(pedido_id))
    _correr(db, pedido_id)
    _devolver(db, pedido_id)

    def leer() -> str:
        db.expire_all()
        filas = order_sell_ins.preview(db, db.get(PedidoCompra, pedido_id), APROBADOR)
        db.commit()
        return order_sell_ins.fingerprint(filas)

    leido = leer()
    assert leer() == leido
    _facturar(engine, pedido_id, factura)
    assert leer() != leido


@pytest.mark.parametrize("modo", ["por_unidad", "monto_total"])
def test_sent_back_it_does_not_count_and_comes_back_updated(db, engine, modo) -> None:  # noqa: F811
    pedido, otro = (bw.pedido(engine, {ITEM: 10}, FECHA) for _ in range(2))
    tactical_id = _cargar(db, _linea(pedido, modo, "20"), _linea(otro))
    _correr(db, pedido, otro)
    assert _activas(engine, pedido) == [(ITEM, 10, 200.0 if modo == "por_unidad" else 20.0)]

    salida = _devolver(db, pedido)
    _correr(db, pedido, otro)
    assert (_activas(engine, pedido), len(_activas(engine, otro))) == ([], 1)
    assert [r["tactical_id"] for r in salida["en_pausa"]] == [tactical_id]
    assert [linea[1] for linea in _lineas(db, tactical_id)] == [pedido, otro]  # not lost

    _facturar(engine, pedido, {ITEM: 4, 950: 1})
    esperado = 100.0 if modo == "por_unidad" else 20.0
    ((_, check, motivo, monto),) = _previa(db, pedido)
    assert (check, motivo, float(monto)) == ("applies", None, esperado)
    assert _activas(engine, pedido) == []  # looking changes nothing

    _aprobar(db, pedido)
    filas = _activas(engine, pedido)
    assert ([(i, c) for i, c, _ in filas], sum(m for *_, m in filas)) == ([(950, 1), (ITEM, 4)], esperado)
    assert _estado(engine, tactical_id) == "activo"


@pytest.mark.parametrize("modo", ["por_unidad", "monto_total"])
def test_a_product_out_of_the_order_leaves_the_rest_applying(db, engine, modo) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10, 950: 5}, FECHA)
    _cargar(db, _linea(pedido, modo, "20"))
    _correr(db, pedido)
    _devolver(db, pedido)
    _facturar(engine, pedido, {ITEM: 10})

    ((_, check, motivo, _monto),) = _previa(db, pedido)
    assert (check, motivo) == ("partial", "1 producto ya no está en el pedido")
    _aprobar(db, pedido)
    assert [(i, c) for i, c, _ in _activas(engine, pedido)] == [(ITEM, 10)]


def test_what_does_not_apply_any_more_is_told_before_and_voided_with_the_reason(db, engine) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    compra_id = _compra_compartida(db, pedido)
    db.add(SellInCompraItem(compra_id=compra_id, item_id=ITEM, cantidad=10, costo_base_unit=1, monto_asignado=1000))
    db.commit()
    _devolver(db, pedido)
    assert _activas(engine, pedido) == []
    _facturar(engine, pedido, {950: 3})

    motivo = "Ninguno de sus productos está en la factura del pedido"
    assert [f[:3] for f in _previa(db, pedido)] == [("purchase", "voided", motivo)]
    assert _vivos(engine, pedido) == 1

    salida = _aprobar(db, pedido)
    assert [r["id"] for r in salida["anulados"]] == [compra_id]
    assert _sql(engine, f"SELECT estado FROM sell_in_compras WHERE id = {compra_id}") == [("anulada",)]
    comentarios = _sql(engine, "SELECT comentario FROM auditoria WHERE tipo_accion::text ILIKE '%compra_anulada'")
    assert comentarios == [(f"Pedido OC-{pedido} corregido: {motivo}",)]


def test_a_purchase_loaded_by_hand_starts_again_only_if_it_was_approved(db, engine) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    aprobada, pendiente = _compra_compartida(db, pedido), _compra_compartida(db, pedido)
    for compra_id in (aprobada, pendiente):
        db.add(SellInCompraItem(compra_id=compra_id, item_id=ITEM, cantidad=10, costo_base_unit=1, monto_asignado=1000))
    db.get(SellInCompra, pendiente).estado = "pendiente"
    db.commit()
    _devolver(db, pedido)
    with pytest.raises(PedidoAnulado, match=f"El pedido OC-{pedido} está en corrección"):
        aprobar_linea(db, SellInCompra, aprobada, APROBADOR)

    assert [f[1] for f in _previa(db, pedido)] == ["applies", "pending_approval"]
    _aprobar(db, pedido)
    assert _sql(engine, "SELECT id, estado FROM sell_in_compras ORDER BY id") == [
        (aprobada, "activa"),
        (pendiente, "pendiente"),
    ]


@pytest.mark.parametrize(("cargadas", "facturadas", "quedan"), [(10, 20, 20), (10, 4, 4), (5, 20, 5), (5, 4, 4)])
def test_units_by_hand_grow_only_if_they_were_all(db, engine, cargadas, facturadas, quedan) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    compra_id = _compra_compartida(db, pedido)
    db.add(
        SellInCompraItem(compra_id=compra_id, item_id=ITEM, cantidad=cargadas, costo_base_unit=1, monto_asignado=1000)
    )
    db.commit()
    _devolver(db, pedido)
    _facturar(engine, pedido, {ITEM: facturadas})
    _aprobar(db, pedido)
    assert [(i, c) for i, c, _ in _activas(engine, pedido)] == [(ITEM, quedan)]


def test_a_tactical_is_not_approved_while_its_operation_is_corrected(db, engine) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    tactical_id = _cargar(db, _linea(pedido, "monto_total"), aprobado=False)
    _devolver(db, pedido)
    with pytest.raises(service.TacticalError, match="está en corrección"):
        service.aprobar(db, tactical_id, APROBADOR)
    assert [f[1] for f in _previa(db, pedido)] == ["pending_approval"]
    _aprobar(db, pedido)
    assert _activas(engine, pedido) == []  # still waits for its own approval
    service.aprobar(db, tactical_id, APROBADOR)
    assert _activas(engine, pedido) != []


def test_an_operation_that_lost_its_invoice_waits_for_it_again(db, engine) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    tactical_id = _cargar(db, _linea(pedido), _linea(pedido, "monto_total", "500"))
    _correr(db, pedido)
    _devolver(db, pedido)
    _facturar(engine, pedido, {})
    bw.update_pedido(engine, pedido, fecha_factura=None)

    assert {f[1] for f in _previa(db, pedido)} == {"waiting"}
    _aprobar(db, pedido)
    assert (_activas(engine, pedido), _estado(engine, tactical_id)) == ([], "activo")
    _facturar(engine, pedido, {ITEM: 3})
    bw.update_pedido(engine, pedido, fecha_factura=FECHA)
    _correr(db, pedido)
    assert [(i, c) for i, c, _ in _activas(engine, pedido)] == [(ITEM, 3), (ITEM, 3)]


@pytest.mark.parametrize("modo", ["por_unidad", "monto_total"])
def test_what_was_collected_stays_as_it_was_and_the_change_is_told(db, engine, modo) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    tactical_id = _cargar(db, _linea(pedido, modo))
    _correr(db, pedido)
    _cobrar(db, tactical_id)
    antes = _activas(engine, pedido)

    assert _devolver(db, pedido)["en_pausa"] == []
    _correr(db, pedido)
    assert [f[1] for f in _previa(db, pedido)] == ["applies"]
    _facturar(engine, pedido, {ITEM: 4})
    _correr(db, pedido)
    assert [f[1:3] for f in _previa(db, pedido)] == [("review", "la corrección cambia lo que ya se cobró")]

    _aprobar(db, pedido)
    assert _activas(engine, pedido) == antes
    assert [f.check for f in order_sell_ins.to_review(db, pedido)] == ["review"]


@pytest.mark.parametrize(("unidades", "check"), [(10, "applies"), (4, "review")])
def test_collected_while_its_operation_was_corrected_it_counts_again_as_it_was(db, engine, unidades, check) -> None:  # noqa: F811
    pedido, otro = (bw.pedido(engine, {ITEM: 10}, FECHA) for _ in range(2))
    tactical_id = _cargar(db, _linea(pedido, "monto_total"), _linea(otro, "monto_total"))
    _correr(db, pedido, otro)
    antes = _activas(engine, pedido)
    _devolver(db, pedido)
    _cobrar(db, tactical_id)
    _facturar(engine, pedido, {ITEM: unidades})

    assert [f[1] for f in _previa(db, pedido)] == [check]
    assert _activas(engine, pedido) == []
    _aprobar(db, pedido)
    assert _activas(engine, pedido) == antes != []


def test_a_brand_bonus_is_recalculated_and_told_when_it_is_gone(db, engine) -> None:  # noqa: F811
    bono = bw.bono(engine)
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    _correr(db, pedido)
    _devolver(db, pedido)
    _correr(db, pedido)
    assert _activas(engine, pedido) == []

    assert [f[:2] for f in _previa(db, pedido)] == [("generated", "applies")]
    _facturar(engine, pedido, {950: 1})  # another brand
    assert [f[:3] for f in _previa(db, pedido)] == [("generated", "voided", "El bono ya no alcanza a este pedido")]
    _aprobar(db, pedido)
    assert _activas(engine, pedido) == []
    assert _sql(engine, f"SELECT estado FROM sell_in_bonos_marca WHERE id = {bono}") == [("activa",)]


def test_a_capped_bonus_is_recalculated_within_its_cap(db, engine) -> None:  # noqa: F811
    pedido = bw.pedido(engine, {ITEM: 10}, FECHA)
    _cargar(db, {**_linea(pedido), "tope_unidades": 6})
    _correr(db, pedido)
    assert [(i, c) for i, c, _ in _activas(engine, pedido)] == [(ITEM, 6)]
    _devolver(db, pedido)
    _facturar(engine, pedido, {ITEM: 2})
    _aprobar(db, pedido)
    assert [(i, c) for i, c, _ in _activas(engine, pedido)] == [(ITEM, 2)]
