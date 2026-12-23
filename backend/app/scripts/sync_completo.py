#!/usr/bin/env python3
"""
Sincronización completa standalone — NO pasa por uvicorn.

Ejecuta directamente los services con su propia sesión de DB,
liberando los workers de uvicorn para requests de usuarios.

Una corrida por vez (`_single_run`). Un paso que falla no frena a los demás, pero la corrida termina con código 1.

Uso:
    cd /var/www/html/pricing-app/backend
    python -m app.scripts.sync_completo
"""

import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

# ── Bootstrap: path + .env ──────────────────────────────────────
if __name__ == "__main__":
    backend_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

    from dotenv import load_dotenv

    env_path = Path(backend_path) / ".env"
    load_dotenv(dotenv_path=env_path)

# ── Imports de app (después del bootstrap) ──────────────────────
from app.core.database import SessionLocal  # noqa: E402
from app.scripts._single_run import record_failure, single_run  # noqa: E402


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def timed(name: str):
    """Context manager para loguear duración de cada paso."""

    class Timer:
        def __enter__(self):
            self.start = datetime.now()
            log(f"Iniciando {name}...")
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            elapsed = (datetime.now() - self.start).total_seconds()
            if exc_type:
                log(f"ERROR en {name} ({elapsed:.1f}s): {exc_val}")
            else:
                log(f"OK {name} ({elapsed:.1f}s)")
            return False  # No suppress exceptions

    return Timer()


def check_result(step: str, result: dict) -> None:
    """The services answer with their error instead of raising. A product or a row that failed alone is only logged."""
    error = result.get("error") or (result.get("status") == "error" and result.get("message"))
    if error:
        record_failure(f"{step}: {error}")
    if step == "ERP":
        for error in result["errores"]:
            if not error.startswith("Error en item "):  # a whole batch or the whole sync
                record_failure(f"{step}: {error}")
    if step in ("publicaciones ML", "ofertas Sheets", "markups") and result.get("errores"):
        if not any(result.get(done) for done in ("nuevas", "actualizadas", "actualizados")):
            record_failure(f"{step}: no se guardó nada, todas las filas con error")
    if step == "precios ML" and result.get("errores"):  # it counts whole price lists
        record_failure(f"{step}: {result['errores']} listas con error")


async def sync_all() -> None:
    log("=== INICIO SINCRONIZACIÓN COMPLETA (standalone) ===")
    start = datetime.now()

    # 1. Tipo de cambio
    with timed("Tipo de cambio"):
        try:
            from app.services.tipo_cambio_service import actualizar_tipo_cambio_bna

            db = SessionLocal()
            try:
                result = actualizar_tipo_cambio_bna(db)
                log(f"  Tipo cambio: {result}")
                check_result("tipo de cambio", result)
            finally:
                db.close()
        except Exception as e:
            log(f"  Error tipo cambio: {e}")
            record_failure(f"tipo de cambio: {e}")

    # 2. Sync ERP (productos + precios ML)
    with timed("ERP + Precios ML"):
        try:
            from app.services.erp_sync import sincronizar_erp
            from app.services.sync_precios_ml import sincronizar_precios_ml

            db = SessionLocal()
            try:
                resultado_erp = await sincronizar_erp(db)
                log(f"  ERP: {resultado_erp}")
                check_result("ERP", resultado_erp)

                # sincronizar_precios_ml maneja su propia sesión via get_background_db,
                # NO recibe `db` (su primer arg es pricelist_id). Sin esto rompe con KeyError.
                resultado_precios = sincronizar_precios_ml()
                log(f"  Precios ML: {resultado_precios}")
                check_result("precios ML", resultado_precios)
            finally:
                db.close()
        except Exception as e:
            log(f"  Error ERP: {e}")
            record_failure(f"ERP: {e}")

    # 3. Publicaciones ML
    with timed("Publicaciones ML"):
        try:
            from app.services.ml_sync import sincronizar_publicaciones_ml

            db = SessionLocal()
            try:
                resultado_ml = await sincronizar_publicaciones_ml(db)
                log(f"  ML: {resultado_ml}")
                check_result("publicaciones ML", resultado_ml)
            finally:
                db.close()
        except Exception as e:
            log(f"  Error ML: {e}")
            record_failure(f"publicaciones ML: {e}")

    # 4. Ofertas Sheets
    with timed("Ofertas Sheets"):
        try:
            from app.services.google_sheets_sync import sincronizar_ofertas_sheets

            db = SessionLocal()
            try:
                resultado_sheets = sincronizar_ofertas_sheets(db)
                log(f"  Sheets: {resultado_sheets}")
                check_result("ofertas Sheets", resultado_sheets)
            finally:
                db.close()
        except Exception as e:
            log(f"  Error Sheets: {e}")
            record_failure(f"ofertas Sheets: {e}")

    # 5. Recalcular markups
    with timed("Recalcular markups"):
        try:
            from app.services.recalcular_markups_service import recalcular_markups

            db = SessionLocal()
            try:
                resultado_markups = recalcular_markups(db)
                log(f"  Markups: {resultado_markups}")
                check_result("markups", resultado_markups)
            finally:
                db.close()
        except Exception as e:
            log(f"  Error markups: {e}")
            record_failure(f"markups: {e}")

    elapsed = (datetime.now() - start).total_seconds()
    log(f"=== FIN SINCRONIZACIÓN COMPLETA ({elapsed:.1f}s) ===")


def main() -> None:
    try:
        asyncio.run(sync_all())
    except KeyboardInterrupt:
        log("Sincronización interrumpida por el usuario")
        sys.exit(130)
    except Exception as e:
        log(f"Error crítico: {e}")
        sys.exit(1)


if __name__ == "__main__":
    with single_run(__file__):
        main()
