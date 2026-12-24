"""
Clientes de GBP por fecha de último cambio, y el completo semanal (`app.services.clientes_gbp_sync`).

Ejecutar:
    python -m app.scripts.sync_customers_hybrid --minutes 30   # altas y ediciones desde su última lectura buena
    python -m app.scripts.sync_customers_hybrid                # completo: todos los clientes, por tramos de números
"""

import sys
from pathlib import Path

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.scripts._single_run import record_failure, single_run
from app.services import clientes_gbp_sync

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


async def sync_customers_hybrid(db: Session, minutes: int = 30) -> dict[str, Any]:
    """Altas y ediciones desde `minutes` antes del último cambio que leyó este mismo job, por larga que haya sido la
    pausa.

    Returns:
        dict: {"nuevos": int, "actualizados": int, "error": str (solo si falló)}
    """
    try:
        r = await clientes_gbp_sync.sincronizar_por_cambios(db, timedelta(minutes=minutes))
    except Exception as e:
        db.rollback()
        # The type only: a database error carries the customer's data.
        logger.error("Error en sync_customers_hybrid: %s", type(e).__name__)
        record_failure(f"clientes: {type(e).__name__}")
        return {"nuevos": 0, "actualizados": 0, "error": type(e).__name__}
    logger.info(f"✓ ({r.nuevos} nuevos, {r.actualizados} actualizados)")
    return {"nuevos": r.nuevos, "actualizados": r.actualizados}


if __name__ == "__main__":
    with single_run(__file__):
        import argparse
        import asyncio

        parser = argparse.ArgumentParser(description="Clientes de GBP por fecha de último cambio")
        parser.add_argument(
            "--minutes",
            type=int,
            help="Minutos que se releen antes del último cambio leído. Sin este argumento se leen todos los clientes.",
        )
        args = parser.parse_args()

        db = SessionLocal()
        try:
            if args.minutes is None:
                result = asyncio.run(clientes_gbp_sync.sincronizar_completo(db))
                if result.get("error"):
                    record_failure(f"clientes: {result['error']}")
            else:
                result = asyncio.run(sync_customers_hybrid(db, args.minutes))
            logger.info(f"Resultado: {result}")
        finally:
            db.close()
