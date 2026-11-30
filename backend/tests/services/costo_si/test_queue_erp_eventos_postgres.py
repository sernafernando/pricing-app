"""Costo SI queues ONE product when the GBP sync brings its purchase invoice or the invoice's annulment (owner L45:
"tiene que actualizarse el costo de un producto puntual cuando entra una factura ... no solo a las 6 am"), instead of
waiting for the daily `encolar_vigentes` pass. Design: handoffs/costo-si-recalculo-por-evento-diseno.md §4 steps 1-3,
5. The sync (`app.scripts.sync_all_incremental`, every 5 minutes) inserts headers (`tb_commercial_transactions`) and
then lines (`tb_item_transactions`) with the ORM and commits every 100 rows; the triggers must never make it fail.
Invented data."""

from __future__ import annotations

import select
import time
from datetime import UTC, date, datetime, timedelta
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from app.models.commercial_transaction import CommercialTransaction
from app.models.item_transaction import ItemTransaction
from app.services.costo_si import queue
from tests.services.costo_si import _world as w

pytestmark = pytest.mark.postgres

P, Q = 5301, 5302
COMPRA, NC, VENTA, ANULACION = 101, 102, 1, 103


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("costo_si_erp") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)


def _documentos(engine: Engine) -> None:
    """GBP document kinds as on prod: a purchase invoice, a purchase credit note, a sale, an annulment."""
    w.run(
        engine,
        "INSERT INTO tb_sale_document (sd_id, sd_desc, sd_ispurchase, sd_iscreditnote, sd_issales, sd_isannulment,"
        " sd_plusorminus) VALUES "
        "(101, 'Factura compra', true, false, false, false, 1),"
        "(102, 'NC compra', true, true, false, false, -1),"
        "(1, 'Factura venta', false, false, true, false, 1),"
        "(103, 'Anulacion', false, false, false, true, -1)",
    )


def _cabecera(engine: Engine, ct: int, sd_id: int, fecha: date, supp_id: int = 14, numero: str = "0001-1") -> None:
    w.run(
        engine,
        "INSERT INTO tb_commercial_transactions (ct_transaction, bra_id, sd_id, ct_date, supp_id, ct_docnumber) "
        "VALUES (:ct, 1, :sd, :d, :s, :n)",
        ct=ct,
        sd=sd_id,
        d=datetime.combine(fecha, datetime.min.time()),
        s=supp_id,
        n=numero,
    )


def _linea(engine: Engine, it: int, ct: int, item_id: int, qty: int = 10, precio: str = "20") -> None:
    w.run(
        engine,
        "INSERT INTO tb_item_transactions (it_transaction, ct_transaction, bra_id, item_id, it_qty, it_price, curr_id,"
        " stor_id, it_storeprevious, it_cd) VALUES (:it, :ct, 1, :i, :q, :p, 2, 1, 0, :cd)",
        it=it,
        ct=ct,
        i=item_id,
        q=qty,
        p=precio,
        cd=datetime(2026, 11, 26, 10),
    )


def test_a_purchase_invoice_line_queues_its_product_from_the_invoice_date(engine: Engine) -> None:
    _documentos(engine)
    w.producto(engine, P)
    _cabecera(engine, 900_001, COMPRA, date(2026, 11, 26))
    assert w.encolados(engine) == []  # a header with no line yet reaches no product

    _linea(engine, 910_001, 900_001, P)

    assert w.encolados(engine) == [(P, date(2026, 11, 26))]


def test_the_queue_keeps_one_row_per_product_from_its_earliest_date(engine: Engine) -> None:
    _documentos(engine)
    _cabecera(engine, 900_001, COMPRA, date(2026, 11, 26), numero="0001-1")
    _cabecera(engine, 900_002, COMPRA, date(2026, 11, 20), numero="0001-2")
    _linea(engine, 910_001, 900_001, P)
    _linea(engine, 910_002, 900_001, P, qty=5)
    _linea(engine, 910_003, 900_002, P)
    _linea(engine, 910_004, 900_002, Q)

    assert w.encolados(engine) == [(P, date(2026, 11, 20)), (Q, date(2026, 11, 20))]


def test_a_whole_history_request_already_queued_stays_whole(engine: Engine) -> None:
    _documentos(engine)
    w.run(engine, "INSERT INTO costo_si_dirty (item_id, desde) VALUES (:i, NULL)", i=P)
    _cabecera(engine, 900_001, COMPRA, date(2026, 11, 26))

    _linea(engine, 910_001, 900_001, P)

    assert w.encolados(engine) == [(P, None)]


def test_a_line_synced_before_its_header_is_queued_when_the_header_arrives(engine: Engine) -> None:
    _documentos(engine)
    _linea(engine, 910_001, 900_001, P)
    assert w.encolados(engine) == []

    _cabecera(engine, 900_001, COMPRA, date(2026, 11, 25))

    assert w.encolados(engine) == [(P, date(2026, 11, 25))]


def test_a_purchase_credit_note_queues_its_products_too(engine: Engine) -> None:
    """Over-including costs one idempotent recompute; the engine decides what enters the average."""
    _documentos(engine)
    _cabecera(engine, 900_001, NC, date(2026, 11, 24))

    _linea(engine, 910_001, 900_001, P)

    assert w.encolados(engine) == [(P, date(2026, 11, 24))]


def test_a_sale_queues_nothing(engine: Engine) -> None:
    _documentos(engine)
    _cabecera(engine, 900_001, VENTA, date(2026, 11, 26), supp_id=None)

    _linea(engine, 910_001, 900_001, P)

    assert w.encolados(engine) == []


def test_a_document_kind_gbp_has_not_synced_yet_queues_nothing(engine: Engine) -> None:
    _cabecera(engine, 900_001, 777, date(2026, 11, 26))

    _linea(engine, 910_001, 900_001, P)

    assert w.encolados(engine) == []


def test_an_annulment_queues_the_annulled_invoice_products_from_its_date(engine: Engine) -> None:
    _documentos(engine)
    _cabecera(engine, 900_001, COMPRA, date(2026, 11, 10), numero="0001-77")
    _linea(engine, 910_001, 900_001, P)
    _linea(engine, 910_002, 900_001, Q)
    _cabecera(engine, 900_002, COMPRA, date(2026, 11, 12), supp_id=15, numero="0001-77")  # another supplier
    _linea(engine, 910_003, 900_002, 5303)
    w.run(engine, "DELETE FROM costo_si_dirty")

    _cabecera(engine, 900_003, ANULACION, date(2026, 11, 26), numero="0001-77")

    assert w.encolados(engine) == [(P, date(2026, 11, 10)), (Q, date(2026, 11, 10))]


def test_a_queue_failure_never_drops_or_rolls_back_the_erp_rows(engine: Engine) -> None:
    """The line sync rolls back its uncommitted batch on any error and then starts after `max(it_transaction)`:
    an error raised by a trigger would lose up to 99 ERP lines for good. The enqueue is skipped instead (the daily
    pass still brings the product in) and the rows land."""
    _documentos(engine)
    w.run(
        engine,
        "CREATE OR REPLACE FUNCTION costo_si_encolar(p_item integer, p_desde date) RETURNS void AS $f$ "
        "BEGIN RAISE EXCEPTION 'queue down' USING ERRCODE = '55P03'; END $f$ LANGUAGE plpgsql",
    )
    try:
        with sessionmaker(bind=engine)() as db:  # as the sync writes them: ORM rows, one commit
            db.add(
                CommercialTransaction(
                    ct_transaction=900_001,
                    bra_id=1,
                    sd_id=COMPRA,
                    ct_date=datetime(2026, 11, 26),
                    supp_id=14,
                    ct_docNumber="0001-1",
                )
            )
            db.flush()
            db.add(ItemTransaction(it_transaction=910_001, ct_transaction=900_001, bra_id=1, item_id=P, it_qty=10))
            db.flush()
            db.add(
                CommercialTransaction(
                    ct_transaction=900_002,
                    bra_id=1,
                    sd_id=ANULACION,
                    ct_date=datetime(2026, 11, 26),
                    supp_id=14,
                    ct_docNumber="0001-1",
                )
            )
            db.commit()
    finally:
        w.run(engine, queue._ENCOLAR)

    assert w.rows(engine, "SELECT ct_transaction FROM tb_commercial_transactions ORDER BY 1") == [
        (900_001,),
        (900_002,),
    ]
    assert w.rows(engine, "SELECT it_transaction FROM tb_item_transactions") == [(910_001,)]
    assert w.encolados(engine) == []


def _sincronizar(engine: Engine, ct: int, items: list, timeout: str) -> float:
    """Writes a purchase header and its lines as the sync does (ORM rows, the lines flushed as ONE multi-row INSERT),
    under the app role's kind of `statement_timeout`; returns the seconds it took."""
    started = time.monotonic()
    with sessionmaker(bind=engine)() as db:
        db.execute(text(f"SET LOCAL statement_timeout = '{timeout}'"))
        db.add(
            CommercialTransaction(
                ct_transaction=ct,
                bra_id=1,
                sd_id=COMPRA,
                ct_date=datetime(2026, 11, 26),
                supp_id=14,
                ct_docNumber=f"0001-{ct}",
            )
        )
        db.flush()
        db.add_all(
            [
                ItemTransaction(it_transaction=ct * 10 + n, ct_transaction=ct, bra_id=1, item_id=item, it_qty=1)
                for n, item in enumerate(items)
            ]
        )
        db.commit()
    return time.monotonic() - started


def test_a_queue_row_the_drain_holds_never_blocks_the_sync_past_its_lock_timeout(engine: Engine) -> None:
    """The drain claims a product's queue row `FOR UPDATE` and keeps it through the recompute. A sync line of that
    product waits at most the trigger's 1 s `lock_timeout` (caught), never up to the statement timeout (57014 is not
    caught by `WHEN OTHERS` and would roll the sync batch back): the ERP rows land."""
    _documentos(engine)
    w.run(engine, "INSERT INTO costo_si_dirty (item_id, desde) VALUES (:i, :d)", i=P, d=date(2026, 11, 1))
    drain = engine.connect()
    try:
        drain.begin()
        drain.execute(text("SELECT 1 FROM costo_si_dirty WHERE item_id = :i FOR UPDATE"), {"i": P})

        segundos = _sincronizar(engine, 900_001, [P, P, Q], timeout="3s")
    finally:
        drain.rollback()
        drain.close()

    assert segundos < 2.5
    assert w.rows(engine, "SELECT count(*) FROM tb_item_transactions WHERE ct_transaction = 900001") == [(3,)]
    assert w.rows(engine, "SELECT count(*) FROM tb_commercial_transactions WHERE ct_transaction = 900001") == [(1,)]


def test_the_daily_bulk_upsert_in_flight_never_makes_a_multi_row_sync_insert_time_out(engine: Engine) -> None:
    """At 06:00 `encolar_vigentes` upserts every product in one statement and holds them until it commits. The sync
    sends 6 lines of 6 products as one INSERT: 1 s per line would be 6 s, past this 2.5 s statement timeout. The
    first lock timeout turns the enqueue off for the rest of the sync transaction, so it lands in about 1 s."""
    _documentos(engine)
    productos = [5311, 5312, 5313, 5314, 5315, 5316]
    bulk = engine.connect()
    try:
        bulk.begin()
        bulk.execute(
            text("INSERT INTO costo_si_dirty (item_id, desde) SELECT unnest(CAST(:ids AS integer[])), NULL"),
            {"ids": productos},
        )

        segundos = _sincronizar(engine, 900_002, productos, timeout="2500ms")
    finally:
        bulk.rollback()
        bulk.close()

    assert segundos < 2.0
    assert w.rows(engine, "SELECT count(*) FROM tb_item_transactions WHERE ct_transaction = 900002") == [(6,)]


def test_the_skip_is_per_sync_transaction_only(engine: Engine) -> None:
    """After a lock timeout turned the enqueue off, the next sync transaction queues again."""
    _documentos(engine)
    w.run(engine, "INSERT INTO costo_si_dirty (item_id, desde) VALUES (:i, :d)", i=P, d=date(2026, 11, 1))
    drain = engine.connect()
    try:
        drain.begin()
        drain.execute(text("SELECT 1 FROM costo_si_dirty WHERE item_id = :i FOR UPDATE"), {"i": P})
        _sincronizar(engine, 900_003, [P, Q], timeout="3s")
    finally:
        drain.rollback()
        drain.close()
    assert w.encolados(engine) == [(P, date(2026, 11, 1))]  # Q skipped with P: same transaction

    _sincronizar(engine, 900_004, [Q], timeout="3s")

    assert w.encolados(engine) == [(P, date(2026, 11, 1)), (Q, date(2026, 11, 26))]


def test_a_brand_change_from_the_master_sync_never_waits_on_the_drain_either(engine: Engine) -> None:
    """`erp_sync` writes `productos_erp`; its brand/category trigger has the same 1 s cap and never raises."""
    w.producto(engine, P)
    w.run(engine, "DELETE FROM costo_si_dirty")
    w.run(engine, "INSERT INTO costo_si_dirty (item_id, desde) VALUES (:i, :d)", i=P, d=date(2026, 11, 1))
    drain = engine.connect()
    try:
        drain.begin()
        drain.execute(text("SELECT 1 FROM costo_si_dirty WHERE item_id = :i FOR UPDATE"), {"i": P})
        started = time.monotonic()
        with sessionmaker(bind=engine)() as db:
            db.execute(text("SET LOCAL statement_timeout = '3s'"))
            db.execute(text("UPDATE productos_erp SET marca = 'OTRA' WHERE item_id = :i"), {"i": P})
            db.commit()
        segundos = time.monotonic() - started
    finally:
        drain.rollback()
        drain.close()

    assert segundos < 2.5
    assert w.rows(engine, "SELECT marca FROM productos_erp WHERE item_id = :i", i=P) == [("OTRA",)]


def test_a_lump_sum_brand_bonus_queues_its_models(engine: Engine) -> None:
    """`fuentes` reads `monto_total` bonuses since #2393 (L25); creating or editing one must queue its scope."""
    w.producto(engine, P)
    bono = w.bono_modelos(engine, [P], "porcentaje", "1", date(2026, 11, 1), date(2026, 12, 31))
    w.run(
        engine,
        "UPDATE sell_in_bonos_marca SET tipo = 'monto_total', porcentaje = NULL, monto_total = 500,"
        " reparto_criterio = 'unidades' WHERE id = :b",
        b=bono,
    )
    w.run(engine, "DELETE FROM costo_si_dirty")

    w.run(engine, "UPDATE sell_in_bonos_marca SET monto_total = 600 WHERE id = :b", b=bono)

    assert w.encolados(engine) == [(P, date(2026, 11, 1))]


def test_the_sync_commit_wakes_the_drain_and_the_invoice_enters_the_average(engine: Engine) -> None:
    """The 5-minute path end to end: the sync commits an invoice -> `sell_dirty` is notified at that commit (what
    wakes `sell.drain`, `WorkerRuntime` LISTEN) -> the drain recomputes that one product -> its history has the
    invoice, and the queue is empty again."""
    _documentos(engine)
    w.producto(engine, P)
    w.costo_lista(engine, P, datetime(2026, 10, 15, 9), "25")
    w.factura(engine, P, date(2026, 11, 2), datetime(2026, 11, 2, 10), 100, "22", previo=200, pedido=1)
    w.sell_in_compra(engine, P, 1, "2.5", date(2026, 11, 2))
    queue.drenar(sessionmaker(bind=engine), datetime.now(UTC) + timedelta(minutes=1), is_transient=lambda e: False)
    antes = w.pasos(engine, P)

    escucha = engine.raw_connection()
    try:
        escucha.set_isolation_level(0)  # autocommit, as the worker's listener
        cursor = escucha.cursor()
        cursor.execute("LISTEN sell_dirty")
        with sessionmaker(bind=engine)() as db:
            db.add(
                CommercialTransaction(
                    ct_transaction=900_001,
                    bra_id=1,
                    sd_id=COMPRA,
                    ct_date=datetime(2026, 11, 26),
                    supp_id=14,
                    ct_docNumber="0001-9",
                )
            )
            db.flush()
            db.execute(text("INSERT INTO v_facturas_compra_vigentes VALUES (900001, 'FACTURA', '0001-9')"))
            db.add(
                ItemTransaction(
                    it_transaction=910_001,
                    ct_transaction=900_001,
                    bra_id=1,
                    item_id=P,
                    it_qty=50,
                    it_price=20,
                    curr_id=2,
                    stor_id=1,
                    it_storeprevious=280,
                    it_cd=datetime(2026, 11, 26, 10),
                )
            )
            db.flush()
            escucha.poll()
            assert escucha.notifies == []  # nothing before the commit
            db.commit()
        assert select.select([escucha], [], [], 5) != ([], [], [])
        escucha.poll()
        assert [n.channel for n in escucha.notifies] == ["sell_dirty"]
    finally:
        escucha.close()
    assert w.encolados(engine) == [(P, date(2026, 11, 26))]

    drenado = queue.drenar(
        sessionmaker(bind=engine), datetime.now(UTC) + timedelta(minutes=1), is_transient=lambda e: False
    )

    assert (drenado.productos, drenado.cambiados, drenado.fallidos) == (1, 1, {})
    despues = w.pasos(engine, P)
    assert despues[: len(antes)] == antes
    assert [(p[0], p[1], p[2]) for p in despues[len(antes) :]] == [("compra", date(2026, 11, 26), 50)]
    assert w.encolados(engine) == []
