"""Odoo user sync on the main worker (study §4).

- `odoo_sync_usuario` drains `odoo_sync_pendientes` (LISTEN `odoo_sync`, plus a one-minute safety poll): one
  transaction per user around `sync.sincronizar_usuario`. Success removes the row unless the user was enqueued again
  meanwhile; a failure records only the error's type and operation, and backs off (2^attempts minutes, at most 6 h).
  The `MAX_INTENTOS`-th failure warns the `usuarios.gestionar_odoo` holders once (bell) and the row stops.
- `odoo_reconcile` (daily 03:20 Argentina) compares `pricing_list_users` with Pricing and enqueues every drift:
  missing/inactive twins, missing or expiring keys, live twins of users who must not have one, and twins whose groups
  are not the ones of their permissions (`services/odoo/groups`). Counts only in logs and in the bell notice.
- The same comparison runs once when the worker starts, without the notice: a switch turned on or off, or a permission
  given by a migration, reaches who already had it. It is tried again each minute until Odoo answers.

Neither touches anything when Odoo or its provisioning credential is not configured. No key is ever logged.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select

from app.core.database import get_background_db
from app.core.secretos import SecretosNoConfigurados, cifrador_odoo
from app.models.notificacion import SeveridadNotificacion
from app.models.odoo_credencial import OdooCredencial, OdooSyncPendiente
from app.models.usuario import Usuario
from app.services.notificacion_service import crear_notificaciones_para_permisos
from app.services.odoo import groups, provision, sync
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo.rpc import OdooError, OdooNoConfigurado
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_SYNC = "odoo_sync_usuario"
HANDLER_RECONCILE = "odoo_reconcile"
MAX_INTENTOS = 8
LOTE = 50
BACKOFF_MAXIMO = timedelta(hours=6)
ERROR_MAX = 300


def _configurado() -> bool:
    try:
        provision.verificar_configuracion()
        cifrador_odoo()
    except (OdooNoConfigurado, SecretosNoConfigurados):
        return False
    return True


def backoff(intentos: int) -> timedelta:
    # The exponent is capped too: a claim retried for days would overflow timedelta (review #2829 R5-4).
    return min(timedelta(minutes=2 ** min(intentos, 20)), BACKOFF_MAXIMO)


def _descripcion_error(exc: Exception) -> str:
    """Only the error's type, plus the `model.method` of an Odoo error: never a message that could echo arguments."""
    operacion = getattr(exc, "operacion", None)
    return (f"{type(exc).__name__} {operacion}" if operacion else type(exc).__name__)[:ERROR_MAX]


def _mismo_pedido(usuario_id: int, encolado_el: datetime) -> Any:
    return (OdooSyncPendiente.usuario_id == usuario_id) & (OdooSyncPendiente.encolado_el == encolado_el)


def _reclamar(ahora: datetime, excluidos: set[int]) -> list[tuple[int, datetime]]:
    with get_background_db() as db:
        query = db.query(OdooSyncPendiente.usuario_id, OdooSyncPendiente.encolado_el).filter(
            OdooSyncPendiente.proximo_intento_el <= ahora,
            OdooSyncPendiente.intentos < MAX_INTENTOS,
        )
        if excluidos:
            query = query.filter(OdooSyncPendiente.usuario_id.notin_(excluidos))
        query = query.order_by(OdooSyncPendiente.proximo_intento_el).limit(LOTE)
        if db.get_bind().dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        return [(int(usuario_id), encolado_el) for usuario_id, encolado_el in query.all()]


def _procesar(usuario_id: int, encolado_el: datetime) -> Optional[Exception]:
    """Sync one user in its own transaction; on success remove the row unless it was enqueued again meanwhile."""
    try:
        with get_background_db() as db:
            sync.sincronizar_usuario(db, usuario_id)
            db.query(OdooSyncPendiente).filter(_mismo_pedido(usuario_id, encolado_el)).delete(synchronize_session=False)
    except Exception as exc:  # noqa: BLE001 - any failure is charged to the row, never stops the queue
        return exc
    return None


def _cobrar(usuario_id: int, encolado_el: datetime, exc: Exception) -> None:
    """Record a failure; the `MAX_INTENTOS`-th one sends the single bell notice."""
    descripcion = _descripcion_error(exc)
    with get_background_db() as db:
        fila = db.query(OdooSyncPendiente).filter(_mismo_pedido(usuario_id, encolado_el)).first()
        if fila is None:
            return  # enqueued again meanwhile: the fresh request starts from zero
        fila.intentos = int(fila.intentos or 0) + 1
        fila.ultimo_error = descripcion
        fila.proximo_intento_el = datetime.now(timezone.utc) + backoff(fila.intentos)
        if fila.intentos >= MAX_INTENTOS:
            usuario = db.get(Usuario, usuario_id)
            nombre = usuario.username if usuario is not None else f"#{usuario_id} (borrado)"
            crear_notificaciones_para_permisos(
                db,
                permisos_requeridos=[PERMISO_GESTIONAR],
                tipo="odoo.sync_error",
                mensaje=(
                    f"No se pudo sincronizar con Odoo al usuario {nombre} tras {fila.intentos} intentos "
                    f"({type(exc).__name__}). Se reintentará cuando se vuelva a encolar o en la conciliación nocturna."
                ),
                severidad=SeveridadNotificacion.CRITICAL,
            )


class OdooSyncUsuarioHandler:
    """`JobHandler` that drains the Odoo user-sync queue."""

    name = HANDLER_SYNC
    channels: tuple[str, ...] = (sync.CANAL,)
    interval: timedelta | None = timedelta(minutes=1)
    run_at_local: time | None = None

    def __init__(self) -> None:
        self._compared = False

    def _compare_once(self) -> None:
        if self._compared:
            return
        try:
            with get_background_db() as db:
                deriva = calcular_deriva(db, provision.pricing_list_users(), in_odoo=groups.read())
                # Not the ones already waiting: enqueued again, each restart would set their failures back to zero.
                ids = set().union(*deriva.values()) - set(db.scalars(select(OdooSyncPendiente.usuario_id)))
                if ids:
                    sync.encolar(db, ids)
        except Exception as exc:  # noqa: BLE001 - never stops the queue; tried again in the next run
            logger.warning("%s: comparison at start failed: %s", HANDLER_SYNC, _descripcion_error(exc))
            return
        self._compared = True
        logger.info("%s: compared at start: enqueued=%s", HANDLER_SYNC, len(ids))

    def run(self, ctx: WorkerContext) -> JobResult:
        if not _configurado():
            return JobResult(success=True, detail={"skipped": "not configured"})
        self._compare_once()
        hechos = fallidos = 0
        vistos: set[int] = set()
        while datetime.now(timezone.utc) < ctx.deadline and not ctx.stop_requested():
            lote = _reclamar(datetime.now(timezone.utc), vistos)
            if not lote:
                break
            for usuario_id, encolado_el in lote:
                if datetime.now(timezone.utc) >= ctx.deadline or ctx.stop_requested():
                    break
                vistos.add(usuario_id)
                error = _procesar(usuario_id, encolado_el)
                if error is None:
                    hechos += 1
                    continue
                fallidos += 1
                logger.warning("%s: usuario_id=%s failed: %s", HANDLER_SYNC, usuario_id, _descripcion_error(error))
                _cobrar(usuario_id, encolado_el, error)
        if hechos or fallidos:
            logger.info("%s: synced=%s failed=%s", HANDLER_SYNC, hechos, fallidos)
        return JobResult(success=True, detail={"synced": hechos, "failed": fallidos})


def calcular_deriva(
    db: Any, gemelos: list[dict[str, Any]], ahora: Optional[datetime] = None, *, in_odoo: Optional[groups.InOdoo] = None
) -> dict[str, set[int]]:
    """Drift between Odoo's twins and Pricing, by reason (Pricing user ids). `in_odoo`: without it, not their groups."""
    ahora = ahora or datetime.now(timezone.utc)
    limite = ahora + timedelta(days=sync.DIAS_ROTACION)
    por_usuario = {int(g["pricing_user_id"]): g for g in gemelos if g.get("pricing_user_id") is not None}
    deben = {u.id for u in db.query(Usuario).filter(Usuario.activo.is_(True)).all() if sync.debe_tener_odoo(db, u)}
    filas = {f.usuario_id: f for f in db.query(OdooCredencial).filter(OdooCredencial.usuario_id.in_(deben)).all()}
    deriva: dict[str, set[int]] = {
        "sin_gemelo": set(),
        "gemelo_inactivo": set(),
        "clave": set(),
        "gemelo_sobrante": set(),
        "groups": set(),
    }
    if in_odoo is not None:
        # Only what Pricing gives: a group from elsewhere is for `scripts/odoo_groups_check` to tell.
        deriva["groups"] = {i for i, difference in groups.compare(db, in_odoo).items() if difference.ours}
    for usuario_id in deben:
        gemelo = por_usuario.get(usuario_id)
        if gemelo is None:
            deriva["sin_gemelo"].add(usuario_id)
        elif not gemelo.get("active"):
            deriva["gemelo_inactivo"].add(usuario_id)
        else:
            vence_odoo = sync.vencimiento(gemelo.get("key_expiration"))
            if not sync.clave_vigente(filas.get(usuario_id), ahora) or vence_odoo is None or vence_odoo <= limite:
                deriva["clave"].add(usuario_id)
    for usuario_id, gemelo in por_usuario.items():
        if gemelo.get("active") and usuario_id not in deben:
            deriva["gemelo_sobrante"].add(usuario_id)
    return deriva


class OdooReconcileHandler:
    """`JobHandler` for the nightly Pricing <-> Odoo users reconcile."""

    name = HANDLER_RECONCILE
    channels: tuple[str, ...] = ()
    interval: timedelta | None = None
    run_at_local: time | None = time(3, 20)

    def run(self, ctx: WorkerContext) -> JobResult:
        if not _configurado():
            return JobResult(success=True, detail={"skipped": "not configured"})
        try:
            gemelos = provision.pricing_list_users()
        except OdooError as exc:
            logger.warning("%s: list failed: %s", HANDLER_RECONCILE, _descripcion_error(exc))
            return JobResult(success=False, error=_descripcion_error(exc))
        try:
            in_odoo = groups.read()
        except OdooError as exc:  # the rest is still worth reconciling
            logger.error("%s: groups not read: %s", HANDLER_RECONCILE, _descripcion_error(exc))
            in_odoo = None
        with get_background_db() as db:
            deriva = calcular_deriva(db, gemelos, in_odoo=in_odoo)
            ids = set().union(*deriva.values())
            conteos = {motivo: len(v) for motivo, v in deriva.items()}
            if ids:
                sync.encolar(db, ids)
                crear_notificaciones_para_permisos(
                    db,
                    permisos_requeridos=[PERMISO_GESTIONAR],
                    tipo="odoo.reconcile_drift",
                    mensaje=(
                        "Conciliación Pricing-Odoo: "
                        f"{conteos['sin_gemelo']} sin cuenta en Odoo, {conteos['gemelo_inactivo']} con cuenta inactiva, "
                        f"{conteos['clave']} sin clave vigente, {conteos['gemelo_sobrante']} cuentas a deshabilitar, "
                        f"{conteos['groups']} con otros grupos que los de sus permisos. "
                        "Se encolaron para sincronizar."
                    ),
                    severidad=SeveridadNotificacion.WARNING,
                )
        logger.info("%s: twins=%s drift=%s %s", HANDLER_RECONCILE, len(gemelos), len(ids), conteos)
        return JobResult(success=True, detail={"twins": len(gemelos), "enqueued": len(ids), **conteos})


sync_usuario = OdooSyncUsuarioHandler()
reconcile = OdooReconcileHandler()
