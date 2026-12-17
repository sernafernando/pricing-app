"""`app.core.advisory_lock.single_flight`: one run at a time across processes without going through PgBouncer.

The app engine goes through PgBouncer in transaction mode: a session advisory lock stays on whatever server connection
ran it (it leaks after a commit, the unlock may land on another one), and a lock kept by holding a transaction open is
killed by `idle_in_transaction_session_timeout` (120 s), dropping the lock mid-run. The lock must live on a connection
of its own to `DATABASE_URL_DIRECT` (no pool), with no transaction open, unlocked and closed in `finally`.
Real PostgreSQL."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core import advisory_lock
from app.core.config import settings
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

KEY = 84_217_990  # test-only key, outside every key the app takes
HOLDER = text(
    "SELECT a.pid, a.state FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
    "WHERE l.locktype = 'advisory' AND l.objid = :k AND l.granted"
)


@pytest.fixture()
def pg(monkeypatch):
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    monkeypatch.setattr(settings, "DATABASE_URL_DIRECT", POSTGRES_TEST_URL)
    engine = create_engine(POSTGRES_TEST_URL, poolclass=NullPool)
    yield engine
    engine.dispose()


def _holders(engine):
    with engine.connect() as conn:
        return conn.execute(HOLDER, {"k": KEY}).all()


def test_the_lock_is_held_with_no_transaction_open_and_released_after(pg) -> None:
    with advisory_lock.single_flight(KEY) as blocked:
        assert blocked is None
        holders = _holders(pg)
    assert len(holders) == 1
    assert holders[0].state == "idle"  # never 'idle in transaction': nothing for the 120 s timeout to kill
    assert _holders(pg) == []


def test_a_second_run_is_told_locked_while_the_first_holds_it(pg) -> None:
    with advisory_lock.single_flight(KEY) as first:
        with advisory_lock.single_flight(KEY) as second:
            assert (first, second) == (None, advisory_lock.LOCKED)
        assert len(_holders(pg)) == 1  # the refused run never touched the holder's lock
    assert _holders(pg) == []


def test_a_failing_run_frees_the_lock(pg) -> None:
    with pytest.raises(RuntimeError):
        with advisory_lock.single_flight(KEY):
            raise RuntimeError("boom")
    assert _holders(pg) == []
    with advisory_lock.single_flight(KEY) as again:
        assert again is None


def test_without_a_direct_url_nothing_runs(pg, monkeypatch) -> None:
    monkeypatch.setattr(settings, "DATABASE_URL_DIRECT", None)
    with advisory_lock.single_flight(KEY) as blocked:
        assert blocked == advisory_lock.NO_DIRECT_URL
        assert _holders(pg) == []


def test_the_lock_uses_the_direct_url_with_no_pool(pg, monkeypatch) -> None:
    created: list[tuple[str, object]] = []

    def spy(url, **kwargs):
        created.append((str(url), kwargs.get("poolclass")))
        return create_engine(url, **kwargs)

    monkeypatch.setattr(advisory_lock, "create_engine", spy)
    with advisory_lock.single_flight(KEY):
        pass
    assert created == [(POSTGRES_TEST_URL, NullPool)]


def test_not_postgres_always_runs_and_takes_no_lock(monkeypatch) -> None:
    monkeypatch.setattr(settings, "DATABASE_URL_DIRECT", None)
    monkeypatch.setattr(advisory_lock, "create_engine", lambda *a, **k: pytest.fail("no engine off Postgres"))
    with advisory_lock.single_flight(KEY, postgres=False) as blocked:
        assert blocked is None


def test_a_lost_lock_connection_does_not_turn_a_finished_run_into_an_error(pg) -> None:
    """The direct connection dies mid-run (server restart, network): its session ended, so the lock is already gone.
    The failed unlock must not replace the caller's outcome."""
    with advisory_lock.single_flight(KEY) as blocked:
        assert blocked is None
        (holder,) = _holders(pg)
        with pg.connect() as conn:
            assert conn.execute(text("SELECT pg_terminate_backend(:p)"), {"p": holder.pid}).scalar()
    assert _holders(pg) == []
