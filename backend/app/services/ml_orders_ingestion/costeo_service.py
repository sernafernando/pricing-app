"""Frozen per-item cost snapshot writer (ml-ventas-modo-logistico, PR3).

`congelar()` is called from `ingestion_service.upsert_order` AFTER
`_upsert_item_row` for every item on the order (design D4/D5). It is
INSERT-only via `ON CONFLICT DO NOTHING` on `(order_id, item_id,
variation_id)`: a re-ingestion of an order that was already costed NEVER
rewrites the frozen snapshot, even if the ERP cost, its IVA rate, or the
exchange rate changed since — see the module docstring on
`models/ml_order_item_costo.py`.

Linkage (design D6): ML `item_id` is an MLA string
(`MlOrderItemOps.item_id` / `OrderItemOpsDTO.item_id`); `ProductoERP.item_id`
is an ERP integer. They are NEVER joined directly. The path is:

    item.item_id (MLA) -> PublicacionML.mla -> PublicacionML.item_id (int)
                                                        -> ProductoERP.item_id

with a fallback when no publication links that MLA:

    item.seller_sku -> ProductoERP.codigo
    item.seller_sku -> ProductoERP.item_id   (numeric SKU, only if no code matched)

Absence at any step means UNKNOWN -- no row is written for that item.

The normal cost (sell-in-costo-si T3 PR 7, S13) is the cost in force on the
SALE date as THE reader resolves it (`costo_si.lote.en_fechas`): costo SI,
or the list cost when the product has none (Q1; 0 or less is no cost, never
free goods), in the product's cost currency at that date's USD rate (L18),
a combo as its components x quantity (S11, L19). An unknown cost writes no
row. The TP list-8 cost keeps its own current-price path (D3). A later
costo SI change re-freezes the row (`recongelar_costo_si`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from app.core.constants import BUSINESS_TIMEZONE
from app.models.item_cost_list import ItemCostList
from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.producto import ProductoERP
from app.models.publicacion_ml import PublicacionML
from app.services.combos.componentes import combos_disponibles, componentes_para_costo_de
from app.services.costo_si import lote
from app.services.ml_orders_ingestion.mapper import OrderItemOpsDTO
from app.services.ml_orders_ingestion.recongelar_costo_si import (
    FUENTE_COSTO_SI_COMBO,
    FUENTE_COSTO_SI_PUB,
    FUENTE_COSTO_SI_SKU,
)
from app.services.tn_publish_core.resolve import (
    latest_usd_rate_with_date,
)

logger = logging.getLogger(__name__)

# `ProductoERP.item_id` is a 32-bit integer column; a longer numeric SKU
# (an EAN, say) can never be an item id and must not reach the id lookup.
_MAX_ITEM_ID = 2_147_483_647

# WHICH of design D6's two linkage paths resolved the product. Stamping a
# single `"erp"` for both made the column useless for the one question it
# gets asked: when a cost looks wrong, was it the authoritative publication
# link or the SKU fallback that picked this product?
FUENTE_PUBLICACION = "erp_publicacion"
FUENTE_SKU = "erp_sku"

# Written ONLY by `app/scripts/backfill_costo_congelado.py`, NEVER by
# `congelar()` below. A backfilled row must stay forever tellable from a
# live-frozen one: it was costed from a DATED `ItemCostListHistory` row
# (`costo_fecha` set), never from the current `ProductoERP.costo` these two
# `congelar()`-side constants mean. Same linkage split as
# `FUENTE_PUBLICACION`/`FUENTE_SKU` above, just for the history path.
FUENTE_BACKFILL_PUBLICACION = "hist_publicacion"
FUENTE_BACKFILL_SKU = "hist_sku"

# A pack/combo/kit HAS NO COST OF ITS OWN. It is not something anyone
# buys, so the ERP will never carry a purchase cost for it, and the zero
# sitting in its cost history is a CONSEQUENCE of that, not a data-entry
# oversight (measured: packs and combos account for 3.470 of the 4.249
# sales the backfill could not cost). Its cost is the sum of its
# components, resolved from `combo_componentes`. Stamped distinctly so a
# reader can always tell a SUMMED cost from a READ one.
FUENTE_BACKFILL_COMBO = "hist_combo"

# Live-path counterpart of `FUENTE_BACKFILL_COMBO` -- a combo costed by
# summing its CURRENT components' `ProductoERP.costo` (never a dated
# history row; the dated path stays exclusive to the backfill per the
# module docstring above).
FUENTE_COMBO = "combo"

# TP-Link cost (cost list 8) written by `congelar()` next to the normal
# cost: the item's OWN current list-8 price, or the sum of its components'
# list-8 prices for a combo that has none of its own.
FUENTE_TP_INGESTA = "lista8_ingesta"
FUENTE_TP_COMBO = "lista8_ingesta_combo"

# The TP-Link cost list -- same id `app/scripts/_tplink_metricas_core.py`
# binds as `TPLINK_COSLIS_ID` (not imported from there: a service must not
# depend on a script module).
TPLINK_COSLIS_ID = 8

# `tb_item_cost_list.curr_id` -> currency. Anything else (including NULL)
# is an UNKNOWN currency and leaves the TP cost NULL -- unlike the list-8
# metrics job, which treats every non-USD id as ARS.
_MONEDA_POR_CURR_ID = {1: "ARS", 2: "USD"}


def tiene_costo_propio(producto: ProductoERP) -> bool:
    """Whether `producto.costo` is a REAL cost, not a hole in the ERP.

    `erp_sync.sincronizar_erp` reads `coslis_price` with
    `convertir_a_numero(producto_data.get("coslis_price", 0))` -- default
    `0`, never `None`. So a product with no cost row in the ERP (a
    pack/combo/kit is the dominant case: nobody buys a pack, so the ERP
    never carries a purchase cost for it) lands in `productos_erp.costo`
    as `0.0`, NEVER as `NULL`. `producto.costo is None` alone is therefore
    the wrong test on THIS field -- it is only ever true for a row this
    service itself has not synced yet, not for the "no cost" case the sync
    actually produces.

    Same criterion `tiene_precio`
    (`app/services/ml_orders_ingestion/list_history.py`) already applies to
    `ItemCostListHistory.iclh_price` -- that predicate's own docstring:
    "A NULL or <= 0 `iclh_price` is a HOLE in the ERP, not a product that
    became free." `producto.costo` is a different column on a different
    model, so the two predicates cannot share code, only the rule.
    """
    if producto.costo is None:
        return False
    try:
        return Decimal(str(producto.costo)) > 0
    except InvalidOperation:
        return False


def tiene_iva_conocido(producto: ProductoERP) -> bool:
    """Whether `producto.iva` is a REAL, known rate -- distinct in
    REASONING from `tiene_costo_propio` even though the check has the same
    shape (`NULL` or `<= 0` -> unknown), because a `0` means something
    different on each column.

    `erp_sync.sincronizar_erp` reads `IVA` with
    `convertir_a_numero(producto_data.get("IVA", 0))` -- default `0`, never
    `None`, same as `coslis_price`. So a product with no IVA row in the ERP
    lands in `productos_erp.iva` as `0.0`, NEVER as `NULL`.

    Unlike a missing `costo`, a `0` IVA is not automatically an ERP hole --
    it CAN be a legitimate rate for a product genuinely exento. This
    business decided otherwise: the product owner stated plainly that this
    business "no vendemos exentos" (we do not sell IVA-exempt products), so
    a `0` IVA is treated as unknown here on that business rule, NOT as a
    universal accounting truth. If that ever changes -- this business
    starts selling exento products -- this predicate is exactly what needs
    revisiting, and this docstring is the pointer to why it exists."""
    if producto.iva is None:
        return False
    try:
        return Decimal(str(producto.iva)) > 0
    except InvalidOperation:
        return False


@dataclass(frozen=True)
class _ResolvedCost:
    """Everything needed to freeze ONE item's snapshot, always complete.

    There is no partially-resolved variant on purpose. When the linkage,
    the cost, the IVA rate or the exchange rate cannot be resolved,
    `_resolve_cost_en_fecha` returns `None` for the item as a whole and no row is
    written at all -- "unknown is not zero", and never a half-frozen row
    that reads like a real one."""

    costo_origen: Decimal
    moneda: str
    tipo_cambio: Optional[Decimal]
    tipo_cambio_fecha: Optional[Any]
    costo_unitario_ars: Decimal
    iva_pct: Decimal
    fuente: str
    producto_item_id: int


@dataclass(frozen=True)
class _ResolvedTpCost:
    """The TP-Link (list 8) cost for one item, always complete -- an item
    whose list-8 cost cannot be resolved gets `None` and every `costo_tp_*`
    column stays NULL (the "Total TP incomplete" flag)."""

    costo_origen: Decimal
    moneda: str
    tipo_cambio: Optional[Decimal]
    costo_unitario_ars: Decimal
    fuente: str


def _insert_stmt(db: Session, table: Any) -> Any:
    """Same dialect-appropriate `INSERT ... ON CONFLICT` selection as
    `ingestion_service._insert_stmt` -- both PostgreSQL (production) and
    SQLite (`tests/conftest.py`'s in-memory test DB) support
    `on_conflict_do_nothing` with the same call shape."""
    dialect_name = db.bind.dialect.name if db.bind is not None else "postgresql"
    if dialect_name == "sqlite":
        return sqlite.insert(table)
    return postgresql.insert(table)


def _productos_por_item(db: Session, items: Sequence[OrderItemOpsDTO]) -> Dict[int, tuple[ProductoERP, str]]:
    """Every item's `ProductoERP`, resolved in at most FOUR queries for the whole
    order instead of up to three PER ITEM.

    This runs inside `upsert_order`, which the reconciliation sweep calls
    over thousands of orders -- "an order has few items" is not the bound
    that matters, few-items x thousands-of-orders is. This module already
    pays that discipline for the existence guard; resolving the product any
    other way would break the same rule two lines below its own comment.

    Linkage per design D6: the MLA (`item_id`) through `PublicacionML` to
    `ProductoERP.item_id`, falling back to `seller_sku` -> `ProductoERP
    .codigo`, and last to a numeric `seller_sku` -> `ProductoERP.item_id`
    (sellers often type the ERP item id as the SKU of a listing that is not
    in `publicaciones_ml` yet). The code always wins over the item id. A
    numeric SKU must spell the id exactly: '0319' is ambiguous, so it
    matches nothing and is logged. The MLA string is NEVER joined against
    the ERP integer id directly. An item that resolves through none of these
    is simply absent from the returned map -- an UNKNOWN, not an error.
    """
    mlas = {item.item_id for item in items if item.item_id}
    skus = {item.seller_sku for item in items if item.seller_sku}

    publicaciones: Dict[str, int] = {}
    if mlas:
        publicaciones = {
            row.mla: row.item_id
            for row in db.query(PublicacionML.mla, PublicacionML.item_id).filter(PublicacionML.mla.in_(sorted(mlas)))
        }

    productos_por_erp_id: Dict[int, ProductoERP] = {}
    erp_ids = {erp_id for erp_id in publicaciones.values() if erp_id is not None}
    if erp_ids:
        productos_por_erp_id = {
            producto.item_id: producto
            for producto in db.query(ProductoERP).filter(ProductoERP.item_id.in_(sorted(erp_ids)))
        }

    productos_por_codigo: Dict[str, ProductoERP] = {}
    if skus:
        productos_por_codigo = {
            producto.codigo: producto for producto in db.query(ProductoERP).filter(ProductoERP.codigo.in_(sorted(skus)))
        }

    sin_codigo = skus - productos_por_codigo.keys()
    ids_por_sku: Dict[str, int] = {}
    for sku in sorted(sin_codigo):
        if not (sku.isascii() and sku.isdigit()):
            continue
        if str(int(sku)) != sku:
            logger.warning("seller_sku %r looks like an ERP item id but is not spelled exactly; not matched", sku)
            continue
        if int(sku) > _MAX_ITEM_ID:
            continue
        ids_por_sku[sku] = int(sku)
    productos_por_id_sku: Dict[int, ProductoERP] = {}
    if ids_por_sku:
        productos_por_id_sku = {
            producto.item_id: producto
            for producto in db.query(ProductoERP).filter(ProductoERP.item_id.in_(sorted(set(ids_por_sku.values()))))
        }

    resueltos: Dict[int, tuple[ProductoERP, str]] = {}
    for idx, item in enumerate(items):
        erp_id = publicaciones.get(item.item_id) if item.item_id else None
        producto = productos_por_erp_id.get(erp_id) if erp_id is not None else None
        if producto is not None:
            resueltos[idx] = (producto, FUENTE_PUBLICACION)
            continue
        if item.seller_sku:
            producto = productos_por_codigo.get(item.seller_sku)
            if producto is None and item.seller_sku in ids_por_sku:
                producto = productos_por_id_sku.get(ids_por_sku[item.seller_sku])
            if producto is not None:
                resueltos[idx] = (producto, FUENTE_SKU)
    return resueltos


def componentes_por_combo(db: Session, erp_ids: Sequence[int]) -> Dict[int, List[Tuple[int, Decimal]]]:
    """`{combo_item_id: [(component_item_id, qty), ...]}` for this batch of
    ERP item ids, in ONE query -- never one per item (same bulk rule
    `_productos_por_item` documents), components in item id order.

    SHARED between the backfill (`app/scripts/backfill_costo_congelado.py`)
    and the live path below -- both need the exact same "what is this
    combo made of" answer. Moved here (rather than duplicated) so the day
    this bill-of-materials rule changes, it changes in ONE place for both
    callers.

    The bill of materials is the app-owned `combo_componentes`
    (`app.services.combos.componentes.componentes_para_costo_de`): every
    caller SUMS a cost over it, so a notebook variant's discount item comes
    at its negative quantity and the sum nets it, the costo SI rule. A pair
    the ERP listed twice is stored once with the sum. It has no ERP company: the sync refuses a snapshot from more
    than one company (`app.services.combos.fuente_erp`), which is where the
    old "never sum across companies" guard lives now."""
    return {combo: sorted(componentes.items()) for combo, componentes in componentes_para_costo_de(db, erp_ids).items()}


def _precios_lista8(db: Session, erp_ids: Sequence[int]) -> Tuple[Dict[int, Tuple[Decimal, str]], set]:
    """`({erp_item_id: (coslis_price, moneda)}, rejected_item_ids)` from the
    CURRENT cost list 8, in ONE query for the whole batch (same bulk rule as
    `_productos_por_item`).

    Only a REAL price is returned: `coslis_price > 0` (a NULL or zero price
    is an ERP hole, never a free product -- same rule as
    `tiene_costo_propio`). An item that HAS positive list-8 rows but no
    single usable price is REJECTED and reported separately: rows in more
    than one company that disagree (same reason `componentes_por_combo`
    refuses to sum across companies -- there is no way to tell which one
    applies), or any row with an unknown currency (`_MONEDA_POR_CURR_ID`).
    A rejected item is not the same as an item with no list-8 price: its
    own price exists but is ambiguous, so `_resolve_tp_cost` must not fall
    back to its components. Agreeing rows across companies collapse to one
    price."""
    if not erp_ids:
        return {}, set()
    rows = (
        db.query(ItemCostList.item_id, ItemCostList.coslis_price, ItemCostList.curr_id)
        .filter(
            ItemCostList.coslis_id == TPLINK_COSLIS_ID,
            ItemCostList.item_id.in_(sorted(set(erp_ids))),
            ItemCostList.coslis_price > 0,
        )
        .all()
    )
    candidatos: Dict[int, set] = {}
    for item_id, price, curr_id in rows:
        moneda = _MONEDA_POR_CURR_ID.get(curr_id)
        if moneda is None:
            logger.warning(
                "costeo_service: unknown list-8 curr_id=%r for producto_item_id=%s -- TP cost left NULL",
                curr_id,
                item_id,
            )
            candidatos.setdefault(item_id, set()).add(None)
            continue
        candidatos.setdefault(item_id, set()).add((Decimal(str(price)), moneda))

    precios: Dict[int, Tuple[Decimal, str]] = {}
    rechazados: set = set()
    for item_id, valores in candidatos.items():
        if None in valores:
            # Already logged per row above.
            rechazados.add(item_id)
            continue
        if len(valores) > 1:
            logger.warning(
                "costeo_service: producto_item_id=%s has %s disagreeing list-8 prices across companies "
                "-- rejected, TP cost left NULL",
                item_id,
                len(valores),
            )
            rechazados.add(item_id)
            continue
        precios[item_id] = next(iter(valores))
    return precios, rechazados


def _resolve_usd_rate(db: Session, usd_rate_cache: Dict[str, Any]) -> Optional[Tuple[Decimal, Any]]:
    """The single `latest_usd_rate_with_date` lookup for this whole
    `congelar()` call, memoized in `usd_rate_cache` -- called from BOTH the
    plain path and the combo path below so a combo with several USD
    components never resolves the rate more than once (design: FX
    resolved once per batch, never per item, never per component)."""
    if "resolved" not in usd_rate_cache:
        # No try/except: `latest_usd_rate_with_date` RETURNS None when
        # there is no usable rate, it does not raise. Catching
        # `MissingExchangeRateError` here suggested a guarantee that is
        # not there, and the `is None` branch below already covers it.
        usd_rate_cache["resolved"] = latest_usd_rate_with_date(db)
    rate_result = usd_rate_cache["resolved"]
    if rate_result is None:
        return None
    rate_value, rate_date = rate_result
    return Decimal(str(rate_value)), rate_date


def _convertir_a_ars(
    db: Session,
    costo_origen: Decimal,
    moneda: str,
    producto_item_id: int,
    usd_rate_cache: Dict[str, Any],
) -> Optional[Tuple[Decimal, Optional[Decimal], Optional[Any]]]:
    """`(costo_unitario_ars, tipo_cambio, tipo_cambio_fecha)` or `None` when
    the currency is USD with no usable rate, or is neither ARS nor USD.
    Shared by the plain single-product path and the combo-sum path so a
    component and a stand-alone product are never converted by two
    different rules."""
    if moneda == "USD":
        rate = _resolve_usd_rate(db, usd_rate_cache)
        if rate is None:
            # No usable TipoCambio row: a USD cost cannot be converted, so
            # the whole snapshot is unknown -- never send the unconverted
            # USD figure through as if it were ARS.
            return None
        tipo_cambio, tipo_cambio_fecha = rate
        return costo_origen * tipo_cambio, tipo_cambio, tipo_cambio_fecha
    if moneda != "ARS":
        logger.warning(
            "costeo_service: unrecognized moneda_costo=%r for producto_item_id=%s",
            moneda,
            producto_item_id,
        )
        return None
    return costo_origen, None, None


def fecha_venta_de(date_created: Optional[datetime]) -> Optional[date]:
    """A sale's date for its cost: the ART calendar day of the order's `date_created` (an order at 22:00 ART is that
    day, not the next UTC one) -- the same day `recongelar_costo_si.FECHA_VENTA_SQL` computes in SQL."""
    if date_created is None:
        return None
    if date_created.tzinfo is None:
        date_created = date_created.replace(tzinfo=timezone.utc)
    return date_created.astimezone(ZoneInfo(BUSINESS_TIMEZONE)).date()


_FUENTE_COSTO_SI_POR_VINCULO = {FUENTE_PUBLICACION: FUENTE_COSTO_SI_PUB, FUENTE_SKU: FUENTE_COSTO_SI_SKU}


def _costos_en_fecha(db: Session, erp_ids: Sequence[int], fecha_venta: date) -> Dict[int, lote.Costo]:
    """The cost in force on the sale date of every product, from THE reader (`lote.en_fechas`, sell-in-costo-si T3
    PR 7, S13): costo SI when the product has one, else its list cost on that date (Q1), in its cost currency (L18),
    combos as their components (S11, L19: an ML combo sale is one line, costed as components x quantity), in pesos at
    that date's rate. One query for the whole order."""
    costos = lote.en_fechas(db, [(erp_id, fecha_venta) for erp_id in erp_ids])
    return {item_id: costo for (item_id, _), costo in costos.items()}


def _resolve_cost_en_fecha(
    resuelto: Optional[tuple[ProductoERP, str]],
    costos: Dict[int, lote.Costo],
    combos: set,
    fecha_venta: date,
    desconocidos: list[str],
) -> Optional[_ResolvedCost]:
    """One item's cost snapshot at the sale date through the reader: the linkage (`_productos_por_item`) and a known
    IVA rate (`tiene_iva_conocido`) as before costo SI, and the cost, currency, rate and pesos as `lote` gives them.
    Unknown (no cost, or a USD cost with no rate) -> `None`, no row (unknown is not zero). `fuente`: costo SI ->
    `costo_si_pub` / `costo_si_sku` / `costo_si_combo`; list cost -> the linkage's `erp_publicacion` / `erp_sku`, or
    `combo` for a summed combo -- the same rule `recongelar_costo_si` writes. An unknown cost is appended to
    `desconocidos` (item, date, cost and rate) for the caller's one warning of the batch."""
    if resuelto is None:
        return None
    producto, vinculo = resuelto
    if not tiene_iva_conocido(producto):
        return None
    try:
        iva_pct = Decimal(str(producto.iva))
    except InvalidOperation:
        logger.warning("costeo_service: unparseable iva for producto_item_id=%s", producto.item_id)
        return None
    costo = costos.get(producto.item_id)
    if costo is None or costo.costo is None or costo.costo_ars is None or costo.costo_ars <= 0:
        # Unknown stays unknown: no row, never 0 (interface §7), and said so (by the caller, once per batch).
        desconocidos.append(
            f"{producto.item_id} on {fecha_venta.isoformat()} (cost {costo.costo if costo is not None else None},"
            f" rate {costo.tipo_cambio if costo is not None else None})"
        )
        return None
    if costo.fuente == lote.FUENTE_COSTO_SI:
        fuente = FUENTE_COSTO_SI_COMBO if costo.costo_si_desde is None else _FUENTE_COSTO_SI_POR_VINCULO[vinculo]
    else:
        fuente = FUENTE_COMBO if producto.item_id in combos else vinculo
    return _ResolvedCost(
        costo_origen=costo.costo,
        moneda=costo.moneda,
        tipo_cambio=costo.tipo_cambio,
        tipo_cambio_fecha=costo.tipo_cambio_fecha,  # the reader's own date of that rate (None without one)
        costo_unitario_ars=costo.costo_ars,
        iva_pct=iva_pct,
        fuente=fuente,
        producto_item_id=producto.item_id,
    )


def _resolve_tp_cost(
    db: Session,
    erp_id: int,
    precios_lista8: Dict[int, Tuple[Decimal, str]],
    rechazados_lista8: set,
    combos: Dict[int, List[Tuple[int, Decimal]]],
    usd_rate_cache: Dict[str, Any],
) -> Optional[_ResolvedTpCost]:
    """The TP-Link cost for one product (D3: unchanged by costo SI): the
    product's OWN list-8 price first; failing that, for a combo, the sum of
    its components' list-8 prices x quantity (a notebook variant's discount
    item at -1 is netted, the costo SI rule; it needs its list-8 price like
    any component) -- ALL OR NOTHING and NO RECURSION, same
    as the pre-costo-SI normal-cost combo sum was. Converted with the same `_convertir_a_ars`
    and the same once-per-call USD rate as the normal cost.

    Independent of the normal cost's own path: a combo the ERP prices
    (normal cost of its own) but that has no list-8 price is still costed
    from its components here. One whose OWN list-8 price was REJECTED
    (`_precios_lista8`: companies disagree or unknown currency) is NOT --
    its own price exists but is ambiguous, so it stays NULL rather than
    silently swapping in a component sum.

    `tipo_cambio` is kept ONLY for a USD own price, where it is the rate
    that turned `costo_origen` into ARS. A combo sum is already in ARS
    (`moneda='ARS'`), so it carries no rate even when a USD component was
    converted -- the CHECK `ck_ml_order_item_costos_tp_ars_sin_tc` enforces
    it."""
    if erp_id in rechazados_lista8:
        return None
    propio = precios_lista8.get(erp_id)
    if propio is not None:
        costo_origen, moneda = propio
        convertido = _convertir_a_ars(db, costo_origen, moneda, erp_id, usd_rate_cache)
        if convertido is None:
            return None
        costo_unitario_ars, tipo_cambio, _ = convertido
        return _ResolvedTpCost(
            costo_origen=costo_origen,
            moneda=moneda,
            tipo_cambio=tipo_cambio,
            costo_unitario_ars=costo_unitario_ars,
            fuente=FUENTE_TP_INGESTA,
        )

    componentes = combos.get(erp_id)
    if not componentes:
        return None
    total = Decimal("0")
    for componente_id, qty in componentes:
        precio = precios_lista8.get(componente_id)
        if precio is None:
            return None
        convertido = _convertir_a_ars(db, precio[0], precio[1], componente_id, usd_rate_cache)
        if convertido is None:
            return None
        total += convertido[0] * qty
    if total <= 0:
        return None
    return _ResolvedTpCost(
        # Summed in ARS: components can mix currencies (lote sums mixed currencies in pesos too).
        costo_origen=total,
        moneda="ARS",
        tipo_cambio=None,
        costo_unitario_ars=total,
        fuente=FUENTE_TP_COMBO,
    )


def congelar(db: Session, order_id: int, items: Sequence[OrderItemOpsDTO], fecha_venta: Optional[date] = None) -> None:
    """Freezes a cost/IVA/exchange-rate snapshot for every item in `items`
    that resolves completely (design D6/D7). Called once per order, AFTER
    `_upsert_item_row` for all of the order's items.

    KNOWN GAP, stated rather than left implicit: this only runs when
    `_upsert_order_row` applied, so an order that froze NOTHING because the
    linkage did not resolve is retried only if ML updates that order again.
    If ML never does, the sale stays uncosted forever. Closing that needs a
    backfill pass over orders with items but no frozen rows -- it is NOT in
    this slice, and it must not be forgotten.

    Runs BEFORE `_delete_stale_items`, and a frozen row deliberately
    OUTLIVES the item it describes: if an item later disappears from the
    order (a partial cancellation), its cost snapshot stays. That is the
    point of freezing -- what the sale cost us when it happened does not
    stop being true because the order changed afterwards. So do NOT assume
    every row here has a live `MlOrderItemOps` behind it.

    INSERT-only: `ON CONFLICT DO NOTHING` on `(order_id, item_id,
    variation_id)` means an item that already has a frozen row is a
    structural no-op here, regardless of what the ERP or the exchange rate
    look like today (design D5). Does NOT commit -- the caller owns the
    transaction boundary, same as `upsert_order`.

    The TP-Link cost (list 8, `_resolve_tp_cost`) is written in the SAME
    insert, for EVERY item regardless of its store -- a publication that
    later moves to the TP store must still have it. It never decides
    whether a row is written: no normal cost, no row; no list-8 cost, the
    row is written with every `costo_tp_*` column NULL. Then a TP-store row
    still without one, whose item was never on list 8, takes the GBP list
    fallback (`tp_cost_resolver.completar_lista_gbp`).

    The normal cost (sell-in-costo-si T3 PR 7, S13): the cost in force on `fecha_venta` (the sale's date in ART) as
    THE reader resolves it (`_costos_en_fecha`): costo SI, or the list cost when the product has none, in its own
    currency at that date's USD rate; `costo_fecha` = the sale date. A later costo SI change re-freezes the row
    (`recongelar_costo_si`), so INSERT-only here still holds. `fecha_venta` None = today (ART).
    """
    usd_rate_cache: Dict[str, Any] = {}
    productos_por_indice = _productos_por_item(db, items)
    if fecha_venta is None:
        fecha_venta = datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()
    erp_ids = {producto.item_id for producto, _ in productos_por_indice.values()}
    costos_si = _costos_en_fecha(db, sorted(erp_ids), fecha_venta)
    # Every bill of materials of the batch in ONE query: the combos the reader summed (their `fuente`; a PC is one
    # too, L22) and the TP list-8 combo composition below.
    boms = componentes_para_costo_de(db, erp_ids)  # signed: the TP combo sum nets discount items
    combos_si = set(boms)

    precios_lista8, rechazados_lista8 = _precios_lista8(db, erp_ids)
    # Products with no cost of their own or no list-8 price of their own,
    # whose TP cost may still come from their components (a REJECTED own
    # price never falls back, see `_resolve_tp_cost`).
    erp_ids_sin_costo = {
        producto.item_id
        for producto, _ in productos_por_indice.values()
        if not tiene_costo_propio(producto)
        or (producto.item_id not in precios_lista8 and producto.item_id not in rechazados_lista8)
    }
    combos = {combo: sorted(boms[combo].items()) for combo in erp_ids_sin_costo if combo in boms}
    if erp_ids_sin_costo and not combos and not combos_disponibles(db):
        # Not synced yet is not "no combos". Nothing extra to do: with no
        # components a combo already freezes no normal cost and a NULL TP
        # cost, the same pending state as a combo with an uncosted component
        # (re-costed by the next ingestion of the order, the TP fill and the
        # backfills). Said once per call, never raised: ingestion goes on.
        logger.warning(
            "costeo_service.congelar: combo_componentes is empty (combos not synced yet) -- "
            "order_id=%s: products without a cost of their own stay uncosted",
            order_id,
        )
    componente_ids = {componente_id for componentes in combos.values() for componente_id, _ in componentes}
    precios_componentes, rechazados_componentes = _precios_lista8(
        db, componente_ids - precios_lista8.keys() - rechazados_lista8
    )
    precios_lista8.update(precios_componentes)
    rechazados_lista8 |= rechazados_componentes

    # Existence guard, dialect-independent, resolved in ONE query before the
    # loop rather than one per item.
    #
    # It exists because SQLite's unique index does NOT honour
    # `postgresql_nulls_not_distinct` -- that is a Postgres-only dialect
    # kwarg, and SQLite keeps treating two NULL `variation_id` rows as
    # distinct (measured, not assumed). So `ON CONFLICT DO NOTHING` alone
    # would let a re-ingestion insert a SECOND row for the no-variation
    # case, which is the COMMON one, under the test DB only: the invariant
    # would read as proven while the proof ran on the one engine that
    # cannot express it. `ON CONFLICT DO NOTHING` stays below as the
    # concurrency-safe backstop on PostgreSQL.
    ya_congelados = {
        (row.item_id, row.variation_id)
        for row in db.query(MlOrderItemCosto.item_id, MlOrderItemCosto.variation_id).filter(
            MlOrderItemCosto.order_id == order_id
        )
    }

    # Interface §7 (an unknown cost is logged with its item and date) in ONE warning per call, not one per item.
    desconocidos: list[str] = []
    sin_costo_tp = False  # some row inserted here has no TP cost: try the GBP list fallback
    for indice, item in enumerate(items):
        if (item.item_id, item.variation_id) in ya_congelados:
            continue

        if item.unit_price is None:
            # `precio_unitario` is a frozen fiscal figure (design D10 feeds
            # off it later) -- an item with no price is unknown, not zero.
            continue

        resolved = _resolve_cost_en_fecha(
            productos_por_indice.get(indice), costos_si, combos_si, fecha_venta, desconocidos
        )
        if resolved is None:
            continue

        try:
            precio_unitario = Decimal(str(item.unit_price))
        except InvalidOperation:
            continue

        values: Dict[str, Any] = {
            "order_id": order_id,
            "item_id": item.item_id,
            "variation_id": item.variation_id,
            "costo_origen": resolved.costo_origen,
            "moneda": resolved.moneda,
            "tipo_cambio": resolved.tipo_cambio,
            "tipo_cambio_fecha": resolved.tipo_cambio_fecha,
            "costo_unitario_ars": resolved.costo_unitario_ars,
            "iva_pct": resolved.iva_pct,
            "precio_unitario": precio_unitario,
            "fuente": resolved.fuente,
            "producto_item_id": resolved.producto_item_id,
            "costo_fecha": fecha_venta,
        }
        tp = _resolve_tp_cost(db, resolved.producto_item_id, precios_lista8, rechazados_lista8, combos, usd_rate_cache)
        if tp is not None:
            values.update(
                {
                    "costo_tp_origen": tp.costo_origen,
                    "costo_tp_moneda": tp.moneda,
                    "costo_tp_tipo_cambio": tp.tipo_cambio,
                    "costo_tp_unitario_ars": tp.costo_unitario_ars,
                    "costo_tp_fuente": tp.fuente,
                    "costo_tp_at": func.now(),
                }
            )
        sin_costo_tp = sin_costo_tp or tp is None
        stmt = _insert_stmt(db, MlOrderItemCosto.__table__).values(**values)
        stmt = stmt.on_conflict_do_nothing(
            index_elements=["order_id", "item_id", "variation_id"],
        )
        db.execute(stmt)
    if desconocidos:
        logger.warning(
            "costeo_service: unknown cost, not frozen, for %s item(s) of order %s: %s",
            len(desconocidos),
            order_id,
            "; ".join(desconocidos),
        )
    # GBP list fallback (owner 21/12): a TP-store row never on list 8 takes the
    # item's list-1 cost at the sale's own rate, `fuente` 'lista_gbp' -- the one
    # TP cost the late-load worker replaces when list 8 shows up. Only when this
    # call inserted a row without a TP cost: a re-ingestion that froze nothing
    # adds no query (older NULL rows are the backfill's). Imported here: the
    # resolver imports this module.
    if sin_costo_tp:
        from app.services.ml_orders_ingestion.tp_cost_resolver import completar_lista_gbp

        completar_lista_gbp(db, order_id)
