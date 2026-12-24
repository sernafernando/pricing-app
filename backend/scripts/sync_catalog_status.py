#!/usr/bin/env python
"""
Script para sincronizar el estado de competencia en catálogos de MercadoLibre
Consulta directamente la BD del ml-webhook para obtener los status actualizados
"""

import sys
import os

# Agregar el directorio backend al path para imports
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, backend_dir)

# Cargar variables de entorno del .env (buscar en el directorio backend)
from dotenv import load_dotenv

dotenv_path = os.path.join(backend_dir, ".env")
load_dotenv(dotenv_path)

from sqlalchemy import create_engine, text
from app.core.database import SessionLocal
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_catalog_status import MLCatalogStatus
from app.scripts._single_run import record_failure, record_rows, single_run
from datetime import datetime
import logging
import re

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def ml_webhook_db_url() -> str:
    """La base de ml-webhook está en el mismo servidor que pricing_db: misma conexión, otra base."""
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        sys.exit("❌ No se encontró DATABASE_URL en las variables de entorno")
    match = re.match(r"postgresql://([^:]+):([^@]+)@([^/]+)/(.+)", database_url)
    if not match:
        sys.exit("❌ No se pudo parsear DATABASE_URL")
    user, password, host, _db = match.groups()
    return f"postgresql://{user}:{password}@{host}/mlwebhook"


def sync_catalog_status(mla_id: str = None):
    """
    Sincroniza el estado de competencia en catálogos para publicaciones de ML
    Consulta la API del webhook que actualiza ml_previews automáticamente

    Args:
        mla_id: Si se proporciona, sincroniza solo ese item. Si no, sincroniza todos.
    """
    db_pricing = SessionLocal()

    try:
        # Obtener publicaciones de catálogo desde itempublicados
        query = db_pricing.query(MercadoLibreItemPublicado).filter(
            MercadoLibreItemPublicado.mlp_catalog_listing == True,
            MercadoLibreItemPublicado.mlp_catalog_product_id.isnot(None),
        )

        if mla_id:
            query = query.filter(MercadoLibreItemPublicado.mlp_publicationID == mla_id)

        publicaciones = query.all()

        logger.info(f"Encontradas {len(publicaciones)} publicaciones de catálogo...")

        sincronizadas = 0
        sin_datos = 0
        errores = []

        # Conectar a la BD del webhook
        engine_webhook = create_engine(ml_webhook_db_url())

        logger.info("Consultando ml_previews en batch...")

        # Crear lista de MLAs
        mla_list = [pub.mlp_publicationID for pub in publicaciones]

        with engine_webhook.connect() as conn_webhook:
            # Hacer una sola query para todos los MLAs
            results = conn_webhook.execute(
                text("""
                    SELECT
                        SUBSTRING(resource FROM '/items/(.+)/price_to_win') as mla,
                        price,
                        status,
                        winner,
                        winner_price
                    FROM ml_previews
                    WHERE resource LIKE '/items/%/price_to_win%'
                    AND SUBSTRING(resource FROM '/items/(.+)/price_to_win') = ANY(:mla_list)
                """),
                {"mla_list": mla_list},
            ).fetchall()

            logger.info(f"Encontrados {len(results)} registros con status en ml_previews")

            # Crear diccionario de resultados
            results_dict = {}
            for row in results:
                mla, price, status, winner, winner_price = row
                if status:  # Solo si tiene status
                    results_dict[mla] = {
                        "price": price,
                        "status": status,
                        "winner": winner,
                        "winner_price": winner_price,
                    }

            # Procesar cada publicación
            fecha_consulta = datetime.now()

            for pub in publicaciones:
                try:
                    mla = pub.mlp_publicationID

                    if mla not in results_dict:
                        sin_datos += 1
                        continue

                    data = results_dict[mla]

                    # Guardar en base de datos pricing
                    catalog_status = MLCatalogStatus(
                        mla=mla,
                        catalog_product_id=pub.mlp_catalog_product_id,
                        status=data["status"],
                        current_price=float(data["price"]) if data["price"] else None,
                        price_to_win=None,
                        visit_share=None,
                        consistent=None,
                        competitors_sharing_first_place=None,
                        winner_mla=data["winner"],
                        winner_price=float(data["winner_price"]) if data["winner_price"] else None,
                        fecha_consulta=fecha_consulta,
                    )

                    db_pricing.add(catalog_status)
                    sincronizadas += 1

                    if sincronizadas % 500 == 0:
                        logger.info(f"✓ {sincronizadas} sincronizadas")

                except Exception as e:
                    logger.error(f"Error sincronizando {pub.mlp_publicationID}: {e}")
                    errores.append(f"{pub.mlp_publicationID}: {str(e)}")

        engine_webhook.dispose()

        db_pricing.commit()

        logger.info(f"\n{'=' * 60}")
        logger.info("Sincronización completada:")
        logger.info(f"  - Total publicaciones de catálogo: {len(publicaciones)}")
        logger.info(f"  - Sincronizadas: {sincronizadas}")
        logger.info(f"  - Sin datos en webhook: {sin_datos}")
        logger.info(f"  - Errores: {len(errores)}")

        if errores[:5]:  # Mostrar primeros 5 errores
            logger.error("\nPrimeros errores:")
            for err in errores[:5]:
                logger.error(f"  - {err}")

        logger.info(f"{'=' * 60}\n")

        record_rows("estado de catálogo", len(errores), len(errores) + sincronizadas)
        if sin_datos and sin_datos == len(publicaciones):
            record_failure(f"ml-webhook no tiene el estado de ninguna de las {sin_datos} publicaciones de catálogo")

    finally:
        db_pricing.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Sincronizar catalog status de MercadoLibre")
    parser.add_argument("--mla", type=str, help="MLA específico a sincronizar (opcional)")

    args = parser.parse_args()

    with single_run(__file__):
        sync_catalog_status(args.mla)
