"""
Clientes de GBP por número (`app.services.clientes_gbp_sync`).

Ejecutar:
    python -m app.scripts.sync_customers_incremental                             # los nuevos desde su última lectura
    python -m app.scripts.sync_customers_incremental --from-id 1 --to-id 50000
    python -m app.scripts.sync_customers_incremental --cust-id 12345
"""

import sys
from pathlib import Path

# Add backend directory to path
backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

import argparse
import asyncio
import logging
from typing import Optional

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services import clientes_gbp_sync

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


async def sync_customers_incremental(db: Session, batch_size: int = 10000) -> tuple[int, int]:
    """El paso de clientes de `sync_all_incremental`: los creados después del último número que leyó este mismo job.

    Returns:
        tuple: (nuevos, actualizados)
    """
    r = await clientes_gbp_sync.sincronizar_por_numero(db, batch_size)
    logger.info(f"Clientes: {r.nuevos} nuevos, {r.actualizados} actualizados")
    return (r.nuevos, r.actualizados)


def leer_argumentos(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Clientes de GBP por número")
    parser.add_argument("--from-id", type=int, help="ID de cliente desde")
    parser.add_argument("--to-id", type=int, help="ID de cliente hasta (con --from-id)")
    parser.add_argument("--cust-id", type=int, help="ID de cliente específico")
    parser.add_argument("--batch-size", type=int, default=10000, help="Cantidad de registros por lectura")
    args = parser.parse_args(argv)
    if args.to_id and not args.from_id:
        parser.error("--to-id necesita --from-id")
    return args


if __name__ == "__main__":
    args = leer_argumentos()

    db = SessionLocal()
    try:
        if args.cust_id or args.from_id:
            desde = args.cust_id or args.from_id
            hasta = args.cust_id or args.to_id or desde + args.batch_size - 1
            r = asyncio.run(clientes_gbp_sync.sincronizar_rango(db, desde, hasta))
            logger.info(f"Clientes {desde}-{hasta}: {r.nuevos} nuevos, {r.actualizados} actualizados")
        else:
            asyncio.run(sync_customers_incremental(db, args.batch_size))
    finally:
        db.close()
