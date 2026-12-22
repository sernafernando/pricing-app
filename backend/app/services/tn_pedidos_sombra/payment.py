"""The payment kind of a TN order, from what TN's `payment_details` and gateway say (the kinds seen in prod over 120 days:
Mercado Pago credit/debit card and wallet, the offline "Transferencia o depósito bancario" and "Efectivo (Retiro en el
local)", and Pago Nube's wire transfer). TN says no card brand: there is nothing finer to tell."""

from __future__ import annotations

from typing import Any

_BY_METHOD = {
    "credit_card": "mp_credit_card",
    "debit_card": "mp_debit_card",
    "wallet": "mp_wallet",
    "wire_transfer": "pago_nube_wire",
}


def payment_kind(order: Any) -> str:
    """One of `constants.PAYMENT_KINDS`: the method TN reports first, then the offline gateway's name."""
    method = (order.payment_method or "").strip().lower()
    if method in _BY_METHOD:
        return _BY_METHOD[method]
    name = (order.gateway_name or "").strip().lower()
    if "transferencia" in name or "depósito" in name:
        return "transfer"
    if "efectivo" in name:
        return "cash_pickup"
    return "other"
