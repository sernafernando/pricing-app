"""Headers of GBP documents whose lines reached the mirror without them.

The header syncs read GBP by document date (`sync_commercial_transactions_guid --days 7`, the incremental from the
1st of the month), while the lines come by id (`sync_item_transactions_incremental`). An invoice dated weeks back but
loaded today (JUKEBOX 00275761: dated November, loaded 16/12 16:05:10) gets its lines and never its header. Without
it the purchase is out of the costo SI average (`costo_si.fuentes` joins the header) and GBP's list 1 rewrite at its
load looks like a manual change (the header's `ct_cd` and `user_id` are what tell it apart), so the costo SI resets.

This step lists those documents and asks GBP for each one by `ctTransaction`, so a header lands whatever its date.
Inserting it fires `costo_si_erp_ct`, which queues its products for the costo SI drain. Runs in the 5-minute ERP sync
right after the lines; `app.scripts.costo_si_cabeceras_faltantes` is the dry-run / backfill over a longer window.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, Final, List, Optional, Sequence
from zoneinfo import ZoneInfo

import time

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.models.commercial_transaction import CommercialTransaction
from app.scripts._single_run import record_rows
from app.services.gbp.lectura import erp_rows
from app.services.ct_cabecera_gbp import cabecera_desde_gbp, insertar_si_falta

logger = get_logger(__name__)

ZONA = ZoneInfo("America/Argentina/Buenos_Aires")
# Lines loaded this many days back are checked on every run; the backfill script takes any start date.
DIAS_LINEAS: Final[int] = 120
# One document asked by id answers one header. More rows than this means GBP ignored `ctTransaction` and sent a window.
MAX_FILAS_POR_PEDIDO: Final[int] = 50
# Documents asked per run, so a sudden pile of gaps never turns the 5-minute sync into a long one.
MAX_POR_CORRIDA: Final[int] = 50
TIMEOUT_S: Final[float] = 15.0
# This many failed requests in a row (GBP down or slow) end the run: the rest waits for the next one.
MAX_ERRORES_SEGUIDOS: Final[int] = 3
# GBP time a run may spend (the step runs inside the 5-minute sync); what is left waits for the next one.
MAX_SEGUNDOS_GBP: Final[float] = 60.0

_FALTANTES_SQL = text("""
    SELECT DISTINCT it.ct_transaction FROM tb_item_transactions it
    WHERE it.it_cd >= :desde AND it.ct_transaction IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM tb_commercial_transactions ct WHERE ct.ct_transaction = it.ct_transaction)
      AND it.ct_transaction < (SELECT max(ct_transaction) FROM tb_commercial_transactions)
    ORDER BY it.ct_transaction DESC
""")


class FiltroIgnorado(RuntimeError):
    """GBP answered a request for one document with a whole window: its `ctTransaction` filter was not applied."""


@dataclass
class Resultado:
    faltantes: List[int] = field(default_factory=list)
    registros: Dict[int, Dict[str, Any]] = field(default_factory=dict)  # GBP's header of each one it returned
    sin_respuesta: List[int] = field(default_factory=list)  # GBP returns nothing for them (deleted there)
    errores: List[int] = field(default_factory=list)  # the request for them failed (timeout, GBP error): next run


def faltantes(db: Session, desde: Optional[date] = None, hoy: Optional[date] = None) -> List[int]:
    """The documents with lines loaded on or after `desde` (default: the last `DIAS_LINEAS` days) and no header, newest
    first: one GBP never answers for stays missing, and the per-run cap must never let such old ones crowd out new
    invoices. Only ids below the mirror's `max(ct_transaction)`: the 5-minute sync takes every id above it, and a header
    inserted above would move that mark past the documents without lines in between (receipts, payments)."""
    hoy = hoy or datetime.now(ZONA).date()
    desde = desde or hoy - timedelta(days=DIAS_LINEAS)
    return [int(ct) for (ct,) in db.execute(_FALTANTES_SQL, {"desde": datetime.combine(desde, datetime.min.time())})]


async def _pedir_a_gbp(ct: int) -> List[Dict[str, Any]]:
    """GBP's `scriptCommercial` for document `ct` (the gbp-parser adds the internal token on loopback)."""
    params = {"strScriptLabel": "scriptCommercial", "ctTransaction": ct}
    timeout = httpx.Timeout(TIMEOUT_S, connect=min(5.0, TIMEOUT_S))
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(settings.GBP_PARSER_URL, params=params)
        response.raise_for_status()
        try:
            data = erp_rows(response.json())
        except ValueError as exc:  # an ERP error inside a 200 is a failed request too
            raise httpx.DecodingError(str(exc)) from exc
    if len(data) == 1 and "Column1" in data[0]:
        return []
    return data


def _id(valor: Any) -> Optional[int]:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


async def leer(cts: Sequence[int], con_tope: bool = True) -> Resultado:
    """GBP's header of each document in `cts`, keeping only the record whose id is the one asked. A failed request is
    recorded and the others go on, up to `MAX_ERRORES_SEGUIDOS` in a row; an answer that ignored the filter stops
    everything (`FiltroIgnorado`). `con_tope` (the 5-minute step): stop asking once `MAX_SEGUNDOS_GBP` are spent."""
    resultado = Resultado(faltantes=list(cts))
    seguidos = 0
    inicio = time.monotonic()
    for n, ct in enumerate(cts):
        if seguidos >= MAX_ERRORES_SEGUIDOS:
            logger.warning("ct_cabeceras_faltantes: %s failed requests in a row, the rest waits", seguidos)
            break
        if con_tope and n and time.monotonic() - inicio >= MAX_SEGUNDOS_GBP:
            logger.warning("ct_cabeceras_faltantes: GBP time budget spent after %s documents, the rest waits", n)
            break
        try:
            filas = await _pedir_a_gbp(ct)
        except httpx.HTTPError as exc:
            logger.warning("ct_cabeceras_faltantes: GBP request for document %s failed: %s", ct, exc)
            resultado.errores.append(ct)
            seguidos += 1
            continue
        seguidos = 0
        if len(filas) > MAX_FILAS_POR_PEDIDO:
            raise FiltroIgnorado(f"GBP returned {len(filas)} headers for document {ct}")
        propio = next((f for f in filas if _id(f.get("ct_transaction")) == ct), None)
        if propio is None:
            resultado.sin_respuesta.append(ct)
        else:
            resultado.registros[ct] = propio
    return resultado


def guardar(db: Session, registros: Dict[int, Dict[str, Any]]) -> List[int]:
    """Inserts the headers still missing (another sync may have brought one meanwhile). No commit."""
    if not registros:
        return []
    ya = {
        int(ct)
        for (ct,) in db.query(CommercialTransaction.ct_transaction).filter(
            CommercialTransaction.ct_transaction.in_(list(registros))
        )
    }
    insertadas = []
    for ct, registro in sorted(registros.items()):
        if ct in ya:
            continue
        try:
            if insertar_si_falta(db, cabecera_desde_gbp(registro)):
                insertadas.append(ct)
        except ValueError as error:
            logger.warning("ct_cabeceras_faltantes: document %s not saved: %s", ct, error)
    return insertadas


async def sincronizar(db: Session, desde: Optional[date] = None, hoy: Optional[date] = None) -> Dict[str, Any]:
    """The 5-minute step: list, ask GBP (no transaction held during the HTTP calls), insert and commit."""
    cts = faltantes(db, desde, hoy)[:MAX_POR_CORRIDA]
    db.commit()
    if not cts:
        return {"faltantes": 0, "insertadas": 0, "sin_respuesta": [], "errores": []}
    leido = await leer(cts)
    insertadas = guardar(db, leido.registros)
    db.commit()
    if leido.sin_respuesta:
        logger.warning("ct_cabeceras_faltantes: GBP returns no header for %s", leido.sin_respuesta)
    logger.info("ct_cabeceras_faltantes: %s missing, %s inserted: %s", len(cts), len(insertadas), insertadas)
    return {
        "faltantes": len(cts),
        "insertadas": len(insertadas),
        "sin_respuesta": leido.sin_respuesta,
        "errores": leido.errores,
    }


async def sync_cabeceras_faltantes(db: Session) -> tuple:
    """`sync_all_incremental`'s step, in its (inserted, updated, errors) shape."""
    resultado = await sincronizar(db)
    errores = len(resultado["errores"])
    record_rows("cabeceras faltantes", errores, errores + resultado["insertadas"] + len(resultado["sin_respuesta"]))
    return resultado["insertadas"], 0, len(resultado["errores"])
