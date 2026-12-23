"""What each cost bonus's supplier owes us: the purchased total of its period and the amount owed (owner 18/12).

Owner: "Necesito que los sell in, traigan el total de los productos de las facturas en las que aplica en ese periodo y
cuanto correspondería que nos paguen de sell in, por ejemplo si compramos 100usd, y es un 3% que traiga el 3usd".
Answers: "En el sell in, solo el periodo, si querés un apartado aparte que indique el stock que había en depo porque
no todo aplica"; credit notes "Sí, se restan"; currency "Las dos". Handoff: sell-in-monto-a-cobrar-tarea.md, S1-S3.

- `invoices` (S1): the purchase invoices of the period, read from the costo SI steps that got the bonus (type
  `compra`): the same invoices, units and % costo SI applied, so the amount never drifts from the discount. Purchased =
  units x net unit cost; owed = that x the step's % (already cut by the bonus's caps).
- `credit_notes` (S1): the supplier credit notes (`v_facturas_compra_vigentes` 'NC') of the bonus's scope dated in
  its range, at their net price and the bonus's (or the model's) %, each in the product's currency at its own rate
  (`fuentes.sql_tc_factura`). A per-unit bonus subtracts its amount per unit. A capped bonus subtracts at the % its
  invoices of that product really got (costo SI cut it where the cap ran out; 0 with none), never more than the units
  added. Costo SI never reads them.
- `net` = invoices - credit notes: what the supplier owes.
- `stock_on_hand` (S2): the stock the bonus found on its first day (steps `inicio` / `sell_in`, owner L41), apart,
  never added to `net`.
- Each part (S3): one row per product currency (`by_currency`, never added across currencies) and the ARS total,
  each document at its own rate (`ars`). A step with no cost, or a USD amount with no rate, is left out of that sum.

Postgres only (`jsonb_array_elements`).
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.services.costo_si.fuentes import sql_tc_factura

CENTS = Decimal("0.01")
PARTS = ("invoices", "credit_notes", "stock_on_hand")

_STEPS_SQL = text(f"""
    WITH steps AS (
        SELECT (s.value->>'ref')::int AS bono_id,
               CASE WHEN p.tipo = 'compra' THEN 'invoices' ELSE 'stock_on_hand' END AS part,
               p.moneda AS currency,
               CASE WHEN p.tipo = 'compra' THEN p.cantidad ELSE GREATEST(p.stock_base, 0) END AS units,
               p.costo_neto_usd AS cost,
               (s.value->>'porcentaje')::numeric AS pct,
               {sql_tc_factura("p.ct_transaction", "p.fecha")} AS rate
        FROM costo_si_pasos p
        CROSS JOIN LATERAL jsonb_array_elements(p.sell_ins) s
        WHERE p.tipo IN ('compra', 'inicio', 'sell_in')
          AND s.value->>'origen' = 'bono' AND (s.value->>'ref')::int IN :ids
    )
    SELECT bono_id, part, currency, sum(units),
           sum(units * cost), sum(units * cost * pct / 100),
           sum(CASE WHEN currency = 'ARS' THEN units * cost ELSE units * cost * rate END),
           sum(CASE WHEN currency = 'ARS' THEN units * cost ELSE units * cost * rate END * pct / 100)
    FROM steps GROUP BY bono_id, part, currency
""").bindparams(bindparam("ids", expanding=True))

# One row per credit-note line of a bonus's scope (the same scope rule as costo SI's lines, `fuentes._ALCANCE`), in the
# product's currency and in ARS at the note's own rate.
_CREDIT_NOTES_SQL = text(f"""
    WITH scope AS (
        SELECT b.id AS bono_id, p.item_id, COALESCE(p.moneda_costo, 'ARS') AS currency,
               COALESCE(bi.porcentaje, b.porcentaje) AS pct, COALESCE(bi.monto_unit, b.monto_unit) AS unit,
               b.moneda AS bono_currency, b.fecha_desde, b.fecha_hasta,
               CASE WHEN b.incluye_iva THEN 1 + COALESCE(p.iva, 0) / 100 ELSE 1 END AS vat,
               (b.tope_unidades IS NOT NULL OR b.tope_monto IS NOT NULL) AS capped
        FROM sell_in_bonos_marca b
        JOIN productos_erp p
          ON (b.alcance = 'marca' AND p.marca = b.marca AND (b.categoria IS NULL OR p.categoria = b.categoria))
          OR (b.alcance = 'categoria' AND p.categoria = b.categoria)
        LEFT JOIN sell_in_bono_items bi ON bi.bono_id = b.id AND bi.item_id = p.item_id
        WHERE b.id IN :ids AND b.alcance IN ('marca', 'categoria')
        UNION ALL
        -- A models bonus reaches its own items only: joined straight, never crossed with the whole catalogue.
        SELECT b.id, p.item_id, COALESCE(p.moneda_costo, 'ARS'), COALESCE(bi.porcentaje, b.porcentaje),
               COALESCE(bi.monto_unit, b.monto_unit), b.moneda, b.fecha_desde, b.fecha_hasta,
               CASE WHEN b.incluye_iva THEN 1 + COALESCE(p.iva, 0) / 100 ELSE 1 END,
               (b.tope_unidades IS NOT NULL OR b.tope_monto IS NOT NULL)
        FROM sell_in_bonos_marca b
        JOIN sell_in_bono_items bi ON bi.bono_id = b.id
        JOIN productos_erp p ON p.item_id = bi.item_id
        WHERE b.id IN :ids AND b.alcance = 'modelos'
    ),
    -- The % a capped bonus really got on each product's invoices (costo SI cut it where the cap ran out): a return
    -- subtracts at that rate, never more than its units added; none when no invoice of the product got it.
    effective AS (
        SELECT (s.value->>'ref')::int AS bono_id, p.item_id,
               sum(p.cantidad * p.costo_neto_usd * (s.value->>'porcentaje')::numeric)
                 / NULLIF(sum(p.cantidad * p.costo_neto_usd), 0) AS pct
        FROM costo_si_pasos p
        CROSS JOIN LATERAL jsonb_array_elements(p.sell_ins) s
        WHERE p.tipo = 'compra' AND s.value->>'origen' = 'bono' AND (s.value->>'ref')::int IN :ids
        GROUP BY 1, 2
    ),
    lines AS (
        SELECT sc.bono_id, sc.currency,
               CASE WHEN sc.capped THEN COALESCE(e.pct, 0) ELSE sc.pct END AS pct,
               CASE WHEN sc.capped THEN NULL ELSE sc.unit END AS unit,
               sc.bono_currency, CASE WHEN sc.capped THEN 1 ELSE sc.vat END AS vat,
               abs(it.it_qty) AS units,
               abs(it.it_qty) * it.it_price * CASE WHEN COALESCE(it.curr_id, 1) = 1 THEN 1
                   ELSE {sql_tc_factura("ct.ct_transaction", "ct.ct_date::date")} END AS ars,
               {sql_tc_factura("ct.ct_transaction", "ct.ct_date::date")} AS rate
        FROM scope sc
        LEFT JOIN effective e ON e.bono_id = sc.bono_id AND e.item_id = sc.item_id
        JOIN tb_item_transactions it ON it.item_id = sc.item_id
        JOIN tb_commercial_transactions ct ON ct.ct_transaction = it.ct_transaction
        JOIN v_facturas_compra_vigentes v ON v.ct_transaction = ct.ct_transaction AND v.clasificacion = 'NC'
        WHERE ct.ct_date >= sc.fecha_desde AND ct.ct_date < sc.fecha_hasta + 1
    ),
    valued AS (
        SELECT bono_id, currency, units, ars,
               CASE WHEN pct IS NOT NULL THEN ars * pct / 100 / vat
                    WHEN bono_currency = 'USD' THEN units * unit / vat * rate
                    ELSE units * unit / vat END AS owed_ars,
               rate
        FROM lines
    )
    SELECT bono_id, 'credit_notes', currency, sum(units),
           sum(CASE WHEN currency = 'ARS' THEN ars ELSE ars / rate END),
           sum(CASE WHEN currency = 'ARS' THEN owed_ars ELSE owed_ars / rate END),
           sum(ars), sum(owed_ars)
    FROM valued GROUP BY bono_id, currency
""").bindparams(bindparam("ids", expanding=True))


def _money(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENTS, ROUND_HALF_UP)


def _empty() -> dict[str, Any]:
    return {"by_currency": {}, "ars": {"units": 0, "purchased": Decimal(0), "owed": Decimal(0)}}


def _add(part: dict[str, Any], currency: str, units: Any, purchased: Any, owed: Any, sign: int = 1) -> None:
    row = part["by_currency"].setdefault(currency, {"units": 0, "purchased": Decimal(0), "owed": Decimal(0)})
    row["units"] += sign * int(units or 0)
    row["purchased"] += sign * Decimal(str(purchased or 0))
    row["owed"] += sign * Decimal(str(owed or 0))


def _add_ars(part: dict[str, Any], units: Any, purchased: Any, owed: Any, sign: int = 1) -> None:
    part["ars"]["units"] += sign * int(units or 0)
    part["ars"]["purchased"] += sign * Decimal(str(purchased or 0))
    part["ars"]["owed"] += sign * Decimal(str(owed or 0))


def _out(part: dict[str, Any]) -> dict[str, Any]:
    return {
        "by_currency": [
            {"currency": c, "units": r["units"], "purchased": _money(r["purchased"]), "owed": _money(r["owed"])}
            for c, r in sorted(part["by_currency"].items())
            if r["units"] or r["purchased"] or r["owed"]  # a currency only an empty step reached shows nothing
        ],
        "ars": {
            "units": part["ars"]["units"],
            "purchased": _money(part["ars"]["purchased"]),
            "owed": _money(part["ars"]["owed"]),
        },
    }


def for_bonuses(db: Session, bono_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    """`{bono id: {invoices, credit_notes, net, stock_on_hand}}` for the cost bonuses `bono_ids` (two queries)."""
    ids = list(bono_ids)
    parts = {i: {name: _empty() for name in PARTS} for i in ids}
    if not ids:
        return {}
    rows = [*db.execute(_STEPS_SQL, {"ids": ids}), *db.execute(_CREDIT_NOTES_SQL, {"ids": ids})]
    for bono_id, part, currency, units, purchased, owed, ars_purchased, ars_owed in rows:
        _add(parts[bono_id][part], currency, units, purchased, owed)
        _add_ars(parts[bono_id][part], units, ars_purchased, ars_owed)
    salida = {}
    for bono_id, p in parts.items():
        net = _empty()
        for name, sign in (("invoices", 1), ("credit_notes", -1)):
            for currency, r in p[name]["by_currency"].items():
                _add(net, currency, r["units"], r["purchased"], r["owed"], sign)
            _add_ars(net, p[name]["ars"]["units"], p[name]["ars"]["purchased"], p[name]["ars"]["owed"], sign)
        salida[bono_id] = {name: _out(p[name]) for name in PARTS} | {"net": _out(net)}
    return salida
