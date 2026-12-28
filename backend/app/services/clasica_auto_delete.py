"""Automatic Clásica price deletion (odd/tasks/clasica-auto-delete.md).

The rule (S2): a product with a Clásica price loses it when it has been without stock for N days OR every one of its ML
publications has been paused for N1 days (even with stock) OR the price has not varied in N2 days (owner 22/12, "que
se borre el precio si este no varía en n días"; odd/tasks/clasica-precio-mas-bajo.md S3, N2 = 0 turns it off). N and N1 are global (admin menu) and can be overridden per
product. The action (S3), also global or per product: only delete the price, or delete it and set it again at the
average markup of the product's last 10 ML operations, or at a safety markup. A price set that way records its origin
(`productos_pricing.clasica_origin_deletion_id`), shown as a badge while the price is unchanged (S7).

`delete_clasica_prices` is THE deletion: the daily job and the manual `set-rapido` (precio=0, web) both call it, so both
write the same snapshot (`clasica_price_deletions`) that `restore_deletion` puts back.

The conditions fail closed when their history is incomplete:
- without stock: every day of the window must have its daily stock photo (`producto_stock_diario`, the
  `stock.snapshot` job; a product with stock that day has a row with stock_erp + stock_full > 0). A missing photo means
  the day is unknown, so no product qualifies through that window.
- unchanged: the last variation is the product's latest `historial_precios` row whose new price differs from the
  previous one; without such a row it counts from when the price was loaded (`productos_pricing.fecha_modificacion`).
  A later move of the price the buyer pays in the publication our Clásica comes from counts too, promos included.
- paused: only non-closed publications count and there must be at least one. A publication is paused since its last
  status event (`ml_item_events`); with no status event its status never changed since the store first saw it
  (`ml_items.first_seen_at`). A Clásica a person saved after the last of them was paused is kept while they stay
  paused (owner 23/12: products are also sold outside ML); a reactivation and a new pause start the count over. The
  other two conditions still apply to it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby, zip_longest
from typing import Iterable, Optional, Sequence

from sqlalchemy import DateTime, cast, func, select
from sqlalchemy.orm import Session

from app.services.clasica_publicacion_mas_baja import last_sale_price_moves, lowest_active_publications
from app.services.envio_real_service import resolver_costos_envio_batch
from app.services.ml_daily_metrics.board import BUSINESS_TZ
from app.models.clasica_auto_delete import (
    ACTION_AVERAGE_MARKUP,
    ACTION_DELETE,
    ACTION_SAFETY_MARKUP,
    KEPT_MARKUP_AVERAGE,
    KEPT_MARKUP_SAFETY,
    REASON_NO_STOCK,
    REASON_PAUSED,
    REASON_UNCHANGED,
    SOURCE_AUTO,
    ClasicaAutoDeleteOverride,
    ClasicaAutoDeleteSettings,
    ClasicaPriceDeletion,
    DEFAULT_UNCHANGED_DAYS,
)
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_publication_link import MlPublicationLink
from app.models.ml_publications import MlItem, MlItemEvent
from app.models.ml_venta_metrica import MLVentaMetrica
from app.models.producto import HistorialPrecio, ProductoERP, ProductoPricing
from app.models.producto_precio_origen import ProductoPrecioOrigen, upsert_origen_manual
from app.models.stock_diario import StockDiario
from app.services.clasica_reprice import prices_at_markup
from app.services.ml_publications.events import STATUS_EVENT_BY_VALUE, STATUS_EVENT_OTHER
from app.services.pricing_calculator import ContextoPricing, costos_ars_actuales, obtener_tipo_cambio_actual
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
# `set-rapido` writes this historial row for a Clásica AND for a PVP edit (with the PVP price).
MOTIVO_QUICK_EDIT = "Edición rápida"
MOTIVO_RESTORE = "Restaurar precio Clásica borrado"
# ML's listing type of the Clásica publications (`ml_ventas_metricas.tipo_lista`), as pricelist_resolver reads it.
CLASICA_LISTING_TYPE = "gold_special"
MOTIVO_BY_SOURCE = {
    KEPT_MARKUP_AVERAGE: "Precio Clásica por markup promedio (borrado automático)",
    KEPT_MARKUP_SAFETY: "Precio Clásica por markup de seguridad (borrado automático)",
}
_PRICE_TOLERANCE = 0.005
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
    unchanged_days: int = DEFAULT_UNCHANGED_DAYS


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
            unchanged_days=DEFAULT_UNCHANGED_DAYS,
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
        unchanged_days=int(pick("unchanged_days")),
    )


def effective_rules(db: Session, item_ids: Sequence[int]) -> dict[int, EffectiveRule]:
    settings = get_settings(db)
    overrides: dict[int, ClasicaAutoDeleteOverride] = {}
    for chunk in _chunks(list(item_ids)):
        for row in db.query(ClasicaAutoDeleteOverride).filter(ClasicaAutoDeleteOverride.item_id.in_(chunk)):
            overrides[row.item_id] = row
    return {item_id: resolve_rule(settings, overrides.get(item_id)) for item_id in item_ids}


def average_markups_last_operations(db: Session, item_ids: Sequence[int]) -> dict[int, tuple[Optional[Decimal], int]]:
    """For each product, the simple average of `markup_porcentaje` over its last 10 non-cancelled ML Clásica operations
    (`tipo_lista` gold_special; owner 21/12: "debería ser sobre el de clásica"), and how many it used; one query per
    chunk of products. A product without Clásica operations -> (None, 0)."""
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
                MLVentaMetrica.tipo_lista == CLASICA_LISTING_TYPE,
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


def all_paused_since(db: Session, rules: dict[int, EffectiveRule], now: datetime) -> dict[int, datetime]:
    """Products with at least one non-closed ML publication, all of them paused for at least N1 days, and since when
    they all are: the moment the last one was paused.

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

    result: dict[int, datetime] = {}
    for item_id, pubs in candidates.items():
        limit = now - timedelta(days=rules[item_id].paused_days)
        since_dates = [_aware(last_status_change.get(mla) or first_seen) for mla, _, first_seen in pubs]
        if all(d is not None and d <= limit for d in since_dates):
            result[item_id] = max(since_dates)
    return result


def items_all_paused(db: Session, rules: dict[int, EffectiveRule], now: datetime) -> set[int]:
    """The products of `all_paused_since`, whatever their price: what keeps Restaurar disabled."""
    return set(all_paused_since(db, rules, now))


def _same_price(a, b) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) < _PRICE_TOLERANCE


def _saved_in_historial(db: Session, item_ids: Sequence[int]) -> dict[int, datetime]:
    """The last historial row where a person set each product's Clásica, whatever was written automatically after it.
    A quick edit may be of PVP: it counts only when the next row, or the current price, shows its price became the
    Clásica. A deletion cancels the saves before it."""
    rows = (
        db.query(
            ProductoPricing.item_id,
            ProductoPricing.precio_lista_ml,
            HistorialPrecio.precio_anterior,
            HistorialPrecio.precio_nuevo,
            HistorialPrecio.usuario_id,
            HistorialPrecio.motivo,
            HistorialPrecio.timestamp,
        )
        .join(HistorialPrecio, HistorialPrecio.producto_pricing_id == ProductoPricing.id)
        .filter(ProductoPricing.item_id.in_(item_ids))
        .order_by(ProductoPricing.item_id, HistorialPrecio.timestamp, HistorialPrecio.id)
    )
    result: dict[int, datetime] = {}
    for item_id, group in groupby(rows, key=lambda row: row.item_id):
        history = list(group)
        for row, following in zip_longest(history, history[1:]):
            if row.precio_nuevo is None:
                result.pop(item_id, None)
                continue
            became = following.precio_anterior if following is not None else row.precio_lista_ml
            is_clasica = row.motivo != MOTIVO_QUICK_EDIT or _same_price(row.precio_nuevo, became)
            if row.usuario_id is not None and row.timestamp is not None and is_clasica:
                result[item_id] = _aware(row.timestamp)
    return result


def clasica_saved_at(db: Session, item_ids: Sequence[int]) -> dict[int, datetime]:
    """When a person last saved each product's Clásica (screen, bulk markup, MCP, Restaurar): the newest of the
    column's origin record, which an automatic write replaces, and the price historial, which keeps every save.
    Absent: nobody is known to have saved it."""
    fecha = ProductoPrecioOrigen.fecha
    if db.get_bind().dialect.name == "postgresql":
        # The column has no time zone, so it was stored in the session's one: the cast back gives the exact moment.
        fecha = cast(fecha, DateTime(timezone=True))
    result: dict[int, datetime] = {}
    for chunk in _chunks(sorted(item_ids)):
        rows = db.query(ProductoPrecioOrigen.item_id, fecha).filter(
            ProductoPrecioOrigen.item_id.in_(chunk),
            ProductoPrecioOrigen.column_key == "precio_lista_ml",
            ProductoPrecioOrigen.origen == "manual",
        )
        result.update({item_id: _aware(saved) for item_id, saved in rows})
        for item_id, saved in _saved_in_historial(db, chunk).items():
            result[item_id] = max(saved, result.get(item_id, saved))
    return result


def items_paused_unrenewed(db: Session, since: dict[int, datetime]) -> set[int]:
    """The paused rule, over the products of `all_paused_since`: those whose Clásica no person saved since the last
    publication was paused (owner 23/12, "si el precio se puso después de pausado debería persistir")."""
    saved = clasica_saved_at(db, list(since))
    return {item_id for item_id, paused_at in since.items() if item_id not in saved or saved[item_id] <= paused_at}


def items_unchanged(db: Session, rules: dict[int, EffectiveRule], now: datetime) -> set[int]:
    """Products whose Clásica price did not vary in their last N2 days (N2 = 0: never). The last variation is the
    latest historial row with a different price. Without one (no historial, or only rows with the same price) it
    counts from when the price was loaded (owner 22/12, "que cuenten desde que se cargó el precio"): the pricing
    row's last write, `fecha_modificacion`, which is never earlier than the load; with no date at all it is kept.

    A move of the price the buyer pays in the publication our Clásica comes from (the lowest active one) is a variation
    too, by a promo or by hand, whatever our historial says (owner 28/12): until #2823 a promo changed our price
    without a historial row. Being in a promo whose price does not move renews nothing."""
    wanted = {item_id: rule.unchanged_days for item_id, rule in rules.items() if rule.unchanged_days > 0}
    result: set[int] = set()
    for chunk in _chunks(sorted(wanted)):
        varied = dict(
            db.query(ProductoPricing.item_id, func.max(HistorialPrecio.timestamp))
            .join(HistorialPrecio, HistorialPrecio.producto_pricing_id == ProductoPricing.id)
            .filter(
                ProductoPricing.item_id.in_(chunk),
                # IS DISTINCT FROM: a price set or removed (NULL on one side) is a variation too.
                HistorialPrecio.precio_nuevo.is_distinct_from(HistorialPrecio.precio_anterior),
            )
            .group_by(ProductoPricing.item_id)
            .all()
        )
        loaded = dict(
            db.query(ProductoPricing.item_id, ProductoPricing.fecha_modificacion).filter(
                ProductoPricing.item_id.in_(chunk)
            )
        )
        old: list[int] = []
        for item_id in chunk:
            last = _aware(varied.get(item_id) or loaded.get(item_id))
            if last is not None and last <= now - timedelta(days=wanted[item_id]):
                old.append(item_id)
        winners = lowest_active_publications(db, old)
        moves = last_sale_price_moves(db, [winner.mla for winner in winners.values()])
        for item_id in old:
            moved = moves.get(winners[item_id].mla) if item_id in winners else None
            if moved is None or moved <= now - timedelta(days=wanted[item_id]):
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
    pricing.clasica_origin_deletion_id = None
    if user_id is not None:
        pricing.usuario_id = user_id
    pricing.fecha_modificacion = datetime.now(UTC)
    # The deletion is the column's latest manual decision: the lowest-publication rule
    # (`clasica_publicacion_mas_baja`) only sets the price again once the winning publication changes after it.
    upsert_origen_manual(db, pricing.item_id, ["precio_lista_ml"], fecha=pricing.fecha_modificacion)
    if recompute:  # the daily job recomputes once per chunk instead
        recalcular_tras_cambio_de_precio(db, [pricing.item_id], MOTIVO_CLASICA, usuario_id=user_id, web=False)
    db.flush()
    return deletion


def _kept_markup(
    rule: EffectiveRule, average: tuple[Optional[Decimal], int]
) -> tuple[Optional[Decimal], Optional[str], Optional[int]]:
    if rule.action == ACTION_AVERAGE_MARKUP:
        if average[0] is None:
            # No Clásica operation to average: the safety markup instead (owner 21/12), recorded as such.
            return rule.safety_markup, KEPT_MARKUP_SAFETY, 0
        return average[0], KEPT_MARKUP_AVERAGE, average[1]
    if rule.action == ACTION_SAFETY_MARKUP:
        return rule.safety_markup, KEPT_MARKUP_SAFETY, None
    return None, None, None


def origin_is_active(pricing: ProductoPricing, deletion: Optional[ClasicaPriceDeletion]) -> bool:
    """The current Clásica price is still the one the rule set from the kept markup (no write changed it since)."""
    return (
        deletion is not None
        and pricing.clasica_origin_deletion_id == deletion.id
        and deletion.new_price is not None
        and pricing.precio_lista_ml is not None
        and abs(float(pricing.precio_lista_ml) - float(deletion.new_price)) < _PRICE_TOLERANCE
    )


def clasica_origins(db: Session, pricings: Iterable[Optional[ProductoPricing]]) -> dict[int, dict]:
    """For the products whose Clásica price was set by the rule from a kept markup, and is still that price: the badge
    data (kind average|safety, markup, price, since, reasons). One query per chunk; normal prices are absent."""
    by_deletion = {p.clasica_origin_deletion_id: p for p in pricings if p is not None and p.clasica_origin_deletion_id}
    result: dict[int, dict] = {}
    for chunk in _chunks(sorted(by_deletion)):
        for deletion in db.query(ClasicaPriceDeletion).filter(ClasicaPriceDeletion.id.in_(chunk)):
            pricing = by_deletion[deletion.id]
            if not origin_is_active(pricing, deletion):
                continue
            result[pricing.item_id] = {
                "kind": deletion.kept_markup_source,
                "markup": float(deletion.kept_markup) if deletion.kept_markup is not None else None,
                "price": float(deletion.new_price),
                "since": deletion.deleted_at,
                "reasons": list(deletion.reasons or []),
                "average_sales_count": deletion.average_sales_count,
                # The action was the average markup but there was no Clásica operation: the safety markup was used.
                "average_fallback": deletion.action == ACTION_AVERAGE_MARKUP
                and deletion.kept_markup_source == KEPT_MARKUP_SAFETY,
            }
    return result


def _set_price_from_markup(
    db: Session,
    pricing: ProductoPricing,
    deletion: ClasicaPriceDeletion,
    contexto: ContextoPricing,
    costos: dict[int, Optional[float]],
    productos: dict[int, ProductoERP],
    envios: dict[int, float],
) -> bool:
    """Set the Clásica price (and cuotas) at the deletion's kept markup and mark the origin. False when no price could
    be computed (the product stays without a Clásica price)."""
    producto = productos.get(pricing.item_id)
    if producto is None or deletion.kept_markup is None:
        return False
    # The real ML shipping cost read in batch for the chunk; without one, the ERP envio (as resolver_costo_envio).
    costo_envio = envios.get(pricing.item_id, float(producto.envio or 0.0))
    prices = prices_at_markup(
        db, producto, pricing, float(deletion.kept_markup), costos.get(pricing.item_id), costo_envio, contexto
    )
    if prices is None:
        return False
    for column, value in prices.items():
        setattr(pricing, column, value)
    deletion.new_price = prices["precio_lista_ml"]
    pricing.clasica_origin_deletion_id = deletion.id
    db.add(
        HistorialPrecio(
            producto_pricing_id=pricing.id,
            precio_anterior=None,
            precio_nuevo=prices["precio_lista_ml"],
            usuario_id=None,
            motivo=MOTIVO_BY_SOURCE.get(deletion.kept_markup_source, MOTIVO_AUTO),
        )
    )
    return True


def run_auto_delete(db: Session, today: date, now: datetime, deadline: Optional[datetime] = None) -> dict:
    """The daily pass: every product with a Clásica price that meets the rule loses it. Commits per chunk of 200 and
    stops between chunks once `deadline` passed (the rest waits for the next run)."""
    priced = (
        db.query(ProductoPricing)
        .filter(ProductoPricing.precio_lista_ml.isnot(None), ProductoPricing.item_id.isnot(None))
        .order_by(ProductoPricing.item_id)
        .all()
    )
    # A price the rule itself set from a kept markup is not deleted again (it would be re-set the same way every day).
    set_by_rule = set(clasica_origins(db, priced))
    item_ids = [p.item_id for p in priced if p.item_id not in set_by_rule]
    rules = effective_rules(db, item_ids)
    no_stock = items_without_stock(db, rules, today)
    all_paused = all_paused_since(db, rules, now)
    paused = items_paused_unrenewed(db, all_paused)
    unchanged = items_unchanged(db, rules, now)
    to_delete = sorted(no_stock | paused | unchanged)

    deleted = 0
    repriced = 0
    stopped_at_deadline = False
    contexto = ContextoPricing(db) if to_delete else None
    for chunk in _chunks(to_delete, 200):
        if deadline is not None and datetime.now(UTC) >= deadline:
            stopped_at_deadline = True
            break
        done: list[int] = []
        set_again: list[int] = []
        averages = average_markups_last_operations(db, [i for i in chunk if rules[i].action == ACTION_AVERAGE_MARKUP])
        needs_price = [i for i in chunk if rules[i].action != ACTION_DELETE]
        costos = costos_ars_actuales(db, needs_price, obtener_tipo_cambio_actual(db, "USD")) if needs_price else {}
        # One read per chunk of the products and their real shipping costs (no per-product query in the loop).
        productos = (
            {p.item_id: p for p in db.query(ProductoERP).filter(ProductoERP.item_id.in_(needs_price))}
            if needs_price
            else {}
        )
        envios = resolver_costos_envio_batch(db, needs_price) if needs_price else {}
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
                    (REASON_UNCHANGED, pricing.item_id in unchanged),
                )
                if hit
            ]
            deletion = delete_clasica_prices(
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
            if kept is not None and _set_price_from_markup(db, pricing, deletion, contexto, costos, productos, envios):
                set_again.append(pricing.item_id)
            else:
                done.append(pricing.item_id)
        if done:
            # One shared recompute for the chunk: the removed prices' markups go with them, the web price is not
            # repriced (same as the manual deletion).
            recalcular_tras_cambio_de_precio(db, done, MOTIVO_CLASICA, usuario_id=None, web=False)
        if set_again:
            # A Clásica price set from the kept markup: its markups and the Web Transferencia that follows it are
            # recomputed like any new Clásica price (set-rapido).
            recalcular_tras_cambio_de_precio(db, set_again, MOTIVO_CLASICA, usuario_id=None, web=True)
        db.commit()
        deleted += len(done) + len(set_again)
        repriced += len(set_again)
    return {
        "candidates": len(item_ids),
        "no_stock": len(no_stock),
        "paused": len(paused),
        "kept_saved_after_pause": len(set(all_paused).difference(to_delete)),
        "unchanged": len(unchanged),
        "deleted": deleted,
        "repriced": repriced,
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
    deletion: ClasicaPriceDeletion,
    latest_id: Optional[int],
    pricing: Optional[ProductoPricing],
    trigger: Optional[str] = None,
) -> Optional[str]:
    """Why the deletion cannot be restored, or None when it can, from the product's latest deletion id, pricing and
    the rule condition it meets today (`restore_triggers`)."""
    if deletion.restored_at is not None:
        return "Este borrado ya fue restaurado."
    if trigger is not None:
        return trigger
    if latest_id is not None and latest_id != deletion.id:
        return "Hay un borrado más reciente de este producto: restaurá ese."
    if pricing is None:
        return "El producto no tiene registro de precios."
    own_price = (
        pricing.clasica_origin_deletion_id == deletion.id
        and deletion.new_price is not None
        and (
            pricing.precio_lista_ml is not None
            and abs(float(pricing.precio_lista_ml) - float(deletion.new_price)) < _PRICE_TOLERANCE
        )
    )
    if not own_price and any(getattr(pricing, column) is not None for column in _PRICE_COLUMNS):
        return "El producto ya tiene precios nuevos (Clásica, cuotas o Web Transferencia); no se pisan."
    return None


def restore_triggers(db: Session, item_ids: Sequence[int], now: datetime) -> dict[int, str]:
    """Restaurar only makes sense once the product is OK again (owner, 21/12): it has stock now AND its publications
    are not all paused for N1 days. For each product that still meets a condition, the reason Restaurar is disabled.
    Stock now = ERP stock or ML Full stock in today's photo (business day of `now`)."""
    ids = sorted(set(item_ids))
    if not ids:
        return {}
    rules = effective_rules(db, ids)
    # Only today's Full photo counts: an older one (a failed snapshot) is not "stock now".
    today_photo = now.astimezone(BUSINESS_TZ).date()
    with_stock: set[int] = set()
    for chunk in _chunks(ids):
        with_stock.update(
            r[0] for r in db.query(ProductoERP.item_id).filter(ProductoERP.item_id.in_(chunk), ProductoERP.stock > 0)
        )
        with_stock.update(
            r[0]
            for r in db.query(StockDiario.item_id).filter(
                StockDiario.item_id.in_(chunk), StockDiario.fecha == today_photo, StockDiario.stock_full > 0
            )
        )
    paused = items_all_paused(db, rules, now)
    reasons: dict[int, str] = {}
    for item_id in ids:
        if item_id not in with_stock:
            reasons[item_id] = "Sin stock: se puede restaurar cuando el producto vuelva a tener stock."
        elif item_id in paused:
            reasons[item_id] = (
                f"Todas sus publicaciones llevan {rules[item_id].paused_days} días o más pausadas: se puede "
                "restaurar cuando alguna vuelva a estar activa."
            )
    return reasons


def restore_blocker(db: Session, deletion: ClasicaPriceDeletion, now: Optional[datetime] = None) -> Optional[str]:
    """`blocker_for` with the product's latest deletion, pricing and today's conditions read from the database."""
    latest = latest_deletion(db, deletion.item_id)
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == deletion.item_id).first()
    trigger = restore_triggers(db, [deletion.item_id], now or datetime.now(UTC)).get(deletion.item_id)
    return blocker_for(deletion, latest.id if latest else None, pricing, trigger)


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


def restore_deletion(
    db: Session, deletion: ClasicaPriceDeletion, user_id: int, now: Optional[datetime] = None
) -> ClasicaPriceDeletion:
    """Put the deleted prices back as they were, recompute the markups and re-queue TN. No commit."""
    # Lock the deletion row so two concurrent Restaurar cannot both pass the check (Postgres; no-op on SQLite).
    db.query(ClasicaPriceDeletion).filter(ClasicaPriceDeletion.id == deletion.id).with_for_update().one()
    db.refresh(deletion)
    blocker = restore_blocker(db, deletion, now)
    if blocker is not None:
        raise RestoreConflict(blocker)
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == deletion.item_id).one()
    current_price = pricing.precio_lista_ml  # the price the rule set from the kept markup, or None
    current_web = pricing.precio_web_transferencia  # the rule's recompute may have set one
    for column in _PRICE_COLUMNS:
        setattr(pricing, column, getattr(deletion, column))
    pricing.clasica_origin_deletion_id = None
    pricing.usuario_id = user_id
    pricing.fecha_modificacion = datetime.now(UTC)
    db.add(
        HistorialPrecio(
            producto_pricing_id=pricing.id,
            precio_anterior=current_price,
            precio_nuevo=deletion.precio_lista_ml,
            usuario_id=user_id,
            motivo=MOTIVO_RESTORE,
        )
    )
    if deletion.precio_web_transferencia is not None or current_web is not None:
        encolar_tn(db, [pricing.item_id], MOTIVO_WEB_TRANSFERENCIA)
    # A person saves the price now, like any other edit: the paused rule and the lowest-publication one read this date.
    upsert_origen_manual(db, pricing.item_id, ["precio_lista_ml"], fecha=pricing.fecha_modificacion)
    deletion.restored_at = datetime.now(UTC)
    deletion.restored_by = user_id
    recalcular_tras_cambio_de_precio(db, [pricing.item_id], MOTIVO_CLASICA, usuario_id=user_id, web=False)
    db.flush()
    return deletion
