"""`GET /api/odoo/calendario/resumen` and `POST /resumen/visto`: the top bar's calendar icon (owner: "hay que hacer un
ícono de calendario que anuncie ahí los eventos nuevos y cuantos eventos tenés para el día"). Today's own events and
the invitations received since the person last opened the panel, read with the person's OWN key, cached 60 s. Every
key here is INVENTED."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterator

import httpx
import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.models.odoo_credencial import OdooCredencial
from app.models.usuario import Usuario
from app.routers import odoo_calendario as router_calendario
from app.services.odoo import calendario as servicio
from app.services.odoo import rpc
from app.services.odoo.credenciales import PERMISO_USAR, guardar_credencial
from app.services.odoo.rpc import OdooRpc

from tests.routers.test_odoo_calendario import ASISTENTES, BASE, EVENTO, KEY_A, VENCE, FakeOdoo, _headers

AHORA = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)  # 12:00 in Buenos Aires
INVITACION = {
    **EVENTO,
    "id": 8,
    "name": "Reunión de compras",
    "start": "2026-12-04 13:00:00",
    "stop": "2026-12-04 14:00:00",
    "user_id": [42, "Beto Odoo"],
    "attendee_ids": [303],
}
# One answer for both attendee reads: the "new invitations" read (event_id) and the attendees of the events read.
FILAS_ASISTENTES = [
    {**ASISTENTES[0], "event_id": [7, "Visita cliente"]},
    {**ASISTENTES[1], "event_id": [7, "Visita cliente"]},
    {"id": 303, "partner_id": [141, "Ana Odoo"], "state": "needsAction", "event_id": [8, "Reunión de compras"]},
]


@pytest.fixture(autouse=True)
def sin_cache() -> Iterator[None]:
    servicio.olvidar_resumenes()
    yield
    servicio.olvidar_resumenes()


@pytest.fixture
def odoo(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOdoo]:
    fake = FakeOdoo()
    fake.resultados[("calendar.attendee", "search_read")] = FILAS_ASISTENTES
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", Fernet.generate_key().decode())
    monkeypatch.setattr(router_calendario, "_ahora", lambda: AHORA)
    cliente = OdooRpc("https://odoo.interno.test", "erp", transport=httpx.MockTransport(fake))
    monkeypatch.setattr(rpc, "_cliente", cliente)
    yield fake
    cliente.close()


@pytest.fixture
def yo(db, active_user, rol_ventas, grant_permiso, odoo) -> Usuario:
    """active_user with the calendar permission and a key: Odoo uid 41, partner 141."""
    grant_permiso(rol_ventas, PERMISO_USAR)
    grant_permiso(rol_ventas, "calendario.ver")
    guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
    db.commit()
    return active_user


def _resumen(client, usuario: Usuario) -> httpx.Response:
    return client.get(f"{BASE}/resumen", headers=_headers(usuario))


def _dominio_nuevos(odoo: FakeOdoo) -> list:
    """The domain of the "new invitations" read: the attendee read that filters by `create_date`."""
    lecturas = [c[4][0] for c in odoo.de("calendar.attendee", "search_read")]
    return next(d for d in lecturas if any(cond[0] == "create_date" for cond in d))


def test_without_the_permission_it_is_403_and_odoo_is_not_called(
    client, db, active_user, rol_ventas, grant_permiso, odoo: FakeOdoo
) -> None:
    grant_permiso(rol_ventas, "calendario.ver")  # the screen's own permission; the missing one is the Odoo key's
    guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
    db.commit()
    assert _resumen(client, active_user).status_code == 403
    assert client.post(f"{BASE}/resumen/visto", headers=_headers(active_user)).status_code == 403
    assert odoo.llamadas == []


def test_it_counts_todays_own_events_and_the_new_invitations_with_my_key(client, yo: Usuario, odoo: FakeOdoo) -> None:
    odoo.resultados[("calendar.event", "search_read")] = [EVENTO]
    respuesta = _resumen(client, yo)

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert (cuerpo["hoy"], cuerpo["nuevos"]) == (1, 1)
    assert [e["nombre"] for e in cuerpo["eventos_hoy"]] == ["Visita cliente"]
    assert all((c[0], c[1]) == (41, KEY_A) for c in odoo.llamadas)
    # Today in Buenos Aires, only my own events (my partner).
    hoy = odoo.de("calendar.event", "search_read")[0][4][0]
    assert ["start", "<", "2026-12-03 03:00:00"] in hoy
    assert ["stop", ">", "2026-12-02 03:00:00"] in hoy
    assert ["partner_ids", "in", [141]] in hoy


def test_new_means_invited_by_someone_else_after_the_key_was_issued_and_not_over(
    client, db, yo: Usuario, odoo: FakeOdoo
) -> None:
    emitida = db.get(OdooCredencial, yo.id).emitida_el
    _resumen(client, yo)

    dominio = _dominio_nuevos(odoo)
    assert ["partner_id", "=", 141] in dominio
    assert ["event_id.user_id", "!=", 41] in dominio
    assert ["event_id.stop", ">", "2026-12-02 15:00:00"] in dominio
    assert ["create_date", ">", servicio.a_odoo(emitida.replace(tzinfo=emitida.tzinfo or timezone.utc))] in dominio
    nuevos = [c[4][0] for c in odoo.de("calendar.event", "search_read")]
    assert [["id", "in", [7, 8]]] in nuevos


def test_opening_the_panel_marks_now_as_seen_and_new_counts_from_then(client, db, yo: Usuario, odoo: FakeOdoo) -> None:
    assert _resumen(client, yo).status_code == 200
    assert client.post(f"{BASE}/resumen/visto", headers=_headers(yo)).status_code == 204

    visto = db.get(OdooCredencial, yo.id)
    db.refresh(visto)
    assert visto.calendario_visto_el.replace(tzinfo=timezone.utc) == AHORA
    odoo.llamadas.clear()
    _resumen(client, yo)  # the mark drops the cache: Odoo is read again
    assert ["create_date", ">", "2026-12-02 15:00:00"] in _dominio_nuevos(odoo)


def test_a_second_look_within_a_minute_does_not_call_odoo(client, yo: Usuario, odoo: FakeOdoo) -> None:
    primero = _resumen(client, yo).json()
    llamadas = len(odoo.llamadas)

    assert _resumen(client, yo).json() == primero
    assert len(odoo.llamadas) == llamadas


def test_without_invitations_the_events_are_not_read_twice(client, yo: Usuario, odoo: FakeOdoo) -> None:
    odoo.resultados[("calendar.attendee", "search_read")] = []
    cuerpo = _resumen(client, yo).json()

    assert cuerpo["nuevos"] == 0
    assert len(odoo.de("calendar.event", "search_read")) == 1


def test_when_odoo_fails_it_answers_503_and_caches_nothing(client, yo: Usuario, odoo: FakeOdoo) -> None:
    odoo.http_status = 502
    assert _resumen(client, yo).status_code == 503
    odoo.http_status = 200
    assert _resumen(client, yo).status_code == 200


def test_the_summary_stays_out_of_the_mcp() -> None:
    from app.mcp.tools import EXCLUDED_ROUTES

    assert "/api/odoo/calendario/resumen" in EXCLUDED_ROUTES
