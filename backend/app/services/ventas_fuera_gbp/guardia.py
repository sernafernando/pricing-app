"""Post-write guard of the por fuera metrics (live-GBP study §8.3): after writing, each document's rows in
`ventas_fuera_ml_metricas` must add up to the own qty x price of its eligible GBP lines (`lineas.monto_por_documento`,
tolerance 0.05 plus half a cent per written row: rows are stored rounded to 2 decimals, the lines keep 4). A document that does not is reported, and all its rows get `agregado_no_cuadra_at`, so the readers
leave it out. It is unflagged when it adds up again. Nothing is deleted: not the rows and never the GBP copies.

The comparison is with the lines, not with the GBP header: the header rounds the price to 2 decimals and the lines
keep 4 (prod ct 944462: 15 x 42961.983972 = 644429.76 vs header 644429.70).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

TOLERANCIA = Decimal("0.05")
REDONDEO_POR_FILA = Decimal("0.005")


@dataclass(frozen=True)
class Descuadre:
    ct_transaction: int
    esperado: Decimal
    escrito: Decimal


def descuadres(
    esperado: Mapping[int, Decimal], escrito: Mapping[int, Decimal], filas: Optional[Mapping[int, int]] = None
) -> list[Descuadre]:
    """The documents of `esperado` whose written sum (0 when nothing was written) is off by more than the tolerance:
    0.05 plus the rounding of each written row (`filas`: rows written per document)."""
    filas = filas or {}
    salida = []
    for ct in sorted(esperado):
        suma = escrito.get(ct, Decimal(0))
        if abs(suma - esperado[ct]) > TOLERANCIA + REDONDEO_POR_FILA * filas.get(ct, 0):
            salida.append(Descuadre(ct, esperado[ct], suma))
    return salida


def verificar_documentos(db: Session, esperado: Mapping[int, Decimal]) -> list[Descuadre]:
    """Compare, flag and unflag the documents of `esperado` (not committed: the caller commits with its writes)."""
    if not esperado:
        return []
    cts = sorted(esperado)
    escrito: dict[int, Decimal] = {}
    filas: dict[int, int] = {}
    for ct, suma, n in db.execute(
        text(
            "SELECT ct_transaction, COALESCE(SUM(monto_total), 0), COUNT(*) FROM ventas_fuera_ml_metricas"
            " WHERE ct_transaction = ANY(:cts) GROUP BY ct_transaction"
        ),
        {"cts": cts},
    ):
        escrito[ct], filas[ct] = Decimal(suma), n
    malos = descuadres(esperado, escrito, filas)
    marcar = [d.ct_transaction for d in malos]
    db.execute(
        text(
            "UPDATE ventas_fuera_ml_metricas SET agregado_no_cuadra_at = now()"
            " WHERE ct_transaction = ANY(:cts) AND agregado_no_cuadra_at IS NULL"
        ),
        {"cts": marcar},
    )
    db.execute(
        text(
            "UPDATE ventas_fuera_ml_metricas SET agregado_no_cuadra_at = NULL"
            " WHERE ct_transaction = ANY(:cts) AND NOT (ct_transaction = ANY(:marcar))"
            " AND agregado_no_cuadra_at IS NOT NULL"
        ),
        {"cts": cts, "marcar": marcar},
    )
    for d in malos:
        logger.warning(
            "ventas_fuera_ml: rows of transaction %s do not add up: expected %s, written %s (flagged, left out)",
            d.ct_transaction,
            d.esperado,
            d.escrito,
        )
    return malos
