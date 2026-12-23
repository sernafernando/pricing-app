"""
Write-safety orchestrator for TN product-publication writes (Slice 2
unpublish + Slice 3a publish infrastructure).

Slice 2 shipped `unpublish_product` only. This module now also has
`publish_product` (Slice 3a — backend publish infrastructure; the category
picker and description-editor UI that supply `category_id`/`description_html`
to it are Slice 3b/3c, not built yet). Both mirror the pattern in
`ml_promotions_write_service.py`:

  1. Fresh read BEFORE write — re-queries `tienda_nube_productos` for the
     product's CURRENT locally-known `published` state right before writing,
     never relying on state the caller may have loaded earlier.
  2. Idempotent no-op — if every local row for the product is already
     `published=False`, the write is skipped entirely (no redundant PUT for
     an already-unpublished product; a double-click is a safe no-op).
  3. Single-shot write, NO retry on an ambiguous outcome (timeout/5xx) — a
     blind retry could double-apply an in-flight write.
  4. Every outcome (submitted, rejected, ambiguous, already_unpublished,
     not_found) is audit-logged via the existing `auditoria` mechanism.

Reconcile-via-read limitation (documented, not hidden): unlike
`ml_promotions_write_service`, this slice has NO live TN GET client method in
scope — only `PUT /v1/{store_id}/products/{id}` was authorized for Slice 2
(POST/image-upload/DELETE have no consumer yet and are deliberately absent).
So an ambiguous outcome (timeout/5xx) cannot be reconciled against a live TN
read the way `ml_promotions_write_service.reconcile_write_outcome` does. It
is surfaced to the operator as `status="ambiguous"` and the local
`tienda_nube_productos.published` mirror is left UNCHANGED — the real state
is genuinely unknown until the next `tienda_nube.sync` worker run. A definitive 2xx
response DOES update the local mirror immediately (best-effort, logged on
failure) so the reconciliation view reflects the change without waiting for
the next sync.
"""

import json
import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

import nh3
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_category_profile_hint import TnCategoryProfileHint
from app.models.usuario import Usuario
from app.services.tienda_nube_product_client import (
    TiendaNubeProductClient,
    TnProductLookupError,
    TnRateLimited,
    is_publicly_reachable_url,
)
from app.services.tn_publish_core.assemble import assemble_payload
from app.services.tn_publish_core.batch import execute_batch
from app.services.tn_publish_core.resolve import Resolved, latest_usd_rate
from app.services.producto_maestro_medidas_tn import guardar_medidas
from app.services.tn_publish_core.validate import MEASUREMENT_FIELDS, OVERRIDABLE_FIELDS, validate_measurements
from app.utils.async_bridge import resolve_maybe_async as _resolve

logger = logging.getLogger(__name__)

# Conservative allow-list for `sanitize_description_html` — basic
# formatting/structure only. No `<script>`, `<style>`, `<iframe>`, no
# event-handler attributes, no `javascript:`/`data:` URLs — nh3 (an ammonia/
# html5ever binding) strips anything not explicitly allowed here, including
# attributes, by default.
_DESCRIPTION_ALLOWED_TAGS = {
    "p",
    "br",
    "b",
    "strong",
    "i",
    "em",
    "u",
    "ul",
    "ol",
    "li",
    "a",
    "span",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
}

# Only `href` on `<a>` is allowed through; nh3's `url_schemes` further
# restricts that `href` to http/https (never `javascript:`/`data:`/etc.).
_DESCRIPTION_ALLOWED_ATTRIBUTES = {"a": {"href"}}


class InvalidPublishPriceError(ValueError):
    """Raised by `_validate_publish_price` — absent/non-numeric/non-positive
    submitted price. `publish_product` catches this internally, audit-logs
    the rejection, and returns `status="rejected_invalid_price"`; the
    endpoint surfaces that status as a 4xx (see `tienda_nube_reconcile.py`).
    """


def _validate_publish_price(product_data: Dict[str, Any]) -> Decimal:
    """Containment guard for the money path (Slice 2), NOT verification.

    The offset used to compute `product_data["price"]` lives entirely in the
    frontend (a per-publish, operator-editable modal preset — see
    `TnPublishModal.jsx`); no server-side pricing constant exists to
    recompute it against. This guard therefore only rejects the
    CATEGORICALLY invalid — absent, non-numeric, non-finite, or non-positive
    — before the price ever reaches the TN create payload. It never verifies
    the price is the CORRECT one; only that it is a plausible one.

    Raises `InvalidPublishPriceError` (never returns) on any rejection.
    `Decimal(str(...))` at the boundary — a raw `float` must never reach the
    money value (see `precio_lista_ml`'s `Float` vs `precio_web_transferencia`'s
    `Numeric(15, 2)` mismatch documented in `tn_reconciliation_service`).
    """
    raw = product_data.get("price")
    if raw is None or raw == "":
        raise InvalidPublishPriceError(
            "El producto no tiene un precio de publicación. No se puede publicar sin precio."
        )
    try:
        price = Decimal(str(raw))
    except InvalidOperation as e:
        raise InvalidPublishPriceError(f"Precio de publicación inválido: {raw!r}") from e
    # `Decimal("NaN")`/`Decimal("Infinity")` parse without raising and would
    # otherwise slip past a naive `price <= 0` check (NaN compares False to
    # everything) — reject them explicitly by name rather than relying on
    # that comparison to catch them.
    if not price.is_finite():
        raise InvalidPublishPriceError(f"Precio de publicación inválido (no es un número finito): {raw!r}")
    if price <= 0:
        raise InvalidPublishPriceError(f"Precio de publicación inválido (debe ser mayor a cero): {raw!r}")
    return price


def _resolved_measurements(measurements: Optional[Dict[str, str]]) -> Dict[str, Resolved]:
    """Builds the `Dict[str, Resolved]` the D3 gate (`validate_measurements`)
    and `assemble_payload` both need, from the request's `measurements` —
    the COMPLETE set of values the modal was showing, whatever their source
    (GBP, profile, stored override, or a fresh operator edit).

    `measurements` is deliberately NOT `overrides`. They answer two
    different questions and must never be conflated:
      - `measurements` = what to PUBLISH (all four, always).
      - `overrides`    = what the operator EDITED in-session and therefore
                         what may be persisted (PC5/D8, dirty-only —
                         persisting an untouched GBP value would freeze it
                         behind the `override > gbp` precedence forever).
    Reading the gate off `overrides` made the happy path (nothing edited,
    so no overrides) fail closed on every normal publish.

    Not a server-side GBP re-resolution: that needs design Decision 2's
    TTL-cached report, explicitly deferred past this PR (see
    `publish_product`'s docstring). `source="operator"` here means
    "supplied by this request", not literally hand-typed.

    A missing/unparseable value resolves `Resolved(None, "empty")` — the
    same "no value" `validate_measurements` already treats every other
    absence as; it is never defaulted to 0 or dropped silently.
    """
    overrides = measurements or {}
    resolved: Dict[str, Resolved] = {}
    for field_name in MEASUREMENT_FIELDS:
        raw = overrides.get(field_name)
        if raw is None:
            resolved[field_name] = Resolved(None, "empty")
            continue
        try:
            resolved[field_name] = Resolved(float(raw), "operator")
        except (TypeError, ValueError):
            resolved[field_name] = Resolved(None, "empty")
    return resolved


def sanitize_description_html(html: str) -> str:
    """Server-side defense-in-depth HTML sanitizer for `description_html`.

    Runs UNCONDITIONALLY in `publish_product`, regardless of any
    frontend-side sanitization (Slice 3c's planned DOMPurify pass) — this is
    a second, independent layer, not a replacement. The endpoint is
    reachable directly by anyone holding `admin.gestionar_tn_publicacion`
    (e.g. via a raw API call bypassing the frontend entirely), and
    `description_html` is written straight to the LIVE TN storefront, so an
    unsanitized value here is exploitable in isolation the moment this
    endpoint is deployed, independent of whether Slice 3c ever ships.

    Uses `nh3` (Rust/`ammonia`-backed, fast, actively maintained) with a
    CONSERVATIVE allow-list — see `_DESCRIPTION_ALLOWED_TAGS`/
    `_DESCRIPTION_ALLOWED_ATTRIBUTES` above. Everything else (`<script>`,
    `<style>`, `<iframe>`, event-handler attributes like `onerror`/`onload`/
    `onclick`, `javascript:`/`data:` URLs) is stripped, not escaped —
    `nh3.clean` removes disallowed tags/attributes entirely rather than
    HTML-entity-escaping them, so no attacker-controlled markup survives in
    a re-interpretable form.
    """
    if not html:
        return ""
    return nh3.clean(
        html,
        tags=_DESCRIPTION_ALLOWED_TAGS,
        attributes=_DESCRIPTION_ALLOWED_ATTRIBUTES,
        url_schemes={"http", "https"},
    )


def _audit(db: Session, usuario: Usuario, product_id: int, outcome: Dict[str, Any]) -> None:
    """Best-effort audit log — a logging failure must never mask or reverse
    the TN write outcome already computed and about to be returned."""
    # Only a genuinely-submitted write actually flipped `published` to False.
    # A rejected/ambiguous/already-unpublished/not-found outcome changed
    # nothing, so recording a True->False transition on those would make the
    # structured audit fields contradict what really happened (the money-path
    # audit trail must not lie — the `comentario` already carries the status).
    changed = outcome.get("status") == "submitted"
    try:
        # `product_id` is TN's, never ours: it is the row's entity. One row per ERP item its variants are linked to,
        # so the unpublish shows in each of those products' history; one row with no product when none is linked.
        variantes = db.query(TiendaNubeProducto.item_id).filter(TiendaNubeProducto.product_id == product_id)
        items = sorted({item for (item,) in variantes if item is not None}) or [None]
        for item_id in items:
            db.add(
                Auditoria(
                    **de_entidad(TipoAccion.TN_DESPUBLICAR, product_id, item_id=item_id),
                    usuario_id=usuario.id,
                    tipo_accion=TipoAccion.TN_DESPUBLICAR,
                    valores_anteriores={"published": True} if changed else None,
                    valores_nuevos={"published": False} if changed else None,
                    comentario=f"TN unpublish product_id={product_id}: status={outcome.get('status')}",
                )
            )
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error("Audit log failed for TN unpublish product_id=%s: %s", product_id, e, exc_info=True)


def _classify(write_result: Dict[str, Any]) -> Dict[str, Any]:
    """Classifies a single-shot PUT result. 2xx -> submitted. 4xx ->
    definitive rejection, no reconciliation attempted. timeout/5xx ->
    ambiguous (see module docstring for why this cannot be reconciled via a
    live read in this slice)."""
    if write_result["ok"]:
        return {"submitted": True, "status": "submitted", "status_code": write_result["status_code"]}

    if not write_result["ambiguous"]:
        # `detail` is typed `Optional[str]` on the endpoint's response model,
        # but TN's rejection body is usually a parsed JSON dict — serialize it
        # so returning the outcome can never 500 on model validation.
        body = write_result.get("body")
        if body is not None and not isinstance(body, str):
            body = json.dumps(body, default=str)
        return {
            "submitted": False,
            "status": "rejected_by_proxy",
            "status_code": write_result["status_code"],
            "detail": body,
        }

    return {
        "submitted": False,
        "status": "ambiguous",
        "status_code": write_result["status_code"],
        "detail": (
            "TN write timed out or returned 5xx; outcome unknown at TN's "
            "end. The local published mirror is left unchanged until the "
            "next sync — re-check before retrying."
        ),
    }


def unpublish_product(
    db: Session, usuario: Usuario, product_id: int, client: Optional[TiendaNubeProductClient] = None
) -> Dict[str, Any]:
    """Unpublishes a single TN product (`published: false`).

    Permission gating happens at the endpoint layer — this function assumes
    the caller already authorized the operator via `verificar_permiso`.

    Args:
        db: An active SQLAlchemy session (also used to commit the audit row
            and, on success, the local `published` mirror update).
        usuario: The operator triggering the action (for the audit log).
        product_id: TN's product id (shared by all of that product's
            variant rows in `tienda_nube_productos`).
        client: Optional injected `TiendaNubeProductClient` (tests only); a
            fresh one is constructed from current settings otherwise.

    Returns:
        `{submitted, status, ...}` — see `_classify` for the write-outcome
        shapes, plus `status="rejected_not_found"` (no local rows for this
        product_id) and `status="already_unpublished"` (idempotent no-op).
    """
    rows = db.query(TiendaNubeProducto).filter(TiendaNubeProducto.product_id == product_id).all()

    if not rows:
        outcome: Dict[str, Any] = {
            "submitted": False,
            "status": "rejected_not_found",
            "detail": f"No local tienda_nube_productos rows found for product_id={product_id}",
        }
        _audit(db, usuario, product_id, outcome)
        return outcome

    if all(row.published is False for row in rows):
        outcome = {"submitted": False, "status": "already_unpublished", "detail": None}
        _audit(db, usuario, product_id, outcome)
        return outcome

    active_client = client if client is not None else TiendaNubeProductClient()
    try:
        write_result = _resolve(active_client.set_published(product_id, False))
    except TnRateLimited as e:
        # Structural fix (defect 1): `set_published` now raises
        # `TnRateLimited` on a 429 uniformly, like every other write method
        # (see `TiendaNubeProductClient._classify_write_response`). Before
        # this, a 429 fell through to `_classify` and was misclassified as
        # `rejected_by_proxy` — telling the operator TN refused the change
        # when in fact nothing was even attempted. Mirrors
        # `publish_product`'s `rate_limited` outcome shape exactly.
        outcome = {
            "submitted": False,
            "status": "rate_limited",
            "status_code": 429,
            "detail": (
                "TN rate limit (429) — nothing was unpublished. Wait a moment and retry."
                + (f" (retry_after={e.retry_after}s)" if e.retry_after is not None else "")
            ),
        }
        _audit(db, usuario, product_id, outcome)
        return outcome
    outcome = _classify(write_result)

    if outcome["status"] == "submitted":
        for row in rows:
            row.published = False
        try:
            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(
                "Local published-mirror update failed after successful TN unpublish product_id=%s: %s",
                product_id,
                e,
                exc_info=True,
            )

    _audit(db, usuario, product_id, outcome)
    return outcome


def _audit_publish(
    db: Session,
    usuario: Usuario,
    item_id: Optional[int],
    outcome: Dict[str, Any],
    submitted_price: Optional[str] = None,
    offset_percent: Optional[float] = None,
    price_base_source: Optional[str] = None,
    extra_valores: Optional[Dict[str, Any]] = None,
) -> None:
    """Same best-effort audit contract as `_audit`, for `TN_PUBLICAR`.

    `item_id` may be `None` for a rejected/ambiguous outcome where TN never
    returned a product id (nothing was created, so there is nothing to key
    the audit row to besides the action itself).

    Money-path traceability (Slice 2, R2.5): on a `submitted` outcome,
    `valores_nuevos` ALSO records `submitted_price` and `offset_percent`/
    `price_base_source` — since the backend cannot recompute the price (the
    surcharge offset lives entirely in the frontend), this audit row is the
    ONLY artifact able to answer "why did this product go live at this
    number?" after the fact. Recording the base source alongside the value
    is what makes the trail reconstructable: the price alone cannot
    distinguish an intended web-transfer price from a mistakenly-seeded
    Clásica one.

    `extra_valores` lets a NON-`submitted` caller record the few facts that
    make its outcome diagnosable on its own. It exists because the
    `already_published` short-circuit used to persist a null
    `valores_nuevos`, which forced the production incident to be diagnosed
    by deducing the product back from `item_id`. Keys given here win over
    the money-path keys above, and `product_id` is always included.
    """
    valores_nuevos: Optional[Dict[str, Any]] = None
    if outcome.get("status") == "submitted":
        valores_nuevos = {"product_id": item_id}
        if submitted_price is not None:
            valores_nuevos["submitted_price"] = submitted_price
        if offset_percent is not None:
            valores_nuevos["offset_percent"] = offset_percent
        if price_base_source is not None:
            valores_nuevos["price_base_source"] = price_base_source
    if extra_valores:
        valores_nuevos = {"product_id": item_id, **(valores_nuevos or {}), **extra_valores}
    try:
        db.add(
            Auditoria(
                item_id=item_id,
                usuario_id=usuario.id,
                tipo_accion=TipoAccion.TN_PUBLICAR,
                valores_anteriores=None,
                valores_nuevos=valores_nuevos,
                comentario=f"TN publish: status={outcome.get('status')}",
            )
        )
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error("Audit log failed for TN publish item_id=%s: %s", item_id, e, exc_info=True)


def _upsert_publish_overrides(db: Session, usuario: Usuario, ean: str, overrides: Optional[Dict[str, str]]) -> None:
    """PC5/D8 (design Decision 5, task 5.4/5.5): persist every operator-edited measurement. Since abm-productos T7
    (L8 Q3) they live in the product master (`productos_propios`, via `producto_maestro_medidas_tn`), so the ABM and
    the publisher show and edit the same values. Called ONLY after a `submitted` outcome — never on a
    rejected/ambiguous/blocked publish, so a failed attempt can never leave behind a value the operator never actually
    confirmed went live.

    D8 is enforced structurally, not by convention: this function has no GBP/ERP write client on its call path at
    all — it only ever writes the master row via the ORM session already passed in.

    Best-effort like every other audit-adjacent write in this module: a failure here must never mask or reverse the
    TN write outcome the caller already computed and is about to return.
    """
    if not overrides:
        return
    # Defense in depth behind `PublicarRequest`'s 422 validator: only known overridable fields are ever persisted. A
    # stray key reaching this layer (a future caller bypassing the endpoint model) is skipped LOUDLY.
    unknown = set(overrides) - set(OVERRIDABLE_FIELDS)
    if unknown:
        logger.warning(
            "_upsert_publish_overrides: skipping unknown override field(s) %s for ean=%s",
            sorted(unknown),
            ean,
        )
        overrides = {campo: valor for campo, valor in overrides.items() if campo in OVERRIDABLE_FIELDS}
    try:
        if guardar_medidas(db, ean, overrides, usuario.id):
            db.commit()
    except Exception as e:
        db.rollback()
        logger.error("Override upsert failed for ean=%s: %s", ean, e, exc_info=True)


def _upsert_category_profile_hint(
    db: Session,
    categoria: Optional[str],
    subcategoria: Optional[str],
    profile_id: Optional[int],
) -> None:
    """PR-8 gap B: writes the `tn_category_profile_hint` row that feeds
    `GET /tn-measurement-profiles/suggestion` (MP3). Called ONLY after a
    `submitted` outcome, mirroring `_upsert_publish_overrides` — best-effort,
    wrapped so a failure here never masks or reverses the TN write outcome
    the caller already computed.

    No-op when either `categoria` or `profile_id` is missing: no category
    context or no profile applied means there is nothing meaningful to
    attribute the usage to.

    Defense in depth (updated after `20260820_fix_tn_category_profile_hint_nulls`):
    `uq_tn_category_profile_hint` used to be a plain UNIQUE constraint over
    `(categoria, subcategoria, profile_id)`, and Postgres treats every NULL
    as distinct for uniqueness purposes — so two concurrent/sequential
    publishes to a category-only hint (`subcategoria IS NULL`) would NOT
    collide on the constraint and could insert two rows instead of
    incrementing one. That migration recreated the constraint with `NULLS
    NOT DISTINCT`, so the DB now enforces this correctly for BOTH the NULL
    and non-NULL `subcategoria` cases. This function's query-then-update
    is kept anyway as defense in depth (avoids a round-trip through
    `IntegrityError` on the common non-racing path), not because the DB
    still cannot enforce it. A genuine race between two concurrent requests
    inserting the same key is instead
    handled by catching `IntegrityError` and retrying as an update.
    """
    if not categoria or profile_id is None:
        return
    try:
        existing = (
            db.query(TnCategoryProfileHint)
            .filter(
                TnCategoryProfileHint.categoria == categoria,
                TnCategoryProfileHint.subcategoria.is_(None)
                if subcategoria is None
                else TnCategoryProfileHint.subcategoria == subcategoria,
                TnCategoryProfileHint.profile_id == profile_id,
            )
            .first()
        )
        if existing is not None:
            existing.uso_count = (existing.uso_count or 0) + 1
            db.commit()
            return
        db.add(
            TnCategoryProfileHint(
                categoria=categoria,
                subcategoria=subcategoria,
                profile_id=profile_id,
                uso_count=1,
            )
        )
        db.commit()
    except IntegrityError:
        # Lost a race against a concurrent insert of the exact same key —
        # the other request's row now exists; fall back to an update.
        db.rollback()
        try:
            existing = (
                db.query(TnCategoryProfileHint)
                .filter(
                    TnCategoryProfileHint.categoria == categoria,
                    TnCategoryProfileHint.subcategoria.is_(None)
                    if subcategoria is None
                    else TnCategoryProfileHint.subcategoria == subcategoria,
                    TnCategoryProfileHint.profile_id == profile_id,
                )
                .first()
            )
            if existing is not None:
                existing.uso_count = (existing.uso_count or 0) + 1
                db.commit()
        except Exception as e:
            db.rollback()
            logger.error(
                "Category profile hint retry-after-race failed for categoria=%s profile_id=%s: %s",
                categoria,
                profile_id,
                e,
                exc_info=True,
            )
    except Exception as e:
        db.rollback()
        logger.error(
            "Category profile hint upsert failed for categoria=%s profile_id=%s: %s",
            categoria,
            profile_id,
            e,
            exc_info=True,
        )


def _extract_variant_id(product_body: Optional[Dict[str, Any]]) -> Optional[int]:
    """Extract the REAL per-variant TN id from a full product response body.

    `create_product`/`get_product_by_sku` both return TN's product shape —
    `{"id": <product_id>, "variants": [{"id": <variant_id>, ...}], ...}` —
    the same shape `tienda_nube_sync_shared.extract_variantes` reads from
    the catalog sync. Returns `None` when the body has no usable variant
    data, so the caller never falls back to fabricating a value (e.g. the
    product id) in its place.
    """
    if not isinstance(product_body, dict):
        return None
    variants = product_body.get("variants")
    if not isinstance(variants, list) or not variants:
        return None
    first_variant = variants[0]
    if not isinstance(first_variant, dict):
        return None
    variant_id = first_variant.get("id")
    return variant_id if isinstance(variant_id, int) else None


def _upsert_publish_mirror(
    db: Session,
    product_id: Optional[int],
    ean: str,
    product_name: Optional[str],
    variant_id: Optional[int] = None,
) -> None:
    """Best-effort local-mirror sync after ANY publish outcome that confirms
    a TN product exists for `ean` (a fresh create, an `already_exists` live
    pre-check hit, or a recovered-via-read-back ambiguous outcome). A
    logging failure here must never mask or reverse the outcome already
    computed by the caller.

    Updates the existing row if one is already keyed by `product_id`
    (e.g. discovered live but not yet locally known), otherwise inserts a
    new row — same shape `unpublish_product`'s success path assumes
    elsewhere in this module.

    `variant_id` (the REAL id, from `_extract_variant_id`) is REQUIRED to
    insert a new row: `TiendaNubeProducto.variant_id` is NOT NULL, so this
    can't leave it null/pending the way the nullable `published` column
    does. When `variant_id` is unknown, the insert is skipped entirely
    (logged, not fatal) rather than fabricating one (e.g. `product_id`) —
    the row is created correctly by the next full catalog sync instead.
    """
    if product_id is None:
        return
    try:
        existing_row = db.query(TiendaNubeProducto).filter(TiendaNubeProducto.product_id == product_id).first()
        if existing_row is not None:
            existing_row.variant_sku = existing_row.variant_sku or ean
            existing_row.published = True
        elif variant_id is not None:
            db.add(
                TiendaNubeProducto(
                    product_id=product_id,
                    product_name=product_name,
                    variant_id=variant_id,
                    variant_sku=ean,
                    published=True,
                )
            )
        else:
            logger.warning(
                "Local mirror insert skipped for product_id=%s ean=%s: TN's response carried no "
                "usable variant id, and variant_id is NOT NULL — the row will be created correctly "
                "by the next full catalog sync instead of being fabricated.",
                product_id,
                ean,
            )
            return
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error("Local mirror upsert failed for product_id=%s ean=%s: %s", product_id, ean, e, exc_info=True)


def publish_product(
    db: Session,
    usuario: Usuario,
    ean: str,
    product_data: Dict[str, Any],
    category_id: int,
    description_html: str,
    image_srcs: List[str],
    client: Optional[TiendaNubeProductClient] = None,
    offset_percent: Optional[float] = None,
    price_base_source: Optional[str] = None,
    overrides: Optional[Dict[str, str]] = None,
    measurements: Optional[Dict[str, str]] = None,
    moneda_costo: Optional[str] = None,
    profile_id: Optional[int] = None,
    categoria: Optional[str] = None,
    subcategoria: Optional[str] = None,
) -> Dict[str, Any]:
    """Creates a single TN product from GBP-derived data (Slice 3a).

    Explicit single-item action — never bulk, never automatic, mirroring
    `unpublish_product`'s non-goal.

    Args:
        db: Active SQLAlchemy session (audit + best-effort local mirror row).
        usuario: The operator triggering the action (for the audit log).
        ean: The GBP `Código` / join key. Used for the idempotency
            check-before-POST (see below) and stored on the local mirror row
            this creates on success.
        product_data: The GBP-derived TN product payload fragment (name,
            variants, price, etc. — assembled by the caller/Slice 3b; this
            function does not validate its shape beyond merging in
            `categories`/`description`).
        category_id: TN category id (Slice 3b's embedder-suggested,
            operator-confirmed category — this function trusts it as given).
        description_html: HTML that will ALSO be sanitized on the frontend
            (Slice 3c's planned DOMPurify pass), but treated as untrusted
            here regardless — this function always runs
            `sanitize_description_html` on it before it reaches the TN
            payload. See the "Defense in depth" note below.
        image_srcs: Ordered list of publicly-reachable image URLs (GBP's
            image1..image10 columns, in order). Each is checked with
            `is_publicly_reachable_url` before being sent to TN — an
            obviously private/malformed URL is silently skipped (not sent,
            not fatal to the publish) and reported back in
            `skipped_image_srcs` so the operator can see what didn't make it.
        client: Optional injected `TiendaNubeProductClient` (tests only).
        profile_id: PR-8 gap A/B — the measurement profile the operator
            applied (if any). Forwarded so `_upsert_category_profile_hint`
            can attribute a `submitted` outcome to it; plays no role in the
            TN payload itself (that's `measurements`/`overrides`).
        categoria: GBP report category for this row — the hint key's
            primary component. `None`/no `profile_id` is a no-op write.
        subcategoria: GBP report subcategory — the hint key's optional
            secondary component (see `TnCategoryProfileHint`'s docstring for
            the fallback lookup order this feeds).

    Idempotency (check-before-POST, local-mirror-only): before creating,
    this checks whether ANY `tienda_nube_productos` row already has this EAN
    as its `variant_sku`. If so, it returns `status="already_published"`
    without ever calling TN — prevents duplicate-product creation on a
    double submit. Same documented limitation as `unpublish_product`: no
    live TN GET is in scope this slice, so this is best-effort against the
    LOCAL mirror, not a live TN lookup; a product created directly in TN
    (outside this app) between syncs would not be caught until the next
    `tienda_nube.sync` worker run populates the mirror.

    Single-shot POST, NO retry on ambiguous (timeout/5xx) — same rule as
    `unpublish_product`; a blind retry on `POST /products` risks creating
    TWO products for one submission, which is worse than a single ambiguous
    outcome the operator has to manually verify.

    Defense in depth (security review follow-up, added after initial 3a
    ship): `description_html` is UNCONDITIONALLY run through
    `sanitize_description_html` (nh3, conservative allow-list) before it is
    placed into the TN create-product payload — regardless of whether the
    frontend's planned DOMPurify pass (Slice 3c) has shipped yet. This
    endpoint is reachable directly by anyone holding
    `admin.gestionar_tn_publicacion` (a raw API call bypassing the frontend
    entirely), and an unsanitized `description_html` is written straight to
    the LIVE TN storefront — so relying solely on frontend sanitization left
    this exploitable in isolation the moment the endpoint was deployed. Both
    layers (frontend DOMPurify + this backend pass) are intentionally kept;
    neither replaces the other.

    Money-path guard (Slice 2, containment NOT verification): `product_data`
    MUST carry a `price` — absent, non-numeric, non-finite, or non-positive
    is rejected with `status="rejected_invalid_price"` BEFORE anything else
    in this function runs (no local-mirror query, no live TN call). The
    backend cannot recompute the price itself (the surcharge offset is a
    frontend-only preset — see `TnPublishModal.jsx`), so this only rejects
    the categorically invalid; see `_validate_publish_price`'s docstring.
    `offset_percent`/`price_base_source` are recorded on the audit row
    alongside the submitted price for after-the-fact traceability (R2.5) —
    they play no role in this validation.

    D3 measurement gate (PR-7 gap fix, task A): `measurements` MUST resolve all
    four of `weight`/`width`/`depth`/`height` (via
    `_resolved_measurements`) or the publish is rejected with
    `status="blocked_measurements"`, BEFORE any local-mirror query or TN
    call — the same fail-closed placement as the price guard above. This
    reads the operator's already-resolved draft state from the REQUEST, not
    a fresh server-side GBP re-resolution: full server-side re-resolution
    (recomputing from the live report rather than trusting the client's
    `overrides`) needs design Decision 2's TTL-cached report, which PR-5b
    explicitly deferred and which remains a documented follow-up, not done
    in this PR.
    """
    try:
        price = _validate_publish_price(product_data)
    except InvalidPublishPriceError as e:
        outcome: Dict[str, Any] = {
            "submitted": False,
            "status": "rejected_invalid_price",
            "detail": str(e),
        }
        _audit_publish(db, usuario, None, outcome)
        return outcome
    submitted_price = str(price)

    # D3 measurement gate (PR-7 gap fix, task A): fail-closed, BEFORE any
    # local-mirror query or TN call — a blocked measurement must never reach
    # a write, exactly like the price guard above. `resolved_fields` is
    # built from the REQUEST's `overrides` only (see
    # `_resolved_measurements_from_overrides`'s docstring for the scope
    # decision behind that).
    resolved_fields = _resolved_measurements(measurements)
    measurement_validation = validate_measurements(resolved_fields)
    if measurement_validation.blocked:
        outcome = {
            "submitted": False,
            "status": "blocked_measurements",
            "detail": "; ".join(measurement_validation.blocked_reasons),
            "blocked_reasons": measurement_validation.blocked_reasons,
        }
        _audit_publish(db, usuario, None, outcome)
        return outcome

    # D6/PC8 cost gate, fail-closed like the measurement gate above. The
    # draft already refuses to resolve a USD cost with no `TipoCambio` row,
    # but that block was decorative until here: nothing stopped the publish
    # itself, so the item shipped with a null/unconverted cost and nothing
    # named the missing rate. The currency comes from the request because it
    # is a GBP fact, never an operator input; the RATE — the part that
    # decides — is read from the DB right here, server-side.
    if (moneda_costo or "").strip().upper() == "USD" and latest_usd_rate(db) is None:
        outcome = {
            "submitted": False,
            "status": "blocked_cost",
            "detail": "Falta tipo de cambio para convertir el costo (USD). No se publica un costo sin convertir.",
            "blocked_reasons": ["Falta tipo de cambio para convertir el costo (USD)"],
        }
        _audit_publish(db, usuario, None, outcome)
        return outcome

    # `variant_sku` has no unique constraint (the model's __table_args__ is
    # empty), so one EAN can legitimately carry more than one row: a ghost
    # left by a product TN dropped, plus the fresh one a later publish keys
    # by its new product_id. Order explicitly — an unordered `.first()`
    # would pick between them at the database's whim, making the gate below
    # non-deterministic for the very rows this fix is about. Credible rows
    # first, newest as the tiebreaker.
    existing = (
        db.query(TiendaNubeProducto)
        .filter(TiendaNubeProducto.variant_sku == ean)
        .order_by(
            (TiendaNubeProducto.activo.is_(False)).asc(),
            TiendaNubeProducto.id.desc(),
        )
        .first()
    )
    # Production defect fix: this cheap local gate must only short-circuit
    # when the mirror row is still CREDIBLE. In `tienda_nube_productos`,
    # `activo` is the EXISTENCE axis (see `tn_reconciliation_service`): each
    # full sync marks every row inactive and revives only what TN's
    # `/products` actually returned, so `activo=False` means "TN no longer
    # has this product". A row like that is a ghost — answering
    # `already_published` from it made the EAN permanently unpublishable
    # (operators saw five green toasts and nothing ever reached TN).
    #
    # `activo IS NULL` is deliberately NOT treated as absent. The column is
    # nullable and only carries a Python-side `default=True`, so a legacy /
    # bulk-inserted row can hold NULL, which means "unknown", not evidence
    # that TN lacks the product. Only an explicit `False` is that evidence,
    # so `is False` — never a falsy test — is what opens the fall-through.
    # An unknown row keeps the conservative old answer.
    #
    # Falling through costs nothing in safety: the LIVE pre-check below is
    # "the authority for idempotency" (see its comment) and either finds the
    # product on TN (`already_exists`, which also resyncs this mirror row)
    # or confirms it is gone and publishes. `activo=True` — the common
    # case — still returns here without any TN round-trip.
    if existing is not None and existing.activo is not False:
        outcome: Dict[str, Any] = {
            "submitted": False,
            "status": "already_published",
            "detail": f"A tienda_nube_productos row already exists locally for ean={ean}",
        }
        _audit_publish(
            db,
            usuario,
            existing.product_id,
            outcome,
            extra_valores={"ean": ean, "activo": existing.activo},
        )
        return outcome

    active_client = client if client is not None else TiendaNubeProductClient()
    product_name = product_data.get("name", {}).get("es") if isinstance(product_data.get("name"), dict) else None

    # LIVE pre-check (security review follow-up): the authority for
    # idempotency, restoring the reconcile-via-read step Slice 2 couldn't do
    # (it had no live TN GET at all). The local-mirror check above is only a
    # cheap early gate for the common case; this is what actually decides.
    try:
        live_existing = _resolve(active_client.get_product_by_sku(ean))
    except TnProductLookupError as e:
        outcome = {
            "submitted": False,
            "status": "precheck_failed",
            "detail": (
                f"Could not confirm via TN whether ean={ean} already exists ({e}); "
                "refusing to create to avoid a possible duplicate. Retry once TN is reachable."
            ),
        }
        _audit_publish(db, usuario, None, outcome)
        return outcome

    if live_existing is not None:
        live_product_id = live_existing.get("id")
        outcome = {
            "submitted": False,
            "status": "already_exists",
            "product_id": live_product_id,
            "detail": f"TN already has a product for ean={ean} (found via live pre-check).",
        }
        # Best-effort: bring the local mirror in sync with what TN actually
        # has, even though this call didn't create it.
        _upsert_publish_mirror(db, live_product_id, ean, product_name, _extract_variant_id(live_existing))
        _audit_publish(db, usuario, live_product_id, outcome)
        return outcome

    # PR-7 gap fix (task A): `assemble_payload` is now the ONLY place this
    # module builds the TN create body — no more hand-rolled dict. This
    # closes the real production gap `assemble_payload`'s own docstring
    # warned about (measurements never reaching TN, stock landing at the
    # product root where TN silently ignores it, barcode/cost/
    # promotional_price landing at product root instead of on the variant).
    #
    # `sku`/`price` are still owned by THIS function, not `product_data`:
    # both the idempotency pre-check above (`get_product_by_sku`) and the
    # ambiguous-outcome read-back below depend on TN being able to find the
    # product by SKU, and the validated price is authoritative at this
    # point — `ean`/`submitted_price` always win over anything the caller
    # may have sent under those keys.
    name_data = product_data.get("name")
    name_es = name_data.get("es", "") if isinstance(name_data, dict) else ""
    raw_stock = product_data.get("stock")
    # `bool` is an `int` subclass in Python — exclude it explicitly so a
    # stray `True`/`False` never becomes `stock=1`/`stock=0`. Anything else
    # non-numeric (missing, `None`, a string) resolves to `None`, which
    # `assemble_payload` then OMITS from the payload entirely rather than
    # fabricating a number the operator never provided (see that module's
    # docstring on `stock=None`).
    stock: Optional[int]
    if isinstance(raw_stock, bool):
        stock = None
    elif isinstance(raw_stock, (int, float)):
        stock = int(raw_stock)
    else:
        stock = None
    # Server-side defense-in-depth (security review follow-up to sub-slice
    # 3a): sanitize BEFORE this ever reaches the TN payload, unconditionally
    # — see `sanitize_description_html`'s docstring for why this does not
    # wait on / depend on Slice 3c's frontend DOMPurify pass.
    payload = assemble_payload(
        resolved_fields,
        name_es=name_es,
        price=submitted_price,
        stock=stock,
        category_id=category_id,
        visibility=product_data.get("visibility") or "visible",
        free_shipping=bool(product_data.get("free_shipping") or False),
        seo_title=product_data.get("seo_title") or None,
        seo_description=product_data.get("seo_description") or None,
        tags=product_data.get("tags") or None,
        description_html=sanitize_description_html(description_html),
        sku=ean,
        barcode=product_data.get("barcode") or None,
        cost=product_data.get("cost"),
        promotional_price=(
            str(product_data["promotional_price"]) if product_data.get("promotional_price") is not None else None
        ),
    )

    def _attach_images(product_id: Any) -> Tuple[List[str], List[str]]:
        """Returns `(skipped_srcs, rate_limited_srcs)` — two DISTINCT
        failure modes the operator needs to tell apart:

          - `skipped_srcs`: never sent to TN at all (failed the local
            `is_publicly_reachable_url` guard — a malformed/private URL).
          - `rate_limited_srcs`: sent to TN and rejected with a 429
            (`TnRateLimited`, thanks to the client-level fix in
            `TiendaNubeProductClient._classify_write_response`).

        Rate-limit policy (defect fix, decision): report immediately, do
        NOT retry here. This mirrors the exact design already established
        for `create_product` on this same interactive single-item path
        (`execute_batch(..., max_rate_limit_attempts=0)`, see below): a
        synchronous operator-facing click must never block for a
        multi-second backoff window. A blind retry-with-sleep here would
        also silently reintroduce that blocking behavior one call site
        away from the one that deliberately opted out of it. The product
        was already created by the time this runs, so a rate-limited image
        can NEVER roll back or fail the overall publish — it is reported so
        the operator can retry that one image manually (e.g. re-open the
        product and re-attach), not retried automatically.
        """
        reachable_srcs = [src for src in image_srcs if is_publicly_reachable_url(src)]
        skipped_srcs = [src for src in image_srcs if src not in reachable_srcs]
        if skipped_srcs:
            logger.warning(
                "publish_product: %d image src(s) skipped (failed is_publicly_reachable_url) for product_id=%s",
                len(skipped_srcs),
                product_id,
            )
        rate_limited_srcs: List[str] = []
        for src in reachable_srcs:
            # Best-effort: an individual image failing to attach does not
            # roll back the already-created product — TN products with
            # missing images are visibly incomplete but not broken the way a
            # duplicate/ambiguous product create would be.
            try:
                image_result = _resolve(active_client.add_product_image(product_id, src))
            except TnRateLimited as e:
                rate_limited_srcs.append(src)
                logger.warning(
                    "publish_product: add_product_image RATE LIMITED (429) for product_id=%s src=%s "
                    "retry_after=%s — not retried here, reported to the operator instead",
                    product_id,
                    src,
                    e.retry_after,
                )
                continue
            if not image_result.get("ok"):
                logger.warning(
                    "publish_product: add_product_image failed for product_id=%s src=%s: %s",
                    product_id,
                    src,
                    image_result,
                )
        return skipped_srcs, rate_limited_srcs

    # PR-5b (design Decision 6, task 5.18): the live single-item write goes
    # through `execute_batch([item])` — the SAME execution path a future
    # bulk publish will use, per "batch is the only execution path" (no
    # second code path for bulk to grow into). `TnRateLimited` is no longer
    # caught here directly; `execute_batch` owns that classification.
    #
    # `max_rate_limit_attempts=0`: an interactive single-item click must
    # surface a structured `rate_limited` outcome immediately rather than
    # block synchronously for the multi-second backoff window a bulk job
    # can afford (see `batch.py`'s docstring on this parameter) — the
    # classification/audit contract is identical either way, only the wait
    # budget differs. A future bulk endpoint calling `execute_batch`
    # directly is free to use the default (real backoff, real retries).
    call_detail: Dict[str, Any] = {}

    def _do_create(_item: Dict[str, Any]) -> Dict[str, Any]:
        write_result = _resolve(active_client.create_product(payload))  # may raise TnRateLimited

        if write_result["ok"]:
            body = write_result.get("body") or {}
            product_id = body.get("id")
            skipped_srcs, rate_limited_srcs = _attach_images(product_id)
            _upsert_publish_mirror(db, product_id, ean, product_name, _extract_variant_id(body))
            call_detail["skipped_image_srcs"] = skipped_srcs
            call_detail["rate_limited_image_srcs"] = rate_limited_srcs
            return {"status": "submitted", "product_id": product_id}

        if not write_result["ambiguous"]:
            body = write_result.get("body")
            if body is not None and not isinstance(body, str):
                body = json.dumps(body, default=str)
            call_detail["status_code"] = write_result["status_code"]
            return {"status": "rejected_by_proxy", "detail": body}

        # Ambiguous create (timeout/5xx): attempt ONE read-back via
        # `get_product_by_sku` before surfacing "ambiguous" — this is a
        # READ, not a write-retry, so it does not violate the
        # no-retry-on-ambiguous rule. If TN actually completed the create
        # despite the ambiguous response, the read-back finds it and this
        # recovers as a genuine success; otherwise (confirmed absent, or
        # the read-back itself fails) it stays ambiguous and no local
        # mirror row is created — safe to manually retry.
        call_detail["status_code"] = write_result["status_code"]
        try:
            readback = _resolve(active_client.get_product_by_sku(ean))
        except TnProductLookupError:
            readback = None

        if readback is not None:
            recovered_product_id = readback.get("id")
            skipped_srcs, rate_limited_srcs = _attach_images(recovered_product_id)
            _upsert_publish_mirror(db, recovered_product_id, ean, product_name, _extract_variant_id(readback))
            call_detail["skipped_image_srcs"] = skipped_srcs
            call_detail["rate_limited_image_srcs"] = rate_limited_srcs
            return {
                "status": "submitted",
                "product_id": recovered_product_id,
                "detail": "Recovered via read-back after an ambiguous create outcome.",
            }

        return {
            "status": "ambiguous",
            "detail": (
                "TN create-product write timed out or returned 5xx; outcome unknown at TN's end. "
                "A read-back confirmed no product exists yet (or the read-back itself failed) — "
                "no local mirror row was created. Re-check TN directly before retrying to avoid a duplicate."
            ),
        }

    batch_outcomes = execute_batch(
        [{"ean": ean}],
        _do_create,
        max_rate_limit_attempts=0,
    )
    item_outcome = batch_outcomes[0]

    if item_outcome.status == "rate_limited":
        outcome = {
            "submitted": False,
            "status": "rate_limited",
            "status_code": 429,
            "detail": item_outcome.detail or "TN rate limit (429) — nothing was created. Wait a moment and retry.",
        }
        _audit_publish(db, usuario, None, outcome)
        return outcome

    if item_outcome.status == "submitted":
        outcome = {
            "submitted": True,
            "status": "submitted",
            "product_id": item_outcome.product_id,
            "skipped_image_srcs": call_detail.get("skipped_image_srcs", []),
            "rate_limited_image_srcs": call_detail.get("rate_limited_image_srcs", []),
        }
        if item_outcome.detail:
            outcome["detail"] = item_outcome.detail
        _audit_publish(
            db,
            usuario,
            item_outcome.product_id,
            outcome,
            submitted_price=submitted_price,
            offset_percent=offset_percent,
            price_base_source=price_base_source,
        )
        _upsert_publish_overrides(db, usuario, ean, overrides)
        _upsert_category_profile_hint(db, categoria, subcategoria, profile_id)
        return outcome

    if item_outcome.status == "rejected_by_proxy":
        outcome = {
            "submitted": False,
            "status": "rejected_by_proxy",
            "status_code": call_detail.get("status_code"),
            "detail": item_outcome.detail,
        }
        _audit_publish(db, usuario, None, outcome)
        return outcome

    outcome = {
        "submitted": False,
        "status": "ambiguous",
        "status_code": call_detail.get("status_code"),
        "detail": item_outcome.detail,
    }
    _audit_publish(db, usuario, None, outcome)
    return outcome
