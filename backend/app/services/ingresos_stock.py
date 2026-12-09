"""D3d (owner 09/12: "Daniela necesita ver ambas cosas, las cosas nuevas que entran y las que reingresan en stock
cuando estaban en 0"): the products whose stock arrived in the last N days.

An arrival is read from the ERP movements of depot 1 (`tb_item_transactions`, the depot of `productos_erp.stock`, the
lists' Stock column), not from the daily stock photo (`producto_stock_diario` starts on 2026-11-18, holds the combos'
derived stock and Full, and is one photo a day). `it_storeprevious` is the depot's stock right before a movement, so
the stock right after it is the next movement's `it_storeprevious`, and today's `productos_erp.stock` after the last
one. A cancelled movement does not count.

* Arrival: a movement with the stock before at 0 or less and the stock after above 0.
* Nuevo ingreso: an arrival in the window of a product with no depot 1 movement before the window, created in the ERP
  on or after the first movement the mirror holds (2025-01-02): an older product may have had stock before it.
* Reingreso: an arrival in the window that is not a nuevo ingreso.
Combos have no ERP movements of their own, so they are never listed.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, Integer, Subquery, column, select, text

NUEVOS = "nuevos"
REINGRESOS = "reingresos"
TIPOS = (NUEVOS, REINGRESOS)
DIAS_DEFAULT = 7
DIAS_MAX = 365
DEPOSITO = 1
INICIO_MOVIMIENTOS = "2025-01-02"

_INGRESOS_SQL = f"""
WITH tocados AS (
    SELECT DISTINCT item_id FROM tb_item_transactions
    WHERE stor_id = {DEPOSITO} AND it_cd >= LOCALTIMESTAMP - make_interval(days => :dias)
), movimientos AS (
    SELECT it.item_id, it.it_cd, COALESCE(it.it_storeprevious, 0) AS antes,
           LEAD(COALESCE(it.it_storeprevious, 0)) OVER (PARTITION BY it.item_id ORDER BY it.it_transaction) AS despues
    FROM tb_item_transactions it JOIN tocados t ON t.item_id = it.item_id
    WHERE it.stor_id = {DEPOSITO} AND NOT COALESCE(it.it_cancelled, FALSE)
), con_ingreso AS (
    SELECT DISTINCT m.item_id FROM movimientos m LEFT JOIN productos_erp p ON p.item_id = m.item_id
    WHERE m.it_cd >= LOCALTIMESTAMP - make_interval(days => :dias)
      AND m.antes <= 0 AND COALESCE(m.despues, p.stock, 0) > 0
), clasificados AS (
    SELECT c.item_id,
           NOT EXISTS (
               SELECT 1 FROM tb_item_transactions a
               WHERE a.item_id = c.item_id AND a.stor_id = {DEPOSITO} AND NOT COALESCE(a.it_cancelled, FALSE)
                 AND a.it_cd < LOCALTIMESTAMP - make_interval(days => :dias)
           ) AND COALESCE((SELECT t.item_cd >= '{INICIO_MOVIMIENTOS}' FROM tb_item t WHERE t.item_id = c.item_id
                     ORDER BY t.comp_id LIMIT 1), FALSE)
           AS nuevo
    FROM con_ingreso c
)
SELECT item_id FROM clasificados WHERE nuevo = :nuevo
"""


def dias_validos(dias: int | str | None) -> int:
    """The period in days: 7 by default, at least 1, at most a year. It also arrives untyped (the mass writes' and the
    Rebate export's `filtros` JSON): anything unreadable is the default, as a missing one, never a 500."""
    try:
        return max(1, min(int(dias), DIAS_MAX))
    except (TypeError, ValueError):
        return DIAS_DEFAULT


def items_con_ingreso(tipo: str, dias: int | None = None) -> Subquery:
    """The `item_id` of the products with a nuevo ingreso (`NUEVOS`) or a reingreso (`REINGRESOS`) in the last `dias`
    days, as a subquery to filter a product query with (`item_id IN (SELECT item_id FROM ...)`)."""
    if tipo not in TIPOS:
        raise ValueError(f"Tipo de ingreso desconocido: {tipo!r}")
    return (
        text(_INGRESOS_SQL)
        .bindparams(dias=dias_validos(dias), nuevo=tipo == NUEVOS)
        .columns(column("item_id", Integer))
        .subquery(f"ingresos_{tipo}")
    )


def condicion_ingreso(item_id: ColumnElement, tipo: str, dias: int | None = None) -> ColumnElement:
    """`item_id` (a product id column of the caller's query) is among `items_con_ingreso(tipo, dias)`."""
    return item_id.in_(select(items_con_ingreso(tipo, dias).c.item_id))
