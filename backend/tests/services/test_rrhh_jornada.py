"""Owner rules for a work day of punches (16/12):

- 'Primera entrada y última salida, no tenemos sistema de fichada en horario de almuerzo, alguno puede fichar por
  error pero no se debería computar.' First punch = entrada, last = salida, the ones in between are kept but do not
  count; a single punch is an entrada with the salida missing. Hours = last - first.
- Night shift: a punch between 00:00 and 03:00 with an open entrada from the previous day is that day's salida; from
  03:00 on it starts a new day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone

from app.services.rrhh_jornada import TZ, jornadas, ventana_consulta


@dataclass
class F:
    id: int
    timestamp: datetime
    tipo: str = "entrada"


def _ts(dia: int, hora: str) -> datetime:
    h, m = hora.split(":")
    return datetime(2026, 12, dia, int(h), int(m), tzinfo=TZ)


def test_first_entrada_last_salida_and_the_middle_does_not_count():
    # The owner's own 14/12: 08:01 entrada, 10:15 not counted, 17:22 salida -> 9h21m.
    (j,) = jornadas([F(1, _ts(14, "08:01")), F(2, _ts(14, "10:15")), F(3, _ts(14, "17:22"))])
    assert j.fecha == date(2026, 12, 14)
    assert [j.rol(f) for f in j.fichadas] == ["entrada", "intermedia", "salida"]
    assert j.minutos == 9 * 60 + 21


def test_a_single_punch_is_an_entrada_with_the_salida_missing():
    (j,) = jornadas([F(1, _ts(14, "08:01"))])
    assert j.rol(j.fichadas[0]) == "entrada" and j.salida is None and j.minutos is None


def test_the_stored_tipo_does_not_decide_the_role():
    # A manual 'Me olvidé de fichar' salida counts as the last punch; two hikvision rows both stored "entrada" too.
    (j,) = jornadas([F(1, _ts(14, "08:00")), F(2, _ts(14, "17:00"), tipo="entrada")])
    assert j.rol(j.fichadas[1]) == "salida" and j.minutos == 9 * 60


def test_a_salida_after_midnight_closes_the_previous_day():
    # Night shift: entrada 15:00, salida 01:30 the next day = 10h30m on the previous day.
    (j,) = jornadas([F(1, _ts(15, "15:00")), F(2, _ts(16, "01:30"))])
    assert j.fecha == date(2026, 12, 15) and j.minutos == 10 * 60 + 30
    assert [j.rol(f) for f in j.fichadas] == ["entrada", "salida"]


def test_a_punch_from_0300_on_is_a_new_day_entrada():
    # 07:30 after an open entrada = a new day's entrada; the previous day stays without a salida.
    previo, nuevo = jornadas([F(1, _ts(15, "15:00")), F(2, _ts(16, "07:30"))])
    assert previo.fecha == date(2026, 12, 15) and previo.salida is None
    assert nuevo.fecha == date(2026, 12, 16) and nuevo.rol(nuevo.fichadas[0]) == "entrada"


def test_after_midnight_with_the_previous_day_already_closed_is_a_new_day_entrada():
    # Only an OPEN entrada (no salida yet) takes the 00:00-03:00 punch; a closed day leaves it to a new day.
    previo, nuevo = jornadas([F(1, _ts(15, "08:00")), F(2, _ts(15, "17:00")), F(3, _ts(16, "01:30"))])
    assert previo.fecha == date(2026, 12, 15) and previo.minutos == 9 * 60
    assert nuevo.fecha == date(2026, 12, 16) and nuevo.rol(nuevo.fichadas[0]) == "entrada" and nuevo.salida is None


def test_exactly_0300_after_an_open_entrada_is_a_new_day_entrada():
    previo, nuevo = jornadas([F(1, _ts(15, "15:00")), F(2, _ts(16, "03:00"))])
    assert previo.salida is None
    assert nuevo.fecha == date(2026, 12, 16) and nuevo.rol(nuevo.fichadas[0]) == "entrada"


def test_an_early_punch_with_no_previous_day_starts_its_own_day():
    (j,) = jornadas([F(1, _ts(16, "01:00")), F(2, _ts(16, "09:00"))])
    assert j.fecha == date(2026, 12, 16) and j.minutos == 8 * 60


def test_days_are_local_not_utc():
    # 22:30 in Buenos Aires is already the next day in UTC.
    utc = datetime(2026, 12, 15, 1, 30, tzinfo=timezone.utc)  # 14/12 22:30 local
    (j,) = jornadas([F(1, _ts(14, "14:00")), F(2, utc)])
    assert j.fecha == date(2026, 12, 14) and j.minutos == 8 * 60 + 30


def test_the_query_window_reaches_the_neighbour_days():
    inicio, fin = ventana_consulta(date(2026, 12, 14), date(2026, 12, 15))
    # A 00-03 punch on the 14th may close the 13th, and whether the 13th is still open depends on the nights before it:
    # a week back reaches a day off, where the chain of night shifts starts clean.
    assert inicio == datetime(2026, 12, 7, 0, 0, tzinfo=TZ)
    assert fin == datetime(2026, 12, 16, 3, 0, tzinfo=TZ)  # the 15th's night shift closes before 03:00 on the 16th
