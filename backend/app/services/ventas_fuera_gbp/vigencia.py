"""Which por fuera operations count (live-GBP study §10 slice 3, owner L0212-gbp-9 d: the PDF "queda para control").

From `VIVO_DESDE` on, ventas por fuera come live from GBP (`operaciones`, origen 'gbp'); an operation a PDF upload
created for those dates is control only and no reader counts it. Before that date the PDF operations stay as they are.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import or_

ORIGEN_GBP, ORIGEN_PDF = "gbp", "pdf"
# Owner L0212-gbp-9 e: the live data starts in October 2026 (backfill from 2026-10-01).
VIVO_DESDE = date(2026, 10, 1)


def operacion_contable(op: Any) -> Any:
    """SQL condition on a `ventas_fuera_operaciones` table or alias `op`: the operation counts (GBP origin, or a PDF one
    dated before `VIVO_DESDE`)."""
    columnas = op.c if hasattr(op, "c") else op
    return or_(columnas.origen == ORIGEN_GBP, columnas.fecha < VIVO_DESDE)
