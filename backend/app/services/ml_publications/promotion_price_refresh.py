"""Queue a refresh of an item's prices and sale price when the store records a change of its seller promotions.

A promo price set or moved in Mercado Libre changes what the buyer pays, but ML sends no `prices` / `sale_price`
notification for it, so those rows could stay at the price before the change (owner 2026-12-17, MLA1211214965: the
campaign went 47999 -> 57000 two minutes after the sale price was stored at 47999, and it stayed at 47999). The
trigger is the promotions change-log row (a real change, never a first sighting or an unchanged body); it queues
`prices` + `sale_price` for that item in the ml_publications refresh queue. The refresh it queues never queues
another one (only the promotions resource triggers it).

Called from `store._log_change`, inside the store's transaction, in a SAVEPOINT: a queue problem never costs the
change-log row or its events.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.ml_publications import MlChangeLog
from app.services.ml_publications import queue
from app.services.ml_publications.resources import PROMOTIONS_RESOURCE

logger = logging.getLogger(__name__)

TRIGGER_KINDS = frozenset({"change", "restored"})
PRICE_RESOURCES = ("prices", "sale_price")
# ML takes a moment to carry a promo change into the item's prices; reading them right away could store the old one.
# One refresh per change: if ML is slower than this, the next promotions or price notification re-reads them, and the
# panel's header does not depend on it (it shows the started promo itself).
SETTLE = timedelta(seconds=60)


def enqueue_after_change(db: Session, entry: MlChangeLog, now: Optional[datetime] = None) -> bool:
    """Queue `entry`'s item for a prices + sale price refresh when it is a promotions change; True when queued."""
    if entry.item_id is None or entry.resource_type != PROMOTIONS_RESOURCE or entry.kind not in TRIGGER_KINDS:
        return False
    now = now if now is not None else datetime.now(timezone.utc)
    try:
        with db.begin_nested():
            queue.enqueue(
                [
                    queue.EnqueueEntry(
                        kind="item",
                        entity_id=entry.item_id,
                        lane=queue.LANE_NOTIFICATION,
                        resources=PRICE_RESOURCES,
                        source_received_at=entry.observed_at,
                        not_before=now + SETTLE,
                    )
                ],
                session=db,
            )
            return True
    except Exception:  # noqa: BLE001 — the change-log row must survive any queue problem
        logger.exception(
            "prices refresh enqueue after a promotions change failed for %s; the change is kept", entry.item_id
        )
        return False
