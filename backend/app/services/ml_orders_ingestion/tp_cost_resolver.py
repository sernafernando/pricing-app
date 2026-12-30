"""TP-Link (cost list 8) cost resolver shared by the historical backfill
(`app/scripts/backfill_tp_cost.py`) and the late-load worker
(`services/ml_orders_ingestion/tp_cost_fill.py`, metricas-ml-tplink-mode P2).

`procesar_lote` resolves the TP cost of `ml_order_item_costos` rows from the
list-8 price HISTORY (`tb_item_cost_list_history`, `coslis_id = 8`) and writes
it only where it is still NULL; see `app/scripts/backfill_tp_cost.py` for the
full rules (price at the sale date, first-price fallback flagged approximate,
combo precedence, rejected prices stay NULL).

The five history/FX pickers (`as_date`, `tiene_precio`, `pick_history_row`,
`usd_rates_by_date`, `pick_fx_rate`) come from
`app/services/ml_orders_ingestion/list_history.py`, shared with the
normal-cost backfill; no `app.scripts` module is imported here, so the worker
never loads `backend/.env` through this module.

GBP list fallback (owner, 21/12: "los que no tienen costo tp hay que tomar el
costo de lista de GBP, sin aplicar SI ni PPP nada"; "tiene que usar el tipo de
cambio de la venta"): a TP-store sale whose item was NEVER on list 8
(`fuera_catalogo_tp`) takes the item's GBP list cost (`tb_item_cost_list_history`,
`coslis_id = 1`, `iclh_price`) in effect at the sale date, as stored: no costo
SI, no PPP, no markup. A USD price is converted with the rate frozen for THAT
sale (`ml_order_item_costos.tipo_cambio` of the row, else the one rate the
order's other rows agree on); none -> NULL (`sin_tc_venta`), never another
rate. Stamped `lista_gbp`, and the only TP cost a list-8 price may later
replace (`resolver_y_escribir`). Scope (owner, 21/12): TP-store sales only --
the publication's CURRENT `mlp_official_store_id` under the `tplink` clave,
the same rule the board uses.

First price, settled (28/12, after GBP loaded 212 list-8 prices 10 or 100 times
too high and corrected them 4 minutes later): an item's first price is the LAST
one loaded in its first 24 hours (`ASENTAR`), and nothing is costed from the item
until those hours have passed (`SKIP_PRECIO_RECIENTE`). A correction GBP made
without leaving a history row is read from the current list, only in the item's
first 48 hours and never to rewrite a cost (`_con_precio_actual`).
`corregir_primer_precio` rewrites the first-price costs taken from a price that
was replaced in those hours -- the only other TP cost ever rewritten. A later
price change is outside them and touches no sale already costed.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, literal, literal_column, or_, select, update
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.item_cost_list import ItemCostList
from app.models.item_cost_list_history import ItemCostListHistory
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_costo_si import MlOrderItemCostoBackup
from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrdersOps
from app.models.tipo_cambio import TipoCambio
from app.services.combos.componentes import CombosNoSincronizados, exigir_combos_disponibles
from app.services.ml_orders_ingestion.costeo_service import (
    _MONEDA_POR_CURR_ID,
    TPLINK_COSLIS_ID,
    _precios_lista8,
    _resolve_tp_cost,
    _resolve_usd_rate,
    componentes_por_combo,
)
from app.services.ml_orders_ingestion.list_history import (
    as_date,
    pick_fx_rate,
    pick_history_row,
    tiene_precio,
    usd_rates_by_date,
)
from app.services.tiendas_oficiales import TPLINK_CLAVE, store_ids_for_clave

logger = logging.getLogger(__name__)

# Written by the backfill script and the late-load worker, never by
# `congelar()` (whose own values are `costeo_service.FUENTE_TP_INGESTA`/
# `FUENTE_TP_COMBO`): the list-8 price in effect at the sale date, own or
# summed from components.
FUENTE_TP_HISTORIA = "lista8_historia"
FUENTE_TP_HISTORIA_COMBO = "lista8_historia_combo"
# APPROXIMATE: list 8 only started being used on 2026-06-26, so a sale before
# an item's first list-8 row has no price in effect at its date. It is costed
# with the item's FIRST real list-8 price instead, and stamped with its own
# `fuente` so the screen can show it as approximate. A combo where at least
# one component took that fallback gets the `_combo` variant.
FUENTE_TP_PRIMER_PRECIO = "lista8_primer_precio"
FUENTE_TP_PRIMER_PRECIO_COMBO = "lista8_primer_precio_combo"
# A TP-store sale never on list 8: the GBP list cost (list 1) at the sale date,
# as stored, at the sale's own rate. The one TP cost a list-8 price replaces.
FUENTE_TP_LISTA_GBP = "lista_gbp"
GBP_LIST_COSLIS_ID = 1

FUENTES_PRIMER_PRECIO = (FUENTE_TP_PRIMER_PRECIO, FUENTE_TP_PRIMER_PRECIO_COMBO)

# How long an item's first price takes to settle: nothing is costed from it
# before, and a price loaded within that time replaces it.
ASENTAR = timedelta(hours=24)
# How long after an item's first price the CURRENT list counts as a correction
# of it: time for the worker to cost the waiting sales. GBP dates the current
# row when it creates it and keeps that date on every later price change, so
# afterwards its price says nothing about that first day.
CORRECCION_SIN_HISTORIAL = timedelta(hours=48)
_LOTE_ACTUAL = "precio actual"  # marks the in-memory row, never saved
# `iclh_cd` and `coslis_cd` are GBP's local time, stored without a zone.
ZONA = ZoneInfo(BUSINESS_TIMEZONE)

SKIP_NO_ORDER_DATE = "no_order_date"
# `producto_item_id` is NOT NULL in the schema; guarded anyway so one bad
# row can never abort its batch -- and every re-run with it.
SKIP_SIN_ITEM_ERP = "sin_item_erp"
# Any unexpected error resolving ONE row: logged, counted, the batch goes on.
SKIP_ERROR = "error_resolucion"
# Never had a real list-8 price: not in TP's catalog (only products with a
# list-8 price are). Expected, kept apart from the real problems below.
SKIP_FUERA_CATALOGO = "fuera_catalogo_tp"
# Has real list-8 prices, but none of them carries a date to pick from.
SKIP_NO_HISTORY = "no_dated_list8_price"
# The item's first list-8 price is less than `ASENTAR` old: try again later.
SKIP_PRECIO_RECIENTE = "first_price_too_recent"
SKIP_AMBIGUOUS = "companies_disagree"
SKIP_BAD_CURRENCY = "unknown_currency"
SKIP_NO_FX = "no_fx_rate"
SKIP_COMBO_COMPONENT = "combo_component_no_price"
# GBP list fallback: a TP-store sale with no list-1 price at its date, or a USD
# list-1 price on a sale with no frozen rate (reported, never guessed).
SKIP_SIN_LISTA_GBP = "sin_lista_gbp"
SKIP_SIN_TC_VENTA = "sin_tc_venta"

# (costo_tp_origen, costo_tp_moneda, costo_tp_tipo_cambio, costo_tp_unitario_ars, costo_tp_fuente)
_TpValues = Tuple[Decimal, str, Optional[Decimal], Decimal, str]


@dataclass
class BackfillTpResult:
    examined: int = 0
    # `resolved` is what could be costed; `written` is what the UPDATE
    # actually changed (a concurrent writer may have set it first).
    resolved: int = 0
    written: int = 0
    batches: int = 0
    last_id: int = 0
    # When every too-recent first price met will have settled.
    asienta_at: Optional[datetime] = None
    skipped: Counter = field(default_factory=Counter)
    resolved_by_fuente: Counter = field(default_factory=Counter)
    written_by_fuente: Counter = field(default_factory=Counter)


def ahora_local() -> datetime:
    """Now, comparable with `iclh_cd`: GBP's local time without a zone."""
    return datetime.now(ZONA).replace(tzinfo=None)


def _con_precio_actual(db: Session, por_item: Dict[int, List[ItemCostListHistory]]) -> None:
    """Adds the CURRENT list-8 price as one more row of its item's history when
    it is dated after the last one and the item's first price is recent
    (`CORRECCION_SIN_HISTORIAL`): GBP can correct a price without leaving a
    history row. In memory only; an item with no history at all gets nothing."""
    if not por_item:
        return
    actuales = db.query(ItemCostList).filter(
        ItemCostList.coslis_id == TPLINK_COSLIS_ID,
        ItemCostList.item_id.in_(sorted(por_item)),
        ItemCostList.coslis_price > 0,
        ItemCostList.coslis_cd.isnot(None),
    )
    for actual in actuales:
        propias = [r for r in por_item[actual.item_id] if r.comp_id == actual.comp_id and r.iclh_cd is not None]
        if not propias or actual.coslis_cd <= max(r.iclh_cd for r in propias):
            continue
        primeras = _primeras(propias)
        if primeras and ahora_local() > primeras[0].iclh_cd + CORRECCION_SIN_HISTORIAL:
            continue
        por_item[actual.item_id].append(
            ItemCostListHistory(
                iclh_id=max(r.iclh_id for r in propias) + 1,  # sorts last on its day; never saved
                comp_id=actual.comp_id,
                coslis_id=TPLINK_COSLIS_ID,
                item_id=actual.item_id,
                iclh_lote=_LOTE_ACTUAL,
                iclh_price=actual.coslis_price,
                curr_id=actual.curr_id,
                iclh_cd=actual.coslis_cd,
            )
        )


def _historia_lista8(
    db: Session, item_ids: Sequence[int], coslis_id: int = TPLINK_COSLIS_ID
) -> Dict[int, List[ItemCostListHistory]]:
    """Every list-8 (or `coslis_id`) history row for these ERP items, in ONE
    query per batch; list 8 also counts its current price (`_con_precio_actual`)."""
    if not item_ids:
        return {}
    rows = (
        db.query(ItemCostListHistory)
        .filter(
            ItemCostListHistory.coslis_id == coslis_id,
            ItemCostListHistory.item_id.in_(sorted(set(item_ids))),
        )
        .all()
    )
    by_item: Dict[int, List[ItemCostListHistory]] = {}
    for row in rows:
        by_item.setdefault(row.item_id, []).append(row)
    if coslis_id == TPLINK_COSLIS_ID:
        _con_precio_actual(db, by_item)
    return by_item


# Internal, never counted: the item has real list-8 prices, but none in
# effect at the sale date -- the first-price fallback may still apply.
_SIN_PRECIO_A_FECHA = "sin_precio_a_fecha"


def _primeras(rows: Sequence[ItemCostListHistory]) -> List[ItemCostListHistory]:
    """The real prices (`> 0`) of ONE company loaded within `ASENTAR` of its first, oldest first."""
    fechadas = [row for row in rows if row.iclh_cd is not None and tiene_precio(row)]
    fechadas.sort(key=lambda row: (row.iclh_cd, row.iclh_id))
    return [row for row in fechadas if row.iclh_cd < fechadas[0].iclh_cd + ASENTAR]


def _primeras_por_compania(rows: Sequence[ItemCostListHistory]) -> List[List[ItemCostListHistory]]:
    primeras = [_primeras([r for r in rows if r.comp_id == comp]) for comp in {row.comp_id for row in rows}]
    return [de_una for de_una in primeras if de_una]


def _limite(rows: Sequence[ItemCostListHistory]) -> Optional[datetime]:
    """When the item's first price settles, or settled. None: it has no price."""
    return max((de_una[0].iclh_cd + ASENTAR for de_una in _primeras_por_compania(rows)), default=None)


def _asentandose(rows: Sequence[ItemCostListHistory]) -> bool:
    limite = _limite(rows)
    return limite is not None and limite > ahora_local()


def primeros_precios(db: Session, item_ids: Sequence[int]) -> Tuple[Set[int], Dict[int, datetime]]:
    """`(items whose first price was replaced by another before settling,
    {item whose first price is still settling: when it will be settled})`."""
    historia = _historia_lista8(db, item_ids)
    corregidos = {
        item_id
        for item_id, rows in historia.items()
        if any(
            len({(Decimal(str(r.iclh_price)), r.curr_id) for r in de_una}) > 1
            for de_una in _primeras_por_compania(rows)
        )
    }
    return corregidos, {item_id: _limite(rows) for item_id, rows in historia.items() if _asentandose(rows)}


def _validar(picks: Sequence[ItemCostListHistory]) -> Tuple[Optional[Tuple[Decimal, str]], Optional[str]]:
    """One pick per company: they must agree, in a known currency."""
    if len({(Decimal(str(p.iclh_price)), p.curr_id) for p in picks}) > 1:
        return None, SKIP_AMBIGUOUS
    moneda = _MONEDA_POR_CURR_ID.get(picks[0].curr_id)
    if moneda is None:
        return None, SKIP_BAD_CURRENCY
    return (Decimal(str(picks[0].iclh_price)), moneda), None


def _precio_exacto(
    rows: Sequence[ItemCostListHistory], as_of: date
) -> Tuple[Optional[Tuple[Decimal, str]], Optional[str]]:
    """The price in effect at `as_of`: `((price, moneda), None)` or
    `(None, reason)`. Never had a real price -> `SKIP_FUERA_CATALOGO`; real
    prices but none in effect yet -> `_SIN_PRECIO_A_FECHA`; anything else is
    a REJECTED price (companies disagree, unknown currency)."""
    if not any(tiene_precio(row) for row in rows):
        return None, SKIP_FUERA_CATALOGO
    companias = {row.comp_id for row in rows}
    picks = [pick_history_row([r for r in rows if r.comp_id == comp], as_of) for comp in companias]
    picks = [pick for pick in picks if pick is not None]
    if not picks:
        return None, _SIN_PRECIO_A_FECHA
    return _validar(picks)


def _precio_lista8(
    rows: Sequence[ItemCostListHistory], as_of: date
) -> Tuple[Optional[Tuple[Decimal, str]], Optional[str]]:
    """`_precio_exacto` of a list-8 history; its first price still settling ->
    `SKIP_PRECIO_RECIENTE`. Only list 8 waits: its queue retries the sale, and
    nobody retries the GBP list fallback."""
    if _asentandose(rows):
        return None, SKIP_PRECIO_RECIENTE
    return _precio_exacto(rows, as_of)


def _precio_primero(rows: Sequence[ItemCostListHistory]) -> Tuple[Optional[Tuple[Decimal, str]], Optional[str]]:
    """The item's FIRST real list-8 price (approximate), as left once settled,
    per company and validated the same way. Only undated real rows -> `SKIP_NO_HISTORY`."""
    primeros = [de_una[-1] for de_una in _primeras_por_compania(rows)]
    if not primeros:
        return None, SKIP_NO_HISTORY
    return _validar(primeros)


def _a_ars(
    precio: Tuple[Decimal, str], rates: Sequence[TipoCambio], as_of: date
) -> Optional[Tuple[Decimal, Optional[Decimal]]]:
    valor, moneda = precio
    if moneda == "ARS":
        return valor, None
    rate = pick_fx_rate(rates, as_of)
    if rate is None:
        return None
    tipo_cambio = Decimal(str(rate.venta))
    return valor * tipo_cambio, tipo_cambio


def _sumar_componentes(
    componentes: Sequence[Tuple[int, Decimal]],
    as_of: date,
    historia: Dict[int, List[ItemCostListHistory]],
    rates: Sequence[TipoCambio],
    con_primer_precio: bool,
) -> Tuple[Optional[Tuple[Decimal, bool]], Optional[str]]:
    """`((total_ars, algun_aproximado), None)` or `(None, reason)`, ALL OR
    NOTHING. Every component is examined before deciding, so a REJECTED
    component always wins: `SKIP_COMBO_COMPONENT`/`SKIP_NO_FX` (terminal),
    then `SKIP_FUERA_CATALOGO` (a component never on list 8, terminal), then
    `SKIP_PRECIO_RECIENTE` (a component's first price still settling), then
    `_SIN_PRECIO_A_FECHA` (only without `con_primer_precio`: try later)."""
    total = Decimal("0")
    algun_aproximado = False
    motivos = set()
    for componente_id, qty in componentes:
        rows = historia.get(componente_id, [])
        precio, motivo = _precio_lista8(rows, as_of)
        aproximado = False
        if precio is None and motivo == _SIN_PRECIO_A_FECHA and con_primer_precio:
            precio, motivo = _precio_primero(rows)
            aproximado = precio is not None
        if precio is None:
            conocidos = (SKIP_FUERA_CATALOGO, SKIP_PRECIO_RECIENTE, _SIN_PRECIO_A_FECHA)
            motivos.add(motivo if motivo in conocidos else SKIP_COMBO_COMPONENT)
            continue
        convertido = _a_ars(precio, rates, as_of)
        if convertido is None:
            motivos.add(SKIP_NO_FX)
            continue
        total += convertido[0] * qty
        algun_aproximado = algun_aproximado or aproximado
    for motivo in (SKIP_COMBO_COMPONENT, SKIP_NO_FX, SKIP_FUERA_CATALOGO, SKIP_PRECIO_RECIENTE, _SIN_PRECIO_A_FECHA):
        if motivo in motivos:
            return None, motivo
    if total <= 0:
        return None, SKIP_COMBO_COMPONENT
    return (total, algun_aproximado), None


def _valores_propios(
    precio: Tuple[Decimal, str], fuente: str, rates: Sequence[TipoCambio], as_of: date
) -> Tuple[Optional[_TpValues], Optional[str]]:
    # A first-price fallback still converts at the SALE-DATE rate.
    convertido = _a_ars(precio, rates, as_of)
    if convertido is None:
        return None, SKIP_NO_FX
    return (precio[0], precio[1], convertido[1], convertido[0], fuente), None


def _resolver(
    erp_id: int,
    as_of: date,
    historia: Dict[int, List[ItemCostListHistory]],
    combos: Dict[int, List[Tuple[int, Decimal]]],
    rates: Sequence[TipoCambio],
) -> Tuple[Optional[_TpValues], Optional[str]]:
    """Exact beats approximate. In order, stopping at the first that applies:
    1. own price in effect at the sale (`lista8_historia`);
    2. a combo's exact component sum at the sale (`lista8_historia_combo`);
    3. own first price (`lista8_primer_precio`);
    4. a combo's component sum with each component's first-price fallback
       (`lista8_primer_precio_combo`).
    A REJECTED price at any step (companies disagree, unknown currency, no
    rate, a rejected component) ends it: NULL, no later step."""
    rows = historia.get(erp_id, [])
    componentes = combos.get(erp_id)

    precio, motivo = _precio_lista8(rows, as_of)
    if precio is not None:
        return _valores_propios(precio, FUENTE_TP_HISTORIA, rates, as_of)
    if motivo not in (SKIP_FUERA_CATALOGO, _SIN_PRECIO_A_FECHA):
        return None, motivo

    if componentes:
        suma, motivo_componentes = _sumar_componentes(componentes, as_of, historia, rates, con_primer_precio=False)
        if suma is not None:
            return (suma[0], "ARS", None, suma[0], FUENTE_TP_HISTORIA_COMBO), None
        # Rejected component: terminal. Missing ones (not dated yet, or
        # never on list 8) leave room for the combo's own first price.
        if motivo_componentes not in (_SIN_PRECIO_A_FECHA, SKIP_FUERA_CATALOGO):
            return None, motivo_componentes

    if motivo == _SIN_PRECIO_A_FECHA:
        precio, motivo = _precio_primero(rows)
        if precio is not None:
            return _valores_propios(precio, FUENTE_TP_PRIMER_PRECIO, rates, as_of)
        if motivo != SKIP_NO_HISTORY:
            return None, motivo

    if componentes:
        suma, motivo_componentes = _sumar_componentes(componentes, as_of, historia, rates, con_primer_precio=True)
        if suma is None:
            return None, motivo_componentes
        fuente = FUENTE_TP_PRIMER_PRECIO_COMBO if suma[1] else FUENTE_TP_HISTORIA_COMBO
        return (suma[0], "ARS", None, suma[0], fuente), None
    return None, motivo


def _lista_gbp(
    rows: Sequence[ItemCostListHistory], as_of: date, tc_venta: Optional[Decimal]
) -> Tuple[Optional[_TpValues], Optional[str]]:
    """The GBP list fallback of one TP-store sale: the list-1 price in effect at
    the sale date (same per-company pick and validation as list 8), as stored.
    USD needs the sale's own frozen rate: without it the cost stays NULL."""
    precio, motivo = _precio_exacto(rows, as_of)
    if precio is None:
        return None, SKIP_SIN_LISTA_GBP if motivo in (SKIP_FUERA_CATALOGO, _SIN_PRECIO_A_FECHA) else motivo
    valor, moneda = precio
    if moneda == "ARS":
        return (valor, "ARS", None, valor, FUENTE_TP_LISTA_GBP), None
    if tc_venta is None:
        return None, SKIP_SIN_TC_VENTA
    return (valor, moneda, tc_venta, valor * tc_venta, FUENTE_TP_LISTA_GBP), None


def mlas_en_tienda_tp(db: Session, mlas: Sequence[str]) -> set:
    """The MLAs whose CURRENT publication (newest `mlp_id`) is in a `tplink`
    store -- `board.mlas_in_stores`' rule, restricted to `mlas`. No store under
    the clave -> empty (logged): the fallback never widens to every store."""
    mlas = sorted({mla for mla in mlas if mla})
    if not mlas:
        return set()
    store_ids = store_ids_for_clave(db, TPLINK_CLAVE)
    if not store_ids:
        logger.info("tp_cost_resolver: no store under the %r clave -- GBP list fallback skipped", TPLINK_CLAVE)
        return set()
    P = MercadoLibreItemPublicado
    latest = select(func.max(P.mlp_id)).where(P.mlp_publicationID.in_(mlas)).group_by(P.mlp_publicationID)
    rows = db.query(P.mlp_publicationID).filter(P.mlp_id.in_(latest), P.mlp_official_store_id.in_(store_ids))
    return {mla for (mla,) in rows.all()}


def _datos_lista_gbp(
    db: Session, candidatos: Sequence[Any]
) -> Tuple[Dict[int, Optional[Decimal]], Dict[int, List[ItemCostListHistory]]]:
    """`({row id: sale rate or None}, list-1 history)` for the rows the GBP list
    fallback may apply to: TP-store sales only. The sale rate is the row's own
    frozen `tipo_cambio`, else the single rate its order's other rows agree on."""
    if not candidatos:
        return {}, {}
    C = MlOrderItemCosto
    ventas = db.query(C.id, C.item_id, C.order_id, C.tipo_cambio).filter(C.id.in_([r.id for r in candidatos])).all()
    en_tienda = mlas_en_tienda_tp(db, [v.item_id for v in ventas])
    ventas = [v for v in ventas if v.item_id in en_tienda]
    if not ventas:
        return {}, {}
    por_orden: Dict[int, set] = {}
    for order_id, tc in db.query(C.order_id, C.tipo_cambio).filter(
        C.order_id.in_(sorted({v.order_id for v in ventas})), C.tipo_cambio.isnot(None)
    ):
        por_orden.setdefault(order_id, set()).add(Decimal(str(tc)))
    tc_venta: Dict[int, Optional[Decimal]] = {}
    for v in ventas:
        de_orden = por_orden.get(v.order_id, set())
        if v.tipo_cambio is not None:
            tc_venta[v.id] = Decimal(str(v.tipo_cambio))
        else:
            tc_venta[v.id] = next(iter(de_orden)) if len(de_orden) == 1 else None
    items = {r.producto_item_id for r in candidatos if r.id in tc_venta}
    return tc_venta, _historia_lista8(db, sorted(items), GBP_LIST_COSLIS_ID)


@dataclass(frozen=True)
class DatosLote:
    """Everything the resolver reads for a set of rows, prefetched once."""

    combos: Dict[int, List[Tuple[int, Decimal]]]
    historia: Dict[int, List[ItemCostListHistory]]
    rates: List[TipoCambio]
    # GBP list fallback: {row id: the sale's rate (None = none frozen)} for the
    # TP-store rows never on list 8, and their list-1 history.
    tc_venta: Dict[int, Optional[Decimal]] = field(default_factory=dict)
    lista_gbp: Dict[int, List[ItemCostListHistory]] = field(default_factory=dict)


def leer_datos(db: Session, rows: Sequence[Any]) -> DatosLote:
    """READ phase: combo compositions, list-8 history (items and components)
    and USD rates for every row, in a fixed number of queries whatever the
    row count.

    Raises `CombosNoSincronizados` while `combo_componentes` is empty: with no
    components a combo would fall through to its own approximate first price,
    and a TP cost once written is never rewritten. Nothing is read or written
    past this point, so the caller can retry later."""
    exigir_combos_disponibles(db)
    erp_ids = {row.producto_item_id for row in rows if row.producto_item_id is not None}
    combos = componentes_por_combo(db, erp_ids)
    componentes = {componente_id for comps in combos.values() for componente_id, _ in comps}
    historia = _historia_lista8(db, erp_ids | componentes)
    fechas = [
        as_date(row.date_created) for row in rows if row.producto_item_id is not None and row.date_created is not None
    ]
    # Never on list 8 (own item): the only rows the GBP list fallback may reach.
    candidatos = [
        row
        for row in rows
        if row.producto_item_id is not None and not any(tiene_precio(h) for h in historia.get(row.producto_item_id, []))
    ]
    tc_venta, lista_gbp = _datos_lista_gbp(db, candidatos)
    return DatosLote(
        combos=combos,
        historia=historia,
        rates=usd_rates_by_date(db, fechas),
        tc_venta=tc_venta,
        lista_gbp=lista_gbp,
    )


def procesar_lote(db: Session, rows: Sequence[Any], dry_run: bool, result: BackfillTpResult) -> None:
    """Resolves the TP cost of `rows` (each with `.id`, `.producto_item_id`,
    `.date_created`) and, unless `dry_run`, writes it where it is still NULL.
    Counts into `result`; never commits. One bad row never aborts the batch.
    READ (`leer_datos`) then RESOLVE+WRITE (`resolver_y_escribir`)."""
    resolver_y_escribir(db, rows, leer_datos(db, rows), dry_run, result)


def resolver_y_escribir(
    db: Session,
    rows: Sequence[Any],
    datos: DatosLote,
    dry_run: bool,
    result: BackfillTpResult,
    fuentes: Optional[frozenset] = None,
) -> None:
    """RESOLVE+WRITE phase over prefetched `datos` (which must cover `rows`):
    no reads, one UPDATE per group of rows resolving to the same values.
    `fuentes`: write only results with one of these `fuente` values (the
    ingestion writes the GBP list fallback only); None = any.

    The UPDATE writes where the TP cost is still NULL; a list-8 result also
    replaces a `lista_gbp` fallback (list 8 loaded later wins). A fallback
    never rewrites anything already set."""
    validas = []
    for row in rows:
        if row.producto_item_id is None:
            result.skipped[SKIP_SIN_ITEM_ERP] += 1
        else:
            validas.append(row)
    rows = validas
    combos, historia, rates = datos.combos, datos.historia, datos.rates

    # Rows that resolve to the same values share ONE UPDATE: far fewer
    # statements than rows, and each one's own RETURNING counts what it changed.
    grupos: Dict[_TpValues, List[int]] = {}
    for row in rows:
        if row.date_created is None:
            result.skipped[SKIP_NO_ORDER_DATE] += 1
            continue
        try:
            valores, motivo = _resolver(row.producto_item_id, as_date(row.date_created), historia, combos, rates)
            if valores is None and motivo == SKIP_FUERA_CATALOGO and row.id in datos.tc_venta:
                valores, motivo = _lista_gbp(
                    datos.lista_gbp.get(row.producto_item_id, []), as_date(row.date_created), datos.tc_venta[row.id]
                )
        except Exception:  # noqa: BLE001 -- one row must never abort its batch
            logger.exception("backfill_tp_cost: resolving ml_order_item_costos.id=%s failed", row.id)
            valores, motivo = None, SKIP_ERROR
        if valores is not None and fuentes is not None and valores[4] not in fuentes:
            continue
        if valores is None:
            result.skipped[motivo] += 1
            if motivo == SKIP_PRECIO_RECIENTE:
                _anotar_espera(result, row.producto_item_id, datos)
            continue
        result.resolved += 1
        result.resolved_by_fuente[valores[4]] += 1
        grupos.setdefault(valores, []).append(row.id)

    if dry_run:
        return
    tabla = MlOrderItemCosto.__table__
    for (origen, moneda, tipo_cambio, ars, fuente), ids in grupos.items():
        pendiente = tabla.c.costo_tp_unitario_ars.is_(None)
        if fuente != FUENTE_TP_LISTA_GBP:
            pendiente = or_(pendiente, tabla.c.costo_tp_fuente == FUENTE_TP_LISTA_GBP)
        stmt = (
            update(tabla)
            .where(tabla.c.id.in_(ids), pendiente)
            .values(
                costo_tp_origen=origen,
                costo_tp_moneda=moneda,
                costo_tp_tipo_cambio=tipo_cambio,
                costo_tp_unitario_ars=ars,
                costo_tp_fuente=fuente,
                costo_tp_at=func.now(),
            )
            .returning(tabla.c.id)
        )
        escritas = len(db.execute(stmt).fetchall())
        result.written += escritas
        result.written_by_fuente[fuente] += escritas


def _anotar_espera(result: BackfillTpResult, erp_id: int, datos: DatosLote) -> None:
    """No clock here: a limit passed since the row was skipped only means a retry right away."""
    componentes = [componente_id for componente_id, _ in datos.combos.get(erp_id, [])]
    esperas = [_limite(datos.historia.get(item_id, [])) for item_id in (erp_id, *componentes)]
    result.asienta_at = max((e for e in (result.asienta_at, *esperas) if e is not None), default=None)


def _guardado(valores: Sequence[Any]) -> Tuple[Any, ...]:
    """Resolved values as the `costo_tp_*` columns store them (4 decimals)."""
    return tuple(
        v.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if isinstance(v, Decimal) else v for v in valores
    )


def _precio_reemplazado(row: Any, datos: DatosLote) -> Optional[_TpValues]:
    """The right values of a first-price cost taken from a price replaced before
    it settled, or None. The proof: resolving with only the prices known at one
    of the moments a first price was loaded gives exactly the stored cost. Only
    history rows count here: the current price may be a later, ordinary change."""
    guardado = (
        row.costo_tp_origen,
        row.costo_tp_moneda,
        row.costo_tp_tipo_cambio,
        row.costo_tp_unitario_ars,
        row.costo_tp_fuente,
    )
    as_of = as_date(row.date_created)
    items = [row.producto_item_id, *(c for c, _ in datos.combos.get(row.producto_item_id, []))]
    historia = {
        item_id: [r for r in datos.historia.get(item_id, []) if r.iclh_lote != _LOTE_ACTUAL] for item_id in items
    }
    valores, _ = _resolver(row.producto_item_id, as_of, historia, datos.combos, datos.rates)
    if valores is None or valores[4] != row.costo_tp_fuente or _guardado(valores) == guardado:
        return None
    momentos = {r.iclh_cd for rows in historia.values() for de_una in _primeras_por_compania(rows) for r in de_una}
    for momento in sorted(momentos):
        hasta = {
            item_id: [r for r in rows if r.iclh_cd is not None and r.iclh_cd <= momento]
            for item_id, rows in historia.items()
        }
        antes, _ = _resolver(row.producto_item_id, as_of, hasta, datos.combos, datos.rates)
        if antes is not None and _guardado(antes) == guardado:
            return valores
    return None


def corregir_primer_precio(db: Session, rows: Iterable[Any], datos: DatosLote, result: BackfillTpResult) -> None:
    """Rewrites the first-price costs among `rows` (each also with its five
    `costo_tp_*` values) taken from a price that was replaced before it settled
    (`_precio_reemplazado`), backing each row up first. Never commits."""
    tabla, respaldo = MlOrderItemCosto.__table__, MlOrderItemCostoBackup.__table__
    for row in rows:
        if row.date_created is None:
            continue
        try:
            valores = _precio_reemplazado(row, datos)
        except Exception:  # noqa: BLE001 -- counted; the caller rolls its savepoint back
            logger.exception("tp_cost_resolver: correcting ml_order_item_costos.id=%s failed", row.id)
            result.skipped[SKIP_ERROR] += 1
            continue
        if valores is None:
            continue
        # The lock makes the backup and the UPDATE see the same row.
        sigue = select(tabla.c.id).where(
            tabla.c.id == row.id,
            tabla.c.costo_tp_fuente == row.costo_tp_fuente,
            tabla.c.costo_tp_unitario_ars == row.costo_tp_unitario_ars,
        )
        if db.execute(sigue.with_for_update()).first() is None:
            continue
        copiadas = ("order_id", "item_id", "variation_id")
        db.execute(
            insert(respaldo).from_select(
                ["costo_id", *copiadas, "fila", "motivo"],
                select(
                    tabla.c.id,
                    *(tabla.c[c] for c in copiadas),
                    func.to_jsonb(literal_column(tabla.name)),
                    literal("list 8 first price corrected"),
                ).where(tabla.c.id == row.id),
            )
        )
        origen, moneda, tipo_cambio, ars, fuente = valores
        db.execute(
            update(tabla)
            .where(tabla.c.id == row.id)
            .values(
                costo_tp_origen=origen,
                costo_tp_moneda=moneda,
                costo_tp_tipo_cambio=tipo_cambio,
                costo_tp_unitario_ars=ars,
                costo_tp_at=func.now(),
            )
        )
        result.resolved += 1
        result.resolved_by_fuente[fuente] += 1
        result.written += 1
        result.written_by_fuente[fuente] += 1


@dataclass(frozen=True)
class CostoTpHoy:
    """A product's unit TP cost today, in the currency it is loaded in."""

    costo: Decimal
    moneda: str
    tipo_cambio: Optional[Decimal]
    costo_ars: Decimal
    fuente: str

    @property
    def es_lista_gbp(self) -> bool:
        return self.fuente == FUENTE_TP_LISTA_GBP


def costos_hoy(db: Session, item_ids: Iterable[int]) -> Dict[int, CostoTpHoy]:
    """`{item: the TP cost a sale of today would get}`, for showing it: nothing is written. No rule of its own, the
    steps of a real sale in their order: the current list 8 (`congelar`'s `_resolve_tp_cost`), then the history (the
    late-load worker's `_resolver`), then, for an item never on list 8 with a publication in the TP store, the GBP
    list (`_lista_gbp`) at today's rate. A current price that is refused (companies that disagree) goes on to the history
    too, as a sale's would. An item without a TP cost is absent. A fixed number of statements whatever
    the number of items. Raises `CombosNoSincronizados` while the combos are not synced: "no cost" would be a guess."""
    ids = {item_id for item_id in item_ids if item_id is not None}
    if not ids:
        return {}
    exigir_combos_disponibles(db)
    combos = componentes_por_combo(db, ids)
    todos = ids | {componente_id for componentes in combos.values() for componente_id, _ in componentes}
    precios, rechazados = _precios_lista8(db, todos)
    tc: Dict[str, Any] = {}
    costos: Dict[int, CostoTpHoy] = {}
    for item_id in ids:
        tp = _resolve_tp_cost(db, item_id, precios, rechazados, combos, tc)
        if tp is not None:
            costos[item_id] = CostoTpHoy(tp.costo_origen, tp.moneda, tp.tipo_cambio, tp.costo_unitario_ars, tp.fuente)
    faltan = ids - costos.keys()
    if not faltan:
        return costos

    hoy = ahora_local().date()
    componentes = {componente_id for item_id in faltan for componente_id, _ in combos.get(item_id, ())}
    historia = _historia_lista8(db, sorted(faltan | componentes))
    rates = usd_rates_by_date(db, [hoy])
    nunca = set()
    for item_id in faltan:
        valores, motivo = _resolver(item_id, hoy, historia, combos, rates)
        if valores is not None:
            costos[item_id] = CostoTpHoy(*valores)
        elif motivo == SKIP_FUERA_CATALOGO:
            nunca.add(item_id)
    en_tienda = _items_en_tienda_tp(db, nunca)
    if en_tienda:
        lista_gbp = _historia_lista8(db, sorted(en_tienda), GBP_LIST_COSLIS_ID)
        rate = _resolve_usd_rate(db, tc)
        for item_id in en_tienda:
            valores, _ = _lista_gbp(lista_gbp.get(item_id, []), hoy, rate[0] if rate else None)
            if valores is not None:
                costos[item_id] = CostoTpHoy(*valores)
    return costos


def _items_en_tienda_tp(db: Session, item_ids: Set[int]) -> Set[int]:
    """The items with a publication in the TP store (`mlas_en_tienda_tp`): the only ones the GBP list fallback reaches."""
    if not item_ids:
        return set()
    P = MercadoLibreItemPublicado
    pares = db.query(P.item_id, P.mlp_publicationID).filter(P.item_id.in_(sorted(item_ids))).distinct().all()
    en_tienda = mlas_en_tienda_tp(db, [mla for _, mla in pares])
    return {item_id for item_id, mla in pares if mla in en_tienda}


def pendiente_tp() -> Any:
    """The rows the backfill and the late-load worker (re)resolve: no TP cost
    yet, or only the GBP list fallback a list-8 price may replace."""
    return or_(
        MlOrderItemCosto.costo_tp_unitario_ars.is_(None),
        MlOrderItemCosto.costo_tp_fuente == FUENTE_TP_LISTA_GBP,
    )


def completar_lista_gbp(db: Session, order_id: int) -> BackfillTpResult:
    """Ingestion hook (`costeo_service.congelar`): the GBP list fallback for the
    TP-store rows of `order_id` still without a TP cost. Writes ONLY
    `lista_gbp`; anything list 8 could give stays for the worker/backfill.

    NEVER raises: a TP cost never decides whether a sale is ingested. Runs in
    its own savepoint; any failure (unsynced combos included) rolls back only
    the fallback, is logged, and leaves the rows NULL for the backfill."""
    result = BackfillTpResult()
    savepoint = db.begin_nested()
    try:
        _completar_lista_gbp(db, order_id, result)
        savepoint.commit()
    except CombosNoSincronizados:
        savepoint.rollback()
        logger.warning("tp_cost_resolver: combos not synced -- GBP list fallback skipped for order_id=%s", order_id)
    except Exception:  # noqa: BLE001 -- the fallback must never break the ingestion
        savepoint.rollback()
        logger.exception("tp_cost_resolver: GBP list fallback failed for order_id=%s", order_id)
    return result


def _completar_lista_gbp(db: Session, order_id: int, result: BackfillTpResult) -> None:
    C = MlOrderItemCosto
    rows = (
        db.query(C.id, C.producto_item_id, C.item_id, MlOrdersOps.date_created)
        .outerjoin(MlOrdersOps, MlOrdersOps.order_id == C.order_id)
        .filter(C.order_id == order_id, C.costo_tp_unitario_ars.is_(None))
        .order_by(C.id)
        .all()
    )
    en_tienda = mlas_en_tienda_tp(db, [row.item_id for row in rows]) if rows else set()
    rows = [row for row in rows if row.item_id in en_tienda]
    if not rows:
        return
    result.examined = len(rows)
    resolver_y_escribir(db, rows, leer_datos(db, rows), False, result, fuentes=frozenset({FUENTE_TP_LISTA_GBP}))
