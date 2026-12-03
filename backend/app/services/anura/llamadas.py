"""Store Anura's call history in Pricing (anura-etapa1 S1, S2, S4).

Each run of the `anura.llamadas` handler:
1. re-reads the recent window, from `SOLAPE` before the end of the last one up to now (a call's CDR appears when it
   ends, dated when it was dialed), and
2. walks the backfill back one Buenos Aires day at a time, at most `BACKFILL_DIAS_POR_PASADA` days per run, until
   `BACKFILL_DIAS_VACIOS` empty days in a row mark the start of Anura's history; then it is never read again.

Every call is upserted by Anura's `id`, so re-reading a window never duplicates. Only what the customer panel shows is
kept: no names, no price; a recording only as the `grabada` flag.
"""

from __future__ import annotations

import math
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Callable, Iterable, Optional, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.anura import AnuraLlamada, AnuraSyncEstado
from app.services import telefonos

ART = ZoneInfo("America/Argentina/Buenos_Aires")
SOLAPE = timedelta(hours=3)
PRIMERA_VENTANA = timedelta(days=1)
BACKFILL_DIAS_POR_PASADA = 30
BACKFILL_DIAS_VACIOS = 90
ESTADOS_ATENDIDA = {"ANSWERED", "ANSWER"}
# Run budget (gbs note 4 on #2457): no fetch starts with less than MIN_FETCH_SEG left, and each waits at most what
# is left minus MARGEN_SEG (the store and commit after it), never more than the client's CDRS_TIMEOUT_SEG.
CDRS_TIMEOUT_SEG = 60.0
MIN_FETCH_SEG = 10.0
MARGEN_SEG = 5.0

SessionFactory = Callable[[], AbstractContextManager[Session]]


class Client(Protocol):
    def cdrs(self, desde: datetime, hasta: datetime, *, timeout: Optional[float] = None) -> list[dict[str, Any]]: ...


def atendida(estado: Optional[str], segundos_facturados: Optional[int]) -> bool:
    """Whether a call was answered: Anura's answered status, or any billed second."""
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


def _espera(tiempo_restante: Callable[[], float]) -> Optional[float]:
    """How long the next fetch may wait on Anura, or None when too little of the run's budget is left to start it."""
    restante = tiempo_restante()
    if restante < MIN_FETCH_SEG:
        return None
    return min(CDRS_TIMEOUT_SEG, restante - MARGEN_SEG)


def sincronizar(
    session_factory: SessionFactory,
    client: Client,
    *,
    now: datetime,
    should_stop: Callable[[], bool],
    tiempo_restante: Callable[[], float] = lambda: math.inf,
) -> dict[str, Any]:
    """One run: the recent window, then backfill days until the pass limit, a stop request or the history's start.
    Each window commits with its progress, so a stopped run keeps what it read. Anura is always asked with no
    database connection taken: the state is read first, then the window fetched, then the state row locked to store
    it. A backfill day another run already stored ends this run's backfill. `tiempo_restante` (seconds left of the
    handler's budget) bounds every wait on Anura (`_espera`), so a run never outlives it."""
    espera = _espera(tiempo_restante)
    if espera is None:
        return {"nuevas": 0, **_avance(session_factory)}
    reconciliado_hasta, _, _ = _leer_estado(session_factory)
    desde = (reconciliado_hasta or now - PRIMERA_VENTANA) - SOLAPE
    recientes = client.cdrs(_local(desde), _local(now), timeout=espera)
    with session_factory() as db:
        estado = _estado(db)
        nuevas = guardar(db, recientes)
        estado.reconciliado_hasta = now
        estado.actualizado_at = now
        db.commit()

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

    return {"nuevas": nuevas, **_avance(session_factory)}


def _avance(session_factory: SessionFactory) -> dict[str, Any]:
    """Where the backfill is, for the run's detail."""
    _, backfill_hasta, completo = _leer_estado(session_factory)
    return {
        "backfill_hasta": backfill_hasta.isoformat() if backfill_hasta else None,
        "backfill_completo": completo is not None,
    }
