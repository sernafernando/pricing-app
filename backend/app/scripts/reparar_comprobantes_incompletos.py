"""One-off repair of the GBP documents saved without their sale order and ML sale (handoffs/crons-al-worker-tarea.md;
owner 23/12: "dale", dry run shown to him first).

Until PR #2878 the 7-day documents sync inserted only part of the columns, and nothing filled the others later: 95,865
documents of 2026, about half of them with an order or an ML sale in GBP. This fills the three columns some screen
reads (`ct_soh_id`, `ct_soh_bra_id`, `mlo_id`) from our own mirror: the order's history and the document's lines
(both; a document they disagree on is left alone). On the complete documents of December both agree with GBP (1
difference in 15,831). GBP is not asked: nobody reads the other empty columns.

Only documents that still have the short sync's whole set of empty columns are touched, and only empty columns are
written. A document whose sources name more than one order or ML sale is reported and left alone.

    python app/scripts/reparar_comprobantes_incompletos.py [--desde 2026-01-01] [--hasta YYYY-MM-DD]
        dry-run (default): counts per month and what would change in Ventas por fuera; read-only, writes nothing
    ... --apply
        first saves every value it will write in tb_commercial_transactions_backup_incompletos_<YYYYMMDDHHMM>, then
        writes in batches with a pause, one transaction each. It can be stopped and run again: it goes on
    python app/scripts/reparar_comprobantes_incompletos.py --rollback <that table>
        empties again the columns it wrote, except in a document that changed afterwards

Deploy PR #2878 first, or new incomplete documents keep coming. Run in prod only with the owner's OK.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime
from pathlib import Path

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

TABLA = "tb_commercial_transactions"
_BACKUP = re.compile(rf"^{TABLA}_backup_incompletos_\d{{12}}$")
LOTE = 500
PAUSA_SEGUNDOS = 0.5

# What the short sync never wrote. A complete document always has at least the exchange rate.
_RESTO_VACIO = """num_nonnulls(ct.ct_dfexchange, ct.fc_id, ct.ws_cust_id, ct.ct_documentnumber, ct.ct_cai, ct.pt_id,
    ct.disc_id) = 0"""
_INCOMPLETO = f"num_nonnulls(ct.mlo_id, ct.ct_soh_id, ct.ct_soh_bra_id) = 0 AND {_RESTO_VACIO}"

_PLAN = f"""
WITH inc AS MATERIALIZED (
    SELECT ct.comp_id, ct.ct_transaction, date_trunc('month', ct.ct_date)::date AS mes
    FROM {TABLA} ct
    WHERE ct.ct_date >= :desde AND ct.ct_date < CAST(:hasta AS date) + 1 AND {_INCOMPLETO}
), pedidos AS (
    SELECT i.ct_transaction, h.bra_id, h.soh_id
    FROM inc i JOIN tb_sale_order_header_history h ON h.ct_transaction = i.ct_transaction AND h.comp_id = i.comp_id
    WHERE h.soh_id > 0
    UNION
    SELECT i.ct_transaction, l.bra_id, l.it_soh_id
    FROM inc i JOIN tb_item_transactions l ON l.ct_transaction = i.ct_transaction AND l.comp_id = i.comp_id
    JOIN tb_sale_order_header s ON s.comp_id = l.comp_id AND s.bra_id = l.bra_id AND s.soh_id = l.it_soh_id
    WHERE l.it_soh_id > 0
), pedido AS (
    SELECT ct_transaction, min(bra_id) AS bra_id, min(soh_id) AS soh_id, count(DISTINCT (bra_id, soh_id)) AS n
    FROM pedidos GROUP BY 1
), ventas AS (
    SELECT i.ct_transaction, h.mlo_id
    FROM inc i JOIN tb_sale_order_header_history h ON h.ct_transaction = i.ct_transaction AND h.comp_id = i.comp_id
    WHERE h.mlo_id > 0
    UNION
    SELECT i.ct_transaction, l.mlo_id
    FROM inc i JOIN tb_item_transactions l ON l.ct_transaction = i.ct_transaction AND l.comp_id = i.comp_id
    WHERE l.mlo_id > 0
), venta AS (
    SELECT ct_transaction, min(mlo_id) AS mlo_id, count(*) AS n FROM ventas GROUP BY 1
)
SELECT i.ct_transaction, i.mes, p.soh_id AS ct_soh_id, p.bra_id AS ct_soh_bra_id, v.mlo_id,
       COALESCE(p.n, 0) > 1 OR COALESCE(v.n, 0) > 1 AS ambiguo
FROM inc i LEFT JOIN pedido p USING (ct_transaction) LEFT JOIN venta v USING (ct_transaction)
"""
# Por fuera operations whose document turns out to be an ML sale already counted in ML.
_DOBLES = f"""
SELECT count(*), COALESCE(sum(o.importe), 0) FROM ventas_fuera_operaciones o
WHERE EXISTS (
    SELECT 1 FROM ({_PLAN}) p
    JOIN tb_mercadolibre_orders_header m ON m.mlo_id = p.mlo_id
    JOIN ml_ventas_metricas k ON k.ml_order_id = m.mlorder_id
    WHERE p.ct_transaction = o.ct_transaction AND NOT p.ambiguo
)
"""


def _acotar(db: Session, segundos: int) -> None:
    db.execute(text(f"SET LOCAL statement_timeout = '{segundos}s'"))
    db.execute(text("SET LOCAL lock_timeout = '5s'"))


def imprimir_plan(db: Session, desde: date, hasta: date) -> int:
    """Counts per month, no document numbers. Returns how many documents it would write."""
    params = {"desde": desde, "hasta": hasta}
    filas = db.execute(
        text(
            "SELECT mes, count(*) AS incompletos,"
            " count(*) FILTER (WHERE NOT ambiguo AND (ct_soh_id IS NOT NULL OR mlo_id IS NOT NULL)) AS a_completar,"
            " count(ct_soh_id) FILTER (WHERE NOT ambiguo) AS con_pedido,"
            " count(mlo_id) FILTER (WHERE NOT ambiguo) AS con_venta_ml,"
            f" count(*) FILTER (WHERE ambiguo) AS ambiguos FROM ({_PLAN}) p GROUP BY 1 ORDER BY 1"
        ),
        params,
    ).all()
    print(f"{'mes':<10}{'incompletos':>13}{'a completar':>13}{'pedido':>10}{'venta ML':>10}{'ambiguos':>10}")
    for f in filas:
        print(f"{f.mes:%Y-%m}   {f[1]:>13}{f[2]:>13}{f[3]:>10}{f[4]:>10}{f[5]:>10}")
    total = [sum(f[i] for f in filas) for i in range(1, 6)]
    print(f"{'TOTAL':<10}{total[0]:>13}{total[1]:>13}{total[2]:>10}{total[3]:>10}{total[4]:>10}")
    print(f"Sin pedido ni venta de ML (vacíos con razón): {total[0] - total[1] - total[4]}")
    dobles, importe = db.execute(text(_DOBLES), params).one()
    print(f"Ventas por fuera que pasarían a verse como de ML: {dobles} (importe {importe})")
    return total[1]


def aplicar(db: Session, desde: date, hasta: date, ahora: datetime, pausa: float = PAUSA_SEGUNDOS) -> int:
    """Save the values to write, then write them in batches. Returns the documents written."""
    backup = f"{TABLA}_backup_incompletos_{ahora:%Y%m%d%H%M}"
    _acotar(db, 120)
    db.execute(
        text(
            f"CREATE TABLE {backup} AS SELECT ct_transaction, ct_soh_id, ct_soh_bra_id, mlo_id FROM ({_PLAN}) p"
            " WHERE NOT ambiguo AND (ct_soh_id IS NOT NULL OR mlo_id IS NOT NULL)"
        ),
        {"desde": desde, "hasta": hasta},
    )
    db.execute(text(f"ALTER TABLE {backup} ADD PRIMARY KEY (ct_transaction)"))
    db.commit()
    cts = list(db.scalars(text(f"SELECT ct_transaction FROM {backup} ORDER BY 1")))
    db.commit()
    print(f"Copia de lo que se escribe, para deshacer: --rollback {backup}", flush=True)
    escritos = 0
    for n in range(0, len(cts), LOTE):
        _acotar(db, 30)
        lote = cts[n : n + LOTE]
        hechos = db.scalars(
            text(
                f"UPDATE {TABLA} ct SET ct_soh_id = b.ct_soh_id, ct_soh_bra_id = b.ct_soh_bra_id, mlo_id = b.mlo_id"
                f" FROM {backup} b WHERE b.ct_transaction = ct.ct_transaction AND ct.ct_transaction = ANY(:cts)"
                f" AND {_INCOMPLETO} RETURNING ct.ct_transaction"
            ),
            {"cts": lote},
        ).all()
        # Completed by another job meanwhile: not ours to undo.
        db.execute(
            text(f"DELETE FROM {backup} WHERE ct_transaction = ANY(:cts) AND ct_transaction <> ALL(:hechos)"),
            {"cts": lote, "hechos": list(hechos)},
        )
        escritos += len(hechos)
        db.commit()
        print(f"  {min(n + LOTE, len(cts))}/{len(cts)}")
        time.sleep(pausa)
    return escritos


def revertir(db: Session, backup: str) -> tuple[int, int]:
    """Empty the columns this script wrote. Returns (documents restored, left alone because they changed later)."""
    if not _BACKUP.fullmatch(backup) or not db.scalar(text("SELECT to_regclass(:t)"), {"t": backup}):
        raise ValueError(f"{backup} is not a backup of this script")
    db.commit()
    cts = list(db.scalars(text(f"SELECT ct_transaction FROM {backup} ORDER BY 1")))
    db.commit()
    restaurados = 0
    for n in range(0, len(cts), LOTE):
        _acotar(db, 30)
        restaurados += db.execute(
            text(
                f"UPDATE {TABLA} ct SET ct_soh_id = NULL, ct_soh_bra_id = NULL, mlo_id = NULL FROM {backup} b"
                " WHERE b.ct_transaction = ct.ct_transaction AND ct.ct_transaction = ANY(:cts)"
                " AND (ct.ct_soh_id, ct.ct_soh_bra_id, ct.mlo_id)"
                f" IS NOT DISTINCT FROM (b.ct_soh_id, b.ct_soh_bra_id, b.mlo_id) AND {_RESTO_VACIO}"
            ),
            {"cts": cts[n : n + LOTE]},
        ).rowcount
        db.commit()
    return restaurados, len(cts) - restaurados


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat, default=date(2026, 1, 1), help="document date, YYYY-MM-DD")
    parser.add_argument("--hasta", type=date.fromisoformat, default=None, help="document date (default: today)")
    accion = parser.add_mutually_exclusive_group()
    accion.add_argument("--apply", action="store_true", help="write (backup first); default is a dry-run")
    accion.add_argument("--rollback", metavar="TABLE", default=None, help="undo the run that made this backup table")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, sesion: Callable[[], Session] | None = None) -> None:
    args = parse_args(argv)
    if sesion is None:
        from app.core.database import SessionLocal

        sesion = SessionLocal
    hasta = args.hasta or date.today()
    db = sesion()
    try:
        if args.rollback:
            restaurados, cambiados = revertir(db, args.rollback)
            print(
                f"Comprobantes vueltos atrás: {restaurados}. Sin tocar, porque ya no conservan lo escrito: {cambiados}"
            )
            return
        db.execute(text("SET TRANSACTION READ ONLY"))
        _acotar(db, 55)
        print("APPLY" if args.apply else "PRUEBA EN SECO (no escribe nada)", args.desde, "a", hasta)
        a_completar = imprimir_plan(db, args.desde, hasta)
        db.rollback()
        if args.apply and a_completar:
            print(f"Comprobantes completados: {aplicar(db, args.desde, hasta, datetime.now())}")
        elif args.apply:
            print("Nada que completar")
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    main()
