"""AFIP corrector on use: when a customer is used, check its IVA condition against ARCA and correct it in Pricing.

Owner (22/12): "por ahora corrige solo en pricing, acordate que vamos a deprecar gbp" and "si el cliente ya está
cargado se corrige antes de pasar el pedido. Tenemos todos los clientes copiados de gbp a pricing".

Where the customer lives in Pricing:
- every GBP customer is in `tb_customer`, the GBP mirror; every GBP sync overwrites it, so a correction written there
  would be lost (and GBP is never written);
- a customer created from Pricing's loader also has its own record, `odoo_clientes`.
So the corrected condition lives in `cliente_condicion_iva` (one row per customer, keyed by the shared `cust_id`) and,
when the customer has an `odoo_clientes` row, in its `condicion_fiscal` too. One `cliente_condicion_iva_historial`
row per correction. No `odoo_clientes` row is created here: it would be pushed to Odoo as a partner. Updating an
existing row's `condicion_fiscal` sends nothing to Odoo: there is no trigger, the Odoo worker only takes `pendiente`
rows, and the partner values (`services/odoo/clientes.valores_partner`) do not carry the field.

`condicion_iva_efectiva` is what an order flow reads: the corrected condition while the source still holds what it held
when corrected, else the source (the mirror's fiscal class, else Pricing's record). A later change in the source, such
as a Consumidor Final someone set in GBP, wins over an old correction.

The rule "ARCA never overwrites a stored IVA condition" (#2793) stays where it was decided: proveedores.

Guards, from earlier decisions (handoffs/afip-corrector-pricing-tarea.md, Findings):
- a DNI customer is Consumidor Final and ARCA's Constancia is never asked for it (cargador-dni);
- a stored Consumidor Final is never changed: CF is always a valid choice for any buyer (cargador-dni rule 3);
- only a positive ARCA registration corrects (RI, Exento, Monotributista, No alcanzado). An empty Constancia
  ("Consumidor Final (ARCA: sin impuestos activos)"), an error block or no answer is unknown
  (afip-monotributo-gap.md §4-5): nothing changes;
- ARCA is asked at most once per period per customer (the own tax registry's `ttl_days`, 30 by default), and a failure
  never blocks the use.

Every answer is also stored per CUIT in the own tax registry (`partner_tax.registry`), which only records what ARCA
says: this module keeps deciding the condition Pricing uses.

Uses wired today: a Tienda Nube order linked to the customer (`verificar_clientes_tn`, from the TN orders worker,
right after the link). Any other flow that uses a customer calls `verificar_al_usar` with its own `fuente`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Protocol

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.cliente_condicion_iva import ClienteCondicionIva, ClienteCondicionIvaHistorial
from app.models.odoo_cliente import OdooCliente
from app.models.partner_tax_status import DEFAULT_TTL_DAYS, SOURCE_TN_ORDER
from app.models.tb_customer import TBCustomer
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
from app.services.gbp.clientes import TIPO_DOCUMENTO_GBP
from app.services.partner_tax import registry

logger = get_logger(__name__)

# ARCA is asked again for the same customer only after this long, unless the tax registry's period was changed.
VERIFICAR_CADA = timedelta(days=DEFAULT_TTL_DAYS)
# Longest wait for one ARCA round-trip (A13 + Constancia); past it the customer is retried on a later run.
CONSULTA_TIMEOUT_SECONDS = 15.0

# A TN order linked within this window counts as a use for the worker run.
USO_TN_VENTANA = timedelta(days=1)
# Customers checked per TN worker run (the run is every 10 minutes and has a deadline).
LOTE_TN = 20

# The GBP company whose customers the mirror holds.
COMP_ID = 1

FUENTE_TN_PEDIDO = "tn_pedido"
FUENTES = (FUENTE_TN_PEDIDO,)
# How the tax registry names each use.
_REGISTRY_SOURCE = {FUENTE_TN_PEDIDO: SOURCE_TN_ORDER}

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
SIN_PERSONA_ARCA = "sin_persona_arca"
SIN_CLIENTE = "sin_cliente"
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
    SIN_PERSONA_ARCA,
    SIN_CLIENTE,
)

# ARCA's answers for a CUIT it does not know: about this customer, not an outage. The padrón answers an unknown id
# with a SOAP Fault "No existe persona con ese Id"; `afip_service` raises the first when the answer holds no persona.
_PERSONA_NO_ENCONTRADA = "No se encontró persona en AFIP"
_PADRON_NO_EXISTE = "No existe persona"


def _persona_inexistente(exc: AfipServiceError) -> bool:
    return exc.message == _PERSONA_NO_ENCONTRADA or _PADRON_NO_EXISTE in (exc.detail or "")


# Consecutive ARCA failures after which a batch stops asking (ARCA or WSAA is down; the rest stay due).
FALLOS_PARA_CORTAR = 3

# A corrected label is also written to `odoo_clientes.condicion_fiscal`, the shortest column it goes to.
_LARGO_CONDICION = OdooCliente.__table__.c.condicion_fiscal.type.length


class ConsultaPadron(Protocol):
    async def get_persona(self, cuit_persona: str) -> tuple[dict[str, Any], str]: ...


def como_utc(valor: datetime) -> datetime:
    """A stored timestamp as aware UTC (SQLite, in unit tests, hands them back naive)."""
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def _digitos(valor: Optional[str]) -> str:
    return "".join(ch for ch in (valor or "") if ch.isdigit())


@dataclass(frozen=True)
class Candidato:
    """What the corrector knows of a customer, read before asking ARCA so no session is held while waiting.

    `condicion_fiscal` is the customer's condition as Pricing sees it now (see `condicion_iva_efectiva`)."""

    cust_id: int
    documento_tipo: Optional[str]
    documento: str
    condicion_fiscal: Optional[str]
    verificada_el: Optional[datetime]
    # The condition the customer's source holds (the GBP mirror, else `odoo_clientes`), before any correction.
    condicion_origen: Optional[str] = None
    # That source is GBP's mirror. When it is our record, that one may hold our own previous correction.
    origen_es_gbp: bool = False
    # How long an ARCA answer stands (the tax registry's `ttl_days`).
    verificar_cada: timedelta = VERIFICAR_CADA


def candidatos(db: Session, cust_ids: Iterable[int]) -> dict[int, Candidato]:
    """The customers Pricing holds among `cust_ids` (the GBP mirror first, else its own record), in three bulk
    reads. An id found in neither is left out."""
    ids = sorted({int(i) for i in cust_ids})
    if not ids:
        return {}
    estados = {
        e.cust_id: e for e in db.scalars(select(ClienteCondicionIva).where(ClienteCondicionIva.cust_id.in_(ids)))
    }
    propios = {
        c.pricing_cust_id: c for c in db.scalars(select(OdooCliente).where(OdooCliente.pricing_cust_id.in_(ids)))
    }
    espejo = {
        cust_id: (taxnumber, tnt_id, fc_desc)
        for cust_id, taxnumber, tnt_id, fc_desc in db.execute(
            select(TBCustomer.cust_id, TBCustomer.cust_taxnumber, TBCustomer.tnt_id, TBFiscalClass.fc_desc)
            .outerjoin(TBFiscalClass, TBFiscalClass.fc_id == TBCustomer.fc_id)
            .where(TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(ids))
        )
    }
    verificar_cada = registry.read_config(db).ttl
    resultado: dict[int, Candidato] = {}
    for cust_id in ids:
        estado = estados.get(cust_id)
        propio = propios.get(cust_id)
        if propio is None and cust_id not in espejo:
            continue
        tipo, documento, condicion = None, "", None
        if cust_id in espejo:
            taxnumber, tnt_id, condicion = espejo[cust_id]
            tipo = "DNI" if tnt_id == TIPO_DOCUMENTO_GBP["DNI"] else "CUIT"
            documento = _digitos(taxnumber)
        origen_es_gbp = bool(condicion and condicion.strip())
        if propio is not None:
            # GBP rules while people still edit customers there (owner, 23/12); our record is a copy made from it, and
            # may be older. It fills what the mirror does not have yet: a customer just created here.
            if propio.documento and documento in ("", propio.documento):
                tipo, documento = propio.documento_tipo, propio.documento
            condicion = condicion if origen_es_gbp else propio.condicion_fiscal
        origen = condicion.strip() if condicion else None
        efectiva = origen
        if estado is not None and estado.condicion_fiscal and _mismo(origen, estado.condicion_origen):
            # The correction stands only while the source still holds what it held when corrected; a later change
            # there (a Consumidor Final someone set, a GBP edit) is a newer decision and wins.
            efectiva = estado.condicion_fiscal
        resultado[cust_id] = Candidato(
            cust_id=cust_id,
            documento_tipo=tipo,
            documento=documento,
            condicion_fiscal=efectiva,
            verificada_el=estado.verificada_el if estado is not None else None,
            condicion_origen=origen,
            origen_es_gbp=origen_es_gbp,
            verificar_cada=verificar_cada,
        )
    return resultado


def _mismo(a: Optional[str], b: Optional[str]) -> bool:
    """The same IVA condition, whatever label spells it; labels no condition matches are compared as text."""
    canonica_a, canonica_b = canonical_condicion_iva(a), canonical_condicion_iva(b)
    if canonica_a or canonica_b:
        return canonica_a == canonica_b
    return (a or "").strip() == (b or "").strip()


def condicion_iva_efectiva(db: Session, cust_ids: Iterable[int]) -> dict[int, Optional[str]]:
    """The IVA condition an order flow must use for each customer: the corrector's while the source has not changed
    since, else the GBP mirror's fiscal class, else Pricing's record."""
    return {cust_id: c.condicion_fiscal for cust_id, c in candidatos(db, cust_ids).items()}


def comparar_con_gbp(db: Session) -> None:
    """What GBP stored of the customers created here with a DNI as Consumidor Final (`odoo_clientes`). GBP can store
    another condition by itself (23/12: the only one there was, as Responsable Inscripto), and has no service to
    correct it. The first time GBP's own data is seen, a different one leaves ours as a correction over it; the first
    one seen is kept in `condicion_origen` either way. After that, a change in GBP is somebody's and enters (owner's
    rule). With a CUIT in GBP it is no longer a DNI customer: GBP's condition rules. Commits."""
    filas = db.execute(
        select(OdooCliente, TBFiscalClass.fc_desc, TBCustomer.cust_taxnumber, ClienteCondicionIva)
        .join(TBCustomer, (TBCustomer.comp_id == COMP_ID) & (TBCustomer.cust_id == OdooCliente.pricing_cust_id))
        .join(TBFiscalClass, TBFiscalClass.fc_id == TBCustomer.fc_id)
        .outerjoin(ClienteCondicionIva, ClienteCondicionIva.cust_id == OdooCliente.pricing_cust_id)
        # Without GBP's date the copy is still ours, from the create.
        .where(
            OdooCliente.origen == "alta",
            OdooCliente.documento_tipo == "DNI",
            TBCustomer.cust_lastupdate.is_not(None),
            TBFiscalClass.fc_desc.is_not(None),
        )
    ).all()
    for propio, en_gbp, documento, estado in filas:
        cust_id = propio.pricing_cust_id
        con_cuit = len(_digitos(documento)) == 11
        if estado is None:
            if canonical_condicion_iva(propio.condicion_fiscal) != CONDICION_CONSUMIDOR_FINAL:
                continue
            valores = {"cust_id": cust_id, "condicion_origen": en_gbp}
            if con_cuit:
                propio.condicion_fiscal = en_gbp.strip()[:_LARGO_CONDICION]
            elif not _mismo(propio.condicion_fiscal, en_gbp):
                fc_id, nuestra = etiquetas_fiscales(db)[CONDICION_CONSUMIDOR_FINAL]
                valores |= {"condicion_fiscal": nuestra, "fc_id": fc_id}
                logger.warning("clientes: GBP stored cust_id=%s as %r, created here as %r", cust_id, en_gbp, nuestra)
            # Two syncs may compare the same customer at once.
            db.execute(insert(ClienteCondicionIva.__table__).values(valores).on_conflict_do_nothing())
        elif not _mismo(en_gbp, estado.condicion_origen) or (
            # Only ours goes with the DNI: one corrected with ARCA is about the CUIT, and is never Consumidor Final.
            con_cuit and canonical_condicion_iva(estado.condicion_fiscal) == CONDICION_CONSUMIDOR_FINAL
        ):
            propio.condicion_fiscal = en_gbp.strip()[:_LARGO_CONDICION]
            estado.condicion_fiscal, estado.fc_id, estado.condicion_origen = None, None, en_gbp
    db.commit()


def corregida_sobre_gbp(db: Session, cust_id: int) -> Optional[ClienteCondicionIva]:
    """The correction `comparar_con_gbp` keeps over GBP's condition (`condicion_origen`), for the card."""
    return db.scalar(
        select(ClienteCondicionIva)
        .join(OdooCliente, OdooCliente.pricing_cust_id == ClienteCondicionIva.cust_id)
        .where(
            ClienteCondicionIva.cust_id == cust_id,
            ClienteCondicionIva.condicion_fiscal.is_not(None),
            OdooCliente.origen == "alta",
            OdooCliente.documento_tipo == "DNI",
        )
    )


def etiquetas_fiscales(db: Session) -> dict[str, tuple[int, str]]:
    """Canonical condition -> (fc_id, the GBP fiscal-class label the loader stores); the lowest `fc_id` wins. Read
    once per batch."""
    etiquetas: dict[str, tuple[int, str]] = {}
    filas = db.execute(select(TBFiscalClass.fc_id, TBFiscalClass.fc_desc).order_by(TBFiscalClass.fc_id))
    for fc_id, descripcion in filas:
        canonica = canonical_condicion_iva(descripcion)
        if canonica and canonica not in etiquetas:
            etiquetas[canonica] = (int(fc_id), descripcion.strip()[:_LARGO_CONDICION])
    return etiquetas


@dataclass(frozen=True)
class Respuesta:
    """A candidate with what to apply: `resultado` decided without ARCA, or ARCA's `persona`."""

    candidato: Candidato
    resultado: Optional[str] = None
    persona: Optional[dict[str, Any]] = None


def _sin_consultar(candidato: Candidato, now: datetime) -> Optional[str]:
    """The outcome when ARCA must not be asked, else None."""
    if candidato.documento_tipo == "DNI":
        return DNI
    if not validar_cuit(candidato.documento):
        return CUIT_INVALIDO
    if candidato.verificada_el and como_utc(candidato.verificada_el) > now - candidato.verificar_cada:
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
    except AfipServiceError as exc:
        if _persona_inexistente(exc):
            logger.info("AFIP corrector: cust_id=%s not found in ARCA, nothing changed", candidato.cust_id)
            return Respuesta(candidato, resultado=SIN_PERSONA_ARCA)
        logger.warning(
            "AFIP corrector: ARCA did not answer for cust_id=%s (%s), nothing changed",
            candidato.cust_id,
            exc.message,
        )
        return Respuesta(candidato, resultado=ERROR_ARCA)
    except (TimeoutError, httpx.HTTPError) as exc:
        logger.warning(
            "AFIP corrector: ARCA did not answer for cust_id=%s (%s), nothing changed",
            candidato.cust_id,
            type(exc).__name__,
        )
        return Respuesta(candidato, resultado=ERROR_ARCA)
    if persona.get("constanciaError"):
        # The Constancia call failed and `get_persona` fell back to A13, which never carries taxes: no answer.
        logger.warning(
            "AFIP corrector: the Constancia did not answer for cust_id=%s, nothing changed", candidato.cust_id
        )
        return Respuesta(candidato, resultado=ERROR_ARCA)
    return Respuesta(candidato, persona=persona)


def _estado(db: Session, cust_id: int) -> ClienteCondicionIva:
    estado = db.get(ClienteCondicionIva, cust_id)
    if estado is None:
        estado = ClienteCondicionIva(cust_id=cust_id)
        db.add(estado)
    return estado


def aplicar(
    db: Session,
    respuesta: Respuesta,
    *,
    fuente: str,
    now: datetime,
    etiquetas: Optional[dict[str, tuple[int, str]]] = None,
) -> str:
    """Apply one answer: stamp the customer, and on a mismatch with a positive ARCA registration store the corrected
    condition (plus `odoo_clientes.condicion_fiscal` when that row exists) with a historial row. Flushes, never
    commits. Returns one of `RESULTADOS`.

    The guards are checked again on the customer as it is NOW: someone may have set it to Consumidor Final (or
    another run stamped it) while ARCA was answering, and that must win over the answer."""
    if fuente not in FUENTES:
        raise ValueError(f"fuente desconocida: {fuente}")
    cust_id = respuesta.candidato.cust_id
    actual = candidatos(db, [cust_id]).get(cust_id)
    if actual is None:
        return SIN_CLIENTE
    if respuesta.resultado is None:
        guarda = _sin_consultar(actual, now)
        if guarda is not None:
            respuesta = Respuesta(actual, resultado=guarda)
    if respuesta.resultado in (DNI, RECIENTE, ERROR_ARCA):
        # DNI: never checked. RECIENTE: already stamped. ERROR_ARCA: left unstamped, the next use asks again.
        return respuesta.resultado
    estado = _estado(db, cust_id)
    estado.verificada_el = now
    if respuesta.resultado == SIN_PERSONA_ARCA:
        with registry.best_effort(db, "ARCA's unknown person"):
            registry.record_unknown_person(db, respuesta.candidato.documento, source=_REGISTRY_SOURCE[fuente], now=now)
    if respuesta.resultado is not None:  # CF_GUARDADO, CUIT_INVALIDO, SIN_PERSONA_ARCA: settled until the next period
        db.flush()
        return respuesta.resultado

    with registry.best_effort(db, "ARCA's answer"):
        registry.record_answer(
            db, respuesta.candidato.documento, respuesta.persona or {}, source=_REGISTRY_SOURCE[fuente], now=now
        )
    arca, motivo = AfipService.derivar_condicion_iva(respuesta.persona or {})
    if arca is None or arca == CONDICION_CONSUMIDOR_FINAL_ARCA:
        db.flush()
        logger.info("AFIP corrector: cust_id=%s unknown in ARCA (%s), nothing changed", cust_id, motivo or arca)
        return SIN_DATO_ARCA
    canonica = canonical_condicion_iva(arca)
    if canonica == canonical_condicion_iva(actual.condicion_fiscal):
        db.flush()
        return COINCIDE

    if etiquetas is None:
        etiquetas = etiquetas_fiscales(db)
    clase = etiquetas.get(canonica) if canonica else None
    if clase is None:
        db.flush()
        logger.warning("AFIP corrector: no fiscal class for %r, cust_id=%s unchanged", arca, cust_id)
        return SIN_CLASE_FISCAL

    fc_id, nueva = clase
    propio = db.get(OdooCliente, cust_id)
    if (
        actual.origen_es_gbp
        or propio is None
        or not estado.condicion_fiscal
        or not _mismo(propio.condicion_fiscal, estado.condicion_fiscal)
    ):
        estado.condicion_origen = actual.condicion_origen
    # else the source is Pricing's record and it holds our previous correction: the value noted then stays.
    estado.condicion_fiscal, estado.fc_id = nueva, fc_id
    if propio is not None:
        propio.condicion_fiscal = nueva
    with registry.best_effort(db, "closing the review row"):
        registry.close_for_customer(db, cust_id)
    db.add(
        ClienteCondicionIvaHistorial(
            cust_id=cust_id,
            valor_anterior=actual.condicion_fiscal,
            valor_nuevo=nueva,
            condicion_arca=arca,
            fuente=fuente,
        )
    )
    db.flush()
    logger.info(
        "AFIP corrector: cust_id=%s %r -> %r (ARCA: %s, fuente=%s)",
        cust_id,
        actual.condicion_fiscal,
        nueva,
        arca,
        fuente,
    )
    return CORREGIDA


async def verificar_al_usar(
    db: Session,
    cust_id: int,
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
    candidato = candidatos(db, [cust_id]).get(cust_id)
    if candidato is None:
        return SIN_CLIENTE
    respuesta = await consultar(candidato, afip, now)
    return aplicar(db, respuesta, fuente=fuente, now=now)


def _usados_por_tn(db: Session, now: datetime, limite: int) -> list[Candidato]:
    """Customers linked to a TN order in the last `USO_TN_VENTANA` and due for a check, most recent use first.

    DNI customers never ask ARCA and are never stamped, so they are dropped before the limit and never take a place
    of the batch; a customer Pricing does not hold is dropped too."""
    ultimo_uso = func.max(TnOrder.cliente_matched_at)
    consulta = (
        select(TnOrder.cliente_id)
        .outerjoin(ClienteCondicionIva, ClienteCondicionIva.cust_id == TnOrder.cliente_id)
        .where(
            TnOrder.cliente_id.is_not(None),
            TnOrder.cliente_matched_at >= now - USO_TN_VENTANA,
            or_(
                ClienteCondicionIva.verificada_el.is_(None),
                ClienteCondicionIva.verificada_el <= now - registry.read_config(db).ttl,
            ),
        )
        .group_by(TnOrder.cliente_id)
        .order_by(ultimo_uso.desc(), TnOrder.cliente_id)
    )
    orden = [int(i) for i in db.scalars(consulta)]
    por_id = candidatos(db, orden)
    return [por_id[i] for i in orden if i in por_id and por_id[i].documento_tipo != "DNI"][:limite]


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
    ask ARCA with none open, then apply every answer in a second session. One customer's failure never stops the
    others; `FALLOS_PARA_CORTAR` failures in a row do (ARCA or WSAA is down: the rest would fail the same way and
    stay due), and so does less than one ARCA timeout left before `deadline`. Returns a count per outcome."""
    now = now or datetime.now(timezone.utc)
    contadores = {r: 0 for r in RESULTADOS}
    with abrir_sesion() as db:
        lote = _usados_por_tn(db, now, limite)
    if not lote:
        return contadores

    if afip is None:
        try:
            afip = AfipService()  # once per batch: it rebuilds the certificate from settings
        except AfipServiceError as exc:
            logger.warning("AFIP corrector: AFIP not usable (%s), nothing checked", exc.message)
            contadores[ERROR_ARCA] = len(lote)
            return contadores

    respuestas: list[Respuesta] = []
    fallos_seguidos = 0
    for candidato in lote:
        if deadline and (deadline - datetime.now(timezone.utc)).total_seconds() < CONSULTA_TIMEOUT_SECONDS:
            break
        respuesta = await consultar(candidato, afip, now)
        respuestas.append(respuesta)
        fallos_seguidos = fallos_seguidos + 1 if respuesta.resultado == ERROR_ARCA else 0
        if fallos_seguidos >= FALLOS_PARA_CORTAR:
            break

    with abrir_sesion() as db:
        etiquetas = etiquetas_fiscales(db)
        for respuesta in respuestas:
            contadores[aplicar(db, respuesta, fuente=FUENTE_TN_PEDIDO, now=now, etiquetas=etiquetas)] += 1
        db.commit()
    return contadores
