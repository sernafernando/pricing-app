"""The seller a por fuera operation counts under in Métricas and the operations list (incident 11/12, A4): ONE seller
per GBP salesman, whatever name each source prints.

- A GBP operation carries its seller's id (`sm_id`): it counts under that salesman.
- A PDF operation stores the name GBP printed, cut to 12 characters ("Agustina Mon"): it counts under the company-1
  salesman whose name starts with it and no other's (case aside, the rule `visibilidad.vendedores_propios` uses).
  The stored text never changes; with no such salesman it counts under its own text.
- Either way the seller shows as GBP's current name of that salesman (`tb_salesman.sm_name`).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, func, select

from app.models.tb_salesman import TBSalesman

# GBP's company whose salesmen are ours (`visibilidad.EMPRESA_VENDEDORES`).
EMPRESA_VENDEDORES = 1


def _por_prefijo(op: Any) -> Any:
    """`vendedor`, `sm_id`: each stored seller name of a PDF operation that starts exactly one company-1 salesman's
    name."""
    s = TBSalesman.__table__.alias("vf_sm_todos")
    guardados = select(op.c.vendedor.label("vendedor")).where(op.c.sm_id.is_(None)).distinct().subquery("vf_guardados")
    clave = func.lower(func.trim(guardados.c.vendedor))
    nombre = func.lower(func.trim(s.c.sm_name))
    return (
        select(guardados.c.vendedor, func.min(s.c.sm_id).label("sm_id"))
        .select_from(
            guardados.join(
                s,
                and_(
                    s.c.comp_id == EMPRESA_VENDEDORES,
                    func.length(clave) > 0,
                    func.substr(nombre, 1, func.length(clave)) == clave,
                ),
            )
        )
        .group_by(guardados.c.vendedor)
        .having(func.count() == 1)
        .subquery("vf_vendedor_prefijo")
    )


def con_vendedor(desde: Any, op: Any) -> tuple[Any, Any]:
    """`desde` (a FROM holding the operations table or alias `op`) joined with what names its seller, and the seller
    expression: the GBP name of the operation's salesman (by `sm_id`, else by its printed name), else the stored text.
    Outer joins on unique keys: never more rows."""
    prefijo = _por_prefijo(op)
    por_id = TBSalesman.__table__.alias("vf_sm_id")
    por_nombre = TBSalesman.__table__.alias("vf_sm_nombre")
    desde = (
        desde.outerjoin(por_id, and_(por_id.c.comp_id == EMPRESA_VENDEDORES, por_id.c.sm_id == op.c.sm_id))
        .outerjoin(prefijo, and_(op.c.sm_id.is_(None), prefijo.c.vendedor == op.c.vendedor))
        .outerjoin(por_nombre, and_(por_nombre.c.comp_id == EMPRESA_VENDEDORES, por_nombre.c.sm_id == prefijo.c.sm_id))
    )
    return desde, func.coalesce(
        func.nullif(func.trim(por_id.c.sm_name), ""), func.nullif(func.trim(por_nombre.c.sm_name), ""), op.c.vendedor
    )
