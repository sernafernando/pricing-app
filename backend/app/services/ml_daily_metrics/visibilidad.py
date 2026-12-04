"""What figures of Ventas por fuera a user may see (metricas-vendedor-scope S3, owner L3: "el problema es diferenciar
ganancia con mark up"): ganancia ($) and markup (%) strictly apart, each enforced on the backend and applied the same way to the screen,
the CSV and the MCP tools (they call the API as the user).

`ver_costo`, `ver_ganancia`, `ver_markup`: each its own figures (`CLAVES`). Holding any of them computes the profit
figures (`ml_metricas._can_see_margin`); the ones of the permissions the user lacks are blanked here, in ONE place, at
any depth of the answer (`ocultar`), never left to the screen. On canal=todo that blanks the ML half's figures too:
its totals mix both channels.

`ventas_fuera.ver_ganancia` is the existing code: it stops covering cost and markup, which the migration
`20270103_ventas_fuera_visibilidad` grants apart to whoever holds it (the profit view is kept; the cost the
operations list showed to anyone with `ver_metricas_pdf` now needs `ver_costo`). "See every
salesperson" comes with the seller scope (S2). There is no "margen" permission (owner L3): Total Gauss IS the ganancia
$; the cost being derivable from the sale and the markup is accepted (owner Q2)."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Callable, FrozenSet, Iterable

PERMISO_COSTO = "ventas_fuera.ver_costo"
PERMISO_GANANCIA = "ventas_fuera.ver_ganancia"
PERMISO_MARKUP = "ventas_fuera.ver_markup"

# The answer keys of each figure, on the Métricas board (rows, KPIs, "Por vendedor", "Clientes", group nodes) and on
# the PDF operations (listado, /operaciones). Only numbers are blanked: `kpis.fuera.otro_costo.costo` is the NAME of
# the cost basis and stays.
CLAVES = {
    # `costo_unitario`: a line's manual cost (its `override`).
    PERMISO_COSTO: frozenset(
        {"costo", "costo_si", "precio_costo", "precio_costo_pp", "precio_costo_pdf", "costo_unitario"}
    ),
    # Total Gauss ($), with sell out ("c/ SO") and TP; `margin` (kpis.por_canal, otro_costo) is that $ too.
    PERMISO_GANANCIA: frozenset(
        {"total_gauss", "total_gauss_sell", "sell_out", "sell_out_ars", "sell_out_usd", "total_tp", "margin"}
    ),
    PERMISO_MARKUP: frozenset(
        {
            "markup",
            "markup_pct",
            "markup_prev_pct",
            "markup_delta_pp",
            "markup_min_90d",
            "markup_max_90d",
            "series_markup_90d",
            "markup_sell",
        }
    ),
}
# The board CSV columns of each figure (the CSV has no cost column). "Sell out pendientes" goes with the sell out.
# On the answers, `sell_out_pendientes` / `sell_out_estimado` stay: a count and a flag, no amount.
COLUMNAS_CSV = {
    PERMISO_GANANCIA: frozenset({"Total Gauss", "Total TP", "Sell out", "Sell out pendientes", "Total Gauss c/ SO"}),
    PERMISO_MARKUP: frozenset({"Markup %", "Markup anterior %", "Variación pp", "Markup c/ SO %"}),
}
# The board sorts of each figure, and the "margen_cayendo" alert (the markup falling).
SORTS = {
    # `ads_cost`: "restar publicidad" moves Total Gauss (and it is one of `board.MARGIN_SORTS`).
    PERMISO_GANANCIA: frozenset({"total_gauss", "total_tp", "sell_out", "total_gauss_sell", "ads_cost"}),
    PERMISO_MARKUP: frozenset({"markup", "markup_delta", "markup_sell"}),
}
ALERTA_MARKUP = "margen_cayendo"
FIGURAS = (PERMISO_COSTO, PERMISO_GANANCIA, PERMISO_MARKUP)


def faltantes(tiene: Callable[[str], bool]) -> FrozenSet[str]:
    """The figure permissions (`FIGURAS`) the user lacks; `tiene` answers one code."""
    return frozenset(codigo for codigo in FIGURAS if not tiene(codigo))


def claves(faltan: Iterable[str]) -> FrozenSet[str]:
    return frozenset(clave for codigo in faltan for clave in CLAVES.get(codigo, ()))


def columnas_csv(faltan: Iterable[str]) -> FrozenSet[str]:
    return frozenset(nombre for codigo in faltan for nombre in COLUMNAS_CSV.get(codigo, ()))


def sort_prohibido(faltan: Iterable[str], sort: str, alertas: Iterable[str]) -> str | None:
    """The permission a sort by `sort` or the `alertas` filter needs and the user lacks (None when allowed)."""
    for codigo in faltan:
        if sort in SORTS.get(codigo, ()) or (codigo == PERMISO_MARKUP and ALERTA_MARKUP in alertas):
            return codigo
    return None


def _es_numero(texto: str) -> bool:
    """A JSON answer writes a Decimal as text ("1600.00"): that text is a number too."""
    try:
        Decimal(texto)
    except InvalidOperation:
        return False
    return True


def _vaciar(value: Any) -> Any:
    """A hidden figure: its numbers blank (a nested figure or a series keeps its shape, its numbers blank). Other
    texts and flags are kept: `otro_costo.costo` is the basis NAME ("costo_d")."""
    if isinstance(value, dict):
        return {key: _vaciar(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_vaciar(item) for item in value]
    if isinstance(value, bool) or value is None or (isinstance(value, str) and not _es_numero(value)):
        return value
    return None


def ocultar(value: Any, ocultas: FrozenSet[str]) -> Any:
    """`value` (a JSON answer) with every key in `ocultas` blanked (`_vaciar`), at any depth."""
    if not ocultas:
        return value
    if isinstance(value, dict):
        return {key: _vaciar(item) if key in ocultas else ocultar(item, ocultas) for key, item in value.items()}
    if isinstance(value, list):
        return [ocultar(item, ocultas) for item in value]
    return value
