"""Paged read of the Tienda Nube Orders API (`GET /v1/{store}/orders`) for the worker handler `tienda_nube.orders`.

- `updated_at_min=None` fetches the whole store history (the backfill); a datetime fetches the orders TN changed since
  then (the poll). TN's default `status` filter is `any`, so cancelled orders come too.
- TN answers a page past the end with 404 "Last page is N" (also when the filter matches nothing): that is the end of
  the list, not an error.
- A 429 is a clean rejection (nothing happened on TN's side): retried honouring `Retry-After` (capped), else 1/2/4/8 s,
  same budget as `tn_publish_core.batch`. Every request first waits for the per-process `tn_api_pacer` (~2 req/s,
  shared with the catalog sync in the same worker). Any other HTTP error, a timeout or running out of time before `deadline`
  ends the fetch as partial (`completo=False`); the caller decides what a partial fetch is worth.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from app.core.config import settings
from app.services import tn_api_pacer
from app.services.tn_publish_core.batch import (
    DEFAULT_BACKOFF_STEPS,
    MAX_RATE_LIMIT_ATTEMPTS,
    RETRY_AFTER_CAP_SECONDS,
)

logger = logging.getLogger(__name__)

PER_PAGE = 200
REQUEST_TIMEOUT_SECONDS = 20.0
# Under this much time left a new request (or a 429 wait) is not worth starting.
MIN_REQUEST_SECONDS = 3.0


def _segundos_restantes(deadline: datetime) -> float:
    return (deadline - datetime.now(UTC)).total_seconds()


def _retry_after(response: httpx.Response) -> float | None:
    try:
        value = float(response.headers.get("retry-after", ""))
    except ValueError:
        return None
    return value if value > 0 else None


def _es_ultima_pagina(response: httpx.Response) -> bool:
    if response.status_code != 404:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and str(body.get("description", "")).startswith("Last page")


def fetch_orders(
    *,
    updated_at_min: datetime | None,
    deadline: datetime,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[dict], bool]:
    """Returns `(orders, completo)`. Raises `RuntimeError` when the TN credentials are not configured."""
    store_id, token = settings.TN_STORE_ID, settings.TN_ACCESS_TOKEN
    if not store_id or not token:
        raise RuntimeError("TN_STORE_ID / TN_ACCESS_TOKEN no configurados")
    url = f"https://api.tiendanube.com/v1/{store_id}/orders"
    headers = {"Authentication": f"bearer {token}", "User-Agent": "GAUSS Pricing App (worker)"}
    base_params: dict[str, str | int] = {"per_page": PER_PAGE}
    if updated_at_min is not None:
        base_params["updated_at_min"] = updated_at_min.astimezone(UTC).isoformat()

    orders: list[dict] = []
    page = 1
    rate_limited = 0
    with httpx.Client() as client:
        while True:
            # The pacer may hold us a moment: the time left is measured after it.
            tn_api_pacer.pacer.wait()
            remaining = _segundos_restantes(deadline)
            if remaining < MIN_REQUEST_SECONDS:
                logger.warning(
                    "tienda_nube.orders: deadline reached after %s pages (%s orders), partial fetch",
                    page - 1,
                    len(orders),
                )
                return orders, False
            try:
                response = client.get(
                    url,
                    headers=headers,
                    params={**base_params, "page": page},
                    timeout=min(REQUEST_TIMEOUT_SECONDS, remaining),
                )
            except httpx.HTTPError as exc:
                logger.warning("tienda_nube.orders: page %s failed, partial fetch: %s", page, exc)
                return orders, False
            tn_api_pacer.pacer.observe(response)
            if response.status_code == 429:
                if rate_limited >= MAX_RATE_LIMIT_ATTEMPTS:
                    logger.warning("tienda_nube.orders: page %s still rate limited, partial fetch", page)
                    return orders, False
                retry_after = _retry_after(response)
                wait = (
                    min(retry_after, RETRY_AFTER_CAP_SECONDS)
                    if retry_after
                    else DEFAULT_BACKOFF_STEPS[min(rate_limited, len(DEFAULT_BACKOFF_STEPS) - 1)]
                )
                if wait > _segundos_restantes(deadline) - MIN_REQUEST_SECONDS:
                    logger.warning("tienda_nube.orders: no time left to wait out a 429 on page %s", page)
                    return orders, False
                sleep_fn(wait)
                rate_limited += 1
                continue
            rate_limited = 0
            if _es_ultima_pagina(response):
                return orders, True
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                logger.warning("tienda_nube.orders: page %s failed, partial fetch: %s", page, exc)
                return orders, False
            batch = response.json()
            if not isinstance(batch, list):
                logger.warning("tienda_nube.orders: page %s is not a list, partial fetch", page)
                return orders, False
            orders.extend(batch)
            if len(batch) < PER_PAGE:
                return orders, True
            page += 1
