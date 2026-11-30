"""
Catalog-competition snapshot writer (promos-catalog-prices-and-official-store,
slice C1b).

Given a list of MLAs, fetches each one's catalog-competition listing via
`ml_webhook_client.get_catalog_competition`, buckets and prices every
competitor, and PERSISTS one snapshot row per MLA into
`ml_catalog_competition`. This is a plain service function — not an
endpoint handler — precisely so a manual refresh endpoint (slice C2) and a
future cron job can call the exact same code path unchanged.

Design reference: design #1210 sections 3.3-3.6.

Hard rules encoded here (do not relax without re-reading the design):
  - Competitors are stored EVERY ONE of them, regardless of bucket. Bucket
    filtering happens at READ time (slice C2), never at write time, so the
    bucket definition can evolve without re-fetching through the throttled
    proxy.
  - `_to_ars` NEVER falls through to the raw number on an unconvertible
    currency — it returns None. `convertir_a_pesos` itself fails OPEN
    (returns the input unchanged when `tipo_cambio` is falsy), which is
    fine for our own product cost but would silently make a USD
    competitor look ~1000x cheaper than an ARS one. This service never
    calls `convertir_a_pesos` without the `_to_ars` guard in front of it.
  - `_resolve_pricing_context` is called EXACTLY ONCE per MLA; markup for
    every competitor of that MLA reuses the same resolved context via
    `_markup_con_contexto`, never `markup_para_precio` per competitor.
  - Our own row is identified strictly by `item_id == queried mla`. No
    seller_id allowlist, no official-store cross-join.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.logging import get_logger
from app.models.ml_catalog_competition import MLCatalogCompetition
from app.models.ml_publications import MlItem, MlItemCompetition
from app.services import catalog_competition_ml_block as ml_block
from app.services.ml_promotions_pricing import (
    _markup_con_contexto,
    _markup_sell_in_out_seguro,
    _resolve_pricing_context,
    _sell_in_out_batch,
)
from app.services.ml_webhook_client import ml_webhook_client
from app.services.pricing_calculator import convertir_a_pesos, obtener_tipo_cambio_actual
from app.services.productos_sell_in_out import SellInOutBatch

logger = get_logger(__name__)

# WARNING threshold for a suspiciously round competitor count — see design
# risk table: `/products/{id}/items` pagination is unverified, and a round
# count like these is how silent truncation would show up.
_SUSPICIOUS_ROUND_COUNTS = frozenset({10, 20, 50, 100})

# Where a snapshot came from (`ml_catalog_competition.source`). A full list (items_api, or the
# same list read from ML's web page through the side panel) beats BASE data while it is newer.
SOURCE_ITEMS_API = "items_api"
# Written by the side-panel capture endpoint (the full list read from ML's catalog page).
SOURCE_SIDE_PANEL = "side_panel"
SOURCE_PRICE_TO_WIN = "price_to_win"
# price_to_win v2 statuses where our listing already holds the buy box.
PTW_ALREADY_WINS = frozenset({"winning", "sharing_first_place"})
PTW_NOT_LISTED = "not_listed"
# A stored price_to_win is reused only this fresh: the snapshot is stamped `now` and C2 trusts
# it for CATALOG_SNAPSHOT_MAX_AGE_SECONDS more, so an older body would stretch that window.
PTW_REUSE_MAX_AGE = timedelta(minutes=30)


def _normalize_installments(entry: Dict[str, Any]) -> str:
    """`"0"` when there are no installments (absent/None). Otherwise
    `str(quantity)` when interest-free (`rate == 0`), or `f"{quantity}c"`
    when interest-bearing (`rate > 0`) — an interest-bearing offer is NOT
    the same offer as an interest-free one with the same installment
    count, and they must not share a bucket. Never raises: any
    unresolvable shape degrades to `"0"`.

    The catalog-competition proxy often sends `installments` as a bare
    integer (e.g. `6` for Premium · 6 cuotas), not `{quantity, rate}`.
    Treating that as interest-free quantity is required so read-time
    buckets do not collapse every Premium tranche into `|0`.
    """
    installments = entry.get("installments") if isinstance(entry, dict) else None
    if installments is None or installments is False:
        return "0"
    if isinstance(installments, bool):
        return "0"
    if isinstance(installments, (int, float)):
        quantity = int(installments)
        return "0" if quantity <= 0 else str(quantity)
    if isinstance(installments, str):
        try:
            quantity = int(installments.strip())
        except ValueError:
            return "0"
        return "0" if quantity <= 0 else str(quantity)
    try:
        quantity = int(installments.get("quantity") or 0)
        rate = float(installments.get("rate") or 0)
    except (AttributeError, TypeError, ValueError):
        return "0"
    if quantity <= 0:
        return "0"
    return f"{quantity}c" if rate > 0 else str(quantity)


# Sentinel listing id for an entry whose listing_type_id cannot be resolved.
# Marks the absence of a bucket; never treat two of these as the same bucket.
_UNKNOWN_LISTING = "unknown"

# Mirrors MLCatalogCompetition.error_detail's String(500).
_ERROR_DETAIL_MAX = 500


def _bounded_str(value: Any, max_len: int) -> Optional[str]:
    """Coerce an ML-supplied value into something a String(max_len) column
    accepts, or None.

    ML is not bound by our schema: `seller_id` arrives as an integer, and
    nothing stops any field from exceeding our declared width. The writer
    commits ONCE after the whole loop, so a single value of the wrong type
    or length fails that commit and discards every row in the batch —
    including the ones already paid for in throttled proxy calls.
    """
    if value is None:
        return None
    return str(value)[:max_len]


def _bucket_key(entry: Dict[str, Any]) -> str:
    """Bucket key: `"{listing_type_id}|{installments}"`.

    `listing_type_id` is the machine field and the primary component;
    `listing_label` is a human string and is NEVER part of the key so
    that two differently-worded labels for the same `listing_type_id`
    land in the same bucket. Unresolvable input collapses to
    `"unknown|0"` rather than raising. That value marks the ABSENCE of a
    bucket, so two of them must NEVER be compared for equality:
    `_build_ok_row` drops our own key to None when it degrades, which
    disables the comparison entirely. The fail-safe direction is
    "under-claim comparability", never "falsely claim cheaper than us".
    """
    try:
        listing = (entry.get("listing_type_id") or "").strip().lower() or _UNKNOWN_LISTING
    except AttributeError:
        listing = _UNKNOWN_LISTING
    cuotas = _normalize_installments(entry) if isinstance(entry, dict) else "0"
    return f"{listing}|{cuotas}"


def _is_full_from_shipping_badges(entry: Dict[str, Any]) -> Optional[bool]:
    """Whether the competitor listing is Mercado Envíos Full.

    The catalogCompetition `format=processed` payload exposes this as the
    string ``FULL`` inside ``shipping_badges`` (live-verified). Missing or
    malformed badges → ``None`` ("sin dato"), never a false negative that
    would look like "we know they are not Full".
    """
    badges = entry.get("shipping_badges")
    if badges is None:
        return None
    if not isinstance(badges, list):
        return None
    return any(str(badge).strip().upper() == "FULL" for badge in badges)


def _to_ars(price: Optional[float], currency_id: Optional[str], tc_usd: Optional[float]) -> Optional[float]:
    """ARS value of a competitor `price`, or None when it cannot be
    established. None is NOT zero and NOT the raw number: an
    unconvertible price must be excluded from comparison and from the
    markup chain rather than silently compared as if it were ARS.

    `convertir_a_pesos` (pricing_calculator.py) returns its input
    UNCHANGED when `tipo_cambio` is falsy — acceptable fail-open for our
    own product cost, catastrophic here. This function never delegates a
    falsy-`tc_usd` USD price to it.
    """
    if price is None:
        return None
    if currency_id == "ARS":
        return float(price)
    if currency_id == "USD" and tc_usd:
        return convertir_a_pesos(float(price), "USD", tc_usd)
    return None


def _build_competitor(
    entry: Dict[str, Any],
    our_bucket_key: Optional[str],
    our_price_ars: Optional[float],
    context: Any,
    tc_usd: Optional[float],
    db: Session,
    mla: str,
    sell_in_out_batch: Optional[SellInOutBatch] = None,
) -> Dict[str, Any]:
    price = entry.get("price")
    currency_id = entry.get("currency_id")
    price_ars = _to_ars(price, currency_id, tc_usd)
    bucket_key = _bucket_key(entry)
    same_bucket = our_bucket_key is not None and bucket_key == our_bucket_key

    markup: Optional[float] = None
    markup_sell_in_out: Optional[float] = None
    if context is not None and price_ars is not None:
        markup = _markup_con_contexto(db, context, price_ars, mla=mla)
        # Same companion figure as the promos panel (`markup_sell_in_out`):
        # only when plain markup exists, and only from the batch resolved
        # once per MLA in `_build_ok_row` (never N sell-in/out reads).
        if markup is not None:
            markup_sell_in_out = _markup_sell_in_out_seguro(db, context, sell_in_out_batch, price_ars, mla)

    is_cheaper_than_us: Optional[bool] = None
    if same_bucket and price_ars is not None and our_price_ars is not None:
        is_cheaper_than_us = price_ars < our_price_ars

    return {
        "seller_id": entry.get("seller_id"),
        "item_id": entry.get("item_id"),
        "seller_nickname": entry.get("nickname"),
        "price": price,
        "currency_id": currency_id,
        "price_ars": price_ars,
        "currency_unconvertible": price is not None and price_ars is None,
        "listing_type_id": entry.get("listing_type_id"),
        "listing_label": entry.get("listing_label"),
        "installments": entry.get("installments"),
        "bucket_key": bucket_key,
        "same_bucket": same_bucket,
        "markup": markup,
        "markup_sell_in_out": markup_sell_in_out,
        "is_cheaper_than_us": is_cheaper_than_us,
        "shipping_free": bool(entry.get("shipping_free")) if "shipping_free" in entry else None,
        # From processed `shipping_badges` (e.g. FULL / ENCOMIENDA). Not the
        # same as free_shipping — Full is logistic, not a free-shipping flag.
        "is_full": _is_full_from_shipping_badges(entry),
        "shipping_badges": (
            [str(b) for b in entry["shipping_badges"]] if isinstance(entry.get("shipping_badges"), list) else None
        ),
        # Filled later by `_enrich_competitors_reputation` (same_bucket only).
        "reputation_level": None,
        "power_seller_status": None,
    }


def _build_ok_row(
    db: Session, mla: str, payload: Dict[str, Any], *, source: str = SOURCE_ITEMS_API
) -> MLCatalogCompetition:
    raw_competitors = payload.get("competitors") or []

    our_entry = next((c for c in raw_competitors if c.get("item_id") == mla), None)
    # A degraded ("unknown|…") key is the ABSENCE of a bucket, not a bucket.
    # Keeping it would make every other degraded competitor compare equal to
    # us and produce a bogus `is_cheaper_than_us` — the exact "falsely claim
    # cheaper than us" direction this module forbids. None disables the
    # comparison instead.
    our_bucket_key = _bucket_key(our_entry) if our_entry is not None else None
    if our_bucket_key is not None and our_bucket_key.startswith(f"{_UNKNOWN_LISTING}|"):
        our_bucket_key = None
    our_price = our_entry.get("price") if our_entry is not None else None
    our_currency_id = our_entry.get("currency_id") if our_entry is not None else None
    # ML returns seller_id as an INTEGER while our_seller_id is String(32).
    our_seller_id = _bounded_str(our_entry.get("seller_id") if our_entry is not None else None, 32)

    context = _resolve_pricing_context(db, mla)
    tc_usd = obtener_tipo_cambio_actual(db, "USD")
    our_price_ars = _to_ars(our_price, our_currency_id, tc_usd)
    # One sell-in/out batch for every competitor markup companion (same
    # discipline as resolving pricing context once per MLA).
    sell_in_out_batch = _sell_in_out_batch(db, context, mla) if context is not None else None

    competitors = [
        _build_competitor(
            entry,
            our_bucket_key,
            our_price_ars,
            context,
            tc_usd,
            db,
            mla,
            sell_in_out_batch=sell_in_out_batch,
        )
        for entry in raw_competitors
    ]

    competitor_count = len(competitors)
    if competitor_count in _SUSPICIOUS_ROUND_COUNTS:
        logger.warning(
            "Catalog competition for %s returned a suspiciously round competitor count (%d) — "
            "possible silent pagination truncation upstream.",
            mla,
            competitor_count,
        )

    canonical_bytes = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    source_payload_hash = sha256(canonical_bytes).hexdigest()

    # Every String column below is fed from the ML payload, so all of them go
    # through _bounded_str: see its docstring for why one bad value would
    # discard the entire batch.
    return MLCatalogCompetition(
        mla=mla,
        fecha_consulta=datetime.now(UTC),
        catalog_product_id=_bounded_str(payload.get("catalog_product_id"), 50),
        fetch_status="ok",
        source=source,
        our_item_id=_bounded_str(our_entry.get("item_id") if our_entry is not None else None, 20),
        our_seller_id=our_seller_id,
        our_price=our_price,
        our_currency_id=_bounded_str(our_currency_id, 8),
        our_bucket_key=_bounded_str(our_bucket_key, 64),
        competitors=competitors,
        competitor_count=competitor_count,
        source_payload_hash=source_payload_hash,
        error_detail=None,
    )


def _side_panel_entry(competitor: Dict[str, Any]) -> Dict[str, Any]:
    """A seller of the side panel's list in the shape `_build_ok_row` reads from `/products/{cpid}/items`: the page
    says "FULL" as a flag, the API as a shipping badge."""
    entry = {key: value for key, value in competitor.items() if key not in ("seller_nickname", "is_full")}
    entry["nickname"] = competitor.get("seller_nickname")
    if competitor.get("is_full") is not None:
        entry["shipping_badges"] = ["FULL"] if competitor["is_full"] else []
    return entry


class SidePanelCaptureRejected(ValueError):
    """A side-panel list that cannot be the catalog's sellers list; nothing is stored.

    `status_code` is 422 when the list itself is impossible, 409 when it contradicts ML's base data."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# How far the list's cheapest price may be from the base winner's (ML's price_to_win data) before the list is
# taken for a misread page: a parser that lost or invented a rival would move real promo prices.
SIDE_PANEL_MAX_BASE_GAP = 0.5


def _side_panel_rechazo(status_code: int, catalog_product_id: str, motivo: str) -> SidePanelCaptureRejected:
    logger.warning("catalog competition: side-panel list rejected for %s: %s", catalog_product_id, motivo)
    return SidePanelCaptureRejected(status_code, motivo)


def _precio_ganador_base(db: Session, mlas: Sequence[str]) -> Optional[float]:
    """The winner's ARS price in the latest base (price_to_win) row of any of `mlas`, or None."""
    row = (
        db.query(MLCatalogCompetition)
        .filter(
            MLCatalogCompetition.mla.in_(list(mlas)),
            MLCatalogCompetition.source == SOURCE_PRICE_TO_WIN,
            MLCatalogCompetition.fetch_status == "ok",
        )
        .order_by(MLCatalogCompetition.fecha_consulta.desc())
        .first()
    )
    for entry in (row.competitors or []) if row is not None else []:
        if isinstance(entry, dict) and entry.get("is_winner") and entry.get("price_ars") is not None:
            try:
                return float(entry["price_ars"])
            except (TypeError, ValueError):
                return None
    return None


def invalidar_side_panel_catalogo(db: Session, catalog_product_id: str) -> None:
    """The newest side-panel attempt of a catalog was rejected (409 or 422): no earlier list of it may decide C2
    any longer, and the base rules apply. Covers every listing of the catalog -- active, paused or closed --
    by the row's own catalog id or by `ml_items`."""
    listings = select(MlItem.item_id).where(MlItem.catalog_product_id == catalog_product_id)
    db.query(MLCatalogCompetition).filter(
        MLCatalogCompetition.source == SOURCE_SIDE_PANEL,
        or_(
            MLCatalogCompetition.catalog_product_id == catalog_product_id,
            MLCatalogCompetition.mla.in_(listings),
        ),
    ).update({MLCatalogCompetition.c2_eligible: False}, synchronize_session=False)
    db.commit()


def _rechazar_lista(db: Session, status_code: int, catalog_product_id: str, motivo: str) -> SidePanelCaptureRejected:
    """Reject the list (nothing stored) and put the catalog's earlier lists out of C2, so "base kept" holds."""
    invalidar_side_panel_catalogo(db, catalog_product_id)
    return _side_panel_rechazo(status_code, catalog_product_id, motivo)


def _validar_side_panel(
    db: Session, catalog_product_id: str, competitors: List[Dict[str, Any]], mlas: Sequence[str]
) -> bool:
    """Fail-closed checks of a side-panel list against what we know. Returns whether the list may decide C2 /
    Auto-aplicación; raises `SidePanelCaptureRejected` when it cannot be stored at all.

    The body schema already rejects duplicates, the catalog's own id as an item and prices <= 0. Here:
    an item id that is the id of any catalog of ours is not a listing (a catalog link read as a rival) -> 422.
    Against the winner of the latest base row of our listings: the list's cheapest ARS price more than 50% away,
    or no ARS price to compare -> 409. Either rejection makes the catalog's earlier lists ineligible. Without a base winner
    price there is nothing to check against: the list is stored for display only (not eligible)."""
    item_ids = [c["item_id"] for c in competitors]
    catalogos = set(
        db.execute(select(MlItem.catalog_product_id).where(MlItem.catalog_product_id.in_(item_ids))).scalars()
    )
    if catalogos:
        raise _rechazar_lista(db, 422, catalog_product_id, f"catalog ids listed as sellers: {sorted(catalogos)}")
    ganador = _precio_ganador_base(db, mlas)
    if not ganador or ganador <= 0:
        logger.info(
            "catalog competition: side-panel list for %s stored for display only (no base winner)", catalog_product_id
        )
        return False
    precios = [float(c["price"]) for c in competitors if c.get("currency_id", "ARS") == "ARS"]
    if not precios:
        raise _rechazar_lista(db, 409, catalog_product_id, "no ARS price to check against the base winner; base kept")
    minimo = min(precios)
    if abs(minimo - ganador) / ganador > SIDE_PANEL_MAX_BASE_GAP:
        raise _rechazar_lista(
            db,
            409,
            catalog_product_id,
            f"cheapest seller {minimo:.2f} is more than 50% away from the base winner {ganador:.2f}; base kept",
        )
    return True


def guardar_competencia_side_panel(
    db: Session, catalog_product_id: str, competitors: List[Dict[str, Any]]
) -> Tuple[List[str], bool]:
    """Store the catalog sellers list the side panel read from ML's `/p/{cpid}/s` page (owner L54/L55): one `ok`
    snapshot with `source='side_panel'` per active catalog publication of ours in that catalog, built like the
    items_api list (buckets, ARS prices, markups). ML is never called. Returns the MLAs stored, sorted (a catalog we
    do not sell in stores nothing), and whether the list may decide C2 (`_validar_side_panel`).
    """
    mlas = sorted(
        db.execute(
            select(MlItem.item_id).where(
                MlItem.catalog_product_id == catalog_product_id,
                MlItem.catalog_listing.is_(True),
                MlItem.status == "active",
            )
        ).scalars()
    )
    if not mlas:
        return [], False
    eligible = _validar_side_panel(db, catalog_product_id, competitors, mlas)
    payload = {"catalog_product_id": catalog_product_id, "competitors": [_side_panel_entry(c) for c in competitors]}
    for mla in mlas:
        row = _build_ok_row(db, mla, payload, source=SOURCE_SIDE_PANEL)
        row.c2_eligible = eligible
        db.add(row)
    db.commit()
    return mlas, eligible


def _build_failed_row(
    mla: str, fetch_status: str, detail: Optional[str], *, source: str = SOURCE_ITEMS_API
) -> MLCatalogCompetition:
    """Row for `not_catalog` / `error` outcomes: storing the failure IS the
    point — it lets a future cron record a no-op and lets the UI
    distinguish "no aplica" from "falló" instead of showing nothing.

    `detail` is truncated to the column width here rather than at each call
    site: an over-long value would fail the single end-of-loop commit and
    take the whole batch with it.
    """
    return MLCatalogCompetition(
        mla=mla,
        fecha_consulta=datetime.now(UTC),
        catalog_product_id=None,
        fetch_status=_bounded_str(fetch_status, 20) or "error",
        source=source,
        our_item_id=None,
        our_seller_id=None,
        our_price=None,
        our_currency_id=None,
        our_bucket_key=None,
        competitors=[],
        competitor_count=0,
        source_payload_hash=None,
        error_detail=_bounded_str(detail, _ERROR_DETAIL_MAX),
    )


def _stored_price_to_win(db: Session, mla: str, now: datetime) -> Optional[Dict[str, Any]]:
    """The price_to_win v2 body the publications sync already stored (`ml_item_competition`),
    when it is a good answer younger than `PTW_REUSE_MAX_AGE`: one ML call saved per MLA."""
    try:
        row = db.get(MlItemCompetition, mla)
    except Exception:  # noqa: BLE001 -- a missed reuse only costs one call
        logger.warning("No se pudo leer price_to_win guardado de %s", mla, exc_info=True)
        return None
    if not isinstance(row, MlItemCompetition) or row.http_status != 200 or not isinstance(row.raw, dict):
        return None
    # Same shape check as a live read (`ml_webhook_client.get_price_to_win`).
    if not isinstance(row.raw.get("status"), str) or "item_id" not in row.raw:
        return None
    fetched_at = row.fetched_at
    if fetched_at is None:
        return None
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=UTC)
    if now - fetched_at > PTW_REUSE_MAX_AGE:
        return None
    return row.raw


def _winner_entry(
    ptw: Dict[str, Any], product: Optional[Dict[str, Any]], tc_usd: Optional[float]
) -> Optional[Dict[str, Any]]:
    """The buy-box winner, in the same entry shape as a full-list competitor. price_to_win names
    the winning item; `/products/{id}` `buy_box_winner` adds its seller (needed for exclusions)."""
    ptw_winner = ptw.get("winner") if isinstance(ptw.get("winner"), dict) else {}
    buy_box = (product or {}).get("buy_box_winner")
    buy_box = buy_box if isinstance(buy_box, dict) else {}
    item_id = ptw_winner.get("item_id") or buy_box.get("item_id")
    if not item_id:
        return None
    same_item = buy_box.get("item_id") == item_id
    price = (
        ptw_winner.get("price") if ptw_winner.get("price") is not None else buy_box.get("price") if same_item else None
    )
    currency_id = ptw_winner.get("currency_id") or (buy_box.get("currency_id") if same_item else None)
    return {
        "item_id": _bounded_str(item_id, 20),
        "seller_id": _bounded_str(buy_box.get("seller_id"), 32) if same_item else None,
        "price": price,
        "currency_id": currency_id,
        "price_ars": _to_ars(price, currency_id, tc_usd),
        "is_winner": True,
    }


def _with_calls(row: MLCatalogCompetition, calls: int) -> MLCatalogCompetition:
    """Tag `row` with the ML calls it cost (`ml_calls`, not a column): the refresh worker
    counts them against its rate."""
    row.ml_calls = calls
    return row


async def _build_base_row(db: Session, mla: str, now: datetime) -> MLCatalogCompetition:
    """BASE snapshot from the endpoints ML still answers: price_to_win v2 (reused from
    `ml_item_competition` when fresh) and the buy-box winner of `/products/{cpid}`.
    `competitors` holds only the winner; there is no ranking."""
    calls = 0
    ptw = _stored_price_to_win(db, mla, now)
    if ptw is None:
        calls += 1
        ptw = await ml_webhook_client.get_price_to_win(mla)
    if not ptw:
        return _with_calls(
            _build_failed_row(mla, "error", "price_to_win unavailable", source=SOURCE_PRICE_TO_WIN), calls
        )
    status = ptw.get("status")
    catalog_product_id = ptw.get("catalog_product_id")
    # `not_listed` is "not competing right now" (prod: mostly paused or closed catalog listings,
    # some active ones), not "not a catalog listing": a good answer with no winner, so C2 is inert.
    product = None
    if status != PTW_NOT_LISTED:
        if not catalog_product_id:
            return _with_calls(
                _build_failed_row(
                    mla, "error", f"price_to_win {status} without catalog product", source=SOURCE_PRICE_TO_WIN
                ),
                calls,
            )
        calls += 1
        product = await ml_webhook_client.get_catalog_product(catalog_product_id)
    tc_usd = obtener_tipo_cambio_actual(db, "USD")
    winner = _winner_entry(ptw, product, tc_usd) if status != PTW_NOT_LISTED else None
    competitors = [winner] if winner is not None else []
    currency_id = ptw.get("currency_id")
    canonical = json.dumps(
        {"price_to_win": ptw, "buy_box_winner": (product or {}).get("buy_box_winner")}, sort_keys=True, default=str
    )
    row = MLCatalogCompetition(
        mla=mla,
        # Its own instant, like `_build_ok_row`: one batch may hold the same MLA twice, and
        # (mla, fecha_consulta) is unique.
        fecha_consulta=datetime.now(UTC),
        catalog_product_id=_bounded_str(catalog_product_id, 50),
        fetch_status="ok",
        source=SOURCE_PRICE_TO_WIN,
        our_item_id=_bounded_str(mla, 20),
        our_seller_id=None,
        our_price=ptw.get("current_price"),
        our_currency_id=_bounded_str(currency_id, 8),
        our_bucket_key=None,
        competitors=competitors,
        competitor_count=len(competitors),
        source_payload_hash=sha256(canonical.encode("utf-8")).hexdigest(),
        error_detail=None,
        ptw_status=_bounded_str(status, 30),
        price_to_win=ptw.get("price_to_win"),
        price_to_win_ars=_to_ars(ptw.get("price_to_win"), currency_id, tc_usd),
    )
    return _with_calls(row, calls)


def es_base(row: Any) -> bool:
    """True for a BASE snapshot (price_to_win + winner, no competitor ranking)."""
    return getattr(row, "source", None) == SOURCE_PRICE_TO_WIN


@dataclass(frozen=True)
class C2Base:
    """C2 inputs from BASE data. `umbral`: a promo at or under it takes the buy box (ML's
    price_to_win, which also weighs shipping and installments). None means C2 is inert."""

    umbral: Optional[float]
    ya_ganamos: bool


def c2_desde_base(row: Any, *, sellers_excluidos: Sequence[str] | None = None) -> C2Base:
    """C2 on BASE data. Without the ranking there is no "next rival": when the buy-box winner
    is a seller the PM unchecked, C2 stays inert (fail-closed)."""
    ya_ganamos = getattr(row, "ptw_status", None) in PTW_ALREADY_WINS
    excluded = {str(x) for x in (sellers_excluidos or []) if x}
    winners = [e for e in getattr(row, "competitors", None) or [] if isinstance(e, dict) and e.get("is_winner")]
    # No winner entry (price_to_win and buy_box_winner both silent): the exclusions cannot be checked.
    if excluded and not winners:
        return C2Base(umbral=None, ya_ganamos=ya_ganamos)
    for entry in winners:
        seller_id = str(entry.get("seller_id") or "")
        # An unknown seller (the product read failed) cannot be checked against the exclusions.
        if (excluded and not seller_id) or seller_id in excluded or str(entry.get("item_id") or "") in excluded:
            return C2Base(umbral=None, ya_ganamos=ya_ganamos)
    value = getattr(row, "price_to_win_ars", None)
    return C2Base(umbral=float(value) if value is not None else None, ya_ganamos=ya_ganamos)


_SNAPSHOT_CACHE_KEY = "ml_catalog_competition_snapshot_cache"
# C2/Auto require a fresh catalog (design: frescor obligatorio). Older → inert + enqueue refresh.
CATALOG_SNAPSHOT_MAX_AGE_SECONDS = 24 * 3600


_OK_SNAPSHOT_CACHE_KEY = "ml_catalog_competition_ok_snapshot_cache"
# ML's own rows (any source but side_panel): whether the listing left the catalog, and the base to fall back on when a
# side-panel list cannot place us (see obtener_snapshot_c2).
_ML_SNAPSHOT_CACHE_KEY = "ml_catalog_competition_ml_snapshot_cache"
_ML_OK_SNAPSHOT_CACHE_KEY = "ml_catalog_competition_ml_ok_snapshot_cache"


def _session_snapshot_cache(db: Session, key: str = _SNAPSHOT_CACHE_KEY) -> Dict[str, Optional[MLCatalogCompetition]]:
    info = getattr(db, "info", None)
    if not isinstance(info, dict):
        return {}
    return info.setdefault(key, {})


def prefetch_catalog_snapshots(db: Session, mlas: Sequence[str]) -> Dict[str, Optional[MLCatalogCompetition]]:
    """One batch read of the latest snapshot per MLA; fills the session cache for ``obtener_ultimo_snapshot``.

    Portable (no DISTINCT ON): load candidates ordered by fecha_consulta DESC and keep first per MLA.
    """
    ids = [mla for mla in dict.fromkeys(mlas) if mla]
    if not ids:
        return {}
    cache = _session_snapshot_cache(db)
    rows = (
        db.query(MLCatalogCompetition)
        .filter(MLCatalogCompetition.mla.in_(ids))
        .order_by(MLCatalogCompetition.mla.asc(), MLCatalogCompetition.fecha_consulta.desc())
        .all()
    )
    if not isinstance(rows, list):
        rows = []
    latest: Dict[str, Optional[MLCatalogCompetition]] = {mla: None for mla in ids}
    latest_ok: Dict[str, Optional[MLCatalogCompetition]] = {mla: None for mla in ids}
    latest_ml: Dict[str, Optional[MLCatalogCompetition]] = {mla: None for mla in ids}
    latest_ml_ok: Dict[str, Optional[MLCatalogCompetition]] = {mla: None for mla in ids}
    for row in rows:
        if not isinstance(row, MLCatalogCompetition):
            continue
        ok = row.fetch_status == "ok"
        from_ml = row.source != SOURCE_SIDE_PANEL
        for bucket, keep in ((latest, True), (latest_ok, ok), (latest_ml, from_ml), (latest_ml_ok, from_ml and ok)):
            if keep and bucket.get(row.mla) is None:
                bucket[row.mla] = row
    cache.update(latest)
    _session_snapshot_cache(db, _OK_SNAPSHOT_CACHE_KEY).update(latest_ok)
    _session_snapshot_cache(db, _ML_SNAPSHOT_CACHE_KEY).update(latest_ml)
    _session_snapshot_cache(db, _ML_OK_SNAPSHOT_CACHE_KEY).update(latest_ml_ok)
    return latest


def snapshot_is_fresh(row: Optional[MLCatalogCompetition], *, now: Optional[datetime] = None) -> bool:
    """True when the snapshot exists and is within ``CATALOG_SNAPSHOT_MAX_AGE_SECONDS``.

    Missing ``fecha_consulta`` on a present row → treated as fresh (legacy / unit stubs).
    """
    if row is None:
        return False
    consulted = getattr(row, "fecha_consulta", None)
    if consulted is None:
        return True
    if getattr(consulted, "tzinfo", None) is None:
        consulted = consulted.replace(tzinfo=UTC)
    ref = now if now is not None else datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    age = (ref - consulted).total_seconds()
    return age <= CATALOG_SNAPSHOT_MAX_AGE_SECONDS


def obtener_ultimo_snapshot(db: Session, mla: str) -> Optional[MLCatalogCompetition]:
    """Latest persisted snapshot row for `mla`, or `None` if it was never
    fetched.

    Uses the session prefetch cache when present. Otherwise equivalent to reading
    `v_ml_catalog_competition_latest` filtered to one MLA (`ORDER BY fecha_consulta
    DESC LIMIT 1`), without depending on the view's Postgres-only `DISTINCT ON`
    syntax — kept portable for the SQLite test database.
    """
    cache = _session_snapshot_cache(db)
    if mla in cache:
        return cache[mla]
    row = (
        db.query(MLCatalogCompetition)
        .filter(MLCatalogCompetition.mla == mla)
        .order_by(MLCatalogCompetition.fecha_consulta.desc())
        .first()
    )
    if isinstance(getattr(db, "info", None), dict):
        cache[mla] = row
    return row


def obtener_ultimo_snapshot_ok(db: Session, mla: str) -> Optional[MLCatalogCompetition]:
    """Latest snapshot of `mla` that has data (`fetch_status='ok'`), or `None`.

    This is the snapshot C2 uses (when fresh) and the panel shows under an error. Any source
    counts, so the freshness rule is just "the newest good row": a full list (items_api or
    side_panel) wins while it is newer than the BASE data, and newer BASE data wins over an
    older list. Uses the prefetch cache when present."""
    cache = _session_snapshot_cache(db, _OK_SNAPSHOT_CACHE_KEY)
    if mla in cache:
        return cache[mla]
    row = (
        db.query(MLCatalogCompetition)
        .filter(MLCatalogCompetition.mla == mla, MLCatalogCompetition.fetch_status == "ok")
        .order_by(MLCatalogCompetition.fecha_consulta.desc())
        .first()
    )
    if isinstance(getattr(db, "info", None), dict):
        cache[mla] = row
    return row


def _ultimo_snapshot_ml(db: Session, mla: str, *, ok: bool) -> Optional[MLCatalogCompetition]:
    """Newest snapshot of `mla` that came from ML (any source but `side_panel`), only `ok` ones when
    `ok`. Uses the prefetch cache when present."""
    cache = _session_snapshot_cache(db, _ML_OK_SNAPSHOT_CACHE_KEY if ok else _ML_SNAPSHOT_CACHE_KEY)
    if mla in cache:
        return cache[mla]
    query = db.query(MLCatalogCompetition).filter(
        MLCatalogCompetition.mla == mla, MLCatalogCompetition.source != SOURCE_SIDE_PANEL
    )
    if ok:
        query = query.filter(MLCatalogCompetition.fetch_status == "ok")
    row = query.order_by(MLCatalogCompetition.fecha_consulta.desc()).first()
    if isinstance(getattr(db, "info", None), dict):
        cache[mla] = row
    return row


def obtener_snapshot_c2(db: Session, mla: str) -> Tuple[Optional[MLCatalogCompetition], bool]:
    """The snapshot C2 decides on, and whether the listing left the catalog.

    handoffs/catalogo-competencia-c-mapeo.md, "which row wins" (owner L55):
    1. A full list (`items_api` or `side_panel`) that is `ok` and newer than the latest base row wins.
    2. Otherwise the latest `price_to_win` base row.
    3. The caller then checks the chosen row is younger than 24h; if not, C2 is inert and a refresh
       is enqueued. A list older than the base is never the newest, so it never wins; a stale list
       over a stale base stays inert.

    Fail-closed on top: when ML's newest row says `not_catalog` (the listing left the catalog), C2
    is inert and there is nothing to refresh, so it returns `(None, True)`; a later side-panel
    capture does not overrule what ML says about our own listing. A side-panel list that is not
    `c2_eligible` (never checked against ML's base winner, or a newer list of the catalog was
    rejected) or that cannot place us -- our row missing, or with no known bucket, so C2 would find
    no rival -- does not displace the base: ML's newest `ok` row is used instead."""
    latest_ml = _ultimo_snapshot_ml(db, mla, ok=False)
    if isinstance(latest_ml, MLCatalogCompetition) and latest_ml.fetch_status == "not_catalog":
        return None, True
    newest_ok = obtener_ultimo_snapshot_ok(db, mla)
    if (
        isinstance(newest_ok, MLCatalogCompetition)
        and newest_ok.source == SOURCE_SIDE_PANEL
        and (newest_ok.c2_eligible is not True or _resolve_our_bucket_key(newest_ok) is None)
    ):
        return _ultimo_snapshot_ml(db, mla, ok=True), False
    return newest_ok, False


def _our_competitor_entry(row: MLCatalogCompetition) -> Optional[Dict[str, Any]]:
    """Our listing inside `row.competitors`, keyed by `our_item_id` or `mla`."""
    our_id = getattr(row, "our_item_id", None) or getattr(row, "mla", None)
    if not our_id:
        return None
    for entry in row.competitors or []:
        if isinstance(entry, dict) and entry.get("item_id") == our_id:
            return entry
    return None


def _resolve_our_bucket_key(row: MLCatalogCompetition) -> Optional[str]:
    """Recompute our bucket from stored competitor fields (read-time).

    Ignores persisted `our_bucket_key` / `same_bucket` so a corrected
    `_normalize_installments` fixes historical snapshots without MeLi.
    Degrades to None when our row is missing or unbucketable (under-claim).
    """
    our_entry = _our_competitor_entry(row)
    if our_entry is None:
        return None
    key = _bucket_key(our_entry)
    if key.startswith(f"{_UNKNOWN_LISTING}|"):
        return None
    return key


def _our_price_ars(row: MLCatalogCompetition) -> Optional[float]:
    """ARS price for undercutting comparisons — fail-closed on currency.

    If our competitor entry exists but `price_ars` is missing (USD without
    FX / unconvertible), do **not** fall through to raw `row.our_price`:
    that column may still hold the unconverted amount and would silently
    under/over-cut by ~1000×. Only use `row.our_price` when there is no
    entry and `our_currency_id` is ARS (or missing entry entirely with ARS).
    """
    our_entry = _our_competitor_entry(row)
    if our_entry is not None:
        if our_entry.get("currency_unconvertible"):
            return None
        price = our_entry.get("price_ars")
        if price is None:
            return None
        try:
            return float(price)
        except (TypeError, ValueError):
            return None
    currency = getattr(row, "our_currency_id", None)
    if currency not in (None, "ARS"):
        return None
    raw = getattr(row, "our_price", None)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _competitors_matching_bucket(row: MLCatalogCompetition, our_key: Optional[str]) -> List[Dict[str, Any]]:
    """Same-bucket rows using read-time `_bucket_key`, with persisted-flag fallback."""
    competitors = [c for c in (row.competitors or []) if isinstance(c, dict)]
    if our_key is None:
        # Incomplete snapshot / unit fixtures without our listing fields.
        return [c for c in competitors if c.get("same_bucket")]
    return [c for c in competitors if _bucket_key(c) == our_key]


def _sort_competitors_by_price(competitors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def _sort_key(competitor: Dict[str, Any]) -> tuple:
        price = competitor.get("price_ars")
        # None / non-numeric prices sort after every known ARS price.
        try:
            price_key = (1, 0.0) if price is None else (0, float(price))
        except (TypeError, ValueError):
            price_key = (1, 0.0)
        item_id = competitor.get("item_id") or ""
        return (price_key[0], price_key[1], item_id)

    return sorted(competitors, key=_sort_key)


# Pause between /users/{id} calls — ML proxy is globally throttled.
_SELLER_REPUTATION_PAUSE_S = 0.12
# Process-local seller reputation cache so interactive refresh never blocks
# on N×/users (a 100-competitor catalog hung the UI ~2+ min).
_REP_CACHE_TTL_S = 6 * 3600
_seller_rep_cache: Dict[str, Tuple[float, Dict[str, Optional[str]]]] = {}
_seller_rep_lock = threading.Lock()
# Bounded pool — never fire unbounded daemon threads per refresh (Chicho #2331).
_REPUTATION_ENRICH_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="catalog-rep")


def _reputation_fields_from_seller(seller: Optional[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """Map a `/users/{id}` payload into the two fields we persist on competitors."""
    if not seller:
        return {"reputation_level": None, "power_seller_status": None}
    rep = seller.get("seller_reputation")
    if not isinstance(rep, dict):
        return {"reputation_level": None, "power_seller_status": None}
    level = rep.get("level_id")
    power = rep.get("power_seller_status")
    return {
        "reputation_level": _bounded_str(level, 32) if level is not None else None,
        "power_seller_status": _bounded_str(power, 32) if power is not None else None,
    }


def _rep_cache_get(seller_id: Any) -> Optional[Dict[str, Optional[str]]]:
    key = str(seller_id)
    with _seller_rep_lock:
        hit = _seller_rep_cache.get(key)
        if not hit:
            return None
        expires_at, fields = hit
        if expires_at < time.monotonic():
            _seller_rep_cache.pop(key, None)
            return None
        return fields


def _rep_cache_put(seller_id: Any, fields: Dict[str, Optional[str]]) -> None:
    with _seller_rep_lock:
        _seller_rep_cache[str(seller_id)] = (time.monotonic() + _REP_CACHE_TTL_S, fields)


def _clear_seller_rep_cache() -> None:
    """Test helper — drop the process-local reputation cache."""
    with _seller_rep_lock:
        _seller_rep_cache.clear()


def _collect_unique_seller_ids(rows: Sequence[MLCatalogCompetition]) -> List[Any]:
    """Unique ``seller_id`` values across every competitor in the batch.

    One list for the whole refresh (manual multi-MLA or worker) so each
    seller is fetched **once**, never once-per-publication.
    """
    seller_ids: List[Any] = []
    seen: set[str] = set()
    for row in rows:
        # BASE rows show no reputation (only the winner): a /users call would be ML traffic
        # outside the worker's call count.
        if getattr(row, "fetch_status", None) != "ok" or es_base(row):
            continue
        for competitor in row.competitors or []:
            seller_id = competitor.get("seller_id")
            if seller_id is None or seller_id == "":
                continue
            key = str(seller_id)
            if key in seen:
                continue
            seen.add(key)
            seller_ids.append(seller_id)
    return seller_ids


def _apply_reputation_cache(
    competitors: List[Dict[str, Any]],
    cache: Dict[str, Dict[str, Optional[str]]],
) -> None:
    """Stamp reputation fields from a shared seller cache (mutates in place)."""
    for competitor in competitors:
        seller_id = competitor.get("seller_id")
        fields = cache.get(str(seller_id)) if seller_id is not None and seller_id != "" else None
        if fields is None:
            competitor["reputation_level"] = None
            competitor["power_seller_status"] = None
        else:
            competitor["reputation_level"] = fields["reputation_level"]
            competitor["power_seller_status"] = fields["power_seller_status"]


def _stamp_reputation_from_process_cache(rows: Sequence[MLCatalogCompetition]) -> None:
    """Apply only already-known seller reputation (no HTTP). Instant."""
    cache: Dict[str, Dict[str, Optional[str]]] = {}
    for seller_id in _collect_unique_seller_ids(rows):
        fields = _rep_cache_get(seller_id)
        if fields is not None:
            cache[str(seller_id)] = fields
    for row in rows:
        if getattr(row, "fetch_status", None) != "ok":
            continue
        _apply_reputation_cache(row.competitors or [], cache)


async def _fetch_seller_reputation_cache(seller_ids: Sequence[Any]) -> Dict[str, Dict[str, Optional[str]]]:
    """``GET /users/{id}`` once per unique seller; throttled; fail-open per id.

    Reuses the process cache; only misses hit the proxy.
    """
    cache: Dict[str, Dict[str, Optional[str]]] = {}
    missing: List[Any] = []
    for seller_id in seller_ids:
        cached = _rep_cache_get(seller_id)
        if cached is not None:
            cache[str(seller_id)] = cached
        else:
            missing.append(seller_id)

    for index, seller_id in enumerate(missing):
        if index > 0:
            await asyncio.sleep(_SELLER_REPUTATION_PAUSE_S)
        try:
            seller = await ml_webhook_client.get_seller(seller_id)
            fields = _reputation_fields_from_seller(seller)
        except Exception:  # noqa: BLE001 — one seller must not abort the batch
            logger.exception("No se pudo obtener reputación del vendedor %s", seller_id)
            fields = {"reputation_level": None, "power_seller_status": None}
        _rep_cache_put(seller_id, fields)
        cache[str(seller_id)] = fields
    return cache


async def _enrich_rows_reputation(rows: Sequence[MLCatalogCompetition]) -> None:
    """Batch reputation enrich: unique sellers across **all** rows, one fetch each.

    Never raises; missing sellers leave ``None`` fields.
    """
    seller_ids = _collect_unique_seller_ids(rows)
    if not seller_ids:
        for row in rows:
            if getattr(row, "fetch_status", None) == "ok":
                _apply_reputation_cache(row.competitors or [], {})
        return
    cache = await _fetch_seller_reputation_cache(seller_ids)
    for row in rows:
        if getattr(row, "fetch_status", None) != "ok":
            continue
        _apply_reputation_cache(row.competitors or [], cache)


def _schedule_background_reputation_enrich(row_ids: Sequence[int]) -> None:
    """Fetch unique sellers once and patch persisted snapshots off the request (bounded pool)."""
    ids: List[int] = []
    for raw_id in row_ids:
        if raw_id is None:
            continue
        try:
            ids.append(int(raw_id))
        except (TypeError, ValueError):
            continue
    if not ids:
        return

    def _run() -> None:
        try:
            asyncio.run(_background_reputation_enrich(ids))
        except Exception:  # noqa: BLE001 — never affect the request path
            logger.exception("Background reputation enrich failed for rows %s", ids)

    _REPUTATION_ENRICH_POOL.submit(_run)


async def _background_reputation_enrich(row_ids: Sequence[int]) -> None:
    """Reload snapshots by id, enrich once per unique seller, rewrite JSONB."""
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        rows = db.query(MLCatalogCompetition).filter(MLCatalogCompetition.id.in_(list(row_ids))).all()
        if not rows:
            return
        await _enrich_rows_reputation(rows)
        for row in rows:
            flag_modified(row, "competitors")
        db.commit()
    except Exception:  # noqa: BLE001
        logger.exception("No se pudo persistir reputación en background para %s", list(row_ids))
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
    finally:
        db.close()


def undercutting_competitors(row: Optional[MLCatalogCompetition]) -> List[Dict[str, Any]]:
    """Competitors from `row` that are BOTH in the same bucket as the
    queried MLA AND strictly cheaper than us (design #1210 section 3.4 /
    product decision #6, spec C2.6). Never includes a same-price or
    more-expensive competitor, and never a different-bucket one — those
    stay hidden, not greyed.

    Bucket membership is recomputed at read time from stored
    `listing_type_id` + `installments` (see module hard rules). Persisted
    `same_bucket` / `is_cheaper_than_us` are only a fallback when our
    listing cannot be resolved in the snapshot.

    `row` may be `None` (never fetched) or a failed row (`competitors`
    already `[]`) — both degrade to an empty list.
    """
    if row is None:
        return []
    our_key = _resolve_our_bucket_key(row)
    our_price = _our_price_ars(row)
    if our_key is None or our_price is None:
        return [
            c
            for c in (row.competitors or [])
            if isinstance(c, dict) and c.get("same_bucket") and c.get("is_cheaper_than_us") is True
        ]
    cheaper: List[Dict[str, Any]] = []
    for competitor in _competitors_matching_bucket(row, our_key):
        price = competitor.get("price_ars")
        if price is None:
            continue
        try:
            if float(price) < our_price:
                cheaper.append(competitor)
        except (TypeError, ValueError):
            continue
    return cheaper


def same_bucket_competitors(row: Optional[MLCatalogCompetition]) -> List[Dict[str, Any]]:
    """All competitors in the same bucket as the queried MLA, regardless of
    price — cheaper, equal, or more expensive. Different-bucket rows stay
    out. Ordered by `price_ars` ascending (`None` last), then `item_id`.

    Recomputes bucket at read time from stored fields (no MeLi). Sibling of
    `undercutting_competitors` for the publication-panel ranking (wide
    Promos column 2); does not replace undercutting for the Productos tree.
    """
    if row is None:
        return []
    our_key = _resolve_our_bucket_key(row)
    return _sort_competitors_by_price(_competitors_matching_bucket(row, our_key))


def effective_same_bucket_competitors(
    row: Optional[MLCatalogCompetition],
    *,
    sellers_excluidos: Sequence[str] | None = None,
) -> List[Dict[str, Any]]:
    """``same_bucket_competitors`` minus unchecked sellers (``sellers_excluidos``).

    Absent / empty exclusions = everyone checked (PM default). New sellers on
    a fresh snapshot are not in the JSONB list → they count.
    """
    excluded = {str(x) for x in (sellers_excluidos or []) if x}
    if not excluded:
        return same_bucket_competitors(row)

    def _counts(competitor: Dict[str, Any]) -> bool:
        # Prefer seller_id (PM excludes a seller). Legacy rows may still store item_id.
        seller_id = str(competitor.get("seller_id") or "")
        item_id = str(competitor.get("item_id") or "")
        if seller_id and seller_id in excluded:
            return False
        if item_id and item_id in excluded:
            return False
        return True

    return [c for c in same_bucket_competitors(row) if _counts(c)]


def min_rival_price_ars(
    row: Optional[MLCatalogCompetition],
    *,
    our_item_id: str,
    sellers_excluidos: Sequence[str] | None = None,
) -> Optional[float]:
    """Cheapest checked rival ``price_ars`` in-bucket (excludes ``our_item_id``).

    ``None`` when there is no priced rival → C2 catalog-win is inert.
    """
    prices: List[float] = []
    for competitor in effective_same_bucket_competitors(row, sellers_excluidos=sellers_excluidos):
        item_id = competitor.get("item_id") or ""
        if item_id == our_item_id:
            continue
        price = competitor.get("price_ars")
        if price is None:
            continue
        prices.append(float(price))
    return min(prices) if prices else None


async def refrescar_competencia_catalogo(
    db: Session,
    mlas: List[str],
    *,
    wait_reputation: bool = False,
) -> List[MLCatalogCompetition]:
    """Fetches, buckets, prices and PERSISTS one snapshot row per MLA in
    `mlas`. Called by the manual per-MLA refresh endpoint (slice C2) and by
    the `ml_publications.catalog_competition_refresh` worker (hay_mejores
    enqueue). Same code path for both — no schema change per caller.

    Reputation: unique sellers across the batch are fetched **once** (never
    once-per-publication). By default (``wait_reputation=False``) the HTTP
    refresh returns as soon as the catalog snapshot is committed — only
    process-cache hits are stamped inline; missing sellers are filled via a
    bounded ThreadPoolExecutor and patched onto the row. Pass ``wait_reputation=True``
    (tests / worker that can afford the wait) to enrich inline before commit.

    Never raises for a single MLA's FETCH failure: a `not_catalog`, an
    `error`, or an unexpected exception still produces a persisted row, so
    the caller gets exactly `len(mlas)` rows back.

    That promise covers the fetch, NOT the commit. The commit happens once,
    after the loop, and a persistence failure still propagates and loses the
    batch — which is why every ML-supplied value goes through
    `_bounded_str` before it reaches a column.
    """
    rows: List[MLCatalogCompetition] = []
    # ML's answer about the competitor list, recorded on the breaker once the
    # loop is over (after the optional rollback below, so it is not discarded).
    ml_reachable = False
    ml_blocked = False
    now = datetime.now(UTC)
    # The full list stays the first choice: it is asked whenever the breaker allows it (closed,
    # or its probe due), so ML lifting the block brings it back with no code change. While ML
    # blocks it, the snapshot is BASE data instead (`_build_base_row`).
    ask_full_list = ml_block.allows_call(now, db)

    for mla in mlas:
        # A batch is expensive: each MLA costs 3+N calls through ml-webhook's
        # globally throttled ML proxy. The commit happens once, after the
        # loop, so ANY exception here would discard every row already paid
        # for — not just this MLA's. Degrade to an error row instead.
        try:
            if not ask_full_list:
                row = await _build_base_row(db, mla, now)
                rows.append(row)
                continue
            result = await ml_webhook_client.get_catalog_competition(mla)
            list_calls = 1
            # `status` is normalised because it lands in a NOT NULL column:
            # persisting None would fail the commit for the whole batch.
            status = (result or {}).get("status") or "error"

            if status == "ok":
                row = _build_ok_row(db, mla, result.get("payload") or {})
                ml_reachable = True
            else:
                detail = (result or {}).get("detail")
                if ml_block.is_block_detail(detail):
                    # One blocked answer is enough: the rest of the batch goes straight to BASE data.
                    ml_blocked = True
                    ask_full_list = False
                    row = await _build_base_row(db, mla, now)
                    list_calls += row.ml_calls
                else:
                    row = _build_failed_row(mla, status, detail)
            _with_calls(row, list_calls)
        except Exception as e:  # noqa: BLE001 — one MLA must not sink the batch
            logger.exception("Fallo inesperado obteniendo competencia de catálogo para %s", mla)
            row = _build_failed_row(mla, "error", str(e)[:500])

        rows.append(row)

    if wait_reputation:
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            logger.exception("No se pudo liberar la sesión antes del enrich de reputación")
        try:
            await _enrich_rows_reputation(rows)
        except Exception:  # noqa: BLE001 — reputation is best-effort
            logger.exception(
                "No se pudo enriquecer reputación de competencia (batch de %s MLAs)",
                len(mlas),
            )
    else:
        # Instant: cache hits only. HTTP /users runs in background after commit.
        _stamp_reputation_from_process_cache(rows)

    # Joins the rows' transaction. An ok answer wins: ML returned competitors.
    if ml_reachable:
        ml_block.record_reachable(db)
    elif ml_blocked:
        ml_block.record_blocked(db, datetime.now(UTC))

    for row in rows:
        db.add(row)

    db.commit()
    for row in rows:
        db.refresh(row)

    if not wait_reputation:
        _schedule_background_reputation_enrich(
            [row.id for row in rows if getattr(row, "fetch_status", None) == "ok" and row.id is not None]
        )

    return rows
