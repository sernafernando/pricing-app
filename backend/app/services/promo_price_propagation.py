"""
Promo price propagation core (SDD promo-price-propagation, slice 3).

`recompute_item(db, item_id, now=None)` is the single writer-of-record that
keeps `ProductoPricing` price columns in sync with APPLIED ML seller
promotions (`ml_item_promotions`, read cross-DB via
`ml_promotions_service.fetch_item_promotions`). Two triggers share this
same core: the panel enroll/remove hook (this slice, see
`ml_promotions_write_service`) and the periodic sync job (slice 4).

Business rules (design #937; rule 1 CORRECTED 2026-07-16, see below):
  1. Per target column, write the MIN price across the APPLIED (`started`)
     promos of the MLAs mapping to that column. `candidate` promos are
     EXCLUDED: they are offered but not applied, so the item is not selling
     at that price. (Originally this rule read "MIN across candidate|started"
     — that was wrong, and since candidate rows carry price=0 or NULL it
     wrote **0** into the price columns. `started` rows always carry a real
     price.)
  2. Clásica (`precio_lista_ml`) is NOT priced from promos any more (owner 22/12): it follows the lowest active Clásica
     publication of the product, from our own links (`clasica_publicacion_mas_baja`). The rules below apply to the
     other promo-mapped columns (cuotas).
  3. Last-write-wins: a column is overwritten by a promo MIN only if its
     current origin (`producto_precio_origen`) is absent, already
     'promo', or a 'manual' edit whose `fecha` is <= the promo
     activation time (`now`). A manual edit AFTER the activation time
     freezes the column (skipped, never reverted). Implemented as a
     plain timestamp comparison (not a special-case) so slice 4's sync
     job reuses this same core unchanged.
  4. Expiry/removal: only APPLIED (`started`) promos are considered here. If
     a column ends up with no applied promo, it is left FROZEN at its
     last value — never reverted.

Fail-closed: any cross-DB read failure (`fetch_item_promotions` ->
`get_mlwebhook_engine`) aborts the ENTIRE item recompute — reads for
every column are gathered BEFORE any write, so a failure partway
through never leaves a partial/wrong price.

Kill-switch: gated on `settings.PROMOS_WRITE_ENABLED` (mirrors
`ml_promotions_write_service`'s gate) — checked before any write, but
AFTER the reads, so the read failure is not masked by the kill-switch.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.producto import ProductoPricing
from app.models.producto_precio_origen import ProductoPrecioOrigen, upsert_origen_promo
from app.models.publicacion_ml import PublicacionML
from app.services.ml_promotions_service import fetch_item_promotions
from app.services import clasica_publicacion_mas_baja as clasica
from app.services.pricing_columns import campo_for_pricelist

logger = logging.getLogger(__name__)


@dataclass
class ColumnOutcome:
    """Outcome of `recompute_item` for a single price column."""

    column_key: str
    # "written" | "skipped_unchanged" | "skipped_disabled" | "skipped_no_active_promo" | "skipped_frozen_manual"
    # | "skipped_no_pricing_row"
    status: str
    price: Optional[float] = None
    promo_id: Optional[str] = None
    mla: Optional[str] = None


@dataclass
class RecomputeResult:
    item_id: int
    columns: List[ColumnOutcome] = field(default_factory=list)

    @property
    def written_columns(self) -> List[str]:
        return [c.column_key for c in self.columns if c.status == "written"]


def _group_mlas_by_column(db: Session, item_id: int) -> Dict[str, List[str]]:
    """Maps this product's MLAs to the `ProductoPricing` column their
    `pricelist_id` resolves to, via the centralized `pricing_columns` map
    (slice 1) — never a re-hardcoded mapping. MLAs with a missing or
    unrecognized `pricelist_id` are skipped."""
    publicaciones = (
        db.query(PublicacionML.mla, PublicacionML.pricelist_id).filter(PublicacionML.item_id == item_id).all()
    )
    by_column: Dict[str, List[str]] = {}
    for mla, pricelist_id in publicaciones:
        if pricelist_id is None:
            continue
        campo = campo_for_pricelist(pricelist_id)
        if campo is None or campo == clasica.COLUMNA:
            continue  # Clásica follows the lowest active publication (see `recompute_item`)
        by_column.setdefault(campo, []).append(mla)
    return by_column


def _min_started_promo_for_column(mlas: List[str]) -> Optional[Dict[str, Any]]:
    """Reads APPLIED (`started`) promos for every mla in `mlas` and returns
    `{price, promo_id, mla}` for the MIN priced one, or None if none of the
    MLAs currently has an applied promo with a usable price.

    ONLY `started` counts. A `candidate` promo is merely OFFERED to the item
    (it is what the panel's "Aplicar" button would enroll) — it is NOT applied
    and the item is NOT selling at that price, so it must never set a price
    column. Candidate rows also carry price=0 or NULL in practice, so the
    earlier "MIN across candidate|started" rule wrote 0 into the price
    columns; `started` rows always carry a real price.

    Raises whatever `fetch_item_promotions` raises (cross-DB outage) —
    the caller is responsible for `recompute_item`'s fail-closed,
    no-partial-write contract.
    """
    best: Optional[Dict[str, Any]] = None
    for mla in mlas:
        promos = fetch_item_promotions(mla, active_only=True)
        for promo in promos:
            if promo.get("status") != "started":
                continue
            price = promo.get("price")
            # Defense in depth: `started` rows always have a real price today,
            # but a 0/negative slipping in would zero out a real sale price.
            # Fail closed — skip it rather than write it.
            if price is None or price <= 0:
                continue
            if best is None or price < best["price"]:
                best = {"price": price, "promo_id": promo.get("promotion_id"), "mla": mla}
    return best


def _existing_origin(db: Session, item_id: int, column_key: str) -> Optional[ProductoPrecioOrigen]:
    return (
        db.query(ProductoPrecioOrigen)
        .filter(
            ProductoPrecioOrigen.item_id == item_id,
            ProductoPrecioOrigen.column_key == column_key,
        )
        .first()
    )


def _may_write(origin: Optional[ProductoPrecioOrigen], activation_time: datetime) -> bool:
    """Last-write-wins guard (design #937, rules #1 + #4).

    Write is allowed when the current origin is absent, already
    'promo', or a 'manual' edit whose `fecha` is <= `activation_time`.
    A 'manual' edit strictly AFTER `activation_time` blocks the write
    (frozen).
    """
    if origin is None:
        return True
    if origin.origen == "promo":
        return True
    if origin.origen == "manual":
        origin_fecha = origin.fecha
        if origin_fecha.tzinfo is None:
            origin_fecha = origin_fecha.replace(tzinfo=UTC)
        return origin_fecha <= activation_time
    return True


ESCRITO = "written"
SIN_CAMBIO = "skipped_unchanged"
SIN_FILA = "skipped_no_pricing_row"


def _write_column(db: Session, item_id: int, campo_precio: str, precio: float) -> str:
    """Set-cuota single-column write pattern: setattr the ONE price column, no cuota cascade.

    Returns "written" only when the stored value actually changed; a price equal to the stored one (to the cent) is
    "skipped_unchanged": no price, date or markup is touched (the caller still records the promo as the column's
    origin). The markups are NOT computed here: `recompute_item` hands every
    written product to the one shared recompute (`recalcular_tras_cambio_de_precio`).

    Never manufactures a half-populated `ProductoPricing` row (review fix-pass, WARNING): if no row exists for the item,
    the write is skipped entirely ("skipped_no_pricing_row").
    """
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()
    if pricing is None:
        logger.warning(
            "promo_price_propagation: skipping write for item_id=%s column=%s — no ProductoPricing row exists",
            item_id,
            campo_precio,
        )
        return SIN_FILA

    actual = getattr(pricing, campo_precio)
    if actual is not None and round(float(actual), 2) == round(float(precio), 2):
        return SIN_CAMBIO

    setattr(pricing, campo_precio, precio)
    pricing.fecha_modificacion = datetime.now(UTC)
    db.flush()
    return ESCRITO


def recompute_item(
    db: Session, item_id: int, *, now: Optional[datetime] = None, promo_columns: bool = True
) -> RecomputeResult:
    """Recomputes the product's Clásica (lowest active publication) and, unless `promo_columns` is False, every
    promo-mapped price column (the queue passes False for a product with no promo activation: only Clásica).

    See module docstring for the full business-rule contract.

    Raises:
        Whatever `fetch_item_promotions` raises (cross-DB read failure)
        — propagated BEFORE any write, so the item is left untouched.
    """
    activation_time = now or datetime.now(UTC)
    result = RecomputeResult(item_id=item_id)

    by_column = _group_mlas_by_column(db, item_id) if promo_columns else {}

    # Gather ALL reads before any write: a failure here must leave the item entirely untouched (fail-closed).
    column_promo: Dict[str, Optional[Dict[str, Any]]] = {
        column_key: _min_started_promo_for_column(mlas) for column_key, mlas in by_column.items()
    }
    clasica_winner = clasica.lowest_active_publications(db, [item_id]).get(item_id)

    if not settings.PROMOS_WRITE_ENABLED:
        for column_key in [clasica.COLUMNA, *by_column]:
            result.columns.append(ColumnOutcome(column_key=column_key, status="skipped_disabled"))
        return result

    # Dated now, not at the promo activation the queue passes: the Clásica follows the publication, not the promo.
    estado_clasica = clasica.apply_winner(db, item_id, clasica_winner, now=datetime.now(UTC))
    result.columns.append(
        ColumnOutcome(
            column_key=clasica.COLUMNA,
            status=estado_clasica,
            price=clasica_winner.price if clasica_winner and estado_clasica == ESCRITO else None,
            promo_id=clasica_winner.promo_id if clasica_winner else None,
            mla=clasica_winner.mla if clasica_winner else None,
        )
    )

    for column_key, best in column_promo.items():
        if best is None:
            # No active promo left for this column -> FROZEN, never revert.
            result.columns.append(ColumnOutcome(column_key=column_key, status="skipped_no_active_promo"))
            continue

        origin = _existing_origin(db, item_id, column_key)
        if not _may_write(origin, activation_time):
            result.columns.append(ColumnOutcome(column_key=column_key, status="skipped_frozen_manual"))
            continue

        estado = _write_column(db, item_id, column_key, best["price"])
        if estado == SIN_CAMBIO:
            # Nothing is written, but the promo still owns the column it prices (as when it wrote it): an old
            # 'manual' origin must not keep a later manual edit from being told apart from the promo.
            upsert_origen_promo(
                db, item_id, column_key, promo_id=best["promo_id"], mla=best["mla"], fecha=activation_time
            )
        if estado != ESCRITO:
            result.columns.append(ColumnOutcome(column_key=column_key, status=estado))
            continue

        upsert_origen_promo(
            db,
            item_id,
            column_key,
            promo_id=best["promo_id"],
            mla=best["mla"],
            fecha=activation_time,
        )
        result.columns.append(
            ColumnOutcome(
                column_key=column_key,
                status="written",
                price=best["price"],
                promo_id=best["promo_id"],
                mla=best["mla"],
            )
        )

    if any(c.status == "written" for c in result.columns):
        # Every stored % and the Web Transferencia price follow the new price in this same transaction, never at the
        # next `sync_completo` or when someone saves the web modal (prod 2026-12-16, item 337).
        from app.services.web_transferencia import MOTIVO_PROMO, recalcular_tras_cambio_de_precio

        recalcular_tras_cambio_de_precio(db, [item_id], MOTIVO_PROMO)

    return result
