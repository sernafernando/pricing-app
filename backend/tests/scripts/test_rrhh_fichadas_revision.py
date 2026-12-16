"""The review script's type fixes follow the work-day rule and touch only Hikvision punches."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.scripts.rrhh_fichadas_revision import tipos_a_corregir
from app.services.rrhh_jornada import TZ


@dataclass
class F:
    id: int
    timestamp: datetime
    tipo: str
    origen: str = "hikvision"
    empleado_id: int | None = 1003
    hikvision_employee_no: str | None = None


def _ts(dia: int, hora: str) -> datetime:
    h, m = hora.split(":")
    return datetime(2026, 12, dia, int(h), int(m), tzinfo=TZ)


def test_the_owners_14_12_gets_its_last_punch_as_salida():
    filas = [F(1, _ts(14, "08:01"), "entrada"), F(2, _ts(14, "10:15"), "entrada"), F(3, _ts(14, "17:22"), "entrada")]
    assert [(f.id, nuevo) for f, nuevo in tipos_a_corregir(filas)] == [(3, "salida")]


def test_an_alternated_lunch_salida_goes_back_to_entrada_and_other_sources_are_untouched():
    filas = [
        F(1, _ts(15, "08:00"), "entrada"),
        F(2, _ts(15, "12:00"), "salida"),
        F(3, _ts(15, "18:00"), "entrada", origen="manual"),
    ]
    assert [(f.id, nuevo) for f, nuevo in tipos_a_corregir(filas)] == [(2, "entrada")]


def test_a_night_shift_exit_after_midnight_becomes_the_previous_days_salida():
    filas = [F(1, _ts(15, "15:00"), "entrada"), F(2, _ts(16, "01:30"), "entrada")]
    assert [(f.id, nuevo) for f, nuevo in tipos_a_corregir(filas)] == [(2, "salida")]
