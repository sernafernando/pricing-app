"""
Script for adding TP-Link sales metrics (clave tplink, coslis_id=8) — INCREMENTAL.
Incremental version that processes the last 10 minutes of data.
Run every 5 minutes by `pricing-worker-jobs` (`app/workers/scheduled/jobs.py`).

Slice 2 (SDD change tplink-metricas-dual-key-dedup, design v2 D1/D3): this
job is now a THIN WRAPPER around the shared per-order aggregation core
(`app.scripts._tplink_metricas_core`), the SAME core the backfill job uses.
It only owns:
  - the last-10-minutes window computation (`compute_date_window`), and
  - the DB session lifecycle / batching / commit cadence.

The old `DISTINCT ON (tmlod.mlo_id)` per-detail-collapsing query has been
REMOVED — the shared core's aggregating query + Python SUM-fold replaces it,
so multi-item orders are correctly summed instead of arbitrarily collapsed
to one detail (design D1).

Side effects deliberately NOT included vs ML incremental:
The three ML global side-effect helpers (offset consumo grupo, offset
consumo individual, and markup notification) are excluded because the ML
incremental already runs them for TP-Link store orders. Including them here
would double-count offset consumo and duplicate markup notifications.

Cron (mirror ML's 5-min cadence):
    */5 * * * * cd /var/www/html/pricing-app/backend && \\
        /var/www/html/pricing-app/backend/venv/bin/python \\
        app/scripts/agregar_metricas_tplink_incremental.py \\
        >> /var/log/pricing-app/tplink_metricas_incremental.log 2>&1
"""

import sys
from pathlib import Path

# Add backend directory to path
backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

from dotenv import load_dotenv

env_path = backend_dir / ".env"
load_dotenv(dotenv_path=env_path)

from datetime import datetime, timedelta
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.scripts._single_run import error_text, record_failure, single_run
from app.services.tiendas_oficiales import TPLINK_CLAVE, require_store_ids_for_clave
from app.scripts._tplink_metricas_core import (
    METRICS_LOCK,
    TPLINK_COSLIS_ID,
    build_aggregation_sql,
    build_upsert_payload,
    fold_order_rows,
    upsert_metrica,
)

# Module-level constants — kept identical to the shared core for readability
# at call sites in this file.
_TPLINK_COSLIS_ID: int = TPLINK_COSLIS_ID

# Mirrors ML incremental's window width — kept as a named constant.
_WINDOW_MINUTES: int = 10


def compute_date_window(now: datetime) -> tuple[datetime, datetime]:
    """
    Computes the half-open `[from_ts, to_ts)` window for the last
    `_WINDOW_MINUTES` minutes, ending at `now`.
    """
    from_ts = now - timedelta(minutes=_WINDOW_MINUTES)
    to_ts = now
    return from_ts, to_ts


def calcular_metricas_locales(db: Session, from_ts: datetime, to_ts: datetime):
    """
    Runs the shared aggregating query for the `[from_ts, to_ts)` window and
    returns the raw per-detail rows (NOT yet folded — folding happens in
    `process_and_insert` via `fold_order_rows`).
    """
    # Fail closed: no store with the `tplink` clave raises instead of widening the query.
    store_ids = require_store_ids_for_clave(db, TPLINK_CLAVE)
    print("\nConsultando tablas locales PostgreSQL (TP-Link)...")
    print(f"   Rango: {from_ts} a {to_ts}")

    result = db.execute(
        build_aggregation_sql(),
        {
            "from_ts": from_ts,
            "to_ts": to_ts,
            "coslis_id": _TPLINK_COSLIS_ID,
            "store_ids": store_ids,
        },
    )
    rows = result.fetchall()
    print(f"  Obtenidos {len(rows)} detalles (stores {store_ids}, coslis_id={_TPLINK_COSLIS_ID})")

    return rows


def process_and_insert(db: Session, rows) -> tuple[int, int, int]:
    """
    Folds the per-detail `rows` into per-order rows (shared core), then
    upserts each folded order into `tplink_ventas_metricas` via the shared
    `build_upsert_payload`/`upsert_metrica` helpers.

    Side effects deliberately NOT included vs ML incremental (see module
    docstring): no offset-consumo / markup-notification side effects.
    """
    if not rows:
        print("  No hay datos para procesar")
        return 0, 0, 0

    print(f"\nProcesando {len(rows)} detalles (TP-Link)...")

    folded = fold_order_rows(rows, db_session=db)
    print(f"  Ordenes (post-fold): {len(folded)}")

    total_insertados = 0
    total_actualizados = 0
    total_errores = 0
    procesados = 0

    for order_id, folded_row in folded.items():
        try:
            payload = build_upsert_payload(folded_row)
            resultado = upsert_metrica(db, payload)
            if resultado == "insertado":
                total_insertados += 1
            else:
                total_actualizados += 1
        except Exception as e:
            total_errores += 1
            print(f"  Error procesando operacion {order_id}: {error_text(e)}")
            db.rollback()
            continue

        procesados += 1
        if procesados % 100 == 0:
            db.commit()
            print(f"  Progreso: {procesados}/{len(folded)}")

    db.commit()

    if total_errores:  # the rollback also drops the good rows since the last commit
        record_failure(f"métricas de TP-Link: {total_errores} filas con error, y se perdió lo que iba en su lote")

    return total_insertados, total_actualizados, total_errores


def main() -> None:
    # INCREMENTAL: process last 10 minutes (mirror ML incremental window)
    now = datetime.now()
    from_ts, to_ts = compute_date_window(now)

    print("=" * 60)
    print(f"METRICAS TP-LINK INCREMENTAL (coslis_id={_TPLINK_COSLIS_ID})")
    print("=" * 60)
    print(f"Ejecutado: {now.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Rango: {from_ts.strftime('%Y-%m-%d %H:%M:%S')} a {to_ts.strftime('%Y-%m-%d %H:%M:%S')}")

    db = SessionLocal()

    try:
        rows = calcular_metricas_locales(db, from_ts, to_ts)
        insertados, actualizados, errores = process_and_insert(db, rows)

        print("\n" + "=" * 60)
        print("COMPLETADO")
        print("=" * 60)
        print(f"Insertados: {insertados}")
        print(f"Actualizados: {actualizados}")
        print(f"Errores: {errores}")
        print()

    except Exception as e:
        print(f"\nError critico: {error_text(e)}")
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    with single_run(__file__, group=METRICS_LOCK):
        main()
