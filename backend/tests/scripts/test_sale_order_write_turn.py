"""Every bulk writer of the sale order tables takes the table's turn, whoever starts it.

The API syncs the last 7 days on its own (every 10 minutes and from a button), the scheduled jobs sync 3, 30 and 90
days, and the orders export and the archived orders check update the same headers. Without a shared turn they lock the
same rows in a different order (deadlock) or both insert the same new order (duplicate key), and one loses its run.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from app.api.endpoints import pedidos_export
from app.core import database
from app.scripts import sync_archived_orders, sync_sale_orders_all
from app.scripts._single_run import async_write_turn, single_run, write_turn

STEPS = ("sync_sale_order_header", "sync_sale_order_detail", "sync_sale_order_header_history")
TABLES = ("tb_sale_order_header", "tb_sale_order_detail", "tb_sale_order_header_history")


def taken(table: str) -> bool:
    try:
        with write_turn(table, wait_seconds=0):
            return False
    except TimeoutError:
        return True


def test_a_turn_is_shared_by_sync_and_async_writers_and_is_per_table() -> None:
    async def second() -> None:
        async with async_write_turn("one", wait_seconds=0.05, poll_seconds=0.01):
            pass

    with write_turn("one"):
        assert taken("one") and not taken("two")
        with pytest.raises(TimeoutError, match="one"):
            asyncio.run(second())
    asyncio.run(second())
    assert not taken("one")


def test_a_waiting_writer_goes_in_when_the_turn_is_free_and_lets_others_run() -> None:
    log: list[str] = []

    async def writer(name: str) -> None:
        async with async_write_turn("one", poll_seconds=0.01):
            log.append(f"{name} in")
            await asyncio.sleep(0.05)
            log.append(f"{name} out")

    async def both() -> None:
        await asyncio.gather(writer("a"), writer("b"))

    asyncio.run(both())
    assert log == ["a in", "a out", "b in", "b out"]


@pytest.mark.parametrize("as_script", [True, False], ids=["script", "inside the API"])
def test_each_step_of_the_orders_sync_holds_the_turn_of_its_table(monkeypatch, as_script: bool) -> None:
    all_steps = (*STEPS, "sync_sale_order_detail_history")
    all_tables = (*TABLES, "tb_sale_order_detail_history")
    seen: dict[str, list[str]] = {}

    def step(name: str):
        async def run(db, days):
            seen[name] = [table for table in all_tables if taken(table)]
            return (0, 0, 0)

        return run

    @contextmanager
    def background_db():
        assert any(taken(table) for table in all_tables), "the connection is asked for before the turn"
        yield MagicMock()

    for name in all_steps:
        monkeypatch.setattr(sync_sale_orders_all, name, step(name))
    monkeypatch.setattr(database, "_is_script_context", lambda: as_script)
    monkeypatch.setattr(sync_sale_orders_all, "SessionLocal", MagicMock())
    monkeypatch.setattr(sync_sale_orders_all, "get_background_db", background_db)

    asyncio.run(sync_sale_orders_all.main_async(3))

    assert seen == {name: [table] for name, table in zip(all_steps, all_tables)}
    assert not any(taken(table) for table in all_tables)


def test_the_orders_export_writes_the_headers_in_their_turn_and_asks_tienda_nube_outside_it(monkeypatch) -> None:
    seen: list[tuple[str, bool]] = []
    marked = pedidos_export.ExportMarcado(actualizados=2, archivados=1, excluidos=0, ws_internalid=0, soh_ids={1, 2})

    def mark(data, db, force_full):
        seen.append(("mark", taken("tb_sale_order_header")))
        return marked

    async def enrich(db, soh_ids):
        seen.append(("enrich", taken("tb_sale_order_header")))

    monkeypatch.setattr(pedidos_export, "marcar_pedidos_export", mark)
    monkeypatch.setattr(pedidos_export, "enriquecer_pedidos_tiendanube", enrich)
    db = MagicMock()
    db.query.return_value.filter.return_value.scalar.return_value = 0

    result = asyncio.run(pedidos_export.procesar_pedidos_export_80_async([], db))

    assert seen == [("mark", True), ("enrich", False)]
    assert (result["actualizados"], result["archivados"], result["tn_enriquecidos"]) == (2, 1, 0)


def test_the_archived_orders_check_flags_in_the_headers_turn(monkeypatch) -> None:
    seen: list[bool] = []
    row = MagicMock(comp_id=1, bra_id=7, soh_id=880001, soh_borrado_en_gbp_at=None)
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [row]
    monkeypatch.setattr(sync_archived_orders, "fetch_erp_soh_ids", lambda days: {(1, 7, 880002)})
    monkeypatch.setattr(sync_archived_orders, "_set_flag", lambda *a: seen.append(taken("tb_sale_order_header")))

    result = sync_archived_orders.archive_missing_orders(dry_run=False, db=db)

    assert (result["archivados"], seen) == (1, [True])


def test_a_failed_header_step_prints_no_customer_data(monkeypatch, capsys) -> None:
    """The text of a database error carries the row: address, notes."""
    from sqlalchemy.exc import OperationalError

    class DeadlockDetected(Exception):
        pass

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"comp_id": 1, "bra_id": 7, "soh_id": 880001}]

    class Client:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def get(self, *_, **__):
            return Response()

    monkeypatch.setattr(sync_sale_orders_all.httpx, "AsyncClient", Client)
    for name in (*STEPS, "sync_sale_order_detail_history"):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None
        db.commit.side_effect = OperationalError(
            "UPDATE", {"a": "Calle Inventada 123"}, DeadlockDetected("Calle Inventada 123")
        )
        with pytest.raises(SystemExit), single_run(f"{name}.py"):
            asyncio.run(getattr(sync_sale_orders_all, name)(db, 3))
        out = "".join(capsys.readouterr())
        assert "DeadlockDetected" in out, name
        assert "Calle Inventada" not in out, name
