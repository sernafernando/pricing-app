"""The ventas por fuera / Tienda Nube readers leave out a GBP document flagged as gone from GBP (live-GBP study §7.2).

`sync_commercial_transactions_guid` sets `tb_commercial_transactions.borrado_en_gbp_at` on a sale document GBP no
longer returns (deleted or redone there) and clears it when GBP returns it again. The row is never deleted (owner,
§7.8), so every reader adds one of these conditions:

- `documento_presente(ct)`: a query that joins the GBP header (the crons, the live listings);
- `metrica_presente(fila)`: a query over stored metric rows (`ventas_fuera_ml_metricas`): the rows already written for
  a flagged document stay as they are and are hidden while the flag is set (the partial index `ix_tct_borrado_en_gbp`
  keeps that lookup to the few flagged documents).
"""

from __future__ import annotations


def documento_presente(ct: str = "tct") -> str:
    """SQL condition: the GBP header aliased `ct` is not flagged as gone from GBP."""
    return f"{ct}.borrado_en_gbp_at IS NULL"


def metrica_presente(fila: str) -> str:
    """SQL condition: the metric row `fila` (its table alias, or the table name when unaliased) is not of a document
    flagged as gone from GBP."""
    return (
        "NOT EXISTS (SELECT 1 FROM tb_commercial_transactions borrado_gbp"
        f" WHERE borrado_gbp.ct_transaction = {fila}.ct_transaction AND borrado_gbp.borrado_en_gbp_at IS NOT NULL)"
    )
