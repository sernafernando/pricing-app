"""`odoo.clientes`: the pending-to-Odoo retry of customers created from Pricing (cargador-clientes S7), and the
confirmation of creates whose GBP answer was lost (S11).

First phase, GBP (S11): a create whose GBP outcome is unknown leaves its document claimed as `incierto` in
`clientes_altas_en_curso` (so is an `en_curso` claim older than `CLAIM_VENCIDO`: its request died). Each due claim is
taken for this run by a conditional bump of `proximo_intento_el` (committed), then checked by a LIVE GBP read of the
document (`services/clientes_alta._reconciliar_gbp`) with no transaction open, then settled in a short transaction:
- exactly one match Pricing does not hold (`clientes_alta.confirmable`): the customer is saved as the create would
  have (`agregar_cliente`, origin `alta`, its creator, its real seller), the claim deleted in the same commit, and
  its Odoo partner made by the phase below. The WhatsApp chat it was created from, if any, is linked to it in that commit;
- no match `PLAZO_AUSENCIA` after the claim: GBP did not create it; the claim is deleted and the document is free;
- no match yet, or the read failed (an answer that is not GBP's customers included): retried with the Odoo backoff
  (only the error type is kept);
- the customer is in GBP but could not be saved here: retried with the same backoff, and its number kept in the claim;
- the claim has the number GBP gave (`clientes_alta.numero_gbp`): only that customer settles it; a read without it is
  retried and never releases the document;
- the `MAX_INTENTOS`-th failed read or save rings the bell once; the retries go on;
- several matches, or one Pricing already holds: kept `incierto` and no longer retried; the
  `usuarios.gestionar_odoo` holders get ONE bell notice (cust_ids and document type only) to resolve it from
  "Nuevo cliente" (`services/clientes_alta_pendiente`).

Second phase, Odoo:
A customer is created in GBP first; when its Odoo partner could not be made right then, its `odoo_clientes` row stays
`pendiente`. This handler drains those rows (LISTEN `odoo_clientes`, plus a one-minute safety poll): one transaction
per row, the row locked (`SKIP LOCKED` on Postgres) through the idempotent partner call
(`services/odoo/clientes.asegurar_partner`), so a retry links a partner that already exists instead of making a
second one. GBP is only read here, never written.

A failure records only the error's type and Odoo operation and backs off like the Odoo user sync (2^attempts minutes,
at most 6 h). The `MAX_INTENTOS`-th failure warns the `usuarios.gestionar_odoo`
holders once (bell) and the row stops. With `own_key` on, one that a person created goes with their key: it does not
stop, and while the key does not work it waits without counting.

Third phase: what a person changed in a customer that is in Odoo, with their key (`services/odoo/customer_edits`).
The Odoo phase does not run while Odoo or the system operator (`ODOO_SISTEMA_UID` / `ODOO_SISTEMA_KEY`) is not
configured; the GBP phase still does.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone
from typing import Optional

from sqlalchemy import false, or_

from app.core.database import get_background_db
from app.models.notificacion import SeveridadNotificacion
from app.models.odoo_cliente import ALTA_INCIERTA, ODOO_PENDIENTE, AltaClienteEnCurso, OdooCliente
from app.services import clientes_alta as servicio_alta
from app.services import whatsapp_alta
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.odoo import clientes as partner
from app.services.odoo import customer_edits, own_key
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.workers.context import JobResult, WorkerContext
from app.workers.handlers.odoo_sync import LOTE, MAX_INTENTOS, _descripcion_error, backoff

logger = logging.getLogger(__name__)

HANDLER_NAME = "odoo.clientes"
TIPO_AVISO_ALTA = "clientes.alta_por_revisar"
COMO_RESOLVER = "Para resolverla: Clientes → Nuevo cliente, buscá el documento y tocá Revisar en GBP."
# `ultimo_error` of a claim whose customer GBP created but does not show.
NO_VISIBLE = "ClienteNoVisibleEnGbp"
# How long a claim taken by one run is hidden from another run while its GBP read is in flight.
TOMA = timedelta(minutes=5)

CONFIRMADA, AUSENTE, PENDIENTE, A_REVISAR = "confirmadas", "ausentes", "pendientes", "a_revisar"


def _postgres(db) -> bool:
    return db.get_bind().dialect.name == "postgresql"


def _pendientes(db, ahora: datetime):
    # The hourly load leaves the ones a person created to this queue: those never stop.
    goes_on = partner.of_a_person() if own_key.is_on() else false()
    return db.query(OdooCliente).filter(
        OdooCliente.odoo_estado == ODOO_PENDIENTE,
        OdooCliente.origen == "alta",  # one of GBP goes whole, by `odoo.on_choice`
        OdooCliente.odoo_proximo_intento_el <= ahora,
        or_(OdooCliente.odoo_intentos < MAX_INTENTOS, goes_on),
    )


def _reclamar(ahora: datetime, excluidos: set[int]) -> list[int]:
    """The ids of the due rows, oldest due first (a short read; each row is locked again when processed)."""
    with get_background_db() as db:
        query = _pendientes(db, ahora).with_entities(OdooCliente.pricing_cust_id)
        if excluidos:
            query = query.filter(OdooCliente.pricing_cust_id.notin_(excluidos))
        query = query.order_by(OdooCliente.odoo_proximo_intento_el).limit(LOTE)
        if _postgres(db):
            query = query.with_for_update(skip_locked=True)
        return [int(cust_id) for (cust_id,) in query.all()]


def _procesar(cust_id: int) -> bool | Exception:
    """Make or link the partner in the row's own transaction: True when done, False when the row is no longer due
    (done meanwhile, or held by another worker), the exception when it failed."""
    try:
        with get_background_db() as db:
            query = _pendientes(db, datetime.now(timezone.utc)).filter(OdooCliente.pricing_cust_id == cust_id)
            if _postgres(db):
                query = query.with_for_update(skip_locked=True)
            fila = query.first()
            if fila is None:
                return False
            fila.marcar_odoo_creado(partner.pasar(partner.valores_partner(fila), partner.person_for(fila)))
    except Exception as exc:  # noqa: BLE001 - any failure is charged to the row, never stops the queue
        return exc
    return True


def _cobrar(cust_id: int, exc: Exception) -> None:
    """Record a failure; the `MAX_INTENTOS`-th one sends the single bell notice."""
    with get_background_db() as db:
        fila = db.get(OdooCliente, cust_id)
        if fila is None or fila.odoo_estado != ODOO_PENDIENTE:
            return
        counted = fila.odoo_intentos
        partner.registrar_fallo(db, fila, exc)
        if fila.odoo_intentos == MAX_INTENTOS and counted != MAX_INTENTOS:
            goes_on = own_key.is_on() and fila.creado_por_usuario_id is not None
            crear_notificaciones_para_permisos(
                db,
                permisos_requeridos=[PERMISO_GESTIONAR],
                tipo=partner.TIPO_AVISO,
                mensaje=(
                    f"No se pudo crear en Odoo el cliente {cust_id} tras {fila.odoo_intentos} intentos "
                    f"({type(exc).__name__}). Ya existe en GBP; "
                    + ("Se sigue intentando." if goes_on else "no se reintentará solo.")
                ),
                severidad=SeveridadNotificacion.CRITICAL,
            )


# --- GBP phase: creates whose GBP answer was lost (S11) ------------------------------------------------------------


def _altas_debidas(ahora: datetime) -> list[str]:
    """Turn the stale `en_curso` claims into `incierto`, and list the documents of the due ones, oldest due first."""
    with get_background_db() as db:
        servicio_alta.vencer_reclamos(db, ahora)
        query = (
            db.query(AltaClienteEnCurso.documento)
            .filter(AltaClienteEnCurso.estado == ALTA_INCIERTA, AltaClienteEnCurso.proximo_intento_el <= ahora)
            .order_by(AltaClienteEnCurso.proximo_intento_el)
            .limit(LOTE)
        )
        return [documento for (documento,) in query.all()]


def _tomar_alta(documento: str, ahora: datetime) -> Optional[datetime]:
    """Take the claim for this run (conditional bump, committed); its creation time, or None when another run took it
    or it was settled meanwhile."""
    with get_background_db() as db:
        tomadas = (
            db.query(AltaClienteEnCurso)
            .filter(
                AltaClienteEnCurso.documento == documento,
                AltaClienteEnCurso.estado == ALTA_INCIERTA,
                AltaClienteEnCurso.proximo_intento_el <= ahora,
            )
            .update({AltaClienteEnCurso.proximo_intento_el: ahora + TOMA}, synchronize_session=False)
        )
        if not tomadas:
            return None
        return db.query(AltaClienteEnCurso.creado_el).filter(AltaClienteEnCurso.documento == documento).scalar()


def _leer_gbp(documento: str, creado_el: datetime) -> dict[int, Optional[int]] | Exception:
    """The live GBP read, with no transaction open; the exception when it failed."""
    try:
        return asyncio.run(servicio_alta._reconciliar_gbp(documento, creado_el))
    except Exception as exc:  # noqa: BLE001 - a failed read is retried later, never stops the queue
        return exc


def _avisar_alta(db, mensaje: str) -> None:
    crear_notificaciones_para_permisos(
        db,
        permisos_requeridos=[PERMISO_GESTIONAR],
        tipo=TIPO_AVISO_ALTA,
        mensaje=mensaje,
        severidad=SeveridadNotificacion.WARNING,
    )


def _tipo_documento(reclamo: AltaClienteEnCurso) -> str:
    return (reclamo.datos or {}).get("documento_tipo") or "documento"


def _reintentar(db, reclamo: AltaClienteEnCurso, ahora: datetime, error: Optional[str]) -> str:
    reclamo.intentos = int(reclamo.intentos or 0) + 1
    reclamo.proximo_intento_el = ahora + backoff(reclamo.intentos)
    reclamo.ultimo_error = error
    if error is not None and reclamo.intentos == MAX_INTENTOS:
        _avisar_alta(
            db,
            f"Un alta de cliente ({_tipo_documento(reclamo)}) sigue sin confirmarse tras {reclamo.intentos} intentos "
            f"({error}). Se sigue reintentando; mientras tanto ese documento no se puede volver a dar de alta. "
            f"{COMO_RESOLVER}",
        )
    return PENDIENTE


def _vigente(db, documento: str, creado_el: datetime) -> Optional[AltaClienteEnCurso]:
    """The claim this run read GBP for, locked; None when it was settled meanwhile, even if a new create took the
    document since (a person can settle it from the screen)."""
    reclamo = db.get(AltaClienteEnCurso, documento, populate_existing=True, with_for_update=True)
    if reclamo is None or reclamo.estado != ALTA_INCIERTA or reclamo.creado_el != creado_el:
        return None
    return reclamo


def _cobrar_alta(
    documento: str, creado_el: datetime, encontrados: dict[int, Optional[int]] | Exception, exc: Exception
) -> None:
    """Charge a failed save to its claim (error type only) and keep the number GBP showed, in its own transaction."""
    try:
        with get_background_db() as db:
            reclamo = _vigente(db, documento, creado_el)
            if reclamo is not None:
                if not isinstance(encontrados, Exception):
                    cust_id = servicio_alta.confirmable(db, servicio_alta.solo_el_creado(reclamo, encontrados))
                    if cust_id is not None:
                        servicio_alta.recordar_numero_gbp(reclamo, cust_id)
                _reintentar(db, reclamo, datetime.now(timezone.utc), _descripcion_error(exc))
    except Exception as fallo:  # noqa: BLE001 - the claim is due again after TOMA anyway
        logger.error("%s: lost GBP create failure not recorded: %s", HANDLER_NAME, _descripcion_error(fallo))


def _aplicar_alta(
    documento: str,
    creado_el: datetime,
    encontrados: dict[int, Optional[int]] | Exception,
    ahora: datetime,
    vinculados: list[int],
) -> Optional[str]:
    """Settle a claim from its GBP read, in one short transaction (module docstring); None when it was settled
    meanwhile. The WhatsApp chat it links is added to `vinculados`, to be told once committed."""
    with get_background_db() as db:
        reclamo = _vigente(db, documento, creado_el)
        if reclamo is None:
            return None
        if isinstance(encontrados, Exception):
            return _reintentar(db, reclamo, ahora, _descripcion_error(encontrados))
        encontrados = servicio_alta.solo_el_creado(reclamo, encontrados)
        cust_id = servicio_alta.confirmable(db, encontrados)
        if cust_id is not None:
            alta = servicio_alta.alta_del_reclamo(reclamo)
            chat_id, creador = servicio_alta.chat_del_reclamo(reclamo), reclamo.creado_por_usuario_id
            servicio_alta.agregar_cliente(db, alta, cust_id, creador, ahora)
            partner.notificar(db)
            logger.info(
                "%s: lost GBP create confirmed as cust_id %s (type %s)", HANDLER_NAME, cust_id, alta.documento_tipo
            )
            chat_vinculado = whatsapp_alta.vincular_chat(db, chat_id, cust_id, creador)
            if chat_vinculado is not None:
                vinculados.append(chat_vinculado)
            return CONFIRMADA
        if not encontrados:
            if servicio_alta.numero_gbp(reclamo) is not None:
                return _reintentar(db, reclamo, ahora, NO_VISIBLE)
            if ahora - servicio_alta.como_utc(reclamo.creado_el) >= servicio_alta.PLAZO_AUSENCIA:
                db.delete(reclamo)
                logger.info("%s: lost GBP create confirmed absent, document released", HANDLER_NAME)
                return AUSENTE
            return _reintentar(db, reclamo, ahora, None)
        reclamo.proximo_intento_el = None
        reclamo.ultimo_error = "RevisionManual"
        numeros = ", ".join(str(c) for c in sorted(encontrados))
        _avisar_alta(
            db,
            f"No se pudo confirmar solo un alta de cliente ({_tipo_documento(reclamo)}) cuya respuesta de GBP se "
            f"perdió: hay que revisarla a mano. Clientes de GBP con ese documento: {numeros}. Hasta resolverla, ese "
            f"documento no se puede volver a dar de alta. {COMO_RESOLVER}",
        )
        logger.warning("%s: lost GBP create needs a manual check (%s matches)", HANDLER_NAME, len(encontrados))
        return A_REVISAR


def _avisar_vinculos(chat_ids: list[int]) -> None:
    """After the commit, outside the claim's failure handling: the claim is settled."""
    if not chat_ids:
        return
    try:
        with get_background_db() as db:
            for chat_id in chat_ids:
                whatsapp_alta.avisar_vinculo(db, chat_id)
    except Exception as exc:  # noqa: BLE001 - a lost notice never stops the queue
        logger.warning("%s: WhatsApp link not told: %s", HANDLER_NAME, _descripcion_error(exc))


def _confirmar_altas(ctx: WorkerContext) -> dict[str, int]:
    """The GBP phase; the count per outcome, empty when no claim was due."""
    conteo = {CONFIRMADA: 0, AUSENTE: 0, PENDIENTE: 0, A_REVISAR: 0}
    procesadas = 0
    for documento in _altas_debidas(datetime.now(timezone.utc)):
        if datetime.now(timezone.utc) >= ctx.deadline or ctx.stop_requested():
            break
        creado_el = _tomar_alta(documento, datetime.now(timezone.utc))
        if creado_el is None:
            continue
        encontrados = _leer_gbp(documento, creado_el)
        vinculados: list[int] = []
        try:
            resultado = _aplicar_alta(documento, creado_el, encontrados, datetime.now(timezone.utc), vinculados)
        except Exception as exc:  # noqa: BLE001 - one claim's failure never stops the queue
            logger.warning("%s: lost GBP create not settled: %s", HANDLER_NAME, _descripcion_error(exc))
            _cobrar_alta(documento, creado_el, encontrados, exc)
            resultado = PENDIENTE
        else:
            _avisar_vinculos(vinculados)
        if resultado is not None:
            conteo[resultado] += 1
            procesadas += 1
    if procesadas:
        logger.info("%s: lost GBP creates %s", HANDLER_NAME, conteo)
    return conteo if procesadas else {}


class OdooClientesHandler:
    """`JobHandler` that confirms the lost GBP creates, then drains the pending-to-Odoo customers."""

    name = HANDLER_NAME
    channels: tuple[str, ...] = (partner.CANAL,)
    interval: timedelta | None = timedelta(minutes=1)
    run_at_local: time | None = None

    def run(self, ctx: WorkerContext) -> JobResult:
        gbp = _confirmar_altas(ctx)
        detalle = self._drenar_odoo(ctx)
        if gbp:
            detalle["gbp"] = gbp
        return JobResult(success=True, detail=detalle)

    def _drenar_odoo(self, ctx: WorkerContext) -> dict:
        if not partner.configurado():
            return {"skipped": "not configured"}
        hechos = fallidos = 0
        vistos: set[int] = set()
        while datetime.now(timezone.utc) < ctx.deadline and not ctx.stop_requested():
            lote = _reclamar(datetime.now(timezone.utc), vistos)
            if not lote:
                break
            for cust_id in lote:
                if datetime.now(timezone.utc) >= ctx.deadline or ctx.stop_requested():
                    break
                vistos.add(cust_id)
                resultado = _procesar(cust_id)
                if isinstance(resultado, Exception):
                    fallidos += 1
                    logger.warning("%s: cust_id=%s failed: %s", HANDLER_NAME, cust_id, _descripcion_error(resultado))
                    _cobrar(cust_id, resultado)
                elif resultado:
                    hechos += 1
        if hechos or fallidos:
            logger.info("%s: created=%s failed=%s", HANDLER_NAME, hechos, fallidos)
        detalle = {"created": hechos, "failed": fallidos}
        if own_key.edits_on():
            seguir = lambda: datetime.now(timezone.utc) < ctx.deadline and not ctx.stop_requested()  # noqa: E731
            detalle["edits"], detalle["edits_failed"] = customer_edits.drain(datetime.now(timezone.utc), LOTE, seguir)
        return detalle


handler = OdooClientesHandler()
