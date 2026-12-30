"""`ml_claims.read`: which claims are due, and what happens when ML does not answer."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.models.rma_claim_ml import RmaClaimML
from app.services.ml_claims import pending
from app.workers.context import WorkerContext
from app.workers.handlers import ml_claims as module
from app.workers.handlers.ml_claims import PER_RUN, MlClaimsReadHandler
from tests.services.sell._schema import throwaway_schema

NOW = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


@pytest.fixture
def pg_session():
    with throwaway_schema("ml_claims", [RmaClaimML.__table__]) as engine, Session(engine) as session:
        yield session


@pytest.mark.postgres
def test_what_is_due_and_in_which_order(pg_session):
    def row(claim_id, read_ago, status="closed", ret=None, created=NOW, related=None, **data):
        read_at = None if read_ago is None else NOW - read_ago
        pg_session.add(
            RmaClaimML(
                claim_id=claim_id,
                status=status,
                read_at=read_at,
                return_data=None if ret is None else {"status": ret, **data},
                return_status=ret,
                related_entities=related,
                created_at=created,
            )
        )

    row(1, 2 * HOUR)  # a newer notice
    row(2, HOUR)  # read after its notice
    row(3, None)  # stored by a screen, never read whole
    row(4, 30 * HOUR, status="opened")
    row(5, 40 * HOUR, ret="shipped")
    row(6, 40 * HOUR, ret="delivered")
    old = NOW - pending.DAILY_FOR - HOUR
    row(7, 40 * HOUR, ret="shipped", created=old)  # past the 90 days it is asked once a week, never dropped
    row(16, 8 * 24 * HOUR, ret="shipped", created=old)
    row(17, 9 * 24 * HOUR, ret="delivered", intermediate_check=True, created=old)
    row(18, 200 * 24 * HOUR, ret="delivered", created=old)
    row(19, 30 * HOUR, related=["return"], created=old)  # ML listed a return and gave nothing
    row(20, 3 * HOUR, related=["return"])
    row(21, None, related=[{"entity_type": "return"}], created=old)
    row(8, 40 * HOUR)
    row(9, 3 * HOUR, status="opened")
    row(11, 50 * HOUR, ret="delivered", intermediate_check=True)
    row(12, 50 * HOUR, ret="delivered", intermediate_check=True, reviews=[{}])
    row(13, None, related=["return"])  # it lists a return that was never stored
    row(14, None, related=["change"])
    row(15, 35 * HOUR, ret="delivered", intermediate_check=True, reviews=[])
    row(10, None, status="opened")  # open, never read whole, with no notice and no return
    row(22, None, status="opened", ret="shipped")  # the same, though it has one
    row(23, None, ret="delivered")
    pg_session.query(RmaClaimML).filter_by(claim_id=23).update({"read_at": pending.TO_BE_READ})  # left half read
    pg_session.flush()
    noticed = {1: NOW - HOUR, 2: NOW - 2 * HOUR, 3: NOW - 3 * HOUR, 99: NOW}
    assert pending.due(pg_session, noticed, NOW) == [99, 1, 3, 23, 17, 16, 11, 5, 15, 4, 10, 13, 19, 21, 22]
    assert pending.last_read(pg_session, {9}) == 2 and pending.last_read(pg_session, set(range(30))) is None


@pytest.mark.postgres
@pytest.mark.parametrize("ret", [None, "pending", "delivered", "expired"])
@pytest.mark.parametrize("read_at", [None, pending.TO_BE_READ, NOW - timedelta(days=400), NOW - 25 * HOUR])
@pytest.mark.parametrize("status", ["opened", None, "one ML adds tomorrow"])
def test_every_claim_that_is_not_closed_is_read_again_without_a_notice(pg_session, status, read_at, ret):
    """ML closes claims whose notice never came: 9 of 10 open ones asked on 30/12 were closed."""
    long_ago = NOW - timedelta(days=400)
    pg_session.add(RmaClaimML(claim_id=1, status=status, read_at=read_at, return_status=ret, created_at=long_ago))
    pg_session.flush()
    assert pending.due(pg_session, {}, NOW) == [1]


@pytest.mark.postgres
def test_closed_claims_without_their_return(pg_session, monkeypatch):
    def row(claim_id, status="closed", reason="item_returned", read_ago=None, ret=None, related=None):
        read_at = None if read_ago is None else NOW - read_ago
        pg_session.add(
            RmaClaimML(
                claim_id=claim_id,
                status=status,
                resolution_reason=reason,
                read_at=read_at,
                return_status=ret,
                related_entities=related,
            )
        )

    row(1)  # closed long ago, never read whole
    row(2, read_ago=HOUR)  # read whole today by the reader that did not ask for it
    row(3, status="opened")
    row(4, status="opened", read_ago=HOUR)
    row(5, ret="delivered")
    row(6, reason="payment_refunded")
    row(7, reason="return_expired")  # from the past: the owner said yes to the returned ones only
    row(8, reason="return_expired", read_ago=30 * HOUR)
    row(11, reason=None, status="opened", read_ago=HOUR)  # open: it is read whole once a day anyway
    row(12, reason="coverage_decision")
    row(9, related=["return"])  # named: read whole, as before
    row(10)  # just told of: read whole
    pg_session.flush()
    assert pending.due(pg_session, {10: NOW}, NOW) == [10, 3, 9]
    assert pending.closed_without_return(pg_session, but={10, 3, 9}) == [1, 8, 2]
    monkeypatch.setattr(pending, "PAST_ENDINGS", None)  # what changes if the owner says yes to all of them
    assert pending.closed_without_return(pg_session, but={10, 3, 9}) == [12, 7, 6, 1, 8, 2]


@pytest.mark.postgres
def test_the_notices_of_claims_since_the_date_and_then_only_the_new_ones(pg_session):
    connection = pg_session.connection()
    connection.exec_driver_sql(
        "CREATE TEMP TABLE ml_activity (id bigint, topic text, resource text, occurred_at timestamptz)"
    )

    class Engine:
        @contextmanager
        def connect(self):
            yield connection

    def heard(notice_id, path, at, topic="post_purchase"):
        row = (notice_id, topic, f"/post-purchase/v1/claims/{path}", at)
        connection.exec_driver_sql("INSERT INTO ml_activity VALUES (%s, %s, %s, %s)", row)

    heard(5000, "11", NOW - HOUR)
    heard(5001, "11", NOW)
    heard(5002, "12", NOW - 48 * HOUR)
    heard(5003, "13/actions-history", NOW)
    heard(5004, "14", NOW, topic="orders_v2")
    heard(5004, "9" * 25, NOW)  # not a claim's number
    notices = pending.Notices()
    assert notices.read(Engine(), NOW - HOUR) == {11: NOW}

    heard(4999, "15", NOW)  # saved before, seen after
    heard(5001 - pending.OVERLAP, "16", NOW)  # already behind: not asked again
    heard(5005, "11", NOW + HOUR)
    assert notices.read(Engine(), NOW - HOUR) == {11: NOW + HOUR, 15: NOW}

    heard(9000, "17", NOW)  # a long stop: it goes on from the last notice it read, not from the newest there is
    heard(90000, "18", NOW)
    assert {17, 18} <= notices.read(Engine(), NOW - HOUR).keys()


@pytest.fixture
def job(monkeypatch):
    """A handler over a made-up list of due claims; `answers` says which ones ML answers."""
    state = {"now": NOW, "due": [], "down": set(), "read": [], "stored": {}, "noticed": {}, "spends": timedelta(0)}
    state["no_return"], state["control"] = set(), None
    state["closed"], state["completed"], state["ml_has"] = [], [], {}

    def complete(claim_id):
        state["completed"].append(claim_id)
        state["now"] += state["spends"]
        outcome = state["ml_has"].get(claim_id, True)
        if outcome:
            state["closed"].remove(claim_id)
        return outcome

    def read(claim_id):
        state["read"].append(claim_id)
        state["now"] += state["spends"]
        if claim_id == state.get("raises"):
            raise ValueError("x")
        if claim_id in state["down"]:
            return None
        if claim_id not in state["no_return"]:
            state["stored"][claim_id] = state["now"]
        return SimpleNamespace(return_unanswered=claim_id in state["no_return"])

    @contextmanager
    def session():
        yield None

    monkeypatch.setattr(module.settings, "ML_WEBHOOK_DB_URL", "postgresql://x")
    monkeypatch.setattr(module.pending.Notices, "read", lambda self, engine, since: state["noticed"])
    monkeypatch.setattr(module.pending, "due", lambda db, noticed, now: list(state["due"]))
    monkeypatch.setattr(module.pending, "last_read", lambda db, but: state["control"])
    monkeypatch.setattr(
        module.pending, "closed_without_return", lambda db, but: [c for c in state["closed"] if c not in but]
    )
    handler = MlClaimsReadHandler(
        read=read, complete=complete, engine=lambda: None, session_factory=session, now=lambda: state["now"]
    )
    monkeypatch.setattr(handler, "_read_at", state["stored"].get)

    def run(spends=timedelta(0), **ctx):
        state["spends"] = spends
        state["read"].clear()
        state["completed"].clear()
        return handler.run(WorkerContext(deadline=state["now"] + timedelta(minutes=4), **ctx))

    state["run"] = run
    return state


def test_each_run_reads_a_few(job):
    job["due"] = list(range(1, 31))
    result = job["run"]()
    assert job["read"] == list(range(1, PER_RUN + 1))
    assert result.success and result.detail == {
        "due": 30,
        "waiting_retry": 0,
        "read": PER_RUN,
        "failed": 0,
        "return_unanswered": 0,
        "no_return": 0,
        "slowed_down": False,
    }


def test_the_closed_ones_fill_only_the_room_the_others_leave(job):
    job["due"], job["closed"] = list(range(1, 8)), list(range(100, 105))
    result = job["run"]()
    assert job["read"] == list(range(1, 8)) and job["completed"] == [100, 101, 102]
    assert result.success and result.detail["due"] == 12 and result.detail["read"] == PER_RUN
    job["due"] = list(range(200, 230))
    job["run"]()
    assert len(job["read"]) == PER_RUN and job["completed"] == []


def test_a_closed_one_without_a_return_is_asked_less_and_less_and_is_no_failure(job):
    job["closed"], job["ml_has"] = [1, 2, 3, 4], dict.fromkeys([1, 2, 3, 4], False)
    asked = []
    for hour in range(24 * 60):
        result = job["run"]()
        assert result.success and result.detail["failed"] == 0
        asked += [hour] * job["completed"].count(1)
        job["now"] += HOUR
    waits = [later - before for before, later in zip(asked, asked[1:])]
    assert asked[:3] == [0, 24, 72] and waits == sorted(waits) and waits[-1] == 24 * 7
    assert result.detail["return_unanswered"] == 0 and result.detail["no_return"] == 4
    job["ml_has"] = {}
    job["now"] += 24 * 7 * HOUR
    job["run"]()
    assert job["closed"] == []


def test_one_ml_says_has_no_return_is_no_longer_unanswered(job):
    job["due"], job["no_return"] = [1], {1}
    assert job["run"]().detail["return_unanswered"] == 1
    job["due"], job["closed"], job["ml_has"], job["now"] = [], [1], {1: False}, job["now"] + HOUR
    detail = job["run"]().detail
    assert (detail["return_unanswered"], detail["no_return"]) == (0, 1)


def test_when_ml_asks_to_slow_down_the_run_stops_and_waits(job, monkeypatch):
    job["due"], slow = list(range(1, 9)), {"at": None}
    monkeypatch.setattr(
        module.seriales_claims, "ml_asked_to_slow_down", lambda since: slow["at"] is not None and slow["at"] >= since
    )
    slow["at"] = job["now"]
    result = job["run"]()
    assert result.success and job["read"] == [1] and result.detail["slowed_down"] is True
    slow["at"] = None
    job["now"] += timedelta(minutes=4)
    assert job["run"]().detail == {"skipped": "ml_asked_to_slow_down"} and job["read"] == []
    job["now"] += timedelta(minutes=1)
    assert job["run"]().success and len(job["read"]) == 8


@pytest.fixture
def throttled(job, monkeypatch):
    """ML answers "too many requests" to every claim in `job["down"]`."""
    monkeypatch.setattr(
        module.seriales_claims, "ml_asked_to_slow_down", lambda since: bool(set(job["read"][-1:]) & set(job["down"]))
    )
    return job


def test_an_endless_slow_down_is_an_outage_and_the_runs_it_skips_say_so_too(throttled):
    job = throttled
    job["due"] = job["down"] = list(range(1, 9))
    outcomes = []
    for _ in range(120):
        outcomes.append(job["run"]().success)
        assert len(job["read"]) <= 1
        job["now"] += timedelta(minutes=1)
    assert outcomes.index(False) <= 60 and not any(outcomes[outcomes.index(False) :])
    job["down"], job["now"] = [], job["now"] + HOUR
    assert job["run"]().success and len(job["read"]) == 8


def test_a_slow_down_while_asking_whether_ml_is_down_counts(job, monkeypatch):
    job["due"], job["down"], job["control"] = [1, 2, 3], {1, 2, 3}, 50
    monkeypatch.setattr(module.seriales_claims, "ml_asked_to_slow_down", lambda since: job["read"][-1:] == [50])
    result = job["run"]()
    assert job["read"] == [1, 2, 3, 50] and result.detail["slowed_down"] is True
    job["now"] += timedelta(minutes=1)
    job["run"]()
    assert job["read"] == []


def test_ml_down_while_completing_the_closed_ones_is_an_outage(job):
    job["closed"], job["ml_has"] = [1, 2, 3, 4], dict.fromkeys([1, 2, 3, 4], None)
    result = job["run"]()
    assert not result.success and job["completed"] == [1, 2, 3]
    job["ml_has"], job["now"] = {}, job["now"] + HOUR
    assert job["run"]().success and job["closed"] == []


def test_one_that_fails_waits_longer_each_time_and_lets_the_others_go(job):
    job["due"], job["down"] = [1, 2], {1}
    assert job["run"]().success
    assert job["read"] == [1, 2]
    job["run"]()
    assert job["read"] == [2]
    job["now"] += timedelta(minutes=5)
    job["run"]()
    assert job["read"] == [1, 2]
    job["now"] += timedelta(minutes=9)
    job["run"]()
    assert job["read"] == [2]
    job["now"], job["down"] = job["now"] + timedelta(minutes=1), set()
    job["run"]()
    job["run"]()
    assert job["read"] == [1, 2]


def test_a_long_outage_is_reported_and_costs_an_hour_at_most(job):
    job["due"] = job["down"] = [1, 2, 3, 4]
    assert not job["run"]().success and job["read"] == [1, 2, 3]
    job["due"] = [1, 2, 3]
    for _ in range(12):
        job["now"] += timedelta(hours=1)
        result = job["run"]()
        assert job["read"] == [1, 2, 3] and not result.success and result.error
    job["down"], job["now"] = [], job["now"] + timedelta(hours=1)
    assert job["run"]().success and job["read"] == [1, 2, 3]


def test_the_outage_ends_when_its_claims_are_read_from_a_screen(job):
    job["due"] = job["down"] = [1, 2, 3]
    assert not job["run"]().success
    job["due"] = []
    assert job["run"]().success


def test_claims_ml_never_answers_do_not_hold_the_others(job):
    job["due"], job["down"] = list(range(1, 22)), set(range(1, 21))
    for _ in range(30):
        job["run"]()
        job["now"] += timedelta(minutes=1)
    assert 21 in job["stored"]


def test_one_claim_ml_never_answers_is_not_an_outage(job):
    job["due"] = job["down"] = [1]
    for _ in range(5):
        assert job["run"]().success and job["read"] == [1]
        job["now"] += timedelta(hours=1)


def _hours_read(job, claim_id, hours):
    """In which of the next `hours` runs, one an hour, the claim was asked for; none of them may say it failed."""
    asked = []
    for hour in range(hours):
        assert job["run"]().success
        asked += [hour] * job["read"].count(claim_id)
        job["now"] += HOUR
    return asked


def test_returns_ml_does_not_answer_are_asked_less_and_less_and_are_no_failure(job):
    job["due"] = [1, 2, 3, 4]
    job["no_return"] = {1, 2, 3, 4}
    result = job["run"]()
    assert result.success and result.detail["return_unanswered"] == 4 and result.detail["failed"] == 0
    asked = _hours_read(job, 1, 24 * 60)
    waits = [later - before for before, later in zip(asked[4:], asked[5:])]
    assert waits == sorted(waits) and waits[-1] == 24 and len(asked) < 70
    assert job["run"]().detail["return_unanswered"] == 4  # still told while it waits


def test_a_newer_notice_asks_for_the_return_again_and_starts_the_waits_over(job):
    job["due"], job["no_return"] = [1], {1}
    _hours_read(job, 1, 24 * 20)
    job["noticed"] = {1: job["now"]}
    job["now"] += timedelta(minutes=1)
    job["run"]()
    assert job["read"] == [1]
    job["now"] += timedelta(minutes=5)
    job["run"]()
    assert job["read"] == [1]
    job["no_return"] = set()
    job["now"] += timedelta(minutes=10)
    assert job["run"]().detail["return_unanswered"] == 0 and 1 in job["stored"]


@pytest.mark.parametrize("kind", ["no_return", "down"])
def test_a_notice_that_comes_while_it_is_being_read_is_not_lost(job, kind):
    job["due"], job[kind] = [1], {1}
    _hours_read(job, 1, 24 * 20)
    job["now"] += timedelta(days=8)
    started = job["now"]
    job["run"](spends=timedelta(minutes=1))
    job["noticed"] = {1: started + timedelta(seconds=30)}
    job["run"]()
    assert job["read"] == [1]


def test_claims_ml_never_answers_are_asked_for_ever_and_are_no_failure(job):
    job["due"], job["down"], job["control"] = [1, 2, 3], {1, 2, 3}, 50
    asked = _hours_read(job, 1, 24 * 60)
    waits = [later - before for before, later in zip(asked[4:], asked[5:])]
    assert waits == sorted(waits) and waits[-1] == 24
    job["down"], job["now"] = set(), job["now"] + 24 * HOUR
    job["run"]()
    assert {1, 2, 3} <= job["stored"].keys()


@pytest.mark.parametrize("never", [set(), {1, 2, 3}])
def test_after_an_outage_everything_is_asked_again_at_once(job, never):
    job["due"], job["control"] = list(range(1, 30)), 50
    job["down"] = {*range(1, 30), 50}
    for _ in range(24 * 60):
        assert not job["run"]().success
        job["now"] += timedelta(minutes=1)
    job["down"] = never
    for _ in range(65):
        job["run"]()
        job["now"] += timedelta(minutes=1)
        job["due"] = [claim_id for claim_id in job["due"] if claim_id not in job["stored"]]
    assert set(job["due"]) == never and job["run"]().success


def test_whether_ml_is_down_is_asked_in_the_next_run_when_this_one_has_no_time_left(job):
    job["due"], job["down"], job["control"] = [1, 2, 3], {1, 2, 3, 50}, 50
    assert job["run"](spends=timedelta(seconds=90)).success and job["read"] == [1, 2, 3]
    assert not job["run"]().success and job["read"] == [50]


def test_a_claim_ml_answers_ends_the_outage_though_its_return_is_missing(job):
    job["due"] = job["down"] = [1, 2, 3]
    assert not job["run"]().success
    job["due"], job["no_return"] = [1, 2, 3, 4], {4}
    assert job["run"]().success


def test_it_stops_at_the_deadline(job):
    job["due"] = [1, 2, 3]
    result = job["run"](spends=timedelta(minutes=3))
    assert job["read"] == [1, 2] and result.detail["read"] == 2


def test_a_newer_notice_ends_the_wait(job):
    job["due"], job["down"] = [1], {1}
    job["run"]()
    job["now"] += timedelta(minutes=1)
    job["run"]()
    assert job["read"] == []
    job["noticed"] = {1: job["now"]}
    job["run"]()
    assert job["read"] == [1]


def test_a_claim_that_breaks_the_reader_does_not_stop_the_others(job):
    job["due"], job["raises"] = [1, 2], 1
    assert job["run"]().detail == {
        "due": 2,
        "waiting_retry": 0,
        "read": 1,
        "failed": 1,
        "return_unanswered": 0,
        "no_return": 0,
        "slowed_down": False,
    }
    job["run"]()
    assert job["read"] == [2]


@pytest.mark.postgres
def test_only_a_reading_that_was_stored_counts(pg_session):
    @contextmanager
    def session():
        with Session(pg_session.get_bind()) as own:
            yield own
            own.commit()

    def store(claim_id):
        if claim_id == 1:
            with session() as own:
                own.query(RmaClaimML).filter_by(claim_id=1).update({"read_at": NOW})

    pg_session.add_all([RmaClaimML(claim_id=1), RmaClaimML(claim_id=2, read_at=NOW - HOUR)])
    pg_session.commit()
    handler = MlClaimsReadHandler(read=store, session_factory=session)
    assert [handler._read_whole(claim_id) for claim_id in (1, 2, 3)] == ["whole", "failed", "failed"]


@pytest.mark.postgres
def test_a_claim_left_to_be_read_again_was_not_read_whole(pg_session):
    @contextmanager
    def session():
        with Session(pg_session.get_bind()) as own:
            yield own
            own.commit()

    def half(claim_id):
        with session() as own:
            own.query(RmaClaimML).update({"read_at": pending.TO_BE_READ})
        return SimpleNamespace(return_unanswered=True)

    pg_session.add(RmaClaimML(claim_id=1))
    pg_session.commit()
    assert MlClaimsReadHandler(read=half, session_factory=session)._read_whole(1) == "unanswered"


@pytest.mark.postgres
def test_a_closed_claim_gets_its_return_and_keeps_the_rest(pg_session, monkeypatch):
    long_ago = datetime(2026, 5, 1, tzinfo=UTC)
    pg_session.add(
        RmaClaimML(
            claim_id=1, status="closed", resolution_reason="item_returned", detail_title="Stored", updated_at=long_ago
        )
    )
    pg_session.commit()

    @contextmanager
    def session():
        with Session(pg_session.get_bind()) as own:
            yield own
            own.commit()

    reader = module.seriales_claims
    monkeypatch.setattr(reader, "get_background_db", session)
    answer = {"id": 7, "status": "delivered", "shipments": [{"shipment_id": 9, "status": "delivered"}]}
    monkeypatch.setattr(reader, "_fetch_return", lambda client, claim_id: answer)
    assert pending.closed_without_return(pg_session, but=set()) == [1]
    assert reader.complete_missing_return(1) is True
    pg_session.expire_all()
    row = pg_session.query(RmaClaimML).one()
    assert (row.return_status, row.return_data["return_id"], row.detail_title) == ("delivered", 7, "Stored")
    assert row.updated_at == long_ago
    assert pending.closed_without_return(pg_session, but=set()) == []
    assert pending.due(pg_session, {}, NOW) == []  # it ended: there is nothing to follow
    row.return_status = None
    pg_session.commit()
    answer["status"] = "shipped"
    assert reader.complete_missing_return(1) is True
    pg_session.expire_all()
    assert pending.due(pg_session, {}, NOW) == [1]  # on its way: followed until it ends


def test_it_reads_with_the_reader_of_the_screens(monkeypatch):
    asked = []
    monkeypatch.setattr(module.seriales_claims, "_enrich_claim_via_http", asked.append)
    MlClaimsReadHandler()._read(7)
    assert asked == ["7"]
    monkeypatch.setattr(module.seriales_claims, "complete_missing_return", asked.append)
    MlClaimsReadHandler()._complete(8)
    assert asked == ["7", 8]


def test_it_stops_when_the_worker_does(job):
    job["due"] = [1, 2]
    job["run"](stop_requested=lambda: True)
    assert job["read"] == []


def test_without_the_ml_webhook_database_it_does_nothing(job, monkeypatch):
    monkeypatch.setattr(module.settings, "ML_WEBHOOK_DB_URL", None)
    assert job["run"]().detail == {"skipped": "ml_webhook_not_configured"}
