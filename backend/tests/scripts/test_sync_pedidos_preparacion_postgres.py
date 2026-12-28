"""The Preparación list is replaced without stopping whoever reads it, with real connections.

The nightly backup keeps every table open for reading while it copies. The sync asked for the table for itself alone,
so once a night it waited 60 seconds, was cut, and meanwhile held back the screen and the API. Invented data.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.pedido_preparacion_cache import PedidoPreparacionCache
from app.scripts import sync_pedidos_preparacion as sync
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

OLD = [1, 2]
NEW = [11, 12, 13]
ITEMS = "SELECT item_id FROM pedido_preparacion_cache ORDER BY item_id"


@pytest.fixture
def engine() -> Iterator[Engine]:
    with throwaway_schema("preparacion", [PedidoPreparacionCache.__table__]) as eng:
        with sessionmaker(bind=eng)() as db:
            db.add_all(PedidoPreparacionCache(item_id=item, cantidad=1) for item in OLD)
            db.commit()
        yield eng


@pytest.fixture(autouse=True)
def gbp_and_database(engine, monkeypatch) -> None:
    @contextmanager
    def background_db() -> Iterator[Session]:
        with sessionmaker(bind=engine, autoflush=False)() as db:
            db.execute(text("SET statement_timeout = '3s'"))  # prod's is 60 s
            db.commit()
            yield db
            db.commit()

    async def query_67() -> list[dict]:
        return [{"item_id": item, "item_code": f"C{item}", "cantidad": 2, "PreparaPaquete": 1} for item in NEW]

    monkeypatch.setattr(sync, "get_background_db", background_db)
    monkeypatch.setattr(sync, "fetch_query_67", query_67)
    monkeypatch.setattr(sync, "_sync_lock", asyncio.Lock())


def items(conn) -> list[int]:
    return list(conn.execute(text(ITEMS)).scalars())


def test_the_nightly_backup_does_not_stop_the_sync(engine) -> None:
    """What `pg_dump` does: one read-only snapshot, and every table locked for reading until it ends."""
    with engine.connect() as dump:
        dump.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        dump.execute(text("LOCK TABLE pedido_preparacion_cache IN ACCESS SHARE MODE"))
        assert items(dump) == OLD

        result = asyncio.run(sync.sync_pedidos_preparacion())

        assert (result["status"], result.get("count")) == ("success", len(NEW))
        assert items(dump) == OLD
    with engine.connect() as screen:
        assert items(screen) == NEW


def test_the_screen_reads_the_whole_old_list_while_the_new_one_loads(engine) -> None:
    seen: list[list[int]] = []

    @event.listens_for(engine, "before_cursor_execute")
    def read_from_the_screen(conn, cursor, statement, *_) -> None:
        if statement.startswith("INSERT INTO pedido_preparacion_cache") and not seen:
            seen.append([])
            with engine.connect() as screen:
                screen.execute(text("SET LOCAL lock_timeout = '1s'"))
                seen[0] = items(screen)

    asyncio.run(sync.sync_pedidos_preparacion())

    assert seen == [OLD]


def test_a_load_that_fails_keeps_the_old_list(engine) -> None:
    @event.listens_for(engine, "before_cursor_execute")
    def fail(conn, cursor, statement, *_) -> None:
        if statement.startswith("INSERT INTO pedido_preparacion_cache"):
            raise RuntimeError("the load failed")

    assert asyncio.run(sync.sync_pedidos_preparacion())["status"] == "error"

    with engine.connect() as screen:
        assert items(screen) == OLD


def test_the_api_keeps_answering_while_the_sync_waits(engine) -> None:
    """Another writer holds the table for a second: the wait is the sync's, not the event loop's."""

    async def longest_silence() -> tuple[float, dict]:
        task = asyncio.create_task(sync.sync_pedidos_preparacion())
        longest, last = 0.0, time.monotonic()
        while not task.done():
            await asyncio.sleep(0.02)
            now = time.monotonic()
            longest, last = max(longest, now - last), now
        return longest, task.result()

    other = engine.connect()
    other.execute(text("LOCK TABLE pedido_preparacion_cache IN ROW EXCLUSIVE MODE"))
    release = threading.Timer(1.0, other.rollback)
    release.start()
    started = time.monotonic()
    try:
        silence, result = asyncio.run(longest_silence())
        waited = time.monotonic() - started
    finally:
        release.join()
        other.close()

    assert result["status"] == "success"
    assert waited > 0.8, "the sync never had to wait"
    assert silence < 0.5


def test_two_syncs_at_once_do_not_repeat_the_list(engine) -> None:
    """The scheduled one and the button can run in two processes of the API."""
    first_deleted = threading.Event()
    results: list[str] = []

    @event.listens_for(engine, "after_cursor_execute")
    def hold_the_first(conn, cursor, statement, *_) -> None:
        if statement.startswith("DELETE FROM pedido_preparacion_cache") and not first_deleted.is_set():
            first_deleted.set()
            time.sleep(0.5)

    def run() -> None:
        sync._sync_lock = asyncio.Lock()  # each process has its own
        results.append(asyncio.run(sync.sync_pedidos_preparacion())["status"])

    first = threading.Thread(target=run)
    first.start()
    assert first_deleted.wait(5)
    second = threading.Thread(target=run)
    second.start()
    first.join(10)
    second.join(10)

    assert results == ["success", "success"]
    with engine.connect() as screen:
        assert items(screen) == NEW
