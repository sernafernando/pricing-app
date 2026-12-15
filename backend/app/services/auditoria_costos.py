"""Cost masking for the web audit screens (handoffs/auditoria-costos-web-bug-tarea.md).

An audit row's values can carry a sale's real cost (`VENTA_COSTO_EDITADO`: `costo_unitario`, `costo_total`) and what a
cost can be worked back from next to a price (markup, margin, profit). Without `productos.ver_costos` those keys are
dropped at any depth; the row itself (who, when, what kind of change) and its other values stay.

Same key rules as the MCP's `drop_costs` / `drop_margins` (`app/mcp/tools.py`, #2728): dedupe once both are on main.
"""

import re
from typing import Any

from sqlalchemy.orm import Session

from app.models.usuario import Usuario
from app.services.permisos_service import PermisosService

VER_COSTOS = "productos.ver_costos"

_COST_KEY = re.compile(r"(^|_)costos?(_|$)")
_MARGIN_KEY = re.compile(r"(^|_)(markups?|margen|margenes|ganancias?)(_|$)")


def _hidden(key: Any) -> bool:
    name = str(key).lower()
    return bool(_COST_KEY.search(name) or _MARGIN_KEY.search(name))


def sin_costos(value: Any) -> Any:
    """`value` without its cost, markup, margin and profit keys, at any nesting level (dicts inside lists too)."""
    if isinstance(value, dict):
        return {k: sin_costos(v) for k, v in value.items() if not _hidden(k)}
    if isinstance(value, list):
        return [sin_costos(v) for v in value]
    return value


def ve_costos(db: Session, usuario: Usuario) -> bool:
    """Whether `usuario` may see the cost values of the audit."""
    return PermisosService(db).tiene_permiso(usuario, VER_COSTOS)


def valores_visibles(valores: Any, ver_costos: bool) -> Any:
    """An audit row's `valores_anteriores` / `valores_nuevos` as this caller may see them."""
    return valores if ver_costos else sin_costos(valores)
