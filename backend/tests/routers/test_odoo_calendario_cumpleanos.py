"""L-cumple on `/api/odoo/calendario`: every logged-in user reads the birthday events with the SYSTEM operator's key
(with or without an Odoo account of their own), and a person's own listing leaves those events out, so they are never
shown twice. Every key here is INVENTED."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.models.usuario import Usuario
from app.services.odoo import rpc
from app.services.odoo.credenciales import PERMISO_GESTIONAR, PERMISO_USAR, guardar_credencial
from app.services.odoo.rpc import OdooRpc

from tests.routers.test_odoo_calendario import BASE, KEY_A, RANGO, VENCE, FakeOdoo, _headers

UID_SISTEMA = 77
KEY_SISTEMA = "odookey-SYS-22222222222222222222222222222222"
CUMPLE = {
    "id": 900,
    "name": "Cumpleaños: Ana Demo",
    "start": "2026-12-03 08:00:00",
    "stop": "2026-12-03 18:00:00",
    "allday": True,
}


@pytest.fixture
def odoo(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOdoo]:
    """The calendar proxy's fake Odoo, without any system key set."""
    fake = FakeOdoo()
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", Fernet.generate_key().decode())
    cliente = OdooRpc("https://odoo.interno.test", "erp", transport=httpx.MockTransport(fake))
    monkeypatch.setattr(rpc, "_cliente", cliente)
    yield fake
    cliente.close()


@pytest.fixture
def yo(db, active_user, rol_ventas, grant_permiso, odoo) -> Usuario:
    """active_user with the calendar permission and an Odoo key: uid 41, partner 141."""
    grant_permiso(rol_ventas, PERMISO_USAR)
    guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
    db.commit()
    return active_user


@pytest.fixture
def sistema(odoo: FakeOdoo, monkeypatch: pytest.MonkeyPatch) -> FakeOdoo:
    monkeypatch.setattr(settings, "ODOO_SISTEMA_UID", UID_SISTEMA)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", KEY_SISTEMA)
    odoo.resultados[("calendar.event.type", "search_read")] = [{"id": 5, "name": "Cumpleaños"}]
    return odoo


def test_a_user_without_odoo_reads_the_birthdays_with_the_system_key(
    client, active_user: Usuario, sistema: FakeOdoo
) -> None:
    sistema.resultados[("calendar.event", "search_read")] = [CUMPLE]

    respuesta = client.get(f"{BASE}/cumpleanos", headers=_headers(active_user), params=RANGO)

    assert respuesta.status_code == 200, respuesta.text
    assert {(uid, key) for uid, key, *_ in sistema.llamadas} == {(UID_SISTEMA, KEY_SISTEMA)}
    fila = respuesta.json()[0]
    assert (fila["id"], fila["nombre"], fila["todo_el_dia"], fila["puede_editar"], fila["puede_borrar"]) == (
        900,
        "Cumpleaños: Ana Demo",
        True,
        False,
        False,
    )
    assert KEY_SISTEMA not in respuesta.text


def test_the_birthdays_need_a_login(client, sistema: FakeOdoo) -> None:
    assert client.get(f"{BASE}/cumpleanos", params=RANGO).status_code == 401
    assert sistema.llamadas == []


def test_without_the_system_key_the_birthdays_are_503(
    client,
    active_user: Usuario,
    odoo: FakeOdoo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ODOO_SISTEMA_KEY", None)
    respuesta = client.get(f"{BASE}/cumpleanos", headers=_headers(active_user), params=RANGO)
    assert respuesta.status_code == 503
    # a person who cannot fix it is told whom to ask, without configuration names
    assert respuesta.json()["error"]["message"] == "Los cumpleaños todavía no están disponibles; avisale a sistemas."
    assert "ODOO_SISTEMA" not in respuesta.text
    assert odoo.llamadas == []


def test_without_the_system_key_whoever_manages_odoo_is_told_what_is_missing(
    client,
    active_user: Usuario,
    rol_ventas,
    grant_permiso,
    odoo: FakeOdoo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grant_permiso(rol_ventas, PERMISO_GESTIONAR)
    monkeypatch.setattr(settings, "ODOO_SISTEMA_UID", None)
    respuesta = client.get(f"{BASE}/cumpleanos", headers=_headers(active_user), params=RANGO)
    assert respuesta.status_code == 503
    assert respuesta.json()["error"]["message"] == (
        "Falta la clave del operador de sistema de Odoo (ODOO_SISTEMA_UID / ODOO_SISTEMA_KEY): pedila a sistemas."
    )
    assert odoo.llamadas == []


def test_a_range_longer_than_a_calendar_view_is_refused(client, active_user: Usuario, sistema: FakeOdoo) -> None:
    desde = datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=-3)))
    params = {"desde": desde.isoformat(), "hasta": (desde + timedelta(days=63)).isoformat()}
    assert client.get(f"{BASE}/cumpleanos", headers=_headers(active_user), params=params).status_code == 422
    assert sistema.llamadas == []


def test_my_own_listing_leaves_the_system_users_events_out(client, yo: Usuario, sistema: FakeOdoo) -> None:
    respuesta = client.get(f"{BASE}/eventos", headers=_headers(yo), params=RANGO)
    assert respuesta.status_code == 200
    (uid, key, _m, _met, args, _kw) = sistema.de("calendar.event", "search_read")[0]
    assert (uid, key) == (41, KEY_A)
    assert args[0][-1] == ["user_id", "!=", UID_SISTEMA]


def test_without_the_system_user_my_listing_is_as_before(client, yo: Usuario, odoo: FakeOdoo) -> None:
    client.get(f"{BASE}/eventos", headers=_headers(yo), params=RANGO)
    dominio = odoo.de("calendar.event", "search_read")[0][4][0]
    assert all(condicion[0] != "user_id" for condicion in dominio)


def test_birthdays_are_out_of_the_mcp() -> None:
    from app.mcp.tools import EXCLUDED_ROUTES

    assert "/api/odoo/calendario/cumpleanos" in EXCLUDED_ROUTES


def test_a_rejected_system_key_is_not_blamed_on_the_person(client, active_user: Usuario, sistema: FakeOdoo) -> None:
    sistema.error = ("odoo.exceptions.AccessDenied", "Access Denied")
    respuesta = client.get(f"{BASE}/cumpleanos", headers=_headers(active_user), params=RANGO)
    assert respuesta.status_code == 503
    assert "Odoo rechazó la clave de sistema de los cumpleaños; avisale a sistemas." in respuesta.text
    assert "tu clave" not in respuesta.text


def test_a_system_key_without_odoo_rights_is_not_blamed_on_the_person(
    client, active_user: Usuario, sistema: FakeOdoo
) -> None:
    sistema.error = ("odoo.exceptions.AccessError", "You are not allowed to access 'Calendar Event Type' records.")
    respuesta = client.get(f"{BASE}/cumpleanos", headers=_headers(active_user), params=RANGO)
    assert respuesta.status_code == 503
    assert "Odoo no le deja a la clave de sistema leer los cumpleaños; avisale a sistemas." in respuesta.text
    assert "No tenés permiso" not in respuesta.text


def test_the_old_monthly_birthdays_endpoint_is_gone(client, active_user: Usuario) -> None:
    """The calendar is the monthly view now (piconf A5): `GET /api/rrhh/cumpleanos` is not served any more."""
    respuesta = client.get("/api/rrhh/cumpleanos", headers=_headers(active_user), params={"mes": 3, "anio": 2026})
    assert respuesta.status_code in (404, 405)
