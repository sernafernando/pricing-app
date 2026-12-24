"""Every bulk writer of the sale order tables takes the table's turn, whoever starts it.

The API syncs the last 7 days on its own (every 10 minutes and from a button), the scheduled jobs sync 3, 30 and 90
days, and the orders export and the archived orders check update the same headers. Without a shared turn they lock the
same rows in a different order (deadlock) or both insert the same new order (duplicate key), and one loses its run.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import ExitStack, contextmanager
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.api.endpoints import pedidos_export, pedidos_export_local
from app.core import database
from app.scripts import sync_archived_orders, sync_sale_orders_all
from app.scripts._single_run import TurnBudget, async_write_turn, single_run, write_turn

ALL_TABLES = (
    "tb_sale_order_header",
    "tb_sale_order_detail",
    "tb_sale_order_header_history",
    "tb_sale_order_detail_history",
)
ALL_STEPS = tuple(table.replace("tb_", "sync_") for table in ALL_TABLES)
WRITERS = dict(zip(ALL_STEPS, ("_write_headers", "_write_details", "_write_header_history", "_write_detail_history")))


def taken(table: str) -> bool:
    try:
        with write_turn(table, wait_seconds=0):
            return False
    except TimeoutError:
        return True


def fake_gbp(monkeypatch, on_get=lambda: None) -> None:
    class Client:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def get(self, *_, **__):
            on_get()
            return self

        def raise_for_status(self):
            pass

        def json(self):
            return [{"comp_id": 1, "bra_id": 7, "soh_id": 880001}]

    monkeypatch.setattr(sync_sale_orders_all.httpx, "AsyncClient", Client)


WRITTEN_BY = dict(zip(ALL_TABLES, ALL_STEPS))


def fake_everything(monkeypatch, wrote: list[str], as_script: bool) -> None:
    """The real `main_async` with GBP, the database and the four writers replaced; `wrote` gets each step that wrote."""

    @contextmanager
    def background_db():
        yield MagicMock()

    def writer(step: str):
        def write(db, data):
            wrote.append(step)
            return (0, 1, 0)

        return write

    async def nothing_replaced(*_):
        return []

    fake_gbp(monkeypatch)
    for step, name in WRITERS.items():
        monkeypatch.setattr(sync_sale_orders_all, name, writer(step))
    monkeypatch.setattr(sync_sale_orders_all, "read_resaved_orders", nothing_replaced)
    monkeypatch.setattr(database, "_is_script_context", lambda: as_script)
    monkeypatch.setattr(sync_sale_orders_all, "SessionLocal", MagicMock())
    monkeypatch.setattr(sync_sale_orders_all, "get_background_db", background_db)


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


@pytest.mark.parametrize(("step", "table"), zip(ALL_STEPS, ALL_TABLES))
def test_each_step_asks_gbp_outside_its_turn_and_writes_in_it(monkeypatch, step: str, table: str) -> None:
    """GBP can take minutes: meanwhile the other writers of the table, and the person at the button, must go on."""
    seen: list[tuple[str, list[str]]] = []

    def note(what: str) -> None:
        seen.append((what, [t for t in ALL_TABLES if taken(t)]))

    def write(db, data):
        note("write")
        return (0, 1, 0)

    async def read_replaced(*_):
        note("gbp, line by line")
        return [MagicMock(full=["line"], marked=[], skipped_reason=None)]

    fake_gbp(monkeypatch, on_get=lambda: note("gbp"))
    monkeypatch.setattr(sync_sale_orders_all, WRITERS[step], write)
    monkeypatch.setattr(sync_sale_orders_all, "read_resaved_orders", read_replaced)
    monkeypatch.setattr(sync_sale_orders_all, "flag_superseded_lines", lambda *_: note("flag"))

    assert asyncio.run(getattr(sync_sale_orders_all, step)(MagicMock(), 3))[:2] == (0, 1)

    expected = [("gbp", []), ("write", [table])]
    if step == "sync_sale_order_detail":
        expected += [("gbp, line by line", []), ("flag", [table])]
    assert seen == expected


@pytest.mark.parametrize("as_script", [True, False], ids=["script", "inside the API"])
def test_a_busy_table_fails_its_step_and_the_others_still_run(monkeypatch, as_script: bool) -> None:
    wrote: list[str] = []
    failures: list[str] = []
    fake_everything(monkeypatch, wrote, as_script)
    monkeypatch.setattr(sync_sale_orders_all, "record_failure", failures.append)
    monkeypatch.setattr("app.scripts._single_run.TURN_WAIT_SECONDS", 0)

    with write_turn("tb_sale_order_detail"):
        asyncio.run(sync_sale_orders_all.main_async(3))

    assert wrote == [step for step in ALL_STEPS if step != "sync_sale_order_detail"]
    assert len(failures) == 1 and "tb_sale_order_detail" in failures[0]


def test_the_waits_of_one_run_spend_one_shared_budget() -> None:
    budget = TurnBudget(0.3)

    async def turn(table: str) -> None:
        async with async_write_turn(table, budget=budget, poll_seconds=0.01):
            pass

    async def run() -> None:
        await turn("free")
        assert budget.seconds > 0.25 and not budget.missed
        for _ in range(3):
            with pytest.raises(TimeoutError):
                await turn("busy")
        assert budget.missed
        await turn("free")  # with nothing left to wait, a free turn is still taken

    started = time.monotonic()
    with write_turn("busy"):
        asyncio.run(run())
    assert time.monotonic() - started < 0.6


class TestTheButton:
    """`POST /pedidos-local/sincronizar`: a person waits for it, and its screen gives up at 120 s."""

    @staticmethod
    def press() -> dict:
        return asyncio.run(pedidos_export_local.sincronizar_pedidos_local(db=MagicMock(), current_user=MagicMock()))

    @pytest.mark.parametrize(
        "busy", [ALL_TABLES, *[(table,) for table in ALL_TABLES]], ids=lambda t: f"{len(t)} {t[0]}"
    )
    def test_with_a_turn_taken_it_answers_soon_and_never_says_it_went_well(self, monkeypatch, busy) -> None:
        wrote: list[str] = []
        fake_everything(monkeypatch, wrote, as_script=False)
        monkeypatch.setattr(pedidos_export_local, "BUTTON_TURN_WAIT_SECONDS", 0.2)

        started = time.monotonic()
        with ExitStack() as turns, pytest.raises(HTTPException) as error:
            for table in busy:
                turns.enter_context(write_turn(table))
            self.press()

        assert time.monotonic() - started < 2  # not a limit per table
        assert error.value.status_code == 409
        assert error.value.detail == "Ya se están sincronizando los pedidos. Probá de nuevo en un minuto."
        assert not {WRITTEN_BY[table] for table in busy} & set(wrote)

    def test_a_step_that_failed_by_itself_is_not_told_as_done(self, monkeypatch) -> None:
        def broken(db, data):
            raise ValueError("Calle Inventada 123")

        fake_everything(monkeypatch, [], as_script=False)
        monkeypatch.setattr(sync_sale_orders_all, "_write_details", broken)

        with pytest.raises(HTTPException) as error:
            self.press()

        assert error.value.status_code == 502
        assert error.value.detail == "No se pudieron traer todos los pedidos de GBP. Probá de nuevo en un minuto."

    def test_when_everything_was_written_it_says_so(self, monkeypatch) -> None:
        wrote: list[str] = []
        fake_everything(monkeypatch, wrote, as_script=False)
        assert self.press()["mensaje"] == "Sincronización completada exitosamente"
        assert wrote == list(ALL_STEPS)

    def test_its_whole_wait_is_short(self) -> None:
        assert 20 <= pedidos_export_local.BUTTON_TURN_WAIT_SECONDS <= 30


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

    fake_gbp(monkeypatch)
    for name in ALL_STEPS:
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
