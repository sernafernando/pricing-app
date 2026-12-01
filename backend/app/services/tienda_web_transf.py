"""The live Web Transf. markup of the Tienda screen, as SQL, for its sort, its "markup web" filter and its stat card.

Owner audit (handoffs/tienda-sell-out-auditoria.md, Web Transf.): the stored `markup_web_real` does not follow a USD
rate, varios or costo SI change, so the Tienda listing shows the markup live (per row in Python, the same net and
costo SI as its "c/ SO" line). Sorting, filtering or counting by the stored column would then disagree with the
number on screen, so those read this expression instead: the same formula over the same inputs.

- net: `pricing_calculator.limpio_web_transferencia` (the stored price, the product's VAT or 21 when it has none,
  the Tienda Nube commission on the price with VAT and varios on the price without VAT);
- cost: costo SI in pesos from `costo_si_columna.costos_ars_conjunto`, the reader's set-based SQL that gives the
  number `lote.actuales` gives the Python path;
- `round((net - cost) / cost * 100, 2)`, NULL without a price or a positive cost (interfaz §7), as the listing.

The stored price and markup are never written.
"""

from __future__ import annotations

from typing import Optional, Tuple

from sqlalchemy import Numeric, and_, case, cast, func
from sqlalchemy.orm import Query
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Subquery

from app.models.producto import ProductoERP, ProductoPricing
from app.services.costo_si import columna as costo_si_columna


def unir_costos_si(query: Query, tipo_cambio_usd: Optional[float]) -> Tuple[Query, Subquery]:
    """LEFT JOIN the page's costo SI in pesos at `tipo_cambio_usd` (one row per `item_id`, so no row multiplies)."""
    costos = costo_si_columna.costos_ars_conjunto(tipo_cambio_usd)
    return query.outerjoin(costos, costos.c.item_id == ProductoERP.item_id), costos


def markup_web_vivo_sql(costos: Subquery, comision_tn: float, varios_porcentaje: float) -> ColumnElement:
    """The live Web Transf. markup in percent, rounded to 2 places like the listing; NULL when unknown."""
    iva = case(
        (func.coalesce(ProductoERP.iva, 0) == 0, 21.0),
        else_=ProductoERP.iva,
    )
    iva_decimal = case((iva > 1, iva / 100.0), else_=iva)
    precio = ProductoPricing.precio_web_transferencia
    precio_sin_iva = precio / (1 + iva_decimal)
    limpio = precio_sin_iva - precio * (comision_tn / 100.0) - precio_sin_iva * (varios_porcentaje / 100.0)
    costo = costos.c.costo_si_ars
    return case(
        (
            and_(precio.isnot(None), precio != 0, costo > 0),
            func.round(cast((limpio - costo) / costo * 100.0, Numeric), 2),
        )
    )
