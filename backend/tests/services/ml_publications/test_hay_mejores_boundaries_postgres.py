"""pubml-promo-mejor S2/S3/S4 on Postgres: only candidates applicable now set the "hay mejores" flag, and the worker
handler `ml_promotions.hay_mejores_boundaries` re-runs it when a start or finish date passes (no sync event comes)
and every tick over currently flagged rows (stale-flag hygiene).

The pricing comparison is replaced by "every candidate it receives is better", so each test reads only the rule
under test: which candidates reach the comparison, and when.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import List

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.ml_publications import MlItemSalePrice, MlItemSellerPromotions
from app.models.worker_job_state import WorkerJobState
from app.services import ml_hay_mejores_pendientes as pendientes
from app.services import ml_promotions_hay_mejores as hay_mejores
from app.workers.context import WorkerContext
from app.workers.handlers import ml_hay_mejores as module

pytestmark = pytest.mark.postgres

T0 = datetime(2026, 11, 13, 15, 0, tzinfo=timezone.utc)
_HOLDER = text(
    "SELECT a.pid, a.state FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
    "WHERE l.locktype = 'advisory' AND l.objid = :k AND l.granted"
)


@pytest.fixture()
def db(mlpub_pg, monkeypatch):
    from tests.conftest import POSTGRES_TEST_URL, _restore_pristine_pg_types

    # The run's lock lives on its own direct connection (never the pooled PgBouncer one): same test database.
    monkeypatch.setattr(settings, "DATABASE_URL_DIRECT", POSTGRES_TEST_URL)

    _restore_pristine_pg_types([WorkerJobState.__table__])
    WorkerJobState.__table__.create(bind=mlpub_pg)
    monkeypatch.setattr(
        hay_mejores,
        "evaluar_mejores_candidatas",
        lambda _db, _mla, candidates, _baseline, **_k: hay_mejores.MejoresEvaluacion(
            mejores=[(c["id"], float(c["price"])) for c in candidates],
            status_quo={},
            candidatas=[],
            criterios={},
        ),
    )
    monkeypatch.setattr(hay_mejores, "_enqueue_catalog_competition_refresh", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "resolver_sell_in_out_para_mlas", lambda _db, _ids: None)
    factory = sessionmaker(bind=mlpub_pg)
    session = factory()
    try:
        yield session
    finally:
        session.close()


def _add(db, item_id: str, candidates: List[dict], *, flag: bool = False, descartado: str | None = None) -> None:
    db.add(
        MlItemSellerPromotions(
            item_id=item_id,
            candidate_count=len(candidates),
            started_promotion_keys=[],
            raw=[{"status": "candidate", "price": 900, **c} for c in candidates],
            hay_mejores_ofertas=flag,
            hay_mejores_descartado_fingerprint=descartado,
        )
    )
    db.add(MlItemSalePrice(item_id=item_id, amount=Decimal("1000.00"), raw={"amount": 1000}))
    db.commit()


def _flag(db, item_id: str) -> bool:
    db.expire_all()
    return bool(db.get(MlItemSellerPromotions, item_id).hay_mejores_ofertas)


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _handler(clock: _Clock) -> module.HayMejoresBoundariesHandler:
    return module.HayMejoresBoundariesHandler(now=clock)


def _ctx(clock: _Clock) -> WorkerContext:
    return WorkerContext(deadline=clock.now + timedelta(seconds=module.boundaries.deadline_seconds))


def _iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%S")  # naive, as ML sends it: UTC


class TestApplicableNow:
    def test_a_future_start_candidate_does_not_set_the_flag(self, db) -> None:
        _add(db, "MLA1", [{"id": "C-1", "type": "SMART", "start_date": _iso(T0 + timedelta(days=10))}])
        decision = hay_mejores.actualizar_hay_mejores_ofertas(db, "MLA1", now=T0)
        db.commit()
        assert decision is not None and decision.hay_mejores is False
        assert _flag(db, "MLA1") is False

    def test_a_non_writable_type_does_not_count(self, db) -> None:
        _add(db, "MLA1", [{"id": "C-1", "type": "DOD"}, {"id": "C-2", "type": "PRICE_MATCHING_MELI_ALL"}])
        hay_mejores.actualizar_hay_mejores_ofertas(db, "MLA1", now=T0)
        db.commit()
        assert _flag(db, "MLA1") is False

    def test_a_seller_campaign_counts_only_as_the_premium_of_the_month(self, db) -> None:
        _add(db, "MLA1", [{"id": "C-1", "type": "SELLER_CAMPAIGN", "name": "PREMIUM OCTUBRE"}])
        _add(db, "MLA2", [{"id": "C-2", "type": "SELLER_CAMPAIGN", "name": "PREMIUM NOVIEMBRE"}])
        for item_id in ("MLA1", "MLA2"):
            hay_mejores.actualizar_hay_mejores_ofertas(db, item_id, now=T0)
        db.commit()
        assert (_flag(db, "MLA1"), _flag(db, "MLA2")) == (False, True)

    def test_an_applicable_candidate_still_sets_it(self, db) -> None:
        _add(db, "MLA1", [{"id": "C-1", "type": "DEAL", "start_date": _iso(T0 - timedelta(days=1))}])
        hay_mejores.actualizar_hay_mejores_ofertas(db, "MLA1", now=T0)
        db.commit()
        assert _flag(db, "MLA1") is True


class TestBoundariesHandler:
    def _settle(self, db, clock: _Clock) -> None:
        """First run: the catch-up (nothing flagged here) records `checked_until`."""
        result = _handler(clock).run(_ctx(clock))
        assert result.success and result.detail["catchup"] is True

    def test_the_flag_is_set_once_the_start_passes(self, db) -> None:
        start = T0 + timedelta(hours=1)
        _add(db, "MLA1", [{"id": "C-1", "type": "SMART", "start_date": _iso(start)}])
        _add(db, "MLA2", [{"id": "C-2", "type": "SMART", "start_date": _iso(T0 + timedelta(days=10))}])
        hay_mejores.actualizar_hay_mejores_ofertas(db, "MLA1", now=T0)
        db.commit()
        clock = _Clock(T0)
        self._settle(db, clock)
        assert _flag(db, "MLA1") is False

        clock.now = start + timedelta(minutes=5)
        result = _handler(clock).run(_ctx(clock))
        assert result.success and result.detail == {"recomputed": 1, "changed": 1, "catchup": False}
        assert _flag(db, "MLA1") is True and _flag(db, "MLA2") is False

        # No new date crossing: the periodic flagged pass still re-runs MLA1 (idempotent, unchanged).
        clock.now += timedelta(minutes=5)
        detail = _handler(clock).run(_ctx(clock)).detail
        assert detail == {"recomputed": 1, "changed": 0, "catchup": False}
        assert _flag(db, "MLA1") is True

    def test_an_expired_candidate_clears_the_flag(self, db) -> None:
        finish = T0 + timedelta(hours=1)
        _add(db, "MLA1", [{"id": "C-1", "type": "DEAL", "finish_date": _iso(finish)}])
        hay_mejores.actualizar_hay_mejores_ofertas(db, "MLA1", now=T0)
        db.commit()
        assert _flag(db, "MLA1") is True
        clock = _Clock(T0 - timedelta(minutes=1))
        _handler(clock).run(_ctx(clock))  # catch-up recomputes it at T0-1m: still applicable
        assert _flag(db, "MLA1") is True

        clock.now = finish + timedelta(minutes=1)
        result = _handler(clock).run(_ctx(clock))
        assert result.detail == {"recomputed": 1, "changed": 1, "catchup": False}
        assert _flag(db, "MLA1") is False

    def test_the_catch_up_recomputes_the_stale_flags_once(self, db) -> None:
        # Flagged under the old rule (every candidate counted): a future candidate and a non-writable one.
        _add(db, "MLA1", [{"id": "C-1", "type": "SMART", "start_date": _iso(T0 + timedelta(days=10))}], flag=True)
        _add(db, "MLA2", [{"id": "C-2", "type": "DOD"}], flag=True)
        _add(db, "MLA3", [{"id": "C-3", "type": "SMART"}], flag=True)
        _add(db, "MLA4", [{"id": "C-4", "type": "SMART", "start_date": _iso(T0 + timedelta(days=10))}])
        clock = _Clock(T0)
        result = _handler(clock).run(_ctx(clock))
        assert result.detail == {"recomputed": 3, "changed": 2, "catchup": True}
        assert [_flag(db, i) for i in ("MLA1", "MLA2", "MLA3", "MLA4")] == [False, False, True, False]
        state = db.get(WorkerJobState, module.HANDLER_NAME).detail
        assert state["rules_version"] == module.RULES_VERSION and state["checked_until"] == T0.isoformat()

        # MLA3 stayed flagged: the next tick's flagged pass re-runs it (still true under the mock).
        clock.now += timedelta(minutes=5)
        assert _handler(clock).run(_ctx(clock)).detail == {"recomputed": 1, "changed": 0, "catchup": False}
        assert _flag(db, "MLA3") is True

    def test_a_stale_flag_without_date_crossing_clears_on_the_next_tick(self, db, monkeypatch) -> None:
        """Price/markup drift: still flagged, no start/finish in the window — hygiene pass clears it."""
        _add(db, "MLA1", [{"id": "C-1", "type": "SMART"}], flag=True)
        clock = _Clock(T0)
        self._settle(db, clock)
        assert _flag(db, "MLA1") is True

        monkeypatch.setattr(
            hay_mejores,
            "evaluar_mejores_candidatas",
            lambda *_a, **_k: hay_mejores.MejoresEvaluacion(mejores=[], status_quo={}, candidatas=[], criterios={}),
        )
        clock.now += timedelta(minutes=5)
        result = _handler(clock).run(_ctx(clock))
        assert result.detail == {"recomputed": 1, "changed": 1, "catchup": False}
        assert _flag(db, "MLA1") is False

    def test_a_run_stopped_by_its_deadline_resumes_after_its_cursor(self, db, monkeypatch) -> None:
        monkeypatch.setattr(module, "BATCH", 1)
        for item_id in ("MLA1", "MLA2", "MLA3"):
            _add(db, item_id, [{"id": f"C-{item_id}", "type": "DOD"}], flag=True)
        clock = _Clock(T0)
        calls = {"n": 0}

        def stop_after_first() -> bool:
            calls["n"] += 1
            return calls["n"] > 1

        ctx = WorkerContext(deadline=T0 + timedelta(minutes=2), stop_requested=stop_after_first)
        first = _handler(clock).run(ctx)
        assert first.detail["complete"] is False and first.detail["cursor"] == "MLA1"
        assert [_flag(db, i) for i in ("MLA1", "MLA2", "MLA3")] == [False, True, True]

        second = _handler(clock).run(_ctx(clock))
        assert second.detail == {"recomputed": 2, "changed": 2, "catchup": True}
        assert [_flag(db, i) for i in ("MLA1", "MLA2", "MLA3")] == [False, False, False]

    def test_the_premium_of_the_new_month_sets_the_flag_when_the_month_starts_in_argentina(self, db) -> None:
        """Verifier B1: ML's naive dates read as UTC cross 3 h before the Argentina month starts; at that crossing
        the campaign is still "next month's Premium". The month start itself must re-run the flag."""
        _add(
            db,
            "MLA1",
            [
                {
                    "id": "C-DIC",
                    "type": "SELLER_CAMPAIGN",
                    "name": "PREMIUM DICIEMBRE",
                    "start_date": "2026-12-01T00:00:00",
                }
            ],
        )
        _add(db, "MLA2", [{"id": "C-NOV", "type": "SELLER_CAMPAIGN", "name": "PREMIUM NOVIEMBRE"}])
        clock = _Clock(datetime(2026, 11, 30, 20, tzinfo=timezone.utc))
        hay_mejores.actualizar_hay_mejores_ofertas(db, "MLA2", now=clock.now)
        db.commit()
        _handler(clock).run(_ctx(clock))  # catch-up: MLA2 flagged under November's rule
        assert (_flag(db, "MLA1"), _flag(db, "MLA2")) == (False, True)
        # Every 5 minutes until Dec 1st 00:05 in Argentina (03:05 UTC).
        while clock.now < datetime(2026, 12, 1, 3, 5, tzinfo=timezone.utc):
            clock.now += timedelta(minutes=5)
            assert _handler(clock).run(_ctx(clock)).success
        assert (_flag(db, "MLA1"), _flag(db, "MLA2")) == (True, False)

    def test_a_tick_is_skipped_while_another_run_holds_the_lock(self, db, mlpub_pg) -> None:
        _add(db, "MLA1", [{"id": "C-1", "type": "DOD"}], flag=True)
        clock = _Clock(T0)
        with mlpub_pg.connect() as other:
            assert other.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": module.RUN_LOCK_KEY}).scalar()
            result = _handler(clock).run(_ctx(clock))
            assert result.success and result.detail == {"skipped": "locked"}
            assert _flag(db, "MLA1") is True  # nothing recomputed
            other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": module.RUN_LOCK_KEY})
        result = _handler(clock).run(_ctx(clock))
        assert result.detail == {"recomputed": 1, "changed": 1, "catchup": True}
        assert _flag(db, "MLA1") is False
        # The run released its lock: another session can take it.
        with mlpub_pg.connect() as other:
            assert other.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": module.RUN_LOCK_KEY}).scalar()
            other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": module.RUN_LOCK_KEY})

    def test_a_failure_is_reported_not_raised(self, db, monkeypatch) -> None:
        def boom(*_a, **_k):
            raise RuntimeError("db down")

        monkeypatch.setattr(module, "_read_state", boom)
        clock = _Clock(T0)
        result = _handler(clock).run(_ctx(clock))
        assert result.success is False and "db down" in result.error
        with db.get_bind().connect() as other:
            assert other.execute(_HOLDER, {"k": module.RUN_LOCK_KEY}).all() == []  # a failed run frees the lock

    def test_the_lock_is_held_with_no_transaction_open_while_the_run_works(self, db, mlpub_pg, monkeypatch) -> None:
        """Through PgBouncer a session lock leaks across transactions; pinning it with an open transaction gets the
        connection killed by idle_in_transaction_session_timeout (120 s) mid-run, dropping the lock. While the run
        works, the lock's connection must be idle, not idle in a transaction, and not one the run's sessions use."""
        seen: dict = {}
        read_state = module._read_state

        def probe(session):
            seen["session_pid"] = session.execute(text("SELECT pg_backend_pid()")).scalar()
            with mlpub_pg.connect() as other:
                seen["holders"] = other.execute(_HOLDER, {"k": module.RUN_LOCK_KEY}).all()
            return read_state(session)

        monkeypatch.setattr(module, "_read_state", probe)
        clock = _Clock(T0)
        assert _handler(clock).run(_ctx(clock)).success
        assert len(seen["holders"]) == 1
        pid, state = seen["holders"][0]
        assert state == "idle" and pid != seen["session_pid"]

    def test_without_a_direct_url_the_tick_does_nothing(self, db, monkeypatch) -> None:
        _add(db, "MLA1", [{"id": "C-1", "type": "DOD"}], flag=True)
        monkeypatch.setattr(settings, "DATABASE_URL_DIRECT", None)
        clock = _Clock(T0)
        result = _handler(clock).run(_ctx(clock))
        assert result.success is False and result.detail == {"skipped": "no_direct_url"}
        assert _flag(db, "MLA1") is True  # nothing recomputed without a safe lock


class TestPendingIds:
    """Costo SI changed (owner L15, orchestrator Q8 (a)): the drain appends the MLAs to `pending_ids`; the next tick
    recomputes them in either branch and removes only what it processed."""

    def _settle(self, db, clock: _Clock) -> None:
        assert _handler(clock).run(_ctx(clock)).detail["catchup"] is True

    def _agregar(self, db, ids: List[str]) -> None:
        pendientes.agregar(db, ids)
        db.commit()

    def _pending(self, db) -> List[str]:
        db.expire_all()
        return pendientes.pendientes(db)

    def test_a_pending_mla_is_recomputed_on_the_next_tick_and_removed(self, db) -> None:
        """Not flagged, no date crossing: only the costo SI change brings it to the recompute."""
        _add(db, "MLA1", [{"id": "C-1", "type": "SMART"}])
        _add(db, "MLA2", [{"id": "C-2", "type": "SMART"}])
        clock = _Clock(T0)
        self._settle(db, clock)
        assert _flag(db, "MLA1") is False

        self._agregar(db, ["MLA1"])
        clock.now += timedelta(minutes=5)
        result = _handler(clock).run(_ctx(clock))
        assert result.detail == {"recomputed": 1, "changed": 1, "catchup": False}
        assert (_flag(db, "MLA1"), _flag(db, "MLA2")) == (True, False)
        assert self._pending(db) == []

    def test_the_catch_up_also_takes_the_pending_mlas(self, db) -> None:
        _add(db, "MLA1", [{"id": "C-1", "type": "SMART"}])
        self._agregar(db, ["MLA1"])
        clock = _Clock(T0)
        assert _handler(clock).run(_ctx(clock)).detail == {"recomputed": 1, "changed": 1, "catchup": True}
        assert _flag(db, "MLA1") is True
        assert self._pending(db) == []

    def test_a_pending_id_before_a_resumed_cursor_stays_pending_until_processed(self, db) -> None:
        _add(db, "MLA1", [{"id": "C-1", "type": "SMART"}])
        _add(db, "MLA7", [{"id": "C-7", "type": "SMART"}])
        clock = _Clock(T0)
        self._settle(db, clock)
        # A window stopped by its deadline after MLA5; both MLAs became pending meanwhile.
        module._write_state(db, {"window_until": (T0 + timedelta(minutes=5)).isoformat(), "cursor": "MLA5"})
        self._agregar(db, ["MLA1", "MLA7"])

        clock.now += timedelta(minutes=10)
        assert _handler(clock).run(_ctx(clock)).detail == {"recomputed": 1, "changed": 1, "catchup": False}
        assert (_flag(db, "MLA1"), _flag(db, "MLA7")) == (False, True)
        assert self._pending(db) == ["MLA1"]

        clock.now += timedelta(minutes=5)
        _handler(clock).run(_ctx(clock))
        assert _flag(db, "MLA1") is True
        assert self._pending(db) == []

    def test_an_id_appended_during_the_run_stays_pending(self, db, mlpub_pg, monkeypatch) -> None:
        monkeypatch.setattr(module, "BATCH", 1)
        for item_id in ("MLA1", "MLA2", "MLA9"):
            _add(db, item_id, [{"id": f"C-{item_id}", "type": "SMART"}])
        clock = _Clock(T0)
        self._settle(db, clock)
        self._agregar(db, ["MLA1", "MLA2"])
        calls = {"n": 0}

        def drain_between_chunks() -> bool:
            """Called before each chunk, outside its transaction: a costo SI drain commits MLA9 there."""
            calls["n"] += 1
            if calls["n"] == 2:
                with sessionmaker(bind=mlpub_pg)() as other:
                    pendientes.agregar(other, ["MLA9"])
                    other.commit()
            return False

        clock.now += timedelta(minutes=5)
        ctx = WorkerContext(deadline=clock.now + timedelta(minutes=2), stop_requested=drain_between_chunks)
        assert _handler(clock).run(ctx).detail == {"recomputed": 2, "changed": 2, "catchup": False}
        assert self._pending(db) == ["MLA9"]
        assert _flag(db, "MLA9") is False  # waits for the next tick

        clock.now += timedelta(minutes=5)
        _handler(clock).run(_ctx(clock))
        assert _flag(db, "MLA9") is True and self._pending(db) == []


class TestCrossingSelection:
    def test_only_items_whose_candidate_dates_fall_in_the_window(self, db) -> None:
        since, until = T0, T0 + timedelta(minutes=5)
        _add(db, "MLA1", [{"id": "a", "type": "SMART", "start_date": _iso(T0 + timedelta(minutes=2))}])
        _add(db, "MLA2", [{"id": "b", "type": "DEAL", "finish_date": "2026-11-13T12:03:00-03:00"}])
        _add(db, "MLA3", [{"id": "c", "type": "SMART", "start_date": _iso(T0)}])  # exactly `since`: last window
        _add(db, "MLA4", [{"id": "d", "type": "SMART", "start_date": _iso(T0 + timedelta(minutes=6))}])
        _add(db, "MLA5", [{"id": "e", "type": "SMART", "start_date": "not a date"}])
        assert hay_mejores.items_con_candidatas_que_cruzan(db, since, until) == ["MLA1", "MLA2"]

    def test_a_month_start_selects_every_item_with_a_seller_campaign_candidate(self, db) -> None:
        _add(db, "MLA1", [{"id": "a", "type": "SELLER_CAMPAIGN", "name": "PREMIUM DICIEMBRE"}])
        _add(db, "MLA2", [{"id": "b", "type": "SMART"}])
        month_start = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
        assert hay_mejores.items_con_candidatas_que_cruzan(db, month_start - timedelta(minutes=5), month_start) == [
            "MLA1"
        ]
        assert hay_mejores.items_con_candidatas_que_cruzan(db, month_start, month_start + timedelta(minutes=5)) == []

    def test_a_date_only_finish_crosses_at_the_end_of_its_day(self, db) -> None:
        _add(db, "MLA1", [{"id": "a", "type": "DEAL", "finish_date": "2026-11-13"}])
        midnight = datetime(2026, 11, 14, tzinfo=timezone.utc)
        assert hay_mejores.items_con_candidatas_que_cruzan(db, midnight - timedelta(minutes=5), midnight) == ["MLA1"]
        assert hay_mejores.items_con_candidatas_que_cruzan(db, T0, T0 + timedelta(minutes=5)) == []
