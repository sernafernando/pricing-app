"""Queue a refresh of an item's prices and sale price when the store records a change of its seller promotions.

A promo price set or moved in Mercado Libre changes what the buyer pays, but ML sends no `prices` / `sale_price`
notification for it, so those rows could stay at the price before the change (owner 2026-12-17, MLA1211214965: the
campaign went 47999 -> 57000 two minutes after the sale price was stored at 47999, and it stayed at 47999). The
trigger is the change-log row of an active promotion (a real change, never a first sighting or an unchanged body); it queues
`prices` + `sale_price` for that item in the ml_publications refresh queue. The refresh it queues never queues
another one (only the promotions resource triggers it).

Called from `store._log_change`, inside the store's transaction, in a SAVEPOINT: a queue problem never costs the
change-log row or its events.

Only a promotion the buyer pays, or was paying, can move the price (`_can_move_the_price`). A candidate is an offer to
join: it comes, goes and changes its suggested price without touching what the listing costs. On 2026-12-23 ML withdrew
and offered again one campaign on 1,709 listings, all candidates; the price reads it queued (99 % found nothing) filled
the ML budget and held real changes back for up to 9 minutes.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

from sqlalchemy.orm import Session

from app.models.ml_publications import MlChangeLog
from app.services.ml_publications import queue
from app.services.ml_publications.diff import escape_key
from app.services.ml_publications.parsers.seller_promotions import STATUS_CANDIDATE
from app.services.ml_publications.resources import PROMOTIONS_RESOURCE

logger = logging.getLogger(__name__)

TRIGGER_KINDS = frozenset({"change", "restored"})
PRICE_RESOURCES = ("prices", "sale_price")
# ML takes a moment to carry a promo change into the item's prices; reading them right away could store the old one.
# One refresh per change: if ML is slower than this, the next promotions or price notification re-reads them, and the
# panel's header does not depend on it (it shows the started promo itself).
SETTLE = timedelta(seconds=60)


def _is_offer(entry: Any) -> bool:
    """A candidate. Any other status counts as active (a new one of ML, too), and so does a key ML repeated."""
    return isinstance(entry, Mapping) and not entry.get("ambiguous") and entry.get("status") == STATUS_CANDIDATE


def _can_move_the_price(entry: MlChangeLog) -> bool:
    """Whether a promotion that is not a mere offer, before or after, is part of the change.

    Also when an offer that stays reports another `original_price`: that is the listing's own price. A list that is
    missing on one side (the item cannot take promotions) counts as empty. Without the entries of a change nothing
    can be told apart, so it counts; so does a restored list, whose changes while it was gone were not seen."""
    entries = (entry.context or {}).get("entries")
    if entry.kind != "change" or not isinstance(entries, Mapping):
        return True
    old, new = entries.get("old") or {}, entries.get("new") or {}
    paths = entry.changed_paths or []
    for key in set(old) | set(new):
        before, after = old.get(key), new.get(key)
        if all(side is None or _is_offer(side) for side in (before, after)):
            if before and after and before.get("original_price") != after.get("original_price"):
                return True
            continue
        element = f"[{escape_key(key)}]"
        if before is None or after is None or any(p == "" or p.startswith(element) for p in paths):
            return True
    return False


def enqueue_after_change(db: Session, entry: MlChangeLog, now: Optional[datetime] = None) -> bool:
    """Queue `entry`'s item for a prices + sale price refresh when it is a promotions change that can move the price;
    True when queued."""
    if entry.item_id is None or entry.resource_type != PROMOTIONS_RESOURCE or entry.kind not in TRIGGER_KINDS:
        return False
    if not _can_move_the_price(entry):
        return False
    now = now if now is not None else datetime.now(timezone.utc)
    try:
        with db.begin_nested():
            queue.enqueue_follow_up(
                queue.EnqueueEntry(
                    kind="item",
                    entity_id=entry.item_id,
                    lane=queue.LANE_NOTIFICATION,
                    resources=PRICE_RESOURCES,
                    source_received_at=entry.observed_at,
                    not_before=now + SETTLE,
                ),
                session=db,
            )
            return True
    except Exception:  # noqa: BLE001 — the change-log row must survive any queue problem
        logger.exception(
            "prices refresh enqueue after a promotions change failed for %s; the change is kept", entry.item_id
        )
        return False
