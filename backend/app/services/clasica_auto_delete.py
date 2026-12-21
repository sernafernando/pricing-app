"""Automatic Clásica price deletion (odd/tasks/clasica-auto-delete.md).

The rule (S2): a product with a Clásica price loses it when it has been without stock for N days OR every one of its ML
publications has been paused for N1 days (even with stock). N and N1 are global (admin menu) and can be overridden per
product. The action (S3), also global or per product: only delete the price, or delete it and keep the average markup of
the product's last 10 ML operations, or delete it and keep a safety markup. The kept markup is stored in the deletion
row; nothing reprices the product.

`delete_clasica_prices` is THE deletion: the daily job and the manual `set-rapido` (precio=0, web) both call it, so both
write the same snapshot (`clasica_price_deletions`) that `restore_deletion` puts back.

Both conditions fail closed when their history is incomplete:
- without stock: every day of the window must have its daily stock photo (`producto_stock_diario`, the
  `stock.snapshot` job; a product with stock that day has a row with stock_erp + stock_full > 0). A missing photo means
  the day is unknown, so no product qualifies through that window.
- paused: only non-closed publications count and there must be at least one. A publication is paused since its last
  status event (`ml_item_events`); with no status event its status never changed since the store first saw it
  (`ml_items.first_seen_at`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.clasica_auto_delete import (
    ACTION_AVERAGE_MARKUP,
    ACTION_DELETE,
    ACTION_SAFETY_MARKUP,
    KEPT_MARKUP_AVERAGE,
    KEPT_MARKUP_SAFETY,
    REASON_NO_STOCK,
    REASON_PAUSED,
    SOURCE_AUTO,
    ClasicaAutoDeleteOverride,
    ClasicaAutoDeleteSettings,
    ClasicaPriceDeletion,
)
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_publication_link import MlPublicationLink
from app.models.ml_publications import MlItem, MlItemEvent
from app.models.ml_venta_metrica import MLVentaMetrica
from app.models.producto import HistorialPrecio, ProductoPricing
from app.models.stock_diario import StockDiario
from app.services.ml_publications.events import STATUS_EVENT_BY_VALUE, STATUS_EVENT_OTHER
from app.services.tn_vinculaciones.encolar import MOTIVO_WEB_TRANSFERENCIA, encolar_tn
from app.services.web_transferencia import MOTIVO_CLASICA, recalcular_tras_cambio_de_precio

logger = logging.getLogger(__name__)

# Defaults of the global rule when its row is missing (the migration seeds the same values).
DEFAULT_STOCK_DAYS = 30
DEFAULT_PAUSED_DAYS = 30
DEFAULT_ACTION = ACTION_DELETE
DEFAULT_SAFETY_MARKUP = Decimal("20")

LAST_OPERATIONS = 10
MOTIVO_AUTO = "Borrado automático Clásica"
MOTIVO_RESTORE = "Restaurar precio Clásica borrado"
_CHUNK = 500
_STATUS_EVENTS = tuple(STATUS_EVENT_BY_VALUE.values()) + (STATUS_EVENT_OTHER,)
_PRICE_COLUMNS = (
    "precio_lista_ml",
    "precio_3_cuotas",
    "precio_6_cuotas",
    "precio_9_cuotas",
    "precio_12_cuotas",
    "precio_web_transferencia",
)


class RestoreConflict(Exception):
    """The deletion cannot be restored (message for the user)."""


@dataclass(frozen=True)
class EffectiveRule:
    stock_days: int
    paused_days: int
    action: str
    safety_markup: Decimal


def _chunks(values: Sequence[int], size: int = _CHUNK) -> Iterable[Sequence[int]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def get_settings(db: Session) -> ClasicaAutoDeleteSettings:
    """The global rule (row id=1), created with the defaults when missing."""
    settings = db.get(ClasicaAutoDeleteSettings, 1)
    if settings is None:
        settings = ClasicaAutoDeleteSettings(
            id=1,
            stock_days=DEFAULT_STOCK_DAYS,
            paused_days=DEFAULT_PAUSED_DAYS,
            action=DEFAULT_ACTION,
            safety_markup=DEFAULT_SAFETY_MARKUP,
        )
        db.add(settings)
        db.flush()
    return settings


def resolve_rule(settings: ClasicaAutoDeleteSettings, override: Optional[ClasicaAutoDeleteOverride]) -> EffectiveRule:
    """Each per-product value wins over the global one; NULL means "use the global value"."""

    def pick(name: str):
        value = getattr(override, name, None) if override is not None else None
        return getattr(settings, name) if value is None else value

    return EffectiveRule(
        stock_days=int(pick("stock_days")),
        paused_days=int(pick("paused_days")),
        action=str(pick("action")),
        safety_markup=Decimal(str(pick("safety_markup"))),
    )


def effective_rules(db: Session, item_ids: Sequence[int]) -> dict[int, EffectiveRule]:
    settings = get_settings(db)
    overrides: dict[int, ClasicaAutoDeleteOverride] = {}
    for chunk in _chunks(list(item_ids)):
        for row in db.query(ClasicaAutoDeleteOverride).filter(ClasicaAutoDeleteOverride.item_id.in_(chunk)):
            overrides[row.item_id] = row
    return {item_id: resolve_rule(settings, overrides.get(item_id)) for item_id in item_ids}


def average_markups_last_operations(db: Session, item_ids: Sequence[int]) -> dict[int, tuple[Optional[Decimal], int]]:
    """For each product, the simple average of `markup_porcentaje` over its last 10 non-cancelled ML operations, and
    how many it used; one query per chunk of products. A product without operations -> (None, 0)."""
    result: dict[int, tuple[Optional[Decimal], int]] = {item_id: (None, 0) for item_id in item_ids}
    for chunk in _chunks(list(item_ids)):
        ranked = (
            select(
                MLVentaMetrica.item_id.label("item_id"),
                MLVentaMetrica.markup_porcentaje.label("markup"),
                func.row_number()
                .over(
                    partition_by=MLVentaMetrica.item_id,
                    order_by=(MLVentaMetrica.fecha_venta.desc(), MLVentaMetrica.id.desc()),
                )
                .label("rn"),
            )
            .where(
                MLVentaMetrica.item_id.in_(chunk),
                MLVentaMetrica.is_cancelled.is_(False),
                MLVentaMetrica.markup_porcentaje.isnot(None),
            )
            .subquery()
        )
        rows = db.execute(
            select(ranked.c.item_id, func.sum(ranked.c.markup), func.count())
            .where(ranked.c.rn <= LAST_OPERATIONS)
            .group_by(ranked.c.item_id)
        )
        for item_id, total, count in rows:
            average = (Decimal(str(total)) / count).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            result[item_id] = (average, int(count))
    return result


def items_without_stock(db: Session, rules: dict[int, EffectiveRule], today: date) -> set[int]:
    """Products whose last N days (today included) all have a stock photo and none of them shows stock."""
    by_days: dict[int, list[int]] = {}
    for item_id, rule in rules.items():
        by_days.setdefault(rule.stock_days, []).append(item_id)

    result: set[int] = set()
    for days, item_ids in by_days.items():
        start = today - timedelta(days=days - 1)
        photographed = (
            db.query(func.count(func.distinct(StockDiario.fecha)))
            .filter(StockDiario.fecha >= start, StockDiario.fecha <= today)
            .scalar()
        )
        if photographed < days:
            continue  # a day without its photo is unknown: fail closed
        with_stock: set[int] = set()
        for chunk in _chunks(item_ids):
            rows = (
                db.query(StockDiario.item_id)
                .filter(
                    StockDiario.item_id.in_(chunk),
                    StockDiario.fecha >= start,
                    StockDiario.fecha <= today,
                    (func.coalesce(StockDiario.stock_erp, 0) + func.coalesce(StockDiario.stock_full, 0)) > 0,
                )
                .distinct()
            )
            with_stock.update(r[0] for r in rows)
        result.update(i for i in item_ids if i not in with_stock)
    return result


def items_all_paused(db: Session, rules: dict[int, EffectiveRule], now: datetime) -> set[int]:
    """Products with at least one non-closed ML publication, all of them paused for at least N1 days.

    A product's publications are those of the publication links AND of the ERP's published-items copy: a publication
    missing from one source must not hide an active one."""
    publications: dict[int, dict[str, tuple[Optional[str], Optional[datetime]]]] = {}
    for chunk in _chunks(list(rules)):
        linked = (
            db.query(MlPublicationLink.item_id, MlItem.item_id, MlItem.status, MlItem.first_seen_at)
            .join(MlItem, MlItem.item_id == MlPublicationLink.mla)
            .filter(MlPublicationLink.item_id.in_(chunk))
        )
        published = (
            db.query(MercadoLibreItemPublicado.item_id, MlItem.item_id, MlItem.status, MlItem.first_seen_at)
            .join(MlItem, MlItem.item_id == MercadoLibreItemPublicado.mlp_publicationID)
            .filter(MercadoLibreItemPublicado.item_id.in_(chunk))
        )
        for item_id, mla, status, first_seen_at in [*linked, *published]:
            if status == "closed":
                continue
            publications.setdefault(item_id, {})[mla] = (status, first_seen_at)

    candidates = {
        item_id: [(mla, status, first_seen) for mla, (status, first_seen) in pubs.items()]
        for item_id, pubs in publications.items()
        if pubs and all(status == "paused" for status, _ in pubs.values())
    }
    mlas = [mla for pubs in candidates.values() for mla, _, _ in pubs]
    last_status_change: dict[str, datetime] = {}
    for start in range(0, len(mlas), _CHUNK):
        chunk = mlas[start : start + _CHUNK]
        rows = (
            db.query(MlItemEvent.item_id, func.max(MlItemEvent.observed_at))
            .filter(MlItemEvent.item_id.in_(chunk), MlItemEvent.event_type.in_(_STATUS_EVENTS))
            .group_by(MlItemEvent.item_id)
        )
        last_status_change.update({mla: observed for mla, observed in rows})

    result: set[int] = set()
    for item_id, pubs in candidates.items():
        limit = now - timedelta(days=rules[item_id].paused_days)
        since_dates = [_aware(last_status_change.get(mla) or first_seen) for mla, _, first_seen in pubs]
        if all(d is not None and d <= limit for d in since_dates):
            result.add(item_id)
    return result


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def delete_clasica_prices(
    db: Session,
    pricing: ProductoPricing,
    *,
    source: str,
    user_id: Optional[int],
    motivo: str,
    action: str = ACTION_DELETE,
    reasons: Sequence[str] = (),
    kept_markup: Optional[Decimal] = None,
    kept_markup_source: Optional[str] = None,
    average_sales_count: Optional[int] = None,
    recompute: bool = True,
) -> ClasicaPriceDeletion:
    """Delete the product's Clásica prices (Clásica, its 4 cuotas and Web Transferencia), keeping a copy to restore
    them. Same effects as the manual deletion always had: the TN push is queued when Web Transferencia had a price,
    and the shared recompute clears the markups of the removed prices (the web price is not repriced). No commit."""
    if getattr(pricing, "id", None) is None:
        db.flush()
    deletion = ClasicaPriceDeletion(
        item_id=pricing.item_id,
        deleted_at=datetime.now(UTC),
        source=source,
        action=action,
        reasons=list(reasons),
        deleted_by=user_id,
        markup_calculado=pricing.markup_calculado,
        kept_markup=kept_markup,
        kept_markup_source=kept_markup_source,
        average_sales_count=average_sales_count,
        **{column: getattr(pricing, column) for column in _PRICE_COLUMNS},
    )
    db.add(deletion)
    db.add(
        HistorialPrecio(
            producto_pricing_id=pricing.id,
            precio_anterior=pricing.precio_lista_ml,
            precio_nuevo=None,
            usuario_id=user_id,
            motivo=motivo,
        )
    )
    if pricing.precio_web_transferencia is not None:
        # The TN price reads it: the TN push outbox, in this same transaction (tn-vinculaciones).
        encolar_tn(db, [pricing.item_id], MOTIVO_WEB_TRANSFERENCIA)
    for column in _PRICE_COLUMNS:
        setattr(pricing, column, None)
    if user_id is not None:
        pricing.usuario_id = user_id
    pricing.fecha_modificacion = datetime.now(UTC)
    if recompute:  # the daily job recomputes once per chunk instead
        recalcular_tras_cambio_de_precio(db, [pricing.item_id], MOTIVO_CLASICA, usuario_id=user_id, web=False)
    db.flush()
    return deletion


def _kept_markup(
    rule: EffectiveRule, average: tuple[Optional[Decimal], int]
) -> tuple[Optional[Decimal], Optional[str], Optional[int]]:
    if rule.action == ACTION_AVERAGE_MARKUP:
        return average[0], KEPT_MARKUP_AVERAGE, average[1]
    if rule.action == ACTION_SAFETY_MARKUP:
        return rule.safety_markup, KEPT_MARKUP_SAFETY, None
    return None, None, None


def _last_restores(db: Session, item_ids: Sequence[int]) -> dict[int, datetime]:
    """When each product's Clásica price was last restored (only products restored at least once)."""
    result: dict[int, datetime] = {}
    for chunk in _chunks(list(item_ids)):
        rows = (
            db.query(ClasicaPriceDeletion.item_id, func.max(ClasicaPriceDeletion.restored_at))
            .filter(ClasicaPriceDeletion.item_id.in_(chunk), ClasicaPriceDeletion.restored_at.isnot(None))
            .group_by(ClasicaPriceDeletion.item_id)
        )
        result.update({item_id: _aware(restored) for item_id, restored in rows})
    return result


def _counts_after_restore(
    item_id: int, rule: EffectiveRule, restored: Optional[datetime], today: date, now: datetime
) -> tuple[bool, bool]:
    """A restore starts both counts again: each condition must have held entirely after it, or the price someone
    restored by hand would be deleted again the next morning. Returns (no-stock window clear, paused window clear)."""
    if restored is None:
        return True, True
    window_start = today - timedelta(days=rule.stock_days - 1)
    return restored.date() < window_start, restored <= now - timedelta(days=rule.paused_days)


def run_auto_delete(db: Session, today: date, now: datetime, deadline: Optional[datetime] = None) -> dict:
    """The daily pass: every product with a Clásica price that meets the rule loses it. Commits per chunk of 200 and
    stops between chunks once `deadline` passed (the rest waits for the next run)."""
    item_ids = [
        r[0]
        for r in db.query(ProductoPricing.item_id)
        .filter(ProductoPricing.precio_lista_ml.isnot(None), ProductoPricing.item_id.isnot(None))
        .order_by(ProductoPricing.item_id)
    ]
    rules = effective_rules(db, item_ids)
    no_stock = items_without_stock(db, rules, today)
    paused = items_all_paused(db, rules, now)
    restores = _last_restores(db, sorted(no_stock | paused))
    for item_id, restored in restores.items():
        stock_clear, paused_clear = _counts_after_restore(item_id, rules[item_id], restored, today, now)
        if not stock_clear:
            no_stock.discard(item_id)
        if not paused_clear:
            paused.discard(item_id)
    to_delete = sorted(no_stock | paused)

    deleted = 0
    stopped_at_deadline = False
    for chunk in _chunks(to_delete, 200):
        if deadline is not None and datetime.now(UTC) >= deadline:
            stopped_at_deadline = True
            break
        done: list[int] = []
        averages = average_markups_last_operations(db, [i for i in chunk if rules[i].action == ACTION_AVERAGE_MARKUP])
        for pricing in (
            db.query(ProductoPricing).filter(ProductoPricing.item_id.in_(chunk)).order_by(ProductoPricing.item_id)
        ):
            if pricing.precio_lista_ml is None:
                continue
            rule = rules[pricing.item_id]
            kept, kept_source, count = _kept_markup(rule, averages.get(pricing.item_id, (None, 0)))
            reasons = [
                r
                for r, hit in (
                    (REASON_NO_STOCK, pricing.item_id in no_stock),
                    (REASON_PAUSED, pricing.item_id in paused),
                )
                if hit
            ]
            delete_clasica_prices(
                db,
                pricing,
                source=SOURCE_AUTO,
                user_id=None,
                motivo=MOTIVO_AUTO,
                action=rule.action,
                reasons=reasons,
                kept_markup=kept,
                kept_markup_source=kept_source,
                average_sales_count=count,
                recompute=False,
            )
            done.append(pricing.item_id)
        if done:
            # One shared recompute for the chunk: the removed prices' markups go with them, the web price is not
            # repriced (same as the manual deletion).
            recalcular_tras_cambio_de_precio(db, done, MOTIVO_CLASICA, usuario_id=None, web=False)
        db.commit()
        deleted += len(done)
    return {
        "candidates": len(item_ids),
        "no_stock": len(no_stock),
        "paused": len(paused),
        "deleted": deleted,
        "stopped_at_deadline": stopped_at_deadline,
    }


def latest_deletion(db: Session, item_id: int) -> Optional[ClasicaPriceDeletion]:
    return (
        db.query(ClasicaPriceDeletion)
        .filter(ClasicaPriceDeletion.item_id == item_id)
        .order_by(ClasicaPriceDeletion.deleted_at.desc(), ClasicaPriceDeletion.id.desc())
        .first()
    )


def blocker_for(
    deletion: ClasicaPriceDeletion, latest_id: Optional[int], pricing: Optional[ProductoPricing]
) -> Optional[str]:
    """Why the deletion cannot be restored, or None when it can, from the product's latest deletion id and pricing."""
    if deletion.restored_at is not None:
        return "Este borrado ya fue restaurado."
    if latest_id is not None and latest_id != deletion.id:
        return "Hay un borrado más reciente de este producto: restaurá ese."
    if pricing is None:
        return "El producto no tiene registro de precios."
    if any(getattr(pricing, column) is not None for column in _PRICE_COLUMNS):
        return "El producto ya tiene precios nuevos (Clásica, cuotas o Web Transferencia); no se pisan."
    return None


def restore_blocker(db: Session, deletion: ClasicaPriceDeletion) -> Optional[str]:
    """`blocker_for` with the product's latest deletion and pricing read from the database."""
    latest = latest_deletion(db, deletion.item_id)
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == deletion.item_id).first()
    return blocker_for(deletion, latest.id if latest else None, pricing)


def latest_deletion_ids(db: Session, item_ids: Sequence[int]) -> dict[int, int]:
    """Each product's latest deletion id (newest `deleted_at`, then id), one query per chunk."""
    result: dict[int, int] = {}
    for chunk in _chunks(sorted(set(item_ids))):
        rows = (
            db.query(ClasicaPriceDeletion.item_id, ClasicaPriceDeletion.id)
            .filter(ClasicaPriceDeletion.item_id.in_(chunk))
            .order_by(ClasicaPriceDeletion.deleted_at.desc(), ClasicaPriceDeletion.id.desc())
        )
        for item_id, deletion_id in rows:
            result.setdefault(item_id, deletion_id)
    return result


def restore_deletion(db: Session, deletion: ClasicaPriceDeletion, user_id: int) -> ClasicaPriceDeletion:
    """Put the deleted prices back as they were, recompute the markups and re-queue TN. No commit."""
    blocker = restore_blocker(db, deletion)
    if blocker is not None:
        raise RestoreConflict(blocker)
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == deletion.item_id).one()
    for column in _PRICE_COLUMNS:
        setattr(pricing, column, getattr(deletion, column))
    pricing.usuario_id = user_id
    pricing.fecha_modificacion = datetime.now(UTC)
    db.add(
        HistorialPrecio(
            producto_pricing_id=pricing.id,
            precio_anterior=None,
            precio_nuevo=deletion.precio_lista_ml,
            usuario_id=user_id,
            motivo=MOTIVO_RESTORE,
        )
    )
    if deletion.precio_web_transferencia is not None:
        encolar_tn(db, [pricing.item_id], MOTIVO_WEB_TRANSFERENCIA)
    deletion.restored_at = datetime.now(UTC)
    deletion.restored_by = user_id
    recalcular_tras_cambio_de_precio(db, [pricing.item_id], MOTIVO_CLASICA, usuario_id=user_id, web=False)
    db.flush()
    return deletion
