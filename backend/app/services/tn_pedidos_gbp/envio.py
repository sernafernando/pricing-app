"""One run of "Pricing creates each TN order in GBP" (tn-pedidos-gbp S1-S5), the job `tienda_nube.orders_gbp`.

Nothing happens unless the switch (`config`) is ON: no lookup, no customer, no order, no follow-up. The switch is read
again before every GBP write, so turning it off stops the next one.

What is sent: the GBP order the shadow built (`tn_order_gbp.payload`, state `built`, rebuilt since the TN order last
changed), for TN orders created from the switch's "send from" date, at least `MIN_AGE` old, in the allowlist when there
is one. A `review` or `skipped` (cancelled) order is never sent.

Never the same TN order twice:
1. An order the shadow already matched with GBP's own order (`gbp_soh_id`) is adopted (`gbp_exists`), never sent.
2. One live lookup in GBP per run (`lookup.pedidos_en_gbp`, any user, by the TN marker): a found order is adopted. If
   the lookup fails, nothing is sent in that run.
3. The claim: the send row (`tn_order_gbp_envio`, primary key = TN order) is committed as `sending` before the first GBP
   call. Another run never sends an order that has a row, unless that row is `failed` and due.
4. V5 without a clear answer -> `uncertain`: only a later lookup settles it (found -> `created`); it is never resent.
   A `sending` row older than `STALE_SENDING` (its run died) is treated the same way.
5. A refusal (GBP created nothing) -> `failed`, retried after `RETRY_AFTER`, at most `MAX_ATTEMPTS` times.

After creation: the annotation (`Orden: <number>  (<id>)`, as GBP's TN module writes it) and the state: 20 for a paid
order, 10 (Área Comercial) otherwise; when TN later shows it paid, 10 -> 20. Review #2829 S1/S2:
- the state is only set on an order Pricing's own V5 created (`created_by_v5`). An order a lookup found (maybe GBP's TN
  module's) only gets its annotation when it lacks one;
- it is only moved forward from GBP's current state as the live lookup reads it: never back, never when a person
  already moved it past the target, never when the order is not found (deleted by hand). Right after V5, in the same
  run, nobody else has touched it;
- a failed follow-up is retried with growing waits, `MAX_FOLLOW_UPS` times, then left for a person
  (`follow_up_expired`); never by creating the order again.

A DNI or CUIT buyer with no customer gets one first (`cliente_tn`, P2); the order is sent on a later run, once the
shadow has rebuilt it with the customer. A customer GBP refuses (`gbp_rechazo`) is asked `MAX_ATTEMPTS` times, then
waits for a person (`customer_gbp_rechazo`). Logs and the stored errors carry ids and exception classes only.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
from app.models.gbp_ws_vendedor import CANAL_TIENDANUBE
from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import TnOrderGbp, TnOrderGbpEnvio
from app.services.gbp.credencial import CredencialGbp
from app.services.gbp.pedidos import ClientePedidosGbp, LineaPedido, PedidoGbp, PedidoIncierto, PedidoRechazado
from app.services.gbp.ws_vendedores import CanalSinCredencial, credencial_de_canal
from app.services.tn_pedidos_gbp import config, lookup
from app.services.tn_pedidos_gbp.cliente_tn import ClienteTnError, crear_cliente_para_pedido
from app.services.tn_pedidos_gbp.lookup import EnGbp
from app.services.tn_pedidos_sombra.builder import is_cancelled
from app.services.tn_pedidos_sombra.constants import SSOS_AREA_COMERCIAL, SSOS_PAID

logger = logging.getLogger(__name__)

# A TN order younger than this is left for the next run: GBP's own module (while it is still on) creates its order
# within seconds, and the lookup then finds it.
MIN_AGE = timedelta(minutes=2)
# A `sending` claim older than this belongs to a run that died: GBP may have the order.
STALE_SENDING = timedelta(minutes=10)
# An `uncertain` order is looked up in GBP for this long after it was sent; then it is left for a person (the panel shows
# it), so an order the lookup never finds does not make every run read GBP from an ever older date.
UNCERTAIN_LOOKUP = timedelta(days=2)
RETRY_AFTER = timedelta(minutes=15)
# Customer-create outcomes that asking again does not change: the order waits for a person to load or link its
# customer (then the shadow rebuilds it with one and it is sent).
PARA_UNA_PERSONA = frozenset(
    {"sin_persona_arca", "sin_dato_arca", "customer_ambiguous", "customer_invalid", "customer_gbp_rechazo"}
)
# A customer create GBP itself refused: a real GBP call, so it counts against `MAX_ATTEMPTS` and then waits for a person.
CLIENTE_RECHAZADO = "gbp_rechazo"
MAX_ATTEMPTS = 3
# A follow-up (annotation, state) that fails waits RETRY_AFTER, then twice as long each time; after this many it is left
# for a person.
MAX_FOLLOW_UPS = 5
BATCH_SIZE = 20
# Shadow rows read per run before the switch's filters (the backlog since 01/10 is a few hundred).
SCAN_LIMIT = 2000

NuevoCliente = Callable[[CredencialGbp], Any]
Buscar = Callable[[datetime, datetime], Awaitable[dict[int, EnGbp]]]
CrearCliente = Callable[[Session, TnOrder, int, datetime], Awaitable[int]]


@dataclass
class EnvioSummary:
    enabled: bool = True
    skipped: str | None = None
    created: int = 0
    uncertain: int = 0
    failed: int = 0
    gbp_exists: int = 0
    customers: int = 0
    follow_ups: int = 0

    def detail(self) -> dict[str, Any]:
        return asdict(self)


def _utc(valor: datetime | None) -> datetime | None:
    if valor is None:
        return None
    return valor if valor.tzinfo else valor.replace(tzinfo=UTC)


def _creado(order: TnOrder) -> datetime | None:
    return _utc(order.tn_created_at or order.tn_updated_at)


def _encendido(db: Session) -> bool:
    return config.leer(db).enabled


def _fila(db: Session, tn_order_id: int, now: datetime) -> TnOrderGbpEnvio:
    fila = db.get(TnOrderGbpEnvio, tn_order_id)
    if fila is None:
        fila = TnOrderGbpEnvio(tn_order_id=tn_order_id, state="failed", attempts=0, claimed_at=now)
        db.add(fila)
    return fila


def _adoptar(db: Session, tn_order_id: int, soh_id: int, now: datetime) -> None:
    fila = _fila(db, tn_order_id, now)
    fila.state, fila.soh_id, fila.error, fila.next_attempt_at = "gbp_exists", soh_id, None, None
    db.commit()


def _fallo(db: Session, tn_order_id: int, error: str, now: datetime, *, cuenta: bool = True) -> None:
    """`failed`, due again after `RETRY_AFTER`. `cuenta=False` (the customer create, whose failures are mostly temporary:
    the alta switched off, a create GBP has not confirmed yet) keeps the order's own `MAX_ATTEMPTS` untouched."""
    fila = _fila(db, tn_order_id, now)
    fila.state = "failed"
    fila.attempts = (fila.attempts or 0) + (1 if cuenta else 0)
    fila.error = error[:200]
    fila.next_attempt_at = None if error in PARA_UNA_PERSONA else now + RETRY_AFTER
    if error in PARA_UNA_PERSONA:
        fila.claimed_at = now  # it goes again only once the shadow rebuilds it after this (`_candidatos`)
    db.commit()


def _reclamar(db: Session, tn_order_id: int, now: datetime) -> bool:
    """Commit the `sending` claim. False when another run holds the order (its row appeared, or it is not `failed`)."""
    fila = db.get(TnOrderGbpEnvio, tn_order_id)
    try:
        if fila is None:
            db.add(TnOrderGbpEnvio(tn_order_id=tn_order_id, state="sending", attempts=1, claimed_at=now))
            db.commit()
            return True
        actualizadas = (
            db.query(TnOrderGbpEnvio)
            .filter(TnOrderGbpEnvio.tn_order_id == tn_order_id, TnOrderGbpEnvio.state == "failed")
            .update(
                {
                    TnOrderGbpEnvio.state: "sending",
                    TnOrderGbpEnvio.attempts: TnOrderGbpEnvio.attempts + 1,
                    TnOrderGbpEnvio.claimed_at: now,
                    TnOrderGbpEnvio.error: None,
                },
                synchronize_session=False,
            )
        )
        db.commit()
        return actualizadas == 1
    except IntegrityError:
        db.rollback()
        return False


def _pedido(payload: dict[str, Any]) -> PedidoGbp:
    """The GBP order of a `built` shadow payload. Raises ValueError when anything needed is missing."""
    lineas = []
    for linea in payload.get("lines") or []:
        if linea.get("item_id") is None or linea.get("price") is None:
            raise ValueError("line without item or price")
        lineas.append(
            LineaPedido(
                item_id=int(linea["item_id"]),
                qty=int(linea["qty"]),
                price=Decimal(str(linea["price"])),
                stor_id=int(linea.get("stor_id") or 1),
                prli_id=int(linea.get("prli_id") or 10),
                curr_id=int(linea.get("curr_id") or 1),
            )
        )
    if not lineas:
        raise ValueError("no lines")
    for campo in ("bra_id", "cust_id", "st_id", "sm_id", "internal_annotation"):
        if payload.get(campo) is None:
            raise ValueError(f"{campo} missing")
    return PedidoGbp(
        bra_id=int(payload["bra_id"]),
        cust_id=int(payload["cust_id"]),
        st_id=int(payload["st_id"]),
        sm_id=int(payload["sm_id"]),
        lineas=tuple(lineas),
        observacion=str(payload["internal_annotation"]),
    )


def _fallo_cliente(db: Session, tn_order_id: int, codigo: str, now: datetime) -> None:
    """A customer create that failed. Only GBP's own refusal counts; at `MAX_ATTEMPTS` the order waits for a person
    (`customer_gbp_rechazo`) with its attempts back at 0 for the order itself."""
    if codigo != CLIENTE_RECHAZADO:
        _fallo(db, tn_order_id, codigo, now, cuenta=False)
        return
    fila = db.get(TnOrderGbpEnvio, tn_order_id)
    if fila is not None and (fila.attempts or 0) + 1 >= MAX_ATTEMPTS:
        fila.attempts = 0
        db.flush()
        _fallo(db, tn_order_id, "customer_gbp_rechazo", now, cuenta=False)
        logger.warning("tn_pedidos_gbp: GBP keeps refusing the customer of TN order %s: left for a person", tn_order_id)
        return
    _fallo(db, tn_order_id, codigo, now)


def _candidatos(db: Session, cfg: config.Config, now: datetime) -> list[tuple[TnOrderGbp, TnOrder]]:
    """The orders this run may send, oldest first. Every filter that can be is in SQL, so orders that never go (before
    `send_from`, outside the allowlist, cancelled, waiting for a person) never fill the `SCAN_LIMIT` window."""
    if not cfg.enabled or cfg.send_from is None:
        return []
    creado = func.coalesce(TnOrder.tn_created_at, TnOrder.tn_updated_at)
    consulta = (
        db.query(TnOrderGbp, TnOrder, TnOrderGbpEnvio)
        .join(TnOrder, TnOrder.tn_order_id == TnOrderGbp.tn_order_id)
        .outerjoin(TnOrderGbpEnvio, TnOrderGbpEnvio.tn_order_id == TnOrderGbp.tn_order_id)
        .filter(TnOrderGbp.state == "built", TnOrder.tn_updated_at <= TnOrderGbp.tn_updated_at_seen)
        .filter(creado >= cfg.send_from, creado <= now - MIN_AGE)
        .filter(
            or_(TnOrder.status.is_(None), TnOrder.status.notin_(("cancelled", "voided"))),
            or_(TnOrder.payment_status.is_(None), TnOrder.payment_status != "voided"),
        )
        .filter(
            or_(
                TnOrderGbpEnvio.tn_order_id.is_(None),
                and_(
                    TnOrderGbpEnvio.state == "failed",
                    TnOrderGbpEnvio.attempts < MAX_ATTEMPTS,
                    or_(TnOrderGbpEnvio.next_attempt_at.is_(None), TnOrderGbpEnvio.next_attempt_at <= now),
                    or_(
                        TnOrderGbpEnvio.error.is_(None),
                        TnOrderGbpEnvio.error.notin_(PARA_UNA_PERSONA),
                        TnOrderGbp.built_at > TnOrderGbpEnvio.claimed_at,
                    ),
                ),
            )
        )
    )
    if cfg.only_orders:
        consulta = consulta.filter(TnOrderGbp.tn_order_id.in_(cfg.only_orders))
    filas = consulta.order_by(creado, TnOrder.tn_order_id).limit(SCAN_LIMIT).all()
    elegidos = []
    for sombra, order, envio in filas:
        if envio is not None and envio.error in PARA_UNA_PERSONA and (sombra.payload or {}).get("cust_id") is None:
            continue
        if envio is not None and envio.next_attempt_at is not None and _utc(envio.next_attempt_at) > now:
            continue
        creado = _creado(order)
        if creado is None or creado > now - MIN_AGE or is_cancelled(order):
            continue
        if config.permite(cfg, order.tn_order_id, creado):
            elegidos.append((sombra, order))
    return elegidos[:BATCH_SIZE]


def _abiertos(db: Session, now: datetime) -> list[TnOrderGbpEnvio]:
    """`uncertain` rows sent within `UNCERTAIN_LOOKUP`, and `sending` rows whose run died: only a lookup settles them.
    An older `uncertain` row is marked `uncertain_expired` once and left for a person."""
    abiertos = []
    for fila in db.query(TnOrderGbpEnvio).filter(TnOrderGbpEnvio.state.in_(("uncertain", "sending"))).all():
        enviado = _utc(fila.claimed_at)
        if fila.state == "sending" and enviado >= now - STALE_SENDING:
            continue  # another run is sending it
        if fila.state == "uncertain" and enviado < now - UNCERTAIN_LOOKUP:
            if fila.error != "uncertain_expired":
                fila.error = "uncertain_expired"
                logger.warning("tn_pedidos_gbp: TN order %s still uncertain: left for a person", fila.tn_order_id)
            continue
        abiertos.append(fila)
    db.commit()
    return abiertos


def _resolver(db: Session, fila: TnOrderGbpEnvio, en_gbp: dict[int, EnGbp], now: datetime, resumen: EnvioSummary):
    encontrado = en_gbp.get(fila.tn_order_id)
    if encontrado is None:
        if fila.state != "uncertain":
            fila.state, fila.error = "uncertain", "stale_claim"
            resumen.uncertain += 1
        db.commit()
        return
    # It may be GBP's own module's order: never Pricing's to move (module docstring).
    fila.state, fila.soh_id, fila.sent_at, fila.error = "created", encontrado.soh_id, now, None
    fila.created_by_v5, fila.ssos_id, fila.annotation_done = False, encontrado.ssos_id, encontrado.anotado
    db.commit()
    resumen.created += 1
    logger.info("tn_pedidos_gbp: TN order %s confirmed in GBP as soh_id %s", fila.tn_order_id, encontrado.soh_id)


async def _enviar(
    db: Session,
    cliente: Any,
    sombra: TnOrderGbp,
    order: TnOrder,
    canal_sm_id: int,
    en_gbp: dict[int, EnGbp],
    crear_cliente: CrearCliente,
    now: datetime,
    resumen: EnvioSummary,
    recien: set[int],
) -> None:
    tn_order_id = order.tn_order_id
    if sombra.gbp_soh_id is not None or tn_order_id in en_gbp:
        _adoptar(db, tn_order_id, sombra.gbp_soh_id or en_gbp[tn_order_id].soh_id, now)
        resumen.gbp_exists += 1
        return
    payload = sombra.payload or {}
    if payload.get("cust_id") is None:
        nuevo = payload.get("would_create_customer") or {}
        if nuevo.get("document_type") not in ("dni", "cuit"):
            return
        try:
            await crear_cliente(db, order, canal_sm_id, now)
            resumen.customers += 1
        except ClienteTnError as error:
            db.rollback()
            _fallo_cliente(db, tn_order_id, error.codigo, now)
            resumen.failed += 1
            return
        except Exception as error:  # noqa: BLE001 - one buyer never stops the other orders
            db.rollback()
            logger.error(
                "tn_pedidos_gbp: customer of TN order %s failed unexpectedly (%s)", tn_order_id, type(error).__name__
            )
            _fallo_cliente(db, tn_order_id, "customer_error", now)
            resumen.failed += 1
            return
        fila = db.get(TnOrderGbpEnvio, tn_order_id)
        if fila is not None:  # the customer's failures never use up the order's own attempts
            fila.attempts, fila.error, fila.next_attempt_at = 0, None, None
            db.commit()
        return
    try:
        pedido = _pedido(payload)
    except (ValueError, TypeError, ArithmeticError):
        _fallo(db, tn_order_id, "payload_incomplete", now)
        resumen.failed += 1
        return
    if not _reclamar(db, tn_order_id, now):
        return
    try:
        soh_id = await cliente.crear(pedido)
    except PedidoRechazado as error:
        fila = db.get(TnOrderGbpEnvio, tn_order_id)
        fila.state = "failed"
        fila.error = f"PedidoRechazado {error.codigo}" if error.codigo is not None else "PedidoRechazado"
        fila.next_attempt_at = now + RETRY_AFTER
        db.commit()
        resumen.failed += 1
        return
    except PedidoIncierto:
        fila = db.get(TnOrderGbpEnvio, tn_order_id)
        fila.state, fila.error = "uncertain", "PedidoIncierto"
        db.commit()
        resumen.uncertain += 1
        logger.warning("tn_pedidos_gbp: TN order %s uncertain in GBP: left for the lookup", tn_order_id)
        return
    fila = db.get(TnOrderGbpEnvio, tn_order_id)
    fila.state, fila.soh_id, fila.sent_at, fila.error, fila.next_attempt_at = "created", soh_id, now, None, None
    fila.created_by_v5 = True
    db.commit()
    recien.add(tn_order_id)
    resumen.created += 1
    logger.info("tn_pedidos_gbp: TN order %s created in GBP as soh_id %s", tn_order_id, soh_id)


def _objetivo(fila: TnOrderGbpEnvio, sombra: TnOrderGbp) -> int | None:
    """The state Pricing still has to set on its own order, or None."""
    objetivo = sombra.target_ssos_id
    if not fila.created_by_v5 or objetivo not in (SSOS_AREA_COMERCIAL, SSOS_PAID):
        return None
    if fila.ssos_id is None or (fila.ssos_id == SSOS_AREA_COMERCIAL and objetivo == SSOS_PAID):
        return objetivo
    return None


def _pendientes(db: Session, now: datetime) -> list[tuple[TnOrderGbpEnvio, TnOrderGbp]]:
    """The created orders with a follow-up due (`_objetivo` and the annotation, in SQL)."""
    mover = and_(
        TnOrderGbpEnvio.created_by_v5.is_(True),
        TnOrderGbp.target_ssos_id.in_((SSOS_AREA_COMERCIAL, SSOS_PAID)),
        or_(
            TnOrderGbpEnvio.ssos_id.is_(None),
            and_(TnOrderGbpEnvio.ssos_id == SSOS_AREA_COMERCIAL, TnOrderGbp.target_ssos_id == SSOS_PAID),
        ),
    )
    return (
        db.query(TnOrderGbpEnvio, TnOrderGbp)
        .join(TnOrderGbp, TnOrderGbp.tn_order_id == TnOrderGbpEnvio.tn_order_id)
        .filter(TnOrderGbpEnvio.state == "created", TnOrderGbpEnvio.soh_id.isnot(None))
        .filter(TnOrderGbpEnvio.follow_up_attempts < MAX_FOLLOW_UPS)
        .filter(or_(TnOrderGbpEnvio.follow_up_next_at.is_(None), TnOrderGbpEnvio.follow_up_next_at <= now))
        .filter(or_(TnOrderGbpEnvio.annotation_done.is_(False), mover))
        .order_by(TnOrderGbpEnvio.tn_order_id)
        .all()
    )


def _seguimiento_fallido(fila: TnOrderGbpEnvio, error: str, now: datetime) -> None:
    fila.follow_up_attempts = (fila.follow_up_attempts or 0) + 1
    if fila.follow_up_attempts >= MAX_FOLLOW_UPS:
        fila.error, fila.follow_up_next_at = "follow_up_expired", None
        logger.warning("tn_pedidos_gbp: follow-up of TN order %s keeps failing: left for a person", fila.tn_order_id)
        return
    fila.error = error
    fila.follow_up_next_at = now + RETRY_AFTER * 2 ** (fila.follow_up_attempts - 1)


async def _seguimientos(
    db: Session,
    cliente: Any,
    en_gbp: dict[int, EnGbp] | None,
    recien: set[int],
    now: datetime,
    resumen: EnvioSummary,
    keep_going: Callable[[], bool],
) -> None:
    """Annotation and state of the created orders that still need them (module docstring); the time left is
    read before each order and the switch before each write. `en_gbp` is this run's live lookup (None when it failed or
    did not run: no state is moved then, except on the orders this run created, `recien`)."""
    for fila, sombra in _pendientes(db, now):
        if not keep_going():
            return
        anotacion = (sombra.payload or {}).get("internal_annotation")
        objetivo = _objetivo(fila, sombra)
        anotar = not fila.annotation_done and bool(anotacion)
        mover = False
        fallo = None
        if objetivo is not None:
            if fila.tn_order_id in recien:
                mover = True
            elif en_gbp is not None:
                actual = en_gbp.get(fila.tn_order_id)
                if actual is None or actual.ssos_id is None:
                    fallo = "order_not_found"  # deleted by hand, or GBP did not say its state
                elif actual.ssos_id >= objetivo:
                    fila.ssos_id = actual.ssos_id  # a person moved it: left where it is
                else:
                    mover = True
        if not anotar and not mover and fallo is None:
            db.commit()
            continue
        if not _encendido(db):
            return
        if anotar:
            try:
                await cliente.anotar(fila.soh_id, anotacion)
                fila.annotation_done = True
            except PedidoRechazado:
                fallo = "annotation_failed"
            db.commit()
            mover = mover and _encendido(db)  # turned off meanwhile: the state is left for a later run
        if mover:
            try:
                await cliente.mover_estado(fila.soh_id, objetivo)
                fila.ssos_id = objetivo
            except PedidoRechazado:
                fallo = "state_failed"
        if fallo is not None:
            _seguimiento_fallido(fila, fallo, now)
        else:
            fila.error, fila.follow_up_attempts, fila.follow_up_next_at = None, 0, None
        db.commit()
        resumen.follow_ups += 1


async def run_envio(
    db: Session,
    *,
    now: datetime,
    nuevo_cliente: NuevoCliente = ClientePedidosGbp,
    buscar: Buscar = lookup.pedidos_en_gbp,
    crear_cliente: CrearCliente = crear_cliente_para_pedido,
    keep_going: Callable[[], bool] = lambda: True,
) -> EnvioSummary:
    """One bounded run (module docstring). Commits as it goes: every claim and outcome is saved before the next call."""
    resumen = EnvioSummary()
    cfg = config.leer(db)
    if not cfg.enabled:
        resumen.enabled = False
        return resumen
    try:
        credencial, canal_sm_id = credencial_de_canal(db, CANAL_TIENDANUBE)
    except (CanalSinCredencial, SecretosNoConfigurados, SecretoIlegible):
        resumen.skipped = "canal_sin_usuario"
        return resumen
    cliente = nuevo_cliente(credencial)

    abiertos = _abiertos(db, now)
    candidatos = _candidatos(db, cfg, now)
    # Own orders whose state is still to move: GBP's current state is read before moving them.
    a_mover = [fila for fila, sombra in _pendientes(db, now) if _objetivo(fila, sombra) is not None]
    en_gbp = None
    recien: set[int] = set()
    if abiertos or candidatos or a_mover:
        # GBP dates an order the day it is created: a candidate's by GBP's own module (the TN date), an open one's
        # or an own one's when Pricing sent it.
        fechas = (
            [_creado(order) for _, order in candidatos]
            + [_utc(fila.claimed_at) for fila in abiertos]
            + [_utc(fila.sent_at or fila.claimed_at) for fila in a_mover]
        )
        db.commit()  # no transaction stays open while GBP is read
        try:
            en_gbp = await buscar(min(fechas), now)
        except Exception as error:  # noqa: BLE001 - any failure: nothing is sent or moved without the lookup
            logger.warning("tn_pedidos_gbp: GBP lookup failed (%s): nothing sent", type(error).__name__)
            resumen.skipped = "lookup_failed"
            en_gbp = None
        if en_gbp is not None:
            for fila in abiertos:
                _resolver(db, fila, en_gbp, now, resumen)
            for sombra, order in candidatos:
                if not keep_going():
                    break
                if not config.permite(config.leer(db), order.tn_order_id, _creado(order)):
                    continue
                await _enviar(db, cliente, sombra, order, canal_sm_id, en_gbp, crear_cliente, now, resumen, recien)
    await _seguimientos(db, cliente, en_gbp, recien, now, resumen, keep_going)
    return resumen
