"""
Router para ML Seller Promotions (Central de Promociones de MercadoLibre).

PR1 — READ-ONLY: lista promociones y sus items desde ml_promotions /
ml_item_promotions (tabla mlwebhook), leídas via ml_promotions_service.

PR2 — WRITE: enroll/remove de un item en una promoción vía el proxy
ml-webhook, orquestado por ml_promotions_write_service. Gated por
`promos.escribir` (independiente del gate de lectura `promos.ver`) y por
el kill-switch `PROMOS_WRITE_ENABLED` (chequeado dentro del servicio,
ANTES de cualquier llamada al proxy).

`POST /promociones/recompute-precios`: ml-webhook (permiso `ml_ops.ingest`)
encola el recálculo de las columnas de precio de los items cuya promo
cambió en ML; lo corre el handler `promo_price.recompute` del worker ML
(hilo propio, cada 5 s).
"""

import json
import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.costos_tp import costos_tp_ask
from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.ml_publications import MlItemSellerPromotions
from app.models.usuario import Usuario
from app.services.ml_hay_mejores_audit_service import latest_auto_fail_message
from app.services.ml_publications import admin as ml_pub_admin
from app.services import catalog_competition_ml_block as ml_block
from app.services.ml_catalog_competition_service import (
    SOURCE_ITEMS_API,
    SOURCE_PRICE_TO_WIN,
    SOURCE_SIDE_PANEL,
    SidePanelCaptureRejected,
    es_base,
    guardar_competencia_side_panel,
    invalidar_side_panel_catalogo,
    obtener_ultimo_snapshot,
    obtener_ultimo_snapshot_ok,
    refrescar_competencia_catalogo,
    same_bucket_competitors,
    undercutting_competitors,
)
from app.services.ml_publications.view.costo_tp import CostosTp, tp_store_items
from app.services.ml_promotions_pricing import (
    _markup_con_contexto,
    _markup_sell_in_out_seguro,
    _resolve_pricing_context,
    _sell_in_out_batch,
    enriquecer_markup_por_promo,
    markup_de_oferta_live,
    markup_para_precio_con_sell_in_out,
    resolver_contexto_promos,
)
from app.services.ml_promotions_service import (
    derivar_application_status,
    fetch_item_promotions,
    fetch_promotion_items,
    fetch_promotions,
)
from app.services.ml_promotions_hay_mejores import (
    descartar_hay_mejores_ofertas,
    descartar_hay_mejores_sugerencias_bulk,
    set_hay_mejores_excluido,
    set_hay_mejores_excluido_bulk,
)
from app.services.ml_hay_mejores_criterios_service import (
    PERMISO_AUTO_APLICACION,
    CriteriosView,
    count_auto_aplicacion_on,
    get_criterios,
    upsert_criterios,
    upsert_criterios_bulk,
)
from app.services.ml_promotions_write_service import enroll_one_item, remove_one_item
from app.services.ml_publication_status_service import GONE, NEVER_EXISTED, NO_ML_DATA, fetch_publication_status_by_mla
from app.services.ml_webhook_client import ml_webhook_client
from app.services.permisos_service import PermisosService
from app.services import promo_price_recompute
from app.services.promo_write_confirmation import advertencias_de_escritura
from app.utils.async_bridge import resolve_maybe_async

logger = get_logger(__name__)

router = APIRouter(prefix="/promociones", tags=["ML Seller Promotions"])


# ── Schemas ──────────────────────────────────────────────────────


class PromotionItem(BaseModel):
    """Una fila de ml_promotions."""

    promotion_id: str
    promotion_type: Optional[str] = None
    sub_type: Optional[str] = None
    status: Optional[str] = None
    name: Optional[str] = None
    start_date: Optional[Any] = None
    finish_date: Optional[Any] = None
    deadline_date: Optional[Any] = None
    payload: Dict[str, Any] = {}
    updated_at: Optional[Any] = None

    model_config = ConfigDict(from_attributes=True)


class PromotionsList(BaseModel):
    """Respuesta del listado de promociones."""

    count: int
    promotions: List[PromotionItem]

    model_config = ConfigDict(from_attributes=True)


class EscrituraNoAplicada(BaseModel):
    """Our latest enroll/remove of a promo that ML accepted but did not apply, as checked against the
    mirror after the follow-up refresh (`promo_write_confirmation`)."""

    accion: Literal["enroll", "remove"]
    fecha: datetime
    usuario: Optional[str] = None
    """Who asked for it: the user's `nombre`; `#<id>` when that user row is gone; None for a system write."""
    mirror_status: Optional[str] = None
    """Mirror status when it was checked; None when the mirror had no row for it."""


class EscrituraNoAplicadaSinPromo(EscrituraNoAplicada):
    """A not-applied enroll whose promo the panel does not show (gone from the mirror, or finished)."""

    promotion_id: str


class ItemPromotion(BaseModel):
    """Una fila de ml_item_promotions."""

    mla: str
    promotion_id: str
    promotion_type: Optional[str] = None
    sub_type: Optional[str] = None
    status: Optional[str] = None
    name: Optional[str] = None
    """Human-readable promo name. Resolved server-side by `fetch_item_promotions`
    from the `ml_promotions` catalog (`COALESCE(catalog.name, payload.name,
    promotion_type)`); the FE shows it instead of the cryptic promotion_type.
    Without this field the value is silently dropped from the response and the
    panel falls back to the type — the exact regression this field fixes."""
    original_price: Optional[float] = None
    price: Optional[float] = None
    min_discounted_price: Optional[float] = None
    max_discounted_price: Optional[float] = None
    suggested_discounted_price: Optional[float] = None
    payload: Dict[str, Any] = {}
    updated_at: Optional[Any] = None
    start_date: Optional[str] = None
    finish_date: Optional[str] = None
    application_status: Optional[str] = None
    """Derived (never stored): `'active'` for the `started` promo with the
    minimum price on this item (ties -> all tied are `'active'`; null price
    -> `'active'`), `'programmed'` for other `started` promos, `None` for
    `candidate` (not applied). Only meaningful on
    `GET /promociones/item/{mla_id}`; see `derivar_application_status`."""
    nuestro_markup: Optional[float] = None
    """Seller's markup percentage on the promo's effective revenue
    (effective discounted price + ML co-funding when applicable). Computed
    server-side; None when cost/publication is unresolvable. Only populated
    on `GET /promociones/item/{mla_id}` (per-item read); absent/None on the
    per-promotion listing (`GET /promociones/{promotion_id}/items`)."""
    markup_sell_in_out: Optional[float] = None
    """The same promo net as `nuestro_markup` with the product's sell in / sell out today (the
    Precios tab rule: with sell in + sell out when there is sell out, else with sell in only), an
    extra figure for the panel. None when the product has neither. Only on
    `GET /promociones/item/{mla_id}`; `nuestro_markup` keeps ranking the offers."""
    sell_out_estado: Optional[str] = None
    """With "Costos TP" on, a TP store publication: "ok", "sin_sell_out" or "pendiente", so a missing
    `markup_sell_in_out` says why. None otherwise."""
    escritura_no_aplicada: Optional[EscrituraNoAplicada] = None
    """Set only when our latest write on this promo was confirmed NOT applied by ML and the row still says
    so (an enroll not started/pending, a remove still started). Only on `GET /promociones/item/{mla_id}`."""

    model_config = ConfigDict(from_attributes=True)


class PromotionItemsList(BaseModel):
    """Respuesta del listado de items de una promoción."""

    count: int
    items: List[ItemPromotion]

    model_config = ConfigDict(from_attributes=True)


class ItemPromotionsList(BaseModel):
    """Respuesta de las promociones de un item puntual."""

    mla: str
    count: int
    promotions: List[ItemPromotion]
    # Why ML is NOT asked about this publication's promotions (it is not active: paused, under
    # review, inactive, closed, gone). `None` = active or not in the store yet. The panel shows the
    # mirror read-only with this reason and skips the refresh pull. Spanish, ready to display.
    motivo_sin_actualizacion: Optional[str] = None
    # Not-applied enrolls whose promo is not among `promotions`, so the panel can warn with no row to badge.
    escrituras_no_aplicadas_sin_promo: List[EscrituraNoAplicadaSinPromo] = []
    # R-AUTO enroll failed while Auto was ON: same suggestion as Auto OFF + this ready-to-show text.
    auto_fail_message: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class ConfirmacionML(BaseModel):
    """Whether ML agrees an item has NO active promotions. Asked by the
    panel only after it rendered an EMPTY mirror, off the mirror read's
    critical path (`GET /promociones/item/{mla}/confirmacion-ml`)."""

    sin_promos_confirmado: bool
    """True only when the live proxy answered and reports zero active
    (candidate|started|pending) promos. Any failure, timeout or odd payload
    is False: we could not confirm, so the panel must not say "no promos"."""
    promos_en_ml: Optional[int] = None
    """Active promos the live proxy reports; None when it could not be read."""

    model_config = ConfigDict(from_attributes=True)


class MarkupParaPrecioResponse(BaseModel):
    """Respuesta del markup para un precio candidato de un MLA."""

    price: float
    nuestro_markup: Optional[float] = None
    """Seller markup percentage for `price`, computed with the SAME chain
    as `nuestro_markup` on `GET /promociones/item/{mla_id}` (no
    co-funding — plain-price markup). None when cost/publication is
    unresolvable."""
    markup_sell_in_out: Optional[float] = None
    """`nuestro_markup`'s net with the product's sell in / sell out today (same rule as the
    promo field). None when the product has neither."""
    sell_out_estado: Optional[str] = None
    """As the promo field: only with "Costos TP" on, for a TP store publication."""

    model_config = ConfigDict(from_attributes=True)


# ── Write schemas (PR2) ──────────────────────────────────────────


class EnrollRequest(BaseModel):
    """Body del POST de inscripción a una promoción."""

    promotion_id: str
    promotion_type: str
    deal_price: Optional[float] = None
    top_deal_price: Optional[float] = None
    precio_visto: Optional[float] = None
    """Price the operator SAW and confirmed. Required for the ML-priced
    types (SMART / PRE_NEGOTIATED / PRICE_MATCHING): if ML's live offer is
    no longer at this price (to the cent) nothing is sent and the endpoint
    answers 409 with the new price and markup."""
    markup_visto: Optional[float] = None
    """Markup the operator saw. Audit only (logged with a 409)."""
    stock: Optional[StrictInt] = None
    """LIGHTNING only, required: units to reserve, within the live entry's
    `stock: {min, max}`."""


class EnrollResult(BaseModel):
    """Resultado de un enroll. Expresa "enviado", NO "confirmado-inscripto":
    ml_item_promotions es la fuente de verdad; un 201 puede seguir
    mostrando `candidate` en una lectura inmediata (~2s) sin que eso sea
    una falla."""

    submitted: bool
    status: Literal[
        "submitted",
        "reconciled_applied",
        "reconciled_not_applied",
        "ambiguous",
        "disabled",
        "rejected_out_of_range",
        "rejected_unsupported_type",
        "rejected_by_proxy",
        "rejected_read_unavailable",
        "rejected_promotion_not_found",
        "rejected_price_unresolved",
        "rejected_stock_unresolved",
        "rejected_stock_out_of_range",
        "rejected_promotion_ambiguous",
    ]
    price: Optional[float] = None
    status_code: Optional[int] = None
    detail: Optional[Any] = None
    reconciled_row: Optional[Dict[str, Any]] = None
    offer_id: Optional[str] = None
    """SMART-only: the authoritative new offer_id ("OFFER-MLA...-N")
    returned by ML in the 201 response. None for SELLER_CAMPAIGN/DEAL
    (which have no offer_id concept) or when not yet submitted."""
    precio_confirmado: Optional[float] = None
    """ML-priced types: the price the operator confirmed (= live price
    at POST time, enforced by the pre-apply guard)."""
    precio_aplicado: Optional[float] = None
    """ML-priced types: the `price` ML returned in its 201 body."""
    precio_difiere: Optional[bool] = None
    """True = ML applied a price different from the confirmed one (the
    panel shows a red alert with "Quitar promo"). False = verified equal.
    None = not verifiable (ML returned no price, or not applicable)."""
    markup_aplicado: Optional[float] = None
    """Markup at `precio_aplicado`, only computed when `precio_difiere`."""

    model_config = ConfigDict(from_attributes=True)


class RefreshResult(BaseModel):
    """Resultado de un refresh de promociones de un item. Expresa
    únicamente si el reconcile fue disparado con éxito (`ok`); nunca
    afirma el estado final de la promo — `ml_item_promotions` (leído por
    el panel) sigue siendo la fuente de verdad."""

    ok: bool
    # WHY it failed, in words the operator can act on. `None` on success.
    # Without it the panel could only say "no se pudo", which is true and
    # useless: a proxy 502, an expired token and a timeout all looked the
    # same on screen while the real reason sat in a server log.
    motivo: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class RemoveResult(BaseModel):
    """Resultado de un remove. Mismo contrato de estados que EnrollResult
    (sin `price`, no aplica a una remoción)."""

    submitted: bool
    status: Literal[
        "submitted",
        "reconciled_applied",
        "reconciled_not_applied",
        "ambiguous",
        "disabled",
        "rejected_unsupported_type",
        "rejected_by_proxy",
    ]
    status_code: Optional[int] = None
    detail: Optional[Any] = None
    reconciled_row: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(from_attributes=True)


# ── Catalog-competition schemas (slice C2) ───────────────────────


class CatalogCompetitorPrice(BaseModel):
    """One competitor undercutting our price, same bucket, ARS-normalized
    (design #1210 section 3.6). `markup` is the seller markup THAT price
    would give us — computed server-side (product decision #8), never
    recomputed in the frontend. `markup_sell_in_out` is the same companion
    figure as the promos panel (today's sell in / sell out on that price)."""

    seller_id: Optional[Any] = None
    item_id: Optional[str] = None
    seller_nickname: Optional[str] = None
    price: Optional[float] = None
    currency_id: Optional[str] = None
    price_ars: Optional[float] = None
    listing_type_id: Optional[str] = None
    listing_label: Optional[str] = None
    markup: Optional[float] = None
    markup_sell_in_out: Optional[float] = None
    shipping_free: Optional[bool] = None
    # From catalogCompetition `shipping_badges` containing FULL; None = sin dato.
    is_full: Optional[bool] = None
    # From webhook GET /users/{seller_id} at refresh (unique sellers in batch).
    reputation_level: Optional[str] = None
    power_seller_status: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class CatalogCompetitionSnapshot(BaseModel):
    """Response for both the read and the refresh endpoint: the latest
    persisted `ml_catalog_competition` row for one MLA, or the `never`
    sentinel when no snapshot exists yet.

    `fetch_status='never'` is returned with HTTP 200, NEVER a 404 — a 404
    would make "never consulted" indistinguishable from a routing bug
    (design #1210 section 4).
    """

    mla: str
    fetch_status: Literal["never", "ok", "not_catalog", "error"]
    fecha_consulta: Optional[Any] = None
    our_price: Optional[float] = None
    our_currency_id: Optional[str] = None
    competitor_count: Optional[int] = None
    """Total raw competitor count from the fetch, INCLUDING different-bucket
    ones that are hidden from `undercutting` — lets the UI say "N
    competitors in other formats, hidden" (product decision #6)."""
    undercutting: List[CatalogCompetitorPrice] = []
    """Same-bucket AND strictly cheaper only (Productos tree / legacy panel)."""
    same_bucket: List[CatalogCompetitorPrice] = []
    """Full same-bucket ranking (any price), sorted cheapest-first — publication
    panel Ver competencia column 2. Does not replace `undercutting`."""
    error_detail: Optional[str] = None
    ml_blocked_since: Optional[datetime] = None
    """Set while MercadoLibre blocks the competitor list (403 PolicyAgent): when it started.
    The snapshot is then the last `ok` one, when there is any."""
    source: Literal[SOURCE_ITEMS_API, SOURCE_SIDE_PANEL, SOURCE_PRICE_TO_WIN] = SOURCE_ITEMS_API
    """`items_api` / `side_panel`: the full competitor list. `price_to_win`: BASE data while ML
    blocks the list: no ranking, only `winner`, `ptw_status` and `price_to_win_ars`."""
    ptw_status: Optional[str] = None
    """price_to_win v2 status of our listing: competing, winning, sharing_first_place, listed."""
    price_to_win_ars: Optional[float] = None
    """The price ML says takes the buy box (it also weighs shipping and installments)."""
    c2_eligible: Optional[bool] = None
    """`side_panel` only: whether this list may decide C2 / Auto-aplicación (it passed the check against ML's base
    winner and no newer attempt of the catalog was rejected). False: shown for information only. None for ML's
    own snapshots."""
    winner: Optional[CatalogCompetitorPrice] = None
    """The buy-box winner, BASE data only."""

    model_config = ConfigDict(from_attributes=True)


def _to_competitor_price(competitor: Dict[str, Any]) -> CatalogCompetitorPrice:
    """Whitelist a stored competitor dict down to the response model.

    The stored dicts carry working fields the API does not expose
    (`bucket_key`, `same_bucket`, `is_cheaper_than_us`,
    `currency_unconvertible`, `installments`). Splatting them in relies on
    Pydantic's default `extra='ignore'`, which makes the endpoint's
    behaviour depend on a global setting nothing here controls. Selecting
    the declared fields keeps the response contract ours rather than the
    ML payload's — the same discipline `_bounded_str` applies on the way
    in.
    """
    return CatalogCompetitorPrice(**{key: competitor.get(key) for key in CatalogCompetitorPrice.model_fields})


def _enrich_competitors_markup_sell_in_out(
    db: Session, mla: str, competitors: List[CatalogCompetitorPrice], costos_tp: Optional[CostosTp] = None
) -> None:
    """Overwrite each competitor's `markup_sell_in_out` with TODAY's sell in /
    sell out companion (same basis as the promos panel next to this ranking).

    Stored snapshot values can be stale vs the panel's live enrich; resolving
    context + batch once per MLA keeps the GET cheap. Mutates in place.
    Never raises: leaves prior values alone when context cannot resolve.

    The stored `markup` is over the costo SI. With "Costos TP" on, a TP store
    publication's is computed here over its Costo TP, and none is shown when it
    cannot be, its store unread included (never the stored one under the tick).
    """
    if not competitors:
        return
    sobre_tp = False
    if costos_tp is not None:
        try:
            with db.begin_nested():  # a failed read leaves the request session usable
                sobre_tp = mla in tp_store_items(db, [mla], costos_tp)
        except SQLAlchemyError:
            logger.exception("Costos TP: the store of %s could not be read", mla)
            for competitor in competitors:
                competitor.markup = competitor.markup_sell_in_out = None
            return
    context = _resolve_pricing_context(db, mla, costos_tp if sobre_tp else None)
    if sobre_tp:
        for competitor in competitors:
            price = competitor.price_ars if competitor.price_ars is not None else competitor.price
            competitor.markup = (
                None if context is None or price is None else _markup_con_contexto(db, context, float(price), mla=mla)
            )
            competitor.markup_sell_in_out = None
    if context is None:
        return
    batch = _sell_in_out_batch(db, context, mla)
    for competitor in competitors:
        if competitor.markup is None:
            competitor.markup_sell_in_out = None
            continue
        price = competitor.price_ars if competitor.price_ars is not None else competitor.price
        if price is None:
            competitor.markup_sell_in_out = None
            continue
        competitor.markup_sell_in_out = _markup_sell_in_out_seguro(db, context, batch, float(price), mla)


def _snapshot_to_response(
    mla: str, row: Optional[Any], db: Optional[Session] = None, costos_tp: Optional[CostosTp] = None
) -> CatalogCompetitionSnapshot:
    """Shared row -> response mapping for both the read and refresh
    endpoints, so they can never drift on how `never` / `undercutting`
    are derived. When `db` is provided, competitor `markup_sell_in_out`
    is refreshed to today's sell in / sell out (promos-panel basis)."""
    if row is None:
        return CatalogCompetitionSnapshot(mla=mla, fetch_status="never")
    if es_base(row):
        return _base_snapshot_response(mla, row)
    undercutting = [_to_competitor_price(c) for c in undercutting_competitors(row)]
    same_bucket = [_to_competitor_price(c) for c in same_bucket_competitors(row)]
    if db is not None:
        # Deduplicate by object identity across the two lists: same dict can
        # appear in both undercutting and same_bucket as separate models.
        _enrich_competitors_markup_sell_in_out(db, mla, undercutting + same_bucket, costos_tp)
    return CatalogCompetitionSnapshot(
        mla=mla,
        fetch_status=row.fetch_status,
        fecha_consulta=row.fecha_consulta,
        our_price=float(row.our_price) if row.our_price is not None else None,
        our_currency_id=row.our_currency_id,
        competitor_count=row.competitor_count,
        undercutting=undercutting,
        same_bucket=same_bucket,
        error_detail=row.error_detail,
        source=getattr(row, "source", None) or SOURCE_ITEMS_API,
        c2_eligible=(getattr(row, "c2_eligible", None) is True) if row.source == SOURCE_SIDE_PANEL else None,
    )


def _base_snapshot_response(mla: str, row: Any) -> CatalogCompetitionSnapshot:
    """BASE snapshot (price_to_win + buy-box winner): no ranking to show, only who wins and at what price."""
    winner = next((c for c in (row.competitors or []) if isinstance(c, dict) and c.get("is_winner")), None)
    return CatalogCompetitionSnapshot(
        mla=mla,
        fetch_status=row.fetch_status,
        fecha_consulta=row.fecha_consulta,
        our_price=float(row.our_price) if row.our_price is not None else None,
        our_currency_id=row.our_currency_id,
        competitor_count=row.competitor_count,
        error_detail=row.error_detail,
        source=row.source,
        ptw_status=row.ptw_status,
        price_to_win_ars=float(row.price_to_win_ars) if row.price_to_win_ars is not None else None,
        winner=_to_competitor_price(winner) if winner is not None else None,
    )


def _competencia_response(
    db: Session, mla: str, latest: Optional[Any], costos_tp: Optional[CostosTp] = None
) -> CatalogCompetitionSnapshot:
    """Response for the read and refresh endpoints. An error row is replaced by the last good
    snapshot when there is one (`obtener_ultimo_snapshot_ok`). That is also what C2 reads, except
    for a side-panel list that is not `c2_eligible`: the panel shows it (flagged `c2_eligible=false`,
    for information only) while C2 decides on ML's newest `ok` row (`obtener_snapshot_c2`). A
    `not_catalog` row is a fact about the listing and is shown as is; C2 is inert on it too
    (`obtener_snapshot_c2`). While MercadoLibre blocks the competitor
    list, the block date is attached too."""
    shown = latest
    if latest is None or latest.fetch_status == "error":
        shown = obtener_ultimo_snapshot_ok(db, mla) or latest
    response = _snapshot_to_response(mla, shown, db=db, costos_tp=costos_tp)
    block = ml_block.current(db)
    if block is not None:
        response.ml_blocked_since = block.since
    return response


# ── Write outcome -> HTTP status mapping ─────────────────────────
#
# Definitive rejections (kill-switch, validation, unresolved price,
# unreachable live read, proxy 4xx) are NEVER a plain 200 — the request
# was not fulfilled. `ambiguous` (write submitted, outcome genuinely
# unknown) is 202 Accepted, not 200/500. `reconciled_*` and `submitted`
# are 200 — the write was attempted/confirmed, informational body.
_WRITE_STATUS_TO_HTTP = {
    "disabled": status.HTTP_403_FORBIDDEN,
    "rejected_out_of_range": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rejected_unsupported_type": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rejected_price_unresolved": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rejected_promotion_not_found": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rejected_read_unavailable": status.HTTP_503_SERVICE_UNAVAILABLE,
    "rejected_by_proxy": status.HTTP_422_UNPROCESSABLE_CONTENT,
    # Pre-apply guard for ML-priced offers (incident 2026-10-05).
    "rejected_price_unconfirmed": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rejected_not_candidate": status.HTTP_409_CONFLICT,
    "rejected_price_changed": status.HTTP_409_CONFLICT,
    # LIGHTNING (ofertas relámpago).
    "rejected_stock_unresolved": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rejected_stock_out_of_range": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rejected_promotion_ambiguous": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rejected_started_not_removable": status.HTTP_409_CONFLICT,
    "rejected_not_removable": status.HTTP_409_CONFLICT,
}


# ── Permission helpers ───────────────────────────────────────────


def require_promos_read():
    """Dependency: requiere permiso promos.ver."""

    def _check(
        current_user: Usuario = Depends(get_current_user),
        db=Depends(get_db),
    ) -> Usuario:
        permisos_service = PermisosService(db)
        if not permisos_service.tiene_permiso(current_user, "promos.ver"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permiso: promos.ver",
            )
        return current_user

    return _check


def require_promos_write():
    """Dependency: requiere permiso promos.escribir (independiente de
    promos.ver — un usuario puede leer sin poder escribir)."""

    def _check(
        current_user: Usuario = Depends(get_current_user),
        db=Depends(get_db),
    ) -> Usuario:
        permisos_service = PermisosService(db)
        if not permisos_service.tiene_permiso(current_user, "promos.escribir"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permiso: promos.escribir",
            )
        return current_user

    return _check


def _raise_if_write_rejected(outcome: Dict[str, Any]) -> None:
    """Maps a definitive write-service rejection status to the matching
    HTTP error (see `_WRITE_STATUS_TO_HTTP`).

    Statuses not in that map (submitted, reconciled_*, ambiguous) are NOT
    request-validation failures — the write was attempted/confirmed, and
    the caller handles their HTTP status separately (200 vs 202 Accepted
    for `ambiguous`).
    """
    http_status = _WRITE_STATUS_TO_HTTP.get(outcome["status"])
    if http_status is not None:
        raise HTTPException(status_code=http_status, detail=outcome.get("detail") or outcome["status"])


# ── Endpoints ────────────────────────────────────────────────────


@router.get("", response_model=PromotionsList)
def listar_promociones(
    current_user: Usuario = Depends(require_promos_read()),
) -> PromotionsList:
    """
    Lista las promociones del vendedor desde ml_promotions (tabla mlwebhook).
    Requiere permiso: promos.ver
    """
    try:
        promotions = fetch_promotions()
        return PromotionsList(count=len(promotions), promotions=promotions)
    except RuntimeError as e:
        logger.error("ML_WEBHOOK_DB_URL not configured: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Base de datos mlwebhook no disponible",
        )
    except Exception as e:
        logger.error("Error querying ml_promotions: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al consultar promociones",
        )


# Only ACTIVE publications are queried against ML for promotions (owner decision). Reasons are shown
# to the operator as-is, so they say what to wait for.
_MOTIVO_POR_ESTADO = {
    "paused": "Publicación pausada: las promos se actualizan cuando se reactive",
    "under_review": "Publicación en revisión: las promos se actualizan cuando vuelva a estar activa",
    "inactive": "Publicación inactiva: las promos se actualizan cuando se reactive",
    "closed": "Publicación cerrada: no se consultan promociones en ML",
}


def motivo_sin_consulta_ml(db: Session, mla_id: str) -> Optional[str]:
    """Why ML must NOT be asked about `mla_id`'s promotions, from the ML publications store
    (`ml_items`); `None` when it may be (active, or not in the store yet / status unknown).

    Reads the SAME field as the publication status chip (`fetch_publication_status_by_mla`), so the
    banner and the chip can never disagree. FAIL-OPEN: a store read that fails returns `None`, so
    today's behaviour is kept — the store being unreachable must not disable the refresh button."""
    found = fetch_publication_status_by_mla(db, [mla_id]).get(mla_id)
    if found is None or found.status in (NO_ML_DATA, "active"):
        return None
    if found.status == NEVER_EXISTED:
        return "La publicación no existe en ML: no se consultan promociones"
    if found.status == GONE:
        return "Publicación dada de baja en ML: no se consultan promociones"
    return _MOTIVO_POR_ESTADO.get(
        found.status, f"Publicación en estado {found.status}: solo se consultan promociones de publicaciones activas"
    )


_ESTADOS_ACTIVOS_LIVE = {"candidate", "started", "pending"}

# Short on purpose: this read sits behind a panel the operator is looking at.
CONFIRMACION_ML_TIMEOUT_SECONDS = 2.5


@router.get("/item/{mla_id}/confirmacion-ml", response_model=ConfirmacionML)
def confirmar_sin_promos_con_ml(
    mla_id: str,
    current_user: Usuario = Depends(require_promos_read()),
    db: Session = Depends(get_db),
) -> ConfirmacionML:
    """
    ¿ML confirma que el item NO tiene promociones activas? El panel lo pide
    sólo DESPUÉS de mostrar un espejo vacío, fuera del camino crítico de
    `GET /promociones/item/{mla}` (que sólo lee el espejo).

    Incidente 2026-10-05: el espejo no tenía filas para MLA2385168136
    mientras el proxy live devolvía 9 promos; "Sin promociones habilitadas"
    hubiera sido una afirmación falsa.

    NUNCA lanza: cualquier error, timeout (~2.5s) o payload raro devuelve
    200 con `sin_promos_confirmado=false` (no se pudo confirmar). Lectura
    pura, sin escrituras en ML. Requiere permiso: promos.ver
    """
    if motivo_sin_consulta_ml(db, mla_id):
        # Not active: ML is not asked about it. "Not confirmed" is the honest answer.
        return ConfirmacionML(sin_promos_confirmado=False, promos_en_ml=None)
    try:
        live = resolve_maybe_async(
            ml_webhook_client.get_item_promotions(mla_id, timeout=CONFIRMACION_ML_TIMEOUT_SECONDS)
        )
        if not isinstance(live, list):
            logger.warning("ML confirmation for %s unavailable: live read failed", mla_id)
            return ConfirmacionML(sin_promos_confirmado=False, promos_en_ml=None)
        activas = sum(1 for p in live if isinstance(p, dict) and p.get("status") in _ESTADOS_ACTIVOS_LIVE)
    except Exception as e:
        logger.warning("ML confirmation for %s unavailable: %s", mla_id, e, exc_info=True)
        return ConfirmacionML(sin_promos_confirmado=False, promos_en_ml=None)

    if activas:
        logger.warning("ML reports %d active promos for %s", activas, mla_id)
    return ConfirmacionML(sin_promos_confirmado=activas == 0, promos_en_ml=activas)


def _marcar_escrituras_no_aplicadas(db: Session, mla_id: str, promotions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Sets `escritura_no_aplicada` on the shown rows and returns the panel-level list. FAIL-OPEN: a failing
    read is logged and shows no warning; the promotions themselves must still load."""
    try:
        por_promo, sin_promo = advertencias_de_escritura(db, mla_id, promotions)
    except Exception as e:  # noqa: BLE001 -- warnings are an extra; the panel must not fail with them
        logger.warning("Write confirmations for %s unavailable: %s", mla_id, e, exc_info=True)
        try:
            db.rollback()  # leave the request session usable after a failed statement
        except Exception:  # noqa: BLE001
            logger.debug("rollback after a failed write-confirmation read failed", exc_info=True)
        return []
    for promo in promotions:
        promo["escritura_no_aplicada"] = por_promo.get(promo.get("promotion_id"))
    return sin_promo


@router.get("/item/{mla_id}", response_model=ItemPromotionsList)
def obtener_promociones_item(
    mla_id: str,
    current_user: Usuario = Depends(require_promos_read()),
    db: Session = Depends(get_db),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> ItemPromotionsList:
    """
    Lista las promociones aplicables a un item desde ml_item_promotions
    (fuente de verdad del estado final: candidate|started|finished), con el
    markup del vendedor ("nuestro_markup") calculado server-side sobre la
    revenue efectiva de cada promo (ver `enriquecer_markup_por_promo`).
    Requiere permiso: promos.ver
    """
    try:
        # active_only: the backfilled table is upsert-only (no stale cleanup), so
        # finished promos can linger — show only candidate|started as real options.
        promotions = fetch_item_promotions(mla_id, active_only=True)
        # A single item can be legitimately `started` (enrolled) in MULTIPLE
        # promos at once: ML applies only the lowest-price one and leaves
        # the rest programmed (scheduled). ML's API does not distinguish
        # active from programmed (both show `started`), so it must be
        # derived here.
        promotions = derivar_application_status(promotions)
        # With "Costos TP" the TP store's promos are priced over the Costo TP, as the publication's header.
        contexto = {} if costos_tp is None else {"context": resolver_contexto_promos(db, mla_id, tp=costos_tp)}
        promotions = enriquecer_markup_por_promo(db, mla_id, promotions, sell_in_out=True, **contexto)
        motivo = motivo_sin_consulta_ml(db, mla_id)
        # Optional UI hint: fail-open so a bad audit/flag read never 500s a healthy promotions list.
        auto_fail_message = None
        try:
            promo_row = db.query(MlItemSellerPromotions).filter(MlItemSellerPromotions.item_id == mla_id).one_or_none()
            if promo_row is not None and bool(promo_row.hay_mejores_ofertas):
                auto_fail_message = latest_auto_fail_message(db, mla_id)
        except Exception:
            logger.warning("hay_mejores auto_fail_message enrich failed for %s", mla_id, exc_info=True)
            try:
                db.rollback()  # leave the request session usable for later enrichers
            except Exception:
                logger.debug("rollback after auto_fail_message enrich failed", exc_info=True)
            auto_fail_message = None
        # Last: on failure it rolls the request session back, so nothing may read through it afterwards.
        sin_promo = _marcar_escrituras_no_aplicadas(db, mla_id, promotions)
        return ItemPromotionsList(
            mla=mla_id,
            count=len(promotions),
            promotions=promotions,
            motivo_sin_actualizacion=motivo,
            escrituras_no_aplicadas_sin_promo=sin_promo,
            auto_fail_message=auto_fail_message,
        )
    except RuntimeError as e:
        logger.error("ML_WEBHOOK_DB_URL not configured: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Base de datos mlwebhook no disponible",
        )
    except Exception as e:
        logger.error("Error querying ml_item_promotions for %s: %s", mla_id, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al consultar promociones del item",
        )


@router.get("/item/{mla_id}/markup", response_model=MarkupParaPrecioResponse)
def obtener_markup_para_precio(
    mla_id: str,
    price: float = Query(..., gt=0, description="Precio candidato (debe ser > 0)"),
    current_user: Usuario = Depends(require_promos_read()),
    db=Depends(get_db),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> MarkupParaPrecioResponse:
    """
    Devuelve el markup del vendedor para un precio candidato de un MLA,
    reutilizando la misma cadena de cálculo que `nuestro_markup` (ver
    `markup_para_precio`). Usado por el input de precio manual de
    SELLER_CAMPAIGN/DEAL en el frontend. Requiere permiso: promos.ver
    """
    contexto = {} if costos_tp is None else {"context": resolver_contexto_promos(db, mla_id, tp=costos_tp)}
    markups = markup_para_precio_con_sell_in_out(db, mla_id, price, **contexto)
    return MarkupParaPrecioResponse(
        price=price,
        nuestro_markup=markups.nuestro_markup,
        markup_sell_in_out=markups.markup_sell_in_out,
        sell_out_estado=markups.sell_out_estado,
    )


@router.get("/{promotion_id}/items", response_model=PromotionItemsList)
def listar_items_de_promocion(
    promotion_id: str,
    promotion_type: str = Query(..., description="Tipo de promoción (requerido)"),
    current_user: Usuario = Depends(require_promos_read()),
) -> PromotionItemsList:
    """
    Lista los items de una promoción puntual desde ml_item_promotions.
    `promotion_type` es requerido (para PRICE_DISCOUNT, promotion_id ==
    promotion_type).
    Requiere permiso: promos.ver
    """
    try:
        items = fetch_promotion_items(promotion_id, promotion_type)
        return PromotionItemsList(count=len(items), items=items)
    except RuntimeError as e:
        logger.error("ML_WEBHOOK_DB_URL not configured: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Base de datos mlwebhook no disponible",
        )
    except Exception as e:
        logger.error("Error querying ml_item_promotions for promotion %s: %s", promotion_id, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al consultar items de la promoción",
        )


# ── Refresh endpoint (manual per-MLA promo-refresh button) ───────


@router.post("/item/{mla_id}/refresh", response_model=RefreshResult)
def refrescar_promociones_item(
    mla_id: str,
    current_user: Usuario = Depends(require_promos_read()),
    db: Session = Depends(get_db),
) -> RefreshResult:
    """
    Dispara un reconcile server-side (point-refresh) del espejo de
    promociones de un item puntual vía el proxy ml-webhook
    (`refresh_item_promotions` -> POST /api/promociones/item/{mla}/refresh,
    que corre `reconcile_item_promotions` de forma síncrona).

    Este endpoint SOLO dispara la reconciliación de lectura del espejo:
    NO escribe precios ni promociones en ML, y nunca afirma que una promo
    quedó aplicada — el estado sigue derivándose del espejo (ya
    refrescado) en `GET /promociones/item/{mla_id}`.

    FAIL-SOFT: `refresh_item_promotions` nunca lanza excepción — un proxy
    caído, un 4xx por la condición del ítem, un timeout o cualquier otro
    error se reflejan como `{ok: false, motivo: "..."}` con HTTP 200, nunca
    un 500.

    `motivo` es el POR QUÉ, en castellano y listo para mostrar. Sin él la
    pantalla sólo podía decir "no se pudo actualizar", y una publicación
    cerrada se leía igual que un proxy caído o un token vencido.

    SOLO publicaciones ACTIVAS (según el store `ml_items`): pausada, en revisión,
    inactiva, cerrada o dada de baja devuelven `{ok: false, motivo}` SIN llamar al
    proxy. Una publicación que el store aún no conoce se refresca como siempre.

    Requiere permiso: promos.ver. Es una LECTURA (reconcilia nuestro espejo
    desde ML, nunca escribe en ML), así que un usuario de solo lectura que
    abre el panel también ve datos frescos — antes estaba gateado por
    promos.escribir y esos usuarios veían el espejo sin actualizar
    (incidente 2026-10-05).
    """
    motivo = motivo_sin_consulta_ml(db, mla_id)
    if motivo:
        # Not active (per the store): ML is NOT asked. The mirror stays as it is.
        return RefreshResult(ok=False, motivo=motivo)
    outcome = resolve_maybe_async(ml_webhook_client.refresh_item_promotions(mla_id))
    return RefreshResult(ok=outcome.ok, motivo=outcome.motivo)


# ── Write endpoints (PR2) ────────────────────────────────────────


@router.post("/item/{mla_id}", response_model=EnrollResult)
def inscribir_item_en_promocion(
    mla_id: str,
    body: EnrollRequest,
    response: Response,
    current_user: Usuario = Depends(require_promos_write()),
    db=Depends(get_db),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> EnrollResult:
    """
    Inscribe un item en una promoción (SELLER_CAMPAIGN, DEAL, SMART o PRE_NEGOTIATED) vía el proxy
    ml-webhook. Gated por PROMOS_WRITE_ENABLED (kill-switch, chequeado en
    el servicio ANTES de cualquier llamada al proxy) y por el permiso
    promos.escribir.

    Devuelve un resultado de "enviado" (submitted), NO "confirmado
    inscripto": ml_item_promotions es la fuente de verdad; una lectura
    inmediata puede seguir mostrando `candidate` sin que eso sea una
    falla (ver EnrollResult).

    Tipos con precio fijado por ML (SMART / PRE_NEGOTIATED / PRICE_MATCHING):
    `precio_visto` es obligatorio. Si la oferta live ya no está a ese precio
    -> 409 con `{status: "rejected_price_changed", precio_visto,
    precio_actual, markup_actual, mensaje}` (markup con la misma cadena que
    el panel) y NADA se envía a ML. Si ya no es `candidate` -> 409 con un
    mensaje. Tras inscribir, el precio que devuelve ML se compara con el
    confirmado (`precio_difiere`, `markup_aplicado`).

    LIGHTNING (oferta relámpago): `deal_price` dentro de [min, max] y `stock`
    (obligatorio) dentro del rango live `stock: {min, max}`; si no -> 422.

    `costos_tp`: los markups que devuelve van sobre el Costo TP si la
    publicación es de la tienda TP; no cambia qué se envía a ML.

    Requiere permiso: promos.escribir
    """
    try:
        outcome = enroll_one_item(
            mla_id,
            body.promotion_id,
            body.promotion_type,
            deal_price=body.deal_price,
            top_deal_price=body.top_deal_price,
            precio_visto=body.precio_visto,
            markup_visto=body.markup_visto,
            usuario_id=current_user.id,
            stock=body.stock,
        )
    except RuntimeError as e:
        logger.error("ML_WEBHOOK_DB_URL not configured: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Base de datos mlwebhook no disponible",
        )

    # The raw live entry is internal: used only to price it here.
    live_promo = outcome.pop("live_promo", None)
    sobre = {} if costos_tp is None else {"tp": costos_tp}

    if outcome["status"] == "rejected_price_changed":
        markup_actual = markup_de_oferta_live(db, mla_id, body.promotion_type, live_promo or {}, **sobre)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "status": "rejected_price_changed",
                "mensaje": outcome.get("detail"),
                "precio_visto": outcome.get("precio_visto"),
                "precio_actual": outcome.get("precio_actual"),
                "markup_visto": body.markup_visto,
                "markup_actual": markup_actual,
            },
        )

    _raise_if_write_rejected(outcome)
    if outcome["status"] == "ambiguous":
        response.status_code = status.HTTP_202_ACCEPTED
    if outcome.get("precio_difiere") is True:
        outcome["markup_aplicado"] = markup_de_oferta_live(
            db, mla_id, body.promotion_type, live_promo or {}, price=outcome.get("precio_aplicado"), **sobre
        )
    return EnrollResult(**outcome)


class DescartarHayMejoresResult(BaseModel):
    mla: str
    descartado: bool
    model_config = ConfigDict(from_attributes=True)


@router.post("/item/{mla_id}/descartar-hay-mejores", response_model=DescartarHayMejoresResult)
def descartar_hay_mejores(
    mla_id: str,
    current_user: Usuario = Depends(require_promos_write()),
    db: Session = Depends(get_db),
) -> DescartarHayMejoresResult:
    """Clear hay-mejores flag; fingerprint blocks instant re-flag. Requires promos.escribir."""
    ok = descartar_hay_mejores_ofertas(db, mla_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Publicación sin datos de promociones")
    db.commit()
    return DescartarHayMejoresResult(mla=mla_id, descartado=True)


class HayMejoresExclusionBody(BaseModel):
    excluido: bool
    model_config = ConfigDict(extra="forbid")


class HayMejoresExclusionResult(BaseModel):
    mla: str
    excluido: bool
    model_config = ConfigDict(from_attributes=True)


class HayMejoresExclusionBulkResult(BaseModel):
    excluido: bool
    item_ids: List[str]
    count: int
    model_config = ConfigDict(from_attributes=True)


MlaIdPath = Annotated[str, Path(pattern=ml_pub_admin.ITEM_ID_PATTERN)]
MlaIdBody = Annotated[str, StringConstraints(pattern=ml_pub_admin.ITEM_ID_PATTERN)]


class HayMejoresExclusionBulkBody(BaseModel):
    excluido: bool
    item_ids: List[MlaIdBody]
    model_config = ConfigDict(extra="forbid")


@router.put("/item/{mla_id}/hay-mejores-exclusion", response_model=HayMejoresExclusionResult)
def put_hay_mejores_exclusion(
    mla_id: MlaIdPath,
    body: HayMejoresExclusionBody,
    current_user: Usuario = Depends(require_promos_write()),
    db: Session = Depends(get_db),
) -> HayMejoresExclusionResult:
    """Opt out of (or back into) hay_mejores permanently until the next voluntary change. Requires promos.escribir."""
    if not set_hay_mejores_excluido(db, mla_id, excluido=body.excluido):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Publicación no encontrada")
    db.commit()
    return HayMejoresExclusionResult(mla=mla_id, excluido=body.excluido)


@router.post("/hay-mejores-exclusion-bulk", response_model=HayMejoresExclusionBulkResult)
def post_hay_mejores_exclusion_bulk(
    body: HayMejoresExclusionBulkBody,
    current_user: Usuario = Depends(require_promos_write()),
    db: Session = Depends(get_db),
) -> HayMejoresExclusionBulkResult:
    """Bulk exclude/include for hay_mejores (batches of item ids from the view resolver). Requires promos.escribir."""
    if not body.item_ids:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="item_ids vacío")
    if len(body.item_ids) > 20:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Como máximo 20 publicaciones por request",
        )
    touched = set_hay_mejores_excluido_bulk(db, body.item_ids, excluido=body.excluido)
    db.commit()
    return HayMejoresExclusionBulkResult(excluido=body.excluido, item_ids=touched, count=len(touched))


# ── Criterios de aplicación (hay_mejores) ─────────────────────────


class HayMejoresCriteriosResponse(BaseModel):
    mla: str
    c1_activo: bool
    c1_markup_min: Optional[Decimal] = None
    c1_markup_max: Optional[Decimal] = None
    c2_activo: bool
    c2_solo_markup_positivo: bool
    auto_aplicacion: bool
    sellers_excluidos: List[str] = []
    exists: bool
    updated_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class HayMejoresCriteriosBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    c1_activo: bool = False
    c1_markup_min: Optional[Decimal] = None
    c1_markup_max: Optional[Decimal] = None
    c2_activo: bool = False
    c2_solo_markup_positivo: bool = True
    auto_aplicacion: bool = False
    sellers_excluidos: Optional[List[str]] = None


def _criterios_response(view: CriteriosView) -> HayMejoresCriteriosResponse:
    return HayMejoresCriteriosResponse(
        mla=view.item_id,
        c1_activo=view.c1_activo,
        c1_markup_min=view.c1_markup_min,
        c1_markup_max=view.c1_markup_max,
        c2_activo=view.c2_activo,
        c2_solo_markup_positivo=view.c2_solo_markup_positivo,
        auto_aplicacion=view.auto_aplicacion,
        sellers_excluidos=view.sellers_excluidos,
        exists=view.exists,
        updated_at=view.updated_at,
    )


@router.get("/item/{mla_id}/hay-mejores-criterios", response_model=HayMejoresCriteriosResponse)
def get_hay_mejores_criterios(
    mla_id: MlaIdPath,
    current_user: Usuario = Depends(require_promos_read()),
    db: Session = Depends(get_db),
) -> HayMejoresCriteriosResponse:
    """Per-MLA criterios (defaults when no row). Requires promos.ver."""
    return _criterios_response(get_criterios(db, mla_id))


@router.put("/item/{mla_id}/hay-mejores-criterios", response_model=HayMejoresCriteriosResponse)
def put_hay_mejores_criterios(
    mla_id: MlaIdPath,
    body: HayMejoresCriteriosBody,
    current_user: Usuario = Depends(require_promos_write()),
    db: Session = Depends(get_db),
) -> HayMejoresCriteriosResponse:
    """Upsert per-MLA criterios. Requires promos.escribir. Does not re-eval existing flags.

    Changing Auto-aplicación also needs ``promos.auto_aplicacion`` (manual override; no role grant).
    Without it the stored Auto value is left unchanged.
    """
    puede_auto = PermisosService(db).tiene_permiso(current_user, PERMISO_AUTO_APLICACION)
    try:
        view = upsert_criterios(
            db,
            mla_id,
            updated_by=getattr(current_user, "id", None),
            c1_activo=body.c1_activo,
            c1_markup_min=body.c1_markup_min,
            c1_markup_max=body.c1_markup_max,
            c2_activo=body.c2_activo,
            c2_solo_markup_positivo=body.c2_solo_markup_positivo,
            auto_aplicacion=body.auto_aplicacion,
            sellers_excluidos=body.sellers_excluidos,
            puede_cambiar_auto=puede_auto,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return _criterios_response(view)


class HayMejoresCriteriosBulkBody(HayMejoresCriteriosBody):
    """Same criterios fields as the per-MLA PUT, plus bulk scope + optional discard.

    ``auto_aplicacion=None`` (omit) leaves each MLA's Auto toggle unchanged — never silent mass-OFF.
    """

    item_ids: List[MlaIdBody]
    descartar_sugerencias: bool = False
    auto_aplicacion: Optional[bool] = None


class HayMejoresCriteriosBulkResult(BaseModel):
    item_ids: List[str]
    count: int
    descartadas: List[str] = []
    omitidas_auto_fail: List[str] = []
    auto_on_previas: int = 0
    model_config = ConfigDict(from_attributes=True)


@router.post("/hay-mejores-criterios-bulk", response_model=HayMejoresCriteriosBulkResult)
def post_hay_mejores_criterios_bulk(
    body: HayMejoresCriteriosBulkBody,
    current_user: Usuario = Depends(require_promos_write()),
    db: Session = Depends(get_db),
) -> HayMejoresCriteriosBulkResult:
    """Apply the same criterios to many MLAs (batches of ≤20). New runs only; optional discard skips Auto-fail.

    Changing Auto-aplicación needs ``promos.auto_aplicacion``; without it each MLA keeps its stored Auto value.
    """
    if not body.item_ids:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="item_ids vacío")
    if len(body.item_ids) > 20:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Como máximo 20 publicaciones por request",
        )
    puede_auto = PermisosService(db).tiene_permiso(current_user, PERMISO_AUTO_APLICACION)
    auto_on_previas = count_auto_aplicacion_on(db, body.item_ids)
    try:
        touched = upsert_criterios_bulk(
            db,
            body.item_ids,
            updated_by=getattr(current_user, "id", None),
            c1_activo=body.c1_activo,
            c1_markup_min=body.c1_markup_min,
            c1_markup_max=body.c1_markup_max,
            c2_activo=body.c2_activo,
            c2_solo_markup_positivo=body.c2_solo_markup_positivo,
            auto_aplicacion=body.auto_aplicacion,
            sellers_excluidos=body.sellers_excluidos,
            puede_cambiar_auto=puede_auto,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    descartadas: List[str] = []
    omitidas: List[str] = []
    if body.descartar_sugerencias and touched:
        descartadas, omitidas = descartar_hay_mejores_sugerencias_bulk(db, touched, skip_auto_fail=True)
    db.commit()
    return HayMejoresCriteriosBulkResult(
        item_ids=touched,
        count=len(touched),
        descartadas=descartadas,
        omitidas_auto_fail=omitidas,
        auto_on_previas=auto_on_previas,
    )


# ── Price recompute requested by ml-webhook (promo-ml-precio-inmediato T1) ──


MlaRecompute = Annotated[str, StringConstraints(pattern=r"^MLA\d+$")]


class RecomputePreciosBody(BaseModel):
    mlas: List[MlaRecompute] = Field(min_length=1, max_length=promo_price_recompute.MAX_MLAS_PER_REQUEST)
    model_config = ConfigDict(extra="forbid")


class RecomputePreciosResult(BaseModel):
    accepted: bool
    items_queued: int
    unknown_mlas: List[str]


def require_ml_ingest():
    """Dependency: requires `ml_ops.ingest`, held only by the ml-webhook bridge service user (the same
    permission as `POST /api/ml-ventas-ops/activity/ping`)."""

    def _check(
        current_user: Usuario = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> Usuario:
        if not PermisosService(db).tiene_permiso(current_user, "ml_ops.ingest"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No tienes permiso: ml_ops.ingest")
        return current_user

    return _check


@router.post(
    "/recompute-precios",
    response_model=RecomputePreciosResult,
    status_code=status.HTTP_202_ACCEPTED,
    responses={403: {"description": "Falta el permiso ml_ops.ingest"}},
)
def solicitar_recompute_precios(
    body: RecomputePreciosBody,
    current_user: Usuario = Depends(require_ml_ingest()),
    db: Session = Depends(get_db),
) -> RecomputePreciosResult:
    """Called by ml-webhook after it updates the promo mirror of these MLAs (a promo started, changed
    or ended in ML): queues their items for the `promo_price.recompute` worker handler, which runs the
    same `recompute_item` as the panel apply (last-write-wins vs manual, MIN across promos, frozen on
    end, kill switch). The price is not written in this request; 202 means queued.

    One queue row per item: MLAs of the same item and repeated calls collapse. At most 50 MLAs per
    request. MLAs with no publication in pricing are returned in `unknown_mlas` and queue nothing. The
    `sync_promo_prices` cron still catches anything this path misses."""
    result = promo_price_recompute.enqueue_mlas(db, body.mlas)
    db.commit()
    return RecomputePreciosResult(accepted=True, items_queued=result.items_queued, unknown_mlas=result.unknown_mlas)


@router.delete("/item/{mla_id}", response_model=RemoveResult)
def remover_item_de_promocion(
    mla_id: str,
    response: Response,
    promotion_type: str = Query(..., description="Tipo de promoción (requerido)"),
    promotion_id: str = Query(..., description="ID de la promoción (requerido)"),
    current_user: Usuario = Depends(require_promos_write()),
) -> RemoveResult:
    """
    Remueve un item de una promoción (SELLER_CAMPAIGN, DEAL, SMART o PRE_NEGOTIATED) vía el proxy
    ml-webhook. Mismo contrato de kill-switch/permisos que el enroll.

    LIGHTNING: solo mientras está `pending`; una ya iniciada -> 409 (ML no
    permite quitarla, hay que pausar la publicación).

    Requiere permiso: promos.escribir
    """
    try:
        outcome = remove_one_item(mla_id, promotion_type, promotion_id, usuario_id=current_user.id)
    except RuntimeError as e:
        logger.error("ML_WEBHOOK_DB_URL not configured: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Base de datos mlwebhook no disponible",
        )

    _raise_if_write_rejected(outcome)
    if outcome["status"] == "ambiguous":
        response.status_code = status.HTTP_202_ACCEPTED
    return RemoveResult(**outcome)


# ── Catalog-competition endpoints (slice C2) ─────────────────────


# The side panel's capture of ML's catalog sellers page (owner L54/L55). Bounded on purpose: the Pricing page relays
# what an extension read from a third-party page, so the body is the gate -- one catalog, a list no longer than any
# real sellers page, short strings, no field nobody asked for.
SIDE_PANEL_MAX_COMPETITORS = 200
SIDE_PANEL_CATALOG_ID = re.compile(r"^MLA\d{4,15}$")
MlaId = Annotated[str, StringConstraints(pattern=r"^MLA\d{6,15}$")]


class SidePanelCompetitor(BaseModel):
    """One seller of the `/p/{cpid}/s` list, as the side panel read it."""

    model_config = ConfigDict(extra="forbid")

    item_id: MlaId
    # ML gives it as a number; the page may read it as text.
    seller_id: Optional[Annotated[StrictInt, Field(ge=0)] | Annotated[str, StringConstraints(max_length=32)]] = None
    seller_nickname: Optional[Annotated[str, StringConstraints(max_length=120)]] = None
    # A seller at 0 is a misread price, not a free listing.
    price: Annotated[float, Field(strict=True, gt=0, le=1_000_000_000)]
    currency_id: Literal["ARS", "USD"] = "ARS"
    listing_type_id: Optional[Annotated[str, StringConstraints(max_length=40)]] = None
    listing_label: Optional[Annotated[str, StringConstraints(max_length=60)]] = None
    installments: Optional[Annotated[StrictInt, Field(ge=0, le=72)]] = None
    shipping_free: Optional[bool] = None
    is_full: Optional[bool] = None


class SidePanelCatalogCapture(BaseModel):
    """`POST /catalogo-competencia/side-panel`: one catalog's sellers list."""

    model_config = ConfigDict(extra="forbid")

    catalog_product_id: Annotated[str, StringConstraints(pattern=SIDE_PANEL_CATALOG_ID.pattern)]
    competitors: List[SidePanelCompetitor] = Field(min_length=1, max_length=SIDE_PANEL_MAX_COMPETITORS)

    @model_validator(mode="after")
    def _one_row_per_listing(self) -> "SidePanelCatalogCapture":
        # A list with the catalog's own id as a seller, or one listing twice, is a misread page (vpfdiseno).
        item_ids = [competitor.item_id for competitor in self.competitors]
        if self.catalog_product_id in item_ids:
            raise ValueError("the catalog id is not a seller's listing")
        if len(set(item_ids)) != len(item_ids):
            raise ValueError("a listing appears more than once")
        return self


class SidePanelCatalogSaved(BaseModel):
    catalog_product_id: str
    # The publications of ours in that catalog that got the snapshot; none when we do not sell in it.
    mlas: List[str]
    competitor_count: int
    # Whether the list may decide C2 / Auto-aplicación: false when ML's base had no winner price to check it
    # against (stored for display only).
    c2_eligible: bool


@router.post("/catalogo-competencia/side-panel", response_model=SidePanelCatalogSaved)
def guardar_competencia_catalogo_side_panel(
    raw_body: Dict[str, Any] = Body(..., description="SidePanelCatalogCapture"),
    current_user: Usuario = Depends(require_promos_write()),
    db: Session = Depends(get_db),
) -> SidePanelCatalogSaved:
    """
    Guarda la lista de vendedores de un catálogo que el side panel leyó de la página de ML (`/p/{cpid}/s`) y le
    pasó la pestaña de Pricing (owner L54/L55): una foto `ok` con `source='side_panel'` por cada publicación de
    catálogo activa nuestra en ese catálogo, armada como la lista de `/products/{cpid}/items` (buckets, precio en
    pesos, markups). Así, abrir la lista en el side panel amplía los datos base (price_to_win) de ese catálogo.

    Nunca llama a ML. Un catálogo en el que no vendemos no guarda nada (`mlas` vacío). Para C2 y la
    auto-aplicación vale la regla acordada (handoffs/catalogo-competencia-c-mapeo.md, regla 1, owner L55): la
    lista gana mientras sea más nueva que la base y tenga menos de 24 h, y solo si nos ubica en un tramo
    (`obtener_snapshot_c2`). El cuerpo está acotado
    (un catálogo, hasta 200 vendedores, campos conocidos): fuera de eso, 422 sin guardar nada.

    Rechaza la lista entera sin guardar nada si no puede ser la del catálogo: el id del catálogo (o de otro
    catálogo nuestro) como vendedor, una publicación repetida o un precio <= 0 (422), o el más barato a más de
    50% del ganador de la base de ML (409; queda la base).

    Requiere permiso: promos.escribir -- the list decides C2 / Auto-aplicación, which enroll promos at real prices.
    """
    # A field the page did not read stays absent ("no data"), not stored as false.
    # Validated here, after the permission check, so a rejected list of a known catalog (422) also puts that
    # catalog's earlier lists out of C2, like a 409 does (vpfdiseno r3).
    try:
        body = SidePanelCatalogCapture.model_validate(raw_body)
    except ValidationError as exc:
        catalogo = raw_body.get("catalog_product_id")
        if isinstance(catalogo, str) and SIDE_PANEL_CATALOG_ID.fullmatch(catalogo):
            invalidar_side_panel_catalogo(db, catalogo)
        raise RequestValidationError(exc.errors(include_url=False, include_context=False)) from exc
    competitors = [competitor.model_dump(exclude_none=True) for competitor in body.competitors]
    try:
        mlas, c2_eligible = guardar_competencia_side_panel(db, body.catalog_product_id, competitors)
    except SidePanelCaptureRejected as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return SidePanelCatalogSaved(
        catalog_product_id=body.catalog_product_id,
        mlas=mlas,
        competitor_count=len(competitors),
        c2_eligible=c2_eligible,
    )


SidePanelCount = Optional[Annotated[StrictInt, Field(ge=0, le=100_000)]]
# A stylesheet class name: lowercase words joined by - or _, no long digit run (an id or a price is not one).
SidePanelClass = Annotated[
    str, StringConstraints(pattern=r"^[a-z][a-z0-9]*(?:[-_]{1,2}[a-z0-9]+)+$", max_length=60)  # BEM: andes-card--flat
]


class SidePanelParseCounts(BaseModel):
    """What the reader found on the page, as counts only."""

    model_config = ConfigDict(extra="forbid")

    markers: SidePanelCount = None
    prices: SidePanelCount = None
    money_amounts: SidePanelCount = None
    unreadable: SidePanelCount = None
    missing: SidePanelCount = None
    item_inputs: SidePanelCount = None
    data_item_ids: SidePanelCount = None
    filter_links: SidePanelCount = None
    listing_links: SidePanelCount = None
    profile_links: SidePanelCount = None


class SidePanelParseRoot(BaseModel):
    """The list's element: its tag and ML's class names around it."""

    model_config = ConfigDict(extra="forbid")

    tag: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,19}$")]
    classes: List[SidePanelClass] = Field(default_factory=list, max_length=8)

    @field_validator("classes")
    @classmethod
    def _no_long_digit_runs(cls, classes: List[str]) -> List[str]:
        if any(re.search(r"\d{5,}", token) for token in classes):
            raise ValueError("a class name with a long digit run looks like an id or a price")
        return classes


class SidePanelParseFailed(BaseModel):
    """`POST /catalogo-competencia/side-panel/diagnostico`: why the side panel could not read a sellers list."""

    model_config = ConfigDict(extra="forbid")

    catalog_product_id: Optional[Annotated[str, StringConstraints(pattern=SIDE_PANEL_CATALOG_ID.pattern)]] = None
    extension_version: Annotated[str, StringConstraints(pattern=r"^\d{1,4}(\.\d{1,4}){0,3}$")]
    reason: Literal[
        "paginated",
        "no_row_markers",
        "no_prices",
        "unreadable_rows",
        "marked_without_price",
        "empty",
        "too_many",
        "unsettled",
    ]
    counts: Optional[SidePanelParseCounts] = None
    root: Optional[SidePanelParseRoot] = None


@router.post("/catalogo-competencia/side-panel/diagnostico", status_code=status.HTTP_204_NO_CONTENT)
def registrar_diagnostico_side_panel(
    body: SidePanelParseFailed,
    current_user: Usuario = Depends(require_promos_read()),
) -> Response:
    """
    Registra (solo en el log) por qué el side panel no pudo leer la lista de vendedores de `/p/{cpid}/s` (#2411):
    la lista sigue sin mandarse, pero así el uso real dice qué se rompe en la página de ML. Lleva solo la forma de
    la página (motivo, conteos, clases de ML); nunca lo que muestra un vendedor (publicaciones, precios, apodos):
    el cuerpo está cerrado (`extra="forbid"`) y una clase que parece un id o un precio se rechaza (422).

    Requiere permiso: promos.ver.
    """
    logger.warning(
        "side-panel parse_failed %s (user %s)",
        json.dumps(body.model_dump(exclude_none=True), ensure_ascii=False, sort_keys=True),
        current_user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/catalogo-competencia/{mla_id}", response_model=CatalogCompetitionSnapshot)
def obtener_competencia_catalogo(
    mla_id: str,
    current_user: Usuario = Depends(require_promos_read()),
    db: Session = Depends(get_db),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> CatalogCompetitionSnapshot:
    """
    Última foto persistida de competencia de catálogo para un MLA
    (`ml_catalog_competition`, snapshot-per-fetch). NUNCA dispara un
    fetch — solo lee lo ya guardado (protección del throttle compartido
    con sales-webhook, product decision #4/#7).

    Sin snapshot -> 200 con `fetch_status='never'`, nunca 404 (un 404
    haría indistinguible "nunca consultado" de un bug de ruteo).

    `undercutting` ya viene filtrado server-side a competidores del MISMO
    bucket (listing_type_id + cuotas) y estrictamente más baratos que
    nosotros (product decision #6, spec C2.6) — el frontend nunca
    recalcula bucket, conversión de moneda ni markup.

    Una foto con error se reemplaza por la última buena (la misma que usa C2,
    así panel y flag no deciden con datos distintos); la fecha de la foto dice
    de cuándo es. Mientras MercadoLibre bloquea la lista de competidores (403
    PolicyAgent, `catalog_competition_ml_block`) la respuesta trae además
    `ml_blocked_since`, y la foto puede ser de datos base (`source=price_to_win`).

    Requiere permiso: promos.ver
    """
    row = obtener_ultimo_snapshot(db, mla_id)
    return _competencia_response(db, mla_id, row, costos_tp)


@router.post("/catalogo-competencia/{mla_id}/refresh", response_model=CatalogCompetitionSnapshot)
def refrescar_competencia_catalogo_item(
    mla_id: str,
    current_user: Usuario = Depends(require_promos_read()),
    db: Session = Depends(get_db),
    costos_tp: Optional[CostosTp] = Depends(costos_tp_ask),
) -> CatalogCompetitionSnapshot:
    """
    Dispara un fetch server-side de competencia de catálogo para UN solo
    MLA vía el proxy ml-webhook, y persiste una nueva foto
    (`refrescar_competencia_catalogo`, servicio compartido con el futuro
    cron — sin cambios). SOLO por MLA: no hay refresh-all ni
    refresh-por-producto (product decision #4) porque el throttle de ML
    (~6.6 req/s) es global y compartido con el procesamiento de
    sales-webhook.

    Declarado `def`, no `async def`, a propósito: el servicio hace I/O
    SINCRÓNICO sobre la sesión de `get_db` (`db.add`, `db.commit`,
    `db.refresh`, y el contexto de pricing) mientras espera al proxy, que
    con el throttle de 150ms tarda segundos. En un handler async eso
    bloquearía el event loop durante toda la llamada. FastAPI manda los
    handlers `def` al threadpool, y `resolve_maybe_async` puentea la parte
    async del cliente — el mismo patrón que `refrescar_promociones_item`.

    Requiere permiso: promos.ver — this is a catalog snapshot refresh, not a
    promo enroll/remove; same read gate as GET (aligned with item-promotions
    mirror refresh).
    """
    rows = resolve_maybe_async(refrescar_competencia_catalogo(db, [mla_id]))
    row = rows[0] if rows else None
    return _competencia_response(db, mla_id, row, costos_tp)
