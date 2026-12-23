"""RRHH reports (hours worked, daily attendance) follow the work day: first punch to last punch whatever type was
stored, punches in between do not count, a 00:00-03:00 salida closes the previous day (owner 16/12)."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.models.rrhh_empleado import RRHHEmpleado
from app.models.rrhh_fichada import RRHHFichada
from app.services.rrhh_jornada import TZ
from app.services.rrhh_reportes_service import ReportesService


@pytest.fixture()
def empleado(db):
    emp = RRHHEmpleado(nombre="Test", apellido="Reporte", dni="4001", legajo="L4001", fecha_ingreso=date(2026, 1, 1))
    db.add(emp)
    db.commit()
    return emp


def _guardar(db, empleado, local: str, origen: str = "hikvision") -> None:
    ts = datetime.fromisoformat(local).replace(tzinfo=TZ).astimezone(timezone.utc)
    db.add(RRHHFichada(empleado_id=empleado.id, timestamp=ts, tipo="entrada", origen=origen))
    db.commit()


def test_hours_worked_are_first_to_last_punch(db, empleado):
    for hora in ("08:01", "10:15", "17:22"):
        _guardar(db, empleado, f"2026-12-14T{hora}")
    _guardar(db, empleado, "2026-12-15T15:00", "mobile")
    _guardar(db, empleado, "2026-12-16T01:30", "mobile")
    _guardar(db, empleado, "2026-12-17T08:00")  # single punch: entrada, salida missing

    (item,) = ReportesService(db).horas_trabajadas(12, 2026, empleado.id)["items"]

    dias = {d["fecha"]: (d["horas"], d["completo"]) for d in item["detalle"]}
    assert dias == {
        "2026-12-14": (round(9 + 21 / 60, 2), True),
        "2026-12-15": (10.5, True),
        "2026-12-17": (0, False),
    }
    assert item["total_horas"] == round(9 + 21 / 60 + 10.5, 2)


def test_daily_attendance_shows_first_and_last_punch(db, empleado):
    for hora in ("08:01", "10:15", "17:22"):
        _guardar(db, empleado, f"2026-12-14T{hora}")
    _guardar(db, empleado, "2026-12-15T15:00", "mobile")
    _guardar(db, empleado, "2026-12-16T01:30", "mobile")

    resultado = ReportesService(db).presentismo_diario(date(2026, 12, 14), date(2026, 12, 16), empleado.id)

    (fila,) = resultado["items"]
    assert fila["dias"]["2026-12-14"]["fichada"] == "08:01 - 17:22"
    assert fila["dias"]["2026-12-15"]["fichada"] == "15:00 - 01:30"
    assert "2026-12-16" not in fila["dias"] or not fila["dias"]["2026-12-16"].get("fichada")
