"""Clásica price = the lowest active Clásica publication (odd/tasks/clasica-precio-mas-bajo.md).

Owner (22/12): "Hay que ir poniendo el precio de publicación más baja, si se desactiva la más baja ir a la siguiente, y
así hasta que no haya ninguna". This replaces "the latest activated promo wins" for `precio_lista_ml`:

- A product's Clásica publications come from OUR link system, never from the ERP/GBP report (owner 22/12: "nosotros
  tenemos nuestro propio sistema de vinculación"): the store links `ml_item_product_links` with `match_status =
  'linked'` (the Publicaciones ML panel), any variation, whose `ml_items.listing_type_id` is `gold_special` (the
  classic list, as `ml_publications.pricelist_resolver` maps it). `publicaciones_ml.item_id`, rewritten from GBP on
  every sync, is not read here.
- A publication counts only when the ML publications store (`ml_items`, kept fresh by its reconcile and sweep lanes)
  reports it `active`, not gone and not never-existed. A stale promo row in the promotions mirror, or a deleted listing
  the ERP report still links (owner: "MLA2517958828 es una notebook hp que tiene la publicación eliminada"), never counts.
- Its price is what the buyer pays now (`ml_item_sale_prices.amount`, promo included). The lowest wins (ties by MLA).
- With no active publication nothing is written; the paused rule of the auto-delete deletes the price after N1 days.
- A manual edit (or a deletion) still wins until the winning publication changes after it: its latest status or
  sale-price event (`ml_item_events`), else when the store first saw it. Activity on other publications never counts.
- Every write leaves historial (`usuario_id` NULL, `motivo` names the rule and the MLA).

Triggers: `promo_price_propagation.recompute_item` (panel, the promo queue, the promo cron), the status and sale-price
events of the store (`enqueue_from_events`, queued into the same `promo_price_recompute_queue`) and the daily pass
(`sync_clasica`, before the auto-delete), which also marks deleted publications `activo = false`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Iterable, Optional, Sequence

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.ml_publications import MlItem, MlItemEvent, MlItemProductLink, MlItemSalePrice
from app.models.producto import HistorialPrecio, ProductoPricing
from app.models.producto_precio_origen import ProductoPrecioOrigen
from app.models.publicacion_ml import PublicacionML
from app.services.ml_publications.events import PRICE_CHANGED, STATUS_EVENT_BY_VALUE, STATUS_EVENT_OTHER
from app.services.ml_publications.links import STATUS_LINKED

logger = logging.getLogger(__name__)

CLASICA_LISTING_TYPE = "gold_special"
COLUMNA = "precio_lista_ml"
MOTIVO = "Precio Clásica = publicación más baja"
ORIGEN_PUBLICACION = "publicacion"
ORIGEN_PROMO = "promo"

ESCRITO = "written"
SIN_CAMBIO = "skipped_unchanged"
SIN_PUBLICACION = "skipped_no_active_publication"
CONGELADO = "skipped_frozen_manual"
SIN_FILA = "skipped_no_pricing_row"

_STATUS_EVENTS = tuple(STATUS_EVENT_BY_VALUE.values()) + (STATUS_EVENT_OTHER,)
_SALE = "sale"
# A publication ML deleted or closed for good: the daily pass marks it `activo = false` (owner 22/12).
_DEAD_SUB_STATUS = ("deleted", "forbidden")
_CHUNK = 500


@dataclass(frozen=True)
class Winner:
    mla: str
    price: float
    promo_id: Optional[str]
    changed_at: Optional[datetime]


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _chunks(values: Sequence, size: int = _CHUNK) -> Iterable[Sequence]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def lowest_active_publications(db: Session, item_ids: Sequence[int]) -> dict[int, Winner]:
    """{item_id: its lowest active Clásica publication}; products without one are absent. Two queries per chunk."""
    winners: dict[int, Winner] = {}
    for chunk in _chunks(sorted(set(item_ids))):
        rows = (
            db.query(
                MlItemProductLink.producto_item_id,
                MlItem.item_id,
                MlItemSalePrice.amount,
                MlItemSalePrice.promotion_id,
                MlItem.first_seen_at,
                MlItem.sub_status,
            )
            .join(MlItem, MlItem.item_id == MlItemProductLink.item_id)
            .join(MlItemSalePrice, MlItemSalePrice.item_id == MlItem.item_id)
            .filter(
                MlItemProductLink.producto_item_id.in_(chunk),
                MlItemProductLink.match_status == STATUS_LINKED,
                MlItem.listing_type_id == CLASICA_LISTING_TYPE,
                MlItem.status == "active",
                MlItem.gone_at.is_(None),
                MlItem.never_existed.is_not(True),
                MlItemSalePrice.gone_at.is_(None),
                MlItemSalePrice.amount > 0,
            )
            .distinct()
            .order_by(MlItemProductLink.producto_item_id, MlItemSalePrice.amount, MlItem.item_id)
            .all()
        )
        best: dict[int, tuple] = {}
        for row in rows:
            # "active" with a deleted/forbidden sub_status is dead too (same rule as `_is_dead`); ARRAY column, so
            # checked here: rows come cheapest first, so skipping one falls to the next.
            if not _is_dead("active", row[5], None, False):
                best.setdefault(row[0], row)
        changed = _last_changes(db, [row[1] for row in best.values()])
        for item_id, (_, mla, amount, promo_id, first_seen, _sub) in best.items():
            winners[item_id] = Winner(
                mla=mla,
                price=float(amount),
                promo_id=promo_id or None,
                changed_at=_aware(changed.get(mla) or first_seen),
            )
    return winners


def _last_changes(db: Session, mlas: list[str]) -> dict[str, datetime]:
    """Each MLA's latest status or sale-price event: when it last became (or stopped being) the price it is."""
    if not mlas:
        return {}
    rows = (
        db.query(MlItemEvent.item_id, func.max(MlItemEvent.observed_at))
        .filter(
            MlItemEvent.item_id.in_(mlas),
            or_(
                MlItemEvent.event_type.in_(_STATUS_EVENTS),
                (MlItemEvent.event_type == PRICE_CHANGED) & (MlItemEvent.price_kind == _SALE),
            ),
        )
        .group_by(MlItemEvent.item_id)
    )
    return {mla: observed for mla, observed in rows}


def last_sale_price_moves(db: Session, mlas: Sequence[str]) -> dict[str, datetime]:
    """When the price the buyer pays in each publication last moved, by a promo (joined, changed or ended) or by hand;
    a publication whose price never moved since the store first saw it is absent. A price that goes missing for a while
    (a paused publication) and comes back the same did not move, so each price is compared with the last known one."""
    result: dict[str, datetime] = {}
    for chunk in _chunks(sorted(set(mlas))):
        rows = (
            db.query(MlItemEvent.item_id, MlItemEvent.old_value, MlItemEvent.new_value, MlItemEvent.observed_at)
            .filter(
                MlItemEvent.item_id.in_(chunk),
                MlItemEvent.event_type == PRICE_CHANGED,
                MlItemEvent.price_kind == _SALE,
            )
            .order_by(MlItemEvent.item_id, MlItemEvent.observed_at, MlItemEvent.id)
        )
        known: dict[str, float] = {}
        for mla, old, new, observed_at in rows:
            if old is not None:
                known[mla] = float(old)
            if new is None:
                continue
            if mla in known and round(known[mla], 2) != round(float(new), 2):
                result[mla] = _aware(observed_at)
            known[mla] = float(new)
    return result


def _origin(db: Session, item_id: int) -> Optional[ProductoPrecioOrigen]:
    return (
        db.query(ProductoPrecioOrigen)
        .filter(ProductoPrecioOrigen.item_id == item_id, ProductoPrecioOrigen.column_key == COLUMNA)
        .first()
    )


def _frozen_by_manual(origin: Optional[ProductoPrecioOrigen], winner: Winner) -> bool:
    """A manual edit (or deletion) strictly after the winner's own last change keeps the column."""
    if origin is None or origin.origen != "manual":
        return False
    if winner.changed_at is None:
        return True
    return _aware(origin.fecha) > winner.changed_at


def _set_origin(db: Session, item_id: int, winner: Winner, origin: Optional[ProductoPrecioOrigen], now: datetime):
    origen = ORIGEN_PROMO if winner.promo_id else ORIGEN_PUBLICACION
    if origin is None:
        db.add(
            ProductoPrecioOrigen(
                item_id=item_id, column_key=COLUMNA, origen=origen, promo_id=winner.promo_id, mla=winner.mla, fecha=now
            )
        )
        return
    if (origin.origen, origin.promo_id, origin.mla) != (origen, winner.promo_id, winner.mla):
        origin.origen, origin.promo_id, origin.mla, origin.fecha = origen, winner.promo_id, winner.mla, now


_UNSET = object()


def apply_winner(
    db: Session,
    item_id: int,
    winner: Optional[Winner],
    *,
    now: Optional[datetime] = None,
    origin=_UNSET,
    pricing=_UNSET,
) -> str:
    """Writes `winner`'s price into the product's Clásica (no markup recompute: the caller runs the shared one for
    every written product). Returns the outcome; only `written` changed the price. A batch caller passes the product's
    already-loaded `origin` and `pricing` (None = it has none); a single-product caller lets them be read here."""
    if winner is None:
        return SIN_PUBLICACION
    now = now or datetime.now(UTC)
    if origin is _UNSET:
        origin = _origin(db, item_id)
    if _frozen_by_manual(origin, winner):
        return CONGELADO
    if pricing is _UNSET:
        pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
    if pricing is None:
        return SIN_FILA
    _set_origin(db, item_id, winner, origin, now)
    actual = pricing.precio_lista_ml
    if actual is not None and round(float(actual), 2) == round(winner.price, 2):
        db.flush()
        return SIN_CAMBIO
    db.add(
        HistorialPrecio(
            producto_pricing_id=pricing.id,
            precio_anterior=float(actual) if actual is not None else None,
            precio_nuevo=winner.price,
            usuario_id=None,
            motivo=f"{MOTIVO} ({winner.mla})",
        )
    )
    pricing.precio_lista_ml = winner.price
    pricing.fecha_modificacion = now
    db.flush()
    return ESCRITO


def _is_dead(status, sub_status, gone_at, never_existed) -> bool:
    if never_existed or gone_at is not None or status == "closed":
        return True
    return any(s in _DEAD_SUB_STATUS for s in (sub_status or ()))


def deactivate_dead_publications(db: Session) -> int:
    """`publicaciones_ml.activo` follows the store: false for a publication ML deleted, closed or never had, true
    again for one it reports alive. A publication the store has no row for is left as is (unknown). Returns how many
    were marked inactive."""
    rows = (
        db.query(
            PublicacionML.id,
            PublicacionML.activo,
            MlItem.status,
            MlItem.sub_status,
            MlItem.gone_at,
            MlItem.never_existed,
        )
        .join(MlItem, MlItem.item_id == PublicacionML.mla)
        .all()
    )
    to_dead: list[int] = []
    to_alive: list[int] = []
    for pub_id, activo, status, sub_status, gone_at, never_existed in rows:
        alive = not _is_dead(status, sub_status, gone_at, never_existed)
        if activo != alive:
            (to_alive if alive else to_dead).append(pub_id)
    for ids, value in ((to_dead, False), (to_alive, True)):
        for chunk in _chunks(ids):
            db.query(PublicacionML).filter(PublicacionML.id.in_(chunk)).update(
                {PublicacionML.activo: value}, synchronize_session=False
            )
    db.flush()
    if to_dead:
        logger.info("clasica: %d publications marked inactive (deleted/closed on ML)", len(to_dead))
    return len(to_dead)


def sync_clasica(db: Session, *, now: Optional[datetime] = None, deadline: Optional[datetime] = None) -> dict:
    """The daily pass: marks deleted publications inactive, then sets every product's Clásica from its lowest active
    publication. Commits per chunk and stops between chunks once `deadline` passed."""
    from app.core.config import settings
    from app.services.web_transferencia import MOTIVO_PROMO, recalcular_tras_cambio_de_precio

    now = now or datetime.now(UTC)
    deactivated = deactivate_dead_publications(db)
    db.commit()
    result = {"publications_deactivated": deactivated, "written": 0, "frozen_manual": 0, "stopped_at_deadline": False}
    if not settings.PROMOS_WRITE_ENABLED:
        result["disabled"] = True
        return result

    item_ids = clasica_products(db)
    for chunk in _chunks(sorted(item_ids), 200):
        if deadline is not None and datetime.now(UTC) >= deadline:
            result["stopped_at_deadline"] = True
            break
        winners = lowest_active_publications(db, chunk)
        # One read each for the chunk's origins and pricing rows, never one per product.
        origins = {
            o.item_id: o
            for o in db.query(ProductoPrecioOrigen).filter(
                ProductoPrecioOrigen.item_id.in_(chunk), ProductoPrecioOrigen.column_key == COLUMNA
            )
        }
        pricings = {p.item_id: p for p in db.query(ProductoPricing).filter(ProductoPricing.item_id.in_(chunk))}
        written: list[int] = []
        for item_id in chunk:
            outcome = apply_winner(
                db,
                item_id,
                winners.get(item_id),
                now=now,
                origin=origins.get(item_id),
                pricing=pricings.get(item_id),
            )
            if outcome == ESCRITO:
                written.append(item_id)
            elif outcome == CONGELADO:
                result["frozen_manual"] += 1
        if written:
            recalcular_tras_cambio_de_precio(db, written, MOTIVO_PROMO)
        db.commit()
        result["written"] += len(written)
    return result


def clasica_products(db: Session, mlas: Optional[Sequence[str]] = None) -> list[int]:
    """Products with a linked Clásica publication (any status), optionally only those of `mlas`."""
    query = (
        db.query(MlItemProductLink.producto_item_id)
        .join(MlItem, MlItem.item_id == MlItemProductLink.item_id)
        .filter(
            MlItemProductLink.match_status == STATUS_LINKED,
            MlItemProductLink.producto_item_id.isnot(None),
            MlItem.listing_type_id == CLASICA_LISTING_TYPE,
        )
    )
    if mlas is not None:
        query = query.filter(MlItemProductLink.item_id.in_(list(mlas)))
    return sorted({row[0] for row in query.distinct()})


def enqueue_from_events(db: Session, events: Iterable[tuple[str, str, Optional[str]]]) -> int:
    """Queues the products of the Clásica publications whose status or sale price changed (`(event_type, mla,
    price_kind)`) for the recompute (`promo_price_recompute_queue`, drained by `promo_price.recompute`). Products come
    from the store links, like the price itself. Does not commit. Returns how many products."""
    from app.services.promo_price_recompute import enqueue_items

    mlas = sorted(
        {
            mla
            for event_type, mla, price_kind in events
            if mla and (event_type in _STATUS_EVENTS or (event_type == PRICE_CHANGED and price_kind == _SALE))
        }
    )
    if not mlas:
        return 0
    item_ids = clasica_products(db, mlas)
    enqueue_items(db, item_ids)
    return len(item_ids)
