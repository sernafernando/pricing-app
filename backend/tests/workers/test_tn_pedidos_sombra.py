"""`tienda_nube.orders_shadow` (tn-pedidos-sombra S5): every 10 minutes it builds the GBP order Pricing would send for
each new or changed TN order and compares the rows not yet `match` with GBP's own; it writes only `tn_order_gbp`.
Invented data on the SQLite `db`; neither GBP nor TN is called."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from app.models.tn_order_gbp import TnOrderGbp
from app.workers.context import WorkerContext
from app.workers.handlers import tn_pedidos_sombra
from app.workers.handlers.tn_pedidos_sombra import handler
from app.workers.registry import REGISTRY
from tests.services.tn_pedidos_sombra.conftest import TN_ID, seed_catalog, seed_gbp_order, seed_order


def ctx(*, stop=lambda: False, seconds: int = 60) -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=seconds), stop_requested=stop)


@pytest.fixture()
def shadow_db(db, monkeypatch: pytest.MonkeyPatch):
    seed_catalog(db)

    @contextmanager
    def _background_db():
        yield db

    monkeypatch.setattr(tn_pedidos_sombra, "get_background_db", _background_db)
    return db


def test_it_runs_every_10_minutes_and_is_schedule_only() -> None:
    assert handler in REGISTRY
    assert handler.name == "tienda_nube.orders_shadow"
    assert handler.interval == timedelta(minutes=10)
    assert handler.run_at_local is None
    assert handler.channels == ()


def test_a_run_builds_and_compares_and_reports_the_counts(shadow_db) -> None:
    now = datetime.now(UTC)
    seed_order(shadow_db, tn_created_at=now - timedelta(minutes=5), tn_updated_at=now - timedelta(minutes=1))
    seed_gbp_order(shadow_db, created=now - timedelta(minutes=4))

    result = handler.run(ctx())

    assert result.success is True
    assert result.detail == {"built": 1, "compared": 1, "errors": 0}
    shadow_db.expire_all()
    saved = shadow_db.get(TnOrderGbp, TN_ID)
    assert (saved.state, saved.comparison_status, saved.gbp_soh_id) == ("built", "match", 7001)


def test_a_stopping_worker_runs_nothing(shadow_db) -> None:
    seed_order(shadow_db)

    result = handler.run(ctx(stop=lambda: True))

    assert result.success is True and result.detail == {"skipped": "stopping"}
    assert shadow_db.query(TnOrderGbp).count() == 0


def test_a_run_with_no_time_left_runs_nothing(shadow_db) -> None:
    seed_order(shadow_db)

    result = handler.run(ctx(seconds=1))

    assert result.success is True and result.detail == {"skipped": "deadline"}
    assert shadow_db.query(TnOrderGbp).count() == 0


def test_a_failure_of_the_run_is_reported_without_the_error_text(shadow_db, monkeypatch) -> None:
    def boom(db, **kwargs):
        raise RuntimeError("contact: someone@example.com")

    monkeypatch.setattr(tn_pedidos_sombra, "run_shadow", boom)

    result = handler.run(ctx())

    assert result.success is False
    assert result.error == "RuntimeError"
