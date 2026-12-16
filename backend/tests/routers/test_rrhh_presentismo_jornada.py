"""The Presentismo grid's punch text ("HH:MM - HH:MM") follows the work day: first punch to last punch, whatever
type was stored (Hikvision exits were stored as 'entrada'), and a 00:00-03:00 salida closes the previous day."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.models.rrhh_empleado import RRHHEmpleado
from app.models.rrhh_fichada import RRHHFichada
from app.services.rrhh_jornada import TZ


@pytest.fixture()
def empleado(db, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "rrhh.ver")
    emp = RRHHEmpleado(nombre="Test", apellido="Grilla", dni="3001", legajo="L3001", fecha_ingreso=date(2026, 1, 1))
    db.add(emp)
    db.commit()
    return emp


def _guardar(db, empleado, local: str, tipo: str = "entrada") -> None:
    ts = datetime.fromisoformat(local).replace(tzinfo=TZ).astimezone(timezone.utc)
    db.add(RRHHFichada(empleado_id=empleado.id, timestamp=ts, tipo=tipo, origen="hikvision"))
    db.commit()


def _dias(client, auth_headers, empleado, desde: str, hasta: str) -> dict:
    r = client.get("/api/rrhh/presentismo", params={"fecha_desde": desde, "fecha_hasta": hasta}, headers=auth_headers)
    assert r.status_code == 200, r.text
    (fila,) = [f for f in r.json()["empleados"] if f["empleado_id"] == empleado.id]
    return fila["dias"]


def test_the_cell_shows_first_and_last_punch_whatever_the_stored_type(client, auth_headers, db, empleado):
    for hora in ("08:01", "10:15", "17:22"):
        _guardar(db, empleado, f"2026-12-14T{hora}")  # all stored 'entrada', as the sync left them

    dias = _dias(client, auth_headers, empleado, "2026-12-14", "2026-12-14")

    assert dias["2026-12-14"]["fichada"] == "08:01 - 17:22"
    assert dias["2026-12-14"]["estado"] == "presente"


def test_a_salida_after_midnight_closes_the_previous_day(client, auth_headers, db, empleado):
    _guardar(db, empleado, "2026-12-15T15:00")
    _guardar(db, empleado, "2026-12-16T01:30")

    dias = _dias(client, auth_headers, empleado, "2026-12-15", "2026-12-16")

    assert dias["2026-12-15"]["fichada"] == "15:00 - 01:30"
    assert dias["2026-12-16"] is None or dias["2026-12-16"].get("fichada") is None
