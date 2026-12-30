"""Router: the Métricas ML board (ODD `metricas-ml-tablero` T3).

`GET /ml-metricas/board` -- one row per product (or per publication) with
sales windows, markup now vs before, 90-day sparklines, last sale and
ageing, plus the KPI strip and every chip count. The heavy lifting lives in
`app.services.ml_daily_metrics.board`; this module parses and validates the
params, applies the permission rules and shapes the response.

Permissions (migration `20261001_ml_metricas_permisos`):
- `ml_metricas.ver` (or, for canal=ml, `ventas_ml.ver_dashboard`): the screen at all (403 without it).
- `ml_metricas.ver_ganancia`: Total Gauss, markup and anything derived from
  them (sorting by them, the "Margen cayendo" alert). Without it those
  fields come back `null` and asking to sort/filter by them is 403 -- same
  split as `dashboard_tplink.ver` / `.ver_ganancia`. "Costos TP"
  (`costos_tp`, Total TP and Markup TP) is a profit view too: 403 without it.
- `tplink.solo` (opt-in, wins over every other permission; still needs a canal=ml permission): locked to the TP store
  group (the client store filter is intersected), always "Costos TP" (Total TP and Markup TP without
  `ver_ganancia`), never a Gauss figure (`_tp_solo_response`, `TP_SOLO_DENY_CSV`), no PM filter (422), PM scope or
  PM facet, and only the product, publication and "Agrupado" by tienda views (422 otherwise).
- `canal` (vpf-metricas-canal-fe S5, L23: "fuera needs ver_metricas_pdf only, ml needs ml_metricas.ver, todo needs
  both"): every board endpoint asks `ml_metricas.ver` for canal=ml, `ventas_fuera.ver_metricas_pdf` for canal=fuera and
  both for canal=todo (`require_ver`); `tplink.solo` gets 403 on fuera/todo. Since /dashboard-metricas-ml redirects
  here (vpf-pdf-metricas L26 A), `ventas_ml.ver_dashboard` opens canal=ml as `ml_metricas.ver` does.
- The profit view per canal (S6, L24: "mirror L23 per channel"): `ml_metricas.ver_ganancia` for ml,
  `ventas_fuera.ver_ganancia` for fuera, both for todo (`_can_see_margin`). On canal=ml only, the old dashboard's pair
  `ventas_ml.ver_dashboard` + `ventas_ml.ver_ganancia` opens the BASE margin, what that dashboard showed
  (`_margen_base`): `can_see_margin` and the rows' and KPIs' Total Gauss and markup. Costos TP, restar publicidad,
  margin sorts, the margen_cayendo alert, sell out, costo SI and the export's margin columns stay on the profit view.
"""

from __future__ import annotations

import csv
import json
import logging
import io
from dataclasses import replace
from decimal import Decimal
from datetime import date, datetime
from typing import Annotated, Any, Callable, Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Tuple, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi import Path as FastapiPath
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permiso
from app.core.abandoned_requests import stop_when_client_leaves
from app.core.exceptions import api_error
from app.core.database import get_background_db, get_db
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_state import TBState
from app.models.usuario import Usuario
from app.schemas.cliente_contacto import ContactoOut, VendedorClienteOut, datos_out
from app.schemas.costo_si import CostoSiPayload
from app.services.anura import contacto_cliente, reproduccion
from app.services.costo_si import columna, lote
from app.services.ml_sales_query.params import parse_csv_ids, parse_csv_stores, parse_csv_strings
from app.services.ml_daily_metrics import board, fuera, groups
from app.services.ml_daily_metrics import acceso_canal

# What each canal needs, shared with the stock audit (`acceso_canal`).
from app.services.ml_daily_metrics.acceso_canal import (  # noqa: F401 (re-exported: read as ml_metricas.<name>)
    PERMISO_VER,
    PERMISO_GANANCIA,
    PERMISO_GANANCIA_FUERA,
    PERMISO_VER_DASHBOARD,
    PERMISO_GANANCIA_DASHBOARD,
    VER_ML,
    VER_FUERA,
    GANANCIA_ML,
    MARGEN_BASE_DASHBOARD,
    GANANCIA_FUERA,
    PERMISOS_CANAL,
    GANANCIA_CANAL,
    cumple as _cumple,
    can_see_margin as _can_see_margin,
)
from app.services.ml_daily_metrics import visibilidad as vis
from app.services.ml_publications.view import stock_audit
from app.services.ml_publications.view.filters import FilterError, PublicationFilter, normalize_q
from app.services.ml_promotions_service import (
    KNOWN_PROMOTION_TYPES,
    fetch_mlas_by_promo_name,
    fetch_mlas_with_active_promo_type,
    fetch_mlas_with_started,
)
from app.services.combos.componentes import CombosNoSincronizados
from app.services.ml_orders_ingestion.tp_cost_resolver import CostoTpHoy, costos_hoy
from app.services.promo_filter_resolver import resolve_promo_term
from app.services.ml_daily_metrics.periodo import resolve_period
from app.services.ml_daily_metrics.kpi_strip import (
    BoardKpisWithAds,
    BoardPeriod,
    KpiMoney,
    KpiSinIva,
    KpiAgeing,  # noqa: F401 -- part of this router's public surface (its tests import it from here)
    CuponesFigures,
    SellInOutFigures,
    build_board_kpis,
    build_kpis,
    build_sin_iva_kpis,
    kpi_cupones_tp_of,
    cupones_of,
    round_money,
    round_pp,
    sell_in_out_of,
)
from app.services import cliente_contacto, pm_scope
from app.services.permisos_modulos import PERMISO_ML_ADS_CUPONES
from app.services.permisos_service import PermisosService
from app.services.product_facets import ProductFacetOptions
from app.services.tiendas_oficiales import TPLINK_CLAVE, StoreClaveNotConfigured, require_store_ids_for_clave
from app.services.tplink_solo import es_tplink_solo, lock_stores
from app.routers.ventas_fuera_pdf import PERMISO_VER as PERMISO_FUERA
from app.utils.csv_cells import csv_text


def _nombres(requisitos: Tuple[Tuple[Tuple[str, ...], ...], ...]) -> str:
    """The requirements as a 403 names them: the first code of each, joined by " y "."""
    return " y ".join(requisito[0][0] for requisito in requisitos)


# The CSV streams this many rows per page, each page on its own short DB
# session: memory and the pooled connection follow ONE page, never the file.
EXPORT_PAGE_SIZE = 500

# `tplink.solo`: the one "Agrupado" dimension it may read, and the Gauss figures it never gets -- the response keys
# (dropped at any depth by `_tp_solo_response`) and the CSV columns. Its markup fields carry Markup TP.
TP_SOLO_DIMENSION = "tienda"
# Sell out (sell-in-sell-out T11) is on the Gauss basis too. No sell in (Costo SI T3 D1): the cost is costo SI and the
# sell out is added to the profit ("c/ SO").
SELL_CSV_HEADER = (
    "Sell out",
    "Sell out pendientes",
    "Total Gauss c/ SO",
    "Markup c/ SO %",
)
# "Costos TP" (not `tplink.solo`): the figures of `TpCostFigures`, after Total TP.
TP_COST_CSV_HEADER = (
    "Costo TP unit.",
    "Moneda costo TP unit.",
    "Origen costo TP unit.",
    "Costo TP del período",
    "Unidades tienda TP",
)
# Coupon campaigns (ml-coupon-campaigns S5b): Total Gauss plus their aportes, and the markup with them.
COUPON_CSV_HEADER = ("Total Gauss c/ SO y cupones", "Markup c/ SO y cupones %")
TP_SOLO_DENY_KEYS = frozenset({"total_gauss", "sell_in_out", "cupones", "costo_si"})
# The TP-Link user never reads "TP": the TP columns of its file carry neutral names.
TP_SOLO_CSV_RENAMES = {"Costo TP": "Costo", "Total TP": "Total", "TP incompletas": "Incompletas"}
TP_SOLO_DENY_CSV = frozenset({"Total Gauss", *SELL_CSV_HEADER, *COUPON_CSV_HEADER})

logger = logging.getLogger(__name__)
# The code Publicaciones ML answers when the promotions database cannot resolve a `promo:` search.
PROMO_SEARCH_UNAVAILABLE = "filtro_no_disponible"
# "Promo aplicada", the Auditoría de stock's filter: with a started promotion, or without one.
PROMO_APLICADA = ("con", "sin")

router = APIRouter(prefix="/ml-metricas", tags=["ML Métricas"])


def require_ver(
    request: Request, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)
) -> Usuario:
    """The board at all, per the requested `canal` (S5): canal=ml `ml_metricas.ver`, canal=fuera
    `ventas_fuera.ver_metricas_pdf`, canal=todo both. 403 naming the first one missing. Read from the query string
    (the `canal` param itself is `board_filter`'s, which 422s an unknown one)."""
    canal = request.query_params.get("canal") or "ml"
    permisos = PermisosService(db)
    for requisito in PERMISOS_CANAL.get(canal, PERMISOS_CANAL["ml"]):
        if not _cumple(permisos, current_user, requisito):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Falta el permiso {requisito[0][0]}")
    return current_user


def _tp_solo(db: Session, user: Usuario) -> bool:
    """Whether the caller is TP-only (`tplink.solo`): the one seam every endpoint asks, through `get_tp_solo`."""
    return es_tplink_solo(db, user)


def get_tp_solo(current_user: Usuario = Depends(require_ver), db: Session = Depends(get_db)) -> bool:
    """`_tp_solo`, resolved ONCE per request: FastAPI caches a dependency within a request, so the filter and the
    endpoint share the answer."""
    return _tp_solo(db, current_user)


# Defaults to None for a direct (non-FastAPI) call, which resolves it itself (`_tp_solo_of`): never "not TP-only"
# by omission.
TpSolo = Annotated[Optional[bool], Depends(get_tp_solo)]


def _tp_solo_of(tp_solo: Optional[bool], db: Session, user: Usuario) -> bool:
    return _tp_solo(db, user) if tp_solo is None else tp_solo


# ── Response models ──────────────────────────────────────────────


class RowAds(BaseModel):
    """Product Ads of a row, present only with `restar_publicidad` and `ver_ganancia`."""

    cost: float  # net of IVA, the amount already subtracted from `total_gauss`


class BoardRow(BaseModel):
    key: str
    product_item_id: int
    mla: Optional[str] = None
    title: str
    sku: Optional[str] = None
    marca: Optional[str] = None
    publications_count: int
    # Distinct products of a group row (the "Agrupado" view); null elsewhere.
    products_count: Optional[int] = None
    # Operations of a group row in the period (packs or lone orders, the Operaciones KPI's count): only on the
    # "Ranking de marcas" (its "Ventas") and on a page sorted by them (`sort=operations`); absent otherwise, so every
    # other answer keeps its bytes.
    operations: Optional[int] = Field(default=None, exclude_if=lambda value: value is None)
    # The tree level of a row of the "Agrupado" view (a level kind, or
    # "product" at the leaf) and what it opens into (null at the leaf);
    # null in the other views.
    level: Optional[str] = None
    child_level: Optional[str] = None
    units: int
    units_24h: int
    units_3d: int
    units_7d: int
    units_15d: int
    units_30d: int
    gross: float
    total_gauss: Optional[float] = None
    markup_pct: Optional[float] = None
    markup_prev_pct: Optional[float] = None
    markup_delta_pp: Optional[float] = None
    markup_min_90d: Optional[float] = None
    markup_max_90d: Optional[float] = None
    series_units_90d: List[int]
    series_markup_90d: Optional[List[Optional[float]]] = None
    ads: Optional[RowAds] = None
    # "Costos TP" ON only: the row's known Total TP (null when it has no TP-store operation with a TP cost) and
    # its TP-store sold lines without a TP cost.
    total_tp: Optional[float] = None
    tp_incompletos: Optional[int] = None
    # `tplink.solo` only (owner 21/12: "la columna de Costo tp como costo"): the TP cost of the row's operations that
    # have one, the cost its Total and Markup use; null when none has it (never 0). Absent for everyone else, so
    # their answers keep their bytes.
    costo_tp: Optional[float] = Field(default=None, exclude_if=lambda value: value is None)
    # Sell out (sell-in-sell-out T11; no sell in, Costo SI T5 PR B): only with `ml_metricas.ver_ganancia`.
    sell_in_out: Optional[SellInOutFigures] = None
    # Coupon campaigns' aportes, total and markup c/ SO y cupones (ml-coupon-campaigns S5b): same gate as sell out.
    cupones: Optional[CuponesFigures] = None
    last_sale_at: Optional[datetime] = None
    ageing_days: Optional[int] = None
    # `productos_erp.stock` of the row's product (a publication row: its
    # current product's); null when the ERP has none.
    stock: Optional[int] = None
    alerts: List[str]
    # Publication attributes (publication rows and nested rows only).
    status: Optional[str] = None
    listing_type: Optional[str] = None
    # clasica | clasica_cofinanciada | cuotas_3 | cuotas_6 | cuotas_9 | cuotas_12, else ML's raw listing type.
    listing_kind: Optional[str] = None
    is_catalog: Optional[bool] = None
    is_full: Optional[bool] = None
    store_id: Optional[int] = None
    is_best: Optional[bool] = None
    thumbnail: Optional[str] = None
    # The product's CURRENT unit costo SI, informative (L75): the board's own cost (`sell_in_out.costo`) is the
    # period's frozen total. Null without `ml_metricas.ver_ganancia`, on a group row, on "sin producto" and for a
    # product with no cost (never 0).
    costo_si: Optional[CostoSiPayload] = None
    # "Costos TP" ON only, with the same permission as `costo_si`; absent otherwise (and for `tplink.solo`, which has
    # `costo_tp`), so every other answer keeps its bytes.
    tp_cost: Optional[TpCostFigures] = Field(default=None, exclude_if=lambda value: value is None)


class TpUnitCost(BaseModel):
    """A product's unit TP cost today, in the currency it is loaded in (`tp_cost_resolver.CostoTpHoy`). `gbp_list`: it is
    not on the TP list and the GBP list cost stands in."""

    costo: float
    moneda: str
    gbp_list: bool = False
    tipo_cambio: Optional[float] = None
    costo_ars: float


class TpCostFigures(BaseModel):
    """A row's TP costs. `unit`: the product's today, informative like `costo_si`; null without one (when `unit_read`), on
    a group row, on "sin producto" and when it could not be read (`unit_read` false: a dash, never "no cost").
    `period`: the TP cost of the row's TP-store sales, the part of the cost the markup takes from the TP list; null
    with no known one. `units`: how many of the row's units those sales are."""

    unit: Optional[TpUnitCost] = None
    unit_read: bool
    period: Optional[float] = None
    units: int


class BoardFacets(BaseModel):
    # Operations of the period per store bucket, and every operation once ("Todas").
    stores: Dict[str, int]
    stores_total: int
    # The store buckets that still hold rows under every other filter: their chip selects rows even at 0.
    stores_with_rows: List[str] = []
    pub_status: Dict[str, int]
    pub_type: Dict[str, int]
    alerts: Dict[str, Optional[int]]
    stock: Dict[str, int]
    # Same buckets as `KpiAgeing` (`over_60` is the "Ageing > 60d" alert).
    ageing: Dict[str, int]
    # Marca / categoría / subcategoría / PM options, each narrowed by every
    # OTHER active filter (stores included), never by its own.
    product: ProductFacetOptions


class BoardResponse(BaseModel):
    period: BoardPeriod
    group_by: str
    # What the "group" view sums by; null in the product/publication views.
    dimension: Optional[str] = None
    # The levels of the "group" view's tree, top first, "product" last; null elsewhere.
    levels: Optional[List[str]] = None
    total: int
    with_sales_count: int
    limit: int
    offset: int
    can_see_margin: bool
    refreshed_at: Optional[datetime] = None
    kpis: BoardKpisWithAds
    facets: BoardFacets
    rows: List[BoardRow]


class FueraTipo(BaseModel):
    tipo: str
    letra: str
    cantidad: int


class FueraSinProducto(BaseModel):
    """Fuera sold lines of rows without product, and their Venta (with VAT, as the rows' Venta)."""

    lineas: int
    monto: float


class FueraOtroCosto(BaseModel):
    """Total Gauss and markup of the fuera lines on the cost basis the board is NOT showing; null without the profit
    view."""

    costo: str
    margin: Optional[float] = None
    markup_pct: Optional[float] = None


class FueraUltimoPdf(BaseModel):
    """The newest upload with a detailed report (`vendedor` null = "Todos")."""

    created_at: datetime
    empresa: str
    vendedor: Optional[str] = None


class KpiFuera(BaseModel):
    """The "Por fuera" block (vpf-metricas-canal-fe C3): documents of the period by type, their cheque surcharge
    (never in Venta), the "sin producto" lines, the other cost basis and how fresh the PDFs are."""

    comprobantes: int
    por_tipo: List[FueraTipo]
    recargo_cheque: float
    sin_producto: FueraSinProducto
    otro_costo: FueraOtroCosto
    ultimo_pdf: Optional[FueraUltimoPdf] = None


class KpiCanal(BaseModel):
    units: int
    gross: float
    margin: Optional[float] = None
    markup_pct: Optional[float] = None


class KpiPorCanal(BaseModel):
    ml: KpiCanal
    fuera: KpiCanal


class KpiMoneyPorCanal(KpiMoney):
    """Facturado with canal=fuera|todo; with canal=todo also its daily series per channel."""

    series_por_canal: Optional[Dict[str, List[float]]] = None


class BoardFueraKpis(BoardKpisWithAds):
    """The strip with canal=fuera|todo: also how many fuera sold lines have an unknown Venta with VAT (no legal VAT
    rate to derive from their document, vpf-metricas-canal S13/S14): their Venta adds nothing, so the screen can say
    it; the "Por fuera" block; and with canal=todo the split per channel (`por_canal`, `gross.series_por_canal`).
    Never on the ML board (its bytes stay as they were)."""

    venta_desconocida_lineas: int
    gross: KpiMoneyPorCanal
    fuera: KpiFuera
    por_canal: Optional[KpiPorCanal] = None
    # canal=fuera only (metricas-fuera-iva): the Venta-based figures without VAT, the screen's default.
    sin_iva: Optional[KpiSinIva] = None


class BoardFueraFacets(BoardFacets):
    """The chips with canal=fuera|todo: also the empresa and vendedor options of the period's fuera lines, each
    narrowed by the other's filter (S15), and each company's documents of the period. Never on the ML board."""

    empresas: List[str]
    vendedores: List[str]
    empresa_documentos: Dict[str, int]
    vendedor_documentos: Dict[str, int]


class BoardFueraRow(BoardRow):
    """A row with canal=fuera|todo: where its sales come from (`board.canal_of`; "ml" by publication) and its period
    cost (`costo`, `_fuera_row`)."""

    canal: str
    costo: Optional[float]
    # canal=fuera only (metricas-fuera-iva): the row's Venta without VAT (the PDF lines' `precio`).
    gross_sin_iva: Optional[float] = None


class BoardFueraResponse(BoardResponse):
    """`BoardResponse` with canal=fuera|todo (`BoardFueraKpis`, `BoardFueraFacets`, `BoardFueraRow`). Answered with
    the fields it was given only (`fuera_body`): `por_canal` and `gross.series_por_canal` only with canal=todo."""

    kpis: BoardFueraKpis
    facets: BoardFueraFacets
    rows: List[BoardFueraRow]


class PublicationsResponse(BaseModel):
    rows: List[BoardRow]


class ShippingTypeRow(BaseModel):
    """The period's sales of one shipping type: `modo` is the order's logistic mode as Ventas ML resolves it
    (`self_service`, `fulfillment`, `cross_docking`, `retiro`, `desconocido`, or any other ML value verbatim)."""

    modo: str
    operations: int
    units: int
    gross: float


class ShippingTypesResponse(BaseModel):
    rows: List[ShippingTypeRow]


class VendedorResumenRow(BaseModel):
    """One salesperson of "Resumen por vendedor" (`vendedor` null = the total). The cost, Total Gauss and markup are on
    the board's cost basis (`costo`, Costo D SI by default), and null without the por fuera profit view."""

    vendedor: Optional[str] = None
    operaciones: int
    unidades: float
    clientes: int
    consumidor_final_operaciones: int
    ventas_sin_iva: float
    ventas_con_iva: float
    costo: Optional[float] = None
    total_gauss: Optional[float] = None
    markup_pct: Optional[float] = None


class VendedoresResumenResponse(BaseModel):
    rows: List[VendedorResumenRow]
    total: VendedorResumenRow


class ClienteRow(BaseModel):
    """One customer of the "Clientes" view (vpf-vendedores-multi PR2). `costo`, `total_gauss` and `markup_pct` (the
    board's `costo` basis, Costo D SI by default) are only present with the por fuera profit view. The customer data
    comes from our GBP mirror (tb_customer), null when the customer is not in it."""

    cliente: str
    nombre: str
    codigo: Optional[str] = None
    vendedores: List[str]
    unidades: float
    compras: int
    devoluciones_unidades: float
    devoluciones_importe: float
    devoluciones_importe_con_iva: float
    ventas_sin_iva: float
    ventas_con_iva: float
    ticket_promedio: Optional[float] = None
    variacion_pct: Optional[float] = None
    primera_compra: Optional[date] = None
    ultima_compra: Optional[date] = None
    dias_sin_comprar: Optional[int] = None
    frecuencia_dias: Optional[float] = None
    atrasado: bool = False
    condicion_venta: Optional[str] = None
    condiciones_venta: List[str] = []
    top_marcas: List[str] = []
    top_rubros: List[str] = []
    cuit: Optional[str] = None
    condicion_iva: Optional[str] = None
    razon_social: Optional[str] = None
    localidad: Optional[str] = None
    provincia: Optional[str] = None
    # The effective phone and email (GBP's when it has one, else ours) and every one with its source (PR3).
    telefono: Optional[str] = None
    email: Optional[str] = None
    telefonos: List[ContactoOut] = []
    emails: List[ContactoOut] = []
    # The customer's vendedor (GBP's person, else the one assigned in Pricing) next to GBP's own one (PR3); not the
    # salespeople of its documents (`vendedores`). Null when the customer is not in our GBP mirror.
    vendedor_cliente: Optional[VendedorClienteOut] = None
    lista_precios: Optional[str] = None
    costo: Optional[float] = None
    total_gauss: Optional[float] = None
    markup_pct: Optional[float] = None


class ClientesResponse(BaseModel):
    rows: List[ClienteRow]
    # The first loaded fuera document: first purchase and returns count from here.
    datos_desde: Optional[date] = None
    consumidor_final_operaciones: int


class CompraLineaRow(BaseModel):
    articulo: str
    marca: Optional[str] = None
    unidades: float
    importe_sin_iva: float
    importe_con_iva: float


class CompraRow(BaseModel):
    operacion_id: int
    fecha: Optional[date] = None
    # Type, letter, point of sale and number, as GBP prints it: "Fc A 0009-00070001".
    documento: str
    devolucion: bool
    vendedor: Optional[str] = None
    unidades: float
    importe_sin_iva: float
    importe_con_iva: float
    lineas: List[CompraLineaRow]


class ComprasClienteResponse(BaseModel):
    compras: List[CompraRow]


class LlamadaClienteRow(BaseModel):
    """One real call of the customer, as the call log shows it: never its number or the customer's name."""

    anura_id: int  # the call id the play button sends (stage 2): not a number or a name
    fecha: datetime
    entrante: bool
    atendida: bool
    duracion_seg: int  # talked
    quien: str
    grabada: bool
    suelta: bool = False


class LlamadasClienteResponse(BaseModel):
    llamadas: List[LlamadaClienteRow]
    ultimo_contacto: Optional[datetime] = None
    ultimo_contacto_canal: Optional[str] = None
    dias_sin_contacto: Optional[int] = None


class GroupNodesResponse(BaseModel):
    """One page of the level below a node of the "Agrupado" tree (its child
    nodes, or its products at the last level) and how many it has in all."""

    level: str
    rows: List[BoardRow]
    total: int
    limit: int
    offset: int


# ── Params ───────────────────────────────────────────────────────


def _parse_choices(raw: Optional[str], field: str, allowed: Tuple[str, ...]) -> Tuple[str, ...]:
    values = parse_csv_strings(raw, field)
    bad = [v for v in values if v not in allowed]
    if bad:
        raise HTTPException(status_code=422, detail=f"{field} inválido: {bad} (esperado {', '.join(allowed)})")
    return values


def _no_overlap(include: Tuple[str, ...], exclude: Tuple[str, ...], field: str) -> None:
    both = [v for v in include if v in exclude]
    if both:
        raise HTTPException(status_code=422, detail=f"{field}: {both} no se puede incluir y excluir a la vez")


ADS_LEVELS = ("off", "mla", "todo")


def _ads_level(publicidad: Optional[str], restar_publicidad: Optional[bool]) -> str:
    """The toggle's position. `restar_publicidad=true` keeps meaning "mla"; `publicidad` names a position and
    must not contradict the boolean when both are sent."""
    if publicidad is not None and publicidad not in ADS_LEVELS:
        raise HTTPException(status_code=422, detail=f"publicidad inválida: {publicidad!r} (off | mla | todo)")
    if publicidad is None:
        return "mla" if restar_publicidad else "off"
    if restar_publicidad is not None and (publicidad, restar_publicidad) not in (("off", False), ("mla", True)):
        raise HTTPException(
            status_code=422,
            detail=f"publicidad={publicidad} contradice restar_publicidad={str(restar_publicidad).lower()}",
        )
    return publicidad


def _board_search(q: Optional[str]) -> Any:
    """The board's search text, parsed with Publicaciones ML's grammar and its `promo:` resolved: what the `q` filter
    and the find (`/board/find`) both read, so a text means the same rows in both."""
    try:
        search = normalize_q(q)
    except FilterError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        # Publicaciones ML's `promo:`: the same shared resolver, injected with this module's readers (patchable here)
        return resolve_promo_term(
            search,
            by_type=fetch_mlas_with_active_promo_type,
            by_name=fetch_mlas_by_promo_name,
            known_types=KNOWN_PROMOTION_TYPES,
        )
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("Operador promo: no disponible en Métricas ML: %s", exc)
        raise api_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            PROMO_SEARCH_UNAVAILABLE,
            "Búsqueda por promoción no disponible temporalmente",
        ) from exc


# The endpoints that order the "group" view's NODES, the only ones a `board.GROUP_SORTS` sort is taken by: the board
# (its group view), the brand ranking and the nodes below a node (above the last level). Any other answers 422.
GROUP_SORT_ROUTES = frozenset({"get_board", "get_ranking_marcas", "get_group_nodes"})


STOCK_HELP = (
    "CSV: "
    + ", ".join(board.STOCK_CHOICES)
    + " (los tres primeros, por el stock del ERP; anywhere: con stock esté donde esté, en el ERP o en Full, con sus "
    "variantes y packs)"
)


def board_filter(
    request: Request,
    date_from: Optional[str] = Query(default=None, description="YYYY-MM-DD, inclusive (default: hace 29 días)"),
    date_to: Optional[str] = Query(default=None, description="YYYY-MM-DD, inclusive (default: hoy)"),
    comparar_con: str = Query(default="periodo_anterior", description=" | ".join(board.COMPARE)),
    group_by: str = Query(default="product", description=" | ".join(board.GROUP_BY)),
    dimension: str = Query(default="marca", description="Con group_by=group: " + " | ".join(board.DIMENSIONS)),
    stores: Optional[str] = Query(default=None, description="CSV de mlp_official_store_id y/o 'sin_tienda'"),
    marcas: Optional[str] = Query(default=None),
    categorias: Optional[str] = Query(default=None, description="CSV de categorías (productos_erp.categoria)"),
    subcategorias: Optional[str] = Query(default=None),
    pms: Optional[str] = Query(default=None),
    q: Optional[str] = Query(
        default=None,
        description="Título, MLA, SKU/EAN o producto, con los operadores de Publicaciones ML "
        "(mla:, ean:, codigo:, marca:, desc:, promo:, *final, inicio*)",
    ),
    pub_status: Optional[str] = Query(default=None, description="CSV: " + ", ".join(board.PUB_STATUSES)),
    pub_type: Optional[str] = Query(default=None, description="CSV: " + ", ".join(board.PUB_TYPES)),
    pub_status_exclude: Optional[str] = Query(
        default=None, description="CSV a ocultar: " + ", ".join(board.PUB_STATUSES)
    ),
    pub_type_exclude: Optional[str] = Query(default=None, description="CSV a ocultar: " + ", ".join(board.PUB_TYPES)),
    alerts: Optional[str] = Query(
        default=None,
        description="CSV: "
        + ", ".join(board.ALERTS_FUERA + (board.SIN_COSTO_ALERT,))
        + " (sin_producto: canal fuera|todo; sin_costo: con costos_tp)",
    ),
    stock: Optional[str] = Query(default=None, description=STOCK_HELP),
    stock_exclude: Optional[str] = Query(default=None, description="CSV a ocultar: " + ", ".join(board.STOCK_CHOICES)),
    ageing: Optional[str] = Query(default=None, description="CSV: " + ", ".join(board.AGEING_BUCKETS)),
    ageing_exclude: Optional[str] = Query(
        default=None, description="CSV a ocultar: " + ", ".join(board.AGEING_BUCKETS)
    ),
    # OFF unless asked for: during a rolling deploy an older SPA bundle sends
    # nothing and must keep the full catalog (board, KPIs, CSV). The page
    # always sends it (on by default in the UI).
    solo_con_ventas: bool = Query(
        default=False,
        description="Sólo filas con al menos una unidad vendida en el período (sus ventanas no cambian)",
    ),
    restar_publicidad: Optional[bool] = Query(
        default=None,
        description="Restar el costo de publicidad de Total Gauss y markup (requiere ml_metricas.ver_ganancia). "
        "true equivale a publicidad=mla",
    ),
    publicidad: Optional[str] = Query(
        default=None,
        description="off | mla | todo: nada, sólo la publicidad de las MLA, o además la que ninguna publicación "
        "posee (Display, Brand Ads) en los totales de la vista sin filtros (requiere ml_metricas.ver_ganancia)",
    ),
    sort: str = Query(default="gross", description=" | ".join(board.SORTS + board.FUERA_SORTS + board.GROUP_SORTS)),
    sort_dir: str = Query(default="desc", description="asc | desc"),
    canal: str = Query(
        default="ml",
        description="ml | fuera | todo: las ventas de Mercado Libre, las ventas por fuera (PDF de GBP) o ambas "
        "(fuera y todo requieren ventas_fuera.ver_metricas_pdf)",
    ),
    costo: str = Query(
        default="costo_d",
        description="Costo de las ventas por fuera: costo_d (Precio Costo x (1 + Costo D % vigente a la fecha)) | costo (Precio Costo)",
    ),
    empresas: Optional[str] = Query(default=None, description="CSV de empresas de las ventas por fuera"),
    vendedores: Optional[str] = Query(default=None, description="CSV de vendedores de las ventas por fuera"),
) -> board.BoardFilter:
    """Every board filter, validated (422 on anything unknown)."""
    if canal not in fuera.CANALES:
        raise HTTPException(status_code=422, detail=f"canal inválido: {canal!r} ({' | '.join(fuera.CANALES)})")
    if costo not in fuera.COSTOS:
        raise HTTPException(status_code=422, detail=f"costo inválido: {costo!r} ({' | '.join(fuera.COSTOS)})")
    if canal == "fuera" and group_by == "publication":
        # A publication is an ML one: por fuera has none (vpf-metricas-canal S10).
        raise HTTPException(status_code=422, detail="canal=fuera no tiene vista por publicación (group_by=publication)")
    if group_by not in board.GROUP_BY:
        raise HTTPException(status_code=422, detail=f"group_by inválido: {group_by!r}")
    if dimension not in board.DIMENSIONS:
        raise HTTPException(status_code=422, detail=f"dimension inválida: {dimension!r}")
    if comparar_con not in board.COMPARE:
        raise HTTPException(status_code=422, detail=f"comparar_con inválido: {comparar_con!r}")
    if sort in board.FUERA_SORTS and canal != "fuera":
        # Only the PDF lines have a Venta without VAT (metricas-fuera-iva).
        raise HTTPException(status_code=422, detail=f"sort={sort} requiere canal=fuera")
    if sort not in board.SORTS + board.FUERA_SORTS + board.GROUP_SORTS:
        raise HTTPException(status_code=422, detail=f"sort inválido: {sort!r}")
    if sort in board.GROUP_SORTS and getattr(request.scope.get("route"), "name", None) not in GROUP_SORT_ROUTES:
        # Only a node of the grouped view counts its operations: never a 500 where the rows are products.
        raise HTTPException(status_code=422, detail=f"sort={sort} sólo aplica a la vista agrupada")
    if sort_dir not in ("asc", "desc"):
        raise HTTPException(status_code=422, detail=f"sort_dir inválido: {sort_dir!r}")
    if sort == "listing_kind" and group_by == "group":
        # A node groups publications of every kind: it has no kind to order by, and another order would be a lie.
        raise HTTPException(status_code=422, detail="sort=listing_kind no aplica a la vista agrupada")
    desde, hasta = resolve_period(date_from, date_to)
    ads_level = _ads_level(publicidad, restar_publicidad)
    pub_status_in = _parse_choices(pub_status, "pub_status", board.PUB_STATUSES)
    pub_status_out = _parse_choices(pub_status_exclude, "pub_status_exclude", board.PUB_STATUSES)
    pub_type_in = _parse_choices(pub_type, "pub_type", board.PUB_TYPES)
    pub_type_out = _parse_choices(pub_type_exclude, "pub_type_exclude", board.PUB_TYPES)
    _no_overlap(pub_status_in, pub_status_out, "pub_status")
    _no_overlap(pub_type_in, pub_type_out, "pub_type")
    stock_in = _parse_choices(stock, "stock", board.STOCK_CHOICES)
    stock_out = _parse_choices(stock_exclude, "stock_exclude", board.STOCK_CHOICES)
    _no_overlap(stock_in, stock_out, "stock")
    ageing_in = _parse_choices(ageing, "ageing", board.AGEING_BUCKETS)
    ageing_out = _parse_choices(ageing_exclude, "ageing_exclude", board.AGEING_BUCKETS)
    _no_overlap(ageing_in, ageing_out, "ageing")
    search = _board_search(q)
    return board.BoardFilter(
        date_from=desde,
        date_to=hasta,
        compare=comparar_con,
        group_by=group_by,
        dimension=dimension,
        stores=parse_csv_stores(stores),
        marcas=parse_csv_strings(marcas, "marcas"),
        categorias=parse_csv_strings(categorias, "categorias"),
        subcategorias=parse_csv_ids(subcategorias, "subcategorias"),
        pms=parse_csv_ids(pms, "pms"),
        # Publicaciones ML's search: its operators (`normalize_q`) and its `promo:` resolver (503 when down)
        q=search,
        pub_status=pub_status_in,
        pub_type=pub_type_in,
        pub_status_exclude=pub_status_out,
        pub_type_exclude=pub_type_out,
        alerts=_parse_choices(
            alerts, "alerts", (board.ALERTS if canal == "ml" else board.ALERTS_FUERA) + (board.SIN_COSTO_ALERT,)
        ),
        stock=stock_in,
        stock_exclude=stock_out,
        ageing=ageing_in,
        ageing_exclude=ageing_out,
        solo_con_ventas=solo_con_ventas,
        restar_publicidad=ads_level != "off",
        restar_todo=ads_level == "todo",
        sort=sort,
        sort_desc=sort_dir == "desc",
        # The ML board reads none of the fuera choices: with canal=ml the filter is the one it always was.
        **(
            {}
            if canal == "ml"
            else dict(
                canal=canal,
                costo=costo,
                empresas=parse_csv_strings(empresas, "empresas"),
                vendedores=parse_csv_strings(vendedores, "vendedores"),
            )
        ),
    )


def board_filter_tp(
    f: board.BoardFilter = Depends(board_filter),
    costos_tp: bool = Query(
        default=False,
        description="Costo TP en las operaciones de la tienda TP-Link (clave tplink): el total, el markup y el markup "
        "c/ SO de esas operaciones usan el costo TP, y Total TP se informa aparte (requiere ml_metricas.ver_ganancia)",
    ),
    promo_aplicada: Optional[str] = Query(
        default=None,
        description="con | sin: sólo lo vendido por publicaciones con (sin) una promoción iniciada; por fuera, de los "
        "productos que tienen una así (filtro de la Auditoría de stock)",
    ),
    ocultar_sin_stock: bool = Query(
        default=False,
        description="Deja afuera los productos sin stock (ERP + Full en 0), como la Auditoría de stock",
    ),
    fuera_by_publication: bool = Query(
        default=False,
        description="Con canal=fuera: tienda, estado y tipo de publicación dejan las ventas de los productos que "
        "tienen una publicación así (lo que lista la Auditoría de stock); sin esto no cambian las ventas por fuera",
    ),
    stock_by_row: bool = Query(
        default=False,
        description="El filtro stock lee el stock de la fila de la Auditoría de stock donde va cada producto (una "
        "variante o un pack, el de su producto base); sin esto, el del propio producto",
    ),
    stock_anywhere_count: bool = Query(
        default=False,
        description="Contar también la opción anywhere del filtro stock (facets.stock.anywhere)",
    ),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> board.BoardFilter:
    """`board_filter` plus "Costos TP": 403 without the profit view, and the TP store group resolved from the
    `tplink` clave here, server-side (503 when none is configured: never every store). A `tplink.solo` user gets
    the TP lock instead, whatever `costos_tp` says (`_tp_solo_filter`). Ventas por fuera is gated first
    (`_fuera_gate`)."""
    tp_solo = _tp_solo_of(tp_solo, db, current_user)
    _fuera_gate(db, current_user, f, tp_solo)
    f = _with_audit_scope(db, f, promo_aplicada, ocultar_sin_stock, fuera_by_publication, stock_by_row)
    if stock_anywhere_count or board.STOCK_ANYWHERE in (*f.stock, *f.stock_exclude):
        f = replace(f, stocked=stock_audit.stocked_products(db, _shown_publications(f), buildable=True))
    if tp_solo:
        return _tp_solo_filter(db, f)
    _figuras_gate(db, current_user, f)
    f = _alcance_vendedor(db, current_user, f)
    if not costos_tp:
        if f.sort == "total_tp":
            raise HTTPException(status_code=422, detail="sort=total_tp requiere costos_tp=true")
        if board.SIN_COSTO_ALERT in f.alerts:
            raise HTTPException(status_code=422, detail="alerts=sin_costo requiere costos_tp=true")
        return f
    if not _can_see_margin(db, current_user, f.canal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Ver los costos de lista 8 requiere {_nombres(GANANCIA_CANAL[f.canal])}",
        )
    return replace(f, costos_tp=True, tp_store_ids=_tp_store_ids(db))


def _with_audit_scope(
    db: Session,
    f: board.BoardFilter,
    promo_aplicada: Optional[str],
    ocultar_sin_stock: bool,
    fuera_by_publication: bool,
    stock_by_row: bool,
) -> board.BoardFilter:
    """`f` with the Auditoría de stock's own filters resolved (`board.AuditScope`), as that screen resolves them: the
    started promotions, and the products of its rows under the same publication filters. `f` itself when none is on.
    422 on an unknown value; 503 when the promotions cannot be read, never the unfiltered figures."""
    if promo_aplicada is not None and promo_aplicada not in PROMO_APLICADA:
        raise HTTPException(
            status_code=422, detail=f"promo_aplicada inválido: {promo_aplicada!r} ({' | '.join(PROMO_APLICADA)})"
        )
    by_publication = (
        fuera_by_publication
        and f.canal == "fuera"
        and bool(f.stores or f.pub_status or f.pub_type or f.pub_status_exclude or f.pub_type_exclude)
    )
    by_row = stock_by_row and bool(f.stock or f.stock_exclude)
    if promo_aplicada is None and not ocultar_sin_stock and not by_publication and not by_row:
        return f
    con = sin = None
    if promo_aplicada is not None:
        started = _started_promotions()
        con, sin = (started, None) if promo_aplicada == "con" else (None, started)
    promo_only = PublicationFilter(mla_scope=con, mla_exclude=sin)
    shown = replace(_shown_publications(f), mla_scope=con, mla_exclude=sin)
    fuera_products = None
    if f.canal != "ml" and (promo_aplicada is not None or by_publication):
        # On Todo the store, status and type narrow the ML sales only, as on Métricas. The search stays out: the board
        # already applies it to the fuera lines, which can match it with no publication that does.
        fuera_products = stock_audit.filtered_products(db, replace(shown, q=None) if by_publication else promo_only)
    products = stock_audit.stocked_products(db, shown) if ocultar_sin_stock else None
    if by_row:
        chosen = stock_audit.products_by_stock(db, shown, f.stock, f.stock_exclude)
        products = chosen if products is None else products & chosen
        f = replace(f, stock=(), stock_exclude=())  # decided: the row's stock, not each product's own
    return replace(
        f,
        audit=board.AuditScope(
            products=products,
            fuera_products=fuera_products,
            con_promo=con,
            sin_promo=sin,
        ),
    )


def _shown_publications(f: board.BoardFilter) -> PublicationFilter:
    """The publications the board filter `f` leaves, whose Full stock counts; a promotion already resolved included."""
    scope = f.audit or board.AuditScope()
    return PublicationFilter(
        q=f.q,
        stores=tuple(int(s) for s in f.stores if s != board.NO_STORE),
        no_store=board.NO_STORE in f.stores,
        status=f.pub_status,
        status_exclude=f.pub_status_exclude,
        listing=f.pub_type,
        listing_exclude=f.pub_type_exclude,
        mla_scope=scope.con_promo,
        mla_exclude=scope.sin_promo,
    )


def _started_promotions() -> FrozenSet[str]:
    try:
        return frozenset(fetch_mlas_with_started())
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("Filtro de promo aplicada no disponible en Métricas ML: %s", exc)
        raise api_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            PROMO_SEARCH_UNAVAILABLE,
            "Filtro de promo aplicada no disponible temporalmente",
        ) from exc


def _alcance_vendedor(db: Session, user: Usuario, f: board.BoardFilter) -> board.BoardFilter:
    """canal=fuera|todo (metricas-vendedor-scope S2): without `ventas_fuera.ver_todos_vendedores` the fuera lines
    are only the user's own GBP seller's, on every answer that reads them (board, totals, options, Por vendedor,
    Clientes, CSV, the MCP); 403 without a linked seller, never everyone's. The ML half of Todo is not by seller."""
    if f.canal == "ml":
        return f
    permisos = PermisosService(db)
    try:
        alcance = vis.alcance_vendedor(db, user, lambda codigo: permisos.tiene_permiso(user, codigo))
    except vis.SinVendedor as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return f if alcance is None else replace(f, alcance_vendedores=alcance)


def _fuera_gate(db: Session, user: Usuario, f: board.BoardFilter, tp_solo: bool) -> None:
    """canal=fuera|todo: 403 for `tplink.solo` (its lock is the TP store group, por fuera has none) and without
    `ventas_fuera.ver_metricas_pdf` (`require_ver` already asked it, S5)."""
    if f.canal == "ml":
        return
    if tp_solo:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tu acceso no incluye las ventas por fuera")
    if not PermisosService(db).tiene_permiso(user, PERMISO_FUERA):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Falta el permiso {PERMISO_FUERA}")


def _faltan_fuera(db: Session, user: Usuario, canal: str) -> FrozenSet[str]:
    """The fuera figure permissions (cost, ganancia, markup) the user lacks; none on canal=ml, which has no fuera
    figure (S3)."""
    return acceso_canal.faltan_fuera(PermisosService(db), user, canal)


def _ocultas(db: Session, user: Usuario, canal: str) -> FrozenSet[str]:
    """The answer keys blanked for the user on `canal` (`visibilidad.CLAVES`). canal=todo blanks them on the whole
    answer, the ML rows and `kpis.por_canal.ml` too: its totals mix both channels."""
    return vis.claves(_faltan_fuera(db, user, canal))


def _figuras_gate(db: Session, user: Usuario, f: board.BoardFilter) -> None:
    """403 for a sort or the falling-markup alert by a fuera figure the user cannot see, naming its permission. With
    none of the three, `_margin_gate` answers as before."""
    faltan = _faltan_fuera(db, user, f.canal)
    if not faltan or faltan == frozenset(vis.FIGURAS):
        return
    codigo = vis.sort_prohibido(faltan, f.sort, f.alerts)
    if codigo is None and f.restar_publicidad and vis.PERMISO_GANANCIA in faltan:
        codigo = vis.PERMISO_GANANCIA
    if codigo is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Falta el permiso {codigo}")


def _visible(body: dict, ocultas: FrozenSet[str]) -> JSONResponse:
    """A canal=fuera|todo JSON answer with the figures the user cannot see blanked (S3)."""
    return JSONResponse(vis.ocultar(body, ocultas))


def _tp_store_ids(db: Session) -> Tuple[int, ...]:
    try:
        return tuple(require_store_ids_for_clave(db, TPLINK_CLAVE))
    except StoreClaveNotConfigured as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


def _tp_solo_filter(db: Session, f: board.BoardFilter) -> board.BoardFilter:
    """The `tplink.solo` lock: the requested stores intersected with the TP group, the universe bounded to the MLAs
    published there (every count and facet included), "Costos TP" forced on. 422 on a PM filter, a sort by Total
    Gauss or an "Agrupado" view by anything but tienda."""
    if f.pms:
        raise HTTPException(status_code=422, detail="Tu acceso no tiene el filtro por PM")
    if f.group_by == "group" and f.dimension != TP_SOLO_DIMENSION:
        raise HTTPException(status_code=422, detail=f"Tu acceso sólo agrupa por {TP_SOLO_DIMENSION}")
    if f.sort == "total_gauss" or f.sort in board.SELL_SORTS + board.COUPON_SORTS:
        raise HTTPException(status_code=422, detail="Tu acceso no ordena por Total Gauss, sell out ni cupones")
    tp_ids = _tp_store_ids(db)
    return replace(
        f,
        stores=lock_stores(db, f.stores),
        costos_tp=True,
        tp_store_ids=tp_ids,
        mla_source=board.mlas_in_stores(tp_ids),
    )


def _margin_gate(f: board.BoardFilter, can_see_margin: bool) -> board.BoardFilter:
    """403 for a margin sort, filter or toggle without the canal's profit view (S6); the filter with the sell out
    figures (profit figures too) read only with it."""
    if can_see_margin:
        # The coupon campaigns' aportes ("... c/ SO y cupones", ml-coupon-campaigns S5b) go with sell out, but por fuera
        # has none: coupons are Mercado Libre's only (owner 30/12). A coupon sort then has no column (`_requested_order`).
        return replace(f, sell_in_out=True, cupones=f.canal != "fuera")
    if f.restar_publicidad or f.sort in board.MARGIN_SORTS or "margen_cayendo" in f.alerts:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Ordenar o filtrar por margen, o restar publicidad, requiere {_nombres(GANANCIA_CANAL[f.canal])}",
        )
    return f


# ── Shaping ──────────────────────────────────────────────────────


def _costos_si(db: Session, rows: Sequence[board.Row], can_see_margin: bool, group_view: bool = False) -> dict:
    """The current costo SI of every product of `rows`, in ONE read (`lote.actuales`) whatever the page size; none
    without the profit view, for group rows, or for "sin producto" (a negative id).

    The column is informative, so it never takes the board down: when the read fails, every row has none (the UI
    shows 'sin costo') and the failure is logged by its type only (no ids, no SQL). The savepoint keeps a database
    error from aborting the request's transaction for the reads after it."""
    if not can_see_margin or group_view:
        return {}
    ids = sorted({row.product_item_id for row in rows if row.product_item_id > 0})
    if not ids:
        return {}
    try:
        with db.begin_nested():
            return lote.actuales(db, ids)
    except SQLAlchemyError as exc:
        logger.warning("Métricas ML: costo SI unit. not read (%s); the rows show none", type(exc).__name__)
        return {}


def _shows_tp_cost(f: board.BoardFilter, can_see_margin: bool, tp_solo: bool) -> bool:
    """Whether the rows carry `tp_cost`: "Costos TP" on, with the profit view (as `costo_si`), and never for
    `tplink.solo`, whose rows have their own `costo_tp`."""
    return can_see_margin and f.costos_tp and not tp_solo


# The unit TP costs of a page's products, {} for none; None when they were not read.
TpUnitCosts = Optional[Dict[int, CostoTpHoy]]


def _tp_unit_costs(db: Session, rows: Sequence[board.Row], group_view: bool = False) -> TpUnitCosts:
    """The current unit TP cost of every product of `rows`, in one read (`tp_cost_resolver.costos_hoy`); None for group
    rows. Informative like `_costos_si`: a failed read is logged by its type and never takes the board down."""
    if group_view:
        return None
    try:
        with db.begin_nested():
            return costos_hoy(db, {row.product_item_id for row in rows if row.product_item_id > 0})
    except (SQLAlchemyError, CombosNoSincronizados) as exc:
        logger.warning("Métricas ML: costo TP unit. not read (%s); the rows show a dash", type(exc).__name__)
        return None


def _tp_cost(row: board.Row, unit_costs: TpUnitCosts) -> TpCostFigures:
    unit = (unit_costs or {}).get(row.product_item_id)
    return TpCostFigures(
        unit=None
        if unit is None
        else TpUnitCost(
            costo=float(unit.costo),
            moneda=unit.moneda,
            gbp_list=unit.es_lista_gbp,
            tipo_cambio=None if unit.tipo_cambio is None else float(unit.tipo_cambio),
            costo_ars=round_money(unit.costo_ars),
        ),
        unit_read=unit_costs is not None and row.product_item_id > 0,
        # An unknown cost is never 0.
        period=round_money(row.tp_costo) if row.total_tp is not None and row.tp_costo else None,
        units=row.tp_units or 0,
    )


def _row_out(
    row: board.Row,
    can_see_margin: bool,
    group_view: bool = False,
    leaf: bool = False,
    costos_si: Optional[dict] = None,
    margen_base: bool = False,
    tp_solo: bool = False,
    tp_on: bool = False,
    tp_unit_costs: TpUnitCosts = None,
) -> BoardRow:
    """`group_view`: a node of the "Agrupado" tree; `leaf`: a product under one; `costos_si`: `_costos_si` of the
    page; `margen_base`: Total Gauss and the markup figures without the rest of the profit view (`_margen_base`);
    `tp_solo`: a `tplink.solo` caller's row, which carries its TP cost (`_costo_tp`);
    `tp_on`: "Costos TP" for everyone else (`_shows_tp_cost`), with the page's `_tp_unit_costs`."""
    base = can_see_margin or margen_base
    known = [m for m in row.series_markup if m is not None]
    pub = row.pub
    # Alerts are product filters: a group row has none.
    alerts = [] if group_view else sorted(row.alerts() - (set() if can_see_margin else {"margen_cayendo"}))
    return BoardRow(
        key=row.key,
        product_item_id=row.product_item_id,
        mla=row.mla,
        title=row.title,
        sku=row.sku,
        marca=row.marca,
        publications_count=row.publications_count,
        products_count=row.products_count if group_view else None,
        operations=row.operations if group_view else None,
        level=row.level if group_view else (groups.PRODUCT_LEVEL if leaf else None),
        child_level=row.child_level if group_view else None,
        units=row.units,
        units_24h=row.units_24h,
        units_3d=row.windows["3d"],
        units_7d=row.windows["7d"],
        units_15d=row.windows["15d"],
        units_30d=row.windows["30d"],
        gross=round_money(row.gross),
        total_gauss=round_money(row.tg) if base else None,
        markup_pct=round_pp(row.markup) if base else None,
        markup_prev_pct=round_pp(row.markup_prev) if base else None,
        markup_delta_pp=round_pp(row.markup_delta) if base else None,
        markup_min_90d=(min(known) if known else None) if base else None,
        markup_max_90d=(max(known) if known else None) if base else None,
        series_units_90d=row.series_units,
        series_markup_90d=row.series_markup if base else None,
        ads=RowAds(cost=round_money(row.ads_cost)) if can_see_margin and row.ads_cost is not None else None,
        total_tp=round_money(row.total_tp) if can_see_margin else None,
        tp_incompletos=row.tp_incompletos if can_see_margin else None,
        costo_tp=_costo_tp(row) if tp_solo else None,
        sell_in_out=sell_in_out_of(row) if can_see_margin else None,
        cupones=cupones_of(row) if can_see_margin else None,
        last_sale_at=row.last_sale_at,
        ageing_days=row.ageing_days,
        stock=row.stock,
        alerts=alerts,
        status=pub.status if pub else None,
        listing_type=pub.listing_type if pub else None,
        listing_kind=pub.listing_kind if pub else None,
        is_catalog=pub.is_catalog if pub else None,
        is_full=pub.is_full if pub else None,
        store_id=pub.store_id if pub else None,
        thumbnail=row.thumbnail,
        costo_si=columna.payload((costos_si or {}).get(row.product_item_id)),
        tp_cost=_tp_cost(row, tp_unit_costs) if tp_on else None,
    )


def _costo_tp(x: Union[board.Row, board.Kpis]) -> Optional[float]:
    """A `tplink.solo` row's or strip's TP cost: the markup's cost, which "Costos TP" (forced for that user) takes
    from the TP cost of every TP-store operation that has one (`Board._tp_line_sums`). None with no known Total TP:
    no operation has a TP cost, and an unknown cost is never shown as 0."""
    return None if x.total_tp is None else round_money(x.costo)


def _facets(facets: board.Facets, can_see_margin: bool) -> BoardFacets:
    alerts: Dict[str, Optional[int]] = dict(facets.alerts)
    if not can_see_margin:
        alerts["margen_cayendo"] = None
    return BoardFacets(
        stores=facets.stores,
        stores_total=facets.stores_total,
        stores_with_rows=facets.stores_with_rows,
        pub_status=facets.pub_status,
        pub_type=facets.pub_type,
        alerts=alerts,
        stock=facets.stock,
        ageing=facets.ageing,
        product=facets.product,
    )


def _viewer(
    db: Session, user: Usuario, tp_solo: bool, canal: str = "ml"
) -> Tuple[bool, Optional[List[Tuple[str, str]]]]:
    """The caller's profit view of `canal` and PM scope. `tplink.solo` (ML only) sees its TP figures
    (`_tp_solo_response` drops the Gauss ones) and has no PM scope: the TP store lock bounds what it reads."""
    if tp_solo:
        return True, None
    return _can_see_margin(db, user, canal), _scope_pairs(db, user)


def _margen_base(db: Session, user: Usuario, tp_solo: bool, canal: str, can_see_margin: bool) -> bool:
    """Whether the rows and KPIs carry Total Gauss and markup: the profit view, or -- canal=ml only, never for
    `tplink.solo` -- the old ML dashboard's pair `ventas_ml.ver_dashboard` + `ventas_ml.ver_ganancia` (what that
    dashboard showed: its ganancia, no TP costs, ads, sell out nor margin sorts; vpf-pdf-metricas L26 A)."""
    if can_see_margin:
        return True
    if tp_solo or canal != "ml":
        return False
    return _cumple(PermisosService(db), user, (MARGEN_BASE_DASHBOARD,))


def _without_gauss(value):
    if isinstance(value, dict):
        return {key: _without_gauss(item) for key, item in value.items() if key not in TP_SOLO_DENY_KEYS}
    if isinstance(value, list):
        return [_without_gauss(item) for item in value]
    return value


def _tp_solo_response(response: BaseModel) -> JSONResponse:
    """The ONE place a `tplink.solo` JSON answer is shaped: every Gauss key dropped at any depth, no PM facet."""
    body = _without_gauss(response.model_dump(mode="json"))
    product = (body.get("facets") or {}).get("product")
    if isinstance(product, dict) and "pms" in product:
        product["pms"] = []
    return JSONResponse(body)


def _scope_pairs(db: Session, user: Usuario) -> Optional[List[Tuple[str, str]]]:
    """The caller's PM scope: the upper-cased (marca, categoría) pairs they
    may see (`marcas_pm` + `marca_sub_pm`), `[]` for none (or an inactive
    user), `None` for a full-view caller. Resolved server-side from the
    authenticated user, never from the query, and handed to EVERY `Board`:
    the `pms` filter can only narrow it further."""
    return pm_scope.get_pares_marca_categoria_usuario(db, user)


def build_board_response(
    db: Session,
    f: board.BoardFilter,
    *,
    limit: int,
    offset: int,
    can_see_margin: bool,
    scope_pairs: Optional[Sequence[Tuple[str, str]]],
    margen_base: bool = False,
    tp_solo: bool = False,
    tp_cupones: bool = False,
) -> BoardResponse:
    """Everything the board endpoint answers, in a FIXED number of SQL
    statements (see `board` module docstring): the page, the KPIs over the
    whole filtered set and every chip count. Split out of the endpoint so the
    Postgres volume test can drive exactly this.

    `scope_pairs` is required: callers must choose the visibility explicitly
    (`None` = full view, `[]` = nothing, a list = only those pairs). `margen_base`: see `_margen_base`; `tp_solo`: the
    rows and the strip carry the TP cost (`_costo_tp`); `tp_cupones`: that strip carries its coupons too
    (`_board_kpis`)."""
    base = can_see_margin or margen_base
    grouped = f.group_by == "group"
    with board.Board(db, f, scope_pairs=scope_pairs, compare_coupons=True) as b:
        kpis = b.kpis()
        facets = b.facets()
        if grouped:
            # The money and the units are the products' (the groups add up to
            # them); what is counted -- and paged -- is the GROUPS.
            kpis.rows, kpis.with_sales = b.group_counts()
            rows = b.group_page(limit, offset)
        else:
            rows = b.page(limit, offset)
        fuera_extras = (
            None
            if f.canal == "ml"
            else (
                b.fuera_unknown_venta(),
                *b.fuera_facets(),
                b.fuera_empresa_documentos(),
                b.fuera_vendedor_documentos(),
                b.fuera_kpis(),
                b.por_canal() if f.canal == "todo" else None,
            )
        )
    costos_si = _costos_si(db, rows, can_see_margin, group_view=grouped)
    tp_on = _shows_tp_cost(f, can_see_margin, tp_solo)
    tp_unit_costs = _tp_unit_costs(db, rows, group_view=grouped) if tp_on else None
    prev_from, prev_to = board.previous_period(f)
    response = BoardResponse(
        period=BoardPeriod(date_from=f.date_from, date_to=f.date_to, prev_from=prev_from, prev_to=prev_to),
        group_by=f.group_by,
        dimension=f.dimension if grouped else None,
        levels=list(groups.levels_of(f.dimension)) if grouped else None,
        total=kpis.rows,
        with_sales_count=kpis.with_sales,
        limit=limit,
        offset=offset,
        can_see_margin=base,
        refreshed_at=board.refreshed_at(db),
        kpis=_board_kpis(kpis, can_see_margin, base, tp_solo=tp_solo, tp_cupones=tp_cupones),
        facets=_facets(facets, can_see_margin),
        rows=[
            _row_out(
                row,
                can_see_margin,
                group_view=grouped,
                costos_si=costos_si,
                margen_base=margen_base,
                tp_solo=tp_solo,
                tp_on=tp_on,
                tp_unit_costs=tp_unit_costs,
            )
            for row in rows
        ],
    )
    if fuera_extras is None:
        return response
    unknown, empresas, vendedores, empresa_documentos, vendedor_documentos, kpis_fuera, split = fuera_extras
    body = response.model_dump()
    body["kpis"]["venta_desconocida_lineas"] = unknown
    body["kpis"]["fuera"] = _kpi_fuera(kpis_fuera, can_see_margin)
    if kpis.gross_net is not None:
        body["kpis"]["sin_iva"] = build_sin_iva_kpis(kpis, kpis_fuera.sin_producto_monto_net).model_dump()
    if split is not None:
        sums, series = split
        body["kpis"]["por_canal"] = {name: _kpi_canal(sums[name], can_see_margin) for name in ("ml", "fuera")}
        body["kpis"]["gross"]["series_por_canal"] = {
            name: [round_money(v) for v in values] for name, values in series.items()
        }
    body["facets"].update(
        empresas=empresas,
        vendedores=vendedores,
        empresa_documentos=empresa_documentos,
        vendedor_documentos=vendedor_documentos,
    )
    for item, row in zip(body["rows"], rows):
        _fuera_row(item, row, can_see_margin, group_view=grouped)
    return BoardFueraResponse.model_validate(body)


def _board_kpis(
    k: board.Kpis, can_see_margin: bool, base: bool, tp_solo: bool = False, tp_cupones: bool = False
) -> BoardKpisWithAds:
    """The KPI strip; with the base margin only (`_margen_base`), Total Gauss and markup and nothing else of the
    profit view; for `tplink.solo`, its TP cost too (`_costo_tp`), and its coupons only with their permission
    (`tp_cupones`; its own profit figures need no other, `_viewer`): figures over Total TP of its own (`kpi_cupones_tp_of`), as `cupones` is on the Gauss basis with the
    sell out and never reaches it (`TP_SOLO_DENY_KEYS`)."""
    out = build_board_kpis(k, can_see_margin)
    if base and not can_see_margin:
        figures = build_kpis(k, True)
        out = out.model_copy(update={"total_gauss": figures.total_gauss, "markup": figures.markup})
    if tp_solo:
        out = out.model_copy(update={"costo_tp": _costo_tp(k)})
        if tp_cupones:
            out = out.model_copy(update={"cupones_tp": kpi_cupones_tp_of(k)})
        elif out.total_tp is not None:
            out = out.model_copy(update={"total_tp": out.total_tp.model_copy(update={"con_cupones": None})})
    return out


def _fuera_row(item: dict, row: board.Row, can_see_margin: bool, *, group_view: bool) -> None:
    """canal=fuera|todo: where the row's sales come from (C3) and its period cost (C5 `rows[].costo`): the markup's cost
    of its lines (the chosen `costo` for the fuera ones, the ML cost for the ML ones); null without the profit view
    (S6) and for a row without product."""
    item["canal"] = row.canal
    if row.gross_net is not None:
        # canal=fuera only: the Venta without VAT next to `gross` (metricas-fuera-iva).
        item["gross_sin_iva"] = round_money(row.gross_net)
    sin_producto = not group_view and row.product_item_id < 0
    item["costo"] = round_money(row.costo) if can_see_margin and not sin_producto else None


def _kpi_fuera(k: board.FueraKpis, can_see_margin: bool) -> dict:
    """`kpis.fuera`: the other cost basis' figures only with the profit view (S6)."""
    markup = board.markup_of(k.otro_margin, k.otro_costo_total)
    return KpiFuera(
        comprobantes=k.comprobantes,
        por_tipo=[FueraTipo(tipo=t, letra=letra, cantidad=n) for t, letra, n in k.por_tipo],
        recargo_cheque=round_money(k.recargo_cheque),
        sin_producto=FueraSinProducto(lineas=k.sin_producto_lineas, monto=round_money(k.sin_producto_monto)),
        otro_costo=FueraOtroCosto(
            costo=k.otro_costo,
            margin=round_money(k.otro_margin) if can_see_margin else None,
            markup_pct=round_pp(markup) if can_see_margin else None,
        ),
        ultimo_pdf=(
            None
            if k.ultimo_pdf is None
            else FueraUltimoPdf(created_at=k.ultimo_pdf[0], empresa=k.ultimo_pdf[1], vendedor=k.ultimo_pdf[2])
        ),
    ).model_dump()


def _kpi_canal(s: board.CanalSums, can_see_margin: bool) -> dict:
    """One channel of `kpis.por_canal`: margin = its Total Gauss, markup its own ratio; null without the profit view."""
    return KpiCanal(
        units=s.units,
        gross=round_money(s.gross),
        margin=round_money(s.tg) if can_see_margin else None,
        markup_pct=round_pp(board.markup_of(s.mtg, s.costo)) if can_see_margin else None,
    ).model_dump()


def fuera_body(response: BaseModel) -> dict:
    """A canal=fuera|todo answer as JSON: only the fields it was given, so the todo-only ones stay out of fuera."""
    return response.model_dump(mode="json", exclude_unset=True)


# ── Endpoints ────────────────────────────────────────────────────

# The reads the page asks again on every filter change: an abandoned one stops in the database.
_ABANDONABLE = [Depends(stop_when_client_leaves)]


# The most rows one board request answers: a page (25 to 200), or a part of "Todos", which has no cap -- the page asks
# parts of this size until the total (filas-sin-limite S3). Measured on 26k publications: ~3 s and ~3 MB a part, the
# same fixed cost as a page of 50 (KPIs, chips and sort run over the whole set), against ~9 s and ~38 MB in one go.
BOARD_PART = 2000


@router.get("/board", response_model=BoardResponse, dependencies=_ABANDONABLE)
def get_board(
    f: board.BoardFilter = Depends(board_filter_tp),
    limit: int = Query(default=50, ge=1, le=BOARD_PART),
    offset: int = Query(default=0, ge=0),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> Union[BoardResponse, JSONResponse]:
    """The board: rows of the requested grouping (sorted and paged in SQL),
    the KPI strip over the WHOLE filtered set (never the page), and every
    chip count scoped by the other filters. Every number -- money, units, all
    windows, the 24h included -- from the orders themselves
    (`ml_daily_metrics.sales.sale_lines`), the same rules as Ventas ML."""
    if f.sort in board.GROUP_SORTS and f.group_by != "group":
        # Only a node counts its operations (the brand ranking's "Ventas"); a product row has no such column.
        raise HTTPException(status_code=422, detail=f"sort={f.sort} sólo aplica a la vista agrupada")
    tp_solo = _tp_solo_of(tp_solo, db, current_user)
    can_see_margin, scope_pairs = _viewer(db, current_user, tp_solo, f.canal)
    f = _margin_gate(f, can_see_margin)
    response = build_board_response(
        db,
        f,
        limit=limit,
        offset=offset,
        can_see_margin=can_see_margin,
        scope_pairs=scope_pairs,
        margen_base=_margen_base(db, current_user, tp_solo, f.canal, can_see_margin),
        tp_solo=tp_solo,
        tp_cupones=tp_solo and PermisosService(db).tiene_permiso(current_user, PERMISO_ML_ADS_CUPONES),
    )
    if tp_solo:
        return _tp_solo_response(response)
    if isinstance(response, BoardFueraResponse):
        # Its extra fields are not `BoardResponse`'s: answered as they are (the ML board keeps its response model).
        return _visible(fuera_body(response), _ocultas(db, current_user, f.canal))
    return response


# "Ranking de marcas" (metricas-auditoria S8, owner: "intentemos ver si entran las primeras 5"): the brands one ranking
# answers. The page always shows them all.
RANKING_MARCAS = 5
# The sorts the ranking offers: Ventas (operations), Monto (with or without VAT), units, ganancia and markup (with or
# without sell out).
RANKING_SORTS = (
    "operations",
    "gross",
    "gross_sin_iva",
    "units",
    "total_gauss",
    "total_gauss_sell",
    "markup",
    "markup_sell",
)


def _ranking_sin_tp_solo(
    current_user: Usuario = Depends(require_ver), db: Session = Depends(get_db), tp_solo: TpSolo = None
) -> None:
    """A `tplink.solo` user only groups by tienda: no brand ranking (422), checked before the board filter."""
    if _tp_solo_of(tp_solo, db, current_user):
        raise HTTPException(status_code=422, detail=f"Tu acceso sólo agrupa por {TP_SOLO_DIMENSION}")


def _ranking_rows(db: Session, user: Usuario, f: board.BoardFilter) -> JSONResponse:
    """The ranking's rows as `get_board` answers them, and nothing else (never a `tplink.solo` user's: 422 before).
    Without the coupon figures (`cupones`): the ranking shows and sorts by none, and the board asked at the same time
    already works out their aportes (owner 30/12, Métricas slow)."""
    can_see_margin, scope_pairs = _viewer(db, user, False, f.canal)
    f = replace(_margin_gate(f, can_see_margin), cupones=False)
    with board.Board(db, f, scope_pairs=scope_pairs) as b:
        rows = b.group_page(RANKING_MARCAS, 0)
    costos_si = _costos_si(db, rows, can_see_margin, group_view=True)
    margen_base = _margen_base(db, user, False, f.canal, can_see_margin)
    items = []
    for row in rows:
        out = _row_out(row, can_see_margin, group_view=True, costos_si=costos_si, margen_base=margen_base)
        item = out.model_dump(mode="json")
        if f.canal != "ml":
            _fuera_row(item, row, can_see_margin, group_view=True)
        items.append(item)
    if f.canal == "ml":
        return JSONResponse({"rows": items})
    return _visible({"rows": items}, _ocultas(db, user, f.canal))


@router.get("/board/ranking-marcas", response_model=BoardResponse, dependencies=_ABANDONABLE)
def get_ranking_marcas(
    _sin_tp_solo: None = Depends(_ranking_sin_tp_solo),
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
    only_rows: bool = Query(
        default=False, description="Solo `rows`, las mismas filas: sin KPIs ni conteos de filtros, que cuestan más"
    ),
) -> Union[BoardResponse, JSONResponse]:
    """The period's top brands by `sort` (gross, units, total_gauss, markup, or their c/ SO and sin IVA keys): the
    board grouped by brand, first page of five, over EXACTLY the board's filters and the viewer's scope (S10). The
    same permissions and answers as `/board` (a margin sort without the profit view is 403). The filter is checked
    for the product view, so the brand view's own rules are checked here: a `tplink.solo` user only groups by tienda
    (422), and only the ranking's sorts are taken (422). Whatever the sort, each brand carries every figure, its
    operations included: the page shows them all and `sort` is only the order (owner 28/12). `only_rows` answers
    `{"rows": [...]}`, the same rows without `cupones`, the KPIs and the chip counts: the page already has them from `/board`,
    asked at the same time, and they were most of the ranking's time (owner 29/12)."""
    if f.sort not in RANKING_SORTS:
        raise HTTPException(status_code=422, detail=f"El ranking no se ordena por {f.sort}")
    f = replace(f, group_by="group", dimension="marca", count_operations=True)
    if only_rows:
        return _ranking_rows(db, current_user, f)
    return get_board(
        f,
        limit=RANKING_MARCAS,
        offset=0,
        current_user=current_user,
        db=db,
        tp_solo=tp_solo,
    )


# buscar-en-tabla: the most matches one find answers (their positions; `total` still counts every match).
FIND_MAX_MATCHES = 500


class FindMatch(BaseModel):
    index: int
    key: str


class FindResponse(BaseModel):
    total: int
    matches: List[FindMatch]


@router.get("/board/find", response_model=FindResponse, dependencies=_ABANDONABLE)
def find_in_board(
    f: board.BoardFilter = Depends(board_filter_tp),
    find: str = Query(min_length=1, max_length=200),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> FindResponse:
    """Where the rows matching `find` sit in the WHOLE board (buscar-en-tabla S1/S2): their 0-based index in the
    board's own order (same filters, search, sort and scope as `/board`), so the page jumps to them instead of
    filtering. A row matches when any of its publications matches `find` with the board's search grammar (name,
    EAN/code, MLA, brand...). At most `FIND_MAX_MATCHES` positions; `total` counts them all. Not in the grouped view
    (its rows are groups, not products)."""
    if f.group_by == "group":
        raise HTTPException(status_code=422, detail="La búsqueda en la tabla no está disponible en la vista agrupada")
    tp_solo = _tp_solo_of(tp_solo, db, current_user)
    can_see_margin, scope_pairs = _viewer(db, current_user, tp_solo, f.canal)
    f = _margin_gate(f, can_see_margin)
    # The rows with a publication matching `find`: the board's PAIR filters with `find` as its search. The row filters
    # (alerts, stock, ageing, "solo con ventas") are left out here: `q` narrows the pairs BEFORE a row is summed, so
    # they would judge only the matching publications; the intersection with the real board's ordered keys applies
    # them to the whole row, and keeps the board's own search.
    search = _board_search(find)
    if search is None:  # blank text is no search: it would match every row
        raise HTTPException(status_code=422, detail="Escribí qué buscar")
    matching_f = replace(
        f,
        q=search,
        alerts=(),
        stock=(),
        stock_exclude=(),
        ageing=(),
        ageing_exclude=(),
        solo_con_ventas=False,
    )
    with board.Board(db, matching_f, scope_pairs=scope_pairs) as b:
        matching = set(b.ordered_keys(None))
    if not matching:
        return FindResponse(total=0, matches=[])
    with board.Board(db, f, scope_pairs=scope_pairs) as b:
        ordered = b.ordered_keys(None)
    positions = [FindMatch(index=i, key=key) for i, key in enumerate(ordered) if key in matching]
    return FindResponse(total=len(positions), matches=positions[:FIND_MAX_MATCHES])


@router.get(
    "/board/products/{product_item_id}/publications",
    response_model=PublicationsResponse,
    dependencies=_ABANDONABLE,
)
def get_product_publications(
    product_item_id: int,
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> Union[PublicationsResponse, JSONResponse]:
    """A product row's publications (the expandable sub-rows), under the same
    filters as the board. `is_best` marks the one that earned the most in the
    period (Total Gauss, or gross without the margin permission). They are listed
    by listing kind first (Clásica, then 3, 6, 9 and 12 cuotas), then by the board's sort.

    The ROW filters (alerts, stock, ageing, "solo con ventas") already decided that the
    product is on the board: its sub-rows are every publication passing the
    PAIR filters (store, status, type, brand, search), so they add up to the
    product row. Publications are ML's: none por fuera, and only the ML ones in "todo" (vpf-metricas-canal S10)."""
    tp_solo = _tp_solo_of(tp_solo, db, current_user)
    can_see_margin, scope_pairs = _viewer(db, current_user, tp_solo, f.canal)
    f = _margin_gate(f, can_see_margin)
    if f.canal == "fuera":
        return PublicationsResponse(rows=[])
    by_pub = replace(
        f,
        group_by="publication",
        alerts=(),
        stock=(),
        stock_exclude=(),
        ageing=(),
        ageing_exclude=(),
        solo_con_ventas=False,
    )
    with board.Board(db, by_pub, product_item_id=product_item_id, scope_pairs=scope_pairs, kind_first=True) as b:
        rows = b.page(limit=None, apply_alerts=False)
    costos_si = _costos_si(db, rows, can_see_margin)
    margen_base = _margen_base(db, current_user, tp_solo, f.canal, can_see_margin)
    tp_on = _shows_tp_cost(f, can_see_margin, tp_solo)
    tp_unit_costs = _tp_unit_costs(db, rows) if tp_on else None
    out = [
        _row_out(
            row,
            can_see_margin,
            costos_si=costos_si,
            margen_base=margen_base,
            tp_solo=tp_solo,
            tp_on=tp_on,
            tp_unit_costs=tp_unit_costs,
        )
        for row in rows
    ]

    def earned(r: board.Row) -> tuple:
        if tp_solo:  # never Total Gauss
            return (r.total_tp or 0, r.units)
        return (r.tg, r.units) if can_see_margin else (r.gross, r.units)

    best = max(rows, key=earned, default=None)
    for row, item in zip(rows, out):
        item.is_best = best is not None and row is best and best.units > 0
    response = PublicationsResponse(rows=out)
    if tp_solo:
        return _tp_solo_response(response)
    if f.canal == "todo":
        # Like the board's "todo" rows: a missing fuera figure permission blanks the ML rows' figures too (S3).
        return _visible(response.model_dump(mode="json"), _ocultas(db, current_user, f.canal))
    return response


# A path is at most as long as the longest tree; each key is a brand, a store
# clave, an id... -- a few hundred characters at the very most.
MAX_PATH_KEY_LENGTH = 300


@router.get("/board/envios", response_model=ShippingTypesResponse, dependencies=_ABANDONABLE)
def get_board_shipping_types(
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> ShippingTypesResponse:
    """The period's sales by shipping type ("Por tipo de envío", Métricas ML audit B8), under the board's
    filters: operations, units and gross of the sold lines of the rows the board keeps, each line under its
    order's logistic mode. Only sales figures, so no profit permission is needed. Shipping is ML's: empty por fuera,
    the ML lines only in "todo" (vpf-metricas-canal S10)."""
    tp_solo = _tp_solo_of(tp_solo, db, current_user)
    can_see_margin, scope_pairs = _viewer(db, current_user, tp_solo, f.canal)
    f = _margin_gate(f, can_see_margin)
    if f.canal == "fuera":
        return ShippingTypesResponse(rows=[])
    with board.Board(db, f, scope_pairs=scope_pairs) as b:
        rows = b.by_shipping()
    return ShippingTypesResponse(
        rows=[ShippingTypeRow(modo=r.modo, operations=r.operations, units=r.units, gross=float(r.gross)) for r in rows]
    )


def _vendedor_row(r: board.VendedorResumen, can_see_margin: bool) -> VendedorResumenRow:
    markup = board.markup_of(r.total_gauss, r.costo)
    return VendedorResumenRow(
        vendedor=r.vendedor,
        operaciones=r.operaciones,
        unidades=float(r.unidades),
        clientes=r.clientes,
        consumidor_final_operaciones=r.consumidor_final_operaciones,
        ventas_sin_iva=round_money(r.ventas_sin_iva),
        ventas_con_iva=round_money(r.ventas_con_iva),
        costo=round_money(r.costo) if can_see_margin else None,
        total_gauss=round_money(r.total_gauss) if can_see_margin else None,
        markup_pct=round_pp(markup) if can_see_margin and markup is not None else None,
    )


@router.get("/board/vendedores", response_model=VendedoresResumenResponse, dependencies=_ABANDONABLE)
def get_board_vendedores(
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> Union[VendedoresResumenResponse, JSONResponse]:
    """ "Resumen por vendedor" of Ventas por fuera (vpf-vendedores-multi L1/L2): one row per salesperson of the fuera
    lines the board keeps under the same filters and permissions (operaciones, unidades, clientes, Venta sin and con
    IVA; cost, Total Gauss and markup on the board's `costo` basis, Costo D SI by default, with the por fuera profit view
    only), and their total -- the board's totals for the same filters --, where a document and a customer count once.
    Por fuera only: 422 with canal=ml."""
    if f.canal == "ml":
        raise HTTPException(status_code=422, detail="El resumen por vendedor es de las ventas por fuera (canal=fuera)")
    tp_solo = _tp_solo_of(tp_solo, db, current_user)
    _, scope_pairs = _viewer(db, current_user, tp_solo, f.canal)
    can_see_margin = _can_see_margin(db, current_user, "fuera")
    f = _margin_gate(f, _can_see_margin(db, current_user, f.canal))
    with board.Board(db, f, scope_pairs=scope_pairs) as b:
        rows, total = b.fuera_por_vendedor()
    response = VendedoresResumenResponse(
        rows=[_vendedor_row(r, can_see_margin) for r in rows], total=_vendedor_row(total, can_see_margin)
    )
    return _visible(response.model_dump(mode="json"), _ocultas(db, current_user, "fuera"))


def _ficha_clientes(db: Session, codigos: List[Optional[str]]) -> Dict[int, Any]:
    """Our GBP mirror's data of the customers whose code is a GBP `cust_id`: CUIT, IVA condition (tb_fiscal_class),
    razón social, city, province (tb_state), phone, email, price list."""
    ids = sorted({int(c) for c in codigos if c and c.strip().isdigit()})
    if not ids:
        return {}
    C, FC, ST = TBCustomer.__table__, TBFiscalClass.__table__, TBState.__table__
    rows = db.execute(
        select(
            C.c.cust_id,
            C.c.cust_taxnumber,
            FC.c.fc_desc,
            C.c.cust_name1,
            C.c.cust_city,
            ST.c.state_desc,
            C.c.cust_phone1,
            C.c.cust_cellphone,
            C.c.cust_email,
            C.c.prli_id,
        )
        .select_from(
            C.outerjoin(FC, FC.c.fc_id == C.c.fc_id).outerjoin(
                ST, and_(ST.c.state_id == C.c.state_id, ST.c.country_id == C.c.country_id)
            )
        )
        .where(C.c.comp_id == cliente_contacto.COMP_ID, C.c.cust_id.in_(ids))
    )
    return {r.cust_id: r for r in rows}


_texto = cliente_contacto.texto


def _cliente_row(
    r: board.ClienteResumen,
    ficha: Optional[Any],
    datos: Optional[cliente_contacto.DatosCliente],
    today: date,
    can_see_margin: bool,
) -> ClienteRow:
    frecuencia = None
    if r.primera_compra and r.ultima_compra and r.compras_historicas >= 2:
        frecuencia = round((r.ultima_compra - r.primera_compra).days / (r.compras_historicas - 1), 1)
    dias = (today - r.ultima_compra).days if r.ultima_compra else None
    variacion = (r.ventas_sin_iva - r.prev_ventas) / r.prev_ventas * 100 if r.prev_ventas > 0 else None
    contacto = datos_out(datos) if datos is not None else None
    row = ClienteRow(
        cliente=r.cliente,
        nombre=r.nombre,
        codigo=r.codigo,
        vendedores=r.vendedores,
        unidades=float(r.unidades),
        compras=r.compras,
        devoluciones_unidades=float(r.devoluciones_unidades),
        devoluciones_importe=round_money(r.devoluciones_importe),
        devoluciones_importe_con_iva=round_money(r.devoluciones_importe_con_iva),
        ventas_sin_iva=round_money(r.ventas_sin_iva),
        ventas_con_iva=round_money(r.ventas_con_iva),
        ticket_promedio=round_money(r.ventas_sin_iva / r.compras) if r.compras else None,
        variacion_pct=round_pp(variacion) if variacion is not None else None,
        primera_compra=r.primera_compra,
        ultima_compra=r.ultima_compra,
        dias_sin_comprar=dias,
        frecuencia_dias=frecuencia,
        atrasado=frecuencia is not None and dias is not None and dias > frecuencia,
        condicion_venta=r.condiciones[0] if r.condiciones else None,
        condiciones_venta=r.condiciones,
        top_marcas=r.top_marcas,
        top_rubros=r.top_rubros,
        cuit=_texto(ficha.cust_taxnumber) if ficha else None,
        condicion_iva=_texto(ficha.fc_desc) if ficha else None,
        razon_social=_texto(ficha.cust_name1) if ficha else None,
        localidad=_texto(ficha.cust_city) if ficha else None,
        provincia=_texto(ficha.state_desc) if ficha else None,
        lista_precios=f"Lista {ficha.prli_id}" if ficha and ficha.prli_id is not None else None,
        telefono=contacto.telefonos[0].valor if contacto and contacto.telefonos else None,
        email=contacto.emails[0].valor if contacto and contacto.emails else None,
        telefonos=contacto.telefonos if contacto else [],
        emails=contacto.emails if contacto else [],
        vendedor_cliente=contacto.vendedor if contacto else None,
    )
    if can_see_margin:
        markup = board.markup_of(r.total_gauss, r.costo)
        row.costo = round_money(r.costo)
        row.total_gauss = round_money(r.total_gauss)
        row.markup_pct = round_pp(markup) if markup is not None else None
    return row


@router.get(
    "/board/clientes",
    response_model=ClientesResponse,
    response_model_exclude_unset=True,
    dependencies=_ABANDONABLE,
)
def get_board_clientes(
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
    mios: bool = Query(
        False, description="Solo los clientes cuyo vendedor efectivo es el vendedor GBP vinculado al usuario"
    ),
) -> Union[ClientesResponse, JSONResponse]:
    """The "Clientes" view of Ventas por fuera (vpf-vendedores-multi PR2, Daniela D1; L5, L6, L9), read-only: one row
    per customer of the fuera lines the board keeps under the same filters and permissions -- units net of returns,
    Venta sin and con IVA, purchases, returns, average ticket, change vs the previous period, top brands and
    categories, GBP's "Cond. venta" of its last purchase --, its history over every loaded document (first and last
    purchase, days between purchases, days since the last one, late for its rhythm), and its data from our GBP mirror
    (CUIT, IVA condition, razón social, city, province, price list) with the effective phones, emails and customer
    vendedor (PR3: GBP's first, then ours kept in Pricing, each with its source). Cost, Total Gauss and markup on the
    board's `costo` basis are sent ONLY with the por fuera profit view (`ventas_fuera.ver_ganancia`): without it the
    keys are absent. Consumidor final is no customer: its documents are counted apart. It reads the por fuera lines
    only (canal=fuera, or todo); 422 with canal=ml. `mios`: only the user's customers ("mis clientes": their effective
    vendedor is the GBP vendedor linked to the user in Admin > Usuarios)."""
    if f.canal == "ml":
        raise HTTPException(status_code=422, detail="La vista de clientes es de las ventas por fuera (canal=fuera)")
    can_see_margin = _can_see_margin(db, current_user, "fuera")
    f = _margin_gate(f, _can_see_margin(db, current_user, f.canal))
    # Por fuera lines only: scoped by seller (`_alcance_vendedor`, in `f`) and figure permissions, NEVER by the
    # user's PM brands (owner L-new2 09/12, metricas-vendedor-scope: "los vendedores no debería necesitar el permiso
    # de marca para ver métricas por fuera"). `tplink.solo` never gets here (`_fuera_gate`).
    with board.Board(db, f, scope_pairs=None) as b:
        rows, desde, cf = b.fuera_por_cliente()
    fichas = _ficha_clientes(db, [r.codigo for r in rows])
    datos = cliente_contacto.datos_clientes(db, fichas, current_user)
    today = board.today_business()

    def cust_id(codigo: Optional[str]) -> Optional[int]:
        return int(codigo) if codigo and codigo.strip().isdigit() else None

    if mios:
        # "Mis clientes" (usuario-vendedor S3): the customer's effective vendedor (GBP's person, else the one assigned
        # in Pricing) is the user's linked GBP vendedor. A user with none linked has none.
        propio = current_user.sm_id
        rows = [
            r
            for r in rows
            if propio is not None
            and (d := datos.get(cust_id(r.codigo))) is not None
            and d.vendedor is not None
            and d.vendedor.sm_id == propio
        ]
    response = ClientesResponse(
        rows=[
            _cliente_row(r, fichas.get(cust_id(r.codigo)), datos.get(cust_id(r.codigo)), today, can_see_margin)
            for r in rows
        ],
        datos_desde=desde,
        consumidor_final_operaciones=cf,
    )
    # `response_model_exclude_unset`: the keys left out without the profit view stay out.
    return _visible(response.model_dump(mode="json", exclude_unset=True), _ocultas(db, current_user, "fuera"))


@router.get("/board/clientes/compras", response_model=ComprasClienteResponse)
def get_board_cliente_compras(
    cliente: str = Query(
        ..., min_length=3, max_length=200, description="The customer's key from /board/clientes (`cliente`: c:<code>)"
    ),
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> ComprasClienteResponse:
    """A customer's purchases of the "Clientes" view (Daniela D1: what it bought, how much and when), read-only: its
    documents of the period among the fuera lines the board keeps under the same filters and permissions, newest
    first, each with its products (article, brand, units, Venta without and with VAT). A credit note is a return, its
    figures negative. No cost or margin. It reads the por fuera lines only (canal=fuera, or todo); 422 with canal=ml."""
    if f.canal == "ml":
        raise HTTPException(status_code=422, detail="La vista de clientes es de las ventas por fuera (canal=fuera)")
    f = _margin_gate(f, _can_see_margin(db, current_user, f.canal))
    # As /board/clientes: seller scope (in `f`), never the user's PM brands (owner L-new2 09/12).
    with board.Board(db, f, scope_pairs=None) as b:
        compras = b.fuera_compras_cliente(cliente)

    def total(compra: board.CompraCliente, name: str) -> float:
        return round_money(sum((getattr(line, name) for line in compra.lineas), Decimal("0")))

    return ComprasClienteResponse(
        compras=[
            CompraRow(
                operacion_id=c.operacion_id,
                fecha=c.fecha,
                documento=c.documento,
                devolucion=c.devolucion,
                vendedor=c.vendedor,
                unidades=float(sum((line.unidades for line in c.lineas), Decimal("0"))),
                importe_sin_iva=total(c, "importe_sin_iva"),
                importe_con_iva=total(c, "importe_con_iva"),
                lineas=[
                    CompraLineaRow(
                        articulo=line.articulo,
                        marca=line.marca,
                        unidades=float(line.unidades),
                        importe_sin_iva=round_money(line.importe_sin_iva),
                        importe_con_iva=round_money(line.importe_con_iva),
                    )
                    for line in c.lineas
                ],
            )
            for c in compras
        ]
    )


def _hoy_contacto() -> date:
    return board.today_business()


# Contact is the whole history: a seller's visibility of a customer is checked over every date since this one.
HISTORIA_CONTACTO_DESDE = date(2000, 1, 1)


def _cliente_en_alcance(db: Session, f: board.BoardFilter, cliente: str) -> bool:
    """Whether a seller who sees only their own sales sees `cliente`: it has a fuera purchase among their own documents
    (`f.alcance_vendedores`, metricas-vendedor-scope S2) on any date -- the same lines /board/clientes/compras reads,
    over the whole history instead of the period. The brand scope is ML's (owner 09/12: "los vendedores no debería
    necesitar el permiso de marca para ver métricas por fuera"), so it is not asked: the board would not apply it to
    fuera lines anyway."""
    historia = replace(f, date_from=HISTORIA_CONTACTO_DESDE, date_to=_hoy_contacto())
    with board.Board(db, historia, scope_pairs=None) as b:
        return bool(b.fuera_compras_cliente(cliente))


@router.get("/board/clientes/llamadas", response_model=LlamadasClienteResponse)
def get_board_cliente_llamadas(
    cliente: str = Query(
        ..., min_length=3, max_length=200, description="The customer's key from /board/clientes (`cliente`: c:<code>)"
    ),
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> LlamadasClienteResponse:
    """A customer's Anura calls and last contact for the customer detail of the "Clientes" view (anura-etapa1 S3, S6;
    Daniela D4b), behind the same gates as that view (`board_filter_tp`: canal validated, `_fuera_gate` 403s
    `tplink.solo` and a user without the fuera permission): its calls, newest first (date, incoming or outgoing,
    answered, time talked, who talked, recorded), one row per real call, and the last contact by call or WhatsApp with the days since.
    Calls are linked by the customer's phones (GBP's and ours). A customer without a GBP code has none. No number or
    name is returned. Por fuera only, like /board/clientes/compras: 422 without canal or with canal=ml, so the ML
    permission alone never reads a customer's calls. The period filters do not apply: contact is the whole history.
    A seller who sees only their own sales (metricas-vendedor-scope S2) sees the calls only of a customer of their own
    documents (any date); otherwise the answer is empty, as its purchases would be. The brand scope (ML's) never
    applies: the Clientes view is por fuera's."""
    cust_id = _cliente_visible(db, f, cliente)
    if cust_id is None:
        return LlamadasClienteResponse(llamadas=[])
    datos = contacto_cliente.contacto(db, cust_id, hoy=_hoy_contacto())
    return LlamadasClienteResponse(
        llamadas=[
            LlamadaClienteRow(
                anura_id=c.anura_id,
                fecha=c.fecha,
                entrante=c.entrante,
                atendida=c.atendida,
                duracion_seg=c.duracion_seg,
                quien=c.quien,
                grabada=c.grabada,
                suelta=c.suelta,
            )
            for c in datos.llamadas
        ],
        ultimo_contacto=datos.ultimo_contacto,
        ultimo_contacto_canal=datos.ultimo_contacto_canal,
        dias_sin_contacto=datos.dias_sin_contacto,
    )


def _cliente_visible(db: Session, f: board.BoardFilter, cliente: str) -> Optional[int]:
    """The GBP cust_id of `cliente` when the caller may see its calls, else None: 422 on canal=ml (the Clientes view
    is por fuera only), None for a customer without a GBP code or, for a seller who sees only their own sales
    (`f.alcance_vendedores`, S2), one that never bought from them (as /board/clientes/compras). No brand scope: it is
    ML's."""
    if f.canal == "ml":
        raise HTTPException(status_code=422, detail="La vista de clientes es de las ventas por fuera (canal=fuera)")
    codigo = cliente[2:] if cliente.startswith("c:") else ""
    if not codigo.strip().isdigit():
        return None
    if f.alcance_vendedores is not None and not _cliente_en_alcance(db, f, cliente):
        return None
    return int(codigo)


PERMISO_ESCUCHAR_LLAMADAS = reproduccion.PERMISO_ESCUCHAR


@router.get(
    "/board/clientes/llamadas/{anura_id}/grabacion",
    response_class=StreamingResponse,
    responses={200: {"content": {"audio/mpeg": {}}, "description": "The recording's audio, streamed"}},
)
def get_board_cliente_llamada_grabacion(
    anura_id: int = FastapiPath(..., ge=1, description="The call's Anura id (`anura_id` of /board/clientes/llamadas)"),
    cliente: str = Query(..., min_length=3, max_length=200, description="The customer's key (`cliente`: c:<code>)"),
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    _escuchar: Usuario = Depends(require_permiso(PERMISO_ESCUCHAR_LLAMADAS)),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> StreamingResponse:
    """Play a recorded call from the customer detail of the Clientes view (anura stage 2, S7-S9). Same gates and
    seller scope as /board/clientes/llamadas, plus `clientes.escuchar_llamadas` (ADMIN only by seed). The call must be a
    recorded one of that customer (linked by its phones), else 404. Pricing asks Anura for the recording's
    short-lived URL and streams the audio through (GET only, nothing stored, `Cache-Control: no-store`); the URL never
    reaches the answer or a log. Every play is audited (who, when, call, customer) before the audio starts. 404 when
    Anura has no recording, 502 when Anura fails, 503 when Anura is not configured."""
    cust_id = _cliente_visible(db, f, cliente)
    if cust_id is None or not contacto_cliente.llamada_grabada(db, cust_id, anura_id):
        raise HTTPException(status_code=404, detail="Grabación no encontrada")
    return reproduccion.reproducir(
        db,
        anura_id,
        usuario_id=current_user.id,
        entidad=reproduccion.entidad(anura_id, [cust_id]),
        valores={"cliente": cliente},
    )


def _parse_path(raw: str, dimension: str) -> Tuple[str, ...]:
    """The node's path: a JSON list of 1..N keys (N = the group levels of the
    dimension's tree). It travels as ONE query param because a key may hold any
    character."""
    max_keys = len(groups.levels_of(dimension)) - 1
    try:
        keys = json.loads(raw)
    except ValueError as e:
        raise HTTPException(status_code=422, detail="path inválido: tiene que ser una lista JSON de claves") from e
    valid = (
        isinstance(keys, list)
        and 1 <= len(keys) <= max_keys
        and all(isinstance(key, str) and 0 < len(key) <= MAX_PATH_KEY_LENGTH for key in keys)
    )
    if not valid:
        raise HTTPException(
            status_code=422, detail=f"path inválido: de 1 a {max_keys} claves de texto para la dimensión {dimension!r}"
        )
    return tuple(keys)


@router.get("/board/group-nodes", response_model=GroupNodesResponse, dependencies=_ABANDONABLE)
def get_group_nodes(
    path: str = Query(..., min_length=2, description="JSON list: the keys of the node's ancestors and its own"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
) -> Union[GroupNodesResponse, JSONResponse]:
    """What a node of the "Agrupado" tree opens into: the nodes of the level
    below it, or -- below the last level -- its PRODUCTS. Under the same filters
    as the board and the same `dimension`; every row of the page carries only
    the sales of its own path (under "tienda", the sales of that store's
    publications), so the page adds up to the node. Paged (a brand can hold
    thousands of products), in the board's sort order."""
    tp_solo = _tp_solo_of(tp_solo, db, current_user)
    can_see_margin, scope_pairs = _viewer(db, current_user, tp_solo, f.canal)
    f = _margin_gate(f, can_see_margin)
    if tp_solo and f.dimension != TP_SOLO_DIMENSION:
        raise HTTPException(status_code=422, detail=f"Tu acceso sólo agrupa por {TP_SOLO_DIMENSION}")
    if f.sort == "listing_kind":
        # The grouped view whatever `group_by` says: the same refusal as the board's (see `board_filter`).
        raise HTTPException(status_code=422, detail="sort=listing_kind no aplica a la vista agrupada")
    scope = _parse_path(path, f.dimension)
    levels = groups.levels_of(f.dimension)
    leaf = len(scope) == len(levels) - 1
    if leaf and f.sort in board.GROUP_SORTS:
        # Below the last level the rows are products: they count no operations (never a silent other order).
        raise HTTPException(status_code=422, detail=f"sort={f.sort} sólo aplica a los nodos de la vista agrupada")
    with board.Board(
        db,
        replace(f, group_by="product" if leaf else "group"),
        scope=scope,
        scope_pairs=scope_pairs,
    ) as b:
        if leaf:
            total = b.product_count()
            rows = b.page(limit, offset)
        else:
            total = b.group_counts()[0]
            rows = b.group_page(limit, offset)
    costos_si = _costos_si(db, rows, can_see_margin, group_view=not leaf)
    tp_on = _shows_tp_cost(f, can_see_margin, tp_solo)
    tp_unit_costs = _tp_unit_costs(db, rows, group_view=not leaf) if tp_on else None
    margen_base = _margen_base(db, current_user, tp_solo, f.canal, can_see_margin)
    response = GroupNodesResponse(
        level=levels[len(scope)],
        rows=[
            _row_out(
                row,
                can_see_margin,
                group_view=not leaf,
                leaf=leaf,
                costos_si=costos_si,
                margen_base=margen_base,
                tp_solo=tp_solo,
                tp_on=tp_on,
                tp_unit_costs=tp_unit_costs,
            )
            for row in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
    if f.canal != "ml":
        # The rows say where their sales come from (C3 `rows[].canal`); the ML answer keeps its bytes.
        body = response.model_dump(mode="json")
        for item, row in zip(body["rows"], rows):
            _fuera_row(item, row, can_see_margin, group_view=not leaf)
        return _visible(body, _ocultas(db, current_user, f.canal))
    return _tp_solo_response(response) if tp_solo else response


def _csv_money(value: Optional[float]) -> str:
    return "" if value is None else f"{value:.2f}".replace(".", ",")


class CsvLayout(NamedTuple):
    """How a board layout writes its lines: the columns that differ (named
    before the metric columns every layout shares) and how a row fills them."""

    header: List[str]
    head_of: Callable[[board.Row], list]


def _csv_layout(f: board.BoardFilter) -> CsvLayout:
    """The product/publication view names a row by its product, SKU, brand and
    MLA; the "Agrupado" view writes ONE row per product under each path of the
    tree, led by the display names of the path's levels."""
    if f.group_by != "group":
        return CsvLayout(
            ["Producto", "SKU", "Marca", "MLA"],
            lambda row: [csv_text(row.title), csv_text(row.sku), csv_text(row.marca), csv_text(row.mla)],
        )
    levels = groups.levels_of(f.dimension)[:-1]
    # The brand is a column of its own only when no level of the path is it.
    with_marca = "marca" not in levels
    header = [LEVEL_HEADERS[kind] for kind in levels] + ["Producto", "SKU"] + (["Marca"] if with_marca else [])
    return CsvLayout(
        header + ["Publicaciones"],
        lambda row: [
            *(csv_text(name) for name in row.path),
            csv_text(row.title),
            csv_text(row.sku),
            *([csv_text(row.marca)] if with_marca else []),
            row.publications_count,
        ],
    )


def _csv_line(
    row: board.Row,
    can_see_margin: bool,
    layout: CsvLayout,
    with_ads: bool = False,
    tp: bool = False,
    sell: bool = False,
    cupones: bool = False,
    gross_of: Callable[[board.Row], object] = lambda row: row.gross,
    costo_tp: bool = False,
    tp_cost: Optional[TpCostFigures] = None,
) -> list:
    """One CSV line: the layout's own columns, then the ones every layout
    shares, in the same order (units and windows, money, margin when allowed,
    last sale, ageing, stock). `with_ads` (the "Publicidad" position is not
    off, margin allowed): the row's ads cost right after Total Gauss, which
    already has it subtracted -- the board's column order and figures. `tp`
    ("Costos TP"): Total TP and the incomplete count after them (Total TP is
    net of the same ads). `sell`: the sell out figures after the
    markups (`SELL_CSV_HEADER`). `cupones`: the coupon figures after them (`COUPON_CSV_HEADER`, never por fuera).
    `gross_of`: which Facturado the file writes (`_csv_facturado`). `costo_tp` (`tplink.solo`): the row's TP cost
    before Total TP, as on screen (`_costo_tp`, empty when unknown). `tp_cost`: the TP costs for everyone else
    (`TP_COST_CSV_HEADER`)."""
    line = layout.head_of(row) + [
        row.units,
        row.units_24h,
        row.windows["3d"],
        row.windows["7d"],
        row.windows["15d"],
        row.windows["30d"],
        _csv_money(round_money(gross_of(row))),
    ]
    if can_see_margin:
        line += [
            _csv_money(round_money(row.tg)),
            *([_csv_money(round_money(row.ads_cost))] if with_ads else []),
            *([_csv_money(_costo_tp(row))] if tp and costo_tp else []),
            *([_csv_money(round_money(row.total_tp)), row.tp_incompletos] if tp else []),
            *(_tp_cost_csv(tp_cost, row.product_item_id > 0) if tp_cost else []),
            _csv_money(round_pp(row.markup)),
            _csv_money(round_pp(row.markup_prev)),
            _csv_money(round_pp(row.markup_delta)),
        ]
        if sell:
            # The screen's figures: a sell out that does not apply to the row is an empty cell, not 0.
            figures = sell_in_out_of(row)
            line += [
                _csv_money(figures.sell_out),
                # Its pending count goes with it: empty where no sell out applies, as on screen.
                "" if figures.sell_out is None else row.sell_out_pendientes,
                _csv_money(figures.total_gauss),
                _csv_money(figures.markup_pct),
            ]
        if cupones:
            con_cupones = cupones_of(row)
            line += [_csv_money(con_cupones.total_gauss), _csv_money(con_cupones.markup_pct)]
    line += [
        row.last_sale_at.isoformat() if row.last_sale_at else "",
        row.ageing_days if row.ageing_days is not None else "",
        row.stock if row.stock is not None else "",
    ]
    return line


def _tp_cost_csv(figures: TpCostFigures, has_product: bool) -> list:
    """`TP_COST_CSV_HEADER` of a row; the origin says why the unit cost is empty (none, or
    not read; nothing on "sin producto"), or that GBP's list stands in."""
    unit = figures.unit
    if unit is not None:
        origin = "Lista GBP" if unit.gbp_list else "Lista TP"
    elif has_product:
        origin = "Sin costo TP" if figures.unit_read else "No leído"
    else:
        origin = ""
    return [
        _csv_money(unit.costo if unit else None),
        unit.moneda if unit else "",
        origin,
        _csv_money(figures.period),
        figures.units,
    ]


REMANENTE_CSV_LABEL = "Sell out de montos totales sin producto (Sin asignar y Asignado sin ventas)"


def _csv_remanente_line(header: List[str], remanente: Optional[board.Remanente]) -> Optional[list]:
    """The CSV's closing line with what the monto total campaigns ending in the period add to the sell out with no
    row to carry it (`board.Board.remanente`, T26b2): its label in the first column, the ARS in "Sell out" and the
    campaigns still without a rate in "Sell out pendientes"; every other cell empty. None (no line, the file as
    before) when nothing is added."""
    if remanente is None or not remanente.suma:
        return None
    line: list = [""] * len(header)
    line[0] = REMANENTE_CSV_LABEL
    line[header.index("Sell out")] = _csv_money(round_money(remanente.monto_ars))
    line[header.index("Sell out pendientes")] = remanente.pendientes
    return line


def _csv_facturado(canal: str, con_iva: bool) -> Tuple[str, Callable[[board.Row], object]]:
    """The Facturado column the file writes: Por fuera follows the screen's "Con IVA" switch (sin IVA by default,
    metricas-fuera-iva) and its header says which; ML and Todo (no Venta without VAT) keep their "Facturado"."""
    if canal != "fuera":
        return "Facturado", lambda row: row.gross
    if con_iva:
        return "Facturado con IVA", lambda row: row.gross
    return "Facturado sin IVA", lambda row: row.gross_net


# The board's label of the ads column (`metricasMlColumns.js`), so the file reads like the screen.
ADS_CSV_HEADER = "Publicidad (inversión)"

# The CSV header of each level of the "Agrupado" tree.
LEVEL_HEADERS = {
    "marca": "Marca",
    "categoria": "Categoría",
    "subcategoria": "Subcategoría",
    groups.SUBCATEGORIA_IN_CATEGORIA: "Subcategoría · Categoría",
    "tienda": "Tienda",
    "pm": "PM",
}
# A level added to the board without its header would KeyError the export.
if set(LEVEL_HEADERS) != set(groups.LEVEL_KINDS):
    raise RuntimeError("LEVEL_HEADERS must cover groups.LEVEL_KINDS")


@router.get("/board/export")
def export_board(
    f: board.BoardFilter = Depends(board_filter_tp),
    current_user: Usuario = Depends(require_ver),
    db: Session = Depends(get_db),
    tp_solo: TpSolo = None,
    con_iva: bool = Query(
        default=False,
        description="canal=fuera: Facturado con IVA (the screen's 'Con IVA' switch); sin IVA by default. Ignored "
        "by ml and todo.",
    ),
) -> StreamingResponse:
    """CSV of every filtered row, same columns as the board (no sparklines),
    STREAMED page by page. Margin columns only with the profit view (`ml_metricas.ver_ganancia`; never with the old
    dashboard's base-margin pair, whose Excel export was a separate operations endpoint).
    Por fuera's Facturado follows `con_iva` like the screen (`_csv_facturado`).

    The first short transaction fixes the ORDERED list of EVERY row key (no
    row cap: only the keys are held, a few bytes each) and reads page 1,
    before the 200, so a bad state fails as a normal HTTP error. Each later page of
    `EXPORT_PAGE_SIZE` keys runs on its OWN short session
    (`get_background_db`) and fetches its rows BY KEY, so a change between
    pages can never repeat or drop a row. The request session is closed
    before the first byte: the response outlives the handler, and a session
    held for the whole download pins a pooled connection while the client
    reads (QueuePool incident, PR #811) -- same discipline as the Ventas ML
    export. Each page builds its own pair table in its own transaction
    (PgBouncer, see `board`). A page failing mid-stream ends the file with an
    explicit error line."""
    tp_solo = _tp_solo_of(tp_solo, db, current_user)
    can_see_margin, scope_pairs = _viewer(db, current_user, tp_solo, f.canal)
    f = _margin_gate(f, can_see_margin)
    # Fuera: the columns of a figure the user cannot see never reach the file either (S4: never weaker than the
    # screen). Read here, on the request session, before it is closed.
    sin_columnas = vis.columnas_csv(_faltan_fuera(db, current_user, f.canal))
    # The CSV follows the board's "Publicidad" position: off keeps the pre-ads file byte for byte.
    with_ads = can_see_margin and f.restar_publicidad
    # `scope_pairs` is resolved ONCE, above, on the request session: every page
    # runs on its own background session and gets the plain list.

    # The FIRST short transaction fixes the ordered keys of every row (and
    # reads page 1): the pages after it fetch rows BY KEY, so a sale or a
    # metrics recompute between pages can never repeat or drop a row. A key whose
    # row stopped matching the filters meanwhile is skipped; every other row
    # is written once, with its values as of its own page.
    grouped = f.group_by == "group"
    layout = _csv_layout(f)
    # The layout is chosen ONCE: how the keys and the rows of a page are read.
    # The "Agrupado" export is one row per product under each path of the tree.
    keys_of = board.Board.leaf_keys if grouped else board.Board.ordered_keys
    rows_of = board.Board.leaves_for_keys if grouped else board.Board.rows_for_keys
    tp_on = _shows_tp_cost(f, can_see_margin, tp_solo)

    def with_tp_costs(page_db: Session, rows: List[board.Row]) -> List[Tuple[board.Row, Optional[TpCostFigures]]]:
        unit_costs = _tp_unit_costs(page_db, rows) if tp_on else None
        return [(row, _tp_cost(row, unit_costs) if tp_on else None) for row in rows]

    with get_background_db() as first_db:
        with board.Board(first_db, f, through_leaves=grouped, scope_pairs=scope_pairs) as b:
            keys = keys_of(b, None)  # every row: `None` is no LIMIT
            first = with_tp_costs(first_db, rows_of(b, keys[:EXPORT_PAGE_SIZE]))
            # The monto total campaigns' amount no row carries (T26b2): one closing line, never inside a row.
            remanente = b.remanente() if can_see_margin else None

    def fetch_page(page_keys: Sequence) -> List[Tuple[board.Row, Optional[TpCostFigures]]]:
        with get_background_db() as page_db:
            with board.Board(page_db, f, through_leaves=grouped, scope_pairs=scope_pairs) as b:
                return with_tp_costs(page_db, rows_of(b, page_keys))

    def lines_of(rows: List[Tuple[board.Row, Optional[TpCostFigures]]]) -> str:
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        for row, tp_cost in rows:
            line = _csv_line(
                row,
                can_see_margin,
                layout,
                with_ads,
                tp=f.costos_tp,
                sell=f.sell_in_out,
                cupones=f.cupones,
                gross_of=gross_of,
                costo_tp=tp_solo,
                tp_cost=tp_cost,
            )
            writer.writerow([line[i] for i in kept])
        return buffer.getvalue()

    # CLOSE the request session (the permission check left it holding a
    # pooled connection): nothing may stay tied to the response's lifetime.
    db.close()

    facturado, gross_of = _csv_facturado(f.canal, con_iva)
    header = layout.header + ["Unidades", "24h", "3d", "7d", "15d", "30d", facturado]
    if can_see_margin:
        header += [
            "Total Gauss",
            *([ADS_CSV_HEADER] if with_ads else []),
            # `tplink.solo`: its TP cost, named "Costo" in its file (TP_SOLO_CSV_RENAMES), like the screen's column.
            *(["Costo TP"] if f.costos_tp and tp_solo else []),
            *(["Total TP", "TP incompletas"] if f.costos_tp else []),
            *(TP_COST_CSV_HEADER if tp_on else ()),
            "Markup %",
            "Markup anterior %",
            "Variación pp",
            *(SELL_CSV_HEADER if f.sell_in_out else ()),
            *(COUPON_CSV_HEADER if f.cupones else ()),
        ]
    header += ["Última venta", "Ageing (días)", "Stock"]
    # `tplink.solo`: the Gauss columns never reach the file (header and every line).
    kept = [
        i for i, name in enumerate(header) if not (tp_solo and name in TP_SOLO_DENY_CSV) and name not in sin_columnas
    ]
    full_header = header
    header = [header[i] for i in kept]
    if tp_solo:
        header = [TP_SOLO_CSV_RENAMES.get(name, name) for name in header]
    closing = _csv_remanente_line(full_header, remanente) if "Sell out" in header else None

    def stream():
        head = io.StringIO()
        csv.writer(head, delimiter=";").writerow(header)
        # BOM so Excel reads the accents as UTF-8.
        yield "\ufeff" + head.getvalue()
        rows, exported = first, 0
        for start in range(0, len(keys), EXPORT_PAGE_SIZE):
            if start:
                try:
                    rows = fetch_page(keys[start : start + EXPORT_PAGE_SIZE])
                except Exception:  # noqa: BLE001
                    # The 200 and the header are already on the wire: the
                    # status cannot change, so the FILE says it is incomplete.
                    logger.exception("metricas-ml export: page at %s failed", start)
                    yield (
                        f"# ERROR: exportación incompleta — {exported} de {len(keys)} filas exportadas. "
                        "Volvé a intentar.\n"
                    )
                    return
            yield lines_of(rows)
            exported += len(rows)
        if closing is not None:
            buffer = io.StringIO()
            csv.writer(buffer, delimiter=";").writerow([closing[i] for i in kept])
            yield buffer.getvalue()

    by = f"por-{f.dimension}-" if grouped else ""
    filename = f"metricas-ml-{by}{f.date_from.isoformat()}-{f.date_to.isoformat()}.csv"
    return StreamingResponse(
        stream(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
