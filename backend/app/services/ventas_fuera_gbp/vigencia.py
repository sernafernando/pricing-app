"""Where a por fuera operation comes from, and which operations Métricas count (live-GBP study §10 slice 3; incident
11/12, owner: "GBP = metrics; PDF = control report").

From `VIVO_DESDE` on, ventas por fuera come from GBP (`operaciones`, origen 'gbp'): only those count in Métricas, the
operations list, offsets and sell in / sell out. A PDF upload of those dates is stored as a control and compared with
GBP document by document (`control`), never counted. Before `VIVO_DESDE` the PDF operations count as always. THE rule
is `cuenta_en_metricas` (SQLAlchemy) / `cuenta_en_metricas_sql` (raw SQL): every metrics reader uses one of them.

A document's identity is `(tipo, letra, punto_venta, numero)` (`clave_documento`): the empresa label never splits a
document (owner: "same invoice numbers, order by order, under 2 different empresas -> everything doubled").
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import and_, or_

ORIGEN_GBP, ORIGEN_PDF = "gbp", "pdf"
# The company GBP loads live (comp_id 1), as its operations store it: a label only, never part of the identity.
EMPRESA_GBP = "GRUPO GAUSS SRL"
# Owner L0212-gbp-9 e: the live data starts in October 2026 (backfill from 2026-10-01).
VIVO_DESDE = date(2026, 10, 1)


def clave_documento(op: Any) -> tuple:
    """The identity of a document (an operation, a parsed PDF document or a GBP one): no empresa."""
    return (op.tipo, op.letra, op.punto_venta, op.numero)


def cuenta(origen: str, fecha: date) -> bool:
    """Whether an operation of `origen` dated `fecha` counts in metrics (the Python side of `cuenta_en_metricas`)."""
    return (origen == ORIGEN_GBP) == (fecha >= VIVO_DESDE)


def cuenta_en_metricas(origen: Any, fecha: Any) -> Any:
    """SQL: an operation (its `origen` and `fecha` columns) counts in metrics: a GBP one from `VIVO_DESDE` on, a PDF one
    before it. A PDF operation from `VIVO_DESDE` on is a control only."""
    return or_(
        and_(origen == ORIGEN_GBP, fecha >= VIVO_DESDE),
        and_(origen == ORIGEN_PDF, fecha < VIVO_DESDE),
    )


def cuenta_en_metricas_sql(alias: str) -> str:
    """`cuenta_en_metricas` as raw SQL over the operations table aliased `alias`."""
    desde = VIVO_DESDE.isoformat()
    return (
        f"(({alias}.origen = '{ORIGEN_GBP}' AND {alias}.fecha >= '{desde}')"
        f" OR ({alias}.origen = '{ORIGEN_PDF}' AND {alias}.fecha < '{desde}'))"
    )
