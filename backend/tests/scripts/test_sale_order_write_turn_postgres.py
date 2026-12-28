"""The orders sync and the orders export against each other on `tb_sale_order_header`, with two real connections.

The sync writes the headers by primary key and the export in the order of a Python set, hundreds in one transaction:
when both write at once they lock the same rows in a different order. Real case 24/12/2026 11:35 and 11:40: the sync
lost its whole batch of headers. Invented data.
"""

from __future__ import annotations

import asyncio
import random
import threading
import time
from collections.abc import Callable, Coroutine, Iterator
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import pedidos_export
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.models.tienda_nube_order import TiendaNubeOrder
from app.scripts import sync_sale_orders_all as sync
from app.scripts._single_run import async_write_turn
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

IDS = sorted(random.Random(1).sample(range(290_000, 306_000), 450))
NEW_TOTAL = 777


class Gbp:
    def __init__(self, **_: Any) -> None: ...

    async def __aenter__(self) -> "Gbp":
        return self

    async def __aexit__(self, *_: Any) -> None: ...

    async def get(self, *_: Any, **__: Any) -> "Gbp":
        return self

    def raise_for_status(self) -> None: ...

    def json(self) -> list[dict]:
        return [{"comp_id": 1, "bra_id": 7, "soh_id": soh_id, "soh_total": NEW_TOTAL} for soh_id in IDS]


@pytest.fixture
def engine() -> Iterator[Engine]:
    tables = [SaleOrderHeader.__table__, SaleOrderDetail.__table__, TiendaNubeOrder.__table__]
    with throwaway_schema("soh_turn", tables) as eng:
        with sessionmaker(bind=eng)() as db:
            for soh_id in IDS:
                db.add(SaleOrderHeader(comp_id=1, bra_id=7, soh_id=soh_id, soh_cd=datetime.now(), user_id=1))
                db.add(SaleOrderDetail(comp_id=1, bra_id=7, soh_id=soh_id, sod_id=soh_id, item_id=11, sod_qty=1))
            db.commit()
        yield eng


@pytest.fixture
def failures(engine, monkeypatch) -> list[str]:
    async def other_step(*_):
        return (0, 0, 0)

    async def no_tienda_nube(db, soh_ids):
        return None

    found: list[str] = []
    monkeypatch.setattr(sync.httpx, "AsyncClient", Gbp)
    monkeypatch.setattr(sync, "SessionLocal", sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setattr("app.core.database._is_script_context", lambda: True)
    monkeypatch.setattr(sync, "record_failure", found.append)
    for name in ("sync_sale_order_detail", "sync_sale_order_header_history", "sync_sale_order_detail_history"):
        monkeypatch.setattr(sync, name, other_step)
    monkeypatch.setattr(pedidos_export, "enriquecer_pedidos_tiendanube", no_tienda_nube)
    return found


def in_thread(run: Callable[[], Coroutine], failures: list[str]) -> threading.Thread:
    def target() -> None:
        try:
            asyncio.run(run())
        except Exception as exc:
            failures.append(repr(exc)[:200])

    thread = threading.Thread(target=target)
    thread.start()
    return thread


def written(engine: Engine) -> tuple[int, int]:
    """(headers with GBP's new total, headers active in the export)"""
    sql = (
        "SELECT count(*) FILTER (WHERE soh_total = :t), count(*) FILTER (WHERE export_activo) FROM tb_sale_order_header"
    )
    with engine.connect() as conn:
        return tuple(conn.execute(text(sql), {"t": NEW_TOTAL}).one())


def test_the_sync_and_the_export_at_once_both_write_everything(engine, failures, capsys) -> None:
    """Each one waits for the other at its first UPDATE; with the turn only one of them ever gets there."""
    both, waited = threading.Barrier(2), set()

    @event.listens_for(engine, "before_cursor_execute")
    def meet(conn, cursor, statement, parameters, context, executemany) -> None:
        me = threading.get_ident()
        if statement.lstrip().startswith("UPDATE") and me not in waited:
            waited.add(me)
            try:
                both.wait(3)
            except threading.BrokenBarrierError:
                pass

    async def export() -> None:
        with sessionmaker(bind=engine, autoflush=False)() as db:
            await pedidos_export.procesar_pedidos_export_80_async([{"IDPedido": soh_id} for soh_id in IDS], db)

    threads = [in_thread(lambda: sync.main_async(3), failures), in_thread(export, failures)]
    for thread in threads:
        thread.join(60)

    assert failures == []
    assert "deadlock" not in "".join(capsys.readouterr())  # not even one that the retry hid
    assert written(engine) == (len(IDS), len(IDS))


def _wait_until_blocked(engine: Engine) -> None:
    limit = time.monotonic() + 20
    sql = (  # only this process's database: the others run this same test on the same server
        "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING (pid) WHERE NOT l.granted"
        " AND a.datname = current_database() AND a.query LIKE 'UPDATE tb_sale_order_header%'"
    )
    # Autocommit: inside one transaction pg_stat_activity keeps showing its first answer.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        while not conn.execute(text(sql)).scalar():
            assert time.monotonic() < limit, "the writer never got blocked"
            time.sleep(0.02)


@pytest.mark.parametrize("writer", ["sync", "export"])
def test_a_deadlock_with_a_writer_outside_the_turn_repeats_the_batch_once(engine, failures, capsys, writer) -> None:
    """The other connection holds a row the writer needs and then asks for all the others: the writer is the victim."""
    held = IDS[len(IDS) // 2]
    lock = "SELECT 1 FROM tb_sale_order_header WHERE soh_id {} :id ORDER BY soh_id FOR UPDATE"

    async def export() -> None:
        with sessionmaker(bind=engine, autoflush=False)() as db:
            await pedidos_export.procesar_pedidos_export_80_async([{"IDPedido": soh_id} for soh_id in IDS], db)

    with engine.connect() as other:
        other.execute(text("SET LOCAL deadlock_timeout = '30s'"))
        other.execute(text(lock.format("=")), {"id": held})
        thread = in_thread(export if writer == "export" else lambda: sync.main_async(3), failures)
        _wait_until_blocked(engine)
        other.execute(text(lock.format("<>")), {"id": held})
        other.rollback()
    thread.join(60)

    assert "se repite una vez" in capsys.readouterr().err
    assert failures == []
    assert written(engine)[writer == "export"] == len(IDS)


def test_the_turn_is_free_after_a_run_that_failed(engine, failures, monkeypatch) -> None:
    def broken(*_: Any) -> None:
        raise ValueError("broken")

    monkeypatch.setattr(pedidos_export, "marcar_pedidos_export", broken)
    with sessionmaker(bind=engine)() as db, pytest.raises(ValueError):
        asyncio.run(pedidos_export.procesar_pedidos_export_80_async([], db))

    async def take() -> None:
        async with async_write_turn("tb_sale_order_header", wait_seconds=0):
            pass

    asyncio.run(take())
