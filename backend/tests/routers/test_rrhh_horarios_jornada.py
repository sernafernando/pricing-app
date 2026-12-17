"""The Horarios list (GET /api/rrhh/fichadas) and the manual punch, with the owner's rules (16/12):

- first punch entrada, last salida, the ones in between shown but not counted; hours = last - first;
- a 00:00-03:00 punch closes the previous day's night shift;
- a manual punch is typed in local time: 'al cargar la entrada/salida hay que ponerle 3 horas de más para que entre en
  el horario de las fichadas guardadas' was the bug.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.models.rrhh_empleado import RRHHEmpleado
from app.models.rrhh_fichada import RRHHFichada
from app.services.rrhh_jornada import TZ


@pytest.fixture()
def empleado(db, rol_ventas, grant_permiso):
    for codigo in ("rrhh.ver", "rrhh.gestionar"):
        grant_permiso(rol_ventas, codigo)
    emp = RRHHEmpleado(nombre="Test", apellido="Empleado", dni="1003", legajo="L1003", fecha_ingreso=date(2026, 1, 1))
    db.add(emp)
    db.commit()
    return emp


def _guardar(db, empleado, local: str, origen: str = "hikvision", tipo: str = "entrada") -> None:
    # Stored as the sync stores it: an aware instant.
    ts = datetime.fromisoformat(local).replace(tzinfo=TZ).astimezone(timezone.utc)
    db.add(RRHHFichada(empleado_id=empleado.id, timestamp=ts, tipo=tipo, origen=origen))
    db.commit()


def _lista(client, auth_headers, desde: str, hasta: str) -> list[dict]:
    r = client.get(
        "/api/rrhh/fichadas",
        params={"fecha_desde": desde, "fecha_hasta": hasta, "orden": "asc"},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _hora(item: dict) -> str:
    return datetime.fromisoformat(item["timestamp"]).astimezone(TZ).strftime("%H:%M")


def test_first_entrada_last_salida_and_the_lunch_punch_does_not_count(client, auth_headers, db, empleado):
    # The owner's own 14/12: all three Hikvision punches showed 'entrada' with 0h.
    for hora in ("08:01", "10:15", "17:22"):
        _guardar(db, empleado, f"2026-12-14T{hora}")

    items = _lista(client, auth_headers, "2026-12-14", "2026-12-14")

    assert [(_hora(i), i["rol"], i["computa"]) for i in items] == [
        ("08:01", "entrada", True),
        ("10:15", "intermedia", False),
        ("17:22", "salida", True),
    ]
    assert {i["horas_dia"] for i in items} == {round(9 + 21 / 60, 2)}


def test_a_single_punch_day_is_an_entrada_with_no_hours(client, auth_headers, db, empleado):
    _guardar(db, empleado, "2026-12-14T08:01")

    (item,) = _lista(client, auth_headers, "2026-12-14", "2026-12-14")

    assert item["rol"] == "entrada" and item["horas_dia"] is None


def test_a_salida_after_midnight_closes_the_previous_day(client, auth_headers, db, empleado):
    _guardar(db, empleado, "2026-12-15T15:00", origen="mobile")
    _guardar(db, empleado, "2026-12-16T01:30", origen="mobile")

    items = _lista(client, auth_headers, "2026-12-15", "2026-12-16")

    assert [(i["rol"], i["horas_dia"], i["jornada"]) for i in items] == [
        ("entrada", 10.5, "2026-12-15"),
        ("salida", 10.5, "2026-12-15"),
    ]


def test_a_0730_punch_after_an_open_entrada_starts_a_new_day(client, auth_headers, db, empleado):
    _guardar(db, empleado, "2026-12-15T15:00", origen="mobile")
    _guardar(db, empleado, "2026-12-16T07:30", origen="mobile")

    items = _lista(client, auth_headers, "2026-12-15", "2026-12-16")

    assert [(i["rol"], i["horas_dia"], i["jornada"]) for i in items] == [
        ("entrada", None, "2026-12-15"),
        ("entrada", None, "2026-12-16"),
    ]


def test_a_manual_punch_typed_in_local_time_is_stored_and_shown_as_typed(client, auth_headers, db, empleado):
    # A manual 17:22 next to a Hikvision 17:03: same day, right order, shown 17:22 (no +3h workaround).
    _guardar(db, empleado, "2026-12-14T08:01")
    _guardar(db, empleado, "2026-12-14T17:03")
    r = client.post(
        "/api/rrhh/fichadas/manual",
        json={"empleado_id": empleado.id, "timestamp": "2026-12-14T17:22", "tipo": "salida", "motivo_manual": "olvido"},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    assert _hora(r.json()) == "17:22"

    items = _lista(client, auth_headers, "2026-12-14", "2026-12-14")

    assert [(_hora(i), i["origen"], i["rol"]) for i in items] == [
        ("08:01", "hikvision", "entrada"),
        ("17:03", "hikvision", "intermedia"),
        ("17:22", "manual", "salida"),
    ]
    guardada = db.query(RRHHFichada).filter_by(origen="manual").one()
    assert guardada.timestamp.replace(tzinfo=guardada.timestamp.tzinfo or timezone.utc).astimezone(TZ).hour == 17
