"""What figures of Ventas por fuera a user may see (metricas-vendedor-scope S3, owner L3: "el problema es diferenciar
ganancia con mark up"): ganancia ($) and markup (%) strictly apart, each enforced on the backend and applied the same way to the screen,
the CSV and the MCP tools (they call the API as the user).

`ver_costo`, `ver_ganancia`, `ver_markup`: each its own figures (`CLAVES`). Holding any of them computes the profit
figures (`ml_metricas._can_see_margin`); the ones of the permissions the user lacks are blanked here, in ONE place, at
any depth of the answer (`ocultar`), never left to the screen. On canal=todo that blanks the ML half's figures too:
its totals mix both channels.

`ventas_fuera.ver_ganancia` is the existing code: it stops covering cost and markup, which the migration
`20270103_ventas_fuera_visibilidad` grants apart to whoever holds it (the profit view is kept; the cost the
operations list showed to anyone with `ver_metricas_pdf` now needs `ver_costo`). There is no "margen" permission
(owner L3): Total Gauss IS the ganancia $; the cost being derivable from the sale and the markup is accepted (owner Q2).

Whose sales (S2, `alcance_vendedor`): without `ventas_fuera.ver_todos_vendedores` a user sees only the documents of
their own GBP seller (`usuarios.sm_id`, company 1 `tb_salesman`), and nothing without one. Documents store the seller
as GBP prints it, cut to 12 characters: a stored name is the user's when it starts their seller's name and no other
seller's (case aside; fail closed on a tie)."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Callable, FrozenSet, Iterable, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tb_salesman import TBSalesman
from app.models.venta_fuera_pdf import VentaFueraOperacion

PERMISO_COSTO = "ventas_fuera.ver_costo"
PERMISO_GANANCIA = "ventas_fuera.ver_ganancia"
PERMISO_MARKUP = "ventas_fuera.ver_markup"
PERMISO_TODOS_VENDEDORES = "ventas_fuera.ver_todos_vendedores"
SIN_VENDEDOR = "Tu usuario no tiene un vendedor de GBP vinculado (Admin > Usuarios)"
# GBP's company whose sellers are ours (usuarios.sm_id).
EMPRESA_VENDEDORES = 1


class SinVendedor(Exception):
    """The user may see only their own sales and has no GBP seller linked: they see nothing."""


# The answer keys of each figure, on the Métricas board (rows, KPIs, "Por vendedor", "Clientes", group nodes) and on
# the PDF operations (listado, /operaciones). Only numbers are blanked: `kpis.fuera.otro_costo.costo` is the NAME of
# the cost basis and stays.
CLAVES = {
    # `costo_unitario`: a line's manual cost (its `override`).
    PERMISO_COSTO: frozenset(
        {"costo", "costo_si", "tp_cost", "precio_costo", "precio_costo_pp", "precio_costo_pdf", "costo_unitario"}
    ),
    # Total Gauss ($), with sell out ("c/ SO") and TP; `margin` (kpis.por_canal, otro_costo) is that $ too.
    PERMISO_GANANCIA: frozenset(
        {
            "total_gauss",
            "total_gauss_sell",
            "sell_out",
            "sell_out_ars",
            "sell_out_usd",
            "total_tp",
            "margin",
            "cupon_aportes",
            "cupon_costo",
            "a_cargo_nuestro",
            "total_gauss_delta_pct",
        }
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
# The same figures under the old por fuera dashboard's names (/ventas-fuera-ml, /rentabilidad-fuera): each answer of
# that screen is blanked with these. `offset_total` and `desglose_offsets` are the brands' agreements added to the
# ganancia $, so they go with it.
CLAVES_DASHBOARD = {
    PERMISO_COSTO: frozenset({"costo_unitario", "costo_pesos_sin_iva", "costo_total"}),
    PERMISO_GANANCIA: frozenset(
        {"ganancia", "ganancia_total", "ganancia_con_offset", "offset_total", "desglose_offsets"}
    ),
    PERMISO_MARKUP: frozenset({"markup", "markup_promedio", "markup_porcentaje", "markup_con_offset"}),
}
# The board CSV columns of each figure (the only costs of the CSV are the TP ones, with "Costos TP"). "Sell out pendientes" goes with the sell out.
# On the answers, `sell_out_pendientes` / `sell_out_estimado` stay: a count and a flag, no amount.
COLUMNAS_CSV = {
    PERMISO_COSTO: frozenset(
        {
            "Costo TP unit.",
            "Moneda costo TP unit.",
            "Origen costo TP unit.",
            "Costo TP del período",
            "Unidades tienda TP",
        }
    ),
    PERMISO_GANANCIA: frozenset(
        {
            "Total Gauss",
            "Total TP",
            "Sell out",
            "Sell out pendientes",
            "Total Gauss c/ SO",
            "Total Gauss c/ SO y cupones",
        }
    ),
    PERMISO_MARKUP: frozenset(
        {"Markup %", "Markup anterior %", "Variación pp", "Markup c/ SO %", "Markup c/ SO y cupones %"}
    ),
}
# The board sorts of each figure, and the "margen_cayendo" alert (the markup falling).
SORTS = {
    # `ads_cost`: "restar publicidad" moves Total Gauss (and it is one of `board.MARGIN_SORTS`).
    PERMISO_GANANCIA: frozenset(
        {"total_gauss", "total_tp", "sell_out", "total_gauss_sell", "ads_cost", "total_gauss_cupones"}
    ),
    PERMISO_MARKUP: frozenset({"markup", "markup_delta", "markup_sell", "markup_cupones"}),
}
ALERTA_MARKUP = "margen_cayendo"
FIGURAS = (PERMISO_COSTO, PERMISO_GANANCIA, PERMISO_MARKUP)


def faltantes(tiene: Callable[[str], bool]) -> FrozenSet[str]:
    """The figure permissions (`FIGURAS`) the user lacks; `tiene` answers one code."""
    return frozenset(codigo for codigo in FIGURAS if not tiene(codigo))


def claves(faltan: Iterable[str]) -> FrozenSet[str]:
    return frozenset(clave for codigo in faltan for clave in CLAVES.get(codigo, ()))


def claves_dashboard(faltan: Iterable[str]) -> FrozenSet[str]:
    return frozenset(clave for codigo in faltan for clave in CLAVES_DASHBOARD.get(codigo, ()))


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


def vendedores_propios(db: Session, sm_id: int) -> Tuple[str, ...]:
    """The stored seller names (`ventas_fuera_operaciones.vendedor`) that are the seller `sm_id`'s: each starts
    their company-1 name and no other seller's (case aside). Empty for an unknown seller."""
    nombres = {
        row.sm_id: (row.sm_name or "").strip().lower()
        for row in db.execute(
            select(TBSalesman.sm_id, TBSalesman.sm_name).where(TBSalesman.comp_id == EMPRESA_VENDEDORES)
        )
    }
    if sm_id not in nombres:
        return ()
    guardados = db.execute(select(VentaFueraOperacion.vendedor).distinct()).scalars()
    propios = []
    for guardado in guardados:
        clave = (guardado or "").strip().lower()
        if clave and [i for i, nombre in nombres.items() if nombre.startswith(clave)] == [sm_id]:
            propios.append(guardado)
    return tuple(sorted(propios))


def sm_id_alcance(user: Any, tiene: Callable[[str], bool]) -> Optional[int]:
    """The GBP seller (`sm_id`) whose sales the user may see where rows carry it (the old por fuera dashboard): None
    (every seller) with `PERMISO_TODOS_VENDEDORES`, their own otherwise. `SinVendedor` without a linked seller."""
    if tiene(PERMISO_TODOS_VENDEDORES):
        return None
    sm_id = getattr(user, "sm_id", None)
    if sm_id is None:
        raise SinVendedor(SIN_VENDEDOR)
    return sm_id


def alcance_vendedor(db: Session, user: Any, tiene: Callable[[str], bool]) -> Optional[Tuple[str, ...]]:
    """The stored seller names the user may see (S2): None (every seller) with `PERMISO_TODOS_VENDEDORES`, their
    own otherwise (`vendedores_propios`, maybe none: nothing is shown). `SinVendedor` without a linked seller."""
    sm_id = sm_id_alcance(user, tiene)
    return None if sm_id is None else vendedores_propios(db, sm_id)
