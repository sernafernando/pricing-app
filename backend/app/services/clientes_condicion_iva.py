"""AFIP corrector on use: when a customer is used, check its IVA condition against ARCA and correct it in Pricing.

Owner (22/12): "por ahora corrige solo en pricing, acordate que vamos a deprecar gbp". So the only thing written is
Pricing's own customer record, `odoo_clientes.condicion_fiscal`, plus one `cliente_condicion_iva_historial` row per
correction. `tb_customer` (the GBP mirror) and GBP itself are never written; the Odoo push does not carry the field.

The rule "ARCA never overwrites a stored IVA condition" (#2793) stays where it was decided: proveedores.

Guards, from earlier decisions (handoffs/afip-corrector-pricing-tarea.md, Findings):
- a DNI customer is Consumidor Final and ARCA's Constancia is never asked for it (cargador-dni);
- a stored Consumidor Final is never changed: CF is always a valid choice for any buyer (cargador-dni rule 3);
- only a positive ARCA registration corrects (RI, Exento, Monotributista, No alcanzado). An empty Constancia
  ("Consumidor Final (ARCA: sin impuestos activos)"), an error block or no answer is unknown
  (afip-monotributo-gap.md §4-5): nothing changes;
- ARCA is asked at most once per `VERIFICAR_CADA` per customer, and a failure never blocks the use.

Uses wired today: a Tienda Nube order linked to the customer (`verificar_clientes_tn`, from the TN orders worker).
Any other flow that uses a customer calls `verificar_al_usar` with its own `fuente`.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Protocol

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.cliente_condicion_iva_historial import ClienteCondicionIvaHistorial
from app.models.odoo_cliente import OdooCliente
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tn_order import TnOrder
from app.services.afip_service import (
    CONDICION_CONSUMIDOR_FINAL,
    CONDICION_CONSUMIDOR_FINAL_ARCA,
    AfipService,
    AfipServiceError,
    canonical_condicion_iva,
    validar_cuit,
)

logger = logging.getLogger(__name__)

# ARCA is asked again for the same customer only after this long.
VERIFICAR_CADA = timedelta(days=30)
# One ARCA round-trip (A13 + Constancia) is about 0.1 s; past this the use goes on without a check.
CONSULTA_TIMEOUT_SECONDS = 15.0

# A TN order linked within this window counts as a use for the worker run.
USO_TN_VENTANA = timedelta(days=1)
# Customers checked per TN worker run (the run is every 10 minutes and has a deadline).
LOTE_TN = 20

FUENTE_TN_PEDIDO = "tn_pedido"
FUENTES = (FUENTE_TN_PEDIDO,)

# Outcomes of `verificar_al_usar`.
CORREGIDA = "corregida"
COINCIDE = "coincide"
SIN_DATO_ARCA = "sin_dato_arca"
SIN_CLASE_FISCAL = "sin_clase_fiscal"
CF_GUARDADO = "cf_guardado"
DNI = "dni"
RECIENTE = "reciente"
ERROR_ARCA = "error_arca"
RESULTADOS = (CORREGIDA, COINCIDE, SIN_DATO_ARCA, SIN_CLASE_FISCAL, CF_GUARDADO, DNI, RECIENTE, ERROR_ARCA)

_LARGO_CONDICION = OdooCliente.__table__.c.condicion_fiscal.type.length


class ConsultaPadron(Protocol):
    async def get_persona(self, cuit_persona: str) -> tuple[dict[str, Any], str]: ...


def como_utc(valor: datetime) -> datetime:
    """A stored timestamp as aware UTC (SQLite, in unit tests, hands them back naive)."""
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def _etiqueta(db: Session, canonica: str) -> Optional[str]:
    """The GBP fiscal-class label (`tb_fiscal_class.fc_desc`) for a canonical condition, as the loader stores it."""
    for (descripcion,) in db.execute(select(TBFiscalClass.fc_desc).order_by(TBFiscalClass.fc_id)):
        if canonical_condicion_iva(descripcion) == canonica:
            return descripcion.strip()[:_LARGO_CONDICION]
    return None


async def verificar_al_usar(
    db: Session,
    cliente: OdooCliente,
    *,
    fuente: str,
    afip: Optional[ConsultaPadron] = None,
    now: Optional[datetime] = None,
) -> str:
    """Check one used customer against ARCA and correct `condicion_fiscal` on a mismatch. Flushes, never commits.

    Returns one of `RESULTADOS`. Never raises for ARCA: a failure leaves the customer as it was and unstamped, so
    the next use asks again.
    """
    if fuente not in FUENTES:
        raise ValueError(f"fuente desconocida: {fuente}")
    now = now or datetime.now(timezone.utc)

    if cliente.documento_tipo == "DNI" or not validar_cuit(cliente.documento or ""):
        return DNI
    if cliente.condicion_iva_verificada_el and como_utc(cliente.condicion_iva_verificada_el) > now - VERIFICAR_CADA:
        return RECIENTE
    guardada = canonical_condicion_iva(cliente.condicion_fiscal)
    if guardada == CONDICION_CONSUMIDOR_FINAL:
        cliente.condicion_iva_verificada_el = now
        db.flush()
        return CF_GUARDADO

    try:
        servicio = afip or AfipService()
        persona, _ = await asyncio.wait_for(servicio.get_persona(cliente.documento), CONSULTA_TIMEOUT_SECONDS)
    except (AfipServiceError, TimeoutError, httpx.HTTPError) as exc:
        logger.warning(
            "AFIP corrector: ARCA did not answer for pricing_cust_id=%s (%s), nothing changed",
            cliente.pricing_cust_id,
            type(exc).__name__,
        )
        return ERROR_ARCA

    cliente.condicion_iva_verificada_el = now
    arca, motivo = AfipService.derivar_condicion_iva(persona)
    if arca is None or arca == CONDICION_CONSUMIDOR_FINAL_ARCA:
        db.flush()
        logger.info(
            "AFIP corrector: pricing_cust_id=%s unknown in ARCA (%s), nothing changed",
            cliente.pricing_cust_id,
            motivo or arca,
        )
        return SIN_DATO_ARCA
    canonica = canonical_condicion_iva(arca)
    if canonica == guardada:
        db.flush()
        return COINCIDE

    nueva = _etiqueta(db, canonica) if canonica else None
    if nueva is None:
        db.flush()
        logger.warning(
            "AFIP corrector: no fiscal class for %r, pricing_cust_id=%s unchanged", arca, cliente.pricing_cust_id
        )
        return SIN_CLASE_FISCAL

    anterior = cliente.condicion_fiscal
    cliente.condicion_fiscal = nueva
    db.add(
        ClienteCondicionIvaHistorial(
            pricing_cust_id=cliente.pricing_cust_id,
            valor_anterior=anterior,
            valor_nuevo=nueva,
            condicion_arca=arca,
            fuente=fuente,
        )
    )
    db.flush()
    logger.info(
        "AFIP corrector: pricing_cust_id=%s %r -> %r (ARCA: %s, fuente=%s)",
        cliente.pricing_cust_id,
        anterior,
        nueva,
        arca,
        fuente,
    )
    return CORREGIDA


def _clientes_tn_a_verificar(db: Session, now: datetime, limite: int) -> list[OdooCliente]:
    """Pricing customers linked to a TN order in the last `USO_TN_VENTANA` and due for a check, most recent use
    first. DNI customers are left out here: they never ask ARCA."""
    ultimo_uso = func.max(TnOrder.cliente_matched_at)
    ids = (
        select(OdooCliente.pricing_cust_id)
        .join(TnOrder, TnOrder.cliente_id == OdooCliente.pricing_cust_id)
        .where(
            TnOrder.cliente_matched_at >= now - USO_TN_VENTANA,
            OdooCliente.documento_tipo != "DNI",
            or_(
                OdooCliente.condicion_iva_verificada_el.is_(None),
                OdooCliente.condicion_iva_verificada_el <= now - VERIFICAR_CADA,
            ),
        )
        .group_by(OdooCliente.pricing_cust_id)
        .order_by(ultimo_uso.desc(), OdooCliente.pricing_cust_id)
        .limit(limite)
    )
    orden = [int(i) for i in db.scalars(ids)]
    filas = {
        f.pricing_cust_id: f for f in db.scalars(select(OdooCliente).where(OdooCliente.pricing_cust_id.in_(orden)))
    }
    return [filas[i] for i in orden if i in filas]


async def verificar_clientes_tn(
    db: Session,
    *,
    afip: Optional[ConsultaPadron] = None,
    now: Optional[datetime] = None,
    limite: int = LOTE_TN,
    deadline: Optional[datetime] = None,
) -> dict[str, int]:
    """Run the corrector on the customers of recently linked TN orders, one at a time. Flushes, never commits.

    Stops early when ARCA fails (the rest would fail the same way; they stay due for the next run) or when less
    than one ARCA timeout is left before `deadline`. Returns a count per outcome."""
    now = now or datetime.now(timezone.utc)
    contadores = {r: 0 for r in RESULTADOS}
    clientes = _clientes_tn_a_verificar(db, now, limite)
    if not clientes:
        return contadores
    servicio = afip or AfipService()
    for cliente in clientes:
        if deadline and (deadline - datetime.now(timezone.utc)).total_seconds() < CONSULTA_TIMEOUT_SECONDS:
            break
        resultado = await verificar_al_usar(db, cliente, fuente=FUENTE_TN_PEDIDO, afip=servicio, now=now)
        contadores[resultado] += 1
        if resultado == ERROR_ARCA:
            break
    return contadores
