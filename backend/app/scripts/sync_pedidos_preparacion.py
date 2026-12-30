"""
Script para sincronización de pedidos en preparación desde la query 67 del ERP.
Reemplaza la lista de pedido_preparacion_cache en cada ejecución.

Ejecutar desde el directorio backend:
    cd /var/www/html/pricing-app/backend
    python -m app.scripts.sync_pedidos_preparacion

La query 67 devuelve:
- item_id
- item_code
- item_desc
- cantidad (SUM de mlo_quantity)
- ML_logistic_type (Turbo si MLshipping_method_id=515282)
- PreparaPaquete (COUNT de ML_pack_id)
"""

import sys
import os

if __name__ == "__main__":
    backend_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

import asyncio
import httpx
import logging
from datetime import datetime
from decimal import Decimal
from sqlalchemy import text
from app.core.database import get_background_db

logger = logging.getLogger(__name__)

# Importar todos los modelos para evitar problemas de dependencias circulares
import app.models  # noqa
from app.models.pedido_preparacion_cache import PedidoPreparacionCache
from app.utils.text import clean_code


GBP_PARSER_URL = os.getenv("GBP_PARSER_URL", "http://localhost:8002/api/gbp-parser")

# Lock global para evitar múltiples sincronizaciones simultáneas
_sync_lock = asyncio.Lock()


async def fetch_query_67() -> list:
    """
    Llama al gbp-parser con intExpgr_id=67 para obtener los pedidos en preparación.
    """
    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.get(GBP_PARSER_URL, params={"intExpgr_id": 67})
        response.raise_for_status()
        return response.json()


def replace_cache(data: list) -> int:
    """Replaces the whole list in one transaction and returns how many rows it holds.

    The lock keeps two syncs apart and lets everyone read: the nightly backup holds every table open for reading for
    minutes, and a lock that shut readers out waited for it until the database cut it. Readers see the old list until
    the commit, and a load that fails leaves it in place.
    """
    inserted = 0
    with get_background_db() as db:
        db.execute(text("LOCK TABLE pedido_preparacion_cache IN SHARE ROW EXCLUSIVE MODE"))
        db.execute(text("DELETE FROM pedido_preparacion_cache"))
        for row in data:
            try:
                cache_item = PedidoPreparacionCache(
                    item_id=int(row.get("item_id")) if row.get("item_id") else None,
                    item_code=clean_code(str(row.get("item_code", "")))[:100] if row.get("item_code") else None,
                    item_desc=str(row.get("item_desc", ""))[:500] if row.get("item_desc") else None,
                    cantidad=Decimal(str(row.get("cantidad", 0))) if row.get("cantidad") else Decimal(0),
                    ml_logistic_type=str(row.get("ML_logistic_type", ""))[:50] if row.get("ML_logistic_type") else None,
                    prepara_paquete=int(row.get("PreparaPaquete", 0)) if row.get("PreparaPaquete") else 0,
                )
                db.add(cache_item)
                inserted += 1
            except Exception as e:
                logger.warning("Error insertando fila: %s - %s", row, e)
                continue
        db.commit()
    return inserted


async def sync_pedidos_preparacion() -> dict:
    """
    Sincroniza pedidos en preparación desde la query 67 del ERP.
    Reemplaza la lista entera con los datos nuevos.
    Usa un lock para evitar ejecuciones simultáneas.

    No tiene ninguna conexión abierta mientras espera al ERP, y la parte de base corre en un hilo aparte:
    si tiene que esperar a otro que escribe, la API sigue contestando.
    """
    # Intentar adquirir el lock - si otro proceso está sincronizando, retorna inmediatamente
    if _sync_lock.locked():
        logger.debug("Ya hay una sincronización en progreso, saltando...")
        return {"status": "skipped", "message": "Sincronización ya en progreso", "count": 0}

    async with _sync_lock:
        logger.debug("Sincronizando pedidos en preparación...")

        try:
            # 1. Obtener datos del ERP via gbp-parser (NO necesita DB)
            logger.debug("Consultando query 67 via gbp-parser...")
            data = await fetch_query_67()

            if not data:
                logger.warning("No se obtuvieron datos de la query 67")
                return {"status": "warning", "message": "No data returned", "count": 0}

            logger.debug("Recibidos %d registros", len(data))

            # 2. Reemplazar la lista, fuera del event loop
            inserted = await asyncio.to_thread(replace_cache, data)

            logger.debug("Sincronización completada: %d registros insertados", inserted)

            return {"status": "success", "count": inserted, "timestamp": datetime.now().isoformat()}

        except httpx.HTTPStatusError as e:
            logger.error("Error HTTP: %s - %s", e.response.status_code, e.response.text)
            return {"status": "error", "message": f"HTTP error: {e.response.status_code}"}
        except Exception as e:
            logger.error("Error en sincronización: %s", e)
            return {"status": "error", "message": str(e)}


async def main():
    """Punto de entrada para ejecución manual"""
    result = await sync_pedidos_preparacion()
    logger.info("Resultado: %s", result)


if __name__ == "__main__":
    asyncio.run(main())
