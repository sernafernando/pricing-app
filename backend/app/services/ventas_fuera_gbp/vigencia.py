"""Where a por fuera operation comes from, and which operations Métricas count (live-GBP study §10 slice 3; incident
11/12, owner: "GBP = metrics; PDF = control report").

The switch to GBP is atomic with the backfill (owner: "Not acceptable that oct-dic goes empty between deploy and
--aplicar. Make the switch atomic with --aplicar"). THE marker is an applied, not restored backup row
(`ventas_fuera_gbp_respaldos`): `cargar_ventas_fuera_gbp.py --aplicar` writes it in the same transaction as the GBP load
and `--restaurar` clears it (`restaurado_at`) in the same transaction as the removal. Its `desde` is "GBP desde" (D):

- no marker: every operation counts, exactly as before this change (a deploy alone changes nothing visible);
- marker D: GBP operations count from D on, PDF operations before D; a PDF operation from D on is a control only,
  compared with GBP document by document (`control`).

The rule is `cuenta_en_metricas` (SQLAlchemy) / `cuenta_en_metricas_sql` (raw SQL): both read the marker at query
time, and every metrics reader (board, list, VentasPdf, offsets, sell in / sell out) uses one of them.

A document's identity is `(tipo, letra, punto_venta, numero)` (`clave_documento`): the empresa label never splits a
document (owner: "same invoice numbers, order by order, under 2 different empresas -> everything doubled").
"""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.venta_fuera_pdf import VentaFueraGbpRespaldo

ORIGEN_GBP, ORIGEN_PDF = "gbp", "pdf"
# The company GBP loads live (comp_id 1), as its operations store it: a label only, never part of the identity.
EMPRESA_GBP = "GRUPO GAUSS SRL"
# Owner L0212-gbp-9 e: the live data starts in October 2026: the backfill's default start and the live window's floor.
# Metrics do NOT switch on this date: they switch on the marker `--aplicar` writes (`gbp_desde`).
VIVO_DESDE = date(2026, 10, 1)


def clave_documento(op: Any) -> tuple:
    """The identity of a document (an operation, a parsed PDF document or a GBP one): no empresa."""
    return (op.tipo, op.letra, op.punto_venta, op.numero)


def _marcador() -> Any:
    """SQL scalar: "GBP desde", the start of the earliest applied, not restored backup; NULL without one."""
    return (
        select(func.min(VentaFueraGbpRespaldo.desde))
        .where(VentaFueraGbpRespaldo.aplicado_at.isnot(None), VentaFueraGbpRespaldo.restaurado_at.is_(None))
        .scalar_subquery()
    )


def gbp_desde(db: Session) -> Optional[date]:
    """The marker's date: from it on metrics count GBP operations (None: not switched, every operation counts)."""
    return db.scalar(select(_marcador()))


def cuenta(origen: str, fecha: date, desde: Optional[date]) -> bool:
    """Python side of `cuenta_en_metricas` for a marker `desde` (`gbp_desde`)."""
    return desde is None or (origen == ORIGEN_GBP) == (fecha >= desde)


def cuenta_en_metricas(origen: Any, fecha: Any) -> Any:
    """SQL: an operation (its `origen` and `fecha` columns) counts in metrics. Without the marker every operation counts
    (as before the switch); with marker D (`gbp_desde`) a GBP one from D on and a PDF one before D.

    Every empresa label switches at once, on purpose. Owner decision (incident 11/12), verbatim: "GBP is the source for
    the whole period ... (every empresa label, incl. carga 4 'Pastoriza')"; on prod every PDF empresa label is comp 1.
    The backfill's dry-run prints per empresa what stops counting."""
    marcador = _marcador()
    return or_(
        marcador.is_(None),
        and_(origen == ORIGEN_GBP, fecha >= marcador),
        and_(origen == ORIGEN_PDF, fecha < marcador),
    )


_MARCADOR_SQL = "(SELECT min(r.desde) FROM ventas_fuera_gbp_respaldos r WHERE r.aplicado_at IS NOT NULL AND r.restaurado_at IS NULL)"


def cuenta_en_metricas_sql(alias: str) -> str:
    """`cuenta_en_metricas` as raw SQL over the operations table aliased `alias`; the marker is a subquery, read when
    the query runs (never a Python constant), so a statement built at import follows `--aplicar` / `--restaurar`."""
    return (
        f"({_MARCADOR_SQL} IS NULL"
        f" OR ({alias}.origen = '{ORIGEN_GBP}' AND {alias}.fecha >= {_MARCADOR_SQL})"
        f" OR ({alias}.origen = '{ORIGEN_PDF}' AND {alias}.fecha < {_MARCADOR_SQL}))"
    )
