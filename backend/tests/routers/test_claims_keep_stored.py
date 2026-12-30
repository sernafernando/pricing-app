"""What ML does not answer never erases what `rma_claims_ml` already has.

The claims reader makes one call for the claim and up to seven more. Any of them can fail, and ml-webhook's proxy answers
200 with ML's error in the body, so a failure can look like an answer."""

from contextlib import contextmanager
from datetime import datetime, timezone

import httpx
import pytest

import app.routers.seriales_claims as claims
from app.models.rma_claim_ml import RmaClaimML
from app.services.ml_claims.pending import TO_BE_READ

CLAIM = "5000000001"
UNITS = [{"order_id": 2000000000000001, "item_id": "MLA1", "total_quantity": "2.0", "return_quantity": "1.0"}]
REVIEWS = [{"method": "triage", "resource_reviews": [{"product_condition": "unsaleable", "missing_quantity": 1}]}]
# ML's own words, always over a 200 (gbs, 30/12/2026)
ERROR = {
    "cause": None,
    "code": 404,
    "error": "not_found_error",
    "message": f"There is no associated return for claim {CLAIM}",
}
NOT_OURS = {
    "cause": None,
    "code": 401,
    "error": "unauthorized_request_error",
    "message": f"You are not authorized to obtain claim {CLAIM}",
}
TOO_MANY = {"cause": None, "code": 429, "error": "too_many_requests_error", "message": "Too Many Requests"}


def _answers(status: str = "opened", **changes) -> dict:
    base = {
        "": {
            "id": int(CLAIM),
            "type": "returns",
            "stage": "claim",
            "status": status,
            "reason_id": "PDD1",
            "resource_id": 2000000000000001,
            "resource": "order",
            "related_entities": ["return", "change"],
            "players": [{"role": "respondent", "available_actions": [{"action": "refund", "mandatory": True}]}],
            "last_updated": "2026-12-01T10:00:00.000-03:00",
        },
        "detail": {
            "title": "Title",
            "description": "Text",
            "problem": "Problem",
            "action_responsible": "seller",
            "due_date": "2026-12-09",
        },
        "reason": {
            "name": "broken",
            "detail": "It arrived broken",
            "settings": {"rules_engine_triage": ["defective"], "expected_resolutions": ["refund"]},
        },
        "expected-resolutions": [{"player_role": "complainant", "expected_resolution": "refund"}],
        "returns": {
            "id": 77,
            "status": "delivered",
            "subtype": "return_total",
            "status_money": "refunded",
            "refund_at": "shipped",
            "shipments": [
                {
                    "shipment_id": 900,
                    "status": "delivered",
                    "tracking_number": "T1",
                    "destination": {"name": "seller_address"},
                }
            ],
            "last_updated": "2026-12-01T09:00:00.000-03:00",
            "orders": UNITS,
            "intermediate_check": True,
            "related_entities": ["reviews"],
        },
        "reviews": {"reviews": REVIEWS},
        "changes": {"change_type": "replace", "status": "opened"},
        "messages": [
            {"message": "Hello", "date_created": "2026-12-01"},
            {"message": "Bye", "date_created": "2026-12-02"},
        ],
        "affects-reputation": {"affects_reputation": "affected", "has_incentive": True},
    }
    return {**base, **changes}


@pytest.fixture
def ml(monkeypatch, db):
    """`ml(...)` sets ML's answers and reads the claim, as opening it on the screen does."""
    current: dict = {}
    asked: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, params=None):
            resource = params["resource"]
            asked.append(resource)
            key = "reason" if "/reasons/" in resource else resource.split(f"/claims/{CLAIM}")[-1].strip("/")
            if resource == "/post-purchase/v1/returns/77/reviews":
                key = "reviews"
            answer = current[key]
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, int):
                return httpx.Response(answer, text="error")
            return httpx.Response(200, json=answer)

    @contextmanager
    def session():
        yield db
        db.flush()

    monkeypatch.setattr(claims.httpx, "Client", FakeClient)
    monkeypatch.setattr(claims, "get_background_db", session)

    def answer(**changes):
        current.clear()
        current.update(_answers(**changes))

    def read(**changes):
        answer(**changes)
        return claims._enrich_claim_via_http_attempt(CLAIM)

    read.asked, read.answer = asked, answer
    return read


def _row(db) -> RmaClaimML:
    db.expire_all()
    return db.query(RmaClaimML).filter(RmaClaimML.claim_id == int(CLAIM)).one()


RETURN_COLUMNS = ("return_data", "return_status", "return_shipment_status", "return_destination", "return_tracking")
FAILURES = [pytest.param(502, id="status"), pytest.param(ERROR, id="error-in-a-200")]


@pytest.mark.parametrize("failure", [*FAILURES, pytest.param(ValueError("x"), id="exception")])
def test_an_unanswered_return_keeps_the_stored_one(ml, db, failure):
    ml()
    before = {column: getattr(_row(db), column) for column in RETURN_COLUMNS}
    assert before["return_data"]["status_money"] == "refunded" and before["return_tracking"] == "T1"

    shown = ml(status="closed", returns=failure)

    row = _row(db)
    assert {column: getattr(row, column) for column in RETURN_COLUMNS} == before
    assert row.status == "closed"  # what ML did answer is saved
    assert shown.claim_return.status_money == "refunded"  # and the screen shows the return too


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize(
    "call, columns",
    [
        (
            "detail",
            (
                "detail_title",
                "detail_description",
                "detail_problem",
                "action_responsible",
                "nearest_due_date",
                "raw_detail",
            ),
        ),
        ("reason", ("reason_detail", "triage_tags", "expected_resolutions", "raw_reason")),
        ("expected-resolutions", ("expected_resolutions_detail",)),
        ("changes", ("change_data",)),
        ("messages", ("messages_total",)),
        ("affects-reputation", ("affects_reputation", "has_incentive")),
    ],
)
def test_no_other_unanswered_call_erases(ml, db, call, columns, failure):
    ml()
    before = {column: getattr(_row(db), column) for column in columns}
    assert None not in before.values()
    ml(**{call: failure})
    assert {column: getattr(_row(db), column) for column in columns} == before


def test_an_answer_still_replaces_what_was_stored(ml, db):
    ml()
    ml(
        returns={"id": 77, "status": "cancelled", "status_money": "available", "shipments": []},
        detail={"title": "New", "description": None, "problem": None, "action_responsible": None},
        messages=[],
    )
    row = _row(db)
    assert row.return_data["status_money"] == "available" and row.return_status == "cancelled"
    assert row.return_tracking is None
    assert (row.detail_title, row.detail_description, row.action_responsible) == ("New", None, None)
    assert row.messages_total == 0


def test_a_closed_claim_does_not_keep_who_had_to_act(ml, db):
    ml()
    ml(status="closed", detail=502)
    row = _row(db)
    assert row.action_responsible is None and row.nearest_due_date is None and row.detail_title == "Title"


def test_the_texts_of_another_reason_are_not_kept(ml, db):
    ml()
    ml(**{"": {**_answers()[""], "reason_id": "PNR2"}, "reason": 502})
    row = _row(db)
    assert row.reason_id == "PNR2" and row.triage_tags is None and row.raw_reason is None
    assert row.reason_detail == "Problem"


def test_the_summary_of_ml_webhook_does_not_erase_the_full_reading(ml, db):
    ml()
    claims._save_claim_to_cache(
        claims._build_claim_from_enriched_extra(
            {"claim_id": int(CLAIM), "status": "closed", "reason_id": "PDD1", "resource_id": 2000000000000001}
        )
    )
    row = _row(db)
    assert row.status == "closed" and row.return_status == "delivered"
    assert row.raw_claim["id"] == int(CLAIM) and row.raw_detail["title"] == "Title"
    assert row.related_entities and "return" in row.related_entities


@pytest.mark.parametrize("failure", FAILURES)
def test_a_claim_ml_does_not_answer_is_not_a_claim(ml, db, failure):
    ml()
    assert ml(**{"": failure}) is None
    assert _row(db).status == "opened"


def test_a_new_claim_whose_return_fails_is_saved_without_it(ml, db):
    assert ml(returns=502).claim_return is None
    assert _row(db).return_data is None


def test_the_units_given_back_and_the_review_are_kept(ml, db):
    shown = ml().claim_return
    stored = _row(db).return_data
    assert stored["orders"] == UNITS and stored["reviews"] == REVIEWS
    assert stored["intermediate_check"] is True and stored["last_updated"] == "2026-12-01T09:00:00.000-03:00"
    assert stored["shipments"][0]["shipment_id"] == 900
    assert claims._build_claim_from_db_cache(_row(db)).claim_return == shown


@pytest.mark.parametrize("failure", [*FAILURES, pytest.param(httpx.ReadTimeout("x"), id="timeout")])
def test_an_unanswered_review_keeps_the_stored_one(ml, db, failure):
    ml()
    ml(reviews=failure)
    row = _row(db)
    assert row.return_data["reviews"] == REVIEWS and row.return_data["orders"] == UNITS


def test_the_review_of_another_return_is_not_kept(ml, db):
    ml()
    ml(returns={"id": 78, "status": "pending"})
    assert _row(db).return_data["reviews"] is None


def test_the_review_is_asked_only_when_ml_names_it(ml, db):
    ml(returns={"id": 77, "status": "shipped", "related_entities": []})
    assert not [resource for resource in ml.asked if "/returns/77" in resource]


def test_a_return_stored_before_the_units_still_reads(ml, db):
    ml()
    row = _row(db)
    row.return_data = {"return_id": 77, "status": "delivered", "shipments": []}
    db.flush()
    read = claims._build_claim_from_db_cache(_row(db)).claim_return
    assert read.status == "delivered" and read.orders is None and read.reviews is None


def test_once_we_acted_the_old_due_date_does_not_stay(ml, db):
    ml()
    ml(**{"": {**_answers()[""], "players": []}, "detail": 502})
    row = _row(db)
    assert row.nearest_due_date is None and row.action_responsible is None and row.detail_title


def test_our_due_date_stays_when_ml_never_listed_a_mandatory_action(ml, db):
    optional = {
        **_answers()[""],
        "players": [{"role": "respondent", "available_actions": [{"action": "refund", "mandatory": False}]}],
    }
    ml(**{"": optional})
    ml(**{"": optional, "detail": 502})
    assert _row(db).action_responsible == "seller" and _row(db).nearest_due_date == "2026-12-09"


def test_when_another_has_to_act_it_stays(ml, db):
    waiting = {**_answers()[""], "players": []}
    ml(**{"": waiting, "detail": {**_answers()["detail"], "action_responsible": "mediator"}})
    ml(**{"": waiting, "detail": 502})
    assert _row(db).action_responsible == "mediator" and _row(db).nearest_due_date == "2026-12-09"


@pytest.mark.parametrize("call", ["returns", "reviews"])
def test_only_a_whole_reading_is_marked(ml, db, call):
    ml(**{call: 502})
    first = _row(db).read_at  # with the return but not its review, it is left to be read again
    assert (first and first.replace(tzinfo=timezone.utc)) == (TO_BE_READ if call == "reviews" else None)
    ml()
    first = _row(db).read_at
    assert first is not None and _row(db).resource_type == "order"
    ml(**{call: 502})
    assert _row(db).read_at == first
    ml()
    assert _row(db).read_at > first


def test_a_claim_without_return_is_read_whole(ml, db):
    claim = {**_answers()[""], "related_entities": []}
    ml(**{"": claim})
    assert _row(db).read_at is not None


@pytest.mark.parametrize(
    "reason, category",
    [
        ("PNR1", "Producto No Recibido"),
        ("PDD1", "Producto Diferente o Defectuoso"),
        ("CS1", "Compra Cancelada"),
        ("XX1", "XX1"),
    ],
)
def test_the_reading_gives_the_category_the_screen_filters_by(ml, db, reason, category):
    ml(**{"": {**_answers()[""], "reason_id": reason}})
    assert _row(db).reason_category == category


def test_the_sync_button_says_whether_it_is_an_order_or_a_shipment():
    from app.routers.claims_dashboard import _parse_search_claim

    assert _parse_search_claim({"id": 1, "resource": "shipment", "resource_id": 5})["resource_type"] == "shipment"
    assert _parse_search_claim({"id": 1})["resource_type"] is None


@pytest.mark.parametrize("call, unanswered", [("returns", True), ("reviews", True), ("detail", False)])
def test_the_reading_says_when_the_return_or_its_review_was_not_answered(ml, db, call, unanswered):
    ml()
    ml(**{call: 502})
    claim = claims._enrich_claim_via_http(CLAIM)
    assert claim.return_unanswered is unanswered and "return_unanswered" not in claim.model_dump()


# ML's answer for a claim whose return it no longer lists (gbs, 30/12/2026: 16 of 16 had one)
NOT_NAMED = {"related_entities": [], "status": "closed", "resolution": {"reason": "item_returned"}}


def _claim(**changes) -> dict:
    return {**_answers()[""], **changes}


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "opened", "resolution": None},
        {"resolution": {"reason": "item_returned"}},
        {"resolution": {"reason": "coverage_decision"}},
        {"resolution": {"reason": "one ML adds tomorrow"}},
    ],
)
def test_a_return_ml_does_not_name_is_asked_for_too(ml, db, changes):
    """How the claim ended does not tell either (gbs: three endings gave one with a return and one without)."""
    shown = ml(**{"": _claim(**{**NOT_NAMED, **changes})})
    row = _row(db)
    assert row.return_status == "delivered" and row.return_data["orders"] == UNITS
    assert row.return_data["reviews"] == REVIEWS and row.read_at is not None
    assert shown.claim_return.return_id == 77


@pytest.mark.parametrize("call", ["", "returns", "messages"])
def test_that_ml_asked_to_slow_down_is_remembered(ml, call, monkeypatch):
    monkeypatch.setattr(claims, "_slow_down_at", None)
    ml()
    assert not claims.ml_asked_to_slow_down(datetime(2026, 1, 1, tzinfo=timezone.utc))
    ml(**{call: TOO_MANY})
    assert claims.ml_asked_to_slow_down(datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert not claims.ml_asked_to_slow_down(datetime(2999, 1, 1, tzinfo=timezone.utc))


@pytest.mark.parametrize("named", [True, False])
def test_that_ml_has_no_return_is_an_answer_and_erases_nothing(ml, db, named):
    claim = _claim() if named else _claim(**NOT_NAMED)
    shown = ml(**{"": claim, "returns": ERROR})
    assert _row(db).read_at is not None and _row(db).return_status is None and not shown.return_unanswered
    ml()
    ml(**{"": claim, "returns": ERROR})
    assert _row(db).return_status == "delivered" and _row(db).return_tracking == "T1"


@pytest.mark.parametrize(
    "answer",
    [
        502,
        httpx.ReadTimeout("x"),
        {"message": "invalid_token", "error": "not_found", "status": 401, "cause": []},
        NOT_OURS,
        TOO_MANY,
        {"code": 500, "error": "internal_error", "message": "x"},
        [],
    ],
)
def test_another_error_is_not_ml_saying_there_is_no_return(ml, db, answer):
    assert ml(**{"": _claim(**NOT_NAMED), "returns": answer}).return_unanswered
    assert _row(db).read_at is None


@pytest.fixture
def stored(ml, db):
    """A closed claim stored long ago without its return; `ml` answers for it."""
    ml(**{"": _claim(**NOT_NAMED), "returns": 502})
    row = _row(db)
    row.detail_title, row.messages_total = "Stored title", 9
    row.updated_at = datetime(2026, 5, 1, tzinfo=timezone.utc)  # the screens compare it with ml-webhook's
    db.flush()
    ml.asked.clear()
    return row


def _columns(db) -> dict:
    row = _row(db)
    return {column.name: getattr(row, column.name) for column in RmaClaimML.__table__.columns}


def test_completing_a_closed_claim_touches_only_its_return(ml, db, stored):
    before = _columns(db)
    ml.answer(detail={"title": "Another"})
    assert claims.complete_missing_return(int(CLAIM)) is True
    after = _columns(db)
    changed = {name for name in after if after[name] != before[name]}
    assert changed == set(RETURN_COLUMNS)
    assert after["return_status"] == "delivered" and after["return_data"]["reviews"] == REVIEWS
    assert ml.asked == [f"/post-purchase/v2/claims/{CLAIM}/returns", "/post-purchase/v1/returns/77/reviews"]


@pytest.mark.parametrize("read_before", [None, datetime(2026, 12, 30, 15, tzinfo=timezone.utc)])
@pytest.mark.parametrize("status, goes_on", [("shipped", True), ("delivered", False)])
def test_completing_is_not_a_reading_of_the_claim(ml, db, stored, read_before, status, goes_on):
    """A notice that came meanwhile stays newer than `read_at`, and a return still on its way is followed."""
    stored.read_at = read_before
    db.flush()
    ml.answer(returns={"id": 77, "status": status})
    assert claims.complete_missing_return(int(CLAIM)) is True
    read_at = _row(db).read_at
    expected = read_before or (TO_BE_READ if goes_on else None)
    assert (read_at and read_at.replace(tzinfo=timezone.utc)) == expected


def test_a_review_that_fails_leaves_the_claim_to_be_completed_later(ml, db, stored):
    before = _columns(db)
    ml.answer(reviews=502)
    assert claims.complete_missing_return(int(CLAIM)) is None
    assert _columns(db) == before
    ml.answer(reviews=ERROR)  # ML says there is no review
    assert claims.complete_missing_return(int(CLAIM)) is True
    assert _row(db).return_data["reviews"] == []


def test_that_there_is_no_review_is_an_answer(ml, db):
    ml(reviews=ERROR)
    assert _row(db).read_at is not None and _row(db).return_data["reviews"] == []


@pytest.mark.parametrize("answer, outcome", [(ERROR, False), (502, None), (httpx.ReadTimeout("x"), None), ([], None)])
def test_completing_without_a_return_changes_nothing(ml, db, stored, answer, outcome):
    before = _columns(db)
    ml.answer(returns=answer)
    assert claims.complete_missing_return(int(CLAIM)) is outcome
    assert _columns(db) == before


def test_completing_never_replaces_a_stored_return(ml, db):
    ml()
    before = _columns(db)
    ml.answer(returns={"id": 78, "status": "cancelled"})
    claims.complete_missing_return(int(CLAIM))
    assert _columns(db) == before


def test_what_is_stored_is_the_same_by_both_roads(ml, db, stored):
    ml.answer()
    claims.complete_missing_return(int(CLAIM))
    completed = {name: value for name, value in _columns(db).items() if name.startswith("return_")}
    ml()
    assert {name: value for name, value in _columns(db).items() if name.startswith("return_")} == completed
