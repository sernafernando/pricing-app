"""`odoo.clientes`: the pending-to-Odoo retry of customers created from Pricing (cargador-clientes S7).

A customer is created in GBP first; when its Odoo partner could not be made right then, its `odoo_clientes` row stays
`pendiente`. This handler drains those rows (LISTEN `odoo_clientes`, plus a one-minute safety poll): one transaction
per row, the row locked (`SKIP LOCKED` on Postgres) through the idempotent partner call
(`services/odoo/clientes.asegurar_partner`), so a retry links a partner that already exists instead of making a
second one. GBP is never called here.

A failure records only the error's type and Odoo operation and backs off like the Odoo user sync (2^attempts minutes,
at most 6 h). The `MAX_INTENTOS`-th failure warns the `usuarios.gestionar_odoo` holders once (bell) and the row stops.
Nothing runs while Odoo or the system operator (`ODOO_SISTEMA_UID` / `ODOO_SISTEMA_KEY`) is not configured.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from app.core.database import get_background_db
from app.models.notificacion import SeveridadNotificacion
from app.models.odoo_cliente import ODOO_PENDIENTE, OdooCliente
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.odoo import clientes as partner
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.workers.context import JobResult, WorkerContext
from app.workers.handlers.odoo_sync import LOTE, MAX_INTENTOS, _descripcion_error

logger = logging.getLogger(__name__)

HANDLER_NAME = "odoo.clientes"
TIPO_AVISO = "odoo.cliente_error"


def _postgres(db) -> bool:
    return db.get_bind().dialect.name == "postgresql"


def _pendientes(db, ahora: datetime):
    return db.query(OdooCliente).filter(
        OdooCliente.odoo_estado == ODOO_PENDIENTE,
        OdooCliente.odoo_proximo_intento_el <= ahora,
        OdooCliente.odoo_intentos < MAX_INTENTOS,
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
            fila.marcar_odoo_creado(partner.asegurar_partner(partner.valores_partner(fila)))
    except Exception as exc:  # noqa: BLE001 - any failure is charged to the row, never stops the queue
        return exc
    return True


def _cobrar(cust_id: int, exc: Exception) -> None:
    """Record a failure; the `MAX_INTENTOS`-th one sends the single bell notice."""
    with get_background_db() as db:
        fila = db.get(OdooCliente, cust_id)
        if fila is None or fila.odoo_estado != ODOO_PENDIENTE:
            return
        partner.registrar_fallo(fila, exc)
        if fila.odoo_intentos >= MAX_INTENTOS:
            crear_notificaciones_para_permisos(
                db,
                permisos_requeridos=[PERMISO_GESTIONAR],
                tipo=TIPO_AVISO,
                mensaje=(
                    f"No se pudo crear en Odoo el cliente {cust_id} tras {fila.odoo_intentos} intentos "
                    f"({type(exc).__name__}). Ya existe en GBP; no se reintentará solo."
                ),
                severidad=SeveridadNotificacion.CRITICAL,
            )


class OdooClientesHandler:
    """`JobHandler` that drains the pending-to-Odoo customers."""

    name = HANDLER_NAME
    channels: tuple[str, ...] = (partner.CANAL,)
    interval: timedelta | None = timedelta(minutes=1)
    run_at_local: time | None = None

    def run(self, ctx: WorkerContext) -> JobResult:
        if not partner.configurado():
            return JobResult(success=True, detail={"skipped": "not configured"})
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
        return JobResult(success=True, detail={"created": hechos, "failed": fallidos})


handler = OdooClientesHandler()
