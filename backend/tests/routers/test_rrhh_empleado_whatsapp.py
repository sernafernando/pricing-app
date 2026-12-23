"""W4 (plan §3): the seller's personal WhatsApp saved on his legajo (`PUT /api/rrhh/empleados/{id}`), normalized to
digits with the country code, and unique among the active legajos (`activo` and not `baja`): a number already on
another active legajo is a 409 that names it. A legajo given `baja` frees its number; bringing one back whose number
is taken meanwhile is a 409 too. Invented names and numbers."""

from __future__ import annotations

from datetime import date

import pytest

from app.models.rrhh_empleado import RRHHEmpleado
from app.models.usuario import Usuario

NUMERO = "5491100000041"


@pytest.fixture
def admin(db, admin_user, rol_admin, grant_permiso) -> Usuario:
    grant_permiso(rol_admin, "rrhh.gestionar")
    return admin_user


@pytest.fixture
def legajo(db):
    def crear(n: int, whatsapp=None, estado="activo", activo=True) -> RRHHEmpleado:
        emp = RRHHEmpleado(
            nombre=f"Nombre{n}",
            apellido=f"Prueba{n}",
            dni=f"3000000{n}",
            legajo=f"L-{n}",
            fecha_ingreso=date(2026, 1, 1),
            fecha_nacimiento=date(1990, 1, 1),
            whatsapp=whatsapp,
            estado=estado,
            activo=activo,
        )
        db.add(emp)
        db.commit()
        return emp

    return crear


def _mensaje(respuesta) -> str:
    """The text the screen shows: the app's error envelope, as `apiErrorMessage` reads it."""
    return respuesta.json()["error"]["message"]


def _guardar(client, headers, emp_id, **datos):
    return client.put(f"/api/rrhh/empleados/{emp_id}", json=datos, headers=headers)


def test_the_number_is_saved_normalized_and_cleared(client, db, admin, admin_auth_headers, legajo):
    emp = legajo(1)
    r = _guardar(client, admin_auth_headers, emp.id, whatsapp="+54 9 11 0000-0041")
    assert r.status_code == 200, r.text
    assert r.json()["whatsapp"] == NUMERO
    db.refresh(emp)
    assert emp.whatsapp == NUMERO
    r = _guardar(client, admin_auth_headers, emp.id, whatsapp="")
    assert r.status_code == 200, r.text
    db.refresh(emp)
    assert emp.whatsapp is None


def test_what_is_not_a_whatsapp_number_is_a_422(client, admin, admin_auth_headers, legajo):
    r = _guardar(client, admin_auth_headers, legajo(1).id, whatsapp="1234")
    assert r.status_code == 422
    assert "WhatsApp" in r.text


@pytest.mark.parametrize("estado", ["activo", "licencia"])
def test_a_number_on_another_active_legajo_is_a_409_naming_it(client, db, admin, admin_auth_headers, legajo, estado):
    legajo(1, whatsapp=NUMERO, estado=estado)
    emp = legajo(2)
    r = _guardar(client, admin_auth_headers, emp.id, whatsapp="11 0000 0041")
    assert r.status_code == 409
    assert _mensaje(r) == "Ese WhatsApp ya está en el legajo L-1 (Prueba1, Nombre1)"
    db.refresh(emp)
    assert emp.whatsapp is None


@pytest.mark.parametrize("libre", [{"estado": "baja"}, {"activo": False}])
def test_a_former_or_inactive_legajo_frees_its_number(client, admin, admin_auth_headers, legajo, libre):
    legajo(1, whatsapp=NUMERO, **libre)
    r = _guardar(client, admin_auth_headers, legajo(2).id, whatsapp=NUMERO)
    assert r.status_code == 200, r.text


def test_bringing_back_a_legajo_whose_number_was_taken_is_a_409(client, db, admin, admin_auth_headers, legajo):
    antes = legajo(1, whatsapp=NUMERO, estado="baja")
    legajo(2, whatsapp=NUMERO)
    r = _guardar(client, admin_auth_headers, antes.id, estado="activo")
    assert r.status_code == 409
    assert _mensaje(r) == "Ese WhatsApp ya está en el legajo L-2 (Prueba2, Nombre2)"
    db.refresh(antes)
    assert antes.estado == "baja"


def test_its_own_number_saved_again_is_no_conflict(client, admin, admin_auth_headers, legajo):
    emp = legajo(1, whatsapp=NUMERO)
    assert _guardar(client, admin_auth_headers, emp.id, whatsapp=NUMERO, telefono="1100000041").status_code == 200


def test_two_saves_racing_for_one_number_end_in_a_409_not_a_500(client, admin, admin_auth_headers, legajo, monkeypatch):
    """Both saves passed the check before either committed: the partial unique index refuses the second."""
    from app.routers import rrhh_empleados

    legajo(1, whatsapp=NUMERO)
    monkeypatch.setattr(rrhh_empleados, "_whatsapp_libre", lambda *args: None)
    r = _guardar(client, admin_auth_headers, legajo(2).id, whatsapp=NUMERO)
    assert r.status_code == 409
    assert _mensaje(r) == "Ese WhatsApp ya está en otro legajo activo"


@pytest.mark.parametrize("numero", [None, NUMERO])
def test_a_save_without_whatsapp_keeps_the_number_as_it_was(client, db, admin, admin_auth_headers, legajo, numero):
    """Editing other fields of a legajo, with or without a number, saves them and leaves the number alone."""
    emp = legajo(1, whatsapp=numero)
    r = _guardar(client, admin_auth_headers, emp.id, telefono="1100000042", puesto="Vendedor")
    assert r.status_code == 200, r.text
    db.refresh(emp)
    assert (emp.telefono, emp.puesto, emp.whatsapp) == ("1100000042", "Vendedor", numero)
    assert r.json()["whatsapp"] == numero


def test_without_rrhh_gestionar_the_number_cannot_be_saved(client, db, auth_headers, legajo):
    emp = legajo(1)
    r = _guardar(client, auth_headers, emp.id, whatsapp=NUMERO)
    assert r.status_code == 403
    db.refresh(emp)
    assert emp.whatsapp is None
