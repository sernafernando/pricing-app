"""The work day of an employee's punches (owner rules, 2026-12-16).

- First punch = entrada, last punch = salida; the ones in between stay stored and visible but do not count ("no
  tenemos sistema de fichada en horario de almuerzo"). A single punch is an entrada with the salida missing.
  Hours = last - first. The stored `tipo` does not decide the role: the order does, for every source.
- Night shift: a punch between 00:00 and 03:00 local, when the previous day has an open entrada (a single punch, no
  salida yet), is that day's salida. If the previous day already closed, or from 03:00 on, a punch starts a new day.

Days are Buenos Aires days, never UTC ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

from app.core.constants import BUSINESS_TIMEZONE

TZ = ZoneInfo(BUSINESS_TIMEZONE)
# A punch before this local time may still close the previous day (night shift).
CORTE_TURNO_NOCHE = time(3, 0)
# Days read before a range: night shifts chain (a day is open only if its own 00:00-03:00 punch did not close the
# day before), so the context reaches back a week, past a day off, where the chain starts clean.
CONTEXTO_DIAS = 7

ENTRADA, SALIDA, INTERMEDIA = "entrada", "salida", "intermedia"


def hora_local(ts: datetime) -> datetime:
    """A stored instant in Buenos Aires time. A naive value is read as UTC, as Postgres stores it."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(TZ)


def instante_local(ts: datetime) -> datetime:
    """A time a person or the device gives (naive = Buenos Aires wall time) as the UTC instant every source stores."""
    return (ts.replace(tzinfo=TZ) if ts.tzinfo is None else ts).astimezone(timezone.utc)


def ventana_consulta(desde: date, hasta: date) -> tuple[datetime, datetime]:
    """The instants to read to build the work days from `desde` to `hasta`: CONTEXTO_DIAS before (the day before's
    night shift may own the first hours of `desde`, and whether that day is still open depends on the nights before
    it) up to 03:00 after `hasta` (where `hasta`'s night shift may end)."""
    inicio = datetime.combine(desde - timedelta(days=CONTEXTO_DIAS), time.min, tzinfo=TZ)
    fin = datetime.combine(hasta + timedelta(days=1), CORTE_TURNO_NOCHE, tzinfo=TZ)
    return inicio.astimezone(timezone.utc), fin.astimezone(timezone.utc)


def dias_locales(desde: date, hasta: date) -> tuple[datetime, datetime]:
    """[desde 00:00, hasta+1 00:00) in Buenos Aires, as UTC instants: the punches a person means by those dates."""
    inicio = datetime.combine(desde, time.min, tzinfo=TZ)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=TZ)
    return inicio.astimezone(timezone.utc), fin.astimezone(timezone.utc)


@dataclass(frozen=True)
class Jornada:
    fecha: date
    fichadas: tuple[Any, ...]  # in time order

    @property
    def entrada(self) -> Any:
        return self.fichadas[0]

    @property
    def salida(self) -> Optional[Any]:
        return self.fichadas[-1] if len(self.fichadas) > 1 else None

    @property
    def intermedias(self) -> tuple[Any, ...]:
        return self.fichadas[1:-1]

    @property
    def minutos(self) -> Optional[int]:
        if self.salida is None:
            return None
        return int((self.salida.timestamp - self.entrada.timestamp).total_seconds() // 60)

    def rol(self, fichada: Any) -> str:
        if fichada is self.entrada:
            return ENTRADA
        if fichada is self.salida:
            return SALIDA
        return INTERMEDIA


def jornadas(fichadas: Iterable[Any]) -> list[Jornada]:
    """One employee's punches (anything with `.timestamp`) grouped into work days, in order."""
    dias: list[tuple[date, list[Any]]] = []
    for f in sorted(fichadas, key=lambda x: hora_local(x.timestamp)):
        local = hora_local(f.timestamp)
        fecha = local.date()
        abierto = dias and dias[-1][0] == fecha - timedelta(days=1) and len(dias[-1][1]) == 1
        if abierto and local.time() < CORTE_TURNO_NOCHE:
            dias[-1][1].append(f)  # night shift: closes the previous day's open entrada
        elif dias and dias[-1][0] == fecha:
            dias[-1][1].append(f)
        else:
            dias.append((fecha, [f]))
    return [Jornada(fecha, tuple(fs)) for fecha, fs in dias]


def jornadas_por_empleado(fichadas: Iterable[Any], clave=lambda f: f.empleado_id) -> dict[Any, list[Jornada]]:
    """Work days for several employees, keyed by `clave(f)`."""
    grupos: dict[Any, list[Any]] = {}
    for f in fichadas:
        grupos.setdefault(clave(f), []).append(f)
    return {k: jornadas(fs) for k, fs in grupos.items()}
