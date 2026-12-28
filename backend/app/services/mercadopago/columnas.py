"""The columns a releases report can bring: Mercado Pago's name and its title in Spanish, from the glossary
https://www.mercadopago.com.ar/developers/es/docs/reports/released-money/report-fields (28/12/2026).

The account chooses its columns and their language on Mercado Pago's website, so they are found by title, never by
position, and a title that is not here stops the reading."""

from __future__ import annotations

import unicodedata

from app.services.mercadopago.cliente import MpError

TITULOS = {
    "DATE": "Fecha de liquidación",
    "SOURCE_ID": "ID de operación en Mercado Pago",
    "EXTERNAL_REFERENCE": "Código de referencia",
    "RECORD_TYPE": "Tipo de registro",
    "DESCRIPTION": "Descripción",
    "NET_CREDIT_AMOUNT": "Monto neto acreditado",
    "NET_DEBIT_AMOUNT": "Monto neto debitado",
    "SELLER_AMOUNT": "Monto recibido por compras por split",
    "GROSS_AMOUNT": "Monto bruto de la operación",
    "METADATA": "Datos extra",
    "FINANCING_FEE_AMOUNT": "Comisión por ofrecer cuotas sin interés",
    "SHIPPING_FEE_AMOUNT": "Costo de envío",
    "TAXES_AMOUNT": "Impuestos cobrados por retenciones IIBB",
    "COUPON_AMOUNT": "Cupón de descuento",
    "INSTALLMENTS": "Cuotas",
    "PAYMENT_METHOD": "Medio de pago",
    "PAYMENT_METHOD_TYPE": "Tipo de medio de pago",
    "TAX_DETAIL": "Detalle de impuestos",
    "TAX_AMOUNT_TELCO": "Impuesto descontado del valor bruto",
    "TRANSACTION_APPROVAL_DATE": "Fecha de aprobación",
    "TRANSACTION_DATE": "Fecha de creación de la operación",
    "TRANSACTION_DATE_SHORT": "Fecha corta de creación de la operación",
    "POS_ID": "ID de caja",
    "POS_NAME": "Nombre de caja",
    "EXTERNAL_POS_ID": "ID de caja definido por el usuario",
    "STORE_ID": "ID de sucursal",
    "STORE_NAME": "Nombre de sucursal",
    "EXTERNAL_STORE_ID": "ID de sucursal definido por el usuario",
    "ORDER_ID": "ID de la orden",
    "SHIPPING_ID": "ID de envío",
    "SHIPMENT_MODE": "Modo de envío",
    "PACK_ID": "ID del paquete",
    "TAXES_DISAGGREGATED": "Desglose de impuestos",
    "EFFECTIVE_COUPON_AMOUNT": "Costo por ofrecer descuento",
    "POI_ID": "Número de serie del lector",
    "CARD_INITIAL_NUMBER": "Tarjeta de tu comprador",
    "OPERATION_TAGS": "Etiquetas de la operación",
    "ITEM_ID": "Identificador de producto",
    "PAYER_NAME": "Nombre de quien hace el pago",
    "PAYER_ID_TYPE": "Tipo de identificación del pagador",
    "PAYER_ID_NUMBER": "Número de identificación del pagador",
    "BUSINESS_UNIT": "Canal de venta",
    "SUB_UNIT": "Plataforma de cobro",
    "BALANCE_AMOUNT": "Saldo",
    "PAYOUT_BANK_ACCOUNT_NUMBER": "Cuenta de destino del retiro",
    "PRODUCT_SKU": "Código de producto SKU",
    "SALE_DETAIL": "Detalle de la venta",
    "CURRENCY": "Moneda",
    "FRANCHISE": "Bandera",
    "LAST_FOUR_DIGITS": "Últimos 4 dígitos",
    "ORDER_MP": "ID de la solicitud",
    "POI_WALLET_NAME": "Billetera virtual",
    "TRANSACTION_INTENT_ID": "ID de intento de operación",
    "POI_BANK_NAME": "Banco de origen",
    "PURCHASE_ID": "ID de la compra",
    "IS_RELEASED": "Liberado",
    "APPLICATION_ID": "Identificador de aplicación",
    "AUTHORIZATION_CODE": "Código de autorización",
    "CARD_ENTRY_MODE": "Modo de ingreso de tarjeta",
    "SEGMENT_DETAIL": "Detalle de segmento",
    "DATE_SHORT": "Fecha de liberación corta",
    "TRANSACTION_APPROVAL_DATE_SHORT": "Fecha de aprobación de transacción corta",
    "AUTHENTICATED_PAYER": "Pagador autenticado",
    "MP_FEE_AMOUNT": "Comisión de Mercado Pago",
    "REFUND_ID": "REFUND_ID",  # not in the glossary; the account's report had it until 28/12
}
OTROS_TITULOS = {
    "RELEASE_DATE": "DATE",  # the configuration says DATE, the file RELEASE_DATE
    "Fecha de liberación": "DATE",
    "Comisión de Mercado Pago y/o Mercado Libre": "MP_FEE_AMOUNT",
}
OBLIGATORIAS = ("DATE", "SOURCE_ID", "DESCRIPTION", "NET_CREDIT_AMOUNT", "NET_DEBIT_AMOUNT")
REFERENCIA, DESTINO, PAGADOR = "EXTERNAL_REFERENCE", "PAYOUT_BANK_ACCOUNT_NUMBER", "PAYER_NAME"
# Never stored nor shown: only that the report brings them is said.
RESERVADAS = {"PAYER_ID_TYPE", "PAYER_ID_NUMBER", "CARD_INITIAL_NUMBER"}
# What the report always had, or is told in a field of its own. The rest are the extra ones the account chose.
_HABITUALES = {
    *OBLIGATORIAS, REFERENCIA, DESTINO, PAGADOR, "GROSS_AMOUNT", "SELLER_AMOUNT", "MP_FEE_AMOUNT",
    "FINANCING_FEE_AMOUNT", "SHIPPING_FEE_AMOUNT", "TAXES_AMOUNT", "COUPON_AMOUNT", "EFFECTIVE_COUPON_AMOUNT",
    "PAYMENT_METHOD", "TAX_AMOUNT_TELCO", "METADATA", "REFUND_ID",
}  # fmt: skip
EXTRAS = set(TITULOS) - _HABITUALES - RESERVADAS


def _plano(titulo: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", titulo).encode("ascii", "ignore").decode()
    return " ".join(sin_tildes.split()).upper()


_POR_TITULO = (
    {clave: clave for clave in TITULOS}
    | {_plano(titulo): clave for clave, titulo in TITULOS.items()}
    | {_plano(titulo): clave for titulo, clave in OTROS_TITULOS.items()}
)


def reconocer(titulos: list[str]) -> list[str]:
    """Mercado Pago's name of each title, in order ("" for an empty one)."""
    claves = [_POR_TITULO.get(_plano(t)) if t else "" for t in titulos]
    raros = [t for t, clave in zip(titulos, claves) if clave is None]
    if raros and len([c for c in claves if c]) < 3:  # not the titles: they could be somebody's data
        raise MpError("El informe vino sin los títulos de las columnas")
    if raros:
        raise MpError(f"El informe trae columnas que no conocemos: {', '.join(raros)}")
    repetidas = sorted({c for c in claves if c and claves.count(c) > 1})
    if repetidas:
        raise MpError(f"El informe trae una columna repetida: {', '.join(repetidas)}")
    faltan = [c for c in OBLIGATORIAS if c not in claves]
    if faltan:
        raise MpError(f"El informe vino sin estas columnas: {', '.join(faltan)}")
    return claves
