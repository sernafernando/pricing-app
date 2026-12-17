"""ml-ads-brand-contribution T1b -- two loads on one campaign serialize on the campaign row (regression pin).

Real Postgres sessions: A checks and inserts a range while holding the campaign lock; B loading an overlapping
range of the same campaign waits for A's commit and is then rejected (the API's 422 on `date_from`). A different
campaign does not wait: its load finishes while A still holds the lock (events, not wall-clock thresholds). An edit of a contribution another session is deleting waits for that delete and finds nothing
(the API's 404), instead of failing on commit.
"""

from __future__ import annotations

import threading
import time
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.models.ml_ads import MlAdsCampaign, MlAdsCampaignContribution
from app.models.producto import ProductoERP
from app.services.ml_ads import contributions

ADV, CAMP, OTHER = 714700, 351001, 351002
HOLD = 0.6  # seconds A keeps the lock when nobody releases it
LONG_HOLD = 30  # upper bound for a hold the test releases itself


def _data(campaign_id: int, start: int, end: int) -> contributions.ContributionData:
    return contributions.ContributionData(
        ADV, campaign_id, "percentage", Decimal("30"), date(2026, 10, start), date(2026, 10, end), "TP-LINK", None
    )


@pytest.fixture()
def sessions(pg_ads_write_engine):
    make = sessionmaker(bind=pg_ads_write_engine)
    with make() as db:
        for campaign_id in (CAMP, OTHER):
            db.add(MlAdsCampaign(advertiser_id=ADV, campaign_id=campaign_id, raw={}))
        db.add(ProductoERP(item_id=1, codigo="COD1", descripcion="Router", marca="TP-LINK"))  # DERIVED
        db.commit()
    yield make
    with pg_ads_write_engine.begin() as conn:
        conn.execute(text("DELETE FROM ml_ads_campaign_contributions"))
        conn.execute(text("DELETE FROM ml_ads_campaigns"))
        conn.execute(text("DELETE FROM productos_erp"))
        conn.execute(text("DELETE FROM auditoria"))


def _hold_lock(make, locked: threading.Event, release: threading.Event, releasing: threading.Event, hold: float):
    with make() as db:
        data = _data(CAMP, 1, 31)
        contributions._check(db, data)
        db.add(MlAdsCampaignContribution(**vars(data), created_by_id=1, updated_by_id=1))
        db.flush()
        locked.set()
        release.wait(hold)
        releasing.set()  # set before the commit: nothing waiting on the lock can resume before this
        db.commit()


def _load_while_locked(make, data: contributions.ContributionData, hold: float):
    """Run B's load while A holds the campaign lock; return B's error and whether A had started releasing."""
    locked, release, releasing = threading.Event(), threading.Event(), threading.Event()
    holder = threading.Thread(target=_hold_lock, args=(make, locked, release, releasing, hold))
    holder.start()
    assert locked.wait(5)
    try:
        try:
            with make() as db:
                contributions.create(db, data, 2)
            outcome = None
        except contributions.ContributionError as exc:
            outcome = exc
        released_before_b_finished = releasing.is_set()
    finally:
        release.set()
        holder.join()
    return outcome, released_before_b_finished


def _count(make, campaign_id: int) -> int:
    with make() as db:
        return db.query(MlAdsCampaignContribution).filter_by(campaign_id=campaign_id).count()


@pytest.mark.postgres
def test_an_overlapping_load_waits_for_the_lock_and_is_rejected(sessions) -> None:
    error, waited_for_a = _load_while_locked(sessions, _data(CAMP, 15, 20), HOLD)
    assert waited_for_a
    assert error is not None and error.field == "date_from"
    assert _count(sessions, CAMP) == 1


@pytest.mark.postgres
def test_another_campaign_does_not_wait(sessions) -> None:
    error, waited_for_a = _load_while_locked(sessions, _data(OTHER, 15, 20), LONG_HOLD)
    assert error is None and not waited_for_a
    assert (_count(sessions, CAMP), _count(sessions, OTHER)) == (1, 1)


def _delete_slowly(make, contribution_id: int, locked: threading.Event) -> None:
    with make() as db:
        row = db.query(MlAdsCampaignContribution).filter_by(id=contribution_id).with_for_update().one()
        db.delete(row)
        db.flush()
        locked.set()
        time.sleep(HOLD)
        db.commit()


@pytest.mark.postgres
def test_an_edit_racing_a_delete_finds_nothing(sessions) -> None:
    with sessions() as db:
        contribution_id = contributions.create(db, _data(CAMP, 1, 31), 1).id
    locked = threading.Event()
    deleter = threading.Thread(target=_delete_slowly, args=(sessions, contribution_id, locked))
    deleter.start()
    assert locked.wait(5)
    with sessions() as db:
        edited = contributions.update(db, contribution_id, _data(CAMP, 1, 15), 2)
    deleter.join()
    assert edited is None
    assert _count(sessions, CAMP) == 0
