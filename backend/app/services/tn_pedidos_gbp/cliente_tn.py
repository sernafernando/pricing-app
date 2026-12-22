"""P2 (tn-pedidos-gbp S5): the customer of a TN buyer with a DNI and no customer, created through the existing alta
(`app.services.clientes_alta`), so the same rules hold: the document is claimed, searched (never created twice), created
in GBP first (it gives the number; an unknown outcome is reconciled or left `incierto` for the `odoo.clientes` worker),
then the Pricing row, the real seller and the `tb_customer` mirror. The Odoo partner is left to that worker.

- Fiscal condition: Consumidor Final (a DNI is CF, cargador-dni rule).
- Seller kept in Pricing: the TN channel's (`gbp_ws_vendedores` row `canal = tiendanube`).
- Data from the TN order: name (billing, else contact), DNI (`contact_identification`), email, phone and the billing
  address of the raw order (optional: the alta needs an address only for shipping).
- A CUIT buyer is never created here: the shadow leaves it in review (`customer_cuit_unverified`) for a person, who
  uses the alta screen (with ARCA).

Then the TN order is linked (`cliente_match_source = alta_tn`) and its shadow row is marked stale, so the shadow job
builds it again with the customer and the sender picks it up on a later run.

Failures raise `ClienteTnError` with a short code (stored by the sender, never personal data). Logs carry ids only.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import release_connection
from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import TnOrderGbp
from app.schemas.clientes_alta import AltaClienteIn
from app.services import clientes_alta
from app.services.clientes_alta_padron import provincia_id
from app.services.odoo import clientes as partner

logger = logging.getLogger(__name__)

MATCH_SOURCE = "alta_tn"


class ClienteTnError(RuntimeError):
    """The customer was not created or linked. `codigo`: customer_invalid, customer_ambiguous, customer_claimed,
    customer_alta_disabled, or the alta's own code (gbp_rechazo, gbp_incierto, ...)."""

    def __init__(self, codigo: str):
        super().__init__(codigo)
        self.codigo = codigo


def _texto(valor: Any) -> str | None:
    limpio = " ".join(str(valor).split()) if valor is not None else ""
    return limpio or None


def _datos(db: Session, order: TnOrder, sm_id: int) -> AltaClienteIn:
    raw = order.raw if isinstance(order.raw, dict) else {}
    calle = " ".join(p for p in (_texto(raw.get("billing_address")), _texto(raw.get("billing_number"))) if p)
    provincia = _texto(raw.get("billing_province"))
    return AltaClienteIn(
        documento_tipo="DNI",
        documento="".join(ch for ch in (order.contact_identification or "") if ch.isdigit()),
        nombre=_texto(order.billing_name) or _texto(order.contact_name),
        condicion_fiscal_id=clientes_alta.CONSUMIDOR_FINAL,
        direccion=calle or None,
        localidad=_texto(raw.get("billing_city")) or _texto(raw.get("billing_locality")),
        codigo_postal=_texto(raw.get("billing_zipcode")),
        provincia_id=provincia_id(db, provincia),
        telefono=_texto(order.contact_phone),
        email=_texto(order.contact_email),
        sm_id=sm_id,
    )


def _vincular(db: Session, order: TnOrder, cust_id: int, now: datetime) -> None:
    """Link the TN order and mark its shadow row stale (the shadow rebuilds rows whose TN update is newer)."""
    order.cliente_id = cust_id
    order.cliente_match_source = MATCH_SOURCE
    order.cliente_match_confidence = Decimal("1.00")
    order.cliente_matched_at = now
    sombra = db.get(TnOrderGbp, order.tn_order_id)
    if sombra is not None:  # `tn_orders.tn_updated_at` is NOT NULL
        sombra.tn_updated_at_seen = order.tn_updated_at - timedelta(seconds=1)


def _uno_existente(db: Session, documento: str) -> int | None:
    existentes = clientes_alta.buscar(db, documento)
    if len(existentes) > 1:
        raise ClienteTnError("customer_ambiguous")
    return existentes[0]["cust_id"] if existentes else None


async def crear_cliente_para_pedido(db: Session, order: TnOrder, sm_id: int, now: datetime) -> int:
    """Create (or find) the customer of this TN order's DNI buyer, link the order, commit, and return the cust_id."""
    try:
        alta = clientes_alta.validar(db, _datos(db, order, sm_id))
    except clientes_alta.AltaError as error:
        raise ClienteTnError("customer_invalid") from error
    alta = replace(alta, sm_id=sm_id)

    existente = _uno_existente(db, alta.documento)
    if existente is not None:
        _vincular(db, order, existente, now)
        db.commit()
        logger.info("tn_pedidos_gbp: TN order %s linked to existing cust_id %s", order.tn_order_id, existente)
        return existente

    try:
        reclamado_el = clientes_alta.reclamar(db, alta, None)
    except clientes_alta.AltaError as error:
        raise ClienteTnError("customer_claimed") from error
    try:
        # Searched again under the claim, as the alta does: no other create can pass between.
        existente = _uno_existente(db, alta.documento)
        if existente is not None:
            clientes_alta.soltar_reclamo(db, alta.documento)
            _vincular(db, order, existente, now)
            db.commit()
            return existente
        if not settings.GBP_ALTA_CLIENTES_HABILITADA:
            raise ClienteTnError("customer_alta_disabled")
        release_connection(db)  # nothing of this session stays open while GBP is awaited
    except ClienteTnError:
        db.rollback()
        clientes_alta.soltar_reclamo(db, alta.documento)
        raise

    try:
        cust_id = await clientes_alta.crear_en_gbp(db, alta, reclamado_el)
    except clientes_alta.AltaError as error:
        raise ClienteTnError(error.codigo) from error
    clientes_alta.agregar_cliente(db, alta, cust_id, None, clientes_alta.ahora_utc())
    partner.notificar(db)
    order = db.get(TnOrder, order.tn_order_id)
    _vincular(db, order, cust_id, now)
    db.commit()
    logger.info("tn_pedidos_gbp: created cust_id %s for TN order %s", cust_id, order.tn_order_id)
    return cust_id
