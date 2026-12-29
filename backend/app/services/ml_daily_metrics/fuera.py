"""Ventas por fuera on the Métricas ML board (vpf-metricas-canal, `canal=fuera|todo`): the sold lines of the GBP PDF
operations (#2291: `ventas_fuera_operaciones` + `ventas_fuera_operacion_lineas`, never `ventas_fuera_ml_metricas`), in
the very columns `sales.lines_source` gives the ML lines, so the board sums both the same way.

Rules (owner, vpf-metricas-canal S2-S12):

- PRODUCT of a line = the line's STORED `item_id` (vpf-operaciones: set at load by `ventas_fuera_pdf.resolucion` --
  code trimmed, tb_item, article prefix, remembered mapping -- or by a manual fix), described by its `productos_erp`
  row when it has one (an item only in tb_item is still a product, titled by its article text). A line with NULL
  `item_id` is "sin producto", as the operations list counts it: one row per code and one per article text of a line
  without code (S5). Such a row is
  keyed by a NEGATIVE product id, `-(the lowest line id of its code / article)` over every loaded line, so the board's
  (product, MLA) pairs and its integer product keys need no other change, and the key stays the same whatever the
  period or filters (the CSV export fetches rows by key across sessions). Its title is the article text.
- MLA of a line = `FUERA_MLA`: one pair per product, never an ML publication.
- DAY = the document's `fecha`; `group_date` = that day's business midnight, so the board's ranges and its business
  day read it like an ML accreditation. `group_key` = the document: the operations KPI counts fuera documents (S12).
- COST = Costo D (`precio_costo` x the Costo D factor at the document's date, default) or `precio_costo` (`costo=costo`); `precio_costo_pp` is
  never read. Total Gauss = precio - cost, markup = Total Gauss / cost: monto / costo - 1, no commission nor shipping
  (S2). A line with cost 0 counts in Venta and units, never in Total Gauss nor markup (S8); a non-ARS line counts
  units only (S9). A Tienda Nube discount line, payment or coupon (`ventas.es_descuento`), has no cost, whatever it stores, its
  precio counts in Total Gauss (owner 09/12: "lo que hace es bajar el valor de la factura") and it counts no unit.
- VENTA (gross) carries VAT like the ML Venta: `gross_with_vat` (S11). The cheque surcharge (`recargo_financiero`)
  never enters it (parent S12).
- VENTA SIN IVA (`gross_net`, metricas-fuera-iva): the line's `precio` (the PDF's total without VAT), ARS lines only
  like `gross`; known even where the con IVA Venta is not. Owner: "métricas por fuera, debe verse por default los
  precios sin IVA y con un botón ponerlos con IVA". ML has no such figure, so only canal=fuera reads it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, List, Optional, Tuple

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Integer,
    Numeric,
    String,
    and_,
    case,
    cast,
    false,
    func,
    literal,
    null,
    or_,
    select,
    true,
    union_all,
)

from app.core.constants import BUSINESS_TIMEZONE
from app.models.commercial_transaction import CommercialTransaction
from app.models.producto import ProductoERP
from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea, VentaFueraPdfCarga
from app.services.ml_daily_metrics.sales import BUSINESS_TZ, NO_PRODUCT, Range, _in_ranges
from app.services.ventas_fuera_gbp.vendedores import con_vendedor
from app.services.ventas_fuera_gbp.vigencia import ORIGEN_PRICING, cuenta_en_metricas
from app.services.ventas_fuera_pdf.carga import CONDICION_CHEQUE, LARGO_VENDEDOR_IMPRESO, RECARGO_CHEQUE
from app.services import costo_d as costo_d_factores
from app.services.ventas_fuera_pdf import envios_vinculados
from app.services.ventas_fuera_pdf.ventas import ENVIOS, combo_desglosado, es_descuento, es_envio, es_linea_de_envio

CANALES = ("ml", "fuera", "todo")
COSTOS = ("costo_d", "costo")
# The MLA of every fuera pair: a fuera sale has no publication.
FUERA_MLA = "fuera"
# The Argentine VAT rates (%) a rate derived from a document may be (S13), and how far from one it may land
# (percentage points): the header Importe is rounded to the cent.
LEGAL_VAT_RATES = (Decimal("0"), Decimal("2.5"), Decimal("5"), Decimal("10.5"), Decimal("21"), Decimal("27"))
VAT_TOLERANCE_PP = Decimal("0.1")

OP = VentaFueraOperacion.__table__
LN = VentaFueraOperacionLinea.__table__


def _vendedores_guardados(nombres: Tuple[str, ...]) -> Tuple[str, ...]:
    """The stored names the vendedor filter matches: each name as given and as GBP prints it on documents, cut to
    `LARGO_VENDEDOR_IMPRESO` characters (operations store that cut name, while an upload's result and its "Ver
    métricas" link carry the report header's full name)."""
    cortados = (n[:LARGO_VENDEDOR_IMPRESO] for n in nombres if len(n) > LARGO_VENDEDOR_IMPRESO)
    return tuple(dict.fromkeys((*nombres, *cortados)))


@dataclass(frozen=True)
class FueraScope:
    """What narrows the fuera lines: the cost basis and the empresa / vendedor filters (stored text, S4; a vendedor
    also matches its 12-character printed cut, `_vendedores_guardados`)."""

    costo: str = "costo_d"
    empresas: Tuple[str, ...] = ()
    vendedores: Tuple[str, ...] = ()
    # metricas-vendedor-scope S2: the stored seller names the user may see (None: every seller; empty: none), on
    # every line, option and count, unlike `vendedores` (the user's own filter).
    alcance: Optional[Tuple[str, ...]] = None
    # `documents()` already read into a temporary table: every read of the request takes it (None: each builds its own).
    documentos: Any = field(default=None, compare=False)


def _en_alcance(query: Any, vendedor: Any, scope: FueraScope) -> Any:
    """`query` narrowed to the sellers the user may see (`FueraScope.alcance`, stored names: `vendedor` is the
    `vendedor_guardado` column)."""
    return query if scope.alcance is None else query.where(vendedor.in_(scope.alcance))


def _de_vendedores(d: Any, nombres: Tuple[str, ...]) -> Any:
    """The vendedor filter: the seller a line counts under or its stored name is one of `nombres` (or their printed
    12-character cut), so an old link with a PDF's cut name still finds its seller."""
    guardados = _vendedores_guardados(nombres)
    return or_(d.c.vendedor.in_(guardados), d.c.vendedor_guardado.in_(guardados))


def _money(value: Any) -> Any:
    return literal(value, Numeric(18, 6))


def gross_with_vat(
    precio: Any, iva: Any, importe: Any, condicion_venta: Any, known_vat: Any, unknown_precio: Any
) -> Any:
    """THE one place a fuera line's Venta gets its VAT (S11, owner: "hay que mostrar con IVA donde va con IVA y sin IVA
    donde va sin IVA"): `precio` (without VAT) x (1 + the line's VAT).

    - A line whose product is known takes its product's `productos_erp.iva` (a percentage: 21.0, 10.5).
    - A line without product (or whose product has no `iva`) takes what its document's header Importe leaves for it:
      Importe = every line x its own VAT, x (1 + `RECARGO_CHEQUE`) on "CHEQUE 30 D" documents. So the header without
      the cheque factor, minus the known lines with their VAT (`known_vat`), over the precio of the lines without a
      known rate (`unknown_precio`), is their VAT factor -- never an assumed 21%.
    - That derived rate counts only when it is a legal AR VAT rate (`LEGAL_VAT_RATES`, within `VAT_TOLERANCE_PP`,
      S13). When it is not (e.g. a cheque document loaded without its summary: no condicion de venta, so the x1.04
      stays in the header), or the document leaves no rate to derive (its lines without a known rate add up to 0),
      the line's Venta is NULL (unknown): it adds nothing to Venta, never a guessed amount, and the board counts it
      (`Board.fuera_unknown_venta`, S14).

    `known_vat` and `unknown_precio` are the document's sums (window over its lines)."""
    rate = cast(iva, Numeric) / literal(100, Numeric)
    cheque = func.upper(condicion_venta).like(f"{CONDICION_CHEQUE}%")
    header = case((cheque, importe / _money(Decimal(1) + RECARGO_CHEQUE)), else_=importe)
    derived = (header - known_vat) / func.nullif(unknown_precio, 0)
    derived_pct = (derived - literal(1, Numeric)) * literal(100, Numeric)
    legal = or_(*(func.abs(derived_pct - _money(vat)) <= _money(VAT_TOLERANCE_PP) for vat in LEGAL_VAT_RATES))
    return case(
        (iva.isnot(None), precio * (literal(1, Numeric) + rate)),
        (legal, precio * derived),
        else_=cast(null(), Numeric),
    )


def _documents() -> Any:
    """Every fuera line that counts in metrics (`vigencia.cuenta_en_metricas`: GBP from `VIVO_DESDE` on, PDF before;
    a PDF operation of later dates is a control only) with its document, its product and the document's VAT sums. The
    "sin producto" keys are taken over every loaded line (all history: they must not depend on the period, a filter or
    the origin). `vendedor` is the seller the line counts under (`vendedores.con_vendedor`: one per GBP salesman);
    `vendedor_guardado` the stored name, which the user's seller scope (`FueraScope.alcance`) reads.

    Plus one row per shipment tied to a document that charges none (`envio_vinculado`, `envios_vinculados.filas`): the
    shipping item with its real cost, no sale and no unit, as the operations list shows it. A shipping line
    without a cost takes that real cost itself (`envios_vinculados.en_lineas`)."""
    real = envios_vinculados.en_lineas()
    p = ProductoERP.__table__.alias("fuera_producto")
    by_document = {"partition_by": LN.c.operacion_id}
    known = p.c.iva.isnot(None)
    with_vat = LN.c.precio * (literal(1, Numeric) + cast(p.c.iva, Numeric) / literal(100, Numeric))
    no_code_article = case((LN.c.codigo.is_(None), LN.c.articulo))
    sin_producto = -func.min(LN.c.id).over(partition_by=(LN.c.codigo, no_code_article))
    descuento = es_descuento(LN.c.item_id)
    desde, vendedor = con_vendedor(
        LN.join(OP, OP.c.id == LN.c.operacion_id)
        .outerjoin(p, p.c.item_id == LN.c.item_id)
        .outerjoin(real, real.c.linea_id == LN.c.id),
        OP,
    )
    todas = (
        select(
            LN.c.id.label("linea_id"),
            LN.c.operacion_id,
            OP.c.tipo,
            OP.c.letra,
            OP.c.recargo_financiero,
            OP.c.fecha,
            OP.c.empresa,
            vendedor.label("vendedor"),
            OP.c.vendedor.label("vendedor_guardado"),
            OP.c.cliente,
            OP.c.cliente_codigo,
            LN.c.codigo,
            LN.c.articulo,
            LN.c.cantidad,
            LN.c.moneda,
            LN.c.precio,
            # A discount line has no cost, whatever it stores, and is no product unit (module docstring).
            case((descuento, literal(0, Numeric)), else_=func.coalesce(real.c.costo, LN.c.precio_costo)).label(
                "precio_costo"
            ),
            descuento.label("es_descuento"),
            es_linea_de_envio(LN.c.item_id, LN.c.articulo).label("es_envio"),
            # Sin producto = no stored product, as the operations list counts it: a line resolved by
            # `tb_item.item_code` (no productos_erp row) has one and is filed under it.
            func.coalesce(LN.c.item_id, sin_producto).label("product"),
            (LN.c.item_id.is_(None)).label("sin_producto"),
            (p.c.item_id.is_(None)).label("sin_erp"),
            gross_with_vat(
                LN.c.precio,
                p.c.iva,
                OP.c.importe,
                OP.c.condicion_venta,
                func.sum(case((known, with_vat), else_=0)).over(**by_document),
                func.sum(case((known, 0), else_=LN.c.precio)).over(**by_document),
            ).label("gross_vat"),
            cuenta_en_metricas(OP.c.origen, OP.c.fecha).label("cuenta"),
            # The row of a sale of Pricing whose shipping nothing charges (`sale_operations.is_own_row`).
            and_(OP.c.origen == ORIGEN_PRICING, es_envio(LN.c.item_id), LN.c.cantidad == 0, LN.c.precio == 0).label(
                "envio_vinculado"
            ),
        )
        .select_from(desde)
        # A combo whose document brings its breakdown is no sale (`combo_desglosado`, owner L19).
        .where(~combo_desglosado(LN))
        .subquery("fuera_todas")
    )
    lineas = select(*(c for c in todas.c if c.name != "cuenta")).where(todas.c.cuenta.is_(True))
    return union_all(lineas, _envios_vinculados()).subquery("fuera_docs")


def documents() -> Any:
    """Every counted fuera line as a SELECT, for the request's table (`FueraScope.documentos`): building them is most of
    each fuera read (window sums, sellers, combos, shipments), and a board request makes about ten."""
    return select(_documents())


def _read(scope: FueraScope) -> Any:
    return _documents() if scope.documentos is None else scope.documentos


def _envios_vinculados() -> Any:
    """The tied shipments with `_documents()`'s columns, in its order."""
    e = envios_vinculados.filas()
    p = ProductoERP.__table__.alias("fuera_envio_producto")
    item = literal(ENVIOS[0], Integer)
    desde, vendedor = con_vendedor(e.join(OP, OP.c.id == e.c.operacion_id).outerjoin(p, p.c.item_id == item), OP)
    cero = literal(0, Numeric)
    return (
        select(
            -e.c.envio_id,
            e.c.operacion_id,
            OP.c.tipo,
            OP.c.letra,
            OP.c.recargo_financiero,
            OP.c.fecha,
            OP.c.empresa,
            vendedor,
            OP.c.vendedor,
            OP.c.cliente,
            OP.c.cliente_codigo,
            cast(null(), String),
            literal(envios_vinculados.ARTICULO, String),
            cero,
            literal("ARS", String),
            cero,
            e.c.costo,
            false(),
            true(),
            item,
            false(),
            p.c.item_id.is_(None),
            cero,
            true(),
        )
        .select_from(desde)
        .where(cuenta_en_metricas(OP.c.origen, OP.c.fecha), e.c.linea_id.is_(None))
    )


def _group_date(fecha: Any, sqlite: bool) -> Any:
    """The business midnight of `fecha`, as the timestamp the board's ranges and `business_date` read."""
    if sqlite:
        # SQLite keeps UTC wall clocks as text; Buenos Aires has a fixed offset (no DST).
        offset = datetime.now(BUSINESS_TZ).utcoffset() or timedelta(0)
        return func.datetime(fecha, f"{-int(offset.total_seconds() // 3600):+d} hours")
    return func.timezone(BUSINESS_TIMEZONE, cast(fecha, DateTime))


def _cost(d: Any, costo: str) -> Any:
    """A line's cost on the basis `costo`: Costo D (`precio_costo` x the factor valid at the document's `fecha`,
    `app.services.costo_d`) or `precio_costo` (S1). A
    shipping line (`ventas.es_linea_de_envio`) costs what we pay for it as is, on both bases."""
    if costo != "costo_d":
        return d.c.precio_costo
    return case((d.c.es_envio, d.c.precio_costo), else_=d.c.precio_costo * costo_d_factores.factor_sql(d.c.fecha))


def _counted(d: Any) -> Any:
    """A line inside Total Gauss and the markup: ARS with a cost (S8, S9), or a discount line (its precio, no cost)."""
    return and_(d.c.moneda == "ARS", or_(d.c.precio_costo != 0, d.c.es_descuento))


def _units(d: Any) -> Any:
    """A line's units: its quantity, none on a discount line (a -1 discount is not a returned product)."""
    return case((d.c.es_descuento, literal(0, Numeric)), else_=d.c.cantidad)


def _narrowed(query: Any, d: Any, scope: FueraScope, product: Optional[int]) -> Any:
    query = _en_alcance(query, d.c.vendedor_guardado, scope)
    if scope.empresas:
        query = query.where(d.c.empresa.in_(scope.empresas))
    if scope.vendedores:
        query = query.where(_de_vendedores(d, scope.vendedores))
    if product is not None:
        query = query.where(d.c.product == product)
    return query


def fuera_lines(
    scope: FueraScope,
    *,
    sqlite: bool,
    ranges: Optional[List[Range]] = None,
    product: Optional[int] = None,
    keyed: bool = False,
    tp: bool = False,
    net: bool = False,
) -> Any:
    """The fuera sold lines of `ranges` as a SELECT with `sales.lines_source`'s columns, in its order: `keyed` adds
    `item_row_id` (the PDF line id: the `venta_ref` its sell out rows carry under canal 'fuera', diagnosis 4c),
    `order_id` (NULL: no ML order) and `group_key` (the document); `tp` adds
    the TP shares (NULL: never a TP-store sale); `net` adds `gross_net` LAST (the Venta without VAT: canal=fuera
    only, never in the UNION with the ML lines)."""
    d = _read(scope)
    group_date = _group_date(d.c.fecha, sqlite)
    ars = d.c.moneda == "ARS"
    cost = _cost(d, scope.costo)
    # In Total Gauss and the markup: ARS and with a cost (S8, S9), or a discount line.
    counted = _counted(d)
    margin = case((counted, d.c.precio - cost), else_=0)
    unknown = cast(null(), Numeric)
    query = select(
        *(
            [
                cast(d.c.linea_id, Integer).label("item_row_id"),
                cast(null(), BigInteger).label("order_id"),
                (literal("f:") + cast(d.c.operacion_id, String)).label("group_key"),
            ]
            if keyed
            else []
        ),
        d.c.product.label("product"),
        literal(FUERA_MLA).label("mla"),
        group_date.label("group_date"),
        d.c.fecha.label("day"),
        _units(d).label("qty"),
        case((ars, d.c.gross_vat), else_=0).label("gross"),
        margin.label("tg"),
        counted.label("tg_known"),
        margin.label("mtg"),
        case((counted, cost), else_=0).label("mcosto"),
        *([unknown.label("tg_tp"), unknown.label("mtg_tp"), unknown.label("mcosto_tp")] if tp else []),
        *([_gross_net(d)] if net else []),
    )
    if ranges is not None:
        query = query.where(_in_ranges(group_date, ranges))
    return _narrowed(query, d, scope, product)


def _gross_net(d: Any) -> Any:
    """A line's Venta without VAT: its `precio`, ARS lines only (like `gross`)."""
    return case((d.c.moneda == "ARS", d.c.precio), else_=0).label("gross_net")


def fuera_last_sales(scope: FueraScope, *, sqlite: bool, product: Optional[int] = None) -> Any:
    """`product`, `mla`, `last_at` of every fuera pair over ALL history (like `sales.last_sales`), plus what names a
    row without a productos_erp product: `fuera_title` (the article text) and `fuera_codigo` (its code, NULL on manual
    lines)."""
    d = _read(scope)
    query = select(
        d.c.product.label("product"),
        literal(FUERA_MLA).label("mla"),
        func.max(_group_date(d.c.fecha, sqlite)).label("last_at"),
        func.max(d.c.articulo).label("fuera_title"),
        func.max(case((d.c.sin_erp, d.c.codigo))).label("fuera_codigo"),
    )
    if product == NO_PRODUCT:
        # NO_PRODUCT is ML's "sin producto": no fuera line is filed under it.
        query = query.where(false())
    return _narrowed(query, d, scope, product).group_by(d.c.product)


def fuera_options(scope: FueraScope, *, sqlite: bool, ranges: List[Range]) -> Tuple[Any, Any]:
    """The empresa and vendedor option lists of the fuera lines of `ranges` (S15): each narrowed by the OTHER one's
    filter, never by its own, like the board's chips. Two one-column SELECTs of distinct values."""
    d = _read(scope)
    in_period = _in_ranges(_group_date(d.c.fecha, sqlite), ranges)

    def options(column: Any, other: Any, values: Tuple[str, ...]) -> Any:
        query = _en_alcance(select(column).where(in_period).distinct().order_by(column), d.c.vendedor_guardado, scope)
        return query.where(other) if values else query

    return (
        options(d.c.empresa, _de_vendedores(d, scope.vendedores), scope.vendedores),
        options(d.c.vendedor, d.c.empresa.in_(scope.empresas), scope.empresas),
    )


def otro_costo(costo: str) -> str:
    """The cost basis the board is NOT showing (vpf-metricas-canal-fe C3 `kpis.fuera.otro_costo`)."""
    return "costo" if costo == "costo_d" else "costo_d"


def fuera_kpi_lines(scope: FueraScope, *, sqlite: bool, ranges: List[Range]) -> Any:
    """The fuera sold lines of `ranges` with what the "Por fuera" KPI block reads (vpf-metricas-canal-fe C3): the
    document (`operacion_id`, `tipo`, `letra`, its cheque surcharge `recargo_financiero`), the pair (`product`, `mla`)
    to keep only the board's rows, `sin_producto`, the line's Venta with VAT (`gross`, as the board's) and without it
    (`gross_net`), and its Total
    Gauss and cost on the OTHER cost basis (`otro_costo`): `otro_margin` / `otro_mcosto`, by the board's rule (ARS
    lines with a cost only)."""
    d = _read(scope)
    ars = d.c.moneda == "ARS"
    cost = _cost(d, otro_costo(scope.costo))
    counted = _counted(d)
    query = select(
        d.c.operacion_id,
        d.c.tipo,
        d.c.letra,
        d.c.recargo_financiero,
        d.c.product.label("product"),
        literal(FUERA_MLA).label("mla"),
        d.c.sin_producto,
        case((ars, d.c.gross_vat), else_=0).label("gross"),
        _gross_net(d),
        case((counted, d.c.precio - cost), else_=0).label("otro_margin"),
        case((counted, cost), else_=0).label("otro_mcosto"),
    ).where(_in_ranges(_group_date(d.c.fecha, sqlite), ranges))
    return _narrowed(query, d, scope, None)


def fuera_empresa_documentos(scope: FueraScope, *, sqlite: bool, ranges: List[Range]) -> Any:
    """`empresa`, `documentos`: the period's fuera documents per company, narrowed by the vendedor filter, never by
    the empresa one (like the empresa options, S15)."""
    d = _read(scope)
    query = (
        select(d.c.empresa, func.count(func.distinct(d.c.operacion_id)).label("documentos"))
        .where(_in_ranges(_group_date(d.c.fecha, sqlite), ranges))
        .group_by(d.c.empresa)
        .order_by(d.c.empresa)
    )
    query = _en_alcance(query, d.c.vendedor_guardado, scope)
    return query.where(_de_vendedores(d, scope.vendedores)) if scope.vendedores else query


def fuera_vendedor_documentos(scope: FueraScope, *, sqlite: bool, ranges: List[Range]) -> Any:
    """`vendedor`, `documentos`: the period's fuera documents per salesperson, narrowed by the empresa filter, never by
    the vendedor one (like the vendedor options, S15)."""
    d = _read(scope)
    query = (
        select(d.c.vendedor, func.count(func.distinct(d.c.operacion_id)).label("documentos"))
        .where(_in_ranges(_group_date(d.c.fecha, sqlite), ranges))
        .group_by(d.c.vendedor)
        .order_by(d.c.vendedor)
    )
    query = _en_alcance(query, d.c.vendedor_guardado, scope)
    return query.where(d.c.empresa.in_(scope.empresas)) if scope.empresas else query


# GBP's sale condition ("Cond. venta") by its id, `st_id` on the document header (tb_commercial_transactions.st_id).
# No GBP script returns the names yet: this is THE one place that names them (study §12; 1:1 with the PDF's text on
# every loaded operation). An id not here reads "Cond. <id>" until it is named.
CONDICIONES_VENTA = {
    1: "01-Contado",
    19: "02-Contado C",
    22: "04-Mercado Pago",
    26: "06-Tienda Nube",
    27: "CHEQUE 30 D",
}


def condicion_venta_label(st_id: int) -> str:
    return CONDICIONES_VENTA.get(st_id, f"Cond. {st_id}")


def operacion_condicion(*, sqlite: bool) -> Any:
    """Each fuera operation's GBP sale condition id (`st_id`): its document in our GBP mirror, by point of sale,
    number and date (unique for every loaded operation, study §12). An operation with no mirrored document has none."""
    CT = CommercialTransaction.__table__
    ct_day = func.date(CT.c.ct_date) if sqlite else cast(CT.c.ct_date, Date)
    return (
        select(OP.c.id.label("operacion_id"), func.max(CT.c.st_id).label("st_id"))
        .select_from(
            OP.join(
                CT,
                and_(
                    CT.c.ct_pointofsale == OP.c.punto_venta,
                    func.ltrim(CT.c.ct_docnumber, "0") == cast(OP.c.numero, String),
                    ct_day == OP.c.fecha,
                ),
            )
        )
        # Only GBP documents from the first loaded fuera date on: `ct_date` is indexed, the join keys are expressions
        # (prod 2026-12-02: 0.53 s over 652,905 documents without it).
        .where(CT.c.st_id.isnot(None), CT.c.ct_date >= select(func.min(OP.c.fecha)).scalar_subquery())
        .group_by(OP.c.id)
        .subquery("fuera_operacion_condicion")
    )


# GBP's credit note: its units and amounts are negative (a return).
NOTA_CREDITO = "Nc"
# GBP's generic customer: a document to it is a sale, never a customer of the salesperson (vpf-vendedores-multi L2,
# orchestrator's call). Matched on the normalized name.
CONSUMIDOR_FINAL = "CONSUMIDOR FINAL"


def consumidor_final(d: Any) -> Any:
    """Whether a document of `_documents()` is to GBP's generic customer (`CONSUMIDOR_FINAL`)."""
    return func.upper(func.trim(d.c.cliente)).like(f"{CONSUMIDOR_FINAL}%")


def cliente_key(d: Any) -> Any:
    """THE one key that tells a fuera document's customer apart (vpf-vendedores-multi L2): GBP's customer code
    (`cliente_codigo`, from the sales report), else the normalized name (a document loaded without its report), NULL for
    `consumidor_final`. Prod (2026-12-02): every name has at most one code, while a code may carry a renamed customer,
    so the code wins. Switch this ONE function to GBP's cust id when the live loader brings it."""
    return case(
        (consumidor_final(d), cast(null(), String)),
        (d.c.cliente_codigo.isnot(None), literal("c:") + d.c.cliente_codigo),
        else_=literal("n:") + func.upper(func.trim(d.c.cliente)),
    )


def fuera_vendedor_lines(scope: FueraScope, *, sqlite: bool, ranges: List[Range]) -> Any:
    """The fuera sold lines of `ranges` with what "Resumen por vendedor" reads (vpf-vendedores-multi L1/L2): the pair
    (`product`, `mla`) to keep only the board's rows, the salesperson, the document and its customer (`cliente_key`,
    `consumidor_final`), the units, the Venta without VAT (`precio`) and with it (as the board's), and the cost and
    Total Gauss on the board's cost basis through the board's own helper (`_cost`: Costo D SI by default, owner L8), by
    the board's rule (ARS lines with a cost only), so the summary's total is the board's. The "Clientes" view (PR2,
    L4-L6, L9) reads the same lines plus the document's type (`Nc` = a return: negative units and amounts), the
    customer's printed name and GBP code, the document's business moment and the line's printed article (a customer's
    purchases, D1), and `envio_vinculado`, a row that is our shipping cost and nothing the customer bought."""
    d = _read(scope)
    group_date = _group_date(d.c.fecha, sqlite)
    ars = d.c.moneda == "ARS"
    cost = _cost(d, scope.costo)
    counted = _counted(d)
    query = select(
        d.c.product.label("product"),
        literal(FUERA_MLA).label("mla"),
        d.c.vendedor,
        d.c.operacion_id,
        cliente_key(d).label("cliente"),
        consumidor_final(d).label("consumidor_final"),
        _units(d).label("qty"),
        case((ars, d.c.precio), else_=0).label("venta_sin_iva"),
        case((ars, d.c.gross_vat), else_=0).label("gross"),
        case((counted, cost), else_=0).label("costo"),
        case((counted, d.c.precio - cost), else_=0).label("margin"),
        d.c.tipo,
        d.c.cliente.label("cliente_nombre"),
        d.c.cliente_codigo,
        group_date.label("momento"),
        d.c.articulo,
        d.c.envio_vinculado,
    ).where(_in_ranges(group_date, ranges))
    return _narrowed(query, d, scope, None)


def ultimo_pdf(scope: FueraScope) -> Any:
    """`created_at`, `empresa`, `vendedor` of the newest upload that brought a detailed report (of the filtered
    companies, and of the user's own sellers when scoped: an upload names the report header's full name, which
    starts with the stored one): how fresh the fuera figures are."""
    C = VentaFueraPdfCarga.__table__
    query = (
        select(C.c.created_at, C.c.empresa, C.c.vendedor)
        .where(C.c.archivo_detallado.isnot(None))
        .order_by(C.c.created_at.desc(), C.c.id.desc())
        .limit(1)
    )
    if scope.alcance is not None:
        propios = [
            func.lower(C.c.vendedor).startswith(nombre.strip().lower(), autoescape=True) for nombre in scope.alcance
        ]
        query = query.where(or_(*propios) if propios else false())
    return query.where(C.c.empresa.in_(scope.empresas)) if scope.empresas else query


__all__ = [
    "CANALES",
    "COSTOS",
    "FUERA_MLA",
    "CONSUMIDOR_FINAL",
    "NOTA_CREDITO",
    "CONDICIONES_VENTA",
    "condicion_venta_label",
    "operacion_condicion",
    "FueraScope",
    "documents",
    "cliente_key",
    "consumidor_final",
    "fuera_vendedor_lines",
    "fuera_empresa_documentos",
    "fuera_vendedor_documentos",
    "fuera_kpi_lines",
    "fuera_last_sales",
    "fuera_lines",
    "fuera_options",
    "gross_with_vat",
    "otro_costo",
    "ultimo_pdf",
]
