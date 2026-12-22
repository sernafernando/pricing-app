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
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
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
CUIT_INVALIDO = "cuit_invalido"
RECIENTE = "reciente"
ERROR_ARCA = "error_arca"
RESULTADOS = (
    CORREGIDA,
    COINCIDE,
    SIN_DATO_ARCA,
    SIN_CLASE_FISCAL,
    CF_GUARDADO,
    DNI,
    CUIT_INVALIDO,
    RECIENTE,
    ERROR_ARCA,
)

_LARGO_CONDICION = OdooCliente.__table__.c.condicion_fiscal.type.length


class ConsultaPadron(Protocol):
    async def get_persona(self, cuit_persona: str) -> tuple[dict[str, Any], str]: ...


def como_utc(valor: datetime) -> datetime:
    """A stored timestamp as aware UTC (SQLite, in unit tests, hands them back naive)."""
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def etiquetas_fiscales(db: Session) -> dict[str, str]:
    """Canonical condition -> the GBP fiscal-class label (`tb_fiscal_class.fc_desc`) the loader stores for it; the
    lowest `fc_id` wins. Read once per batch."""
    etiquetas: dict[str, str] = {}
    for (descripcion,) in db.execute(select(TBFiscalClass.fc_desc).order_by(TBFiscalClass.fc_id)):
        canonica = canonical_condicion_iva(descripcion)
        if canonica and canonica not in etiquetas:
            etiquetas[canonica] = descripcion.strip()[:_LARGO_CONDICION]
    return etiquetas


@dataclass(frozen=True)
class Candidato:
    """What the corrector needs of a customer, read before asking ARCA so no session is held while waiting."""

    pricing_cust_id: int
    documento_tipo: str
    documento: str
    condicion_fiscal: Optional[str]
    verificada_el: Optional[datetime]

    @classmethod
    def de(cls, cliente: OdooCliente) -> "Candidato":
        return cls(
            pricing_cust_id=cliente.pricing_cust_id,
            documento_tipo=cliente.documento_tipo,
            documento=cliente.documento or "",
            condicion_fiscal=cliente.condicion_fiscal,
            verificada_el=cliente.condicion_iva_verificada_el,
        )


@dataclass(frozen=True)
class Respuesta:
    """A candidate with what to apply: `resultado` decided without ARCA, or ARCA's `persona` (None = no answer)."""

    candidato: Candidato
    resultado: Optional[str] = None
    persona: Optional[dict[str, Any]] = None


def _sin_consultar(candidato: Candidato, now: datetime) -> Optional[str]:
    """The outcome when ARCA must not be asked, else None."""
    if candidato.documento_tipo == "DNI":
        return DNI
    if not validar_cuit(candidato.documento):
        return CUIT_INVALIDO
    if candidato.verificada_el and como_utc(candidato.verificada_el) > now - VERIFICAR_CADA:
        return RECIENTE
    if canonical_condicion_iva(candidato.condicion_fiscal) == CONDICION_CONSUMIDOR_FINAL:
        return CF_GUARDADO
    return None


async def consultar(candidato: Candidato, afip: Optional[ConsultaPadron], now: datetime) -> Respuesta:
    """Ask ARCA for one candidate, with no database session. Never raises for ARCA (an unconfigured AFIP
    included: it is an answer that did not come)."""
    resultado = _sin_consultar(candidato, now)
    if resultado is not None:
        return Respuesta(candidato, resultado=resultado)
    try:
        servicio = afip or AfipService()
        persona, _ = await asyncio.wait_for(servicio.get_persona(candidato.documento), CONSULTA_TIMEOUT_SECONDS)
    except (AfipServiceError, TimeoutError, httpx.HTTPError) as exc:
        logger.warning(
            "AFIP corrector: ARCA did not answer for pricing_cust_id=%s (%s), nothing changed",
            candidato.pricing_cust_id,
            type(exc).__name__,
        )
        return Respuesta(candidato, resultado=ERROR_ARCA)
    return Respuesta(candidato, persona=persona)


def aplicar(
    db: Session,
    cliente: OdooCliente,
    respuesta: Respuesta,
    *,
    fuente: str,
    now: datetime,
    etiquetas: Optional[dict[str, str]] = None,
) -> str:
    """Apply one answer to the customer row: stamp it, and correct `condicion_fiscal` with a historial row on a
    mismatch with a positive ARCA registration. Flushes, never commits. Returns one of `RESULTADOS`.

    The guards are checked again on the row as it is NOW: someone may have set it to Consumidor Final (or another
    run stamped it) while ARCA was answering, and that must win over the answer."""
    if fuente not in FUENTES:
        raise ValueError(f"fuente desconocida: {fuente}")
    if respuesta.resultado is None:
        actual = _sin_consultar(Candidato.de(cliente), now)
        if actual is not None:
            respuesta = Respuesta(respuesta.candidato, resultado=actual)
    if respuesta.resultado in (DNI, RECIENTE, ERROR_ARCA):
        # DNI: never checked. RECIENTE: already stamped. ERROR_ARCA: left unstamped, the next use asks again.
        return respuesta.resultado
    cliente.condicion_iva_verificada_el = now
    if respuesta.resultado is not None:  # CF_GUARDADO, CUIT_INVALIDO: settled without ARCA until the next period
        db.flush()
        return respuesta.resultado

    arca, motivo = AfipService.derivar_condicion_iva(respuesta.persona or {})
    if arca is None or arca == CONDICION_CONSUMIDOR_FINAL_ARCA:
        db.flush()
        logger.info(
            "AFIP corrector: pricing_cust_id=%s unknown in ARCA (%s), nothing changed",
            cliente.pricing_cust_id,
            motivo or arca,
        )
        return SIN_DATO_ARCA
    canonica = canonical_condicion_iva(arca)
    if canonica == canonical_condicion_iva(cliente.condicion_fiscal):
        db.flush()
        return COINCIDE

    if etiquetas is None:
        etiquetas = etiquetas_fiscales(db)
    nueva = etiquetas.get(canonica) if canonica else None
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


async def verificar_al_usar(
    db: Session,
    cliente: OdooCliente,
    *,
    fuente: str,
    afip: Optional[ConsultaPadron] = None,
    now: Optional[datetime] = None,
) -> str:
    """Check one used customer against ARCA and correct it on a mismatch. Flushes, never commits.

    For a caller that already holds `db`; a batch should use `consultar` + `aplicar` (see `verificar_clientes_tn`)
    so no session waits on ARCA. Returns one of `RESULTADOS`."""
    if fuente not in FUENTES:
        raise ValueError(f"fuente desconocida: {fuente}")
    now = now or datetime.now(timezone.utc)
    respuesta = await consultar(Candidato.de(cliente), afip, now)
    return aplicar(db, cliente, respuesta, fuente=fuente, now=now)


def _candidatos_tn(db: Session, now: datetime, limite: int) -> list[Candidato]:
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
    return [Candidato.de(filas[i]) for i in orden if i in filas]


async def verificar_clientes_tn(
    abrir_sesion: Callable[[], AbstractContextManager[Session]],
    *,
    afip: Optional[ConsultaPadron] = None,
    now: Optional[datetime] = None,
    limite: int = LOTE_TN,
    deadline: Optional[datetime] = None,
) -> dict[str, int]:
    """Run the corrector on the customers of recently linked TN orders. Commits its own writes.

    Three steps, so no connection sits idle in a transaction while ARCA answers: read the candidates in one session,
    ask ARCA with none open, then apply every answer in a second session. Stops asking when ARCA fails (the rest
    would fail the same way and stay due) or when less than one ARCA timeout is left before `deadline`.
    Returns a count per outcome."""
    now = now or datetime.now(timezone.utc)
    contadores = {r: 0 for r in RESULTADOS}
    with abrir_sesion() as db:
        candidatos = _candidatos_tn(db, now, limite)
    if not candidatos:
        return contadores

    respuestas: list[Respuesta] = []
    for candidato in candidatos:
        if deadline and (deadline - datetime.now(timezone.utc)).total_seconds() < CONSULTA_TIMEOUT_SECONDS:
            break
        respuesta = await consultar(candidato, afip, now)
        respuestas.append(respuesta)
        if respuesta.resultado == ERROR_ARCA:
            break

    with abrir_sesion() as db:
        filas = {
            f.pricing_cust_id: f
            for f in db.scalars(
                select(OdooCliente).where(
                    OdooCliente.pricing_cust_id.in_([r.candidato.pricing_cust_id for r in respuestas])
                )
            )
        }
        etiquetas = etiquetas_fiscales(db)
        for respuesta in respuestas:
            fila = filas.get(respuesta.candidato.pricing_cust_id)
            if fila is not None:
                resultado = aplicar(db, fila, respuesta, fuente=FUENTE_TN_PEDIDO, now=now, etiquetas=etiquetas)
                contadores[resultado] += 1
        db.commit()
    return contadores
