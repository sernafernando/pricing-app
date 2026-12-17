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
import sys
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services import ct_cabeceras_faltantes as cabeceras
from app.scripts.sync_commercial_transactions_guid import parse_datetime, parse_int
from app.services.costo_si import lote, recompute

DESDE = date(2026, 10, 1)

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


def _reportar_huecos(db: Session, desde: date) -> None:
    huecos = db.execute(_HUECOS_SQL, {"desde": desde}).fetchall()
    con = [ct for ct, lineas in huecos if lineas]
    print(
        f"\nct_transaction gaps since {desde}: {len(huecos)} ({len(con)} with lines, {len(huecos) - len(con)} without)"
    )
    if con:
        print(f"  with lines: {con}")


def _reportar_rafagas(db: Session, desde: date, registros: Dict[int, dict]) -> None:
    cargas = [(parse_datetime(r.get("ct_cd")), parse_int(r.get("user_id")), ct) for ct, r in registros.items()]
    print(f"\nList 1 bursts (>= 5 rows in a second) with no header in the mirror since {desde}:")
    for segundo, usuario, filas in db.execute(_RAFAGAS_SQL, {"desde": desde}):
        explica = [
            ct
            for cd, u, ct in cargas
            if cd is not None
            and abs((cd.replace(tzinfo=None) - segundo).total_seconds()) <= 2
            and (u is None or usuario is None or u == usuario)
        ]
        motivo = f"GBP rewrite at the load of {explica}" if explica else "no missing header explains it"
        print(f"  {segundo} user {usuario}: {filas} rows -> {motivo}")


def _recalcular(db: Session, items: Sequence[int]) -> List[str]:
    errores = []
    for item in items:
        try:
            with db.begin_nested():
                recompute.recalcular(db, item, motivo="cabeceras faltantes (dry-run)")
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
    print(f"\nProducts on those documents: {len(items)}; current costo SI changes for {len(cambian)}:")
    print("  item_id | code | description | currency | before | after | change %")
    for item, ca, cd, moneda in cambian:
        codigo, descripcion = nombres.get(item, ("", ""))
        pct = f"{(cd - ca) / ca * 100:+.2f}" if ca and cd else "-"
        print(f"  {item} | {codigo} | {descripcion} | {moneda} | {_cifra(ca)} | {_cifra(cd)} | {pct}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat, default=DESDE, help=f"lines loaded since (default {DESDE})")
    parser.add_argument("--aplicar", action="store_true", help="insert the headers and commit (default: dry-run)")
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        db.execute(text("SET statement_timeout = '60s'"))
        db.execute(text("SET lock_timeout = '2s'"))
        cts = cabeceras.faltantes(db, desde=args.desde)
        db.commit()  # nothing held during the GBP calls
        print(f"Documents with lines since {args.desde} and no header: {len(cts)}")
        leido = asyncio.run(cabeceras.leer(cts))
        lineas = {ct: (n, items) for ct, n, items in db.execute(_LINEAS_SQL, {"cts": cts})} if cts else {}
        for ct in cts:
            n, items = lineas.get(ct, (0, []))
            r = leido.registros.get(ct)
            if ct in leido.errores:
                print(f"  {ct}: the GBP request failed ({n} lines); re-run later")
                continue
            if r is None:
                print(f"  {ct}: GBP returns no header ({n} lines)")
                continue
            print(
                f"  {ct}: doc {r.get('ct_kindOf')} {r.get('ct_pointOfSale')}-{r.get('ct_docNumber')} supp {r.get('supp_id')}"
                f" dated {r.get('ct_date')} loaded {r.get('ct_cd')} by {r.get('user_id')}, {n} lines, {len(items)} items"
            )
        _reportar_huecos(db, args.desde)
        _reportar_rafagas(db, args.desde, leido.registros)

        items = sorted({i for ct in leido.registros for i in lineas.get(ct, (0, []))[1]})
        antes = lote.actuales(db, items)
        insertadas = cabeceras.guardar(db, leido.registros)
        if args.aplicar:
            db.commit()
            print(f"\nAPPLIED: {len(insertadas)} headers inserted; their products are queued for the costo SI drain.")
            return 0
        errores = _recalcular(db, items)
        _reportar_costos(db, items, antes)
        if errores:
            print(f"\nRecompute failed for {len(errores)} products: {errores}")
        print("\nDRY-RUN: nothing was kept (rolled back). Re-run with --aplicar to insert the headers.")
        db.rollback()
        return 0
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    sys.exit(main())
