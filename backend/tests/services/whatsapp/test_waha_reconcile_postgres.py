"""Reconcile: GET the session's messages since the last one seen and store them once (Postgres: ON CONFLICT)."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappPhone
from app.services.whatsapp.reconcile import OVERLAP, reconcile_phone
from app.services.whatsapp.waha_client import WahaError
from tests.services.whatsapp import waha_payloads as p

pytestmark = pytest.mark.postgres

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)
TABLES = [WhatsappPhone.__table__, WhatsappChat.__table__, WhatsappMessage.__table__]


@pytest.fixture
def sessions():
    from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types  # noqa: PLC0415

    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"wa_{uuid.uuid4().hex[:12]}"
    admin = create_engine(POSTGRES_TEST_URL)
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    _restore_pristine_pg_types(TABLES)
    WhatsappPhone.metadata.create_all(eng, tables=TABLES)
    factory = sessionmaker(bind=eng)

    @contextmanager
    def session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    try:
        with session() as db:
            db.add(WhatsappPhone(session="Ventas_General", label="General"))
            db.commit()
        yield session
    finally:
        eng.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


class FakeWaha:
    """GET-only double: serves `pages` for any offset, records every call."""

    def __init__(self, messages: list[dict[str, Any]], *, fail: Optional[WahaError] = None) -> None:
        self.messages = messages
        self.fail = fail
        self.calls: list[tuple] = []

    def messages_page(self, session: str, *, since: Optional[int], limit: int, offset: int) -> list[dict]:
        self.calls.append(("messages", session, since, limit, offset))
        if self.fail:
            raise self.fail
        hits = [m for m in self.messages if since is None or m["timestamp"] >= since]
        return hits[offset : offset + limit]

    def lids(self, session: str) -> dict[str, str]:
        self.calls.append(("lids", session))
        return {x["lid"]: x["pn"].split("@")[0] for x in p.LIDS}


def _phone(session) -> WhatsappPhone:
    with session() as db:
        return db.scalars(select(WhatsappPhone)).one()


def _rows(session) -> list[tuple]:
    with session() as db:
        q = select(WhatsappMessage.waha_id, WhatsappMessage.ack, WhatsappChat.chat_key).join(WhatsappChat)
        return sorted(db.execute(q).all())


def _run(session, waha, **kw) -> dict:
    return reconcile_phone(session, waha, _phone(session).id, now=NOW, **kw)


HISTORY = [
    p.message("A1", ts=1796200000),
    p.message("A2", ts=1796200060, from_me=True, ack=1),
    p.message("G1", ts=1796200120, chat=p.GROUP, participant=p.GROUP_MEMBER_LID),
    p.message("U1", ts=1796200180, chat=p.UNMAPPED_LID),
]


def test_first_run_backfills_everything_and_records_the_newest_seen(sessions) -> None:
    waha = FakeWaha(HISTORY)
    result = _run(sessions, waha, page_size=2)
    assert result == {"inserted": 4, "pages": 2, "complete": True}
    assert waha.calls[0] == ("messages", "Ventas_General", None, 2, 0)
    assert ("lids", "Ventas_General") in waha.calls
    assert [r[0].split("_")[-1] for r in _rows(sessions)] == ["A1", "U1", p.GROUP_MEMBER_LID, "A2"]
    phone = _phone(sessions)
    assert phone.reconciled_until == datetime.fromtimestamp(1796200180, UTC)
    assert phone.last_reconciled_at == NOW
    with sessions() as db:
        chats = {c.chat_key: c for c in db.scalars(select(WhatsappChat))}
    assert set(chats) == {p.CUSTOMER_PHONE, p.GROUP, p.UNMAPPED_LID}
    customer = chats[p.CUSTOMER_PHONE]
    assert (customer.peer_phone, customer.jid, customer.is_group) == (p.CUSTOMER_PHONE, p.CUSTOMER_LID, False)
    assert customer.last_inbound_at == datetime.fromtimestamp(1796200000, UTC)
    assert customer.last_outbound_at == customer.last_message_at == datetime.fromtimestamp(1796200060, UTC)


def test_next_run_asks_since_the_last_seen_minus_the_overlap_and_stores_nothing_twice(sessions) -> None:
    _run(sessions, FakeWaha(HISTORY))
    newer = p.message("A3", ts=1796200300)
    acked = p.message("A2", ts=1796200060, from_me=True, ack=3)
    waha = FakeWaha([*HISTORY[:1], acked, *HISTORY[2:], newer])
    result = _run(sessions, waha)
    since = int((datetime.fromtimestamp(1796200180, UTC) - OVERLAP).timestamp())
    assert waha.calls[0] == ("messages", "Ventas_General", since, 1000, 0)
    assert result["inserted"] == 1
    rows = _rows(sessions)
    assert len(rows) == 5
    assert [r[1] for r in rows if r[0].endswith("_A2")] == [3]
    assert _phone(sessions).reconciled_until == datetime.fromtimestamp(1796200300, UTC)


def test_an_older_ack_never_lowers_the_stored_one(sessions) -> None:
    _run(sessions, FakeWaha([p.message("A2", ts=1796200060, from_me=True, ack=3)]))
    _run(sessions, FakeWaha([p.message("A2", ts=1796200060, from_me=True, ack=1)]))
    assert [r[1] for r in _rows(sessions)] == [3]


def test_the_same_message_twice_in_one_page_is_stored_once(sessions) -> None:
    assert _run(sessions, FakeWaha([HISTORY[0], HISTORY[0]]))["inserted"] == 1


def test_a_stop_before_the_end_keeps_what_was_stored_and_where_the_pass_was_but_not_the_cursor(sessions) -> None:
    stops = iter([False, True])
    result = _run(sessions, FakeWaha(HISTORY), page_size=2, should_stop=lambda: next(stops))
    assert result == {"inserted": 2, "pages": 1, "complete": False}
    assert len(_rows(sessions)) == 2
    phone = _phone(sessions)
    assert (phone.reconciled_until, phone.pass_offset) == (None, 2)
    assert phone.pass_newest == datetime.fromtimestamp(1796200060, UTC)


def test_a_backfill_longer_than_one_run_resumes_and_finishes(sessions) -> None:
    """Every run is cut after one page: the pass resumes where it stopped instead of starting over."""
    waha = FakeWaha(HISTORY)
    results = []
    for _ in range(5):
        stops = iter([False, True])
        results.append(_run(sessions, waha, page_size=1, should_stop=lambda: next(stops)))
        if results[-1]["complete"]:
            break
    assert [r["complete"] for r in results] == [False, False, False, False, True]
    assert [c[4] for c in waha.calls if c[0] == "messages"] == [0, 1, 2, 3, 4]
    assert len(_rows(sessions)) == 4
    phone = _phone(sessions)
    assert phone.reconciled_until == datetime.fromtimestamp(1796200180, UTC)
    assert (phone.pass_offset, phone.pass_newest) == (None, None)


def test_a_waha_error_propagates_and_moves_nothing(sessions) -> None:
    with pytest.raises(WahaError):
        _run(sessions, FakeWaha(HISTORY, fail=WahaError("messages", status=503)))
    assert _rows(sessions) == []
    assert _phone(sessions).reconciled_until is None


def test_an_empty_session_completes_without_moving_the_cursor(sessions) -> None:
    assert _run(sessions, FakeWaha([])) == {"inserted": 0, "pages": 0, "complete": True}
    phone = _phone(sessions)
    assert (phone.reconciled_until, phone.last_reconciled_at) == (None, NOW)


def test_lids_are_read_only_when_a_page_has_an_unknown_lid(sessions) -> None:
    waha = FakeWaha([p.message("G1", chat=p.GROUP, participant=p.GROUP_MEMBER_LID)])
    _run(sessions, waha)
    assert [c for c in waha.calls if c[0] == "lids"] == []


def test_overlap_is_ten_minutes() -> None:
    assert OVERLAP == timedelta(minutes=10)
