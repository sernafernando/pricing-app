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

from sqlalchemy import func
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


def average_markup_last_operations(db: Session, item_id: int) -> tuple[Optional[Decimal], int]:
    """Simple average of `markup_porcentaje` over the product's last 10 non-cancelled ML operations, and how many it
    used. No operation -> (None, 0)."""
    rows = (
        db.query(MLVentaMetrica.markup_porcentaje)
        .filter(
            MLVentaMetrica.item_id == item_id,
            MLVentaMetrica.is_cancelled.is_(False),
            MLVentaMetrica.markup_porcentaje.isnot(None),
        )
        .order_by(MLVentaMetrica.fecha_venta.desc(), MLVentaMetrica.id.desc())
        .limit(LAST_OPERATIONS)
        .all()
    )
    if not rows:
        return None, 0
    total = sum((Decimal(str(r[0])) for r in rows), Decimal("0"))
    return (total / len(rows)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), len(rows)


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
    """Products with at least one non-closed ML publication, all of them paused for at least N1 days."""
    publications: dict[int, list[tuple[str, Optional[str], Optional[datetime]]]] = {}
    for chunk in _chunks(list(rules)):
        rows = (
            db.query(MlPublicationLink.item_id, MlItem.item_id, MlItem.status, MlItem.first_seen_at)
            .join(MlItem, MlItem.item_id == MlPublicationLink.mla)
            .filter(MlPublicationLink.item_id.in_(chunk))
        )
        for item_id, mla, status, first_seen_at in rows:
            if status == "closed":
                continue
            publications.setdefault(item_id, []).append((mla, status, first_seen_at))

    candidates = {
        item_id: pubs for item_id, pubs in publications.items() if pubs and all(s == "paused" for _, s, _ in pubs)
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
    recalcular_tras_cambio_de_precio(db, [pricing.item_id], MOTIVO_CLASICA, usuario_id=user_id, web=False)
    db.flush()
    return deletion


def _kept_markup(
    db: Session, item_id: int, rule: EffectiveRule
) -> tuple[Optional[Decimal], Optional[str], Optional[int]]:
    if rule.action == ACTION_AVERAGE_MARKUP:
        average, count = average_markup_last_operations(db, item_id)
        return average, KEPT_MARKUP_AVERAGE, count
    if rule.action == ACTION_SAFETY_MARKUP:
        return rule.safety_markup, KEPT_MARKUP_SAFETY, None
    return None, None, None


def run_auto_delete(db: Session, today: date, now: datetime) -> dict:
    """The daily pass: every product with a Clásica price that meets the rule loses it. Commits per chunk."""
    item_ids = [
        r[0]
        for r in db.query(ProductoPricing.item_id)
        .filter(ProductoPricing.precio_lista_ml.isnot(None), ProductoPricing.item_id.isnot(None))
        .order_by(ProductoPricing.item_id)
    ]
    rules = effective_rules(db, item_ids)
    no_stock = items_without_stock(db, rules, today)
    paused = items_all_paused(db, rules, now)
    to_delete = sorted(no_stock | paused)

    deleted = 0
    for chunk in _chunks(to_delete, 200):
        for pricing in (
            db.query(ProductoPricing).filter(ProductoPricing.item_id.in_(chunk)).order_by(ProductoPricing.item_id)
        ):
            if pricing.precio_lista_ml is None:
                continue
            rule = rules[pricing.item_id]
            kept, kept_source, count = _kept_markup(db, pricing.item_id, rule)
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
            )
            deleted += 1
        db.commit()
    return {
        "candidates": len(item_ids),
        "no_stock": len(no_stock),
        "paused": len(paused),
        "deleted": deleted,
    }


def latest_deletion(db: Session, item_id: int) -> Optional[ClasicaPriceDeletion]:
    return (
        db.query(ClasicaPriceDeletion)
        .filter(ClasicaPriceDeletion.item_id == item_id)
        .order_by(ClasicaPriceDeletion.deleted_at.desc(), ClasicaPriceDeletion.id.desc())
        .first()
    )


def restore_blocker(db: Session, deletion: ClasicaPriceDeletion) -> Optional[str]:
    """Why the deletion cannot be restored, or None when it can."""
    if deletion.restored_at is not None:
        return "Este borrado ya fue restaurado."
    latest = latest_deletion(db, deletion.item_id)
    if latest is not None and latest.id != deletion.id:
        return "Hay un borrado más reciente de este producto: restaurá ese."
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == deletion.item_id).first()
    if pricing is None:
        return "El producto no tiene registro de precios."
    if pricing.precio_lista_ml is not None:
        return "El producto ya tiene un precio Clásica nuevo; no se pisa."
    return None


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
