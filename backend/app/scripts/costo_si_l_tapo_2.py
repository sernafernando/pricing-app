"""Costo SI L-TAPO-2 repair: re-costs the products the two rule changes of 17/12 move. Dry-run by default.

1. L23: a list 1 row GBP wrote within the same minute as the load (`ct_cd`) of a purchase document of the product is
   part of that purchase, not a manual reset (`fuentes.SEGUNDOS_REESCRITURA`). Its products: those with such a row
   since `--desde` that the old 1 s window read as manual (e.g. Jukebox 981618 on 16/12: 674, 1513, 1818, 2063...).
2. L22: a PC (cat 47) without a bill of materials gets a costo SI from its own purchases (e.g. 4878 AIO HP).

The dry-run recomputes each product inside a savepoint that is rolled back and prints every product whose current
costo SI changes, before and after. `--aplicar` prints the same, then queues the products for the costo SI drain
(whole history, fresh retries) in committed batches; the drain recomputes them and re-costs their sales.

    python -m app.scripts.costo_si_l_tapo_2 [--desde 2026-10-01] [--aplicar]
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, time
from decimal import Decimal
from typing import Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services.combos.pcs import pcs_entre
from app.services.costo_si import fuentes, lote, recompute

DESDE = date(2026, 10, 1)
LOTE = 50  # products per savepoint batch and per committed queue batch
ANTES_S = 1  # the window before L-TAPO-2

log = logging.getLogger("costo_si_l_tapo_2")


def _junto_a_factura(segundos: int) -> str:
    """A list 1 row `h` GBP wrote at the load of a purchase document of its product (`fuentes._CAMBIOS_LISTA_SQL`)."""
    return f"""EXISTS (
          SELECT 1 FROM tb_commercial_transactions ct
          JOIN tb_item_transactions it ON it.ct_transaction = ct.ct_transaction AND it.item_id = h.item_id
          WHERE ct.supp_id IS NOT NULL
            AND (ct.user_id = h.user_id_lastupdate OR ct.user_id IS NULL OR h.user_id_lastupdate IS NULL)
            AND ct.ct_cd BETWEEN h.iclh_cd - interval '{segundos} second' AND h.iclh_cd + interval '{segundos} second')"""


_L23_SQL = text(f"""
    SELECT DISTINCT h.item_id FROM tb_item_cost_list_history h
    WHERE h.coslis_id = 1 AND h.iclh_cd >= :desde
      AND {_junto_a_factura(fuentes.SEGUNDOS_REESCRITURA)} AND NOT {_junto_a_factura(ANTES_S)}
    ORDER BY 1
""")

_SIN_BOM_SQL = text("""
    SELECT p.item_id FROM productos_erp p
    WHERE NOT EXISTS (SELECT 1 FROM combo_componentes c WHERE c.combo_item_id = p.item_id)
    ORDER BY 1
""")

_PRODUCTOS_SQL = text("SELECT item_id, codigo, descripcion FROM productos_erp WHERE item_id = ANY(:ids)")

_ENCOLAR_SQL = text("""
    INSERT INTO costo_si_dirty (item_id, desde) SELECT unnest(CAST(:ids AS integer[])), NULL
    ON CONFLICT (item_id) DO UPDATE SET desde = NULL, enqueued_at = now(), attempts = 0, last_error = NULL
""")


def _limites(db: Session) -> None:
    """Per transaction (`SET LOCAL`): PgBouncer runs in transaction mode."""
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    db.execute(text("SET LOCAL lock_timeout = '2s'"))


def afectados(db: Session, desde: date) -> Dict[str, List[int]]:
    """The products each rule change moves: L23's and the PCs without a bill of materials (L22)."""
    l23 = [int(i) for (i,) in db.execute(_L23_SQL, {"desde": datetime.combine(desde, time.min)})]
    sin_bom = [int(i) for (i,) in db.execute(_SIN_BOM_SQL)]
    return {"l23": l23, "l22": sorted(pcs_entre(db, sin_bom))}


def _cifra(valor: Optional[Decimal]) -> str:
    return "-" if valor is None else f"{valor:.5f}"


def _simular(db: Session, items: Sequence[int]) -> Dict[int, tuple]:
    """(before, after, currency, error) per product: each batch recomputed in a savepoint that is rolled back."""
    cambios: Dict[int, tuple] = {}
    for n in range(0, len(items), LOTE):
        lote_ids = list(items[n : n + LOTE])
        _limites(db)
        antes = lote.actuales(db, lote_ids)
        errores: Dict[int, str] = {}
        simulacion = db.begin_nested()
        try:
            for item in lote_ids:
                try:
                    with db.begin_nested():
                        recompute.recalcular(db, item, motivo="L-TAPO-2 (simulation)")
                except Exception as exc:  # noqa: BLE001 - one product's failure is reported, the others still count
                    errores[item] = f"{type(exc).__name__}: {exc}"[:200]
            despues = lote.actuales(db, lote_ids)
        finally:
            simulacion.rollback()
        db.rollback()
        for item in lote_ids:
            a, d = antes.get(item), despues.get(item)
            ca, cd = (a.costo if a else None), (d.costo if d else None)
            if ca != cd or item in errores:
                moneda = (d or a).moneda if (d or a) else None
                cambios[item] = (ca, cd, moneda, errores.get(item))
        log.info("  simulated %s/%s products", min(n + LOTE, len(items)), len(items))
    return cambios


def _reportar(db: Session, grupos: Dict[str, List[int]], cambios: Dict[int, tuple]) -> None:
    ids = sorted(cambios)
    nombres = {r[0]: (r[1], r[2]) for r in db.execute(_PRODUCTOS_SQL, {"ids": ids})} if ids else {}
    db.rollback()
    for regla, items in grupos.items():
        propios = [i for i in items if i in cambios]
        log.info("%s: %s products, current costo SI changes for %s:", regla.upper(), len(items), len(propios))
        log.info("  item_id | code | description | currency | before | after | change %%")
        for item in propios:
            ca, cd, moneda, error = cambios[item]
            codigo, descripcion = nombres.get(item, ("", ""))
            pct = f"{(cd - ca) / ca * 100:+.2f}" if ca and cd else "-"
            fila = f"  {item} | {codigo} | {descripcion} | {moneda} | {_cifra(ca)} | {_cifra(cd)} | {pct}"
            log.info("%s%s", fila, f" | recompute failed: {error}" if error else "")


def _encolar(db: Session, items: Sequence[int]) -> int:
    for n in range(0, len(items), LOTE):
        _limites(db)
        db.execute(_ENCOLAR_SQL, {"ids": list(items[n : n + LOTE])})
        db.commit()
        log.info("  queued %s/%s", min(n + LOTE, len(items)), len(items))
    return len(items)


def _salida() -> None:
    """The report on stdout, whatever the root logger does (cron logs, pytest capture)."""
    for viejo in list(log.handlers):
        log.removeHandler(viejo)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat, default=DESDE, help=f"list rows since (default {DESDE})")
    parser.add_argument("--aplicar", action="store_true", help="queue the products for the drain (default: dry-run)")
    args = parser.parse_args(argv)
    _salida()

    db = SessionLocal()
    try:
        _limites(db)
        grupos = afectados(db, args.desde)
        db.rollback()
        items = sorted({i for ids in grupos.values() for i in ids})
        log.info("L23 products: %s; L22 PCs without a bill of materials: %s", len(grupos["l23"]), len(grupos["l22"]))
        cambios = _simular(db, items)
        _reportar(db, grupos, cambios)
        if not args.aplicar:
            log.info("DRY-RUN: nothing was kept (rolled back). Re-run with --aplicar to queue the products.")
            return 0
        log.info("APPLIED: %s products queued for the costo SI drain.", _encolar(db, items))
        return 0
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    sys.exit(main())
