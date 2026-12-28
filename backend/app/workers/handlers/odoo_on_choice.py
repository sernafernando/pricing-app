"""`odoo.on_choice`: sends to Odoo the customers and products chosen in a venta por fuera (`services/odoo/on_choice`).

Every 5 seconds, in its own thread: somebody is looking at "Pasando a Odoo…". It does nothing while its switch is off.
A failure keeps only the error's type and is tried again after 2, 4, 8... minutes, at most 6 hours, and never stops: the
sale was already saved. The customers' `MAX_INTENTOS`-th failure, or a contact a person has to link, rings the bell of
the `usuarios.gestionar_odoo` holders once."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Optional

from sqlalchemy import select

from app.core.database import get_background_db
from app.models.notificacion import SeveridadNotificacion
from app.models.odoo_cliente import ODOO_PENDIENTE, OdooCliente
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.odoo import clientes, clientes_carga, on_choice, productos
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo.rpc import OdooError, OdooNoConfigurado
from app.workers.context import JobResult, WorkerContext
from app.workers.handlers.odoo_sync import LOTE, MAX_INTENTOS, _descripcion_error, backoff

logger = logging.getLogger(__name__)

NOTICE_KIND = "odoo.cliente_error"
# How long the ones taken are hidden from another run while Odoo answers.
TAKEN = timedelta(minutes=5)


def _now() -> datetime:
    return datetime.now(UTC)


def _take(now: datetime) -> list[int]:
    """The waiting customers that are due, taken for this run. The ones created from Pricing have their own queue."""
    with get_background_db() as db:
        rows = db.scalars(
            select(OdooCliente)
            .where(
                OdooCliente.odoo_estado == ODOO_PENDIENTE,
                OdooCliente.origen == "backfill",
                OdooCliente.odoo_proximo_intento_el <= now,
            )
            .order_by(OdooCliente.odoo_proximo_intento_el)
            .limit(LOTE)
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            row.odoo_proximo_intento_el = now + TAKEN
        return [row.pricing_cust_id for row in rows]


def _customers(ctx: WorkerContext) -> dict[str, int]:
    now = _now()
    ids = _take(now)
    if not ids:
        return {}
    failed = _send(ids)
    for cust_id, error in failed.items():
        _failed(cust_id, error, now)
    return {"customers": len(ids) - len(failed), "customers_failed": len(failed)}


def _send(ids: list[int]) -> dict[int, str]:
    """Send them, and return why each of the ones that did not go. Whatever it is, it is written down and waits."""
    try:
        return clientes_carga.send_waiting(ids)
    except (OdooError, OdooNoConfigurado) as error:
        logger.warning("odoo.on_choice: customers: %s", _descripcion_error(error))
        return dict.fromkeys(ids, _descripcion_error(error))
    except Exception as error:
        logger.exception("odoo.on_choice: customers")
        if len(ids) == 1:
            return {ids[0]: type(error).__name__}
    # One of them is the bad one: the others do not wait for it.
    return {number: why for one in ids for number, why in _send([one]).items()}


def _failed(cust_id: int, error: str, now: datetime) -> None:
    with get_background_db() as db:
        row = db.get(OdooCliente, cust_id, with_for_update=True)
        if row is None or row.odoo_estado != ODOO_PENDIENTE:
            return  # the full load did it meanwhile
        told = row.odoo_ultimo_error == clientes_carga.HELD
        row.odoo_intentos += 1
        row.odoo_ultimo_error = error
        row.odoo_proximo_intento_el = now + backoff(row.odoo_intentos)
        if error == clientes_carga.HELD:
            message = f"El cliente {cust_id} no pasó a Odoo: ya hay un contacto con su documento y hay que vincularlos."
            ring = not told
        else:
            message = (
                f"El cliente {cust_id} no pasa a Odoo tras {row.odoo_intentos} intentos ({error}). Se sigue intentando."
            )
            ring = row.odoo_intentos == MAX_INTENTOS
        if ring:
            crear_notificaciones_para_permisos(
                db,
                permisos_requeridos=[PERMISO_GESTIONAR],
                tipo=NOTICE_KIND,
                mensaje=message,
                severidad=SeveridadNotificacion.CRITICAL,
            )


class OdooOnChoiceHandler:
    """`JobHandler` for `odoo.on_choice`."""

    name = "odoo.on_choice"
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(seconds=5)
    run_at_local: Optional[time] = None
    own_thread = True
    deadline_seconds = 240

    def run(self, ctx: WorkerContext) -> JobResult:
        with get_background_db() as db:
            if not on_choice.is_on(db):
                return JobResult(success=True, detail={"skipped": "off"})
        if not clientes.configurado():
            return JobResult(success=True, detail={"skipped": "not configured"})
        detail = _customers(ctx)
        detail |= productos.pasar_pendientes(lambda: _now() < ctx.deadline and not ctx.stop_requested())
        if detail:
            logger.info("%s: %s", self.name, detail)
        return JobResult(success=True, detail=detail)


handler = OdooOnChoiceHandler()
