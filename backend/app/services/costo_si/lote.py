"""The resolved cost of many products at once (sell-in-costo-si T3 PR 1): what every listing, export, SQL sort and cron
reads instead of `productos_erp.costo`. Interface: handoffs/sell-in-costo-si-interfaz.md.

One rule, written once as SQL (`sql_en_fecha`, `actual`) and run by the Python readers too, so they never disagree:

- costo SI (S1, S10) on a date = the product's last `costo_si_pasos` row dated on or before it; current = its last row.
  It is in the row's `moneda`, the product's cost currency (owner L18).
- No costo SI (Q1, L4.7: one cost everywhere): the list cost, `fuente` 'lista' (0 or less = no list cost: the ERP
  writes 0 for a missing one). Current = `productos_erp.costo` in
  `moneda_costo`; on a date = the last list 1 history row created before the end of that day (`curr_id` 1/NULL ARS,
  else USD), else the current one.
- A combo (S11, L4.9, L7.1; a PC too, L22) = its components x quantity, each resolved the same way on the same date;
  costo SI only when every component is; unknown when any component is (logged). A PC (cat 47) is a combo here (L22:
  "las pcs son la suma de sus componentes el costo"); one without a bill of materials is read like any product, its own
  costo SI or else its list cost (L-TAPO-2). A component
  with no `productos_erp` row (the ERP sync skips categories such as 72 PRODUCCIÓN; the bill of materials does not)
  takes GBP's current list 1 cost (`tb_item_cost_list`, first company) where `productos_erp.costo` would be (#2373).
- A GBP Servicios item (`tb_item.cat_id` `CATEGORIA_SERVICIOS`: Tienda Nube discounts and shipping, prod 2953, 2954,
  2956, 3082) has NO product cost: unknown (costo, moneda, fuente NULL) on any date, whatever GBP lists (its USD 0.50
  list cost is a placeholder, handoffs/descuento-tn-costo-negativo.md), and so is a combo with one as a component.
  One SQL predicate, `sql_es_servicio`, in every entry point.
- Pesos: ARS as is; USD x the USD rate (`tipo_cambio`, venta > 0, the last one on or before the date, else the ERP's
  USD -> ARS `tb_cur_exch_history`, like the metrics crons; current: the latest, or the caller's). Without a rate the
  peso value is unknown (NULL, logged by the Python readers): never 0, never the USD number.

Every column is named `costo_si_*` so the MCP strips it without `productos.ver_costos` (`mcp.tools._COST_KEY`, C12).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import Date, Integer, Numeric, String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session
from sqlalchemy.sql.selectable import Subquery


logger = logging.getLogger(__name__)

FUENTE_COSTO_SI = "costo_si"
FUENTE_LISTA = "lista"

# GBP's "Servicios" category (`tb_item.cat_id`): discount and shipping lines, never a product with a cost.
CATEGORIA_SERVICIOS = 67

COLUMNAS = (
    "costo_si_costo",
    "costo_si_moneda",
    "costo_si_fuente",
    "costo_si_desde",
    "costo_si_tipo_cambio",
    "costo_si_ars",
    "costo_si_tipo_cambio_fecha",
)


def _tc_en(fecha: str, *, propio: Optional[str] = None) -> str:
    """The USD rate on the SQL date `fecha` and that rate's own date, as one row (`tc`, `tc_fecha`), like the metrics
    crons: the last `tipo_cambio` venta > 0 dated on or before it, else the ERP's last USD -> ARS
    `tb_cur_exch_history` rate > 0 created before the end of that day; NULLs without either (the peso value is then
    unknown, never 0). `propio`: a rate the caller supplies (SQL), first when not NULL, dated by the latest
    `tipo_cambio` row with that very rate (the screens pass `obtener_tipo_cambio_actual`), NULL when none has it.

    Scalar subqueries under COALESCE / CASE, never a UNION of the sources: a later source is read only when the earlier
    ones have no rate, and with a constant `fecha` each lookup is evaluated once per query, not once per product (a
    full-catalogue sort read the ERP history per row, #2366)."""

    def tipo_cambio(columna: str) -> str:
        return (
            f"(SELECT csi_tc.{columna} FROM tipo_cambio csi_tc WHERE csi_tc.moneda = 'USD' AND csi_tc.venta > 0"
            f" AND csi_tc.fecha <= ({fecha}) ORDER BY csi_tc.fecha DESC LIMIT 1)"
        )

    def erp(columna: str) -> str:
        return (
            f"(SELECT csi_ceh.{columna} FROM tb_cur_exch_history csi_ceh WHERE csi_ceh.curr_id_1 = 2"
            f" AND csi_ceh.curr_id_2 = 1 AND csi_ceh.ceh_exchange > 0 AND csi_ceh.ceh_cd < ({fecha})::date + 1"
            " ORDER BY csi_ceh.ceh_cd DESC, csi_ceh.ceh_id DESC LIMIT 1)"
        )

    tc = f"COALESCE({tipo_cambio('venta')}::numeric, {erp('ceh_exchange')}::numeric)"
    tc_fecha = (
        f"CASE WHEN {tipo_cambio('venta')} IS NOT NULL THEN {tipo_cambio('fecha')} ELSE {erp('ceh_cd')}::date END"
    )
    if propio is not None:
        del_propio = (
            f"(SELECT csi_tcp.fecha FROM tipo_cambio csi_tcp WHERE csi_tcp.moneda = 'USD' AND csi_tcp.venta = {propio}"
            f" AND csi_tcp.fecha <= ({fecha}) ORDER BY csi_tcp.fecha DESC LIMIT 1)"
        )
        tc = f"COALESCE({propio}, {tc})"
        tc_fecha = f"CASE WHEN {propio} IS NOT NULL THEN {del_propio} ELSE {tc_fecha} END"
    return f"SELECT {tc} AS tc, {tc_fecha} AS tc_fecha"


_TC_ULTIMO = _tc_en("CURRENT_DATE")


def sql_tipo_cambio(fecha: str) -> str:
    """The reader's USD rate on the SQL date `fecha`, public for raw SQL that stores the rate next to a cost: a SELECT
    of one row, `costo_si_tipo_cambio` and `costo_si_tipo_cambio_fecha` (that rate's own date), NULLs without a rate
    (interfaz §7). LATERAL-join it, or read the rate as a scalar: `(SELECT t.costo_si_tipo_cambio FROM (...) t)`."""
    return (
        "SELECT csi_tx.tc AS costo_si_tipo_cambio, csi_tx.tc_fecha AS costo_si_tipo_cambio_fecha"
        f" FROM ({_tc_en(fecha)}) csi_tx"
    )


def sql_es_servicio(item: str) -> str:
    """SQL predicate: the SQL expression `item` is a GBP Servicios item (`CATEGORIA_SERVICIOS`, in any company), which
    has no product cost (module docstring). One index probe on `tb_item.item_id`; as a WHERE condition over a set the
    planner makes it an anti-join."""
    return (
        f"(EXISTS (SELECT 1 FROM tb_item csi_sv WHERE csi_sv.item_id = {item}"
        f" AND csi_sv.cat_id = {CATEGORIA_SERVICIOS}))"
    )


# The current bill of materials.
BOM_ACTUAL = "combo_componentes"


def _bom(fecha: Optional[str]) -> str:
    """The bill of materials in force on the SQL date `fecha` (None = the current one), as a relation (combo_item_id,
    componente_item_id, cantidad): the `combo_componentes_historial` version in force that day, so a bill of materials
    edited today never re-costs an earlier sale (owner L0212-gbp-18, `combos.historial`). A combo with no history at
    all (a database without the history trigger) is read from `combo_componentes`. A combo whose history has no
    version since always (first written by `combos.sync` after the backfill: created in the ERP late the day before,
    or new with older sales) takes its first version as in force since always, so an earlier sale stays a combo."""
    if fecha is None:
        return BOM_ACTUAL
    return f"""(
        SELECT csi_bh.combo_item_id, csi_bh.componente_item_id, csi_bh.cantidad FROM combo_componentes_historial csi_bh
        LEFT JOIN (
            SELECT csi_bf.combo_item_id, min(csi_bf.desde) AS primera FROM combo_componentes_historial csi_bf
            GROUP BY csi_bf.combo_item_id HAVING bool_and(csi_bf.desde IS NOT NULL)
        ) csi_bp ON csi_bp.combo_item_id = csi_bh.combo_item_id
        WHERE (csi_bh.desde IS NULL OR csi_bh.desde <= ({fecha}) OR csi_bh.desde = csi_bp.primera)
          AND (csi_bh.hasta IS NULL OR csi_bh.hasta > ({fecha}))
        UNION ALL
        SELECT csi_bc.combo_item_id, csi_bc.componente_item_id, csi_bc.cantidad FROM combo_componentes csi_bc
        WHERE NOT EXISTS (SELECT 1 FROM combo_componentes_historial csi_bn WHERE csi_bn.combo_item_id = csi_bc.combo_item_id)
    )"""


def _es_combo(item: str, bom: str = BOM_ACTUAL) -> str:
    """A combo that takes its components' sum, a PC included (L22), in the bill of materials `bom` (`_bom`)."""
    return f"(EXISTS (SELECT 1 FROM {bom} csi_x WHERE csi_x.combo_item_id = {item}))"


def sql_suma_componentes(item: str, fecha: Optional[str] = None) -> str:
    """SQL predicate: the reader costs `item` as the sum of its components (a combo or a PC with a bill of materials,
    L22), whatever its source label ('lista' or costo SI), with the bill of materials in force on the SQL date `fecha`
    (`_bom`; None = the current one)."""
    return _es_combo(item, _bom(fecha))


# The levels a bill of materials is followed down (L22 nested: "recurse (L22 applies to the inner PC too)"). Deeper,
# or a bill of materials that contains itself, has no cost: never a partial sum (interfaz §7), logged by the readers.
MAX_NIVELES = 7


# `_arbol`'s columns, and the rows the guard stops (a cycle, or a component with parts deeper than MAX_NIVELES)
_ARBOL = "csi_at(raiz, componente_item_id, cantidad, largo, hoja, ciclo)"
_CORTE = f"(csi_at.ciclo OR (NOT csi_at.hoja AND csi_at.largo > {MAX_NIVELES}))"


def _arbol(raices: str, con_bom: Optional[str] = None, bom: str = BOM_ACTUAL) -> str:
    """The recursive walk down the bills of materials of `raices` (an SQL query of `item_id`s): one row per path,
    (raiz, componente_item_id, cantidad = the product of the quantities on the path, largo = ids on the path, hoja =
    has no bill of materials, ciclo = the path is back at its root). A component with a bill of materials is followed
    into its own components, never read as itself. Any other cycle runs into the depth guard, so it is cut the same
    way. Portable SQL (no arrays, no `%`): the one-product reader runs it on SQLite in tests too, and raw DBAPI
    callers pass it with parameters. `con_bom`: a relation of the `item_id`s with a bill of
    materials, joined instead of a lateral probe per component (a set read: one pass, never per row). `bom`: the bill
    of materials walked (`_bom`)."""
    hoja = "csi_ab.item_id IS NULL"
    if con_bom is None:  # one index probe per component, joined (never a per-row SubPlan)
        junta = (
            f" LEFT JOIN LATERAL (SELECT csi_ay.combo_item_id AS item_id FROM {bom} csi_ay"
            " WHERE csi_ay.combo_item_id = csi_ah.componente_item_id LIMIT 1) csi_ab ON true"
        )
    else:
        junta = f" LEFT JOIN {con_bom} csi_ab ON csi_ab.item_id = csi_ah.componente_item_id"
    return f"""
        SELECT csi_ar.item_id, csi_ah.componente_item_id, CAST(csi_ah.cantidad AS NUMERIC),
               2, {hoja}, csi_ah.componente_item_id = csi_ar.item_id
        FROM ({raices}) csi_ar JOIN {bom} csi_ah ON csi_ah.combo_item_id = csi_ar.item_id{junta}
        UNION ALL
        SELECT csi_at.raiz, csi_ah.componente_item_id, csi_at.cantidad * csi_ah.cantidad,
               csi_at.largo + 1, {hoja}, csi_ah.componente_item_id = csi_at.raiz
        FROM csi_at JOIN {bom} csi_ah ON csi_ah.combo_item_id = csi_at.componente_item_id{junta}
        WHERE NOT csi_at.hoja AND NOT csi_at.ciclo AND csi_at.largo <= {MAX_NIVELES}"""


def _hojas(raices: str, con_bom: Optional[str] = None, bom: str = BOM_ACTUAL) -> str:
    """What a combo sums (`_arbol`): (raiz, componente_item_id, cantidad, corte). Its leaves, plus a `corte` row for
    each path the guard stopped (a cycle, or deeper than `MAX_NIVELES`) that makes the sum unknown."""
    return f"""
        WITH RECURSIVE {_ARBOL} AS ({_arbol(raices, con_bom, bom)})
        SELECT csi_at.raiz, csi_at.componente_item_id, csi_at.cantidad, {_CORTE} AS corte FROM csi_at
        WHERE csi_at.hoja OR {_CORTE}"""


# Every id with a bill of materials, as a relation `_hojas` can join (portable: the one-product reader's form).
CON_BOM = "(SELECT DISTINCT csi_cb.combo_item_id AS item_id FROM combo_componentes csi_cb)"


def _lista_gbp(item: str) -> str:
    """GBP's current list 1 cost of a COMBO COMPONENT that has no `productos_erp` row (the ERP sync skips some
    categories, e.g. 72 PRODUCCIÓN, but the combo bill of materials does not): the source `productos_erp.costo` itself
    is synced from, first company, `curr_id` 1/NULL ARS else USD. Orchestrator decision on #2373."""
    return f"""
            (SELECT csi_gl.coslis_price::numeric, CASE WHEN COALESCE(csi_gl.curr_id, 1) = 1 THEN 'ARS' ELSE 'USD' END,
                    '{FUENTE_LISTA}', NULL::date, 4
             FROM tb_item_cost_list csi_gl
             WHERE csi_gl.item_id = {item} AND csi_gl.coslis_id = 1
               AND NOT EXISTS (SELECT 1 FROM productos_erp csi_pg WHERE csi_pg.item_id = {item})
             ORDER BY csi_gl.comp_id LIMIT 1)"""


def _propio(item: str, fecha: Optional[str], *, componente: bool = False) -> str:
    """One product's own cost: (costo, moneda, fuente, desde), at most one row; none for a Servicios item
    (`sql_es_servicio`). `fecha` None = current. `componente`: a combo component, which falls back last to GBP's list
    cost when it has no `productos_erp` row (`_lista_gbp`)."""
    hasta = "" if fecha is None else f" AND csi_p.fecha <= ({fecha})"
    gbp = f"\n            UNION ALL{_lista_gbp(item)}" if componente else ""
    historia = (
        ""
        if fecha is None
        else f"""
        UNION ALL
        (SELECT csi_h.iclh_price::numeric, CASE WHEN COALESCE(csi_h.curr_id, 1) = 1 THEN 'ARS' ELSE 'USD' END,
                '{FUENTE_LISTA}', NULL::date, 2
         FROM tb_item_cost_list_history csi_h
         WHERE csi_h.item_id = {item} AND csi_h.coslis_id = 1 AND csi_h.iclh_cd < ({fecha})::date + 1
         ORDER BY csi_h.iclh_cd DESC, csi_h.iclh_id DESC LIMIT 1)"""
    )
    return f"""
        SELECT csi_o.costo, csi_o.moneda, csi_o.fuente, csi_o.desde FROM (
            (SELECT csi_p.promedio_usd, csi_p.moneda, '{FUENTE_COSTO_SI}', csi_p.fecha, 1
             FROM costo_si_pasos csi_p WHERE csi_p.item_id = {item}{hasta}
             ORDER BY csi_p.fecha DESC, csi_p.orden DESC LIMIT 1){historia}
            UNION ALL
            (SELECT csi_pe.costo::numeric,
                    CASE WHEN upper(btrim(COALESCE(csi_pe.moneda_costo, ''))) IN ('', 'ARS') THEN 'ARS'
                         ELSE upper(btrim(csi_pe.moneda_costo)) END,
                    '{FUENTE_LISTA}', NULL::date, 3
             FROM productos_erp csi_pe WHERE csi_pe.item_id = {item}){gbp}
        ) csi_o(costo, moneda, fuente, desde, prioridad)
        WHERE csi_o.costo IS NOT NULL AND (csi_o.prioridad = 1 OR csi_o.costo > 0) AND NOT {sql_es_servicio(item)}
        ORDER BY csi_o.prioridad LIMIT 1"""


def sql_componente_actual(item: str) -> str:
    """The current own cost of a combo component, `(costo, moneda, fuente, desde)`, also when it has no
    `productos_erp` row (`_lista_gbp`)."""
    return _propio(item, None, componente=True)


def _anidado(item: str, bom: str = BOM_ACTUAL) -> str:
    """The combo `item` contains another combo or PC (a component with its own bill of materials)."""
    return (
        f"EXISTS (SELECT 1 FROM {bom} csi_n1 JOIN {bom} csi_n2"
        f" ON csi_n2.combo_item_id = csi_n1.componente_item_id WHERE csi_n1.combo_item_id = {item})"
    )


def _partes(item: str, bom: str = BOM_ACTUAL) -> str:
    """What the combo `item` sums, as `_hojas` rows: its direct components when none has a bill of materials (every
    combo on prod but one: no recursion), else the recursive walk (`_hojas`)."""
    return f"""
            SELECT csi_p1.componente_item_id, csi_p1.cantidad::numeric AS cantidad, false AS corte
            FROM {bom} csi_p1 WHERE csi_p1.combo_item_id = {item} AND NOT {_anidado(item, bom)}
            UNION ALL
            SELECT csi_p2.componente_item_id, csi_p2.cantidad, csi_p2.corte
            FROM ({_hojas(f"SELECT {item} AS item_id", bom=bom)}) csi_p2 WHERE {_anidado(item, bom)}"""


def _fragmento(item: str, fecha: Optional[str], tc: str) -> str:
    bom = _bom(fecha)
    ars = "CASE WHEN csi_b.moneda = 'ARS' THEN csi_b.costo ELSE csi_b.costo * csi_fx.tc END"
    return f"""
    SELECT csi_r.costo AS costo_si_costo, csi_r.moneda AS costo_si_moneda, csi_r.fuente AS costo_si_fuente,
           csi_r.desde AS costo_si_desde,
           CASE WHEN csi_r.moneda = 'USD' THEN csi_fx.tc END AS costo_si_tipo_cambio,
           CASE WHEN csi_r.moneda = 'ARS' THEN csi_r.costo WHEN csi_fx.tc IS NOT NULL THEN csi_r.costo * csi_fx.tc END AS costo_si_ars,
           CASE WHEN csi_r.moneda = 'USD' THEN csi_fx.tc_fecha END AS costo_si_tipo_cambio_fecha
    FROM ({tc}) csi_fx
    LEFT JOIN LATERAL (
        SELECT csi_d.costo, csi_d.moneda, csi_d.fuente, csi_d.desde FROM ({_propio(item, fecha)}) csi_d
        WHERE NOT {_es_combo(item, bom)}
        UNION ALL
        SELECT CASE WHEN count(DISTINCT csi_b.moneda) = 1 THEN round(sum(csi_cc.cantidad * csi_b.costo), 5)
                    ELSE round(sum(csi_cc.cantidad * {ars}), 5) END,
               CASE WHEN count(DISTINCT csi_b.moneda) = 1 THEN min(csi_b.moneda) ELSE 'ARS' END,
               CASE WHEN bool_and(csi_b.fuente = '{FUENTE_COSTO_SI}') THEN '{FUENTE_COSTO_SI}' ELSE '{FUENTE_LISTA}' END,
               NULL::date
        FROM ({_partes(item, bom)}) csi_cc
        LEFT JOIN LATERAL ({_propio("csi_cc.componente_item_id", fecha, componente=True)}) csi_b ON true
        WHERE {_es_combo(item, bom)}
        HAVING count(*) > 0 AND count(csi_b.costo) = count(*) AND NOT bool_or(csi_cc.corte)
           AND (count(DISTINCT csi_b.moneda) = 1 OR csi_fx.tc IS NOT NULL)
    ) csi_r ON true"""


def sql_actual(item: str) -> str:
    """The current cost in pesos (`costo_si_ars` of `actual()`, latest rate) of the SQL expression `item`, as a scalar
    subquery body: what a listing sorts the `costo_si` key by (`columna.orden`)."""
    return f"SELECT csi_cs.costo_si_ars FROM ({_fragmento(item, None, _TC_ULTIMO)}) csi_cs"


def sql_en_fecha(item: str, fecha: str) -> str:
    """THE SQL fragment for raw SQL and crons: one row with `COLUMNAS` for the SQL expressions `item` (an item id) and
    `fecha` (a date), the cost in force that day at that day's rate. Use it as
    `LEFT JOIN LATERAL ({sql_en_fecha("v.item_id", "v.fecha::date")}) cs ON true`. Every name inside starts with `csi_`
    so it never shadows the caller's aliases: don't give your own tables a `csi_` alias."""
    return _fragmento(item, fecha, _tc_en(fecha))


_TIPOS = dict(
    costo_si_costo=Numeric(),
    costo_si_moneda=String(),
    costo_si_fuente=String(),
    costo_si_desde=Date(),
    costo_si_tipo_cambio=Numeric(),
    costo_si_ars=Numeric(),
    costo_si_tipo_cambio_fecha=Date(),
)

_PRODUCTOS = (
    "SELECT item_id FROM productos_erp UNION SELECT item_id FROM costo_si_pasos"
    " UNION SELECT combo_item_id FROM combo_componentes"
)


def actual() -> Subquery:
    """The current cost as a joinable subquery: `item_id` plus `COLUMNAS`, one row per known product, for a LEFT JOIN
    that sorts or filters a listing in SQL (`costo_si_ars` orders products of both currencies together)."""
    sql = f"SELECT csi_ids.item_id, csi_cs.* FROM ({_PRODUCTOS}) csi_ids LEFT JOIN LATERAL ({_fragmento('csi_ids.item_id', None, _TC_ULTIMO)}) csi_cs ON true"
    return text(sql).columns(item_id=Integer(), **_TIPOS).subquery("costo_si_actual")


def sql_actual_catalogo(item: str) -> str:
    """`sql_actual(item)` for a sort over many rows per product (Publicaciones ML has ~6 per product): the current
    costo SI in pesos of every known product computed ONCE per query (an uncorrelated subquery: one InitPlan), then
    looked up per row by the SQL expression `item`; NULL when unknown. Over a few rows `sql_actual` is cheaper."""
    return (
        "((SELECT jsonb_object_agg(csi_ids.item_id::text, csi_cs.costo_si_ars) FROM"
        f" ({_PRODUCTOS}) csi_ids JOIN LATERAL ({_fragmento('csi_ids.item_id', None, _TC_ULTIMO)}) csi_cs"
        f" ON csi_cs.costo_si_ars IS NOT NULL) ->> (({item})::text))::numeric"
    )


@dataclass(frozen=True)
class Costo:
    item_id: int
    costo: Optional[Decimal]  # unit cost in `moneda`; None = unknown
    moneda: Optional[str]  # 'USD' | 'ARS'; None when unknown
    fuente: Optional[str]  # FUENTE_COSTO_SI | FUENTE_LISTA | None
    costo_si_desde: Optional[date]  # the costo SI step in force; None for lista and combos
    tipo_cambio: Optional[Decimal]  # the USD rate of costo_ars; None for ARS or without a rate
    costo_ars: Optional[Decimal]  # in pesos; None when unknown
    # the date of `tipo_cambio` (its `tipo_cambio` row, or the ERP rate's day); None with no rate or a caller's rate
    tipo_cambio_fecha: Optional[date] = None


def _costo(item_id: int, fila) -> Costo:
    return Costo(item_id, *fila)


_ACTUALES_SQL = text(
    f"SELECT q.item_id, cs.*, {_es_combo('q.item_id')} FROM unnest(:ids) AS q(item_id) "
    f"LEFT JOIN LATERAL ({_fragmento('q.item_id', None, _tc_en('CURRENT_DATE', propio='CAST(:tc AS numeric)'))}) cs ON true"
).bindparams(bindparam("ids", type_=ARRAY(Integer)), bindparam("tc", type_=Numeric()))

_EN_FECHAS_SQL = text(
    f"SELECT q.item_id, q.fecha, cs.*, {_es_combo('q.item_id', _bom('q.fecha'))} FROM unnest(:items, :fechas) AS q(item_id, fecha) "
    f"LEFT JOIN LATERAL ({sql_en_fecha('q.item_id', 'q.fecha')}) cs ON true"
).bindparams(bindparam("items", type_=ARRAY(Integer)), bindparam("fechas", type_=ARRAY(Date)))


def _avisar_sin_tc(costos) -> None:
    """Log the USD costs left without pesos (no USD rate on or before their date): their peso value is unknown, never
    0. One warning per date naming every item, so a page of USD products logs one line, not one per product."""
    por_fecha: Dict[date, List[int]] = {}
    for c, fecha in costos:
        if c.moneda == "USD" and c.costo is not None and c.costo_ars is None:
            por_fecha.setdefault(fecha, []).append(c.item_id)
    for fecha, items in sorted(por_fecha.items()):
        logger.warning(
            "costo SI: no USD rate on %s for %d items %s; their peso cost is unknown", fecha, len(items), sorted(items)
        )


_CORTADOS_SQL = text(
    f"SELECT DISTINCT csi_c.raiz FROM ({_hojas('SELECT unnest(CAST(:ids AS integer[])) AS item_id')}) csi_c"
    " WHERE csi_c.corte"
).bindparams(bindparam("ids", type_=ARRAY(Integer)))


def cortados(db: Session, item_ids: Iterable[int]) -> set:
    """The ids whose bill of materials the recursion's guard stopped: it contains itself, or it is deeper than
    `MAX_NIVELES` levels. Their cost is unknown."""
    ids = sorted({int(i) for i in item_ids if i is not None})
    return {r[0] for r in db.execute(_CORTADOS_SQL, {"ids": ids})} if ids else set()


def _avisar_combos_desconocidos(db: Session, costos) -> None:
    """Log the combos and PCs left without a cost (interfaz §7, L22): a component without one (or, in mixed currencies,
    without a USD rate), or a cyclic or too deep bill of materials, makes the sum unknown, never a partial sum or 0.
    `costos`: (cost, date, is a combo), read by the same query; one warning per date naming every item. The guard is
    looked up (one query) only when a combo is unknown."""
    por_fecha: Dict[date, List[int]] = {}
    for c, fecha, es_combo in costos:
        if es_combo and c.costo is None:
            por_fecha.setdefault(fecha, []).append(c.item_id)
    if not por_fecha:
        return
    cortes = cortados(db, {i for items in por_fecha.values() for i in items})
    if cortes:
        logger.warning(
            "costo SI: %d combos/PCs have a cycle in their bill of materials or one deeper than %d levels; their cost "
            "is unknown %s",
            len(cortes),
            MAX_NIVELES,
            sorted(cortes),
        )
    for fecha, items in sorted(por_fecha.items()):
        items = [i for i in items if i not in cortes]
        if not items:
            continue
        logger.warning(
            "costo SI: on %s %d combos/PCs have a component without a cost (or no USD rate); their cost is unknown %s",
            fecha,
            len(items),
            sorted(items),
        )


def actuales(db: Session, item_ids: Iterable[int], *, tipo_cambio=None) -> Dict[int, Costo]:
    """The current cost of every id (one query; none for no ids). `tipo_cambio`: the caller's USD rate for
    `costo_ars`; None = the latest one."""
    ids = sorted({int(i) for i in item_ids if i is not None})
    if not ids:
        return {}
    tc = Decimal(str(tipo_cambio)) if tipo_cambio else None
    filas = [(_costo(r[0], r[1:-1]), r[-1]) for r in db.execute(_ACTUALES_SQL, {"ids": ids, "tc": tc})]
    out = {c.item_id: c for c, _ in filas}
    _avisar_sin_tc((c, date.today()) for c in out.values())
    _avisar_combos_desconocidos(db, [(c, date.today(), es_combo) for c, es_combo in filas])
    return out


def en_fechas(db: Session, pares: Iterable[Tuple[int, date]]) -> Dict[Tuple[int, date], Costo]:
    """The cost in force on every (product, date), at that date's rate (one query; none for no pairs). A datetime
    counts as its date, and the result is keyed by that date."""
    lista = sorted(
        {(int(i), f.date() if isinstance(f, datetime) else f) for i, f in pares if i is not None and f is not None}
    )
    if not lista:
        return {}
    filas = db.execute(_EN_FECHAS_SQL, {"items": [i for i, _ in lista], "fechas": [f for _, f in lista]})
    leidas = [(r[1], _costo(r[0], r[2:-1]), r[-1]) for r in filas]
    out = {(c.item_id, f): c for f, c, _ in leidas}
    _avisar_sin_tc((c, f) for (_, f), c in out.items())
    _avisar_combos_desconocidos(db, [(c, f, es_combo) for f, c, es_combo in leidas])
    return out


def en_pesos(costo: Optional[Decimal], moneda: Optional[str], tipo_cambio) -> Optional[Decimal]:
    """A cost in pesos: ARS as is, USD x `tipo_cambio`. Unknown without a rate: never the USD number as pesos."""
    if costo is None or moneda is None:
        return None
    if moneda == "ARS":
        return Decimal(costo)
    if not tipo_cambio:
        return None
    return Decimal(costo) * Decimal(str(tipo_cambio))


# Up the tree: every combo above a component, at any level (a cycle stops at the first repeat, the depth at MAX_NIVELES),
# in any version of the bill of materials (`_bom`): a combo sold while it held the component is re-costed by its change.
_PARES_SIEMPRE = (
    "(SELECT combo_item_id, componente_item_id FROM combo_componentes"
    " UNION SELECT combo_item_id, componente_item_id FROM combo_componentes_historial)"
)
_COMBOS_CON_SQL = text(
    f"""
    WITH RECURSIVE csi_up(componente, combo, camino) AS (
        SELECT componente_item_id, combo_item_id, ARRAY[componente_item_id, combo_item_id]::integer[]
        FROM {_PARES_SIEMPRE} csi_p0 WHERE componente_item_id = ANY(:ids)
        UNION ALL
        SELECT csi_up.componente, csi_cc.combo_item_id, csi_up.camino || csi_cc.combo_item_id::integer
        FROM csi_up JOIN {_PARES_SIEMPRE} csi_cc ON csi_cc.componente_item_id = csi_up.combo
        WHERE NOT csi_cc.combo_item_id = ANY(csi_up.camino) AND cardinality(csi_up.camino) <= :niveles
    )
    SELECT DISTINCT componente, combo FROM csi_up ORDER BY 1, 2"""
).bindparams(bindparam("ids", type_=ARRAY(Integer)))


def combos_con(db: Session, item_ids: Iterable[int]) -> Dict[int, List[int]]:
    """Component -> the combos (PCs included, L22) that contain it at any level (a PC inside a PC too): what a change
    to the component's cost also moves."""
    ids = sorted({int(i) for i in item_ids if i is not None})
    if not ids:
        return {}
    out: Dict[int, List[int]] = {}
    for componente, combo in db.execute(_COMBOS_CON_SQL, {"ids": ids, "niveles": MAX_NIVELES}):
        out.setdefault(componente, []).append(combo)
    return out


def sql_actual_fila(item: str, tipo_cambio: str = "NULL::numeric") -> str:
    """The CURRENT cost of the SQL expression `item` as one row with `COLUMNAS`: exactly what `actuales` answers (the
    list cost from `productos_erp`, never the list history `sql_en_fecha` falls back to). `tipo_cambio`: an SQL
    expression for the caller's USD rate; NULL = the latest one. Use it as
    `LEFT JOIN LATERAL ({sql_actual_fila("p.item_id", ":tc")}) cs ON true` (sell-in-costo-si T3 PR 10)."""
    return _fragmento(item, None, _tc_en("CURRENT_DATE", propio=f"CAST({tipo_cambio} AS numeric)"))


def sql_actual_conjunto(ids: str, tipo_cambio: str = "NULL::numeric") -> str:
    """`sql_actual_fila` for a whole set at once, set-based (no per-row lateral): `item_id` plus `COLUMNAS` for every
    id of the SQL query `ids` (one `item_id` column), exactly what `actuales` answers. The latest step of every product
    is read in one `DISTINCT ON` pass, the list cost and the combos by joins, the rate once. For raw SQL over many rows
    (a catalogue's totals): `LEFT JOIN ({sql_actual_conjunto("SELECT item_id FROM ...", ":tc")}) cs ON cs.item_id =
    p.item_id`. Over a handful of rows `sql_actual_fila` is cheaper (sell-in-costo-si T3 PR 10)."""
    tc = _tc_en("CURRENT_DATE", propio=f"CAST({tipo_cambio} AS numeric)")
    lista_moneda = (
        "CASE WHEN upper(btrim(COALESCE(csi_pe.moneda_costo, ''))) IN ('', 'ARS') THEN 'ARS'"
        " ELSE upper(btrim(csi_pe.moneda_costo)) END"
    )
    # A product's own cost (`_propio`, current): its latest step when it has an average, else its list cost > 0.
    propio = f"""
        SELECT csi_n.item_id,
               CASE WHEN csi_s.promedio_usd IS NOT NULL THEN csi_s.promedio_usd
                    WHEN csi_pe.costo > 0 THEN csi_pe.costo::numeric END AS costo,
               CASE WHEN csi_s.promedio_usd IS NOT NULL THEN csi_s.moneda
                    WHEN csi_pe.costo > 0 THEN {lista_moneda} END AS moneda,
               CASE WHEN csi_s.promedio_usd IS NOT NULL THEN '{FUENTE_COSTO_SI}'
                    WHEN csi_pe.costo > 0 THEN '{FUENTE_LISTA}' END AS fuente,
               CASE WHEN csi_s.promedio_usd IS NOT NULL THEN csi_s.fecha END AS desde
        FROM csi_necesarios csi_n
        LEFT JOIN (
            SELECT DISTINCT ON (csi_p.item_id) csi_p.item_id, csi_p.promedio_usd, csi_p.moneda, csi_p.fecha
            FROM costo_si_pasos csi_p WHERE csi_p.item_id IN (SELECT item_id FROM csi_necesarios)
            ORDER BY csi_p.item_id, csi_p.fecha DESC, csi_p.orden DESC
        ) csi_s ON csi_s.item_id = csi_n.item_id
        LEFT JOIN productos_erp csi_pe ON csi_pe.item_id = csi_n.item_id"""
    ars = "CASE WHEN csi_b.moneda = 'ARS' THEN csi_b.costo ELSE csi_b.costo * csi_fx.tc END"
    return f"""
    WITH RECURSIVE csi_q AS (SELECT DISTINCT csi_i.item_id FROM ({ids}) csi_i WHERE csi_i.item_id IS NOT NULL),
    -- every id with a bill of materials, once: the combos asked for, and the nested ones the walk goes into
    csi_con_bom AS MATERIALIZED (SELECT DISTINCT csi_x.combo_item_id AS item_id FROM combo_componentes csi_x),
    -- the ids with parts (a hash join): combos and PCs alike (L22)
    csi_combo AS MATERIALIZED (
        SELECT csi_q.item_id FROM csi_q WHERE csi_q.item_id IN (SELECT item_id FROM csi_con_bom)
    ),
    {_ARBOL} AS ({_arbol("SELECT item_id FROM csi_combo", con_bom="csi_con_bom")}),
    csi_hojas AS (
        SELECT csi_at.raiz, csi_at.componente_item_id, csi_at.cantidad, {_CORTE} AS corte FROM csi_at
        WHERE csi_at.hoja OR {_CORTE}
    ),
    -- the ids whose own cost is read; a Servicios item has none (`sql_es_servicio`): it, or a combo of it, is unknown
    csi_necesarios AS (
        SELECT csi_t.item_id FROM (
            SELECT csi_q.item_id FROM csi_q WHERE csi_q.item_id NOT IN (SELECT item_id FROM csi_combo)
            UNION
            SELECT csi_h.componente_item_id FROM csi_hojas csi_h
        ) csi_t
        WHERE NOT {sql_es_servicio("csi_t.item_id")}
    ),
    csi_propio AS ({propio}),
    -- a combo component with no `productos_erp` row: GBP's list cost (`_lista_gbp`)
    csi_gbp AS (
        SELECT DISTINCT ON (csi_gl.item_id) csi_gl.item_id, csi_gl.coslis_price::numeric AS costo,
               CASE WHEN COALESCE(csi_gl.curr_id, 1) = 1 THEN 'ARS' ELSE 'USD' END AS moneda
        FROM tb_item_cost_list csi_gl
        WHERE csi_gl.coslis_id = 1
          AND csi_gl.item_id IN (SELECT csi_h.componente_item_id FROM csi_hojas csi_h)
          AND NOT EXISTS (SELECT 1 FROM productos_erp csi_pg WHERE csi_pg.item_id = csi_gl.item_id)
        ORDER BY csi_gl.item_id, csi_gl.comp_id
    ),
    csi_componente AS (
        SELECT csi_o.item_id,
               CASE WHEN csi_o.costo IS NOT NULL THEN csi_o.costo WHEN csi_g.costo > 0 THEN csi_g.costo END AS costo,
               CASE WHEN csi_o.costo IS NOT NULL THEN csi_o.moneda WHEN csi_g.costo > 0 THEN csi_g.moneda END AS moneda,
               CASE WHEN csi_o.costo IS NOT NULL THEN csi_o.fuente WHEN csi_g.costo > 0 THEN '{FUENTE_LISTA}' END
                   AS fuente
        FROM csi_propio csi_o LEFT JOIN csi_gbp csi_g ON csi_g.item_id = csi_o.item_id
    ),
    csi_fx AS ({tc}),
    csi_r AS (
        SELECT csi_q.item_id, csi_o.costo, csi_o.moneda, csi_o.fuente, csi_o.desde
        FROM csi_q JOIN csi_propio csi_o ON csi_o.item_id = csi_q.item_id
        WHERE csi_q.item_id NOT IN (SELECT item_id FROM csi_combo)
        UNION ALL
        SELECT csi_cc.raiz,
               CASE WHEN count(DISTINCT csi_b.moneda) = 1 THEN round(sum(csi_cc.cantidad * csi_b.costo), 5)
                    ELSE round(sum(csi_cc.cantidad * {ars}), 5) END,
               CASE WHEN count(DISTINCT csi_b.moneda) = 1 THEN min(csi_b.moneda) ELSE 'ARS' END,
               CASE WHEN bool_and(csi_b.fuente = '{FUENTE_COSTO_SI}') THEN '{FUENTE_COSTO_SI}' ELSE '{FUENTE_LISTA}' END,
               NULL::date
        FROM csi_hojas csi_cc
        CROSS JOIN csi_fx
        LEFT JOIN csi_componente csi_b ON csi_b.item_id = csi_cc.componente_item_id
        GROUP BY csi_cc.raiz, csi_fx.tc
        HAVING count(*) > 0 AND count(csi_b.costo) = count(*) AND NOT bool_or(csi_cc.corte)
           AND (count(DISTINCT csi_b.moneda) = 1 OR csi_fx.tc IS NOT NULL)
    )
    SELECT csi_q.item_id,
           csi_r.costo AS costo_si_costo, csi_r.moneda AS costo_si_moneda, csi_r.fuente AS costo_si_fuente,
           csi_r.desde AS costo_si_desde,
           CASE WHEN csi_r.moneda = 'USD' THEN csi_fx.tc END AS costo_si_tipo_cambio,
           CASE WHEN csi_r.moneda = 'ARS' THEN csi_r.costo WHEN csi_fx.tc IS NOT NULL THEN csi_r.costo * csi_fx.tc END AS costo_si_ars,
           CASE WHEN csi_r.moneda = 'USD' THEN csi_fx.tc_fecha END AS costo_si_tipo_cambio_fecha
    FROM csi_q CROSS JOIN csi_fx LEFT JOIN csi_r ON csi_r.item_id = csi_q.item_id"""
