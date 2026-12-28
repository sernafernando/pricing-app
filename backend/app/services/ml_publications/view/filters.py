"""The filter model of the Publicaciones management screen (design §2) and the base select every view query uses.

`parse_filter` turns the query-string values (csv text) into a frozen `PublicationFilter` and rejects anything
outside the vocabulary with a `FilterError` (the router answers 422). It is pure: no database, no clock.

Rules worth knowing before reading the code:

* Values within one filter OR, different filters AND (spec FLT-1).
* `q` has three shapes (`normalize_q`): an MLA id and a digits-only string are EXACT keys; anything else is a
  case-insensitive substring search. Digits-only is an exact key because it is an MLA number, a seller SKU or an
  EAN, and exact keys use the indexes.
* `gone` and `sin_estado` are status tokens of our own: a deleted item (`gone_at` set, or `deleted` in ML's
  `sub_status`, see `deleted()`) is listed only when asked for with `estado=gone` (and then it is flagged, spec
  LST-5); `sin_estado` selects items ML sent without a status. The status facet offers exactly these values, so
  every one of them can be selected back.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Callable, Iterable, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ARRAY,
    Integer,
    Interval,
    String,
    all_,
    and_,
    any_,
    case,
    exists,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.orm import aliased
from sqlalchemy.orm import join as orm_join
from sqlalchemy.sql import ColumnElement, Select

from app.models.auditoria import Auditoria, TipoAccion, es_de_producto
from app.models.item_sin_mla_banlist import ItemSinMLABanlist
from app.models.ml_publications import (
    MlItem,
    MlItemEvent,
    MlItemProductLink,
    MlItemSalePrice,
    MlItemSellerPromotions,
    MlItemVariation,
    MlUserProductStock,
)
from app.models.oferta_ml import OfertaML
from app.models.producto import ProductoERP, ProductoPricing
from app.models.producto_banlist import ProductoBanlist
from app.models.tb_item import TBItem
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.services import ingresos_stock
from app.services.combos.pcs import PC_PARTS
from app.services.ml_daily_metrics.groups import NO_GROUP, pm_pairs
from app.services.ml_publications.events import EVENT_TYPES as real_event_types
from app.services.ml_publications.links import sku_divergence
from app.services.producto_specs.campos import SUBCATEGORIAS_EXCLUIDAS

MAX_Q_LENGTH = 100
MIN_ID, MAX_ID = -(2**63), 2**63 - 1  # what the database can hold (bigint): anything beyond is a mistake, not a miss
MAX_CSV_VALUES = 50  # a screen selects a handful; a huge IN (...) list is a mistake or abuse

STATUS_VALUES = ("active", "paused", "closed", "under_review", "inactive")
STATUS_GONE = "gone"  # not an ML status: the item vanished from ML (`gone_at` set)
LISTING_VALUES = ("clasica", "premium", "catalogo", "full")
# `sku_divergente` is not a link state: it selects the automatic links whose seller SKU disagrees with the linked
# product (`links.sku_divergence`), a subset of `auto`.
LINK_SKU_DIVERGENT = "sku_divergente"
LINK_STATES = ("auto", "manual", "sin_producto", "conflicto", "no_evaluado")
LINK_VALUES = (*LINK_STATES, LINK_SKU_DIVERGENT)
STOCK_VALUES = ("sin_stock", "full_sin_stock", "erp_sin_stock", "erp_con_stock")
# "Sin stock propio" left the screen (owner, 2026-11-10: our own stock at ML is the published quantity, not real
# stock): a saved view or shared link that still carries it lists as if it did not, never a 422.
RETIRED_STOCK_VALUES = frozenset({"propio_sin_stock"})
# Productos' row colors (`productos_colors.COLORES_VALIDOS`) and its "no color" sentinel.
COLOR_VALUES = ("rojo", "naranja", "amarillo", "verde", "azul", "purpura", "gris")
NO_COLOR = "sin_color"
NO_STORE = "none"
NO_STATUS = "sin_estado"
# Productos' "Estado MLA" values (`estado_mla`): a product with an active publication, or with publications and none
# active
ESTADO_MLA = ("activa", "pausada")

# The event types the store really writes (`events.EVENT_TYPES`, the one list); anything else is a typo.
EVENT_TYPES = frozenset(real_event_types)
EVENT_SINCE = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}

_MLA = re.compile(r"MLA\d+", re.IGNORECASE)
_DIGITS = re.compile(r"\d+")
LIKE_ESCAPE = "\\"


class FilterError(ValueError):
    """A query parameter outside its vocabulary; `field` is the parameter name the client sent."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


@dataclass(frozen=True)
class SearchTerm:
    """`kind`: `item_id` (canonical `MLA123`), `digits` (exact key), `text` (substring), or one of Productos'
    operators: `codigo` (`codigo:` / `ean:`, the exact product code), `marca` (`marca:`, the exact brand),
    `descripcion` (`desc:` / `descripcion:`, the product description), `ends_with` (`*X`), `starts_with` (`X*`) and
    `promo` (`promo:`, a promotion type or name). `mla:` is an `item_id`. A `promo` matches the publications in
    `mlas`, the set the router reads from the mlwebhook database; unresolved (`None`) it matches nothing."""

    kind: str
    value: str
    mlas: Optional[frozenset[str]] = None


@dataclass(frozen=True)
class PublicationFilter:
    q: Optional[SearchTerm] = None
    status: tuple[str, ...] = ()
    status_exclude: tuple[str, ...] = ()
    stores: tuple[int, ...] = ()
    no_store: bool = False
    marcas: tuple[str, ...] = ()
    categorias: tuple[str, ...] = ()
    subcategorias: tuple[int, ...] = ()
    no_subcategoria: bool = False  # `__none__` among the subcategories: the products with no subcategory
    pms: tuple[int, ...] = ()
    # (marca, categoria) pairs of `pms`, trimmed and upper-cased (by the database); resolved against the database
    # by `listing.resolve_pm_pairs`.
    # `None` while unresolved; an empty tuple means the PMs own no pair, which matches nothing.
    pm_pairs: Optional[tuple[tuple[str, str], ...]] = None
    # A PM node of the Agrupado tree: the products whose (marca, categoria) pair the tree gives to this user id
    # (the lowest id of the pair, `pm_pairs`), or `NO_GROUP` for the products with no PM. Unlike `pms`, a pair listed
    # for several PMs belongs to exactly ONE of them, so the node and its publications agree.
    pm_group: Optional[str] = None
    # The pairs `pm_group` selects (the node's own, or every PM's pair for `NO_GROUP`), as `pm_pairs` gives them,
    # resolved once by `listing.resolve_pm_pairs`; `None` while unresolved (the query then reads `pm_pairs` itself).
    pm_group_pairs: Optional[tuple[tuple[str, str], ...]] = None
    family_id: Optional[int] = None
    # A node of the Agrupado tree (P7a) or a Producto row: one linked product -- the LINK's product id, even when the
    # product is gone from the catalog -- or the publications with no linked product at all (`has_product`: the
    # item-level link or a live variation's link).
    producto: Optional[int] = None
    sin_producto: bool = False
    # Productos' "Sin MLA" (`con_mla=false`): the Producto view lists the ERP products never published, or with stock
    # and all their publications deleted (`product_select`); the publication views list nothing, since no publication
    # can match.
    sin_mla: bool = False
    # `con_mla=true`: the Producto view leaves out the products without publications it lists by default
    # (`lists_unpublished`). No meaning elsewhere: every row of the other views is a publication.
    con_mla: bool = False
    listing: tuple[str, ...] = ()
    listing_exclude: tuple[str, ...] = ()  # `tipo_excluir`: the publications of NONE of these listing types
    link: tuple[str, ...] = ()
    stock: tuple[str, ...] = ()
    event_types: tuple[str, ...] = ()
    event_since: Optional[timedelta] = None
    # Productos' "Filtros de Presencia" (`presence_conditions`): `None` = no filter, else the side asked for.
    rebate: Optional[bool] = None
    oferta: Optional[bool] = None
    web_transf: Optional[bool] = None
    out_of_cards: Optional[bool] = None
    tienda_nube: Optional[str] = None  # one of `TIENDA_NUBE_STATES`
    precio: Optional[bool] = None  # Productos' "con precio": the product has a `precio_lista_ml`
    nuevos: bool = False  # Productos' "Nuevos (7 días)": the product was synced from the ERP in the last 7 days
    # D3d "Ingresos": `nuevos` | `reingresos` of the linked product in the last `ingreso_dias` days (`ingresos_stock`)
    ingreso: Optional[str] = None
    ingreso_dias: int = ingresos_stock.DIAS_DEFAULT
    # Productos' "Estado MLA" (`estado_mla`): one of `ESTADO_MLA`, or `None` for no filter
    estado_mla: Optional[str] = None
    # Productos' markup filters: (stored `productos_pricing` markup column, positive?) of the linked product. A margin
    # figure: the router asks `ml_metricas.ver_ganancia` before parsing them.
    markup_signs: tuple[tuple[str, bool], ...] = ()
    # Productos' audit filter: the linked product has an `auditoria` row by one of these users, of one of these kinds
    # (`TipoAccion` values), within [since, until] (naive UTC, the column's; parsed from Buenos Aires wall time).
    audit_users: tuple[int, ...] = ()
    audit_kinds: tuple[str, ...] = ()
    audit_since: Optional[datetime] = None
    audit_until: Optional[datetime] = None

    # The promo and PxQ filters, resolved by the router to the matching MLAs (mlwebhook database): `None` = no such
    # filter, an empty set lists nothing.
    mla_scope: Optional[frozenset[str]] = None
    # The MLAs the "Sin promo aplicada" filter leaves out (those with a started promotion): `None` = no such filter.
    mla_exclude: Optional[frozenset[str]] = None
    # Which part of it is the PxQ toggle's (`pxq_scope`), and whether a promo filter is in it (`promo_filter`): the
    # facets' promo axis counts without its own filter, as every axis does.
    pxq_scope: Optional[frozenset[str]] = None
    promo_filter: bool = False
    # Candidate promo beats consumer MeLi price (`ml_item_seller_promotions.hay_mejores_ofertas`).
    hay_mejores_ofertas: Optional[bool] = None
    # Opted out of hay_mejores permanently until a PM re-includes (`hay_mejores_excluido`).
    hay_mejores_excluido: Optional[bool] = None

    @property
    def audits(self) -> bool:
        return bool(self.audit_users or self.audit_kinds or self.audit_since or self.audit_until)

    # The Producto view asks mejor oferta of the PRODUCT (any of its publications, as Productos does); the
    # publication list asks it of each publication. `oferta_por_producto` asks it of the product elsewhere too: the
    # Producto view's rows carry it in their `params` and its KPI strip sends it, so both agree with the rows.
    oferta_per_product: bool = False
    # Productos' color filter (`colores`): the products painted one of `colors` on the layer on show, plus the
    # unpainted ones (and the publications with no product) with `no_color`. The colors live with Productos' tables,
    # so the router resolves them first (`ml_publication_colors.resolve_color_filter`): `color_ids` are the products
    # with one of `colors`, `colored_ids` every painted product of the layer. `None` while unresolved.
    colors: tuple[str, ...] = ()
    no_color: bool = False
    color_ids: Optional[tuple[int, ...]] = None
    colored_ids: Optional[tuple[int, ...]] = None
    # The publications painted on their own on that layer (`publicacion_color`): their own color wins over their
    # product's, on a publication row only. `item_color_ids` have one of `colors`, `item_colored_ids` any.
    item_color_ids: tuple[str, ...] = ()
    item_colored_ids: tuple[str, ...] = ()
    # `color_por_producto`: the color filter reads only the product's color, as the Producto view's rows do (its
    # `/product-ids` and `/stats` send it, so their sets are its rows'): no publication's own color takes part.
    color_per_product: bool = False
    # The Auditoría de stock's rows (auditoria-resto-metricas): only these linked products, the ones that pass Métricas'
    # row filters (`stock_audit.passing_products`, resolved by the router). None: every product; empty: none.
    products: Optional[tuple[int, ...]] = None

    @property
    def needs_events(self) -> bool:
        """The event filter reads `ml_item_events`, which is only populated while `events.enabled` is on."""
        return bool(self.event_types)


# --- q ------------------------------------------------------------------------------------------------


def normalize_q(raw: Optional[str]) -> Optional[SearchTerm]:
    term = (raw or "").strip()
    if not term:
        return None
    if len(term) > MAX_Q_LENGTH:
        raise FilterError("q", f"at most {MAX_Q_LENGTH} characters")
    if _MLA.fullmatch(term):
        return SearchTerm("item_id", term.upper())
    if _DIGITS.fullmatch(term):
        return SearchTerm("digits", term)
    field, sep, value = term.partition(":")
    value = value.strip()
    if sep and value and not value.startswith("*") and not value.endswith("*") and field.strip().lower() in _OPERATORS:
        kind = _OPERATORS[field.strip().lower()]
        return SearchTerm(kind, value.upper() if kind == "item_id" else value)
    if term.startswith("*") and term[1:].strip():
        return SearchTerm("ends_with", term[1:].strip())
    if term.endswith("*") and term[:-1].strip():
        return SearchTerm("starts_with", term[:-1].strip())
    return SearchTerm("text", term)


# Productos' search operators (`productos_listing.py`): `ean:` is the same code column there too
_OPERATORS = {
    "codigo": "codigo",
    "ean": "codigo",
    "marca": "marca",
    "desc": "descripcion",
    "descripcion": "descripcion",
    "mla": "item_id",
    "promo": "promo",
}


def _folded(column: Any, chars: str = "- ") -> ColumnElement:
    """`column` upper-cased without dashes and spaces, as Productos compares its plain and `desc:` searches."""
    folded = func.upper(column)
    for char in chars:
        folded = func.replace(folded, char, "")
    return folded


def _folded_contains(value: str) -> Callable[..., ColumnElement]:
    """A test that `column`, folded by `chars` (`_folded`), holds `value` without dashes and spaces; nothing matches
    when no character is left to look for (a lone `-` must not match every product). The value is always folded by
    both, even where the column is folded by dashes only (the code): Productos' plain search does the same."""
    folded = value.replace("-", "").replace(" ", "")
    # upper-cased by the database on both sides, as `_text_in`: Python and Postgres disagree on some letters
    pattern = func.upper(literal(f"%{escape_like(folded)}%"))

    def contains(column: Any, chars: str = "- ") -> ColumnElement:
        return _folded(column, chars).like(pattern, escape=LIKE_ESCAPE) if folded else false()

    return contains


def escape_like(text: str) -> str:
    """`text` with the LIKE wildcards and the escape character made literal (pair with `escape=LIKE_ESCAPE`)."""
    return text.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", LIKE_ESCAPE + "%").replace("_", LIKE_ESCAPE + "_")


# --- csv params -----------------------------------------------------------------------------------------


def _tokens(raw: Optional[str], field: str) -> list[str]:
    seen: dict[str, None] = {}
    for token in (raw or "").split(","):
        token = token.strip()
        if token:
            seen.setdefault(token)
    if len(seen) > MAX_CSV_VALUES:
        raise FilterError(field, f"at most {MAX_CSV_VALUES} values")
    return list(seen)


def _without_retired(raw: Optional[str], retired: frozenset[str]) -> Optional[str]:
    """`raw` csv without the values a screen no longer offers (an old link's), so they are ignored, not refused."""
    if not raw:
        return raw
    return ",".join(token for token in raw.split(",") if token.strip() not in retired)


def _vocabulary(field: str, raw: Optional[str], allowed: tuple[str, ...] | frozenset[str]) -> tuple[str, ...]:
    tokens = _tokens(raw, field)
    unknown = [t for t in tokens if t not in allowed]
    if unknown:
        known = ", ".join(sorted(allowed))
        raise FilterError(field, f"unknown value(s) {', '.join(unknown)}; known: {known}")
    return tuple(tokens)


def _integer(field: str, token: str) -> int:
    try:
        value = int(token)
    except ValueError:
        raise FilterError(field, f"{token!r} is not a number") from None
    if not MIN_ID <= value <= MAX_ID:
        raise FilterError(field, f"{token!r} is out of range")
    return value


def _integers(field: str, raw: Optional[str]) -> tuple[int, ...]:
    return tuple(_integer(field, t) for t in _tokens(raw, field))


def _store_ids(raw: Optional[str]) -> tuple[tuple[int, ...], bool]:
    tokens = _tokens(raw, "tiendas")
    return tuple(_integer("tiendas", t) for t in tokens if t != NO_STORE), NO_STORE in tokens


def _subcategorias(raw: Optional[str]) -> tuple[tuple[int, ...], bool]:
    tokens = _tokens(raw, "subcategorias")
    return tuple(_integer("subcategorias", t) for t in tokens if t != NO_GROUP), NO_GROUP in tokens


def _producto(raw: Optional[str]) -> Optional[int]:
    tokens = _tokens(raw, "producto")
    if not tokens:
        return None
    if len(tokens) > 1:
        raise FilterError("producto", "a single product id")
    return _integer("producto", tokens[0])


def _pm_group(raw: Optional[str]) -> Optional[str]:
    tokens = _tokens(raw, "pm_grupo")
    if not tokens:
        return None
    if len(tokens) > 1:
        raise FilterError("pm_grupo", "a single user id, or __none__")
    if tokens[0] == NO_GROUP:
        return NO_GROUP
    return str(_integer("pm_grupo", tokens[0]))


def _estado_mla(raw: Optional[str]) -> Optional[str]:
    tokens = _vocabulary("estado_mla", raw, ESTADO_MLA)
    if len(tokens) > 1:
        raise FilterError("estado_mla", "a single value")
    return tokens[0] if tokens else None


def _family(raw: Optional[str]) -> Optional[int]:
    tokens = _tokens(raw, "familia")
    if not tokens:
        return None
    if len(tokens) > 1:
        raise FilterError("familia", "a single family id")
    return _integer("familia", tokens[0])


def _event_since(raw: Optional[str], has_events: bool) -> Optional[timedelta]:
    token = (raw or "").strip()
    if not token:
        return None
    if token not in EVENT_SINCE:
        raise FilterError("evento_desde", f"unknown value {token!r}; known: {', '.join(EVENT_SINCE)}")
    if not has_events:
        raise FilterError("evento_desde", "requires `evento`")
    return EVENT_SINCE[token]


TIENDA_NUBE_STATES = ("con_descuento", "sin_descuento", "no_publicado")


def _tienda_nube(
    con_descuento: Optional[bool], sin_descuento: Optional[bool], no_publicado: Optional[bool]
) -> Optional[str]:
    """Productos' three Tienda Nube flags, read the way Productos reads them: the first one set wins."""
    for state, on in zip(TIENDA_NUBE_STATES, (con_descuento, sin_descuento, no_publicado)):
        if on:
            return state
    return None


def parse_filter(
    *,
    q: Optional[str] = None,
    estado: Optional[str] = None,
    estado_excluir: Optional[str] = None,
    tiendas: Optional[str] = None,
    marcas: Optional[str] = None,
    categorias: Optional[str] = None,
    subcategorias: Optional[str] = None,
    pms: Optional[str] = None,
    pm_grupo: Optional[str] = None,
    familia: Optional[str] = None,
    producto: Optional[str] = None,
    sin_producto: Optional[bool] = None,
    tipo: Optional[str] = None,
    tipo_excluir: Optional[str] = None,
    vinculo: Optional[str] = None,
    stock: Optional[str] = None,
    evento: Optional[str] = None,
    evento_desde: Optional[str] = None,
    con_rebate: Optional[bool] = None,
    con_oferta: Optional[bool] = None,
    con_web_transf: Optional[bool] = None,
    tn_con_descuento: Optional[bool] = None,
    tn_sin_descuento: Optional[bool] = None,
    tn_no_publicado: Optional[bool] = None,
    out_of_cards: Optional[bool] = None,
    oferta_por_producto: Optional[bool] = None,
    color_por_producto: Optional[bool] = None,
    con_precio: Optional[bool] = None,
    nuevos_ultimos_7_dias: Optional[bool] = None,
    ingreso: Optional[str] = None,
    ingreso_dias: Optional[int] = None,
    con_mla: Optional[bool] = None,
    estado_mla: Optional[str] = None,
    markup_clasica_positivo: Optional[bool] = None,
    markup_rebate_positivo: Optional[bool] = None,
    markup_oferta_positivo: Optional[bool] = None,
    markup_web_transf_positivo: Optional[bool] = None,
    audit_usuarios: Optional[str] = None,
    audit_tipos_accion: Optional[str] = None,
    audit_fecha_desde: Optional[str] = None,
    audit_fecha_hasta: Optional[str] = None,
    mla_scope: Optional[frozenset[str]] = None,
    mla_exclude: Optional[frozenset[str]] = None,
    colores: Optional[str] = None,
    hay_mejores_ofertas: Optional[bool] = None,
    hay_mejores_excluido: Optional[bool] = None,
) -> PublicationFilter:
    """Query-string values (csv text, `None` when absent) -> `PublicationFilter`; `FilterError` when invalid."""
    status_vocabulary = (*STATUS_VALUES, STATUS_GONE, NO_STATUS)
    stores, no_store = _store_ids(tiendas)
    event_types = _vocabulary("evento", evento, EVENT_TYPES)
    subcategorias_, no_subcategoria = _subcategorias(subcategorias)
    colores_ = _vocabulary("colores", colores, (*COLOR_VALUES, NO_COLOR))
    return PublicationFilter(
        q=normalize_q(q),
        status=_vocabulary("estado", estado, status_vocabulary),
        status_exclude=_vocabulary("estado_excluir", estado_excluir, status_vocabulary),
        stores=stores,
        no_store=no_store,
        marcas=tuple(_tokens(marcas, "marcas")),
        categorias=tuple(_tokens(categorias, "categorias")),
        subcategorias=subcategorias_,
        no_subcategoria=no_subcategoria,
        pms=_integers("pms", pms),
        pm_group=_pm_group(pm_grupo),
        family_id=_family(familia),
        producto=_producto(producto),
        sin_producto=bool(sin_producto),
        listing=_vocabulary("tipo", tipo, LISTING_VALUES),
        listing_exclude=_vocabulary("tipo_excluir", tipo_excluir, LISTING_VALUES),
        link=_vocabulary("vinculo", vinculo, LINK_VALUES),
        stock=_vocabulary("stock", _without_retired(stock, RETIRED_STOCK_VALUES), STOCK_VALUES),
        event_types=event_types,
        event_since=_event_since(evento_desde, bool(event_types)),
        rebate=con_rebate,
        oferta=con_oferta,
        web_transf=con_web_transf,
        out_of_cards=out_of_cards,
        tienda_nube=_tienda_nube(tn_con_descuento, tn_sin_descuento, tn_no_publicado),
        oferta_per_product=bool(oferta_por_producto),
        color_per_product=bool(color_por_producto),
        precio=con_precio,
        nuevos=bool(nuevos_ultimos_7_dias),
        ingreso=_ingreso(ingreso),
        ingreso_dias=ingresos_stock.dias_validos(ingreso_dias),
        sin_mla=con_mla is False,
        con_mla=con_mla is True,
        estado_mla=_estado_mla(estado_mla),
        markup_signs=tuple(
            (column, positive)
            for column, positive in (
                ("markup_calculado", markup_clasica_positivo),
                ("markup_rebate", markup_rebate_positivo),
                ("markup_oferta", markup_oferta_positivo),
                ("markup_web_real", markup_web_transf_positivo),
            )
            if positive is not None
        ),
        audit_users=_integers("audit_usuarios", audit_usuarios),
        audit_kinds=_vocabulary("audit_tipos_accion", audit_tipos_accion, AUDIT_KINDS),
        audit_since=_audit_moment("audit_fecha_desde", audit_fecha_desde, end_of_day=False),
        audit_until=_audit_moment("audit_fecha_hasta", audit_fecha_hasta, end_of_day=True),
        mla_scope=mla_scope,
        mla_exclude=mla_exclude,
        colors=tuple(c for c in colores_ if c != NO_COLOR),
        no_color=NO_COLOR in colores_,
        hay_mejores_ofertas=hay_mejores_ofertas,
        hay_mejores_excluido=hay_mejores_excluido,
    )


AUDIT_KINDS = frozenset(kind.value for kind in TipoAccion)
_AUDIT_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M")
_BUENOS_AIRES = ZoneInfo("America/Argentina/Buenos_Aires")


def _audit_moment(field: str, raw: Optional[str], *, end_of_day: bool) -> Optional[datetime]:
    """Productos' audit dates: `YYYY-MM-DD[ HH:MM[:SS]]` in Buenos Aires wall time (a bare date is the whole day:
    from 00:00, or until 23:59:59; an until without seconds is the whole minute), as naive UTC like
    `auditoria.fecha`. Anything else is an error, never "today"."""
    text_ = (raw or "").strip()
    if not text_:
        return None
    moment = None
    for fmt in _AUDIT_FORMATS:
        try:
            moment = datetime.strptime(text_, fmt)
            if end_of_day and "%S" not in fmt:
                moment = moment.replace(second=59)
            break
        except ValueError:
            continue
    if moment is None:
        try:
            day = date.fromisoformat(text_)
        except ValueError as exc:
            raise FilterError(field, "expected YYYY-MM-DD or YYYY-MM-DD HH:MM") from exc
        moment = datetime.combine(day, time(23, 59, 59) if end_of_day else time.min)
    return moment.replace(tzinfo=_BUENOS_AIRES).astimezone(UTC).replace(tzinfo=None)


# --- markup filters (applied after the markup is computed, not in SQL) -------------------------------------------


@dataclass(frozen=True)
class MarkupFilter:
    """`markup_neg` / `markup_min` / `markup_max` (addendum decision 5): ANY variation negative, and a range over
    the WORST variation. A publication without a markup value matches none of them."""

    negative: bool = False
    minimum: Optional[float] = None
    maximum: Optional[float] = None

    @property
    def active(self) -> bool:
        return self.negative or self.minimum is not None or self.maximum is not None

    def accepts(self, worst: Optional[float], any_negative: bool) -> bool:
        if not self.active:
            return True
        if worst is None:
            return False
        if self.negative and not any_negative:
            return False
        if self.minimum is not None and worst < self.minimum:
            return False
        return self.maximum is None or worst <= self.maximum


def _number(field: str, raw: Optional[str]) -> Optional[float]:
    token = (raw or "").strip()
    if not token:
        return None
    try:
        value = float(token)
    except ValueError:
        raise FilterError(field, f"{token!r} is not a number") from None
    if not math.isfinite(value):
        raise FilterError(field, f"{token!r} is not a finite number")
    return value


def parse_markup_filter(
    *, markup_neg: Optional[bool] = None, markup_min: Optional[str] = None, markup_max: Optional[str] = None
) -> MarkupFilter:
    minimum, maximum = _number("markup_min", markup_min), _number("markup_max", markup_max)
    if minimum is not None and maximum is not None and minimum > maximum:
        raise FilterError("markup_min", "must not be greater than markup_max")
    return MarkupFilter(bool(markup_neg), minimum, maximum)


def _day(field: str, raw: Optional[str]) -> Optional[date]:
    token = (raw or "").strip()
    if not token:
        return None
    try:
        return date.fromisoformat(token)
    except ValueError:
        raise FilterError(field, f"{token!r} is not a date (YYYY-MM-DD)") from None


def parse_ads_period(ads_desde: Optional[str], ads_hasta: Optional[str]) -> tuple[Optional[date], Optional[date]]:
    """The period whose Ads cost is spread over the units sold in it: both ends or neither, first <= last."""
    first, last = _day("ads_desde", ads_desde), _day("ads_hasta", ads_hasta)
    if (first is None) != (last is None):
        raise FilterError("ads_hasta" if last is None else "ads_desde", "give both ads_desde and ads_hasta")
    if first is not None and last is not None and first > last:
        raise FilterError("ads_desde", "must not be after ads_hasta")
    return first, last


# --- the base select ----------------------------------------------------------------------------------------
#
# One SELECT over `ml_items` with LEFT JOINs that are each unique on their join key (so none can multiply a row):
# the current sale price, the ITEM-LEVEL link (variation 0), the linked product, the product the link's SKU suggests
# (`ps`, read only by the SKU divergence) and the per-user-product stock.
# This is the only view module that names the product catalog: see the exception in `test_static_guards.py`.

LINK_ITEM_LEVEL = 0
LINK_LINKED = "linked"
LINK_CONFLICT = "conflict"
LINK_SOURCE_MANUAL = "manual"
FULFILLMENT = "fulfillment"
LISTING_CLASSIC = "gold_special"
LISTING_PREMIUM = "gold_pro"

AXES = ("status", "stores", "marcas", "listing", "link", "stock")


class T:
    """The aliased tables of the base select."""

    i = aliased(MlItem, name="i")
    sp = aliased(MlItemSalePrice, name="sp")
    l = aliased(MlItemProductLink, name="l")  # noqa: E741 -- the design names the link table `l`
    p = aliased(ProductoERP, name="p")
    ps = aliased(ProductoERP, name="ps")  # the product the link's seller SKU names (the stored suggestion)
    pl_p = aliased(ProductoERP, name="pl_p")  # a `product_links` row's product (the groups tree's product level)
    st = aliased(MlUserProductStock, name="st")
    v = aliased(MlItemVariation, name="v")
    e = aliased(MlItemEvent, name="e")


def joined() -> Any:
    priced = orm_join(
        T.i,
        T.sp,
        and_(T.sp.item_id == T.i.item_id, T.sp.gone_at.is_(None), T.sp.http_status.between(200, 299)),
        isouter=True,
    )
    linked = orm_join(priced, T.l, and_(T.l.item_id == T.i.item_id, T.l.variation_id == LINK_ITEM_LEVEL), isouter=True)
    products = orm_join(
        orm_join(linked, T.p, T.p.item_id == primary_product(), isouter=True),
        T.ps,
        T.ps.item_id == T.l.suggested_producto_item_id,
        isouter=True,
    )
    return orm_join(products, T.st, T.st.user_product_id == T.i.user_product_id, isouter=True)


def product_links(name: str = "product_links") -> Any:
    """Each publication's linked products, one row per (item, product): its item-level link, or -- an item with
    variations is linked per variation only (`links.units_for_item`) -- its live variations' links (the rule
    `producto_propio_service.linked_skus` reads them by). A link names a product only in state `linked` (the table's
    CHECK), the state that gives the ERP stock (`erp_stock`). The Producto view and the `producto` / `sin_producto`
    filters read this, so a product's rows are what opening it lists."""
    link, var = _link_aliases(name)
    return _live_links(link, var, link.item_id, link.producto_item_id).distinct().subquery(name)


def _link_aliases(name: str) -> tuple[Any, Any]:
    return aliased(MlItemProductLink, name=f"{name}_l"), aliased(MlItemVariation, name=f"{name}_v")


def _live_links(link: Any, var: Any, *columns: Any) -> Select:
    """`columns` of the links that name a product: the item-level link, or a live variation's (`product_links`)."""
    live = or_(link.variation_id == LINK_ITEM_LEVEL, and_(var.variation_id.isnot(None), var.gone_at.is_(None)))
    return (
        select(*columns)
        .select_from(link)
        .outerjoin(var, and_(var.item_id == link.item_id, var.variation_id == link.variation_id))
        .where(link.producto_item_id.isnot(None), live)
    )


def primary_product() -> ColumnElement:
    """The product whose catalog columns the row reads (`T.p`: brand, category, subcategory, name, PM): its
    item-level link's, else the first (lowest id) of its live variations' linked products (`product_links`), so a
    publication linked per variation only has its product's brand. The product level reads every one of them."""
    pl = product_links("pl_primary")
    first = select(func.min(pl.c.producto_item_id)).where(pl.c.item_id == T.i.item_id).scalar_subquery()
    return func.coalesce(T.l.producto_item_id, first)


def has_product(products: Any = None, *, outside: Optional[list[int]] = None) -> ColumnElement:
    """The row's publication is linked (`product_links`) to one of `products` (any product when None): a list of ids,
    or an uncorrelated select of them (`matching_products`, resolved once per query, not per row), or, with
    `outside`, to a product that is not one of those.

    Read from the links themselves, not from the `DISTINCT` `product_links`: an `EXISTS` needs no `DISTINCT`, and
    without it the test is a probe of `ml_item_product_links_pkey` by `item_id`. Over the `DISTINCT` subquery the
    planner could not probe it: on a one-row page (`limit=1`, walked in the page's order) it compared every link
    with every publication walked, and `sin_producto` hit the 8 s timeout."""
    link, var = _link_aliases("pl_filter")
    product = link.producto_item_id
    found = _live_links(link, var, literal(1)).where(link.item_id == T.i.item_id)
    if isinstance(products, Select):
        found = found.where(product.in_(products))
    elif products is not None:
        found = found.where(product == any_(literal(products, ARRAY(Integer))))
    if outside is not None:
        found = found.where(product != all_(literal(outside, ARRAY(Integer))))
    return exists(found)


def _one_of(product_id: Any, products: Iterable[int]) -> ColumnElement:
    return product_id == any_(literal(list(products), ARRAY(Integer)))


def _any_linked_product(test: Any) -> ColumnElement:
    """One of the row's linked products (`product_links`) passes `test` (given its catalog alias, outer-joined: NULL
    for a product gone from the catalog, as `products.product_pairs` reads it, and its link's product id)."""
    pl, pp = product_links("pl_any"), aliased(ProductoERP, name="pp_any")
    return exists(
        select(1)
        .select_from(pl)
        .outerjoin(pp, pp.item_id == pl.c.producto_item_id)
        .where(pl.c.item_id == T.i.item_id, test(pp, pl.c.producto_item_id))
    )


def catalog_conditions(f: PublicationFilter, p: Any) -> list[ColumnElement]:
    """The conditions of `f` on the product's catalog columns (brand, category, subcategory, PM), on catalog row `p`."""
    conditions: list[ColumnElement] = []
    if f.marcas:
        conditions.append(_text_in(p.marca, f.marcas))
    if f.categorias:
        conditions.append(_text_in(p.categoria, f.categorias))
    if f.subcategorias or f.no_subcategoria:
        conditions.append(_subcategorias_in(f, p))
    if f.pms:
        conditions.append(_pm(f, p))
    if f.pm_group is not None:
        conditions.append(pm_group_in(f.pm_group, p, f.pm_group_pairs))
    return conditions


def _catalog_match(f: PublicationFilter) -> ColumnElement:
    """Brand, category, subcategory and PM on ANY linked product, the SAME product that passes every other condition
    about the product (`linked_product_conditions`): `/items` keeps exactly the publications that have a row in the
    Producto view (variations of different brands sit under each brand). A publication with no linked product
    reads them on its empty catalog row (`T.p`, NULL), so `__none__` still finds it."""
    return or_(
        and_(~has_product(), *catalog_conditions(f, T.p)),
        _any_linked_product(lambda p, product_id: and_(*linked_product_conditions(f, product_id, p, T.i.item_id))),
    )


def linked_product_conditions(
    f: PublicationFilter, product_id: Any, p: Any, item_id: Any = None
) -> list[ColumnElement]:
    """The conditions of `f` that are about the PRODUCT, on one linked product (`product_id`, `p` its catalog row,
    outer-joined): color, mejor oferta of the product, brand, category, subcategory, the product's presence toggles
    (`product_flag_conditions`), PM and `q` (the product's own name or code, unless the publication's own fields
    match). A publication `f` keeps is expanded to its linked products that pass them -- the Producto view, its
    export, `/product-ids` and the tree's product level -- so a filter about the product never brings in another
    product of the same publication (variations of different products).

    `item_id`, the row's MLA: one painted one of `colors` on its own (`item_color_ids`) passes the color on any
    linked product, as `_colors` keeps it by its own color. The Producto view's product rows keep their product's
    color because their filter carries no own colors (`product_colors_only` empties `item_color_ids`), not because
    of `item_id`."""
    conditions: list[ColumnElement] = []
    if f.products is not None:
        conditions.append(_one_of(product_id, f.products))
    if f.colors or f.no_color:
        parts = []
        if f.colors:
            parts.append(product_id == any_(literal(list(f.color_ids or ()), ARRAY(Integer))))
            if item_id is not None and f.item_color_ids:
                parts.append(item_id == any_(literal(list(f.item_color_ids), ARRAY(String))))
        if f.no_color:
            parts.append(product_id != all_(literal(list(f.colored_ids or ()), ARRAY(Integer))))
        conditions.append(or_(*parts))
    if f.oferta is not None and f.oferta_per_product:
        conditions.append(product_has_offer(product_id) if f.oferta else ~product_has_offer(product_id))
    conditions.extend(catalog_conditions(f, p))
    conditions.extend(product_flag_conditions(f, p))
    if f.q is not None:
        own, _ = _search_parts(f.q, p)
        conditions.append(or_(own, product_id.in_(matching_products(f.q))))
    return conditions


def price_amount() -> ColumnElement:
    """The ML price of the row: the sale price when there is one, else the item price (spec PRC-1)."""
    return func.coalesce(T.sp.amount, T.i.price)


def deleted(i: Any = T.i) -> ColumnElement:
    """A deleted item, the `gone` status token: it vanished from ML (`gone_at` set), or ML marks it deleted in its
    `sub_status` (ML keeps a deleted item as `inactive`/`closed` with `deleted` there, and never sets our `gone_at`)."""
    # IS TRUE: on a NULL sub_status `= ANY` is NULL, and NOT of it would hide every live item without a sub_status
    # Not `sub_status.any(...)`: the SQLite of the tests has no array column, and both read this spelling
    return or_(i.gone_at.isnot(None), (literal("deleted") == func.any(i.sub_status)).is_(true()))


def status_value() -> ColumnElement:
    """The status axis value of a row: `gone` for a deleted item, else its ML status (`sin_estado` when none)."""
    return case((deleted(), literal(STATUS_GONE)), else_=func.coalesce(T.i.status, literal(NO_STATUS)))


def link_state() -> ColumnElement:
    # ponytail: only the item-level link (variation 0) is read, so an item whose links are all per variation
    # reads `no_evaluado`; the variation sub-rows (P6c) are where those links show up
    return case(
        (T.l.item_id.is_(None), literal("no_evaluado")),
        (T.l.match_status == LINK_CONFLICT, literal("conflicto")),
        (and_(T.l.match_status == LINK_LINKED, T.l.source == LINK_SOURCE_MANUAL), literal("manual")),
        (T.l.match_status == LINK_LINKED, literal("auto")),
        else_=literal("sin_producto"),
    )


def link_divergence() -> ColumnElement:
    """The SKU divergence kind of the row's item-level link (`links.sku_divergence`), else NULL."""
    return sku_divergence(T.l)


def _link(f: PublicationFilter) -> ColumnElement:
    """`vinculo`: the link states asked for, OR the SKU-divergent links when `sku_divergente` is among them."""
    states = [value for value in f.link if value != LINK_SKU_DIVERGENT]
    parts = [link_state().in_(states)] if states else []
    if LINK_SKU_DIVERGENT in f.link:
        parts.append(link_divergence().isnot(None))
    return or_(*parts)


def _status(f: PublicationFilter) -> ColumnElement:
    """`estado` / `estado_excluir`: ML statuses plus two tokens of ours, `gone` (vanished from ML) and
    `sin_estado` (no status). Deleted items (`deleted()`) are shown only when `gone` is asked for."""
    wanted = [s for s in f.status if s not in (STATUS_GONE, NO_STATUS)]
    live = []
    if wanted:
        live.append(T.i.status.in_(wanted))
    if NO_STATUS in f.status:
        live.append(T.i.status.is_(None))
    parts = [and_(not_(deleted()), or_(*live))] if live else []
    if STATUS_GONE in f.status:
        parts.append(deleted())
    clause = or_(*parts) if parts else not_(deleted())
    excluded = [s for s in f.status_exclude if s not in (STATUS_GONE, NO_STATUS)]
    if NO_STATUS in f.status_exclude:
        clause = and_(clause, T.i.status.isnot(None))
    if excluded:  # a NULL status is not one of the excluded values: it stays unless `sin_estado` is excluded too
        clause = and_(clause, or_(T.i.status.is_(None), T.i.status.notin_(excluded)))
    if STATUS_GONE in f.status_exclude:
        clause = and_(clause, not_(deleted()))
    return clause


def _variation_sku(match: Any) -> ColumnElement:
    return exists(
        select(1).where(
            T.v.item_id == T.i.item_id,
            T.v.gone_at.is_(None),
            or_(match(T.v.seller_sku), match(T.v.seller_custom_field)),
        )
    )


@dataclass(frozen=True)
class SearchFields:
    """The publication columns a search reads on a row: its MLA id, its title, its SKUs (`skus(match)`: one test
    per SKU column, any of them matching keeps the row) and its membership in a set of MLAs (`item_in`, the `promo:`
    operator). Publicaciones ML reads its own `ml_items` row (`publication_fields`); Métricas ML a pair table's."""

    item_id: Any
    title: Any
    skus: Callable[[Callable[[Any], ColumnElement]], list[ColumnElement]]
    item_in: Callable[[frozenset[str]], ColumnElement]


def publication_fields() -> SearchFields:
    """Publicaciones ML's: the listed `ml_items` row (`T.i`) and its live variations."""
    return SearchFields(
        item_id=T.i.item_id,
        title=T.i.title,
        skus=lambda match: [match(T.i.seller_sku), match(T.i.seller_custom_field), _variation_sku(match)],
        item_in=_item_in,
    )


def item_skus(item_id: Any) -> Callable[[Callable[[Any], ColumnElement]], list[ColumnElement]]:
    """`SearchFields.skus` of the publication `item_id` (a column of another table): the SKUs of its `ml_items`
    row and of its live variations, the same columns `publication_fields` reads."""
    item = aliased(MlItem, name="q_item")
    var = aliased(MlItemVariation, name="q_var")

    def skus(match: Callable[[Any], ColumnElement]) -> list[ColumnElement]:
        return [
            exists(
                select(1).where(item.item_id == item_id, or_(match(item.seller_sku), match(item.seller_custom_field)))
            ),
            exists(
                select(1).where(
                    var.item_id == item_id,
                    var.gone_at.is_(None),
                    or_(match(var.seller_sku), match(var.seller_custom_field)),
                )
            ),
        ]

    return skus


def search_parts(term: SearchTerm, p: Any, fields: SearchFields) -> tuple[ColumnElement, ColumnElement]:
    """`term` on the publication's own fields (`fields`), and on the product `p` (anything with `codigo`,
    `descripcion` and `marca` columns): a row is kept when either matches. The one implementation of the search
    box's operators (`normalize_q`), shared by Publicaciones ML and Métricas ML."""
    if term.kind == "item_id":
        return fields.item_id == term.value, false()
    if term.kind == "promo":
        return fields.item_in(term.mlas or frozenset()), false()
    if term.kind == "digits":

        def same(column: Any) -> ColumnElement:
            return column == term.value

        own = or_(fields.item_id == f"MLA{term.value}", *fields.skus(same))
        return own, same(p.codigo)
    if term.kind == "codigo":
        # upper-cased by the database on both sides, as `_text_in`: Python and Postgres disagree on some letters
        return false(), func.upper(p.codigo) == func.upper(literal(term.value))
    if term.kind == "marca":
        return false(), normalized_text(p.marca) == normalized_text(literal(term.value))
    if term.kind == "ends_with":
        suffix = f"%{escape_like(term.value)}"

        def ends(column: Any) -> ColumnElement:
            return column.ilike(suffix, escape=LIKE_ESCAPE)

        return ends(fields.title), or_(ends(p.descripcion), ends(p.marca), ends(p.codigo))
    if term.kind == "starts_with":
        prefix = f"{escape_like(term.value)}%"

        def starts(column: Any) -> ColumnElement:
            return column.ilike(prefix, escape=LIKE_ESCAPE)

        return starts(fields.title), or_(starts(p.descripcion), starts(p.marca), starts(p.codigo))
    if term.kind == "descripcion":
        return false(), _folded_contains(term.value)(p.descripcion)
    # ponytail: case-insensitive but accent-sensitive; `unaccent` is not installed on the test DB and its presence
    # on production is unverified (`scripts/measure_pubml_p5.py --database-url` reports it)
    pattern = f"%{escape_like(term.value)}%"

    def contains(column: Any) -> ColumnElement:
        return column.ilike(pattern, escape=LIKE_ESCAPE)

    own = or_(contains(fields.title), *fields.skus(contains))
    # Productos' plain search: name and brand without dashes and spaces, the code without dashes (`productos_listing`)
    folded = _folded_contains(term.value)
    product = or_(
        contains(p.codigo),
        contains(p.descripcion),
        folded(p.descripcion),
        folded(p.marca),
        folded(p.codigo, "-"),
    )
    return own, product


def _search_parts(term: SearchTerm, p: Any) -> tuple[ColumnElement, ColumnElement]:
    """`search_parts` on Publicaciones ML's own row: a publication is kept when its own fields match, and its linked
    products whose own fields match (or all of them, when the publication's do)."""
    return search_parts(term, p, publication_fields())


def matching_products(term: SearchTerm) -> Select:
    """The catalog products whose own fields match `term`: one uncorrelated select, so the catalog is scanned once
    per query and each row only tests its links against the set (never an ILIKE per row and linked product)."""
    pp = aliased(ProductoERP, name="pp_q")
    _, product = _search_parts(term, pp)
    return select(pp.item_id).where(product).correlate(None)


def _search(term: SearchTerm) -> ColumnElement:
    """The publication's own fields, or any of its linked products' (`product_links`), so a publication with
    variations in several products is found by each one's name or code."""
    own, _ = _search_parts(term, T.p)
    if term.kind in ("item_id", "promo"):  # no product side
        return own
    return or_(own, has_product(matching_products(term)))


def listing_clauses() -> dict[str, ColumnElement]:
    return {
        "clasica": T.i.listing_type_id == LISTING_CLASSIC,
        "premium": T.i.listing_type_id == LISTING_PREMIUM,
        "catalogo": T.i.catalog_listing.is_(True),
        "full": T.i.logistic_type == FULFILLMENT,
    }


def promo_clauses(started: frozenset[str]) -> dict[str, ColumnElement]:
    """With / without a started promotion (`fetch_mlas_with_started`, the mlwebhook database): the two halves of
    the list, so they always add up to it."""
    # `!= ALL`, not `not_(_item_in)`: SQLAlchemy negates `= ANY` into `!= ANY` (differs from SOME of them).
    without = T.i.item_id != all_(literal(sorted(started), ARRAY(String))) if started else true()
    return {"con_promo": _item_in(started), "sin_promo": without}


def erp_stock(linked: Optional[ColumnElement] = None) -> ColumnElement:
    """The ERP stock of the row (depósito 1 on hand, `productos_erp.stock`, the figure Productos shows): only a link
    in state `linked` gives the row a product -- by default the item-level one (`/items`), or the caller's own test
    (`linked`: a `product_links` row's, for a Producto row) -- so a conflict, no product or a dangling link read NULL
    (unknown), never 0. A source apart from the ML stock (`ml_items` / `ml_user_product_stock`)."""
    return case((T.l.match_status == LINK_LINKED if linked is None else linked, T.p.stock), else_=None)


def stock_clauses() -> dict[str, ColumnElement]:
    # `full_sin_stock` is a real zero: a user product without a stock row has an unknown Full stock, not none.
    # `erp_sin_stock` likewise: a row without a linked product (unknown ERP stock) never matches.
    return {
        "sin_stock": T.i.available_quantity == 0,
        "full_sin_stock": T.st.full_quantity == 0,
        "erp_sin_stock": erp_stock() <= 0,
        "erp_con_stock": erp_stock() > 0,
    }


def stock_total() -> ColumnElement:
    """The ERP stock plus the Full one (owner, 2026-11-10: "el stock del erp, el de full y si querés el total de los
    dos"): the sum of the parts that are known -- a publication with no Full stock row has none there -- and NULL
    (unknown, sorted last) only when neither is. Never our own stock at ML: that is the published quantity."""
    erp, full = erp_stock(), T.st.full_quantity
    return case((and_(erp.is_(None), full.is_(None)), None), else_=func.coalesce(erp, 0) + func.coalesce(full, 0))


def stock_total_of(erp: Optional[int], full: Optional[int]) -> Optional[int]:
    """`stock_total` of one row's figures, as the list and the export show it."""
    return None if erp is None and full is None else (erp or 0) + (full or 0)


def _any_of(clauses: dict[str, ColumnElement], values: tuple[str, ...]) -> ColumnElement:
    return or_(*(clauses[v] for v in values))


def _stores(f: PublicationFilter) -> ColumnElement:
    parts = []
    if f.stores:
        parts.append(T.i.official_store_id.in_(f.stores))
    if f.no_store:
        parts.append(T.i.official_store_id.is_(None))
    return or_(*parts)


_ESCAPES = {"%": "%25", ",": "%2C"}
_ESCAPED = re.compile(r"%(25|2C)")


def encode_key(text: str) -> str:
    """A brand or category key as it travels in a CSV parameter: `%` and `,` percent-escaped, so a name holding a
    comma stays ONE value. The tree and the brand facet hand out keys in this form."""
    return "".join(_ESCAPES.get(char, char) for char in text)


def decode_key(token: str) -> str:
    """The inverse of `encode_key` (a single pass: `%252C` is the text `%2C`)."""
    return _ESCAPED.sub(lambda match: chr(int(match.group(1), 16)), token)


def normalized_text(column: Any) -> ColumnElement:
    """A brand or category as the tree keys it (and the PM pairs are matched): trimmed and upper-cased. No index is
    lost by this: the catalog only has plain btrees on `marca` / `categoria`, which `upper(...)` already bypassed."""
    return func.upper(func.trim(func.coalesce(column, "")))


def _text_in(column: Any, wanted: tuple[str, ...]) -> ColumnElement:
    """`marcas` / `categorias`: the value as the tree keys it (trimmed, upper-cased; `NO_GROUP` for none), so the
    node of a brand and the filter that lists its publications agree on which rows they mean."""
    # upper-cased by the database too, never by Python: the two disagree on some letters (the sharp s), and the
    # tree's keys come from the database
    values = [normalized_text(literal(decode_key(w))) for w in wanted if w != NO_GROUP]
    parts = []
    if values:
        parts.append(normalized_text(column).in_(values))
    if NO_GROUP in wanted:
        parts.append(normalized_text(column) == "")
    return or_(*parts)


def _subcategorias_in(f: PublicationFilter, p: Any = T.p) -> ColumnElement:
    parts = []
    if f.subcategorias:
        parts.append(p.subcategoria_id.in_(f.subcategorias))
    if f.no_subcategoria:
        parts.append(p.subcategoria_id.is_(None))
    return or_(*parts)


def _pm(f: PublicationFilter, p: Any = T.p) -> ColumnElement:
    if f.pm_pairs is None:
        raise RuntimeError("`pms` must be resolved to pairs (listing.resolve_pm_pairs) before building the query")
    if not f.pm_pairs:
        return false()  # a PM that owns no (marca, categoria) pair matches nothing, never everything
    return tuple_(normalized_text(p.marca), normalized_text(p.categoria)).in_(list(f.pm_pairs))


def pm_group_in(group: str, p: Any = T.p, resolved: Optional[tuple[tuple[str, str], ...]] = None) -> ColumnElement:
    """`pm_grupo`: the rule of the tree's PM level (`ml_daily_metrics.groups.pm_pairs`, the very same subquery), so
    a PM node's filter selects exactly the publications the node counts.

    With its pairs `resolved` (`listing.resolve_pm_pairs`), a list of constants: the correlated EXISTS over the
    `pm_pairs` aggregate is estimated at one row, and the planner then re-ran the whole facets join once per pair
    (10 s for a 12-pair PM on the 25k seed)."""
    if resolved is not None:
        owned = tuple_(func.upper(p.marca), func.upper(p.categoria)).in_(list(resolved)) if resolved else false()
        if group == NO_GROUP:
            # NOT EXISTS of a NULL brand or category is true: so is NOT of an unknown IN
            return not_(func.coalesce(owned, false()))
        return owned
    pairs = pm_pairs("pm_group_pairs")
    owns = select(1).where(
        pairs.c.marca == func.upper(p.marca),
        pairs.c.categoria == func.upper(p.categoria),
    )
    if group == NO_GROUP:
        return ~exists(owns)
    return exists(owns.where(pairs.c.usuario_id == int(group)))


def _event(f: PublicationFilter) -> ColumnElement:
    where = [T.e.item_id == T.i.item_id, T.e.event_type.in_(f.event_types)]
    if f.event_since is not None:
        where.append(T.e.observed_at >= func.now() - literal(f.event_since, Interval))
    return exists(select(1).where(*where))


# --- Productos' "Filtros de Presencia" ----------------------------------------------------------------------------
#
# The params and meaning of `GET /productos` (`productos_listing.listar_productos`), as EXISTS over the row's linked
# product (`T.p`), so no join is added to the base select and nothing can multiply a row (a product has one
# `productos_pricing` row but may have several Tienda Nube variants). A product without a `productos_pricing` row
# reads "sin" like in Productos; a publication without a linked product has no product to ask, so it matches
# neither side. Mejor oferta is keyed by the MLA (`ofertas_ml`): the publication list asks it of each publication,
# the Producto view (`oferta_per_product`) of the product, any of its publications, as Productos does.


def product_pricing(name: str) -> Any:
    """Productos' pricing row of a product (`productos_pricing`) aliased `name`, for a view module that joins it
    itself (`stats`): the catalog models are named here only (`test_static_guards`)."""
    return aliased(ProductoPricing, name=name)


def erp_stock_per_product() -> Select:
    """`(item_id, stock)` of every product with ERP stock (`productos_erp.stock` > 0), for the daily stock photo
    (`stock_snapshot`): the catalog models are named here only (`test_static_guards`)."""
    return select(ProductoERP.item_id, ProductoERP.stock).where(ProductoERP.stock > 0)


def _pricing_flag(flag: Any, on: bool, p: Any) -> ColumnElement:
    pp = aliased(ProductoPricing, name="pp")
    flagged = exists(select(1).where(pp.item_id == p.item_id, flag(pp).is_(True)))
    return flagged if on else and_(p.item_id.isnot(None), ~flagged)


def _precio(on: bool, p: Any) -> ColumnElement:
    pp = aliased(ProductoPricing, name="pp")
    priced = exists(select(1).where(pp.item_id == p.item_id, pp.precio_lista_ml.isnot(None)))
    return priced if on else and_(p.item_id.isnot(None), ~priced)


def _markup_sign(column: str, positive: bool, p: Any) -> ColumnElement:
    """Productos' rule: positive is > 0, negative < 0; zero, NULL or no pricing row match neither side."""
    pp = aliased(ProductoPricing, name="pp")
    markup = getattr(pp, column)
    return exists(select(1).where(pp.item_id == p.item_id, markup > 0 if positive else markup < 0))


def _audited(f: PublicationFilter, p: Any) -> ColumnElement:
    a = aliased(Auditoria, name="a")
    where = [a.item_id == p.item_id, es_de_producto(a)]  # item_id is a product only on these rows
    if f.audit_users:
        where.append(a.usuario_id.in_(f.audit_users))
    if f.audit_kinds:
        # through the ORM column, which stores the member name the value maps to
        where.append(a.tipo_accion.in_([TipoAccion(kind) for kind in f.audit_kinds]))
    if f.audit_since is not None:
        where.append(a.fecha >= f.audit_since)
    if f.audit_until is not None:
        where.append(a.fecha <= f.audit_until)
    return exists(select(1).where(*where))


def current_offer(o: Any) -> list[ColumnElement]:
    return [o.fecha_desde <= func.current_date(), o.fecha_hasta >= func.current_date(), o.pvp_seller.isnot(None)]


def _oferta(on: bool, per_product: bool) -> ColumnElement:
    o = aliased(OfertaML, name="o")
    own = exists(select(1).where(o.mla == T.i.item_id, *current_offer(o)))
    if per_product:
        # one of the row's products (`product_links`) has an offer; a row with no product has only itself
        mine = product_links("pl_oferta")
        of_product = exists(
            select(1).select_from(mine).where(mine.c.item_id == T.i.item_id, product_has_offer(mine.c.producto_item_id))
        )
        linked = has_product()
        return or_(and_(linked, of_product if on else ~of_product), and_(~linked, own if on else ~own))
    return own if on else ~own


def product_has_offer(product_id: Any) -> ColumnElement:
    """Mejor oferta of a PRODUCT, as Productos asks it: one of the publications linked to it has a current offer."""
    o, sibling = aliased(OfertaML, name="o_product"), product_links("pl_offer_sibling")
    return exists(
        select(1)
        .select_from(sibling)
        .join(o, o.mla == sibling.c.item_id)
        .where(sibling.c.producto_item_id == product_id, *current_offer(o))
    )


def _tienda_nube_in(state: str, p: Any) -> ColumnElement:
    tn = aliased(TiendaNubeProducto, name="tn")
    active = select(1).where(tn.item_id == p.item_id, tn.activo.is_(True))
    if state == "con_descuento":
        return exists(active.where(tn.promotional_price > 0))
    if state == "sin_descuento":
        return exists(active.where(or_(tn.promotional_price.is_(None), tn.promotional_price == 0)))
    return and_(p.stock > 0, ~exists(active))


def _estado_mla_in(state: str, p: Any) -> ColumnElement:
    """Productos' "Estado MLA" of the product, over its linked publications (`product_links`): "activa" has at least
    one active, "pausada" has some and none active. As Productos reads the ERP status, a publication with no status
    counts as active; a deleted one (`deleted`) as not active, whatever status it kept."""
    pl, pi = product_links("pl_estado_mla"), aliased(MlItem, name="pi_estado_mla")
    publications = (
        select(1)
        .select_from(pl)
        .join(pi, pi.item_id == pl.c.item_id)
        .where(pl.c.producto_item_id == p.item_id, pi.never_existed.isnot(True))
    )
    active = exists(publications.where(not_(deleted(pi)), or_(pi.status == "active", pi.status.is_(None))))
    return active if state == "activa" else and_(exists(publications), ~active)


def _ingreso(valor: Optional[str]) -> Optional[str]:
    if valor is not None and valor not in ingresos_stock.TIPOS:
        raise FilterError("ingreso", f"one of {', '.join(ingresos_stock.TIPOS)}")
    return valor


def product_flag_conditions(f: PublicationFilter, p: Any) -> list[ColumnElement]:
    """The presence toggles that are the PRODUCT's (its pricing flags, list price, Tienda Nube, sync date, Productos'
    markup signs, its audit trail), on the catalog row `p`."""
    where = []
    if f.rebate is not None:
        where.append(_pricing_flag(lambda pp: pp.participa_rebate, f.rebate, p))
    if f.web_transf is not None:
        where.append(_pricing_flag(lambda pp: pp.participa_web_transferencia, f.web_transf, p))
    if f.out_of_cards is not None:
        where.append(_pricing_flag(lambda pp: pp.out_of_cards, f.out_of_cards, p))
    if f.tienda_nube is not None:
        where.append(_tienda_nube_in(f.tienda_nube, p))
    if f.precio is not None:
        where.append(_precio(f.precio, p))
    if f.nuevos:
        where.append(p.fecha_sync >= func.now() - timedelta(days=7))
    if f.ingreso:
        where.append(ingresos_stock.condicion_ingreso(p.item_id, f.ingreso, f.ingreso_dias))
    if f.estado_mla is not None:
        where.append(_estado_mla_in(f.estado_mla, p))
    where.extend(_markup_sign(column, positive, p) for column, positive in f.markup_signs)
    if f.audits:
        where.append(_audited(f, p))
    return where


def presence_conditions(f: PublicationFilter) -> list[ColumnElement]:
    where = []
    if product_flag_conditions(f, T.p):  # built only to know whether `f` asks any; one list, no copy to drift
        # one of the publication's linked products has them all (variations of different products: any of them)
        where.append(_any_linked_product(lambda p, _product_id: and_(*product_flag_conditions(f, p))))
    if f.oferta is not None:
        where.append(_oferta(f.oferta, f.oferta_per_product))
    if f.mla_scope is not None:
        where.append(_item_in(f.mla_scope))
    if f.mla_exclude is not None:
        where.append(promo_clauses(f.mla_exclude)["sin_promo"])
    if f.hay_mejores_ofertas is True:
        where.append(_hay_mejores_ofertas())
    if f.hay_mejores_excluido is True:
        where.append(_hay_mejores_excluido())
    return where


def _hay_mejores_ofertas() -> ColumnElement:
    """Publications whose seller-promotions row has hay_mejores_ofertas = true."""
    return exists(
        select(literal(1)).where(
            MlItemSellerPromotions.item_id == T.i.item_id,
            MlItemSellerPromotions.hay_mejores_ofertas.is_(True),
        )
    )


def _hay_mejores_excluido() -> ColumnElement:
    """Publications opted out of hay_mejores (`hay_mejores_excluido = true`)."""
    return exists(
        select(literal(1)).where(
            MlItemSellerPromotions.item_id == T.i.item_id,
            MlItemSellerPromotions.hay_mejores_excluido.is_(True),
        )
    )


def _item_in(mlas: frozenset[str]) -> ColumnElement:
    """The publication is one of `mlas`: one array parameter, as `_colors` (a promo can hold thousands of MLAs).

    Compared on `item_id || ''`, never on the bare column: a bare `item_id = ANY(...)` is an index condition of
    `ml_items_pkey`, which prices it as one btree descent per MLA for every probe. When a product filter (PM,
    brand, category) underestimates its rows, the planner then probes `ml_items` once per linked publication
    through `ix_ml_items_last_trigger` by its non-leading `item_id` instead, a whole-index walk per row: PM + a
    promo DEAL went over the list's `statement_timeout` (2026-11-12). As an expression it is a plain hashed filter
    (a constant array of 9 or more values is hashed once), so the probe stays `ml_items_pkey` by `item_id`."""
    return T.i.item_id.concat("") == any_(literal(sorted(mlas), ARRAY(String))) if mlas else false()


def conditions(f: PublicationFilter, skip: Optional[str] = None) -> list[ColumnElement]:
    """The WHERE of a filter. `skip` names an axis (one of `AXES`) whose own selection is left out: a facet
    counts the rows each of ITS values would give while every other filter still applies. Skipping `status` also
    lifts the default hiding of gone items, so their count can be offered as the `gone` value."""
    where: list[ColumnElement] = [T.i.never_existed.isnot(True)]
    if f.sin_mla:
        where.append(false())  # a publication is an MLA: none is "without MLA"
    if skip != "status":  # the status facet offers every status, `gone` included, whatever is selected
        where.append(_status(f))
    if f.q is not None:
        where.append(_search(f.q))
    if (f.stores or f.no_store) and skip != "stores":
        where.append(_stores(f))
    catalog = replace(f, marcas=()) if skip == "marcas" else f  # the brand facet counts every brand
    if catalog_conditions(catalog, T.p):
        where.append(_catalog_match(catalog))
    if f.producto is not None:
        where.append(has_product([f.producto]))
    if f.products is not None:
        where.append(has_product(list(f.products)))
    if f.sin_producto:
        where.append(~has_product())
    if f.family_id is not None:
        where.append(T.i.family_id == f.family_id)
    if f.listing and skip != "listing":
        where.append(_any_of(listing_clauses(), f.listing))
    if f.listing_exclude and skip != "listing":
        # a NULL listing type matches no type, so it is never excluded (`coalesce`: NOT NULL would drop the row)
        where.append(not_(func.coalesce(_any_of(listing_clauses(), f.listing_exclude), false())))
    if f.link and skip != "link":
        where.append(_link(f))
    if f.stock and skip != "stock":
        where.append(_any_of(stock_clauses(), f.stock))
    if f.event_types:
        where.append(_event(f))
    if f.colors or f.no_color:
        where.append(_colors(f))
    where.extend(presence_conditions(f))
    return where


def _colors(f: PublicationFilter, product: Any = None) -> ColumnElement:
    """A publication's color is its EFFECTIVE one: its own (`item_color_ids`), otherwise one of its linked products'
    (`product_links`) painted one of `colors`; `sin_color`, it has no own color and no linked product or one that is
    not painted. `product`: the product id column of a row that is a product, not a publication
    (`product_conditions`): the product's own color, always."""
    if f.color_ids is None or f.colored_ids is None:
        raise RuntimeError("`colores` must be resolved (ml_publication_colors.resolve_color_filter) before the query")
    painted, colored = list(f.color_ids), list(f.colored_ids)
    own = T.i.item_id == any_(literal(list(f.item_color_ids), ARRAY(String)))
    no_own = T.i.item_id != all_(literal(list(f.item_colored_ids), ARRAY(String)))
    clauses = []
    if f.colors:
        clauses.append(
            or_(own, and_(no_own, has_product(painted)))
            if product is None
            else product == any_(literal(painted, ARRAY(Integer)))
        )
    if f.no_color:
        clauses.append(
            and_(no_own, or_(~has_product(), has_product(outside=colored)))
            if product is None
            else product != all_(literal(colored, ARRAY(Integer)))
        )
    return or_(*clauses)


def build_base_select(f: PublicationFilter, *columns: Any, skip: Optional[str] = None) -> Select:
    """`SELECT <columns> FROM ml_items i LEFT JOIN ... WHERE <filter>`; no ORDER BY, no paging."""
    return select(*columns).select_from(joined()).where(*conditions(f, skip))


# --- Productos' "Sin MLA" (the Producto view, `con_mla=false`) -----------------------------------------------------
#
# The ERP products no publication is linked to. "Has an MLA" is this screen's source of truth, the link table: a
# `linked` row at ANY variation (an item with variations links each variation, never the item level). Productos reads
# the ERP mirror of the published items instead, so the two counts can differ. As in Productos, the
# products in `items_sin_mla_banlist` and in `producto_banlist` (active, by item id or EAN -- the product code) are
# left out. There is no publication row here, so only the filters that read the product apply; a filter about
# publications is refused naming its parameter, never silently ignored.

# Stock chips that read the product (`productos_erp.stock`) and so keep a meaning without a publication.
PRODUCT_STOCK = {"erp_sin_stock": lambda: T.p.stock <= 0, "erp_con_stock": lambda: T.p.stock > 0}


def publication_filter_in(f: PublicationFilter) -> Optional[str]:
    """The parameter of the first filter of `f` that asks something of the publications, None when there is none."""
    asked = (
        ("q", f.q is not None and f.q.kind == "item_id"),
        ("estado", bool(f.status)),
        ("estado_excluir", bool(f.status_exclude)),
        ("tiendas", bool(f.stores or f.no_store)),
        ("familia", f.family_id is not None),
        ("sin_producto", f.sin_producto),
        ("tipo", bool(f.listing)),
        ("tipo_excluir", bool(f.listing_exclude)),
        ("vinculo", bool(f.link)),
        ("stock", any(value not in PRODUCT_STOCK for value in f.stock)),
        ("evento", bool(f.event_types)),
        ("con_oferta", f.oferta is not None),
        ("promo_tipos", f.mla_scope is not None),
        ("promo_aplicada", f.mla_exclude is not None),
        ("hay_mejores_ofertas", f.hay_mejores_ofertas is True),
        ("hay_mejores_excluido", f.hay_mejores_excluido is True),
    )
    return next((name for name, on in asked if on), None)


def _product_search(term: SearchTerm, p: Any = T.p) -> ColumnElement:
    """`_search` without the publication's columns: the product's code, name and brand. An MLA id has no product
    side, so it is looked for as plain text there."""
    if term.kind == "item_id":
        term = SearchTerm("text", term.value)
    return _search_parts(term, p)[1]


def uncatalogued_conditions(f: PublicationFilter, p: Any) -> list[ColumnElement]:
    """`f` on the products with no catalog row (the PCs' bases: `p` has their code, name, brand, category and
    subcategory). A filter on something only the catalog, its prices or its publications say leaves them out."""
    unanswerable = (
        publication_filter_in(f) is not None
        or bool(f.stock)
        or (bool(f.colors) and not f.no_color)
        or bool(product_flag_conditions(f, T.p))
    )
    if unanswerable:
        return [false()]
    where = catalog_conditions(f, p)
    if f.producto is not None:
        where.append(p.item_id == f.producto)
    if f.products is not None:
        where.append(_one_of(p.item_id, f.products))
    if f.q is not None:
        where.append(_product_search(f.q, p))
    return where


CAT_PRODUCCION = 72  # one of `erp_sync.CATEGORIAS_EXCLUIDAS`


def _listed_products() -> Select:
    """The products with some publication the screen lists when no filter is on: not deleted, not a ghost, linked at the
    item level or by a live variation. No publication brings the rest of the catalog: deleted, or never had one.
    Uncorrelated, so it is read once and hashed."""
    link, var = _link_aliases("pl_listed")
    item = aliased(MlItem, name="pi_listed")
    return _live_links(link, var, link.producto_item_id).join(item, _still_there(item, link))


def _still_there(item: Any, link: Any) -> ColumnElement:
    """`item` is the publication of `link`, and it is not deleted nor a ghost."""
    return and_(item.item_id == link.item_id, item.never_existed.isnot(True), not_(deleted(item)))


def published_products(products: Optional[list[int]] = None) -> Select:
    """The products linked to some publication that is still there, by whichever variation: one that is gone, or that we
    never stored, says nothing of the publication. Uncorrelated, as `_listed_products`. `products` reads only theirs."""
    link = aliased(MlItemProductLink, name="pl_published")
    item = aliased(MlItem, name="pi_published")
    published = (
        select(link.producto_item_id)
        .join(item, _still_there(item, link))
        .where(link.producto_item_id.isnot(None), link.match_status == LINK_LINKED)
    )
    return published if products is None else published.where(link.producto_item_id.in_(products))


def without_listed_publication() -> ColumnElement:
    """No publication the screen lists carries the product, so the audit lists it on its own: its stock would be nowhere
    else. Wider than "Sin MLA" (`to_publish`): the product of a variation that is gone is here, published or not."""
    return T.p.item_id.not_in(_listed_products())


def ever_linked(p: Any = T.p) -> ColumnElement:
    """Some publication is or was linked to the product. On a product of "Sin MLA": all of them were deleted."""
    link = aliased(MlItemProductLink, name="l_any")
    return exists(select(1).where(link.producto_item_id == p.item_id, link.match_status == LINK_LINKED))


def to_publish() -> ColumnElement:
    """The product has to be published: it never was, or it has stock and all its publications were deleted (owner,
    2026-12-28)."""
    return or_(~ever_linked(), and_(T.p.stock > 0, T.p.item_id.not_in(published_products())))


def _without_mla(audited: bool = False) -> list[ColumnElement]:
    if audited:
        return [without_listed_publication(), or_(~not_for_sale(), hidden_pc_part(), in_production())]
    return [to_publish(), ~not_for_sale(), ~product_banlisted(), ~sin_mla_banlisted()]


def not_for_sale() -> ColumnElement:
    """Inactive, or its GBP category moved to PRODUCCIÓN (#2738): not offered to publish."""
    return or_(T.p.activo.is_(False), T.p.oculto_por_categoria.is_(True))


def hidden_pc_part() -> ColumnElement:
    """A PC's part that is not for sale: a PC's stock is its parts', so theirs has to be seen or it is nowhere."""
    return and_(not_for_sale(), T.p.item_id.in_(PC_PARTS))


def in_production() -> ColumnElement:
    """An active product of GBP's PRODUCCIÓN category: the sale lists hide it, the audit values its stock and says what
    it is (owner, 2026-12-24). The other categories `erp_sync` hides have no stock and are still left out."""
    item = aliased(TBItem, name="i_production")
    category = select(item.cat_id).where(item.item_id == T.p.item_id).order_by(item.comp_id).limit(1).scalar_subquery()
    # IS TRUE: a product with no category in the ERP mirror is not of PRODUCCIÓN, never NULL
    return and_(T.p.activo.isnot(False), (category == CAT_PRODUCCION).is_(true()))


def product_banlisted() -> ColumnElement:
    """The product is in the Banlist (`producto_banlist`, active, by item id or EAN): admins take it out of the sale
    lists and exports by hand. It says nothing of its stock."""
    banned = aliased(ProductoBanlist, name="pb")
    # Two probes, not one OR inside: each one rides its own unique index.
    return or_(
        exists(select(1).where(banned.activo.is_(True), banned.item_id == T.p.item_id)),
        exists(select(1).where(banned.activo.is_(True), banned.ean == T.p.codigo)),
    )


def sin_mla_banlisted(p: Any = T.p) -> ColumnElement:
    """The product is in the "Sin MLA" ban list: it is not to be published. It says nothing of its stock."""
    sin_mla_banned = aliased(ItemSinMLABanlist, name="smb")
    return exists(select(1).where(sin_mla_banned.item_id == p.item_id))


def product_conditions(f: PublicationFilter, *, audited: bool = False) -> list[ColumnElement]:
    """The WHERE of the "Sin MLA" products over `productos_erp` (`T.p`: never published, or with stock and all their
    publications deleted), when `audited` with every one the audit
    values too: the ones with all their publications deleted whatever their stock, the ones of both ban lists,
    PRODUCCIÓN's and the PCs' parts
    that are not for sale; `FilterError` for a publication filter."""
    refused = publication_filter_in(f)
    if refused is not None:
        raise FilterError(refused, "does not apply to the products without MLA (con_mla=false)")
    return [*_without_mla(audited), *_own_conditions(f)]


def _own_conditions(f: PublicationFilter) -> list[ColumnElement]:
    """The filters of `f` on a product that has no publication (`T.p`): the ones about the product."""
    where: list[ColumnElement] = []
    if f.producto is not None:  # one product (the product panel asks its row this way)
        where.append(T.p.item_id == f.producto)
    if f.products is not None:
        where.append(_one_of(T.p.item_id, f.products))
    if f.q is not None:
        where.append(_product_search(f.q))
    if f.marcas:
        where.append(_text_in(T.p.marca, f.marcas))
    if f.categorias:
        where.append(_text_in(T.p.categoria, f.categorias))
    if f.subcategorias or f.no_subcategoria:
        where.append(_subcategorias_in(f))
    if f.pms:
        where.append(_pm(f))
    if f.pm_group is not None:
        where.append(pm_group_in(f.pm_group, T.p, f.pm_group_pairs))
    if f.stock:
        where.append(or_(*(PRODUCT_STOCK[value]() for value in f.stock)))
    if f.colors or f.no_color:
        where.append(_colors(f, T.p.item_id))
    # what is left of the presence toggles: the product's own (`oferta` and the promo scope are refused above)
    where.extend(product_flag_conditions(f, T.p))
    return where


def product_select(f: PublicationFilter, *columns: Any, audited: bool = False) -> Select:
    """`SELECT <columns> FROM productos_erp p WHERE <the "Sin MLA" filter>`; no ORDER BY, no paging."""
    return select(*columns).select_from(T.p).where(*product_conditions(f, audited=audited))


def lists_unpublished(f: PublicationFilter) -> bool:
    """Whether the Producto view lists, among its rows, the active products without publications (owner, 2026-12-28):
    unless `f` asks something of the publications, which they cannot answer. "Sin MLA" has its own rows
    (`product_select`). "Estado MLA" is a product's filter that asks about its publications."""
    return not f.sin_mla and not f.con_mla and f.estado_mla is None and publication_filter_in(f) is None


def unpublished_select(f: PublicationFilter, *columns: Any) -> Select:
    """`SELECT <columns>` of the products the Producto view lists on their own (`lists_unpublished`): no publication
    of the screen carries them, with or without stock, and the exclusions of "Sin MLA" apply."""
    for_sale = (~not_for_sale(), ~product_banlisted(), ~sin_mla_banlisted())
    return select(*columns).select_from(T.p).where(without_listed_publication(), *for_sale, *_own_conditions(f))


def all_deleted() -> ColumnElement:
    """The product had publications and none of them is still there: the mark "Publicaciones borradas"."""
    return and_(ever_linked(), T.p.item_id.not_in(published_products()))


def product_colors_only(f: PublicationFilter) -> PublicationFilter:
    """`f` with the color filter on the product's color only (`color_per_product`): the Producto view's rows."""
    return replace(f, color_per_product=True, item_color_ids=(), item_colored_ids=())


# --- The Auditoría de stock's catalog reads (`stock_audit`) -------------------------------------------------------------
#
# The audit values each product's stock at its catalog cost and tells a notebook variant from a pack by the ERP
# category of its components. Those reads are built here, the view's catalog extraction module, so `stock_audit` only
# runs them and never names the catalog or the ERP mirror itself.

# The notebook category's subcategories that are accessories, not notebooks (`producto_specs.campos`).
NOTEBOOK_ACCESSORY_SUBCATEGORIES = SUBCATEGORIAS_EXCLUIDAS


def catalog_products_select(ids: list[int]) -> Select:
    """`(item_id, codigo, descripcion, marca, stock, costo, moneda_costo)` of the catalog products `ids`."""
    p = T.p
    return select(p.item_id, p.codigo, p.descripcion, p.marca, p.stock, p.costo, p.moneda_costo).where(
        p.item_id.in_(ids)
    )


def erp_categories_select(ids: list[int]) -> Select:
    """`(item_id, cat_id, subcat_id)` of `ids` in the ERP item mirror, its first row by company (`comp_id`), as
    `producto_maestro` reads a product's category."""
    return (
        select(TBItem.item_id, TBItem.cat_id, TBItem.subcat_id)
        .where(TBItem.item_id.in_(ids))
        .distinct(TBItem.item_id)
        .order_by(TBItem.item_id, TBItem.comp_id)
    )
