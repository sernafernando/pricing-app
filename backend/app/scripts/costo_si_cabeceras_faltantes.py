"""Backfill of the GBP headers whose lines reached the mirror without them, and what it does to the costo SI.

    python -m app.scripts.costo_si_cabeceras_faltantes [--desde 2026-10-01] [--aplicar]

Dry-run by default: nothing is kept. It lists the documents with lines since `--desde` and no header, asks GBP for
each header (read-only, by `ctTransaction`), reports the ct_transaction gaps since then (with and without lines) and
the list 1 bursts with no header that the fetched headers now explain (GBP's rewrite at an invoice load), then, inside
one transaction it rolls back, inserts the headers, recomputes the costo SI of every product on them and prints each
product whose current costo SI changes, before and after. `--aplicar` inserts the headers and commits; the header
trigger (`costo_si_erp_ct`) queues the products and the costo SI drain recomputes them.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services import ct_cabeceras_faltantes as cabeceras
from app.services.ct_cabecera_gbp import parse_fecha
from app.services.costo_si import lote, recompute

DESDE = date(2026, 10, 1)
# Headers inserted and committed per transaction under --aplicar.
LOTE = 20

log = logging.getLogger("costo_si_cabeceras_faltantes")

_LINEAS_SQL = text("""
    SELECT it.ct_transaction, count(*), array_agg(DISTINCT it.item_id ORDER BY it.item_id)
    FROM tb_item_transactions it WHERE it.ct_transaction = ANY(:cts) GROUP BY it.ct_transaction
""")
_HUECOS_SQL = text("""
    WITH rango AS (
        SELECT min(ct_transaction) AS desde, max(ct_transaction) AS hasta FROM tb_commercial_transactions
        WHERE ct_cd >= :desde
    )
    SELECT g AS ct, EXISTS (SELECT 1 FROM tb_item_transactions it WHERE it.ct_transaction = g) AS con_lineas
    FROM rango, generate_series(rango.desde, rango.hasta) g
    WHERE NOT EXISTS (SELECT 1 FROM tb_commercial_transactions ct WHERE ct.ct_transaction = g)
""")
# GBP's list 1 rewrites come in bursts (one row per invoice line within a second); with no header loaded within 1 s
# they read as manual changes (`costo_si.fuentes._CAMBIOS_LISTA_SQL`).
_RAFAGAS_SQL = text("""
    SELECT date_trunc('second', h.iclh_cd) AS segundo, h.user_id_lastupdate, count(*) AS filas
    FROM tb_item_cost_list_history h
    WHERE h.coslis_id = 1 AND h.iclh_cd >= :desde
      AND NOT EXISTS (
          SELECT 1 FROM tb_commercial_transactions ct
          WHERE ct.supp_id IS NOT NULL
            AND ct.ct_cd BETWEEN h.iclh_cd - interval '1 second'
                             AND h.iclh_cd + interval '1 second')
    GROUP BY 1, 2 HAVING count(*) >= 5 ORDER BY 1
""")
_PRODUCTOS_SQL = text("SELECT item_id, codigo, descripcion FROM productos_erp WHERE item_id = ANY(:ids)")


def _cifra(valor: Optional[Decimal]) -> str:
    return "-" if valor is None else f"{valor:.5f}"


def _limites(db: Session) -> None:
    """Per transaction (`SET LOCAL`): through PgBouncer in transaction mode a session-level SET would stay on the pooled
    server connection for whoever gets it next."""
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    db.execute(text("SET LOCAL lock_timeout = '2s'"))


def _usuario(valor: object) -> Optional[int]:
    try:
        return int(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _reportar_huecos(db: Session, desde: date) -> None:
    huecos = db.execute(_HUECOS_SQL, {"desde": desde}).fetchall()
    con = [ct for ct, lineas in huecos if lineas]
    log.info(
        "ct_transaction gaps since %s: %s (%s with lines, %s without)",
        desde,
        len(huecos),
        len(con),
        len(huecos) - len(con),
    )
    if con:
        log.info("  with lines: %s", con)


def _reportar_rafagas(db: Session, desde: date, registros: Dict[int, dict]) -> None:
    cargas = [(parse_fecha(r.get("ct_cd")), _usuario(r.get("user_id")), ct) for ct, r in registros.items()]
    log.info("List 1 bursts (>= 5 rows in a second) with no header in the mirror since %s:", desde)
    for segundo, usuario, filas in db.execute(_RAFAGAS_SQL, {"desde": desde}):
        explica = [
            ct
            for cd, u, ct in cargas
            if cd is not None
            and abs((cd.replace(tzinfo=None) - segundo).total_seconds()) <= 2
            and (u is None or usuario is None or u == usuario)
        ]
        motivo = f"GBP rewrite at the load of {explica}" if explica else "no missing header explains it"
        log.info("  %s user %s: %s rows -> %s", segundo, usuario, filas, motivo)


def _recalcular(db: Session, items: Sequence[int]) -> List[str]:
    errores = []
    for item in items:
        try:
            with db.begin_nested():
                recompute.recalcular(db, item, motivo="cabeceras faltantes (simulation)")
        except Exception as exc:  # noqa: BLE001 - one product's failure is reported, the others still count
            errores.append(f"{item}: {exc}")
    return errores


def _reportar_costos(db: Session, items: Sequence[int], antes: Dict[int, lote.Costo]) -> None:
    despues = lote.actuales(db, items)
    nombres = {r[0]: (r[1], r[2]) for r in db.execute(_PRODUCTOS_SQL, {"ids": list(items)})}
    cambian = []
    for item in items:
        a, d = antes.get(item), despues.get(item)
        ca, cd = (a.costo if a else None), (d.costo if d else None)
        if ca != cd:
            cambian.append((item, ca, cd, (d or a).moneda if (d or a) else None))
    log.info("Products on those documents: %s; current costo SI changes for %s:", len(items), len(cambian))
    log.info("  item_id | code | description | currency | before | after | change %%")
    for item, ca, cd, moneda in cambian:
        codigo, descripcion = nombres.get(item, ("", ""))
        pct = f"{(cd - ca) / ca * 100:+.2f}" if ca and cd else "-"
        log.info("  %s | %s | %s | %s | %s | %s | %s", item, codigo, descripcion, moneda, _cifra(ca), _cifra(cd), pct)


def _simular(db: Session, registros: Dict[int, dict], items: Sequence[int], antes: Dict[int, lote.Costo]) -> None:
    """The costo SI after the headers land, recomputed inside a savepoint that is rolled back: the dry-run's answer and
    what --aplicar will lead to once the drain recomputes the queued products."""
    simulacion = db.begin_nested()
    try:
        cabeceras.guardar(db, registros)
        errores = _recalcular(db, items)
        _reportar_costos(db, items, antes)
        if errores:
            log.warning("Recompute failed for %s products: %s", len(errores), errores)
    finally:
        simulacion.rollback()


def _aplicar(db: Session, registros: Dict[int, dict]) -> int:
    """Inserts the headers, one committed transaction per `LOTE`; the header trigger queues their products."""
    cts = sorted(registros)
    total = 0
    for n in range(0, len(cts), LOTE):
        _limites(db)
        insertadas = cabeceras.guardar(db, {ct: registros[ct] for ct in cts[n : n + LOTE]})
        db.commit()
        total += len(insertadas)
        log.info("  committed %s headers: %s", len(insertadas), insertadas)
    return total


def _salida() -> None:
    """The report on stdout, whatever the root logger does (cron logs, pytest capture)."""
    for viejo in list(log.handlers):  # a previous run's handler may hold a stdout that is gone
        log.removeHandler(viejo)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat, default=DESDE, help=f"lines loaded since (default {DESDE})")
    parser.add_argument("--aplicar", action="store_true", help="insert the headers and commit (default: dry-run)")
    args = parser.parse_args(argv)
    _salida()

    db = SessionLocal()
    try:
        _limites(db)
        cts = cabeceras.faltantes(db, desde=args.desde)
        db.commit()  # nothing held during the GBP calls
        log.info("Documents with lines since %s and no header: %s", args.desde, len(cts))
        leido = asyncio.run(cabeceras.leer(cts, con_tope=False))
        _limites(db)
        lineas = {ct: (n, items) for ct, n, items in db.execute(_LINEAS_SQL, {"cts": cts})} if cts else {}
        for ct in cts:
            n, items = lineas.get(ct, (0, []))
            r = leido.registros.get(ct)
            if ct in leido.errores:
                log.warning("  %s: the GBP request failed (%s lines); re-run later", ct, n)
            elif r is None:
                log.info("  %s: GBP returns no header (%s lines)", ct, n)
            else:
                log.info(
                    "  %s: doc %s %s-%s supp %s dated %s loaded %s by %s, %s lines, %s items",
                    ct,
                    r.get("ct_kindOf"),
                    r.get("ct_pointOfSale"),
                    r.get("ct_docNumber"),
                    r.get("supp_id"),
                    r.get("ct_date"),
                    r.get("ct_cd"),
                    r.get("user_id"),
                    n,
                    len(items),
                )
        _reportar_huecos(db, args.desde)
        _reportar_rafagas(db, args.desde, leido.registros)

        items = sorted({i for ct in leido.registros for i in lineas.get(ct, (0, []))[1]})
        antes = lote.actuales(db, items)
        _simular(db, leido.registros, items, antes)
        db.rollback()
        if not args.aplicar:
            log.info("DRY-RUN: nothing was kept (rolled back). Re-run with --aplicar to insert the headers.")
            return 0
        total = _aplicar(db, leido.registros)
        log.info("APPLIED: %s headers inserted; their products are queued for the costo SI drain.", total)
        return 0
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    sys.exit(main())
