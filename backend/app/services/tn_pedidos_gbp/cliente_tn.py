"""P2 (tn-pedidos-gbp S5): the customer of a TN buyer with a DNI and no customer, created through the existing alta
(`app.services.clientes_alta`), so the same rules hold: the document is claimed, searched (never created twice), created
in GBP first (it gives the number; an unknown outcome is reconciled or left `incierto` for the `odoo.clientes` worker),
then the Pricing row, the real seller and the `tb_customer` mirror. The Odoo partner is left to that worker.

- Fiscal condition: Consumidor Final (a DNI is CF, cargador-dni rule).
- Seller kept in Pricing: the TN channel's (`gbp_ws_vendedores` row `canal = tiendanube`).
- Data from the TN order: name (billing, else contact), DNI (`contact_identification`), email, phone and the billing
  address of the raw order (optional: the alta needs an address only for shipping).
- A CUIT buyer (owner 22/12: "que cree los clientes con CUIT también para qué hicimos el módulo de afip?") is created
  with ARCA's data: name (razón social), fiscal address and IVA condition (`AfipService.derivar_condicion_iva`; an active
  key with no taxes is Consumidor Final, the owner's 21/12 rule). ARCA is asked through the AFIP corrector's
  `consultar` (timeout, unknown CUIT vs outage). When ARCA cannot tell, the buyer is left for a person: `error_arca`
  (an outage, retried later), `sin_persona_arca` (ARCA does not know the CUIT) or `sin_dato_arca` (no IVA condition).
  An existing customer with that CUIT is linked without asking ARCA. The CUIT never goes to the logs.

Then the TN order is linked (`cliente_match_source = alta_tn`) and its shadow row is marked stale, so the shadow job
builds it again with the customer and the sender picks it up on a later run.

The address and phone are cut to Pricing's columns before GBP is called. If the save after GBP still fails, the claim is
left `incierto`: the worker saves the customer and a later run links the order (`registro_local_fallido`).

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
from app.models.odoo_cliente import OdooCliente
from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import TnOrderGbp
from app.schemas.clientes_alta import AltaClienteIn
from app.services import clientes_alta
from app.services import clientes_condicion_iva as condicion_iva
from app.services.afip_service import (
    CONDICION_CONSUMIDOR_FINAL,
    CONDICION_CONSUMIDOR_FINAL_ARCA,
    AfipService,
    canonical_condicion_iva,
    validar_cuit,
)
from app.services.clientes_alta_padron import datos_persona, provincia_id
from app.services.odoo import clientes as partner

logger = logging.getLogger(__name__)

MATCH_SOURCE = "alta_tn"
# The buyer's free text the alta does not limit, cut to its column (`tb_customer` has the same lengths): longer text
# would be created in GBP and then fail to be saved here.
LARGOS = {
    campo: OdooCliente.__table__.c[campo].type.length
    for campo in ("direccion", "localidad", "codigo_postal", "telefono")
}


class ClienteTnError(RuntimeError):
    """The customer was not created or linked. `codigo`: customer_invalid, customer_ambiguous, customer_claimed,
    customer_alta_disabled, or the alta's own code (gbp_rechazo, gbp_incierto, ...)."""

    def __init__(self, codigo: str):
        super().__init__(codigo)
        self.codigo = codigo


def _texto(valor: Any) -> str | None:
    limpio = " ".join(str(valor).split()) if valor is not None else ""
    return limpio or None


def _recortar(datos: AltaClienteIn) -> AltaClienteIn:
    return datos.model_copy(update={campo: (getattr(datos, campo) or "")[:largo] for campo, largo in LARGOS.items()})


def _documento(order: TnOrder) -> str:
    return "".join(ch for ch in (order.contact_identification or "") if ch.isdigit())


def _es_cuit(order: TnOrder) -> bool:
    return (order.billing_document_type or "").strip().lower() == "cuit"


def _datos(db: Session, order: TnOrder, sm_id: int) -> AltaClienteIn:
    raw = order.raw if isinstance(order.raw, dict) else {}
    calle = " ".join(p for p in (_texto(raw.get("billing_address")), _texto(raw.get("billing_number"))) if p)
    provincia = _texto(raw.get("billing_province"))
    return AltaClienteIn(
        documento_tipo="DNI",
        documento=_documento(order),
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


async def _datos_arca(db: Session, order: TnOrder, sm_id: int, cuit: str, now: datetime) -> AltaClienteIn:
    """The alta of a CUIT buyer from ARCA. Raises `ClienteTnError` when ARCA cannot tell (module docstring)."""
    etiquetas = condicion_iva.etiquetas_fiscales(db)
    release_connection(db)  # no session is held while ARCA answers
    candidato = condicion_iva.Candidato(
        cust_id=0, documento_tipo="CUIT", documento=cuit, condicion_fiscal=None, verificada_el=None
    )
    # `consultar` builds the ARCA client itself, so an unconfigured AFIP is an `error_arca`, not a failed run.
    respuesta = await condicion_iva.consultar(candidato, None, now)
    if respuesta.resultado is not None:
        codigo = respuesta.resultado if respuesta.resultado == condicion_iva.SIN_PERSONA_ARCA else "error_arca"
        logger.warning("tn_pedidos_gbp: ARCA could not tell the buyer of TN order %s (%s)", order.tn_order_id, codigo)
        raise ClienteTnError(codigo)
    persona = respuesta.persona or {}
    arca, _motivo = AfipService.derivar_condicion_iva(persona)
    if arca == CONDICION_CONSUMIDOR_FINAL_ARCA:
        arca = CONDICION_CONSUMIDOR_FINAL
    fiscal = etiquetas.get(canonical_condicion_iva(arca)) if arca else None
    if fiscal is None:
        logger.warning("tn_pedidos_gbp: ARCA gave no IVA condition for the buyer of TN order %s", order.tn_order_id)
        raise ClienteTnError(condicion_iva.SIN_DATO_ARCA)
    datos = datos_persona(db, cuit, persona)
    return AltaClienteIn(
        documento_tipo="CUIT",
        documento=cuit,
        nombre=datos["nombre"] or _texto(order.billing_name) or _texto(order.contact_name),
        condicion_fiscal_id=fiscal[0],
        direccion=datos["direccion"],
        localidad=datos["localidad"],
        codigo_postal=datos["codigo_postal"],
        provincia_id=datos["provincia_id"],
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
    """Create (or find) the customer of this TN order's DNI or CUIT buyer, link the order, commit, and return the
    cust_id."""
    documento = _documento(order)
    if _es_cuit(order) and not validar_cuit(documento):
        raise ClienteTnError("customer_invalid")
    if documento:
        existente = _uno_existente(db, documento)
        if existente is not None:
            _vincular(db, order, existente, now)
            db.commit()
            logger.info("tn_pedidos_gbp: TN order %s linked to existing cust_id %s", order.tn_order_id, existente)
            return existente

    tn_order_id = order.tn_order_id
    datos = await _datos_arca(db, order, sm_id, documento, now) if _es_cuit(order) else _datos(db, order, sm_id)
    order = db.get(TnOrder, tn_order_id)
    try:
        alta = clientes_alta.validar(db, _recortar(datos))
    except clientes_alta.AltaError as error:
        raise ClienteTnError("customer_invalid") from error
    alta = replace(alta, sm_id=sm_id)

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
    try:
        clientes_alta.agregar_cliente(db, alta, cust_id, None, clientes_alta.ahora_utc())
        partner.notificar(db)
        order = db.get(TnOrder, tn_order_id)
        _vincular(db, order, cust_id, now)
        db.commit()
    except Exception as error:  # noqa: BLE001 - GBP already has the customer: whatever failed, the worker saves it
        db.rollback()
        logger.error(
            "tn_pedidos_gbp: cust_id %s of TN order %s created in GBP but not saved in Pricing (%s)",
            cust_id,
            tn_order_id,
            type(error).__name__,
        )
        clientes_alta.marcar_incierto(db, alta.documento, error)
        raise ClienteTnError("registro_local_fallido") from error
    logger.info("tn_pedidos_gbp: created cust_id %s for TN order %s", cust_id, tn_order_id)
    return cust_id
