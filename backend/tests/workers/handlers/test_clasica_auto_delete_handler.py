"""`clasica.auto_delete` (odd/tasks/clasica-auto-delete.md): the ML worker runs the automatic Clásica price deletion once
a day at 06:30, after the 06:00 stock photo it reads. No cron."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta

from app.workers import registry
from app.workers.context import WorkerContext
from app.workers.handlers import clasica_auto_delete as module
from app.workers.handlers.clasica_auto_delete import auto_delete as handler


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=60), worker_name="w")


def _wire(monkeypatch, log: list, *, fail: bool = False, sync_calls: list | None = None) -> None:
    sync_calls = sync_calls if sync_calls is not None else []

    @contextmanager
    def session():
        yield "db"

    def sync(db, now, deadline=None):
        sync_calls.append((db, now.tzinfo is not None, deadline is not None))
        return {"written": 3}

    def run(db, today, now, deadline=None):
        if fail:
            raise RuntimeError("boom")
        log.append((db, today, now.tzinfo is not None, deadline is not None and deadline < now + timedelta(seconds=60)))
        return {"candidates": 4, "no_stock": 1, "paused": 1, "deleted": 2}

    monkeypatch.setattr(module, "get_background_db", session)
    monkeypatch.setattr(module.clasica_publicacion_mas_baja, "sync_clasica", sync)
    monkeypatch.setattr(module.clasica_auto_delete, "run_auto_delete", run)
    monkeypatch.setattr(module.board, "today_business", lambda: date(2026, 12, 21))


def test_daily_at_0630_after_the_stock_photo_in_the_ml_worker() -> None:
    assert handler.name == "clasica.auto_delete"
    assert handler.run_at_local == time(6, 30)
    assert handler.interval is None
    names = [h.name for h in registry.ML_PUBLICATIONS_REGISTRY]
    assert names.index("stock.snapshot") < names.index("clasica.auto_delete")
    assert "clasica.auto_delete" not in [h.name for h in registry.REGISTRY]


def test_run_reports_the_counts(monkeypatch) -> None:
    log: list = []
    sync_calls: list = []
    _wire(monkeypatch, log, sync_calls=sync_calls)

    result = handler.run(_ctx())

    assert result.success is True
    assert result.detail == {
        "fecha": "2026-12-21",
        "publicacion_mas_baja": {"written": 3},
        "candidates": 4,
        "no_stock": 1,
        "paused": 1,
        "deleted": 2,
    }
    assert sync_calls == [("db", True, True)]  # the lowest-publication sync runs first, in the same session
    assert log == [("db", date(2026, 12, 21), True, True)]  # the deadline leaves 30 s of margin


def test_a_failure_is_reported_and_the_job_stays_due(monkeypatch) -> None:
    _wire(monkeypatch, [], fail=True)

    result = handler.run(_ctx())

    assert result.success is False
    assert result.error == "RuntimeError: boom"
