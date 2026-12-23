"""A change of an item's seller promotions queues a refresh of its prices and sale price (owner 2026-12-17).

MLA1211214965: a campaign moved 47999 -> 57000 at 13:54, two minutes after ML's sale price was stored at 47999, and
the sale price row stayed at 47999 (the promotions change refreshed nothing else). Now the store's change-log row of
the promotions resource queues `prices` + `sale_price` for that item in the ml_publications refresh queue.

Postgres only. Promotion bodies are the store's captured ones; a change is a captured body with one price moved.
"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import text

from app.services.ml_publications import queue as ml_pub_queue
from tests.services.ml_publications.conftest import subresource_body
from tests.services.ml_publications.test_subresource_store import apply, logs, prices_body

pytestmark = pytest.mark.postgres

ITEM = "MLA874027718"  # captured active listing
STARTED = "promotions_started_MLA2146576013"  # captured list with a started SELLER_CAMPAIGN


def promotions(price_delta: float = 0.0) -> list:
    body = copy.deepcopy(subresource_body("promotions", STARTED))
    started = next(p for p in body if p.get("status") == "started")
    started["price"] = started["price"] + price_delta
    return body


def queued(engine) -> list[dict]:
    with engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                text("SELECT kind, entity_id, resources, lane FROM ml_pub_refresh_queue ORDER BY entity_id")
            ).mappings()
        ]


class TestPromotionChangeRefreshesThePrices:
    def test_a_started_promo_price_change_queues_prices_and_sale_price(self, mlpub_pg) -> None:
        apply("promotions", ITEM, promotions(), minutes=0)

        apply("promotions", ITEM, promotions(price_delta=9001), minutes=2)

        assert [r["kind"] for r in logs(mlpub_pg, "promotions")] == ["change"]
        rows = queued(mlpub_pg)
        assert [(r["kind"], r["entity_id"], r["lane"]) for r in rows] == [
            ("item", ITEM, ml_pub_queue.LANE_NOTIFICATION)
        ]
        assert {"prices", "sale_price"} <= set(rows[0]["resources"])

    def test_a_first_sighting_alone_queues_nothing(self, mlpub_pg) -> None:
        apply("promotions", ITEM, promotions(), minutes=0)
        assert queued(mlpub_pg) == []

    def test_an_unchanged_list_queues_nothing(self, mlpub_pg) -> None:
        apply("promotions", ITEM, promotions(), minutes=0)
        apply("promotions", ITEM, promotions(), minutes=2)
        assert queued(mlpub_pg) == []

    def test_a_prices_change_does_not_queue_itself_again(self, mlpub_pg) -> None:
        """Only the promotions resource triggers it: the refresh it queues never queues another one."""
        body = prices_body()
        apply("prices", ITEM, body, minutes=0)
        changed = copy.deepcopy(body)
        changed["prices"][0]["amount"] = changed["prices"][0]["amount"] + 100
        apply("prices", ITEM, changed, minutes=2)

        assert logs(mlpub_pg, "prices")
        assert queued(mlpub_pg) == []

    def test_a_broken_queue_never_costs_the_change_log_row(self, mlpub_pg, monkeypatch) -> None:
        def broken(*_a, **_k):
            raise RuntimeError("queue down")

        monkeypatch.setattr(ml_pub_queue, "enqueue", broken)
        apply("promotions", ITEM, promotions(), minutes=0)

        apply("promotions", ITEM, promotions(price_delta=9001), minutes=2)

        assert [r["kind"] for r in logs(mlpub_pg, "promotions")] == ["change"]


ONLY_CANDIDATES = "promotions_MLA874027718"  # captured list with no started promotion
ACTIVE, OFFER = "C-MLA1669550", "C-MLA1664342"  # the started campaign and one candidate of `STARTED`


def edited(name: str, key: str, **fields) -> list:
    body = copy.deepcopy(subresource_body("promotions", name))
    next(p for p in body if p.get("id") == key).update(fields)
    return body


def without(name: str, key: str) -> list:
    return [p for p in copy.deepcopy(subresource_body("promotions", name)) if p.get("id") != key]


FULL, OFFERS = subresource_body("promotions", STARTED), subresource_body("promotions", ONLY_CANDIDATES)
NOT_ELIGIBLE = {"cause": [], "error": "bad_request", "status": 400, "message": "Item status is not allowed (closed)"}


class TestOnlyAnActivePromotionMovesThePrice:
    """ML incident 2026-12-23: one campaign withdrawn and offered again on 1,709 listings, all candidates, made
    ~6,500 price reads of which 1 % found a change. A candidate is an offer to join: the buyer does not pay it."""

    @pytest.mark.parametrize(
        ("before", "after"),
        [
            pytest.param(FULL, without(STARTED, OFFER), id="offer-withdrawn-beside-an-active-promo"),
            pytest.param(without(STARTED, OFFER), FULL, id="offer-comes-back-beside-an-active-promo"),
            pytest.param(OFFERS, without(ONLY_CANDIDATES, OFFER), id="offer-withdrawn-with-none-active"),
            pytest.param(FULL, edited(STARTED, OFFER, suggested_discounted_price=1), id="suggested-price-moved"),
        ],
    )
    def test_an_offer_that_moves_is_logged_but_reads_no_price(self, mlpub_pg, before, after) -> None:
        apply("promotions", ITEM, before, minutes=0)
        apply("promotions", ITEM, after, minutes=2)
        assert [r["kind"] for r in logs(mlpub_pg, "promotions")] == ["change"]
        assert queued(mlpub_pg) == []

    @pytest.mark.parametrize(
        ("before", "after"),
        [
            pytest.param(FULL, edited(STARTED, OFFER, status="started", price=1_900_000), id="starts"),
            pytest.param(OFFERS, edited(ONLY_CANDIDATES, OFFER, status="started", price=9), id="first-one-starts"),
            pytest.param(without(STARTED, ACTIVE), FULL, id="appears-already-active"),
            pytest.param(FULL, without(STARTED, ACTIVE), id="active-leaves-the-list"),
            pytest.param(FULL, edited(STARTED, ACTIVE, status="finished"), id="active-finishes"),
            pytest.param(FULL, edited(STARTED, ACTIVE, status="candidate", price=0), id="active-back-to-offer"),
            pytest.param(FULL, edited(STARTED, ACTIVE, price=1_500_000), id="price-inside-the-active-one"),
            pytest.param(FULL, edited(STARTED, ACTIVE, finish_date="2026-10-20T23:59:59"), id="active-dates-move"),
            pytest.param(FULL, edited(STARTED, OFFER, status="pending"), id="a-status-we-do-not-know"),
            pytest.param(OFFERS, edited(ONLY_CANDIDATES, OFFER, original_price=1), id="the-listing-price-moved"),
        ],
    )
    def test_a_change_that_can_move_the_price_reads_it_again(self, mlpub_pg, before, after) -> None:
        apply("promotions", ITEM, before, minutes=0)
        apply("promotions", ITEM, after, minutes=2)
        assert [r["resources"] for r in queued(mlpub_pg)] == [["prices", "sale_price"]]

    def test_losing_an_active_promo_because_the_item_cannot_take_promotions_reads_the_price(self, mlpub_pg) -> None:
        apply("promotions", ITEM, FULL, minutes=0)
        apply("promotions", ITEM, NOT_ELIGIBLE, minutes=2, status=400)
        assert [r["resources"] for r in queued(mlpub_pg)] == [["prices", "sale_price"]]

    def test_an_item_with_offers_only_that_cannot_take_promotions_reads_no_price(self, mlpub_pg) -> None:
        apply("promotions", ITEM, OFFERS, minutes=0)
        apply("promotions", ITEM, NOT_ELIGIBLE, minutes=2, status=400)
        assert queued(mlpub_pg) == []


class TestTheEnqueueContract:
    """The rule itself, on the real queue: which change-log kinds trigger it and when the refresh is due."""

    @staticmethod
    def entry(kind: str, resource: str = "promotions"):
        from datetime import datetime, timezone

        from app.models.ml_publications import MlChangeLog

        return MlChangeLog(
            resource_type=resource,
            entity_id=ITEM,
            item_id=ITEM,
            kind=kind,
            observed_at=datetime(2026, 12, 17, 16, 54, tzinfo=timezone.utc),
            changed_paths=[],
            changes=[],
        )

    def due(self, mlpub_pg, kind: str, resource: str = "promotions"):
        from datetime import datetime, timezone

        from sqlalchemy.orm import Session

        from app.services.ml_publications import promotion_price_refresh

        now = datetime(2026, 12, 17, 16, 54, 30, tzinfo=timezone.utc)
        with Session(mlpub_pg) as db:
            queued_it = promotion_price_refresh.enqueue_after_change(db, self.entry(kind, resource), now=now)
            db.commit()
        with mlpub_pg.connect() as conn:
            row = conn.execute(text("SELECT not_before FROM ml_pub_refresh_queue WHERE entity_id = :i"), {"i": ITEM})
            return queued_it, now, [r[0] for r in row]

    @pytest.mark.parametrize("kind", ["change", "restored"])
    def test_a_change_or_a_restore_is_due_after_the_settle_window(self, mlpub_pg, kind) -> None:
        """Read right away, ML may still report the old price (the 47999 that stayed): due SETTLE later."""
        from app.services.ml_publications import promotion_price_refresh

        queued_it, now, due = self.due(mlpub_pg, kind)
        assert queued_it is True
        assert due == [now + promotion_price_refresh.SETTLE]
        assert promotion_price_refresh.SETTLE.total_seconds() == 60

    @pytest.mark.parametrize(("kind", "resource"), [("gone", "promotions"), ("change", "sale_price")])
    def test_a_gone_list_or_another_resource_queues_nothing(self, mlpub_pg, kind, resource) -> None:
        queued_it, _, due = self.due(mlpub_pg, kind, resource)
        assert (queued_it, due) == (False, [])
