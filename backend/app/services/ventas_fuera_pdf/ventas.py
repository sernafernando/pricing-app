"""Ventas por fuera from the GBP PDF reports as sales for offsets de ganancia and sell in / sell out (T4).

Owner (S18): "sell in / sell out van a aplicar sobre las operaciones que vayamos creando ahí, no se usa nada viejo".
So these engines read ventas por fuera ONLY from the PDF operations (`ventas_fuera_operacion_lineas` of
`ventas_fuera_operaciones`), never from the GBP sync (`ventas_fuera_ml_metricas`).

Only the operations that count in metrics are sales here (`vigencia.cuenta_en_metricas`: GBP from `VIVO_DESDE` on, PDF
before it; a PDF operation of later dates is a control, incident 11/12).

`VentasPdf` exposes each line with the columns the engines read from a synced sale table, so
`sell_in.costing.VENTAS_FACTURADAS` treats it like one under the channel `fuera` (`venta_ref` = the line id; the
consumptions the GBP sync produced under `fuera` were purged by `20261119_vpf_offsets_sell_pdf`):

- `it_transaction`: the line id. A re-upload replaces the lines of its scope with new ids; the `sell_dirty` row
  triggers queue the old and the new ones, so the allocation follows (`app.services.sell.queue`);
- `item_id`: the product of the line's code, set on load; a line "sin producto" (NULL) is never a sale here, nor a
  combo whose document brings its breakdown (`combo_desglosado`);
- `fecha_venta`: the document date at midnight UTC, like the synced tables;
- `signo` 1 and `cantidad` with GBP's sign: a credit note (Nc) line has a negative quantity, so it is a return;
- `cust_id`, the customer a return is matched with (`costing.resolver_objetivos`): the client code when the
  document has one (it comes from the summary report), else the company and the client name as the detailed report
  prints it. Names are cut at about 21 characters, so two clients may share one; codes are exact;
- `monto_total`: the line's price without VAT; `costo_total`: Costo D = 'Precio Costo' x (1 + Costo D % at the date, `app.services.costo_d`) (owner, L14).

`es_descuento(item_id)` is THE predicate the por fuera readers (Métricas board, operations list, `GET /operaciones`)
use for a Tienda Nube discount line, payment or coupon (`DESCUENTOS_SIN_COSTO`). Owner 09/12: "El ítem "Descuento pago
tienda nube" es un descuento, no tiene costo técnicamente, lo que hace es bajar el valor de la factura." and, for the
coupon, "el descuento es un descuento, no importa lo que diga". Such a line has no
cost whatever `precio_costo` it stores (a line loaded before #2483 kept the placeholder list cost, NEGATIVE on a -1
discount), its precio counts in Venta and Total Gauss (like the stored metrics, #2483 decision 2), and it is not a
product unit: a -1 discount never subtracts one.
"""

from __future__ import annotations


from typing import Any, Optional

from sqlalchemy import DateTime, Table, and_, case, exists, literal, not_, or_
from sqlalchemy.orm import aliased
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement, select
from sqlalchemy.sql.functions import FunctionElement

from app.models.combo_componente import ComboComponente
from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea
from app.services import costo_d
from app.services.ventas_fuera_gbp.vigencia import cuenta_en_metricas, cuenta_en_metricas_sql

CANAL = "fuera"

_linea = VentaFueraOperacionLinea.__table__
_operacion = VentaFueraOperacion.__table__


# The GBP discount items (prod `tb_item.item_desc`, Servicios cat 67): "Descuento pago tienda nube" 2954 code 3551, 3082
# code 3540 (10.5% VAT) and 4708 code 3551-10; "Descuento cupon tienda nube" 2956 and 4709 (owner 09/12: "el descuento
# es un descuento, no importa lo que diga"). An explicit list on purpose: the owner's rule names the discounts only.
# Shipping, 2953 "Envio tienda nube" and 460 "Gastos de Envio" (also cat 67), is not in this rule: its cost is what the
# carrier charges per shipment (`ENVIOS`, `envios.costear_envios`).
DESCUENTOS_SIN_COSTO: tuple[int, ...] = (2954, 2956, 3082, 4708, 4709)


# The GBP items of the Tienda Nube shipping charge (Servicios cat 67): 460 "Gastos de Envio" and 2953 "Envio tienda
# nube". Their `precio_costo` is what the carrier charges us for that shipment (owner 09/12: "el costo depende del medio,
# habría que definirlo en base a lo que nos cobran en el caso de cada envío"), so no reader applies the Costo D factor
# to it (`es_envio`); 0 is an UNKNOWN cost, as on any line (out of Total Gauss and markup).
ENVIOS: tuple[int, ...] = (460, 2953)


def es_envio(item_id: Any) -> Any:
    """SQL: a line of product `item_id` is a Tienda Nube shipping charge (`ENVIOS`); never NULL."""
    return and_(item_id.isnot(None), item_id.in_(ENVIOS))


def es_envio_a_mano(item_id: Any, articulo: Any) -> Any:
    """SQL: a shipping line typed by hand: no product, and named envío."""
    return and_(item_id.is_(None), or_(*(articulo.ilike(f"%{palabra}%") for palabra in ("envio", "envío", "ENVÍO"))))


def es_linea_de_envio(item_id: Any, articulo: Any) -> Any:
    """SQL: a line that charges a shipping, of the catalogue or typed by hand. Its cost is what we pay for it, never
    merchandise: no Costo D on it (owner 28/12, on 2,800 typed by hand that counted 2,982)."""
    return or_(es_envio(item_id), es_envio_a_mano(item_id, articulo))


def linea_de_envio(item_id: Optional[int], articulo: str) -> bool:
    """`es_linea_de_envio` of a line already read."""
    if item_id is not None:
        return item_id in ENVIOS
    return any(palabra in articulo.lower() for palabra in ("envio", "envío"))


def es_descuento(item_id: Any) -> Any:
    """SQL: a line of product `item_id` is a Tienda Nube discount, payment or coupon (`DESCUENTOS_SIN_COSTO`, module docstring);
    never NULL (a line without product is not one)."""
    return and_(item_id.isnot(None), item_id.in_(DESCUENTOS_SIN_COSTO))


class _MedianocheUtc(FunctionElement):
    """A DATE as a timestamp at midnight UTC: `timezone('UTC', d::timestamp)` on Postgres (a timestamptz whatever the
    session's time zone), `datetime(d)` elsewhere (SQLite tests; a CAST there would give the NUMERIC year)."""

    type = DateTime(timezone=True)
    inherit_cache = True
    name = "medianoche_utc"


@compiles(_MedianocheUtc)
def _medianoche_utc(element: _MedianocheUtc, compiler, **kw) -> str:
    return f"datetime({compiler.process(element.clauses, **kw)})"


@compiles(_MedianocheUtc, "postgresql")
def _medianoche_utc_pg(element: _MedianocheUtc, compiler, **kw) -> str:
    return f"timezone('UTC', CAST({compiler.process(element.clauses, **kw)} AS TIMESTAMP WITHOUT TIME ZONE))"


def medianoche_utc(fecha) -> ColumnElement:
    return _MedianocheUtc(fecha)


def combo_desglosado(linea: Table) -> ColumnElement:
    """A line whose product is a combo (a PC too) and whose document brings its breakdown: EVERY positive component
    of the combo is another line of the same document. Owner L19 ("claro si el combo trae el desglose no tomarlo, si
    no lo trae sí"): such a combo line costs 0 and its components carry the cost (`costo_erp.combos_desglosados`, the
    load) and it counts no units in sell out (`costo_erp.lineas_de_combo_desglosado`). It is not a sale either: GBP's
    detailed report prints the combo as a line at price 0 above its priced components, so counting it added a unit
    without price nor cost (owner, Corallo: "figuran como una unidad vendida de cada uno pero sin precio en las
    métricas"), for an Nc too ("pero si es nc no debería figurar en las métricas igualmente"). So the board, the
    operations list's figures, offsets, sell in and sell out never read it; the list still shows the line. A combo
    without its breakdown (or with part of it) is a sale as usual, and so is a PRICED combo line even beside its
    components: only the price-0 combo line is skipped, so no sale amount is ever dropped (#2512 verify). This is `combos_desglosados`'s rule as SQL (one
    level of the bill of materials, quantities not compared); `COMBO_DESGLOSADO_SQL` is the same over lines aliased
    `l`: keep the three in step."""
    otra = aliased(VentaFueraOperacionLinea)
    parte = aliased(ComboComponente)
    falta = (
        select(literal(1))
        .where(
            parte.combo_item_id == linea.c.item_id,
            parte.cantidad > 0,
            ~exists().where(
                otra.operacion_id == linea.c.operacion_id,
                otra.id != linea.c.id,
                otra.item_id == parte.componente_item_id,
            ),
        )
        .exists()
    )
    tiene = exists().where(ComboComponente.combo_item_id == linea.c.item_id, ComboComponente.cantidad > 0)
    return and_(linea.c.precio == 0, tiene, ~falta)


COMBO_DESGLOSADO_SQL = """(
    l.precio = 0
    AND EXISTS (SELECT 1 FROM combo_componentes cd WHERE cd.combo_item_id = l.item_id AND cd.cantidad > 0)
    AND NOT EXISTS (
        SELECT 1 FROM combo_componentes cd
        WHERE cd.combo_item_id = l.item_id AND cd.cantidad > 0
          AND NOT EXISTS (
              SELECT 1 FROM ventas_fuera_operacion_lineas l2
              WHERE l2.operacion_id = l.operacion_id AND l2.id <> l.id AND l2.item_id = cd.componente_item_id
          )
    )
)"""


def costo_d_linea(item_id: Any, precio_costo: Any, fecha: Any) -> Any:
    """SQL: a line's Costo D at the document's `fecha`, except a shipping line (`es_envio`), whose cost is the carrier's
    charge as is."""
    return case((es_envio(item_id), precio_costo), else_=precio_costo * costo_d.factor_sql(fecha))


# The same in raw SQL, for the offsets row source (`l`: the line, `o`: its operation).
_COSTO_D_LINEA_SQL = (
    f"CASE WHEN l.item_id IN ({', '.join(str(i) for i in ENVIOS)}) THEN l.precio_costo "
    f"ELSE l.precio_costo * {costo_d.factor_sql_texto('o.fecha')} END"
)


cliente_clave = case(
    (
        _operacion.c.cliente_codigo.isnot(None),
        literal("c:") + _operacion.c.empresa + literal("|") + _operacion.c.cliente_codigo,
    ),
    else_=literal("n:") + _operacion.c.empresa + literal("|") + _operacion.c.cliente,
)

_ventas = (
    select(
        _linea.c.id.label("it_transaction"),
        _linea.c.item_id.label("item_id"),
        medianoche_utc(_operacion.c.fecha).label("fecha_venta"),
        literal(1).label("signo"),
        _linea.c.cantidad.label("cantidad"),
        cliente_clave.label("cust_id"),
        _linea.c.precio.label("monto_total"),
        costo_d_linea(_linea.c.item_id, _linea.c.precio_costo, _operacion.c.fecha).label("costo_total"),
    )
    .select_from(_linea.join(_operacion, _operacion.c.id == _linea.c.operacion_id))
    .where(
        _linea.c.item_id.isnot(None),
        not_(combo_desglosado(_linea)),
        # GBP from VIVO_DESDE on, PDF before: a PDF control operation is never a sale twice (incident 11/12).
        cuenta_en_metricas(_operacion.c.origen, _operacion.c.fecha),
    )
    .subquery("ventas_pdf")
)


class VentasPdf:
    """The PDF lines as a sale source, with the column names of `ventas_fuera_ml_metricas` (module docstring)."""

    it_transaction = _ventas.c.it_transaction
    item_id = _ventas.c.item_id
    fecha_venta = _ventas.c.fecha_venta
    signo = _ventas.c.signo
    cantidad = _ventas.c.cantidad
    cust_id = _ventas.c.cust_id
    monto_total = _ventas.c.monto_total
    costo_total = _ventas.c.costo_total


# Offsets de ganancia (T4, S15) read the same lines as a `ventas_fuera_ml_metricas`-shaped row source, in raw SQL like
# the rest of their queries: Costo D as `costo_total`, the USD rate of the sale date (`tipo_cambio`, the latest on or
# before it; NULL falls back to the current rate), brand and category from the product. An Nc line keeps its negative
# quantity and cost, so per-unit and percentage amounts subtract by themselves; `monto_offset_pdf` also reverses a fixed
# amount (owner, L18: "Restan").
TIPO_VENTA_OFFSET = "fuera_pdf"
VENTAS_FUERA_OFFSETS_SQL = f"""(
    SELECT
        l.id,
        o.fecha AS fecha_venta,
        l.item_id,
        p.marca,
        p.categoria,
        l.cantidad,
        o.tipo AS tipo_documento,
        {_COSTO_D_LINEA_SQL} AS costo_total,
        (
            SELECT tc.venta FROM tipo_cambio tc
            WHERE tc.moneda = 'USD' AND tc.fecha <= o.fecha
            ORDER BY tc.fecha DESC LIMIT 1
        ) AS cotizacion_dolar
    FROM ventas_fuera_operacion_lineas l
    JOIN ventas_fuera_operaciones o ON o.id = l.operacion_id
    JOIN productos_erp p ON p.item_id = l.item_id
    WHERE NOT {COMBO_DESGLOSADO_SQL}
      AND {cuenta_en_metricas_sql("o")}
)"""


def monto_offset_pdf(tipo_offset: str, tipo_documento: str, montos: tuple) -> tuple:
    """The (ARS, USD) amounts of an offset on a PDF line: a fixed amount is reversed by a line of a credit note (Nc),
    whatever its quantity (a price-only Nc line has none); the other types already carry the line's sign."""
    if tipo_offset == "monto_fijo" and tipo_documento == "Nc":
        return -montos[0], -montos[1]
    return montos
