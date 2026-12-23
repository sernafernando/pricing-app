"""
Script para sincronización incremental de transacciones comerciales
Sincroniza solo las transacciones nuevas desde el último ct_transaction

Ejecutar desde el directorio backend:
    cd /var/www/html/pricing-app/backend
    python -m app.scripts.sync_commercial_transactions_incremental
"""

import sys
import os

if __name__ == "__main__":
    backend_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

import asyncio
import httpx
from datetime import datetime
from sqlalchemy.orm import Session
from sqlalchemy import func
from app.core.database import SessionLocal

# Importar todos los modelos para evitar problemas de dependencias circulares
import app.models  # noqa
from app.models.commercial_transaction import CommercialTransaction
from app.services.ct_cabecera_gbp import cabecera_desde_gbp, insertar_si_falta
from app.scripts._single_run import record_failure


async def sync_transacciones_incrementales(db: Session, batch_size: int = 1000):
    """
    Sincroniza transacciones comerciales de forma incremental
    Solo trae las transacciones nuevas desde el último ct_transaction
    """

    # Obtener el último ct_transaction sincronizado
    ultimo_ct = db.query(func.max(CommercialTransaction.ct_transaction)).scalar()

    if ultimo_ct is None:
        print("⚠️  No hay transacciones en la base de datos.")
        print("   Ejecuta primero sync_commercial_transactions_2025.py para la carga inicial")
        return 0, 0, 0

    print(f"📊 Último ct_transaction en BD: {ultimo_ct}")
    print("🔄 Buscando transacciones nuevas...\n")

    # Pool-safety: the `max(ct_transaction)` probe above opened a read transaction on
    # `db`. Release it BEFORE the HTTP call below, which targets our own API
    # (`/api/gbp-parser`) with a 120s timeout -- the very value of
    # `idle_in_transaction_session_timeout`, so a slow ERP would have PostgreSQL kill
    # this session right at the boundary. Holding it also pins a PgBouncer server
    # connection while the request we issue consumes a second one from the API pool.
    # Only the read above is pending, so committing here discards no work.
    db.commit()

    try:
        # El endpoint necesita fechas, pero usaremos un rango amplio
        # y filtraremos por ct_transaction en el código
        hoy = datetime.now()
        desde = hoy.replace(day=1).strftime("%Y-%m-%d")  # Primer día del mes actual
        hasta = hoy.strftime("%Y-%m-%d")

        # Llamar al endpoint externo
        url = "http://localhost:8002/api/gbp-parser"
        params = {"strScriptLabel": "scriptCommercial", "fromDate": desde, "toDate": hasta}

        print(f"📅 Consultando API desde {desde} hasta {hasta}...")

        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            transacciones_data = response.json()

        if not isinstance(transacciones_data, list):
            print("❌ Respuesta inválida del endpoint externo")
            record_failure("transacciones: respuesta inválida del ERP")
            return 0, 0, 0

        # Verificar si el API devuelve error
        if len(transacciones_data) == 1 and "Column1" in transacciones_data[0]:
            print("   ⚠️  No hay datos disponibles")
            return 0, 0, 0

        # Filtrar solo transacciones nuevas (ct_transaction > ultimo_ct)
        transacciones_nuevas = [
            t for t in transacciones_data if t.get("ct_transaction") and t.get("ct_transaction") > ultimo_ct
        ]

        if not transacciones_nuevas:
            print("✅ No hay transacciones nuevas. Base de datos actualizada.")
            return 0, 0, 0

        print(f"   Encontradas {len(transacciones_nuevas)} transacciones nuevas")
        print(
            f"   Rango: {min(t.get('ct_transaction') for t in transacciones_nuevas)} - {max(t.get('ct_transaction') for t in transacciones_nuevas)}\n"
        )

        # Insertar transacciones nuevas
        transacciones_insertadas = 0
        transacciones_errores = 0

        for trans_json in sorted(transacciones_nuevas, key=lambda t: t["ct_transaction"]):
            try:
                # Una fila con error no descarta las anteriores; una que ya trajo otro job no es un error.
                if not insertar_si_falta(db, cabecera_desde_gbp(trans_json)):
                    continue
                transacciones_insertadas += 1

                # Commit cada 50 transacciones
                if transacciones_insertadas % 50 == 0:
                    db.commit()
                    print(f"   ✓ {transacciones_insertadas} transacciones insertadas...")

            except Exception as e:
                print(f"   ⚠️  Error procesando transacción {trans_json.get('ct_transaction')}: {str(e)}")
                transacciones_errores += 1

        # Commit final
        db.commit()
        if transacciones_errores:
            record_failure(f"transacciones: {transacciones_errores} filas con error")

        # Obtener nuevo máximo
        nuevo_max = db.query(func.max(CommercialTransaction.ct_transaction)).scalar()

        print("\n✅ Sincronización completada!")
        print(f"   Insertadas: {transacciones_insertadas}")
        print(f"   Errores: {transacciones_errores}")
        print(f"   Nuevo ct_transaction máximo: {nuevo_max}")

        return transacciones_insertadas, 0, transacciones_errores

    except httpx.HTTPError as e:
        print(f"❌ Error al consultar API externa: {str(e)}")
        record_failure(f"transacciones: {e}")
        return 0, 0, 0
    except Exception as e:
        db.rollback()
        print(f"❌ Error en sincronización: {str(e)}")
        record_failure(f"transacciones: {e}")
        return 0, 0, 0


async def main():
    """
    Sincronización incremental de transacciones comerciales
    """
    print("🚀 Sincronización incremental de transacciones comerciales")
    print("=" * 60)

    db = SessionLocal()

    try:
        insertadas, actualizadas, errores = await sync_transacciones_incrementales(db)

        print("=" * 60)

    except Exception as e:
        print(f"\n❌ Error general: {str(e)}")
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
