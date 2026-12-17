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
