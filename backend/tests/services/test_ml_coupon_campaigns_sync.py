"""ml-coupon-campaigns T2: one sync of ML's seller coupon campaigns into `ml_coupon_campaigns` with a fake ML client.
The bodies are the shapes ML answered on 2026-12-11 (list and detail, `app_version=v2`)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from app.models.ml_coupon_campaign import MlCouponCampaign
from app.services.ml_coupon_campaigns import sync
from app.services.ml_publications.ml_http import OUTCOME_NO_TOKEN, MlResponse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ml_coupon_campaigns"
NOW = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 12, 11, 16, 0, tzinfo=timezone.utc)
SELLER = 111
LIST_PATH = f"/seller-promotions/users/{SELLER}"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def response(status: int, body: Any = None, *, error: Optional[str] = None) -> MlResponse:
    return MlResponse(
        endpoint=sync.FAMILY, status=status, body=body, headers={}, request_started_at=NOW, received_at=NOW, error=error
    )


class FakeClient:
    def __init__(self, answers: Dict[str, MlResponse]) -> None:
        self.answers = answers
        self.calls: List[tuple] = []

    def get(self, family: str, path: str, params: Any = None, **kwargs: Any) -> MlResponse:
        assert family == sync.FAMILY
        self.calls.append((path, dict(params or {})))
        return self.answers[path]


def ml_answers(**overrides: MlResponse) -> Dict[str, MlResponse]:
    answers = {
        LIST_PATH: response(200, fixture("list")),
        "/seller-promotions/promotions/C-MLA1996251": response(200, fixture("C-MLA1996251")),
        "/seller-promotions/promotions/C-MLA1996291": response(200, fixture("C-MLA1996291")),
    }
    answers.update({f"/seller-promotions/promotions/{k}" if k.startswith("C-") else k: v for k, v in overrides.items()})
    return answers


def campaigns(db) -> Dict[str, MlCouponCampaign]:
    db.expire_all()
    return {c.ml_id: c for c in db.query(MlCouponCampaign).all()}


def test_stores_each_coupon_campaign_with_its_budget_figures_and_skips_other_promotions(db) -> None:
    client = FakeClient(ml_answers())
    result = sync.run(db, client, seller_id=SELLER, now=lambda: NOW)

    stored = campaigns(db)
    assert sorted(stored) == ["C-MLA1996251", "C-MLA1996291"]
    c = stored["C-MLA1996251"]
    assert (c.campaign_id, c.seller_id, c.name, c.status) == (1996251, SELLER, "TO TP-LINK NEW FOLL", "started")
    assert (c.percentage, c.max_discount, c.min_purchase_amount) == (Decimal("15"), Decimal("30000"), Decimal("1"))
    assert (c.budget, c.remaining_budget, c.used_coupons) == (Decimal("6000000"), Decimal("4969351"), 81)
    assert c.synced_at.replace(tzinfo=timezone.utc) == NOW
    assert (result.listed, result.updated, result.failed, result.stopped) == (2, 2, 0, None)
    assert client.calls[0] == (LIST_PATH, {"app_version": "v2", "limit": 50, "offset": 0})
    assert client.calls[1][1] == {"promotion_type": "SELLER_COUPON_CAMPAIGN", "app_version": "v2"}


def test_a_campaign_ml_no_longer_lists_keeps_its_last_values(db) -> None:
    sync.run(db, FakeClient(ml_answers()), seller_id=SELLER, now=lambda: NOW)
    only_one = {"results": [fixture("list")["results"][0]], "paging": {"total": 1, "limit": 50, "offset": 0}}
    sync.run(db, FakeClient(ml_answers(**{LIST_PATH: response(200, only_one)})), seller_id=SELLER, now=lambda: LATER)

    gone = campaigns(db)["C-MLA1996291"]
    assert (gone.remaining_budget, gone.used_coupons) == (Decimal("2428941"), 5)
    assert gone.synced_at.replace(tzinfo=timezone.utc) == NOW
    assert campaigns(db)["C-MLA1996251"].synced_at.replace(tzinfo=timezone.utc) == LATER


def test_a_failed_detail_keeps_the_previous_figures_and_counts_as_failed(db) -> None:
    sync.run(db, FakeClient(ml_answers()), seller_id=SELLER, now=lambda: NOW)
    result = sync.run(
        db,
        FakeClient(ml_answers(**{"C-MLA1996291": response(500, {"message": "boom"})})),
        seller_id=SELLER,
        now=lambda: LATER,
    )

    kept = campaigns(db)["C-MLA1996291"]
    assert (kept.remaining_budget, kept.synced_at.replace(tzinfo=timezone.utc)) == (Decimal("2428941"), NOW)
    assert (result.updated, result.failed) == (1, 1)


def test_a_failed_list_writes_nothing(db) -> None:
    result = sync.run(
        db, FakeClient({LIST_PATH: response(0, error=OUTCOME_NO_TOKEN)}), seller_id=SELLER, now=lambda: NOW
    )

    assert campaigns(db) == {}
    assert result.stopped == "list_failed"


def test_reads_every_page_of_the_list(db) -> None:
    first = {"results": [fixture("list")["results"][0]], "paging": {"total": 2, "limit": 1, "offset": 0}}
    second = {"results": [fixture("list")["results"][1]], "paging": {"total": 2, "limit": 1, "offset": 1}}

    class Paged(FakeClient):
        def get(self, family: str, path: str, params: Any = None, **kwargs: Any) -> MlResponse:
            if path == LIST_PATH:
                self.calls.append((path, dict(params or {})))
                return response(200, first if params["offset"] == 0 else second)
            return super().get(family, path, params, **kwargs)

    result = sync.run(db, Paged(ml_answers()), seller_id=SELLER, now=lambda: NOW, page_size=1)

    assert sorted(campaigns(db)) == ["C-MLA1996251", "C-MLA1996291"]
    assert result.listed == 2


def test_a_detail_without_figures_is_a_failure_and_keeps_the_last_known_ones(db) -> None:
    """verify-2628 (2): a 200 with no budget figures (`{}`) must not blank what was stored."""
    sync.run(db, FakeClient(ml_answers()), seller_id=SELLER, now=lambda: NOW)
    result = sync.run(
        db, FakeClient(ml_answers(**{"C-MLA1996291": response(200, {})})), seller_id=SELLER, now=lambda: LATER
    )

    kept = campaigns(db)["C-MLA1996291"]
    assert (kept.budget, kept.remaining_budget, kept.used_coupons) == (Decimal("2500000"), Decimal("2428941"), 5)
    assert kept.synced_at.replace(tzinfo=timezone.utc) == NOW
    assert (result.updated, result.failed) == (1, 1)


def test_a_figure_ml_omits_keeps_its_last_value(db) -> None:
    sync.run(db, FakeClient(ml_answers()), seller_id=SELLER, now=lambda: NOW)
    partial = {k: v for k, v in fixture("C-MLA1996291").items() if k != "used_coupons"}
    partial["remaining_budget"] = 2400000
    sync.run(
        db, FakeClient(ml_answers(**{"C-MLA1996291": response(200, partial)})), seller_id=SELLER, now=lambda: LATER
    )

    kept = campaigns(db)["C-MLA1996291"]
    assert (kept.remaining_budget, kept.used_coupons) == (Decimal("2400000"), 5)


def test_every_call_carries_the_deadline_and_the_stop_check(db) -> None:
    seen: list = []

    class Recording(FakeClient):
        def get(self, family: str, path: str, params: Any = None, **kwargs: Any) -> MlResponse:
            seen.append((kwargs.get("deadline"), kwargs.get("should_stop")))
            return super().get(family, path, params)

    def stop() -> bool:
        return False

    sync.run(db, Recording(ml_answers()), seller_id=SELLER, now=lambda: NOW, deadline=LATER, should_stop=stop)
    assert seen and all(d == LATER and s is stop for d, s in seen)


# ---- verify-2628b regressions ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "body",
    [
        {"budget": None, "remaining_budget": None, "used_coupons": None},  # null figures
        {"budget": "abc"},  # malformed: not a number
        {"budget": True, "used_coupons": "5"},  # neither a number
        {"remaining_budget": "NaN"},
        [{"budget": 1}],  # a list, not a detail
    ],
)
def test_a_detail_without_numeric_figures_is_a_failure_and_keeps_everything(db, body: Any) -> None:
    sync.run(db, FakeClient(ml_answers()), seller_id=SELLER, now=lambda: NOW)
    result = sync.run(
        db, FakeClient(ml_answers(**{"C-MLA1996291": response(200, body)})), seller_id=SELLER, now=lambda: LATER
    )

    kept = campaigns(db)["C-MLA1996291"]
    assert (kept.budget, kept.remaining_budget, kept.used_coupons) == (Decimal("2500000"), Decimal("2428941"), 5)
    assert kept.synced_at.replace(tzinfo=timezone.utc) == NOW
    assert result.failed == 1


def test_an_omitted_or_malformed_figure_keeps_its_last_value_next_to_a_good_one(db) -> None:
    sync.run(db, FakeClient(ml_answers()), seller_id=SELLER, now=lambda: NOW)
    body = {k: v for k, v in fixture("C-MLA1996291").items() if k not in ("budget", "used_coupons")}
    body["remaining_budget"] = 2400000
    body["used_coupons"] = "abc"
    result = sync.run(
        db, FakeClient(ml_answers(**{"C-MLA1996291": response(200, body)})), seller_id=SELLER, now=lambda: LATER
    )

    kept = campaigns(db)["C-MLA1996291"]
    assert (kept.budget, kept.remaining_budget, kept.used_coupons) == (Decimal("2500000"), Decimal("2400000"), 5)
    assert result.failed == 0


def test_a_hand_loaded_finished_campaign_keeps_its_pasted_count(db) -> None:
    """The October/November campaigns (`SEED-…`, negative id) are never one of ML's: a sync leaves them as they are."""
    db.add(
        MlCouponCampaign(
            campaign_id=-202611001,
            ml_id="SEED-202611001",
            seller_id=SELLER,
            name="TO TP-LINK FOL",
            status="finished",
            used_coupons=474,
            synced_at=NOW,
        )
    )
    db.commit()
    result = sync.run(db, FakeClient(ml_answers()), seller_id=SELLER, now=lambda: LATER)
    assert (result.failed, result.stopped) == (0, None)
    seeded = campaigns(db)["SEED-202611001"]
    assert (seeded.used_coupons, seeded.status, seeded.budget) == (474, "finished", None)
    assert seeded.synced_at.replace(tzinfo=timezone.utc) == NOW
