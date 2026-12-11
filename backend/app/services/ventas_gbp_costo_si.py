"""The cost of a GBP sale line (Ventas por fuera and Tienda Nube metrics, their live listings) from costo SI
(sell-in-costo-si T3 PR 9, S13; owner L6.2 "costo d va a aplicar sobre costo si").

One SQL piece for the four raw queries that used to carry their own list-cost LATERAL
(`scripts/agregar_metricas_fuera_ml.py`, `scripts/agregar_metricas_tienda_nube.py`, `api/endpoints/ventas_fuera_ml.py`,
`api/endpoints/ventas_tienda_nube.py`):

- `join(alias, item, fecha)`: `LEFT JOIN LATERAL` of `costo_si.lote.sql_en_fecha`, the cost in force on the sale date
  in the product's currency (owner L18) at that date's rate, list cost when there is no costo SI (interface Q1), a
  combo = its components x quantity (S11; a PC too, L22);
- `costo_unitario_ars(alias, item, comp, ct)`: that cost in pesos, NULL when unknown (no costo SI or list
  cost, or no USD rate: interface §7, never 0), NULL for a line without a product too (a note line, prod ct 659109
  "ORDEN DE COMPRA ...", or a product typed by hand, prod ct 653090: owner, never a cost of 0 for an unknown cost),
  and 0 for a combo whose breakdown the same sale brings (owner L19: "claro si el combo trae el
  desglose no tomarlo, si no lo trae sí"): every one of its components is another line of the same transaction that
  is costed too (`_desglosado`), a PC included (L22: "las pcs son la suma de sus componentes el costo");
  a combo's row (its own line plus its components) costs its components' sum through the shared rule
  (`ventas_fuera_gbp.lineas`), never through a group keyed on `it_isassociationgroup` (a Boolean, not a group id);
- `tipo_cambio_en(fecha)`: the reader's USD rate on that date, the one the crons store as `cotizacion_dolar`;
- `es_servicio(item)`, `ganancia_servicio(monto, comision)`, `sql_ganancia_servicio(m, con_comision)`: a GBP
  Servicios line (`lote.sql_es_servicio`: a Tienda Nube discount or shipping item) has no product cost, so it is stored
  with cost and markup NULL and ganancia = its monto (Tienda Nube: minus the commission): a discount reduces profit one
  for one (owner decision, handoffs/descuento-tn-costo-negativo.md);
- `avisar_costos_desconocidos(filas, origen)`: logs a row whose cost is unknown (stored NULL), a service line aside;
- `avisar_combos_parciales(db, filas, origen)`: logs a combo sold with only part of its breakdown (group id =
  `ct_transaction`), never silently costed twice.

Costo D (the dated factor, app.services.costo_d) stays on top in each query, as before: only the base changed.
"""

from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.costo_si import lote
from app.services.ventas_fuera_pdf.costo_erp import combos_desglosados

logger = logging.getLogger(__name__)

GBP_ITEM = "COALESCE({t}.item_id, {t}.it_item_id_origin, {t}.item_idfrompreinvoice)"


def join(alias: str, item: str, fecha: str) -> str:
    """`LEFT JOIN LATERAL (<costo SI of item on fecha>) alias ON true`: columns `alias.costo_si_*`."""
    return f"LEFT JOIN LATERAL ({lote.sql_en_fecha(item, fecha)}) {alias} ON true"


def es_servicio(item: str) -> str:
    """SQL: the line's item is a GBP Servicios item (`lote.sql_es_servicio`), which has no product cost."""
    return lote.sql_es_servicio(item)


_CENT = Decimal("0.01")


def _centavos(valor: Any) -> Decimal:
    """As a NUMERIC(18, 2) column stores it (Postgres rounds half away from zero)."""
    return Decimal(str(valor or 0)).quantize(_CENT, rounding=ROUND_HALF_UP)


def ganancia_servicio(monto_total: Any, comision_monto: Any = 0) -> Decimal:
    """The stored ganancia of a service line: its monto minus the commission (Tienda Nube; 0 elsewhere), at the stored
    cents, so it equals `sql_ganancia_servicio` over the stored row."""
    return _centavos(monto_total) - _centavos(comision_monto)


def sql_ganancia_servicio(m: str, *, con_comision: bool) -> str:
    """`ganancia_servicio` over a stored metrics row aliased `m` (Tienda Nube: `con_comision`)."""
    return f"({m}.monto_total - COALESCE({m}.comision_monto, 0))" if con_comision else f"{m}.monto_total"


def tipo_cambio_en(fecha: str) -> str:
    """The USD rate the reader converts with on `fecha` (`lote.sql_tipo_cambio`, NULL without one), as a scalar SQL
    subquery: what a row stores as its `cotizacion_dolar`, so the row's cost and its rate are the same rate."""
    return f"(SELECT t.costo_si_tipo_cambio FROM ({lote.sql_tipo_cambio(fecha)}) t)"


def _desglosado(item: str, comp: str, ct: str) -> str:
    """Owner L19: the combo `item` comes broken down: EVERY one of its components is another line of the same
    transaction that is costed too (one loose unit of a component is not a breakdown; quantities are not compared),
    outside an association block (`it_isassociation` with `it_order` past 1): a block's components are another combo's.

    There is no per-group sum: `it_isassociationgroup` is a Boolean, so a sum keyed on it took every grouped line of
    the document as one group (live-GBP study §8). A combo row is costed by `ventas_fuera_gbp.lineas`."""
    otra = GBP_ITEM.format(t="d")
    alcance = (
        "NOT (COALESCE(d.it_isassociation, false) = true AND COALESCE(d.it_order, 1) <> 1"
        " AND d.it_isassociationgroup IS NOT NULL)"
    )
    return f"""(
        EXISTS (SELECT 1 FROM combo_componentes cc WHERE cc.combo_item_id = {item} AND cc.cantidad > 0)
        AND NOT EXISTS (
            /* the parts only, as costo_erp.combos_desglosados: a discount item (-1) is not a line to break it down */
            SELECT 1 FROM combo_componentes cc
            WHERE cc.combo_item_id = {item} AND cc.cantidad > 0
              AND NOT EXISTS (
                  SELECT 1 FROM tb_item_transactions d
                  WHERE d.comp_id = {comp} AND d.ct_transaction = {ct} AND {alcance}
                    AND {otra} = cc.componente_item_id
              )
        )
    )"""


def costo_unitario_ars(alias: str, item: str, comp: str, ct: str) -> str:
    """The line's own unit cost in pesos WITHOUT Costo D (module docstring)."""
    desglosado = _desglosado(item, comp, ct)
    return f"(CASE WHEN {item} IS NULL THEN NULL WHEN {desglosado} THEN 0 ELSE {alias}.costo_si_ars END)"


def avisar_combos_parciales(db: Session, filas: Iterable[Any], *, origen: str) -> None:
    """Log every combo sold with only part of its breakdown (owner L19 doubt): the SQL above costs it whole and its
    loose components too. The group id is the GBP transaction `(comp_id, ct_transaction)`, and EVERY line of it
    counts, also the components hidden under an association group's principal line that are not listing rows. Same
    rule as the PDF (`costo_erp.combos_desglosados`)."""
    transacciones = sorted({fila.ct_transaction for fila in filas})
    if not transacciones:
        return
    lineas = db.execute(
        text(
            f"SELECT tit.comp_id, tit.ct_transaction, {GBP_ITEM.format(t='tit')} FROM tb_item_transactions tit"
            " WHERE tit.ct_transaction = ANY(:cts)"
        ),
        {"cts": transacciones},
    )
    grupos: dict[tuple[int, int], list[Optional[int]]] = {}
    for comp_id, ct, item_id in lineas:
        grupos.setdefault((comp_id, ct), []).append(item_id)
    combos_desglosados(db, grupos, origen=origen)


def avisar_costos_desconocidos(filas: Iterable[Any], *, origen: str) -> None:
    """Log every row whose cost is unknown (NULL, interface §7: no costo SI or list cost, or no USD rate on the sale
    date): it is stored without cost, ganancia or markup, never as a 0 cost. A service line (`es_servicio`) has no
    cost by rule: it is not logged."""
    for fila in filas:
        if fila.costo_total is None and not getattr(fila, "es_servicio", False):
            logger.warning(
                "%s: unknown cost for item %s in transaction %s (line %s): stored without cost",
                origen,
                fila.item_id,
                fila.ct_transaction,
                fila.it_transaction,
            )
