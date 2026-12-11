"""One sync of ML's seller coupon campaigns into `ml_coupon_campaigns` (ml-coupon-campaigns S2).

`GET /seller-promotions/users/{seller}?app_version=v2` (every page) lists the seller's promotions; for each
`SELLER_COUPON_CAMPAIGN` the detail (`GET /seller-promotions/promotions/{id}?promotion_type=SELLER_COUPON_CAMPAIGN`)
brings the budget, the remaining budget and the used coupons. ML lists only the live campaigns, so a campaign it no
longer returns is left untouched with its last figures. A detail that fails leaves that campaign as it was (counted in
`failed`); a list that fails writes nothing (`stopped = "list_failed"`). Read-only towards ML.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional, Protocol

from sqlalchemy.orm import Session

from app.models.ml_coupon_campaign import MlCouponCampaign
from app.services.ml_publications.ml_http import MlResponse

FAMILY = "coupon_campaigns"
COUPON_TYPE = "SELLER_COUPON_CAMPAIGN"
LIST_FAILED = "list_failed"
PAGE_SIZE = 50
MAX_PAGES = 20  # 1000 promotions: far above what one seller runs at once
_NUMBER = re.compile(r"(\d+)$")


class Client(Protocol):
    def get(self, family: str, path: str, params: Any = None, **kwargs: Any) -> MlResponse: ...


@dataclass
class SyncResult:
    listed: int = 0
    updated: int = 0
    failed: int = 0
    stopped: Optional[str] = None

    def as_detail(self) -> dict:
        return {"listed": self.listed, "updated": self.updated, "failed": self.failed, "stopped": self.stopped}


def campaign_number(ml_id: str) -> Optional[int]:
    """`C-MLA1996251` → 1996251: the key coupon contributions use as `campaign_id`."""
    match = _NUMBER.search(ml_id or "")
    return int(match.group(1)) if match else None


def _decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _when(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _ok(response: MlResponse) -> bool:
    return response.status == 200 and isinstance(response.body, dict)


def _listed(client: Client, seller_id: int, page_size: int) -> Optional[list[dict]]:
    found: list[dict] = []
    offset = 0
    for _ in range(MAX_PAGES):
        params = {"app_version": "v2", "limit": page_size, "offset": offset}
        response = client.get(FAMILY, f"/seller-promotions/users/{seller_id}", params)
        if not _ok(response):
            return None
        results = response.body.get("results") or []
        found.extend(p for p in results if isinstance(p, dict) and p.get("type") == COUPON_TYPE)
        total = int((response.body.get("paging") or {}).get("total") or 0)
        offset += page_size
        if not results or offset >= total:
            break
    return found


def _apply(row: MlCouponCampaign, listed: dict, detail: dict, seller_id: int, now: datetime) -> None:
    body = {**listed, **detail}
    row.seller_id = seller_id
    row.name = str(body.get("name") or row.name or listed.get("id"))[:200]
    row.status = body.get("status")
    row.sub_type = body.get("sub_type")
    row.percentage = _decimal(body.get("fixed_percentage"))
    row.max_discount = _decimal(body.get("max_purchase_amount"))
    row.min_purchase_amount = _decimal(body.get("min_purchase_amount"))
    row.start_date = _when(body.get("start_date"))
    row.finish_date = _when(body.get("finish_date"))
    row.budget = _decimal(body.get("budget"))
    row.remaining_budget = _decimal(body.get("remaining_budget"))
    row.used_coupons = body.get("used_coupons") if isinstance(body.get("used_coupons"), int) else None
    row.body = detail
    row.synced_at = now


def run(
    db: Session,
    client: Client,
    *,
    seller_id: int,
    now: Callable[[], datetime],
    page_size: int = PAGE_SIZE,
) -> SyncResult:
    result = SyncResult()
    listed = _listed(client, seller_id, page_size)
    if listed is None:
        result.stopped = LIST_FAILED
        return result
    result.listed = len(listed)
    for promotion in listed:
        ml_id = str(promotion.get("id") or "")
        number = campaign_number(ml_id)
        if number is None:
            result.failed += 1
            continue
        response = client.get(
            FAMILY,
            f"/seller-promotions/promotions/{ml_id}",
            {"promotion_type": COUPON_TYPE, "app_version": "v2"},
        )
        if not _ok(response):
            result.failed += 1
            continue
        row = db.get(MlCouponCampaign, number)
        if row is None:
            row = MlCouponCampaign(campaign_id=number, ml_id=ml_id)
            db.add(row)
        _apply(row, promotion, response.body, seller_id, now())
        db.commit()
        result.updated += 1
    return result
