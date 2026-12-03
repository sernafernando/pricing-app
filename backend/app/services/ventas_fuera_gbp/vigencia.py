"""Where a por fuera operation comes from (live-GBP study §10 slice 3, owner L0212-gbp-9 d: the PDF "queda para
control").

From `VIVO_DESDE` on, ventas por fuera come live from GBP (`operaciones`, origen 'gbp'). A PDF upload never replaces
nor duplicates a GBP operation (`ventas_fuera_pdf.carga`), and the backfill (`app/scripts/cargar_ventas_fuera_gbp.py`)
retires the PDF operations of those dates that GBP does not hold (outside the por fuera scope, owner a).
"""

from __future__ import annotations

from datetime import date

ORIGEN_GBP, ORIGEN_PDF = "gbp", "pdf"
# The only company GBP loads live (comp_id 1); another company's PDF loads as always.
EMPRESA_GBP = "GRUPO GAUSS SRL"
# Owner L0212-gbp-9 e: the live data starts in October 2026 (backfill from 2026-10-01).
VIVO_DESDE = date(2026, 10, 1)
