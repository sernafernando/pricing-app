"""
Script para sincronización incremental de item transactions
Sincroniza solo los items nuevos desde el último it_transaction

Ejecutar desde el directorio backend:
    cd /var/www/html/pricing-app/backend
    python -m app.scripts.sync_item_transactions_incremental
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
from app.models.item_transaction import ItemTransaction
from app.scripts._single_run import record_failure
import uuid


async def sync_item_transactions_incremental(db: Session):
    """
    Sincroniza item transactions de forma incremental
    Solo trae los items nuevos desde el último it_transaction
    """

    # Obtener el último it_transaction sincronizado
    ultimo_it = db.query(func.max(ItemTransaction.it_transaction)).scalar()

    if ultimo_it is None:
        print("⚠️  No hay item transactions en la base de datos.")
        print("   Ejecuta primero sync_item_transactions_2025.py para la carga inicial")
        return 0, 0, 0

    print(f"📊 Último it_transaction en BD: {ultimo_it}")
    print("🔄 Buscando item transactions nuevos...\n")

    try:
        # Llamar al endpoint externo usando itTransaction
        url = "http://localhost:8002/api/gbp-parser"
        params = {"strScriptLabel": "scriptItemTransaction", "itTransaction": ultimo_it}

        print(f"📅 Consultando API desde it_transaction > {ultimo_it}...")

        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            items_data = response.json()

        if not isinstance(items_data, list):
            print("❌ Respuesta inválida del endpoint externo")
            record_failure("líneas de comprobantes: respuesta inválida del ERP")
            return 0, 0, 0

        # Verificar si el API devuelve error
        if len(items_data) == 1 and "Column1" in items_data[0]:
            print("   ⚠️  No hay datos disponibles")
            return 0, 0, 0

        if not items_data or len(items_data) == 0:
            print("✅ No hay item transactions nuevos. Base de datos actualizada.")
            return 0, 0, 0

        print(f"   Encontrados {len(items_data)} item transactions nuevos")
        print(
            f"   Rango: {min(i.get('it_transaction') for i in items_data)} - {max(i.get('it_transaction') for i in items_data)}\n"
        )

        # Insertar items nuevos
        items_insertados = 0
        items_errores = 0

        def parse_date(date_str):
            if not date_str:
                return None
            try:
                if isinstance(date_str, str):
                    return datetime.fromisoformat(date_str.replace("Z", "+00:00"))
                return date_str
            except:
                return None

        def to_bool(value):
            """Convierte cualquier valor a booleano"""
            if value is None:
                return False
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            if isinstance(value, str):
                return value.lower() in ("true", "1", "yes", "t")
            return False

        def to_decimal(value):
            """Convierte a decimal, retorna None si no es válido"""
            if value is None or value == "":
                return None
            try:
                return float(value)
            except:
                return None

        def to_int(value):
            """Convierte a entero, retorna None si no es válido"""
            if value is None or value == "":
                return None
            try:
                return int(value)
            except:
                return None

        for item_json in items_data:
            try:
                it_transaction = item_json.get("it_transaction")

                # Procesar GUID
                guid_str = item_json.get("it_packinginvoiceselectedguid")
                guid_value = None
                if guid_str:
                    try:
                        guid_value = uuid.UUID(guid_str)
                    except:
                        pass

                # Crear nuevo item transaction
                item = ItemTransaction(
                    comp_id=to_int(item_json.get("comp_id")),
                    bra_id=to_int(item_json.get("bra_id")),
                    ct_transaction=to_int(item_json.get("ct_transaction")),
                    it_transaction=it_transaction,
                    item_id=to_int(item_json.get("item_id")),
                    it_qty=to_decimal(item_json.get("it_qty")),
                    it_pricewithoothers=to_decimal(item_json.get("it_priceWithOutOthers")),
                    it_price=to_decimal(item_json.get("it_price")),
                    curr_id=to_int(item_json.get("curr_id")),
                    it_exchangetobranchcurrency=to_decimal(item_json.get("it_exchangeToBranchCurrency")),
                    it_priceofcost=to_decimal(item_json.get("it_priceOfCost")),
                    it_priceofcostpp=to_decimal(item_json.get("it_priceOfCostPP")),
                    it_priceofcostlastpurchase=to_decimal(item_json.get("it_priceOfCostLastPurchase")),
                    it_pricebofcost=to_decimal(item_json.get("it_priceBOfCost")),
                    it_pricebofcostpp=to_decimal(item_json.get("it_priceBOfCostPP")),
                    it_pricebofcostlastpurchase=to_decimal(item_json.get("it_priceBOfCostLastPurchase")),
                    it_originalprice=to_decimal(item_json.get("it_OriginalPrice")),
                    it_originalpricecurrency=to_int(item_json.get("it_OriginalPriceCurrency")),
                    it_exchangetooriginalpricecurrency=to_decimal(item_json.get("it_exchangeToOriginalPriceCurrency")),
                    stor_id=to_int(item_json.get("stor_id")),
                    it_storeprevious=to_int(item_json.get("it_storePrevious")),
                    prli_id=to_int(item_json.get("prli_id")),
                    byor_id=to_int(item_json.get("byor_id")),
                    it_isproduction=to_bool(item_json.get("it_isProduction")),
                    it_isassociation=to_bool(item_json.get("it_isAssociation")),
                    it_isassociationgroup=to_bool(item_json.get("it_isAssociationGroup")),
                    it_cd=parse_date(item_json.get("it_cd")),
                    it_packinginvoicepend=to_decimal(item_json.get("it_packingInvoicePend")),
                    it_order=to_int(item_json.get("it_order")),
                    so_id=to_int(item_json.get("so_id")),
                    it_guarantee=to_int(item_json.get("it_guarantee")),
                    it_itemdiscounttotal=to_decimal(item_json.get("it_itemDiscountTotal")),
                    it_totaldiscounttotal=to_decimal(item_json.get("it_totalDiscountTotal")),
                    it_creditint=to_decimal(item_json.get("it_CreditInt")),
                    it_creditintplus=to_decimal(item_json.get("it_CreditIntPlus")),
                    puco_id=to_int(item_json.get("puco_id")),
                    it_poh_bra_id=to_int(item_json.get("it_poh_bra_id")),
                    it_poh_id=to_int(item_json.get("it_poh_id")),
                    it_soh_id=to_int(item_json.get("it_soh_id")),
                    it_sod_id=to_int(item_json.get("it_sod_id")),
                    rmah_id=to_int(item_json.get("rmah_id")),
                    rmad_id=to_int(item_json.get("rmad_id")),
                    it_qty_rma=to_decimal(item_json.get("it_qty_rma")),
                    it_tis_id_aux=to_int(item_json.get("it_tis_id_aux")),
                    it_note1=item_json.get("it_note1"),
                    it_note2=item_json.get("it_note2"),
                    it_packinginvoiceselected=to_decimal(item_json.get("it_packingInvoiceSelected")),
                    it_cancelled=to_bool(item_json.get("it_cancelled")),
                    it_priceb=to_decimal(item_json.get("it_priceB")),
                    it_ismade=to_bool(item_json.get("it_isMade")),
                    it_item_id_origin=to_int(item_json.get("it_item_id_origin")),
                    tmp_tis_id=to_int(item_json.get("tmp_tis_id")),
                    it_packinginvoicependoriginal=to_decimal(item_json.get("it_packingInvoicePendOriginal")),
                    it_packinginvoiceselectedguid=guid_value,
                    it_transaction_original=to_int(item_json.get("it_transaction_original")),
                    it_transaction_nostockdiscount=to_int(item_json.get("it_transaction_NoStockDiscount")),
                    it_salescurrid4exchangetobranchcurrency=to_int(
                        item_json.get("it_SalesCurrId4exchangeToBranchCurrency")
                    ),
                    it_allusetag1=item_json.get("it_AllUseTag1"),
                    it_allusetag2=item_json.get("it_AllUseTag2"),
                    it_allusetag3=item_json.get("it_AllUseTag3"),
                    it_allusetag4=item_json.get("it_AllUseTag4"),
                    it_discount1=to_decimal(item_json.get("it_Discount1")),
                    it_discount2=to_decimal(item_json.get("it_Discount2")),
                    it_discount3=to_decimal(item_json.get("it_Discount3")),
                    it_discount4=to_decimal(item_json.get("it_Discount4")),
                    coslis_id=to_int(item_json.get("coslis_id")),
                    coslis_idb=to_int(item_json.get("coslis_idB")),
                    supp_id=to_int(item_json.get("supp_id")),
                    camp_id=to_int(item_json.get("camp_id")),
                    it_transaction_originalew=to_int(item_json.get("it_transaction_originalEW")),
                    it_isinternaltransfer=to_bool(item_json.get("it_IsInternalTransfer")),
                    it_isrmasuppliercreditnote=to_bool(item_json.get("it_isRMASupplierCreditNote")),
                    it_isfaststockadjustment=to_bool(item_json.get("it_IsFastStockAdjustment")),
                    it_isstockadjustment=to_bool(item_json.get("it_IsStockAdjustment")),
                    it_isstockcontrol=to_bool(item_json.get("it_IsStockControl")),
                    sdlmt_id=to_int(item_json.get("sdlmt_id")),
                    sreas_id=to_int(item_json.get("sreas_id")),
                    it_loannumberofpays=to_int(item_json.get("it_loanNumberOfPays")),
                    sitt_id=to_int(item_json.get("sitt_id")),
                    it_deliverydate=parse_date(item_json.get("it_deliveryDate")),
                    itstkpld_id=to_int(item_json.get("itstkpld_id")),
                    it_nostockcheck=to_bool(item_json.get("it_NoStockCheck")),
                    it_transaction_originaldiv=to_int(item_json.get("it_transaction_originaLDIV")),
                    it_surcharge1=to_decimal(item_json.get("it_surcharge1")),
                    it_surcharge2=to_decimal(item_json.get("it_surcharge2")),
                    it_surcharge3=to_decimal(item_json.get("it_surcharge3")),
                    it_surcharge4=to_decimal(item_json.get("it_surcharge4")),
                    stor_id_related4branchtransfer=to_int(item_json.get("stor_id_related4BranchTransfer")),
                    it_transaction_related4branchtransfer=to_int(
                        item_json.get("it_transaction_related4BranchTransfer")
                    ),
                    it_pod_id=to_int(item_json.get("it_pod_id")),
                    pubh_id=to_int(item_json.get("pubh_id")),
                    it_ewaddress=item_json.get("it_EWAddress"),
                    it_insurancedays=to_int(item_json.get("it_insuranceDays")),
                    insud_id=to_int(item_json.get("insud_id")),
                    insud_certificatenumber=to_int(item_json.get("insud_certificateNumber")),
                    it_priceofprli_id4creditincash=to_int(item_json.get("it_priceOfprli_id4CreditInCash")),
                    it_ispcconfig=to_bool(item_json.get("it_isPCConfig")),
                    it_isblocked4delivery=to_bool(item_json.get("it_isBlocked4Delivery")),
                    it_isfrompconfigctrlid=to_int(item_json.get("it_isFromPCConfigCTRLId")),
                    item_idfrompreinvoice=to_int(item_json.get("item_idfromPreInvoice")),
                    it_mlcost=to_decimal(item_json.get("it_MLCost")),
                    it_iscompensed=to_bool(item_json.get("it_isCompensed")),
                    ws_price=to_decimal(item_json.get("ws_price")),
                    ws_curr_id=to_int(item_json.get("ws_curr_Id")),
                    mlo_id=to_int(item_json.get("mlo_id")),
                    it_deliverycharge=to_decimal(item_json.get("it_deliveryCharge")),
                    it_mpcost=to_decimal(item_json.get("it_MPCost")),
                    it_mecost=to_decimal(item_json.get("it_MECost")),
                    it_packinginvoicependcancell_user_id=to_int(item_json.get("it_packingInvoicePendCancell_user_id")),
                    it_packinginvoicependcancell_cd=parse_date(item_json.get("it_packingInvoicePendCancell_cd")),
                    it_disableprintinemission=to_bool(item_json.get("it_disablePrintInEmmition")),
                    it_packinginvoiceqtyinvoiced=to_decimal(item_json.get("it_packingInvoiceQTYInvoiced")),
                    wscup_id=to_int(item_json.get("wscup_id")),
                    it_isinbranchtransfertotalizerstorage=to_bool(
                        item_json.get("it_isInBranchTransferTotalizerStorage")
                    ),
                    tis_itemdiscountplan=to_decimal(item_json.get("tis_itemDiscountPlan")),
                    it_itemdiscount=to_decimal(item_json.get("it_itemDiscount")),
                )

                db.add(item)
                items_insertados += 1

                if items_insertados % 100 == 0:
                    db.commit()
                    print(f"   ✓ {items_insertados} items insertados...")

            except Exception as e:
                print(f"   ⚠️  Error procesando item {item_json.get('it_transaction')}: {str(e)}")
                items_errores += 1
                db.rollback()
                continue

        # Commit final
        db.commit()
        if items_errores:
            record_failure(f"líneas de comprobantes: {items_errores} filas con error")

        # Obtener nuevo máximo
        nuevo_max = db.query(func.max(ItemTransaction.it_transaction)).scalar()

        print("\n✅ Sincronización completada!")
        print(f"   Insertados: {items_insertados}")
        print(f"   Errores: {items_errores}")
        print(f"   Nuevo it_transaction máximo: {nuevo_max}")

        return items_insertados, 0, items_errores

    except httpx.HTTPError as e:
        print(f"❌ Error al consultar API externa: {str(e)}")
        record_failure(f"líneas de comprobantes: {e}")
        return 0, 0, 0
    except Exception as e:
        db.rollback()
        print(f"❌ Error en sincronización: {str(e)}")
        record_failure(f"líneas de comprobantes: {e}")
        import traceback

        traceback.print_exc()
        return 0, 0, 0


async def main():
    """
    Sincronización incremental de item transactions
    """
    print("🚀 Sincronización incremental de item transactions")
    print("=" * 60)

    db = SessionLocal()

    try:
        await sync_item_transactions_incremental(db)
        print("=" * 60)

    except Exception as e:
        print(f"\n❌ Error general: {str(e)}")
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
