"""The Cumpleaños screen is back (owner, 2026-12-15): `GET /api/rrhh/cumpleanos` lists the active employees with a
birthday in the asked month, to a user with its own `cumpleanos.ver` (no rrhh.ver needed). Invented data."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.security import create_access_token
from app.models.rrhh_empleado import RRHHEmpleado
from app.models.usuario import Usuario

URL = "/api/rrhh/cumpleanos"


def _headers(usuario: Usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': usuario.username})}"}


def _empleado(db, n: int, nombre: str, nacimiento: date | None, **extra) -> RRHHEmpleado:
    empleado = RRHHEmpleado(
        nombre=nombre,
        apellido=f"Demo{n}",
        dni=f"dni-cumple-mes-{n}",
        legajo=f"LCM{n}",
        fecha_ingreso=date(2024, 1, 1),
        fecha_nacimiento=nacimiento,
        puesto="Depósito",
        **extra,
    )
    db.add(empleado)
    return empleado


@pytest.fixture()
def plantel(db) -> None:
    _empleado(db, 1, "Zoe", date(1990, 3, 20))
    _empleado(db, 2, "Ana", date(1985, 3, 5))
    _empleado(db, 3, "Otro", date(1992, 4, 5))  # another month
    _empleado(db, 4, "Baja", date(1980, 3, 10), estado="baja")
    _empleado(db, 5, "Inactivo", date(1981, 3, 11), activo=False)
    _empleado(db, 6, "SinFecha", None)
    db.commit()


def test_a_user_with_cumpleanos_ver_gets_the_months_birthdays_of_active_employees(
    client, active_user, rol_ventas, grant_permiso, plantel
) -> None:
    # active_user has no rrhh.ver: the screen only needs its own cumpleanos.ver.
    grant_permiso(rol_ventas, "cumpleanos.ver")
    respuesta = client.get(URL, headers=_headers(active_user), params={"mes": 3, "anio": 2026})

    assert respuesta.status_code == 200, respuesta.text
    filas = respuesta.json()
    assert [(f["nombre"], f["dia"], f["mes"], f["edad"]) for f in filas] == [("Ana", 5, 3, 41), ("Zoe", 20, 3, 36)]
    assert filas[0]["puesto"] == "Depósito"


def test_without_a_session_it_is_refused(client, plantel) -> None:
    assert client.get(URL, params={"mes": 3}).status_code == 401


def test_a_month_out_of_range_is_refused(client, active_user, rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "cumpleanos.ver")
    assert client.get(URL, headers=_headers(active_user), params={"mes": 13}).status_code == 422
