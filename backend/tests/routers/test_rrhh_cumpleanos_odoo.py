"""L-cumple: creating, editing or putting on leave an employee file wakes the `odoo.cumpleanos` sync, but only when a
field the birthday event shows changes. Invented data."""

from __future__ import annotations

from datetime import date

import pytest

from app.models.rrhh_empleado import RRHHEmpleado
from app.services.odoo import cumpleanos

BASE = "/api/rrhh/empleados"


@pytest.fixture()
def avisos(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    llamadas: list[int] = []
    monkeypatch.setattr(cumpleanos, "notificar", lambda db: llamadas.append(1))
    return llamadas


@pytest.fixture()
def rrhh(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "rrhh.gestionar")


@pytest.fixture()
def ana(db) -> RRHHEmpleado:
    empleado = RRHHEmpleado(
        nombre="Ana",
        apellido="Demo",
        dni="dni-cumple-1",
        legajo="LC1",
        fecha_ingreso=date(2024, 1, 1),
        fecha_nacimiento=date(1990, 3, 15),
    )
    db.add(empleado)
    db.commit()
    return empleado


def test_a_new_file_wakes_the_sync(client, auth_headers, rrhh, avisos: list[int]) -> None:
    respuesta = client.post(
        BASE,
        headers=auth_headers,
        json={
            "nombre": "Beto",
            "apellido": "Nuevo",
            "dni": "dni-cumple-2",
            "legajo": "LC2",
            "fecha_ingreso": "2026-12-01",
            "fecha_nacimiento": "1991-04-01",
        },
    )
    assert respuesta.status_code == 201, respuesta.text
    assert avisos == [1]


@pytest.mark.parametrize(
    "cambio",
    [{"fecha_nacimiento": "1990-03-16"}, {"nombre": "Anita"}, {"apellido": "Otra"}, {"estado": "baja"}],
)
def test_a_change_the_event_shows_wakes_the_sync(client, auth_headers, rrhh, ana, avisos, cambio: dict) -> None:
    respuesta = client.put(f"{BASE}/{ana.id}", headers=auth_headers, json=cambio)
    assert respuesta.status_code == 200, respuesta.text
    assert avisos == [1]


def test_any_other_change_leaves_the_sync_asleep(client, auth_headers, rrhh, ana, avisos: list[int]) -> None:
    respuesta = client.put(f"{BASE}/{ana.id}", headers=auth_headers, json={"puesto": "Ventas"})
    assert respuesta.status_code == 200, respuesta.text
    assert avisos == []


def test_deactivating_a_file_wakes_the_sync(client, auth_headers, rrhh, ana, avisos: list[int]) -> None:
    assert client.delete(f"{BASE}/{ana.id}", headers=auth_headers).status_code == 204
    assert avisos == [1]
