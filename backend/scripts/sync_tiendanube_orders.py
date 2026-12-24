#!/usr/bin/env python3
"""
Script para sincronizar órdenes de TiendaNube desde el ERP.
Usa scriptTiendaNubeOrders via gbp-parser.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

import json

import httpx
from datetime import datetime, date, timedelta
from sqlalchemy.orm import Session
from sqlalchemy import and_
from app.core.database import SessionLocal
from app.models.tienda_nube_order import TiendaNubeOrder
from app.scripts._single_run import record_failure, record_rows, single_run
from app.services.gbp.lectura import DIAS_SIEMPRE_CON_DATOS, erp_rows

GBP_PARSER_URL = "http://localhost:8002/api/gbp-parser"


def _error_corto(error: Exception) -> str:
    """Error class and the first line of the database message, never the SQL parameters: they carry the whole
    order JSON (buyer name, email, phone, address)."""
    origen = getattr(error, "orig", None) or error
    lineas = str(origen).strip().splitlines()
    return f"{type(origen).__name__}: {lineas[0][:200] if lineas else ''}"


def _guardar_registro(db: Session, record: dict) -> str:
    """Upserts one ERP record; returns 'nuevo' or 'actualizado'."""
    comp_id = record.get("comp_id")
    tno_id = record.get("tno_id")

    orden = (
        db.query(TiendaNubeOrder)
        .filter(and_(TiendaNubeOrder.comp_id == comp_id, TiendaNubeOrder.tno_id == tno_id))
        .first()
    )

    # Preparar datos (nombres de campos en minúscula según el modelo)
    orden_data = {
        "comp_id": comp_id,
        "tno_id": tno_id,
        "tno_cd": record.get("tno_cd"),
        "tn_id": record.get("tn_id"),
        "tno_orderid": record.get("tno_orderID"),  # Minúscula: tno_orderid
        "tno_json": record.get("tno_JSon"),  # Minúscula: tno_json
        "bra_id": record.get("bra_id"),
        "soh_id": record.get("soh_id"),
        "cust_id": record.get("cust_id"),
        "tno_iscancelled": record.get("tno_isCancelled"),  # Minúscula: tno_iscancelled
    }

    if orden:
        for key, value in orden_data.items():
            if key not in ["comp_id", "tno_id"]:  # No actualizar PK
                setattr(orden, key, value)
        resultado = "actualizado"
    else:
        orden = TiendaNubeOrder(**orden_data)
        db.add(orden)
        resultado = "nuevo"

    # IMPORTANTE: Actualizar tb_sale_order_header con datos de TiendaNube
    if orden_data.get("soh_id") and orden_data.get("bra_id"):
        from app.models.sale_order_header import SaleOrderHeader

        header = (
            db.query(SaleOrderHeader)
            .filter(
                and_(SaleOrderHeader.soh_id == orden_data["soh_id"], SaleOrderHeader.bra_id == orden_data["bra_id"])
            )
            .first()
        )

        if header:
            # Extraer número de orden desde el JSON
            tn_number = None
            if orden_data.get("tno_json"):
                try:
                    tn_data = json.loads(orden_data["tno_json"])
                    tn_number = str(tn_data.get("number", ""))
                except (ValueError, TypeError, AttributeError):
                    pass

            header.ws_internalid = str(orden_data.get("tno_orderid", ""))
            if tn_number:
                header.tiendanube_number = tn_number
    return resultado


def procesar_registros(db: Session, data: list) -> dict:
    """Upserts every record, each inside its own savepoint: a record that fails (e.g. a value that does not fit its
    column) is rolled back alone and counted, and the rest of the batch is still stored. Commits every 100 records;
    the caller commits the rest."""
    conteo = {"nuevos": 0, "actualizados": 0, "errores": 0}
    for record in data:
        tno_id = record.get("tno_id")
        if not record.get("comp_id") or not tno_id:
            print(f"⚠️  Registro sin comp_id o tno_id (tno_id={tno_id})")
            conteo["errores"] += 1
            continue
        try:
            with db.begin_nested():
                resultado = _guardar_registro(db, record)
        except Exception as e:
            print(f"❌ Error procesando registro {tno_id}: {_error_corto(e)}")
            conteo["errores"] += 1
            continue
        conteo["nuevos" if resultado == "nuevo" else "actualizados"] += 1

        # Commit cada 100 registros
        if (conteo["nuevos"] + conteo["actualizados"]) % 100 == 0:
            db.commit()
            print(f"  Procesados: {conteo['nuevos'] + conteo['actualizados']}...")
    return conteo


def sync_tiendanube_orders(from_date: date = None, to_date: date = None):
    """
    Sincroniza órdenes de TiendaNube desde el ERP.

    Args:
        from_date: Fecha desde (default: últimos 30 días)
        to_date: Fecha hasta (default: hoy)
    """
    # Por defecto, últimos 30 días
    if not from_date:
        from_date = date.today() - timedelta(days=30)
    if not to_date:
        # Agregar 1 día para incluir TODO el día de hoy (hasta las 23:59:59)
        to_date = date.today() + timedelta(days=1)

    print(
        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Sincronizando órdenes TiendaNube desde {from_date} hasta {to_date}..."
    )

    db = SessionLocal()

    try:
        # 1. Obtener datos del ERP
        print("Consultando ERP scriptTiendaNubeOrders...")

        response = httpx.post(
            GBP_PARSER_URL,
            json={
                "strScriptLabel": "scriptTiendaNubeOrders",
                "fromDate": from_date.isoformat(),
                "toDate": to_date.isoformat(),
            },
            timeout=120.0,
        )

        if response.status_code != 200:
            print(f"❌ Error HTTP {response.status_code}: {response.text}")
            record_failure(f"órdenes de Tienda Nube: HTTP {response.status_code}")
            return

        try:
            data = erp_rows(response.json(), always_has_data=(to_date - from_date).days >= DIAS_SIEMPRE_CON_DATOS)
        except ValueError as e:
            print(f"❌ {e}")
            record_failure(f"órdenes de Tienda Nube: {e}")
            return

        print(f"✓ Obtenidos {len(data)} registros del ERP")

        # 2. Procesar registros
        conteo = procesar_registros(db, data)

        # Commit final
        db.commit()

        record_rows("órdenes de Tienda Nube", conteo["errores"], len(data))
        print("✅ Sincronización completada:")
        print(f"   - Nuevos: {conteo['nuevos']}")
        print(f"   - Actualizados: {conteo['actualizados']}")
        print(f"   - Errores: {conteo['errores']}")
        print(f"   - Total en DB: {db.query(TiendaNubeOrder).count()}")

    except httpx.HTTPError as e:
        print(f"❌ Error de conexión: {e}")
        record_failure(f"órdenes de Tienda Nube: {e}")
        db.rollback()
    except Exception as e:
        print(f"❌ Error: {_error_corto(e)}")
        record_failure(f"órdenes de Tienda Nube: {_error_corto(e)}")
        db.rollback()
    finally:
        db.close()


if __name__ == "__main__":
    # Sincronizar últimos 30 días por defecto
    with single_run(__file__):
        sync_tiendanube_orders()
