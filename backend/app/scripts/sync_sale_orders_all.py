"""
Script para sincronizar ÓRDENES DE VENTA del ERP (Sale Orders).
Diseñado para ejecutarse cada 5-10 minutos para datos casi en tiempo real.

Tablas sincronizadas:
- tbSaleOrderHeader (cabecera de órdenes)
- tbSaleOrderDetail (detalle de órdenes)
- tbSaleOrderHeaderHistory (historial de cabecera)
- tbSaleOrderDetailHistory (historial de detalle)

Ejecutar:
    python -m app.scripts.sync_sale_orders_all
    python -m app.scripts.sync_sale_orders_all --days 7
    python -m app.scripts.sync_sale_orders_all --days 1  # Solo hoy
"""

import sys
import os
from pathlib import Path

if __name__ == "__main__":
    backend_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

    # Cargar variables de entorno desde .env
    from dotenv import load_dotenv

    env_path = Path(backend_path) / ".env"
    load_dotenv(dotenv_path=env_path)

import argparse
import httpx
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, date
from sqlalchemy.orm import Session
from sqlalchemy import and_
from app.core.database import SessionLocal, get_background_db
from app.models.sale_order_header import SaleOrderHeader
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header_history import SaleOrderHeaderHistory
from app.models.sale_order_detail_history import SaleOrderDetailHistory
from app.scripts._single_run import (
    async_write_turn,
    error_text,
    is_deadlock,
    record_failure,
    record_rows,
    retry_deadlock_once,
    single_run,
)
from app.services.gbp.lectura import DIAS_SIEMPRE_CON_DATOS, erp_rows
from app.services.sale_orders.superseded import detail_tracking_values, mark_superseded_lines

# URL del endpoint gbp-parser
GBP_PARSER_URL = "http://localhost:8002/api/gbp-parser"


def parse_dt(val: str | None) -> datetime | None:
    """Parse fecha del ERP. Soporta ISO format y US format con AM/PM."""
    if not val:
        return None
    try:
        return datetime.fromisoformat(val.replace("T", " ").replace("Z", ""))
    except ValueError:
        pass
    # Fallback: US format "3/3/2026 4:00:59 PM" del GBP
    from dateutil import parser as dateutil_parser

    try:
        return dateutil_parser.parse(val)
    except (ValueError, TypeError):
        return None


def _write_headers(db: Session, data: list[dict]) -> tuple[int, int, int]:
    """Upserts GBP's headers and commits: (new, updated, errors). A deadlock is raised, for the caller to repeat it."""
    nuevos = 0
    actualizados = 0
    errores = 0

    for record in data:
        try:
            comp_id = record.get("comp_id")
            bra_id = record.get("bra_id")
            soh_id = record.get("soh_id")

            if not all([comp_id, bra_id, soh_id]):
                errores += 1
                continue

            # Buscar existente
            existente = (
                db.query(SaleOrderHeader)
                .filter(
                    and_(
                        SaleOrderHeader.comp_id == comp_id,
                        SaleOrderHeader.bra_id == bra_id,
                        SaleOrderHeader.soh_id == soh_id,
                    )
                )
                .first()
            )

            # Datos principales + campos necesarios para traza/envíos
            datos = {
                "comp_id": comp_id,
                "bra_id": bra_id,
                "soh_id": soh_id,
                "soh_cd": parse_dt(record.get("soh_cd")),
                "soh_deliverydate": parse_dt(record.get("soh_deliveryDate")),
                "cust_id": record.get("cust_id"),
                "sm_id": record.get("sm_id"),
                "st_id": record.get("st_id"),
                "soh_total": record.get("soh_total"),
                "soh_quotation": record.get("soh_quotation"),
                "soh_observation1": record.get("soh_observation1"),
                "soh_observation2": record.get("soh_observation2"),
                "soh_lastupdate": parse_dt(record.get("soh_lastUpdate")),
                "mlo_id": record.get("mlo_id"),
                "soh_mlid": record.get("soh_MLId"),
                "soh_mlguia": record.get("soh_MLGUIA"),
                "soh_internalannotation": record.get("soh_internalAnnotation"),
                "prli_id": record.get("prli_id"),
                "ssos_id": record.get("ssos_id"),
                "df_id": record.get("df_id"),
                "user_id": record.get("user_id"),
                "stor_id": record.get("stor_id"),
                "soh_deliveryaddress": record.get("soh_deliveryAddress"),
                "soh_mldeliverylabel": record.get("soh_MLdeliveryLabel"),
                # Campos de TiendaNube
                "ws_internalid": record.get("ws_internalID"),
                "tiendanube_number": record.get("tiendaNube_number"),
                # Campo de ML shipping — necesario para cruzar estado ERP en envíos flex
                "mlshippingid": record.get("MLShippingID"),
                # GBP returned the order: it is not gone (clears the sync_archived_orders flag)
                "soh_borrado_en_gbp_at": None,
            }

            if existente:
                for key, value in datos.items():
                    setattr(existente, key, value)
                actualizados += 1
            else:
                nuevo = SaleOrderHeader(**datos)
                db.add(nuevo)
                nuevos += 1

            # Commit cada 500
            if (nuevos + actualizados) % 500 == 0:
                db.commit()

        except Exception as e:
            if is_deadlock(e):
                raise
            errores += 1
            if errores <= 5:
                print(f"\n  ⚠️  Error en registro: {error_text(e)}")
            continue

    db.commit()
    return nuevos, actualizados, errores


async def sync_sale_order_header(db: Session, days: int = 7):
    """
    Sincroniza cabecera de órdenes de venta.

    Args:
        db: Sesión de base de datos
        days: Días hacia atrás para sincronizar (default: 7 para ejecuciones frecuentes)

    Returns:
        tuple: (nuevos, actualizados, errores, set_soh_ids)
    """
    print(f"  📋 Sale Order Header (últimos {days} días)...", end=" ", flush=True)

    try:
        # Fecha desde: día inicial a las 00:00:00
        from_date = (date.today() - timedelta(days=days)).isoformat()
        # Fecha hasta: día SIGUIENTE a las 00:00:00 (incluye todo el día de hoy)
        to_date = (date.today() + timedelta(days=1)).isoformat()

        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.get(
                GBP_PARSER_URL,
                params={
                    "strScriptLabel": "scriptSaleOrderHeader",
                    "updateFromDate": from_date,
                    "updateToDate": to_date,
                },
            )
            response.raise_for_status()
            data = erp_rows(response.json(), always_has_data=days >= DIAS_SIEMPRE_CON_DATOS)

        if not data:
            print("✓ (sin datos)")
            return (0, 0, 0)

        # The orders export writes this table too: the turn starts after GBP's answer, which can take minutes.
        async with async_write_turn("tb_sale_order_header"):
            nuevos, actualizados, errores = retry_deadlock_once(db, lambda: _write_headers(db, data))
        print(f"✓ ({nuevos} nuevos, {actualizados} actualizados, {errores} errores)")
        record_rows("sync_sale_order_header", errores, len(data))
        return (nuevos, actualizados, errores)

    except Exception as e:
        print(f"❌ Error: {error_text(e)}")
        db.rollback()
        record_failure(f"sync_sale_order_header: {error_text(e)}")
        return (0, 0, 0)


async def fetch_order_detail(bra_id: int, soh_id: int) -> list[dict] | None:
    """Every current line of one order (`scriptSaleOrderDetail` with `sohID` + `braID`): the full live set, used to
    confirm a superseded line. None when GBP's answer is not a list."""
    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.get(
            GBP_PARSER_URL,
            params={"strScriptLabel": "scriptSaleOrderDetail", "sohID": soh_id, "braID": bra_id},
        )
        response.raise_for_status()
        data = response.json()
    return data if isinstance(data, list) else None


async def sync_sale_order_detail(db: Session, days: int = 7):
    """
    Sincroniza detalle de órdenes de venta.

    Args:
        db: Sesión de base de datos
        days: Días hacia atrás para sincronizar (default: 7 para ejecuciones frecuentes)
    """
    print(f"  📋 Sale Order Detail (últimos {days} días)...", end=" ", flush=True)

    try:
        # Fecha desde: día inicial a las 00:00:00
        from_date = (date.today() - timedelta(days=days)).isoformat()
        # Fecha hasta: día SIGUIENTE a las 00:00:00 (incluye todo el día de hoy)
        to_date = (date.today() + timedelta(days=1)).isoformat()

        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.get(
                GBP_PARSER_URL,
                params={
                    "strScriptLabel": "scriptSaleOrderDetail",
                    "updateFromDate": from_date,
                    "updateToDate": to_date,
                },
            )
            response.raise_for_status()
            data = erp_rows(response.json(), always_has_data=days >= DIAS_SIEMPRE_CON_DATOS)

        if not data:
            print("✓ (sin datos)")
            return (0, 0, 0)

        nuevos = 0
        actualizados = 0
        errores = 0
        errores_por_tipo = {}

        for record in data:
            try:
                comp_id = record.get("comp_id")
                bra_id = record.get("bra_id")
                soh_id = record.get("soh_id")
                sod_id = record.get("sod_id")

                if not all([comp_id, bra_id, soh_id, sod_id]):
                    errores += 1
                    error_key = "campos_null"
                    errores_por_tipo[error_key] = errores_por_tipo.get(error_key, 0) + 1
                    if errores <= 3:
                        print(f"\n  ⚠️  PKs nulas: comp_id={comp_id}, bra_id={bra_id}, soh_id={soh_id}, sod_id={sod_id}")
                    continue

                existente = (
                    db.query(SaleOrderDetail)
                    .filter(
                        and_(
                            SaleOrderDetail.comp_id == comp_id,
                            SaleOrderDetail.bra_id == bra_id,
                            SaleOrderDetail.soh_id == soh_id,
                            SaleOrderDetail.sod_id == sod_id,
                        )
                    )
                    .first()
                )

                # Mapear solo columnas que EXISTEN en el modelo
                datos = {
                    "comp_id": comp_id,
                    "bra_id": bra_id,
                    "soh_id": soh_id,
                    "sod_id": sod_id,
                    "item_id": record.get("item_id"),
                    "sod_qty": record.get("sod_qty"),
                    "sod_price": record.get("sod_price"),
                    "prli_id": record.get("prli_id"),
                    "sod_priority": record.get("sod_priority"),
                    "sod_detail": record.get("sod_detail"),
                    "curr_id": record.get("curr_id"),
                    "sod_initqty": record.get("sod_initqty"),
                    "stor_id": record.get("stor_id"),
                    "user_id": record.get("user_id"),
                    "sod_quotation": record.get("sod_quotation"),
                    "sod_itemdiscount": record.get("sod_itemdiscount"),
                    "sod_cost": record.get("sod_cost"),
                    "mlo_id": record.get("mlo_id"),
                    "sod_itemdesc": record.get("sod_itemdesc"),
                    "sod_discountbyitem": record.get("sod_discountbyitem"),
                    "sod_discountbytotal": record.get("sod_discountbytotal"),
                    # isEditing / insertDate / lastUpdate / item origin; a line GBP returns is live again
                    **detail_tracking_values(record, parse_dt),
                }

                if existente:
                    for key, value in datos.items():
                        setattr(existente, key, value)
                    actualizados += 1
                else:
                    nuevo = SaleOrderDetail(**datos)
                    db.add(nuevo)
                    nuevos += 1

                # Commit cada 100 para detectar errores más rápido
                if (nuevos + actualizados) % 100 == 0:
                    try:
                        db.commit()
                    except Exception as commit_err:
                        db.rollback()
                        errores += 1
                        record_failure(f"commit de sync_sale_order_detail: {error_text(commit_err)}")
                        error_key = type(commit_err).__name__
                        errores_por_tipo[error_key] = errores_por_tipo.get(error_key, 0) + 1
                        if errores <= 3:
                            print(f"\n  ⚠️  Error en commit: {error_text(commit_err)}")

            except Exception as e:
                errores += 1
                error_key = type(e).__name__
                errores_por_tipo[error_key] = errores_por_tipo.get(error_key, 0) + 1
                if errores <= 3:
                    print(f"\n  ⚠️  Error: {error_text(e)}")
                continue

        try:
            db.commit()
        except Exception as e:
            db.rollback()
            record_failure(f"commit final de sync_sale_order_detail: {error_text(e)}")
            if errores_por_tipo:
                print(f"\n  📊 Errores por tipo: {errores_por_tipo}")
        print(f"✓ ({nuevos} nuevos, {actualizados} actualizados, {errores} errores)")

        # Lines GBP replaced when the order was re-saved: flagged, never deleted. Only orders in this answer.
        try:
            outcomes = await mark_superseded_lines(db, data, fetch_order_detail, parse_dt)
            db.commit()
            marcadas = sum(len(o.marked) for o in outcomes)
            omitidos = sum(1 for o in outcomes if o.skipped_reason)
            if outcomes:
                print(f"  🔁 Líneas reemplazadas marcadas: {marcadas} ({omitidos} pedidos sin confirmar)")
        except Exception as e:
            db.rollback()
            print(f"\n  ⚠️  Error marcando líneas reemplazadas: {error_text(e)}")
            record_failure(f"líneas reemplazadas: {error_text(e)}")
        record_rows("sync_sale_order_detail", errores, len(data))
        return (nuevos, actualizados, errores)

    except Exception as e:
        print(f"❌ Error: {error_text(e)}")
        db.rollback()
        record_failure(f"sync_sale_order_detail: {error_text(e)}")
        return (0, 0, 0)


async def sync_sale_order_header_history(db: Session, days: int = 7):
    """
    Sincroniza historial de cabecera de órdenes.

    Args:
        db: Sesión de base de datos
        days: Días hacia atrás para sincronizar (default: 7 para ejecuciones frecuentes)
    """
    print(f"  📜 Sale Order Header History (últimos {days} días)...", end=" ", flush=True)

    try:
        # Fecha desde: día inicial a las 00:00:00
        from_date = (date.today() - timedelta(days=days)).isoformat()
        # Fecha hasta: día SIGUIENTE a las 00:00:00 (incluye todo el día de hoy)
        to_date = (date.today() + timedelta(days=1)).isoformat()

        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.get(
                GBP_PARSER_URL,
                params={
                    "strScriptLabel": "scriptSaleOrderHeaderHistory",
                    "updateFromDate": from_date,
                    "updateToDate": to_date,
                },
            )
            response.raise_for_status()
            data = erp_rows(response.json(), always_has_data=days >= DIAS_SIEMPRE_CON_DATOS)

        if not data:
            print("✓ (sin datos)")
            return (0, 0, 0)

        nuevos = 0
        actualizados = 0
        errores = 0

        for record in data:
            try:
                comp_id = record.get("comp_id")
                bra_id = record.get("bra_id")
                soh_id = record.get("soh_id")
                sohh_id = record.get("sohh_id")

                if not all([comp_id, bra_id, soh_id, sohh_id]):
                    errores += 1
                    continue

                existente = (
                    db.query(SaleOrderHeaderHistory)
                    .filter(
                        and_(
                            SaleOrderHeaderHistory.comp_id == comp_id,
                            SaleOrderHeaderHistory.bra_id == bra_id,
                            SaleOrderHeaderHistory.soh_id == soh_id,
                            SaleOrderHeaderHistory.sohh_id == sohh_id,
                        )
                    )
                    .first()
                )

                # Mapear TODAS las columnas del JSON al modelo
                datos = {
                    "comp_id": comp_id,
                    "bra_id": bra_id,
                    "soh_id": soh_id,
                    "sohh_id": sohh_id,
                    "sohh_typeofhistory": record.get("sohh_TypeOfHistory"),
                    "soh_cd": parse_dt(record.get("soh_cd")),
                    "soh_deliverydate": parse_dt(record.get("soh_deliveryDate")),
                    "soh_observation1": record.get("soh_observation1"),
                    "soh_observation2": record.get("soh_observation2"),
                    "soh_observation3": record.get("soh_observation3"),
                    "soh_observation4": record.get("soh_observation4"),
                    "soh_quotation": record.get("soh_quotation"),
                    "sm_id": record.get("sm_id"),
                    "cust_id": record.get("cust_id"),
                    "st_id": record.get("st_id"),
                    "disc_id": record.get("disc_id"),
                    "dl_id": record.get("dl_id"),
                    "soh_lastupdate": parse_dt(record.get("soh_lastUpdate")),
                    "soh_limitdate": parse_dt(record.get("soh_limitDate")),
                    "tt_id": record.get("tt_id"),
                    "tt_class": record.get("tt_class"),
                    "soh_statusof": record.get("soh_StatusOf"),
                    "user_id": record.get("user_id"),
                    "soh_isediting": record.get("soh_isEditing"),
                    "soh_iseditingcd": parse_dt(record.get("soh_isEditingCd")),
                    "df_id": record.get("df_id"),
                    "soh_total": record.get("soh_total"),
                    "ssos_id": record.get("ssos_id"),
                    "soh_exchangetocustomercurrency": record.get("soh_ExchangeToCustomerCurrency"),
                    "soh_customercurrency": record.get("soh_CustomerCurrency"),
                    "soh_discount": record.get("soh_discount"),
                    "soh_packagesqty": record.get("soh_packagesQty"),
                    "soh_internalannotation": record.get("soh_internalAnnotation"),
                    "curr_id4exchange": record.get("curr_id4Exchange"),
                    "curr_idexchange": record.get("curr_idExchange"),
                    "soh_atotal": record.get("soh_ATotal"),
                    "soh_incash": record.get("soh_inCash"),
                    "ct_transaction": record.get("ct_transaction"),
                    "sohh_cd": parse_dt(record.get("sohh_cd")),
                    "sohh_user_id": record.get("sohh_user_id"),
                    "soh_mlquestionsandanswers": record.get("soh_MLQuestionsAndAnswers"),
                    "soh_mlid": record.get("soh_MLId"),
                    "soh_mlguia": record.get("soh_MLGUIA"),
                    "ws_paymentgatewaystatusid": record.get("ws_paymentGateWayStatusID"),
                    "soh_deliveryaddress": record.get("soh_deliveryAddress"),
                    "stor_id": record.get("stor_id"),
                    "mlo_id": record.get("mlo_id"),
                    "soh_note4externaluse": record.get("soh_note4ExternalUse"),
                    "sohh_ispackingofpreinvoice": record.get("sohh_isPackingOfPreInvoice"),
                    "soh_uniqueid": record.get("soh_uniqueID"),
                }

                if existente:
                    for key, value in datos.items():
                        setattr(existente, key, value)
                    actualizados += 1
                else:
                    nuevo = SaleOrderHeaderHistory(**datos)
                    db.add(nuevo)
                    nuevos += 1

                if (nuevos + actualizados) % 500 == 0:
                    db.commit()

            except Exception as e:
                errores += 1
                # Loggear primeros 10 errores Y cualquier error del pedido 10280
                if errores <= 10 or soh_id == 10280:
                    print(f"\n  ⚠️  Error en soh_id={soh_id}: {error_text(e)}")
                continue

        db.commit()
        print(f"✓ ({nuevos} nuevos, {actualizados} actualizados)")
        record_rows("sync_sale_order_header_history", errores, len(data))
        return (nuevos, actualizados, 0)

    except Exception as e:
        print(f"❌ Error: {error_text(e)}")
        db.rollback()
        record_failure(f"sync_sale_order_header_history: {error_text(e)}")
        return (0, 0, 0)


async def sync_sale_order_detail_history(db: Session, days: int = 7):
    """
    Sincroniza historial de detalle de órdenes.

    Args:
        db: Sesión de base de datos
        days: Días hacia atrás para sincronizar (default: 7 para ejecuciones frecuentes)
    """
    print(f"  📜 Sale Order Detail History (últimos {days} días)...", end=" ", flush=True)

    try:
        # Fecha desde: día inicial a las 00:00:00
        from_date = (date.today() - timedelta(days=days)).isoformat()
        # Fecha hasta: día SIGUIENTE a las 00:00:00 (incluye todo el día de hoy)
        to_date = (date.today() + timedelta(days=1)).isoformat()

        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.get(
                GBP_PARSER_URL,
                params={"strScriptLabel": "scriptSaleOrderDetailHistory", "fromDate": from_date, "toDate": to_date},
            )
            response.raise_for_status()
            data = erp_rows(response.json(), always_has_data=days >= DIAS_SIEMPRE_CON_DATOS)

        if not data:
            print("✓ (sin datos)")
            return (0, 0, 0)

        nuevos = 0
        actualizados = 0
        errores = 0

        for record in data:
            try:
                comp_id = record.get("comp_id")
                bra_id = record.get("bra_id")
                soh_id = record.get("soh_id")
                sohh_id = record.get("sohh_id")
                sod_id = record.get("sod_id")

                if not all([comp_id, bra_id, soh_id, sohh_id, sod_id]):
                    errores += 1
                    continue

                existente = (
                    db.query(SaleOrderDetailHistory)
                    .filter(
                        and_(
                            SaleOrderDetailHistory.comp_id == comp_id,
                            SaleOrderDetailHistory.bra_id == bra_id,
                            SaleOrderDetailHistory.soh_id == soh_id,
                            SaleOrderDetailHistory.sohh_id == sohh_id,
                            SaleOrderDetailHistory.sod_id == sod_id,
                        )
                    )
                    .first()
                )

                # Mapear TODAS las columnas del JSON al modelo
                datos = {
                    "comp_id": comp_id,
                    "bra_id": bra_id,
                    "soh_id": soh_id,
                    "sohh_id": sohh_id,
                    "sod_id": sod_id,
                    "sod_priority": record.get("sod_priority"),
                    "item_id": record.get("item_id"),
                    "sod_itemdesc": record.get("sod_itemDesc"),
                    "sod_detail": record.get("sod_detail"),
                    "curr_id": record.get("curr_id"),
                    "sod_initqty": record.get("sod_initQty"),
                    "sod_qty": record.get("sod_qty"),
                    "prli_id": record.get("prli_id"),
                    "sod_price": record.get("sod_price"),
                    "stor_id": record.get("stor_id"),
                    "sod_lastupdate": parse_dt(record.get("sod_lastUpdate")),
                    "sod_isediting": record.get("sod_isEditing"),
                    "sod_insertdate": parse_dt(record.get("sod_insertDate")),
                    "user_id": record.get("user_id"),
                    "sod_cost": record.get("sod_cost"),
                    "sod_note2": record.get("sod_note2"),
                    "sod_itemdiscount": record.get("sod_itemDiscount"),
                    "sod_isparentassociate": record.get("sod_isParentAssociate"),
                    "sod_ismade": record.get("sod_isMade"),
                    "sod_expirationdate": parse_dt(record.get("sod_expirationDate")),
                    "sod_mlcost": record.get("sod_MLCost"),
                    "mlo_id": record.get("mlo_id"),
                    "sod_mecost": record.get("sod_MECost"),
                    "sod_mpcost": record.get("sod_MPCost"),
                    "sod_isdivided": record.get("sod_isDivided"),
                    "sod_isdivided_costcoeficient": record.get("sod_isDivided_costCoeficient"),
                }

                if existente:
                    for key, value in datos.items():
                        setattr(existente, key, value)
                    actualizados += 1
                else:
                    nuevo = SaleOrderDetailHistory(**datos)
                    db.add(nuevo)
                    nuevos += 1

                if (nuevos + actualizados) % 500 == 0:
                    db.commit()

            except Exception as e:
                errores += 1
                if (nuevos + actualizados) < 5:
                    print(f"\n  ⚠️  Error en registro: {error_text(e)}")
                continue

        db.commit()
        print(f"✓ ({nuevos} nuevos, {actualizados} actualizados)")
        record_rows("sync_sale_order_detail_history", errores, len(data))
        return (nuevos, actualizados, 0)

    except Exception as e:
        print(f"❌ Error: {error_text(e)}")
        db.rollback()
        record_failure(f"sync_sale_order_detail_history: {error_text(e)}")
        return (0, 0, 0)


async def _in_turn(table: str, step: Callable[[], Awaitable[tuple[int, int, int]]]) -> tuple[int, int, int]:
    """Runs a step in the turn of its table. If the turn does not come only this step fails: the others still run."""
    try:
        async with async_write_turn(table):
            return await step()
    except TimeoutError as e:
        print(f"❌ {e}")
        record_failure(str(e))
        return (0, 0, 0)


async def main_async(days: int = 7):
    """
    Función principal async.

    Cuando corre como background task dentro de uvicorn, usa get_background_db()
    para abrir/cerrar una sesión por cada tabla — no retiene conexiones del pool
    durante toda la sincronización.

    Cuando corre como script standalone (python -m), usa SessionLocal() con
    NullPool (detectado automáticamente por _is_script_context()).

    Args:
        days: Días hacia atrás para sincronizar (default: 7 para ejecuciones frecuentes)
    """
    from app.core.database import _is_script_context

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("=" * 60)
    print(f"SYNC SALE ORDERS (últimos {days} días) - {timestamp}")
    print("=" * 60)

    if _is_script_context():
        # Script standalone: una sola sesión (NullPool, no compite con nadie)
        db = SessionLocal()
        try:
            result_header = await sync_sale_order_header(db, days)
            result_detail = await _in_turn("tb_sale_order_detail", lambda: sync_sale_order_detail(db, days))
            result_header_hist = await _in_turn(
                "tb_sale_order_header_history", lambda: sync_sale_order_header_history(db, days)
            )
            result_detail_hist = await _in_turn(
                "tb_sale_order_detail_history", lambda: sync_sale_order_detail_history(db, days)
            )
        except Exception as e:
            print(f"\n❌ Error durante la sincronización: {error_text(e)}", file=sys.stderr)
            db.rollback()
            sys.exit(1)
        finally:
            db.close()
    else:
        # Background task en uvicorn: sesión corta por tabla para no drenar el pool
        with get_background_db() as db:
            result_header = await sync_sale_order_header(db, days)

        with get_background_db() as db:
            result_detail = await _in_turn("tb_sale_order_detail", lambda: sync_sale_order_detail(db, days))

        with get_background_db() as db:
            result_header_hist = await _in_turn(
                "tb_sale_order_header_history", lambda: sync_sale_order_header_history(db, days)
            )

        with get_background_db() as db:
            result_detail_hist = await _in_turn(
                "tb_sale_order_detail_history", lambda: sync_sale_order_detail_history(db, days)
            )

    print("\n" + "=" * 60)
    print("✅ SINCRONIZACIÓN COMPLETADA")
    print("=" * 60)
    print(f"Sale Order Header: {result_header[0]} nuevos, {result_header[1]} actualizados")
    print(f"Sale Order Detail: {result_detail[0]} nuevos, {result_detail[1]} actualizados")
    print(f"Header History: {result_header_hist[0]} nuevos, {result_header_hist[1]} actualizados")
    print(f"Detail History: {result_detail_hist[0]} nuevos, {result_detail_hist[1]} actualizados")


def main():
    parser = argparse.ArgumentParser(description="Sync Sale Orders desde ERP")
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Días hacia atrás para sincronizar (default: 7 para ejecuciones cada 5-10 min)",
    )
    args = parser.parse_args()

    import asyncio

    asyncio.run(main_async(args.days))


if __name__ == "__main__":
    with single_run(__file__):
        main()
