"""A GBP `scriptCommercial` record as a `tb_commercial_transactions` row: the one mapping of the 5-minute header sync
(`app.scripts.sync_commercial_transactions_incremental`) and of the missing-headers step (`ct_cabeceras_faltantes`).

It is the only writer of most of these columns (the sale order, fiscal and web-shop links: `ct_soh_id`,
`ct_documentNumber`, `ct_FEIdNumber`, `ws_internalID`...); nothing fills them in later, so every insert of a header goes
through here, and through `insertar_si_falta` (the admin sync by dates and the 2025 load keep their own full mapping).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import DataError, DBAPIError, StatementError
from sqlalchemy.orm import Session

from app.models.commercial_transaction import CommercialTransaction


def parse_fecha(valor: Any) -> Optional[datetime]:
    """GBP's ISO timestamps (naive local time; a trailing Z kept as UTC); anything unreadable is None."""
    if not valor:
        return None
    if not isinstance(valor, str):
        return valor
    try:
        return datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_guid(valor: Any) -> Optional[uuid.UUID]:
    if not valor:
        return None
    try:
        return uuid.UUID(str(valor))
    except ValueError:
        return None


def insertar_si_falta(db: Session, cabecera: CommercialTransaction) -> bool:
    """Insert the header unless its document is already there; True when inserted. No commit.

    Several jobs bring the same documents at the same time: the later one waits for the other's transaction and skips
    the row, instead of losing its whole run to a duplicate key. Go in ascending `ct_transaction`, so two jobs never
    wait for each other: the savepoint also writes the updates still pending, which keeps that order. A value the
    database refuses raises ValueError and leaves the transaction usable."""
    # As an ORM insert does: a column without a value takes its default.
    valores = {
        atributo.columns[0]: valor
        for atributo in inspect(CommercialTransaction).column_attrs
        if (valor := getattr(cabecera, atributo.key)) is not None
    }
    insert = (postgresql if db.get_bind().dialect.name == "postgresql" else sqlite).insert
    try:
        with db.begin_nested():
            return db.execute(insert(CommercialTransaction).values(valores).on_conflict_do_nothing()).rowcount > 0
    except StatementError as error:
        if isinstance(error, DBAPIError) and not isinstance(error, DataError):
            raise  # the connection, a lock, the disk: not this row's fault
        raise ValueError(str(error.orig or error)) from error


def cabecera_desde_gbp(trans_json: Dict[str, Any]) -> CommercialTransaction:
    """The header row of one `scriptCommercial` record, every column the incremental sync has always written."""
    return CommercialTransaction(
        comp_id=trans_json.get("comp_id"),
        bra_id=trans_json.get("bra_id"),
        ct_transaction=trans_json.get("ct_transaction"),
        ct_pointOfSale=trans_json.get("ct_pointOfSale"),
        ct_kindOf=trans_json.get("ct_kindOf"),
        ct_docNumber=trans_json.get("ct_docNumber"),
        ct_date=parse_fecha(trans_json.get("ct_date")),
        ct_taxDate=parse_fecha(trans_json.get("ct_taxDate")),
        ct_payDate=parse_fecha(trans_json.get("ct_payDate")),
        ct_deliveryDate=parse_fecha(trans_json.get("ct_deliveryDate")),
        ct_processingDate=parse_fecha(trans_json.get("ct_processingDate")),
        ct_lastPayDate=parse_fecha(trans_json.get("ct_lastPayDate")),
        ct_cd=parse_fecha(trans_json.get("ct_cd")),
        supp_id=trans_json.get("supp_id"),
        cust_id=trans_json.get("cust_id"),
        cust_id_related=trans_json.get("cust_id_related"),
        cust_id_guarantor=trans_json.get("cust_id_guarantor"),
        custf_id=trans_json.get("custf_id"),
        ba_id=trans_json.get("ba_id"),
        cb_id=trans_json.get("cb_id"),
        user_id=trans_json.get("user_id"),
        ct_subtotal=trans_json.get("ct_subtotal"),
        ct_total=trans_json.get("ct_total"),
        ct_discount=trans_json.get("ct_discount"),
        ct_adjust=trans_json.get("ct_adjust"),
        ct_taxes=trans_json.get("ct_taxes"),
        ct_ATotal=trans_json.get("ct_ATotal"),
        ct_ABalance=trans_json.get("ct_ABalance"),
        ct_AAdjust=trans_json.get("ct_AAdjust"),
        ct_inCash=trans_json.get("ct_inCash"),
        ct_optionalValue=trans_json.get("ct_optionalValue"),
        ct_documentTotal=trans_json.get("ct_documentTotal"),
        curr_id_transaction=trans_json.get("curr_id_transaction"),
        ct_ACurrency=trans_json.get("ct_ACurrency"),
        ct_ACurrencyExchange=trans_json.get("ct_ACurrencyExchange"),
        ct_CompanyCurrency=trans_json.get("ct_CompanyCurrency"),
        ct_Branch2CompanyCurrencyExchange=trans_json.get("ct_Branch2CompanyCurrencyExchange"),
        ct_dfExchange=trans_json.get("ct_dfExchange"),
        curr_id4Exchange=trans_json.get("curr_id4Exchange"),
        ct_curr_IdExchange=trans_json.get("ct_curr_IdExchange"),
        curr_id4dfExchange=trans_json.get("curr_id4dfExchange"),
        ct_dfExchangeOriginal=trans_json.get("ct_dfExchangeOriginal"),
        ct_curr_IdExchangeOriginal=trans_json.get("ct_curr_IdExchangeOriginal"),
        hacc_transaction=trans_json.get("hacc_transaction"),
        sm_id=trans_json.get("sm_id"),
        disc_id=trans_json.get("disc_id"),
        df_id=trans_json.get("df_id"),
        dl_id=trans_json.get("dl_id"),
        st_id=trans_json.get("st_id"),
        sd_id=trans_json.get("sd_id"),
        puco_id=trans_json.get("puco_id"),
        country_id=trans_json.get("country_id"),
        state_id=trans_json.get("state_id"),
        ct_Pending=trans_json.get("ct_Pending"),
        ct_isAvailableForImport=trans_json.get("ct_isAvailableForImport"),
        ct_isAvailableForPayment=trans_json.get("ct_isAvailableForPayment"),
        ct_isCancelled=trans_json.get("ct_isCancelled"),
        ct_isSelected=trans_json.get("ct_isSelected"),
        ct_isMigrated=trans_json.get("ct_isMigrated"),
        ct_powerBoardOK=trans_json.get("ct_powerBoardOK"),
        ct_Fiscal_Check4EmptyNumbers=trans_json.get("ct_Fiscal_Check4EmptyNumbers"),
        ct_DisableExchangeDifferenceInterest=trans_json.get("ct_DisableExchangeDifferenceInterest"),
        ct_soh_bra_id=trans_json.get("ct_soh_bra_id"),
        ct_soh_id=trans_json.get("ct_soh_id"),
        ct_transaction_PackingList=trans_json.get("ct_transaction_PackingList"),
        ws_cust_Id=trans_json.get("ws_cust_Id"),
        ws_internalID=trans_json.get("ws_internalID"),
        ws_isLiquidated=trans_json.get("ws_isLiquidated"),
        ws_isLiquidatedCD=trans_json.get("ws_isLiquidatedCD"),
        ws_is4Liquidation=trans_json.get("ws_is4Liquidation"),
        ws_LiquidationNumber=trans_json.get("ws_LiquidationNumber"),
        ws_st_id=trans_json.get("ws_st_id"),
        ws_dl_id=trans_json.get("ws_dl_id"),
        ct_CAI=trans_json.get("ct_CAI"),
        ct_CAIDate=parse_fecha(trans_json.get("ct_CAIDate")),
        ct_FEIdNumber=trans_json.get("ct_FEIdNumber"),
        ct_Discount1=trans_json.get("ct_Discount1"),
        ct_Discount2=trans_json.get("ct_Discount2"),
        ct_Discount3=trans_json.get("ct_Discount3"),
        ct_Discount4=trans_json.get("ct_Discount4"),
        ct_discountPlanCoeficient=trans_json.get("ct_discountPlanCoeficient"),
        ct_packagesQty=trans_json.get("ct_packagesQty"),
        ct_TransactionBarCode=trans_json.get("ct_TransactionBarCode"),
        ct_CreditIntPercentage=trans_json.get("ct_CreditIntPercentage"),
        ct_CreditIntPlusPercentage=trans_json.get("ct_CreditIntPlusPercentage"),
        ctl_daysPastDue=trans_json.get("ctl_daysPastDue"),
        ccp_id=trans_json.get("ccp_id"),
        sctt_id=trans_json.get("sctt_id"),
        suppa_id=trans_json.get("suppa_id"),
        pt_id=trans_json.get("pt_id"),
        fc_id=trans_json.get("fc_id"),
        pro_id=trans_json.get("pro_id"),
        supp_id4CreditCardLiquidation=trans_json.get("supp_id4CreditCardLiquidation"),
        def_id=trans_json.get("def_id"),
        mlo_id=trans_json.get("mlo_id"),
        dc_id=trans_json.get("dc_id"),
        ct_AllUseTag1=trans_json.get("ct_AllUseTag1"),
        ct_AllUseTag2=trans_json.get("ct_AllUseTag2"),
        ct_AllUseTag3=trans_json.get("ct_AllUseTag3"),
        ct_AllUseTag4=trans_json.get("ct_AllUseTag4"),
        ct_guid=parse_guid(trans_json.get("ct_guid")),
        ct_transaction4ThirdSales=trans_json.get("ct_transaction4ThirdSales"),
        ct_documentNumber=trans_json.get("ct_documentNumber"),
        ct_note=trans_json.get("ct_note"),
    )
