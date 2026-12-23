"""Store Anura's call history in Pricing (anura-etapa1 S1, S2, S4).

Each run of the `anura.llamadas` handler:
1. re-reads the recent window, from `SOLAPE` before the end of the last one up to now (a call's CDR appears when it
   ends, dated when it was dialed), and
2. resolves who answered the answered incoming calls of that window (`atribuir_atendio`): `cuenta_id` of a call
   routed through a group (VENTAS, an IVR) is the router, so the account that answered is read from the call's extra
   info, at most `ATENDIO_POR_CORRIDA` calls per run, and
3. walks the backfill back one Buenos Aires day at a time, at most `BACKFILL_DIAS_POR_PASADA` days per run, until
   `BACKFILL_DIAS_VACIOS` empty days in a row mark the start of Anura's history; then it is never read again, and
4. compares each finished day's number of calls with Anura's own report, once per day (`controlar_dia`), and
5. at most once a day, stores Anura's accounts with their extension (`refrescar_cuentas`, the internos' labels).

Every call is upserted by Anura's `id`, so re-reading a window never duplicates. Only what the customer panel shows is
kept: no names, no price; a recording only as the `grabada` flag.
"""

from __future__ import annotations

import logging
import math
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Callable, Iterable, Optional, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.anura import AnuraControlDiario, AnuraCuenta, AnuraLlamada, AnuraSyncEstado
from app.models.rrhh_empleado import RRHHEmpleadoInterno
from app.services import telefonos
from app.services.anura.client import AnuraError, AnuraRateLimitError, AnuraTokenError
from app.services.anura.informes import total_llamadas

logger = logging.getLogger(__name__)

ART = ZoneInfo("America/Argentina/Buenos_Aires")
SOLAPE = timedelta(hours=3)
PRIMERA_VENTANA = timedelta(days=1)
BACKFILL_DIAS_POR_PASADA = 30
BACKFILL_DIAS_VACIOS = 90
ESTADOS_ATENDIDA = {"ANSWERED", "ANSWER"}
# The last action of a call only the voicemail took: Anura reports it ANSWER and bills it, but nobody spoke.
SOLO_BUZON = "VOICEMAIL"
# Run budget (gbs note 4 on #2457): no fetch starts with less than MIN_FETCH_SEG left, and each waits at most what
# is left minus MARGEN_SEG (the store and commit after it), never more than the client's CDRS_TIMEOUT_SEG.
CDRS_TIMEOUT_SEG = 60.0
MIN_FETCH_SEG = 10.0
MARGEN_SEG = 5.0
# Who answered (`cuenta_atendio_id`): at most this many extra-info reads per run, each waiting at most
# EXTRA_INFO_TIMEOUT_SEG, so a run stays short and Anura's rate limits are respected.
ATENDIO_POR_CORRIDA = 50
EXTRA_INFO_TIMEOUT_SEG = 10.0
CLAVE_ATENDIO = "CDRX_DIAL_ACCOUNT_NAME"
# Anura's accounts (the internos' labels) change rarely: read at most once a day, waiting at most this long.
CUENTAS_CADA = timedelta(days=1)
CUENTAS_TIMEOUT_SEG = 20.0
# A finished day is compared with Anura's report from this Buenos Aires hour on: its last calls are stored by then.
CONTROL_DESDE_HORA = 3
CONTROL_TIMEOUT_SEG = 20.0
# How many finished days back an unchecked one is still compared (an outage, a report that failed all day).
CONTROL_DIAS = 7
# A report that fails (a timeout, a 5xx, an unknown shape) is asked again after this long, doubled each time, and given
# up after so many tries (31 hours): an outage does not lose the day and an unknown answer is not asked forever.
CONTROL_REINTENTO = timedelta(hours=1)
CONTROL_INTENTOS = 6

SessionFactory = Callable[[], AbstractContextManager[Session]]


class Client(Protocol):
    def cdrs(self, desde: datetime, hasta: datetime, *, timeout: Optional[float] = None) -> list[dict[str, Any]]: ...

    def cuentas(self, *, timeout: Optional[float] = None) -> dict[str, int]: ...

    def extra_info(self, cdr_id: int, *, timeout: Optional[float] = None) -> dict[str, str]: ...

    def cuentas_info(self, *, timeout: Optional[float] = None) -> list[dict[str, Any]]: ...


def atendida(estado: Optional[str], segundos_facturados: Optional[int], ultima_accion: Optional[str]) -> bool:
    """Whether a call was answered: Anura's answered status, or any billed second, unless only the voicemail took it
    (owner: a missed call, to call back)."""
    if (ultima_accion or "").strip().upper() == SOLO_BUZON:
        return False
    return (estado or "").strip().upper() in ESTADOS_ATENDIDA or (segundos_facturados or 0) > 0


def _fecha(valor: Any) -> Optional[datetime]:
    if isinstance(valor, (int, float)):
        return datetime.fromtimestamp(valor / 1000 if valor > 1e11 else valor, tz=UTC)
    if not isinstance(valor, str):
        return None
    try:
        parsed = datetime.fromisoformat(valor.strip().replace(" ", "T", 1))
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=ART)).astimezone(UTC)


def _texto(valor: Any, largo: int) -> Optional[str]:
    limpio = str(valor).strip() if valor is not None else ""
    return limpio[:largo] or None


def _entero(valor: Any) -> int:
    try:
        return max(int(valor or 0), 0)
    except (TypeError, ValueError):
        return 0


def _cuenta_nombre(cuenta: dict[str, Any], account: Any, interno: Any) -> Optional[str]:
    """Who answered or called on our side: the account's name (an object's `name`, or the account itself when Anura
    sends it as plain text), else the internal extension. The probe only listed the field names, so both shapes are
    accepted. An outside-length number is never taken as the extension."""
    nombre = _texto(cuenta.get("name"), 120) if cuenta else _texto(account, 120)
    if nombre:
        return nombre
    extension = _texto(interno, 20) if isinstance(interno, (str, int)) else None
    return extension if extension and telefonos.externo(str(extension)) is None else None


def fila(cdr: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The stored columns of one CDR, or None when it has no positive integer id or no readable dial time (skipped:
    the recent window is re-read every run, so one malformed record must not fail them all)."""
    fecha = _fecha(cdr.get("dialTime"))
    anura_id = str(cdr.get("id", "")).strip()
    if not anura_id.isdigit() or int(anura_id) == 0 or fecha is None:
        return None
    direccion = (_texto(cdr.get("direction"), 16) or "").upper()
    externo = {"IN": cdr.get("calling"), "OUT": cdr.get("called")}.get(direccion)
    interno = {"IN": cdr.get("called"), "OUT": cdr.get("calling")}.get(direccion)
    account = cdr.get("account")
    cuenta = account if isinstance(account, dict) else {}
    return {
        "anura_id": int(anura_id),
        "fecha": fecha,
        "direccion": direccion,
        "numero_externo": telefonos.externo(externo) if isinstance(externo, str) else None,
        "estado": _texto(cdr.get("status"), 40),
        "ultima_accion": _texto(cdr.get("lastAction"), 40),
        "duracion_seg": _entero(cdr.get("duration")),
        "segundos_facturados": _entero(cdr.get("billSeconds")),
        "cuenta_id": int(cuenta["id"]) if str(cuenta.get("id", "")).isdigit() else None,
        "cuenta_nombre": _cuenta_nombre(cuenta, account, interno),
        "grabada": bool(cdr.get("wasRecorded")),
    }


def guardar(db: Session, cdrs: Iterable[dict[str, Any]]) -> int:
    """Upsert the calls by Anura's id (the latest read wins); returns how many were new. Does not commit."""
    filas = {f["anura_id"]: f for f in map(fila, cdrs) if f}
    if not filas:
        return 0
    stmt = insert(AnuraLlamada).values(list(filas.values()))
    columnas = [c for c in next(iter(filas.values())) if c != "anura_id"]
    stmt = stmt.on_conflict_do_update(
        index_elements=["anura_id"], set_={c: stmt.excluded[c] for c in columnas}
    ).returning(text("xmax = 0"))
    return sum(1 for (nueva,) in db.execute(stmt) if nueva)


def _local(momento: datetime) -> datetime:
    """A moment as Anura's naive Buenos Aires wall time, to the minute."""
    return momento.astimezone(ART).replace(tzinfo=None, second=0, microsecond=0)


def _estado(db: Session) -> AnuraSyncEstado:
    estado = db.get(AnuraSyncEstado, 1, with_for_update=True)
    if estado is None:
        estado = AnuraSyncEstado(id=1, backfill_vacios=0)
        db.add(estado)
        db.flush()
    return estado


def _leer_estado(session_factory: SessionFactory) -> tuple[Optional[datetime], Optional[date], Optional[datetime]]:
    """(reconciliado_hasta, backfill_hasta, backfill_completo_at), read without a lock and released at once."""
    with session_factory() as db:
        estado = db.get(AnuraSyncEstado, 1)
        if estado is None:
            return None, None, None
        return estado.reconciliado_hasta, estado.backfill_hasta, estado.backfill_completo_at


def _espera(tiempo_restante: Callable[[], float], tope: float = CDRS_TIMEOUT_SEG) -> Optional[float]:
    """How long the next fetch may wait on Anura, or None when too little of the run's budget is left to start it."""
    restante = tiempo_restante()
    if restante < MIN_FETCH_SEG:
        return None
    return min(tope, restante - MARGEN_SEG)


def sin_atender(
    session_factory: SessionFactory, desde: datetime, limite: Optional[int] = ATENDIO_POR_CORRIDA
) -> list[int]:
    """Anura ids of the answered incoming calls dialed since `desde` whose extra info was not read yet (a call read
    once, naming someone or not, is never read again), oldest first, at most `limite` (None: all of them). Only calls
    routed through a group or the IVR: a call whose account is one of a legajo's internos already counts for it (and
    its extra info names nobody else), so it is never read.
    Read and released at once (Anura is never awaited holding it)."""
    de_legajos = select(RRHHEmpleadoInterno.anura_cuenta_id)
    with session_factory() as db:
        filas = db.execute(
            select(
                AnuraLlamada.anura_id, AnuraLlamada.estado, AnuraLlamada.segundos_facturados, AnuraLlamada.ultima_accion
            )
            .where(
                AnuraLlamada.direccion == "IN",
                AnuraLlamada.atendio_leido_at.is_(None),
                AnuraLlamada.fecha >= desde,
                or_(AnuraLlamada.cuenta_id.is_(None), AnuraLlamada.cuenta_id.not_in(de_legajos)),
            )
            .order_by(AnuraLlamada.fecha, AnuraLlamada.anura_id)
        ).all()
    pendientes = [anura_id for anura_id, estado, segundos, accion in filas if atendida(estado, segundos, accion)]
    return pendientes if limite is None else pendientes[:limite]


def atribuir_atendio(
    session_factory: SessionFactory,
    client: Client,
    *,
    desde: datetime,
    should_stop: Callable[[], bool],
    tiempo_restante: Callable[[], float],
    lote: Optional[int] = None,
    pausa: Callable[[], None] = lambda: None,
    pendientes: Optional[list[int]] = None,
) -> int:
    """Resolve `cuenta_atendio_id` of the answered incoming calls dialed since `desde` (the window the run just
    read): the call's extra info names the account that answered (`CDRX_DIAL_ACCOUNT_NAME`), resolved to its id with
    the accounts list, read once and only when there is a name to resolve. An unknown name or no name leaves NULL.
    Every call read is stamped (`atendio_leido_at`) and never read again; a failed read skips that call (retried next
    run); a rate limit, a failed accounts list, a stop request or the end
    of the budget ends the step. Only a refused token propagates (the handler stops polling). Returns how many calls
    were attributed; never fails the calls already stored. `lote` caps the calls read (`ATENDIO_POR_CORRIDA` by default) and `pausa` runs before each
    read after the first (the one-off backfill reads slowly); `pendientes`, when given, are the calls to read instead.
    A 4xx other than 401/403/429 (Anura does not have that call's extra info) marks the call read, so it never
    blocks the others; any other failure leaves it for a later run."""
    if pendientes is None:
        pendientes = sin_atender(session_factory, desde, ATENDIO_POR_CORRIDA if lote is None else lote)
    cuentas: Optional[dict[str, int]] = None
    leidas: dict[int, Optional[int]] = {}  # read calls -> the answering account, or None when Anura names none we know
    for n, anura_id in enumerate(pendientes):
        if should_stop():
            break
        if n:
            pausa()
        espera = _espera(tiempo_restante, EXTRA_INFO_TIMEOUT_SEG)
        if espera is None:
            break
        try:
            nombre = (client.extra_info(anura_id, timeout=espera).get(CLAVE_ATENDIO) or "").strip()
        except AnuraTokenError:
            raise
        except AnuraError as exc:
            if isinstance(exc, AnuraRateLimitError) or exc.status == 429:
                break
            if exc.status is not None and 400 <= exc.status < 500 and exc.status not in (401, 403):
                leidas[anura_id] = None  # permanent: read, naming nobody
            continue
        if not nombre:
            leidas[anura_id] = None
            continue
        if cuentas is None:
            espera = _espera(tiempo_restante, EXTRA_INFO_TIMEOUT_SEG)
            if espera is None:
                break
            try:
                cuentas = client.cuentas(timeout=espera)
            except AnuraTokenError:
                raise
            except AnuraError:
                break
        leidas[anura_id] = cuentas.get(nombre)
    if not leidas:
        return 0
    tabla = AnuraLlamada.__table__
    marcar = (
        update(tabla)
        .where(tabla.c.anura_id == bindparam("b_anura_id"), tabla.c.atendio_leido_at.is_(None))
        .values(cuenta_atendio_id=bindparam("b_cuenta"), atendio_leido_at=func.now())
    )
    with session_factory() as db:  # one executemany for every call read
        db.execute(marcar, [{"b_anura_id": anura_id, "b_cuenta": cuenta} for anura_id, cuenta in leidas.items()])
        db.commit()
    return sum(cuenta is not None for cuenta in leidas.values())


def sincronizar(
    session_factory: SessionFactory,
    client: Client,
    *,
    now: datetime,
    should_stop: Callable[[], bool],
    tiempo_restante: Callable[[], float] = lambda: math.inf,
) -> dict[str, Any]:
    """One run: the recent window, who answered its incoming calls (`atribuir_atendio`), then backfill days until the
    pass limit, a stop request or the history's start, then Anura's accounts once a day (`refrescar_cuentas`).
    Each window commits with its progress, so a stopped run keeps what it read. Anura is always asked with no
    database connection taken: the state is read first, then the window fetched, then the state row locked to store
    it. A backfill day another run already stored ends this run's backfill. `tiempo_restante` (seconds left of the
    handler's budget) bounds every wait on Anura (`_espera`), so a run never outlives it."""
    espera = _espera(tiempo_restante)
    if espera is None:
        return {"nuevas": 0, "atendio_atribuidas": 0, "cuentas_anura": 0, **_avance(session_factory)}
    reconciliado_hasta, _, _ = _leer_estado(session_factory)
    desde = (reconciliado_hasta or now - PRIMERA_VENTANA) - SOLAPE
    recientes = client.cdrs(_local(desde), _local(now), timeout=espera)
    with session_factory() as db:
        estado = _estado(db)
        nuevas = guardar(db, recientes)
        estado.reconciliado_hasta = now
        estado.actualizado_at = now
        db.commit()

    atendio = atribuir_atendio(
        session_factory, client, desde=desde, should_stop=should_stop, tiempo_restante=tiempo_restante
    )

    for _ in range(BACKFILL_DIAS_POR_PASADA):
        if should_stop():
            break
        _, backfill_hasta, completo = _leer_estado(session_factory)
        if completo:
            break
        espera = _espera(tiempo_restante)
        if espera is None:
            break
        dia: date = (backfill_hasta or now.astimezone(ART).date()) - timedelta(days=1)
        cdrs = client.cdrs(
            datetime.combine(dia, time.min), datetime.combine(dia + timedelta(days=1), time.min), timeout=espera
        )
        with session_factory() as db:
            estado = _estado(db)
            if estado.backfill_completo_at is not None or estado.backfill_hasta != backfill_hasta:
                db.rollback()
                break
            nuevas += guardar(db, cdrs)
            estado.backfill_hasta = dia
            estado.backfill_vacios = 0 if cdrs else estado.backfill_vacios + 1
            if estado.backfill_vacios >= BACKFILL_DIAS_VACIOS:
                estado.backfill_completo_at = now
            estado.actualizado_at = now
            db.commit()

    control = controlar_dia(session_factory, client, now=now, should_stop=should_stop, tiempo_restante=tiempo_restante)
    cuentas = refrescar_cuentas(
        session_factory, client, now=now, should_stop=should_stop, tiempo_restante=tiempo_restante
    )
    return {
        "nuevas": nuevas,
        "atendio_atribuidas": atendio,
        "cuentas_anura": cuentas,
        **({"control": control} if control else {}),
        **_avance(session_factory),
    }


def _nuestras(db: Session, dia: date) -> int:
    """How many calls we store of one Buenos Aires day."""
    desde = datetime.combine(dia, time.min, tzinfo=ART)
    return db.scalar(
        select(func.count())
        .select_from(AnuraLlamada)
        .where(AnuraLlamada.fecha >= desde, AnuraLlamada.fecha < desde + timedelta(days=1))
    )


def controlar_dia(
    session_factory: SessionFactory,
    client: Client,
    *,
    now: datetime,
    should_stop: Callable[[], bool],
    tiempo_restante: Callable[[], float],
) -> Optional[dict[str, Any]]:
    """Compare the calls of the newest finished day not checked yet, at most `CONTROL_DIAS` back, with Anura's own
    report: one day per run, each day once (`anura_control_diario`), with this run's token.
    When they differ the day is read again first, so a call that reached Anura late is stored and only a real difference
    stays. After a failure nothing is asked for an hour, and that day waits longer each time while the others get their
    turn; after `CONTROL_INTENTOS` failures, or at once when Anura refuses the report (a 4xx other than 429), the day is
    settled with what is known, never asked again. Only a refused token propagates. Returns what was compared, or None."""
    local = now.astimezone(ART)
    if should_stop() or local.hour < CONTROL_DESDE_HORA:
        return None
    ultimos = [local.date() - timedelta(days=n) for n in range(1, CONTROL_DIAS + 1)]
    with session_factory() as db:
        previos = {c.dia: c for c in db.scalars(select(AnuraControlDiario).where(AnuraControlDiario.dia.in_(ultimos)))}
        fallados = {d: c for d, c in previos.items() if not c.listo}
        if any(now - c.controlado_at < CONTROL_REINTENTO for c in fallados.values()):
            return None
        en_espera = {
            d for d, c in fallados.items() if now - c.controlado_at < CONTROL_REINTENTO * 2 ** (c.intentos - 1)
        }
        dia = next((d for d in ultimos if d not in en_espera and (d not in previos or d in fallados)), None)
        if dia is None:
            return None
        intentos = previos[dia].intentos if dia in previos else 0
        nuestras = _nuestras(db, dia)
    total: Optional[int] = None
    internas: Optional[int] = None
    cdrs: list[dict[str, Any]] = []
    listo = True
    try:
        for direccion in ("all", "internal"):
            espera = _espera(tiempo_restante, CONTROL_TIMEOUT_SEG)
            if espera is None:
                return None
            valor = total_llamadas(client, dia, direccion, timeout=espera)
            if direccion == "all":
                total = valor
            else:
                internas = valor
        if total != nuestras:
            espera = _espera(tiempo_restante)
            if espera is None:
                return None
            cdrs = client.cdrs(
                datetime.combine(dia, time.min), datetime.combine(dia + timedelta(days=1), time.min), timeout=espera
            )
    except AnuraTokenError:
        raise
    except AnuraError as exc:
        logger.warning("anura daily check: %s", exc)
        intentos += 1
        rechazado = exc.status is not None and exc.status != 429 and 400 <= exc.status < 500
        listo = rechazado or intentos >= CONTROL_INTENTOS
        if listo:
            logger.warning("anura daily check: %s given up after %s tries", dia.isoformat(), intentos)
        # Only the re-read is allowed to fail with the report in hand: the difference it showed is kept.
        if internas is None:
            total = None
    with session_factory() as db:
        if cdrs:
            guardar(db, cdrs)
            nuestras = _nuestras(db, dia)
        valores = {
            "anura": total,
            "internas": internas,
            "nuestras": nuestras,
            "intentos": intentos,
            "listo": listo,
            "controlado_at": now,
        }
        db.execute(
            insert(AnuraControlDiario)
            .values(dia=dia, **valores)
            .on_conflict_do_update(index_elements=[AnuraControlDiario.dia], set_=valores)
        )
        db.commit()
    if not listo:
        return None
    return {"dia": dia.isoformat(), "anura": total, "internas": internas, "nuestras": nuestras}


def refrescar_cuentas(
    session_factory: SessionFactory,
    client: Client,
    *,
    now: datetime,
    should_stop: Callable[[], bool],
    tiempo_restante: Callable[[], float],
) -> int:
    """Store Anura's accounts with their extension and type (`anura_cuentas`, upserted by id), at most once every
    `CUENTAS_CADA`: the labels of the internos, "<name> (ext. <extension>)". Last in the run, so it never delays the
    calls. A failed read (a 429 included) only ends this step, logged by status, and is retried on the next run; an
    answer, even an empty one, is not asked again for a day (`anura_sync_estado.cuentas_leidas_at`). A refused token
    propagates like the other steps. Returns how many accounts were stored."""
    if should_stop():
        return 0
    with session_factory() as db:
        estado = db.get(AnuraSyncEstado, 1)
        ultima = estado.cuentas_leidas_at if estado else None
    if ultima is not None and (ultima if ultima.tzinfo else ultima.replace(tzinfo=UTC)) > now - CUENTAS_CADA:
        return 0
    espera = _espera(tiempo_restante, CUENTAS_TIMEOUT_SEG)
    if espera is None:
        return 0
    try:
        leidas = client.cuentas_info(timeout=espera)
    except AnuraTokenError:
        raise
    except AnuraError as exc:
        logger.warning("anura accounts: %s", exc)
        return 0
    filas = {c["id"]: {**c, "actualizado_at": now} for c in leidas}
    with session_factory() as db:
        if filas:
            stmt = insert(AnuraCuenta).values(list(filas.values()))
            stmt = stmt.on_conflict_do_update(
                index_elements=["id"],
                set_={c: stmt.excluded[c] for c in ("nombre", "extension", "tipo", "actualizado_at")},
            )
            db.execute(stmt)
        _estado(db).cuentas_leidas_at = now
        db.commit()
    return len(filas)


def _avance(session_factory: SessionFactory) -> dict[str, Any]:
    """Where the backfill is, for the run's detail."""
    _, backfill_hasta, completo = _leer_estado(session_factory)
    return {
        "backfill_hasta": backfill_hasta.isoformat() if backfill_hasta else None,
        "backfill_completo": completo is not None,
    }
