"""`tienda_nube.orders` (tn-ventas-directo PR 1): every 10 minutes, all day, without cron. An empty `tn_orders` means
backfill (no filter); after that it polls from the newest stored TN update minus the overlap. A partial or failed fetch
writes nothing."""

# ruff: noqa: F811 -- the fixture is imported and used by name

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.workers.context import WorkerContext
from app.workers.handlers import tienda_nube_orders
from app.workers.handlers.tienda_nube_orders import orders as handler
from app.workers.registry import REGISTRY
from tests.services.tn_orders_pg import cliente, tn_order, tn_orders_pg  # noqa: F401


def ctx() -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=60))


def _count(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()


def test_it_is_registered_every_10_minutes_schedule_only_with_room_for_the_backfill() -> None:
    assert handler in REGISTRY
    assert handler.name == "tienda_nube.orders"
    assert handler.interval == timedelta(minutes=10)
    assert handler.channels == ()
    assert handler.run_at_local is None
    assert handler.deadline_seconds >= 7 * 20


@pytest.mark.postgres
def test_with_nothing_stored_it_backfills_the_whole_history(tn_orders_pg, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list = []

    def fetch(*, updated_at_min, deadline):
        asked.append(updated_at_min)
        return [tn_order(), tn_order(id=900002, number=502)], True

    monkeypatch.setattr(tienda_nube_orders, "fetch_orders", fetch)

    result = handler.run(ctx())

    assert asked == [None]
    assert result.success is True
    assert (result.detail["source"], result.detail["nuevas"]) == ("backfill", 2)
    assert _count(tn_orders_pg, "tn_orders") == 2
    with tn_orders_pg.connect() as conn:
        assert conn.execute(text("SELECT DISTINCT source FROM tn_order_events")).scalar_one() == "backfill"


@pytest.mark.postgres
def test_afterwards_it_polls_from_the_newest_update_minus_the_overlap(
    tn_orders_pg, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tienda_nube_orders, "fetch_orders", lambda **_: ([tn_order()], True))
    handler.run(ctx())
    asked: list = []

    def fetch(*, updated_at_min, deadline):
        asked.append(updated_at_min)
        return [tn_order(updated_at="2026-11-30T09:00:00+0000", payment_status="paid")], True

    monkeypatch.setattr(tienda_nube_orders, "fetch_orders", fetch)

    result = handler.run(ctx())

    assert asked == [datetime(2026, 11, 29, 14, 3, 45, tzinfo=UTC) - timedelta(minutes=15)]
    assert (result.detail["source"], result.detail["actualizadas"]) == ("poll", 1)
    assert _count(tn_orders_pg, "tn_order_events") == 2


@pytest.mark.postgres
def test_a_partial_fetch_writes_nothing(tn_orders_pg, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tienda_nube_orders, "fetch_orders", lambda **_: ([tn_order()], False))

    result = handler.run(ctx())

    assert result.success is False and "parcial" in result.error
    assert _count(tn_orders_pg, "tn_orders") == 0


@pytest.mark.postgres
def test_a_failed_fetch_writes_nothing(tn_orders_pg, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(**_):
        raise RuntimeError("TN 503")

    monkeypatch.setattr(tienda_nube_orders, "fetch_orders", boom)

    result = handler.run(ctx())

    assert result.success is False and "TN 503" in result.error
    assert _count(tn_orders_pg, "tn_orders") == 0


@pytest.mark.postgres
def test_after_storing_orders_it_links_their_customers(tn_orders_pg, monkeypatch: pytest.MonkeyPatch) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 7, cust_taxnumber="12345678")
    monkeypatch.setattr(
        tienda_nube_orders, "fetch_orders", lambda **_: ([tn_order(contact_identification="12.345.678")], True)
    )

    result = handler.run(ctx())

    assert result.detail["clientes"]["doc"] == 1
    with tn_orders_pg.connect() as conn:
        assert conn.execute(text("SELECT cliente_id FROM tn_orders")).scalar_one() == 7


@pytest.mark.postgres
def test_a_failing_customer_link_keeps_the_stored_orders_and_the_run_ok(
    tn_orders_pg, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tienda_nube_orders, "fetch_orders", lambda **_: ([tn_order()], True))

    def boom(db, **_):
        raise TypeError("payload raro")

    monkeypatch.setattr(tienda_nube_orders, "vincular_clientes", boom)

    result = handler.run(ctx())

    assert result.success is True and result.detail["clientes_error"] == "TypeError"
    assert _count(tn_orders_pg, "tn_orders") == 1
