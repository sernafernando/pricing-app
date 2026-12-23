"""`/api/odoo/calendario` (study §8.3, tests §8.5): a calendar proxy acting in Odoo with each user's OWN key.

Odoo is a fake JSON-RPC transport (no network) that records every call's (uid, key, model, method, args, kwargs);
the real P1 `cliente_para` builds the client from the session user, so these tests also prove whose key is used.
Every key here is INVENTED.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Optional

import httpx
import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.services.odoo import rpc
from app.services.odoo.credenciales import PERMISO_USAR, guardar_credencial, revocar_credencial
from app.services.odoo.rpc import OdooRpc

KEY_A = "odookey-AAAA-0123456789abcdef0123456789abcdef"
KEY_B = "odookey-BBBB-fedcba9876543210fedcba9876543210"
CLAVE = Fernet.generate_key().decode()
VENCE = datetime.now(timezone.utc) + timedelta(days=90)
BASE = "/api/odoo/calendario"
RANGO = {"desde": "2026-12-01T00:00:00-03:00", "hasta": "2026-12-08T00:00:00-03:00"}
CAMPOS = [
    "name",
    "start",
    "stop",
    "allday",
    "user_id",
    "attendee_ids",
    "location",
    "description",
    "privacy",
    "recurrency",
    "pricing_edicion",
]
SIN_MAILS = {"context": {"no_mail_to_attendees": True}}
EVENTO = {
    "id": 7,
    "name": "Visita cliente",
    "start": "2026-12-02 13:00:00",
    "stop": "2026-12-02 14:00:00",
    "allday": False,
    "user_id": [41, "Ana Odoo"],
    "attendee_ids": [301, 302],
    "location": "Oficina",
    "description": "<p>Llevar <b>muestras</b><br>y precios &amp; lista</p>",
    "privacy": "private",
    "recurrency": False,
}
ASISTENTES = [
    {"id": 301, "partner_id": [141, "Ana Odoo"], "state": "accepted"},
    {"id": 302, "partner_id": [900, "Proveedor Externo"], "state": "needsAction"},
]

Llamada = tuple[int, str, str, str, list, dict]


class FakeOdoo:
    """Answers `/jsonrpc` per (model, method) and records every call."""

    def __init__(self) -> None:
        self.llamadas: list[Llamada] = []
        self.resultados: dict[tuple[str, str], Any] = {
            ("calendar.event", "search_read"): [EVENTO],
            ("calendar.event", "read"): [EVENTO],
            ("calendar.event", "create"): 7,
            ("calendar.event", "write"): True,
            ("calendar.event", "unlink"): True,
            ("calendar.attendee", "search_read"): ASISTENTES,
            ("calendar.attendee", "search"): [302],
            ("calendar.attendee", "do_accept"): True,
            ("calendar.attendee", "do_decline"): True,
            ("calendar.attendee", "do_tentative"): True,
        }
        self.error: Optional[tuple[str, str]] = None
        self.http_status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        _db, uid, key, model, method, args, kwargs = payload["params"]["args"]
        self.llamadas.append((uid, key, model, method, args, kwargs))
        if self.http_status != 200:
            return httpx.Response(self.http_status, text="down")
        if self.error is not None:
            nombre, mensaje = self.error
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "error": {"message": "Odoo Server Error", "data": {"name": nombre, "message": mensaje}},
                },
            )
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": payload["id"], "result": self.resultados[(model, method)]}
        )

    def de(self, model: str, method: str) -> list[Llamada]:
        return [c for c in self.llamadas if c[2] == model and c[3] == method]


@pytest.fixture
def odoo(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOdoo]:
    fake = FakeOdoo()
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", CLAVE)
    cliente = OdooRpc("https://odoo.interno.test", "erp", transport=httpx.MockTransport(fake))
    monkeypatch.setattr(rpc, "_cliente", cliente)
    yield fake
    cliente.close()


def _usuario(db, rol, username: str) -> Usuario:
    usuario = Usuario(
        username=username,
        email=f"{username}@example.com",
        nombre=username,
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(usuario)
    db.flush()
    return usuario


def _headers(usuario: Usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': usuario.username})}"}


@pytest.fixture
def yo(db, active_user, rol_ventas, grant_permiso, odoo) -> Usuario:
    """active_user with the permission and a key: Odoo uid 41, partner 141."""
    grant_permiso(rol_ventas, PERMISO_USAR)
    grant_permiso(rol_ventas, "calendario.ver")
    guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
    db.commit()
    return active_user


@pytest.fixture
def con_clientes(rol_ventas, grant_permiso, yo) -> Usuario:
    """yo, also allowed to open the customer file (`clientes.ver`), which listing by `cust_id` needs."""
    grant_permiso(rol_ventas, "clientes.ver")
    return yo


@pytest.fixture
def ficha_sin_calendario(db, active_user, rol_ventas, grant_permiso, odoo) -> Usuario:
    """active_user with a key, Odoo and the customer file (`clientes.ver`) but NOT the Calendario screen (owner 21/12:
    the TP-Link role may lose the calendar and keep the customer file)."""
    grant_permiso(rol_ventas, PERMISO_USAR)
    grant_permiso(rol_ventas, "clientes.ver")
    guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
    db.commit()
    return active_user


@pytest.fixture
def colega(db, rol_ventas, odoo) -> Usuario:
    """Another user of the same role with his own key: Odoo uid 42, partner 142."""
    otro = _usuario(db, rol_ventas, "colega")
    guardar_credencial(db, otro.id, 42, KEY_B, VENCE, odoo_partner_id=142)
    db.commit()
    return otro


def _llamar(client, metodo: str, usuario: Usuario, ruta: str, **kwargs: Any) -> httpx.Response:
    return client.request(metodo, f"{BASE}{ruta}", headers=_headers(usuario), **kwargs)


ENDPOINTS: list[tuple[str, str, dict]] = [
    ("GET", "/eventos", {"params": RANGO}),
    (
        "POST",
        "/eventos",
        {"json": {"nombre": "x", "inicio": "2026-12-02T10:00:00-03:00", "fin": "2026-12-02T11:00:00-03:00"}},
    ),
    ("PATCH", "/eventos/7", {"json": {"nombre": "y"}}),
    ("DELETE", "/eventos/7", {}),
    ("PATCH", "/eventos/7/respuesta", {"json": {"estado": "accepted"}}),
]


class TestAcceso:
    @pytest.mark.parametrize(("metodo", "ruta", "kwargs"), ENDPOINTS)
    def test_every_endpoint_is_403_without_the_permission(
        self, client, db, active_user, rol_ventas, grant_permiso, odoo: FakeOdoo, metodo: str, ruta: str, kwargs: dict
    ) -> None:
        # The listing answers `calendario.ver` first: grant it so the 403 names `odoo.calendario_tareas`.
        grant_permiso(rol_ventas, "calendario.ver")
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
        db.commit()

        respuesta = _llamar(client, metodo, active_user, ruta, **kwargs)

        assert respuesta.status_code == 403
        assert PERMISO_USAR in respuesta.text
        assert odoo.llamadas == []

    @pytest.mark.parametrize(("metodo", "ruta", "kwargs"), ENDPOINTS)
    def test_every_endpoint_is_403_with_the_permission_but_no_key(
        self, client, active_user, rol_ventas, grant_permiso, odoo: FakeOdoo, metodo: str, ruta: str, kwargs: dict
    ) -> None:
        grant_permiso(rol_ventas, PERMISO_USAR)
        grant_permiso(rol_ventas, "calendario.ver")

        respuesta = _llamar(client, metodo, active_user, ruta, **kwargs)

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["message"] == "No tenés una clave de Odoo activa."
        assert odoo.llamadas == []

    def test_two_users_with_keys_each_act_with_only_their_own_uid_and_key(
        self, client, yo, colega, odoo: FakeOdoo
    ) -> None:
        # colega shares rol_ventas, so he holds the permission too
        assert _llamar(client, "GET", yo, "/eventos", params=RANGO).status_code == 200
        llamadas_yo = list(odoo.llamadas)
        odoo.llamadas.clear()
        # an event colega organizes (uid 42) and attends (partner 142): only the organizer deletes
        odoo.resultados[("calendar.event", "read")] = [{**EVENTO, "user_id": [42, "Colega"]}]
        odoo.resultados[("calendar.attendee", "search_read")] = [{"id": 301, "partner_id": [142, "Colega"]}]

        assert _llamar(client, "DELETE", colega, "/eventos/7").status_code == 204

        assert {(c[0], c[1]) for c in llamadas_yo} == {(41, KEY_A)}
        assert {(c[0], c[1]) for c in odoo.llamadas} == {(42, KEY_B)}
        assert odoo.llamadas[-1][2:4] == ("calendar.event", "unlink")

    def test_no_query_or_body_parameter_can_name_whose_key_is_used(self, client, yo, colega, odoo: FakeOdoo) -> None:
        params = {**RANGO, "usuario_id": colega.id, "uid": 42, "key": KEY_B}
        assert _llamar(client, "GET", yo, "/eventos", params=params).status_code == 200
        cuerpo = {
            "nombre": "x",
            "inicio": "2026-12-02T10:00:00-03:00",
            "fin": "2026-12-02T11:00:00-03:00",
            "usuario_id": colega.id,
        }
        assert _llamar(client, "POST", yo, "/eventos", json=cuerpo).status_code == 422
        assert {(c[0], c[1]) for c in odoo.llamadas} == {(41, KEY_A)}


class TestListar:
    def test_range_domain_fields_limit_and_one_attendee_read(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/eventos", params=RANGO)

        assert respuesta.status_code == 200
        assert odoo.de("calendar.event", "search_read") == [
            (
                41,
                KEY_A,
                "calendar.event",
                "search_read",
                [
                    [
                        ["start", "<", "2026-12-08 03:00:00"],
                        ["stop", ">", "2026-12-01 03:00:00"],
                        ["partner_ids", "in", [141]],
                    ]
                ],
                {"fields": CAMPOS, "limit": 500, "order": "start asc"},
            )
        ]
        assert odoo.de("calendar.attendee", "search_read") == [
            (
                41,
                KEY_A,
                "calendar.attendee",
                "search_read",
                [[["id", "in", [301, 302]]]],
                {"fields": ["partner_id", "state"]},
            )
        ]
        assert len(odoo.llamadas) == 2

    def test_a_naive_range_is_refused(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(
            client, "GET", yo, "/eventos", params={"desde": "2026-12-01T00:00:00", "hasta": RANGO["hasta"]}
        )

        assert respuesta.status_code == 422
        assert odoo.llamadas == []

    def test_my_own_events_need_no_team_permission(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/eventos", params={**RANGO, "usuarios": str(yo.id)})

        assert respuesta.status_code == 200
        dominio = odoo.de("calendar.event", "search_read")[0][4][0]
        assert dominio[2] == ["partner_ids", "in", [141]]

    def test_another_users_events_are_403_without_ver_equipo(self, client, yo, colega, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/eventos", params={**RANGO, "usuarios": f"{yo.id},{colega.id}"})

        assert respuesta.status_code == 403
        assert "odoo.ver_equipo" in respuesta.text
        assert odoo.llamadas == []

    @pytest.mark.parametrize("extra", [{}, {"cust_id": 555}, {"usuarios": ""}])
    def test_without_ver_equipo_leaving_usuarios_out_still_shows_only_my_events(
        self, client, con_clientes, odoo: FakeOdoo, extra: dict
    ) -> None:
        respuesta = _llamar(client, "GET", con_clientes, "/eventos", params={**RANGO, **extra})

        assert respuesta.status_code == 200
        dominio = odoo.de("calendar.event", "search_read")[0][4][0]
        assert ["partner_ids", "in", [141]] in dominio
        assert [c for c in dominio if c[0] == "partner_ids"] == [["partner_ids", "in", [141]]]

    def test_with_ver_equipo_leaving_usuarios_out_has_no_partner_filter(
        self, client, yo, rol_ventas, grant_permiso, odoo: FakeOdoo
    ) -> None:
        grant_permiso(rol_ventas, "odoo.ver_equipo")

        respuesta = _llamar(client, "GET", yo, "/eventos", params=RANGO)

        assert respuesta.status_code == 200
        dominio = odoo.de("calendar.event", "search_read")[0][4][0]
        assert [c for c in dominio if c[0] == "partner_ids"] == []

    def test_another_users_events_with_ver_equipo_filter_by_their_partners(
        self, client, yo, colega, rol_ventas, grant_permiso, odoo: FakeOdoo
    ) -> None:
        grant_permiso(rol_ventas, "odoo.ver_equipo")

        respuesta = _llamar(client, "GET", yo, "/eventos", params={**RANGO, "usuarios": f"{yo.id},{colega.id}"})

        assert respuesta.status_code == 200
        dominio = odoo.de("calendar.event", "search_read")[0][4][0]
        assert dominio == [
            ["start", "<", "2026-12-08 03:00:00"],
            ["stop", ">", "2026-12-01 03:00:00"],
            ["partner_ids", "in", [141, 142]],
        ]
        assert {(c[0], c[1]) for c in odoo.llamadas} == {(41, KEY_A)}

    def test_cust_id_filters_and_reads_the_link_fields(self, client, con_clientes, odoo: FakeOdoo) -> None:
        odoo.resultados[("calendar.event", "search_read")] = [
            {**EVENTO, "pricing_cust_id": 555, "pricing_ref": "P-1", "pricing_legajo_id": 12}
        ]

        respuesta = _llamar(client, "GET", con_clientes, "/eventos", params={**RANGO, "cust_id": 555})

        assert respuesta.status_code == 200
        _, _, _, _, args, kwargs = odoo.de("calendar.event", "search_read")[0]
        assert args[0][-1] == ["pricing_cust_id", "=", 555]
        # gbs pre-review S2: a customer filter never reads the employee link (that needs rrhh.ver)
        assert kwargs["fields"] == CAMPOS + VINCULO_CLIENTE
        assert (respuesta.json()[0]["cust_id"], respuesta.json()[0]["ref"]) == (555, "P-1")
        assert respuesta.json()[0]["legajo_id"] is None

    def test_a_customer_files_events_need_no_calendar_permission(
        self, client, ficha_sin_calendario, odoo: FakeOdoo
    ) -> None:
        odoo.resultados[("calendar.event", "search_read")] = [{**EVENTO, "pricing_cust_id": 555}]

        respuesta = _llamar(client, "GET", ficha_sin_calendario, "/eventos", params={**RANGO, "cust_id": 555})

        assert respuesta.status_code == 200, respuesta.text
        assert [e["cust_id"] for e in respuesta.json()] == [555]

    def test_the_calendar_listing_without_a_file_needs_the_calendar_permission(
        self, client, ficha_sin_calendario, odoo: FakeOdoo
    ) -> None:
        respuesta = _llamar(client, "GET", ficha_sin_calendario, "/eventos", params=RANGO)

        assert respuesta.status_code == 403
        assert "calendario.ver" in respuesta.text
        assert odoo.llamadas == []

    def test_cust_id_without_the_customer_permission_is_403_before_odoo(self, client, yo, odoo: FakeOdoo) -> None:
        # same gate as the tasks' ?cust_id= (owner decision): listing a customer's events needs clientes.ver
        respuesta = _llamar(client, "GET", yo, "/eventos", params={**RANGO, "cust_id": 555})

        assert respuesta.status_code == 403
        assert "clientes.ver" in respuesta.text
        assert odoo.llamadas == []

    @pytest.mark.parametrize(
        ("metodo", "ruta", "cuerpo"),
        [
            (
                "POST",
                "/eventos",
                {"nombre": "x", "inicio": "2026-12-02T10:00:00Z", "fin": "2026-12-02T11:00:00Z", "cust_id": 555},
            ),
            (
                "POST",
                "/eventos",
                {"nombre": "x", "inicio": "2026-12-02T10:00:00Z", "fin": "2026-12-02T11:00:00Z", "ref": "P-1"},
            ),
            ("PATCH", "/eventos/7", {"cust_id": 555}),
            ("PATCH", "/eventos/7", {"ref": "P-1"}),
            ("PATCH", "/eventos/7", {"cust_id": None}),
        ],
    )
    def test_writing_the_customer_link_without_the_customer_permission_is_403_before_odoo(
        self, client, yo, odoo: FakeOdoo, metodo: str, ruta: str, cuerpo: dict
    ) -> None:
        respuesta = _llamar(client, metodo, yo, ruta, json=cuerpo)

        assert respuesta.status_code == 403
        assert "clientes.ver" in respuesta.text
        assert odoo.llamadas == []

    def test_writing_without_the_customer_link_does_not_need_the_customer_permission(
        self, client, yo, odoo: FakeOdoo
    ) -> None:
        nuevo = {"nombre": "x", "inicio": "2026-12-02T10:00:00Z", "fin": "2026-12-02T11:00:00Z"}
        assert _llamar(client, "POST", yo, "/eventos", json=nuevo).status_code == 201
        assert _llamar(client, "PATCH", yo, "/eventos/7", json={"nombre": "x"}).status_code == 200

    def test_without_cust_id_the_customer_permission_is_not_needed(self, client, yo, odoo: FakeOdoo) -> None:
        assert _llamar(client, "GET", yo, "/eventos", params=RANGO).status_code == 200

    def test_without_cust_id_the_link_fields_are_never_named(self, client, yo, odoo: FakeOdoo) -> None:
        _llamar(client, "GET", yo, "/eventos", params=RANGO)

        llamadas = json.dumps([c[4:] for c in odoo.llamadas])
        assert all(campo not in llamadas for campo in VINCULO_CLIENTE + VINCULO_LEGAJO)

    def test_the_row_maps_twins_to_usuario_ids_and_others_to_names(self, client, yo, colega, odoo: FakeOdoo) -> None:
        odoo.resultados[("calendar.attendee", "search_read")] = ASISTENTES + [
            {"id": 303, "partner_id": [142, "Colega Odoo"], "state": "tentative"}
        ]
        odoo.resultados[("calendar.event", "search_read")] = [
            {**EVENTO, "attendee_ids": [301, 302, 303]},
            {**EVENTO, "id": 8, "user_id": [77, "Gerente Externo"], "attendee_ids": [], "privacy": "public"},
        ]

        filas = _llamar(client, "GET", yo, "/eventos", params=RANGO).json()

        assert filas[0] == {
            "id": 7,
            "nombre": "Visita cliente",
            "inicio": "2026-12-02T13:00:00Z",
            "fin": "2026-12-02T14:00:00Z",
            "todo_el_dia": False,
            "organizador": {"usuario_id": yo.id, "nombre": None},
            "invitados": [
                {"usuario_id": yo.id, "nombre": None, "estado": "accepted"},
                {"usuario_id": None, "nombre": "Proveedor Externo", "estado": "needsAction"},
                {"usuario_id": colega.id, "nombre": None, "estado": "tentative"},
            ],
            "ubicacion": "Oficina",
            "descripcion": "Llevar muestras\ny precios & lista",
            "privado": True,
            "recurrente": False,
            "cust_id": None,
            "ref": None,
            "legajo_id": None,
            "invitados_editan": False,
            "puede_editar": True,
            "puede_borrar": True,
        }
        assert filas[1]["organizador"] == {"usuario_id": None, "nombre": "Gerente Externo"}
        assert (filas[1]["puede_editar"], filas[1]["privado"], filas[1]["invitados"]) == (False, False, [])
        assert filas[1]["puede_borrar"] is False


class TestEscribir:
    def test_create_invites_me_always_turns_mails_off_and_escapes_the_description(
        self, client, yo, colega, odoo: FakeOdoo
    ) -> None:
        cuerpo = {
            "nombre": "Reunión",
            "inicio": "2026-12-02T10:00:00-03:00",
            "fin": "2026-12-02T11:30:00-03:00",
            "todo_el_dia": False,
            "invitados": [colega.id],
            "ubicacion": "Sala 1",
            "descripcion": "Traer <lista>\n& precios",
            "privado": True,
        }

        respuesta = _llamar(client, "POST", yo, "/eventos", json=cuerpo)

        assert respuesta.status_code == 201
        assert odoo.de("calendar.event", "create") == [
            (
                41,
                KEY_A,
                "calendar.event",
                "create",
                [
                    {
                        "name": "Reunión",
                        "start": "2026-12-02 13:00:00",
                        "stop": "2026-12-02 14:30:00",
                        "allday": False,
                        "location": "Sala 1",
                        "description": "Traer &lt;lista&gt;<br>&amp; precios",
                        "privacy": "private",
                        "pricing_edicion": "organizador",
                        "partner_ids": [[6, 0, [141, 142]]],
                    }
                ],
                SIN_MAILS,
            )
        ]
        assert odoo.de("calendar.event", "read") == [(41, KEY_A, "calendar.event", "read", [[7]], {"fields": CAMPOS})]
        assert respuesta.json()["id"] == 7

    def test_create_without_invitados_still_invites_me(self, client, yo, odoo: FakeOdoo) -> None:
        cuerpo = {"nombre": "Solo", "inicio": "2026-12-02T10:00:00Z", "fin": "2026-12-02T11:00:00Z"}

        assert _llamar(client, "POST", yo, "/eventos", json=cuerpo).status_code == 201

        valores = odoo.de("calendar.event", "create")[0][4][0]
        assert valores["partner_ids"] == [[6, 0, [141]]]
        assert "pricing_cust_id" not in valores and "description" not in valores and "privacy" not in valores

    def test_create_with_cust_id_and_ref_writes_and_reads_the_link_fields(
        self, client, con_clientes, odoo: FakeOdoo
    ) -> None:
        cuerpo = {
            "nombre": "Pedido",
            "inicio": "2026-12-02T10:00:00Z",
            "fin": "2026-12-02T11:00:00Z",
            "cust_id": 555,
            "ref": "P-1",
        }

        assert _llamar(client, "POST", con_clientes, "/eventos", json=cuerpo).status_code == 201

        valores = odoo.de("calendar.event", "create")[0][4][0]
        assert (valores["pricing_cust_id"], valores["pricing_ref"]) == (555, "P-1")
        assert odoo.de("calendar.event", "read")[0][5] == {"fields": CAMPOS + VINCULO_CLIENTE}

    def test_inviting_users_without_a_twin_is_422_naming_them(self, client, yo, colega, odoo: FakeOdoo) -> None:
        cuerpo = {
            "nombre": "x",
            "inicio": "2026-12-02T10:00:00Z",
            "fin": "2026-12-02T11:00:00Z",
            "invitados": [colega.id, 9001, 9002],
        }

        respuesta = _llamar(client, "POST", yo, "/eventos", json=cuerpo)

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == "Estos usuarios no tienen cuenta en Odoo: 9001, 9002."
        assert odoo.llamadas == []

    def test_a_drag_writes_only_start_and_stop(self, client, yo, odoo: FakeOdoo) -> None:
        cuerpo = {"inicio": "2026-12-03T09:00:00-03:00", "fin": "2026-12-03T10:00:00-03:00"}

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json=cuerpo)

        assert respuesta.status_code == 200
        assert odoo.de("calendar.event", "write") == [
            (
                41,
                KEY_A,
                "calendar.event",
                "write",
                [[7], {"start": "2026-12-03 12:00:00", "stop": "2026-12-03 13:00:00"}],
                SIN_MAILS,
            )
        ]
        assert respuesta.json()["nombre"] == "Visita cliente"

    def test_patch_invitados_replaces_attendees_keeping_me_and_guests_outside_pricing(
        self, client, yo, colega, odoo: FakeOdoo
    ) -> None:
        # Proveedor Externo (partner 900) has no Pricing user, so the API cannot name them: a new list never drops them.
        assert _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": [colega.id]}).status_code == 200

        assert odoo.de("calendar.event", "write")[0][4] == [[7], {"partner_ids": [[6, 0, [141, 142, 900]]]}]
        # The guests come from the one attendee read the edit already makes: only event 7's rows, no extra lookup.
        assert [c[4] for c in odoo.de("calendar.attendee", "search_read")][:1] == [[[["id", "in", [301, 302]]]]]
        assert len(odoo.de("calendar.attendee", "search_read")) == 2  # the check before writing + the answer after

    def test_patch_invitados_still_removes_a_pricing_guest(self, client, yo, colega, odoo: FakeOdoo) -> None:
        odoo.resultados[("calendar.event", "read")] = [{**EVENTO, "attendee_ids": [301, 302, 303]}]
        odoo.resultados[("calendar.attendee", "search_read")] = ASISTENTES + [
            {"id": 303, "partner_id": [142, "Colega"], "state": "accepted"}
        ]
        assert _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": []}).status_code == 200

        assert odoo.de("calendar.event", "write")[0][4] == [[7], {"partner_ids": [[6, 0, [141, 900]]]}]

    def test_patch_cannot_clear_the_name_or_the_times(self, client, yo, odoo: FakeOdoo) -> None:
        for cuerpo in ({"nombre": None}, {"inicio": None}, {"nombre": ""}):
            assert _llamar(client, "PATCH", yo, "/eventos/7", json=cuerpo).status_code == 422
        assert odoo.llamadas == []

    def test_delete_unlinks_and_answers_204(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("calendar.event", "read")] = [EVENTO]
        odoo.resultados[("calendar.attendee", "search_read")] = ASISTENTES

        respuesta = _llamar(client, "DELETE", yo, "/eventos/7")

        assert respuesta.status_code == 204
        assert respuesta.content == b""
        # without odoo.ver_equipo the event is read first (gbs B1: own-only), then unlinked
        assert odoo.llamadas[-1] == (41, KEY_A, "calendar.event", "unlink", [[7]], {})
        assert [c[2:4] for c in odoo.llamadas[:-1]] == [
            ("calendar.event", "read"),
            ("calendar.attendee", "search_read"),
        ]


VINCULO_CLIENTE = ["pricing_cust_id", "pricing_ref"]
VINCULO_LEGAJO = ["pricing_legajo_id"]
EVENTO_NUEVO = {"nombre": "Entrevista", "inicio": "2026-12-02T10:00:00Z", "fin": "2026-12-02T11:00:00Z"}


@pytest.fixture
def con_legajo(rol_ventas, grant_permiso, yo) -> Usuario:
    """yo, also allowed to open the legajo ficha (`rrhh.ver`)."""
    grant_permiso(rol_ventas, "rrhh.ver")
    return yo


class TestLegajo:
    """e2e smoke D2 (study §10): events linked to an employee file, `legajo_id` <-> `pricing_legajo_id`."""

    def test_legajo_id_filters_and_reads_the_link_fields(self, client, con_legajo, odoo: FakeOdoo) -> None:
        odoo.resultados[("calendar.event", "search_read")] = [{**EVENTO, "pricing_legajo_id": 12}]

        respuesta = _llamar(client, "GET", con_legajo, "/eventos", params={**RANGO, "legajo_id": 12})

        assert respuesta.status_code == 200, respuesta.text
        _, _, _, _, args, kwargs = odoo.de("calendar.event", "search_read")[0]
        assert args[0][-1] == ["pricing_legajo_id", "=", 12]
        assert kwargs["fields"] == CAMPOS + VINCULO_LEGAJO
        assert respuesta.json()[0]["legajo_id"] == 12

    def test_both_filters_read_both_links(self, client, con_legajo, con_clientes, odoo: FakeOdoo) -> None:
        _llamar(client, "GET", con_legajo, "/eventos", params={**RANGO, "cust_id": 555, "legajo_id": 12})

        assert odoo.de("calendar.event", "search_read")[0][5]["fields"] == CAMPOS + VINCULO_CLIENTE + VINCULO_LEGAJO

    def test_writing_the_customer_link_never_reads_the_employee_link(
        self, client, con_clientes, odoo: FakeOdoo
    ) -> None:
        odoo.resultados[("calendar.event", "read")] = [{**EVENTO, "pricing_cust_id": 555, "pricing_legajo_id": 12}]

        respuesta = _llamar(client, "PATCH", con_clientes, "/eventos/7", json={"cust_id": 555})

        assert respuesta.status_code == 200, respuesta.text
        assert odoo.de("calendar.event", "read")[-1][5] == {"fields": CAMPOS + VINCULO_CLIENTE}
        assert respuesta.json()["legajo_id"] is None

    def test_create_and_patch_write_the_legajo(self, client, con_legajo, odoo: FakeOdoo) -> None:
        odoo.resultados[("calendar.event", "read")] = [{**EVENTO, "pricing_legajo_id": 12}]

        creado = _llamar(client, "POST", con_legajo, "/eventos", json={**EVENTO_NUEVO, "legajo_id": 12})
        editado = _llamar(client, "PATCH", con_legajo, "/eventos/7", json={"legajo_id": None})

        assert (creado.status_code, editado.status_code) == (201, 200)
        assert odoo.de("calendar.event", "create")[0][4][0]["pricing_legajo_id"] == 12
        assert odoo.de("calendar.event", "write")[0][4][1] == {"pricing_legajo_id": False}
        assert creado.json()["legajo_id"] == 12

    @pytest.mark.parametrize(
        ("metodo", "ruta", "kwargs"),
        [
            ("GET", "/eventos", {"params": {**RANGO, "legajo_id": 12}}),
            ("POST", "/eventos", {"json": {**EVENTO_NUEVO, "legajo_id": 12}}),
            ("PATCH", "/eventos/7", {"json": {"legajo_id": 12}}),
        ],
    )
    def test_legajo_id_without_the_legajo_permission_is_403_before_odoo(
        self, client, yo, odoo: FakeOdoo, metodo: str, ruta: str, kwargs: dict
    ) -> None:
        respuesta = _llamar(client, metodo, yo, ruta, **kwargs)

        assert respuesta.status_code == 403
        assert "rrhh.ver" in respuesta.text
        assert odoo.llamadas == []

    def test_a_legajo_id_below_one_is_422(self, client, con_legajo, odoo: FakeOdoo) -> None:
        assert _llamar(client, "GET", con_legajo, "/eventos", params={**RANGO, "legajo_id": 0}).status_code == 422
        assert _llamar(client, "POST", con_legajo, "/eventos", json={**EVENTO_NUEVO, "legajo_id": 0}).status_code == 422


class TestLeerUno:
    """`GET /eventos/{id}` (study §9.5): the bell opens an event by id."""

    def test_reads_my_event_as_the_listing_row_without_naming_link_fields(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/eventos/7")

        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["id"] == 7 and respuesta.json()["nombre"] == "Visita cliente"
        ((uid, key, _, _, args, kwargs),) = odoo.de("calendar.event", "read")
        assert (uid, key, args, kwargs) == (41, KEY_A, [[7]], {"fields": CAMPOS})
        llamadas = json.dumps([c[4:] for c in odoo.llamadas])
        assert all(campo not in llamadas for campo in VINCULO_CLIENTE + VINCULO_LEGAJO)

    def test_gone_or_hidden_is_404(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("calendar.event", "read")] = []

        respuesta = _llamar(client, "GET", yo, "/eventos/7")

        assert respuesta.status_code == 404
        assert respuesta.json()["error"]["message"] == "No existe en Odoo o no lo podés ver."

    def test_without_ver_equipo_another_persons_event_is_404_like_a_missing_one(
        self, client, yo, colega, odoo: FakeOdoo
    ) -> None:
        odoo.resultados[("calendar.event", "read")] = [{**EVENTO, "user_id": [42, "Colega"]}]
        odoo.resultados[("calendar.attendee", "search_read")] = [
            {"id": 301, "partner_id": [142, "Colega"], "state": "accepted"}
        ]

        respuesta = _llamar(client, "GET", yo, "/eventos/7")

        assert respuesta.status_code == 404
        assert "Visita" not in respuesta.text

    def test_with_ver_equipo_another_persons_event_is_read(
        self, client, yo, colega, rol_ventas, grant_permiso, odoo: FakeOdoo
    ) -> None:
        grant_permiso(rol_ventas, "odoo.ver_equipo")
        odoo.resultados[("calendar.event", "read")] = [{**EVENTO, "user_id": [42, "Colega"]}]
        odoo.resultados[("calendar.attendee", "search_read")] = [
            {"id": 301, "partner_id": [142, "Colega"], "state": "accepted"}
        ]

        assert _llamar(client, "GET", yo, "/eventos/7").status_code == 200

    def test_without_the_permission_is_403(self, client, active_user, odoo: FakeOdoo) -> None:
        assert _llamar(client, "GET", active_user, "/eventos/7").status_code == 403
        assert odoo.llamadas == []


AJENO = {**EVENTO, "user_id": [42, "Colega"], "attendee_ids": [301]}
ASISTENTE_AJENO = [{"id": 301, "partner_id": [142, "Colega"], "state": "accepted"}]


class TestSoloLoMioSinEquipo:
    """gbs pre-review B1: without `odoo.ver_equipo` a person only ever touches events they organize or attend."""

    @pytest.fixture
    def ajeno(self, odoo: FakeOdoo) -> FakeOdoo:
        odoo.resultados[("calendar.event", "read")] = [AJENO]
        odoo.resultados[("calendar.attendee", "search_read")] = ASISTENTE_AJENO
        return odoo

    @pytest.mark.parametrize(
        ("metodo", "kwargs"), [("PATCH", {"json": {}}), ("PATCH", {"json": {"nombre": "x"}}), ("DELETE", {})]
    )
    def test_another_persons_event_is_404_and_untouched(
        self, client, yo, colega, ajeno: FakeOdoo, metodo: str, kwargs: dict
    ) -> None:
        respuesta = _llamar(client, metodo, yo, "/eventos/7", **kwargs)

        assert respuesta.status_code == 404
        assert "Visita" not in respuesta.text and "Oficina" not in respuesta.text
        assert ajeno.de("calendar.event", "write") == [] and ajeno.de("calendar.event", "unlink") == []

    def test_an_event_i_only_attend_can_be_changed_when_the_organizer_allows(
        self, client, yo, colega, odoo: FakeOdoo
    ) -> None:
        odoo.resultados[("calendar.attendee", "search_read")] = ASISTENTE_AJENO + [
            {"id": 302, "partner_id": [141, "Yo"], "state": "accepted"}
        ]
        odoo.resultados[("calendar.event", "read")] = [
            {**AJENO, "attendee_ids": [301, 302], "pricing_edicion": "invitados"}
        ]

        assert _llamar(client, "PATCH", yo, "/eventos/7", json={"nombre": "x"}).status_code == 200
        assert len(odoo.de("calendar.event", "write")) == 1

    def test_with_ver_equipo_someone_elses_event_is_still_the_organizers_to_edit(
        self, client, yo, colega, rol_ventas, grant_permiso, ajeno: FakeOdoo
    ) -> None:
        grant_permiso(rol_ventas, "odoo.ver_equipo")

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"nombre": "x"})

        assert respuesta.status_code == 403
        assert ajeno.de("calendar.event", "write") == []


class TestValidacion:
    """gbs pre-review nits: bounds the backend enforces before any Odoo call."""

    @pytest.mark.parametrize(
        ("metodo", "ruta", "kwargs"),
        [
            ("GET", "/eventos", {"params": {**RANGO, "cust_id": 0}}),
            ("POST", "/eventos", {"json": {**EVENTO_NUEVO, "cust_id": 0}}),
            ("PATCH", "/eventos/7", {"json": {"cust_id": -1}}),
            ("POST", "/eventos", {"json": {**EVENTO_NUEVO, "fin": EVENTO_NUEVO["inicio"]}}),
            ("PATCH", "/eventos/7", {"json": {"inicio": "2026-12-02T11:00:00Z", "fin": "2026-12-02T10:00:00Z"}}),
            ("POST", "/eventos", {"json": {**EVENTO_NUEVO, "invitados": list(range(1, 102))}}),
        ],
    )
    def test_bad_input_is_422_before_odoo(self, client, yo, odoo: FakeOdoo, metodo: str, ruta: str, kwargs: dict):
        respuesta = _llamar(client, metodo, yo, ruta, **kwargs)

        assert respuesta.status_code == 422
        assert "no tienen cuenta" not in respuesta.text  # refused by the bound itself, not by the twin lookup
        assert odoo.llamadas == []


class TestErrores:
    @pytest.mark.parametrize(
        ("nombre", "estado", "mensaje"),
        [
            ("odoo.exceptions.AccessError", 403, "No tenés permiso en Odoo para eso."),
            ("odoo.exceptions.MissingError", 404, "No existe en Odoo o no lo podés ver."),
            ("odoo.exceptions.ValidationError", 422, "La fecha de fin es anterior al inicio"),
            ("odoo.exceptions.UserError", 422, "La fecha de fin es anterior al inicio"),
            ("odoo.exceptions.AccessDenied", 503, "Odoo rechazó tu clave; pedí que la renueven."),
            ("builtins.KeyError", 503, "Odoo devolvió un error, probá en un rato."),
        ],
    )
    @pytest.mark.parametrize(("metodo", "ruta", "kwargs"), ENDPOINTS)
    def test_odoo_errors_map_to_http(
        self,
        client,
        yo,
        odoo: FakeOdoo,
        nombre: str,
        estado: int,
        mensaje: str,
        metodo: str,
        ruta: str,
        kwargs: dict,
    ) -> None:
        odoo.error = (nombre, mensaje if estado == 422 else "x")

        respuesta = _llamar(client, metodo, yo, ruta, **kwargs)

        assert respuesta.status_code == estado
        assert respuesta.json()["error"]["message"] == mensaje

    @pytest.mark.parametrize(("metodo", "ruta", "kwargs"), ENDPOINTS)
    def test_losing_access_mid_request_is_403_not_500(
        self,
        client,
        yo,
        odoo: FakeOdoo,
        monkeypatch: pytest.MonkeyPatch,
        metodo: str,
        ruta: str,
        kwargs: dict,
    ) -> None:
        from app.services.odoo import credenciales

        def sin_clave(self: Any, *args: Any, **kw: Any) -> Any:
            raise credenciales.SinCredencialOdoo("no Odoo key")  # e.g. a key re-issue disabled the user meanwhile

        monkeypatch.setattr(credenciales.OdooCliente, "call", sin_clave)

        respuesta = _llamar(client, metodo, yo, ruta, **kwargs)

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["message"] == "No tenés una clave de Odoo activa."

    def test_odoo_down_is_503(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.http_status = 502

        respuesta = _llamar(client, "GET", yo, "/eventos", params=RANGO)

        assert respuesta.status_code == 503
        assert respuesta.json()["error"]["message"] == "Odoo no responde, probá en un rato."


class TestSinClaveEnRespuestasNiLogs:
    def test_no_response_and_no_log_record_carries_a_key(
        self, client, yo, colega, odoo: FakeOdoo, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        textos: list[str] = []
        responder: list[Callable[[], None]] = [
            lambda: None,
            lambda: setattr(odoo, "error", ("odoo.exceptions.ValidationError", f"echo {KEY_A}")),
            lambda: setattr(odoo, "error", ("odoo.exceptions.AccessDenied", "Access Denied")),
            lambda: setattr(odoo, "http_status", 500),
        ]
        for preparar in responder:
            preparar()
            for metodo, ruta, kwargs in ENDPOINTS:
                textos.append(_llamar(client, metodo, yo, ruta, **kwargs).text)

        textos += [r.getMessage() for r in caplog.records] + [str(r.args) for r in caplog.records]
        assert odoo.llamadas
        assert all(KEY_A not in t and KEY_B not in t for t in textos)


# An event colega (uid 42, partner 142) organizes and yo (partner 141) attends.
DE_COLEGA = {**EVENTO, "user_id": [42, "Colega"], "attendee_ids": [301, 302]}
ASISTENTES_DE_COLEGA = [
    {"id": 301, "partner_id": [142, "Colega"], "state": "accepted"},
    {"id": 302, "partner_id": [141, "Yo"], "state": "needsAction"},
]


class TestQuienEdita:
    """Owner 10/12: the organizer chooses whether attendees may edit (`invitados_editan`, Odoo `pricing_edicion`);
    only the organizer deletes or changes that choice. Enforced by Pricing's API; Odoo keeps its native rules."""

    @pytest.fixture
    def de_colega(self, odoo: FakeOdoo) -> Callable[[Optional[str]], FakeOdoo]:
        def preparar(edicion: Optional[str]) -> FakeOdoo:
            evento = {**DE_COLEGA, "pricing_edicion": edicion or False}
            odoo.resultados[("calendar.event", "read")] = [evento]
            odoo.resultados[("calendar.event", "search_read")] = [evento]
            odoo.resultados[("calendar.attendee", "search_read")] = ASISTENTES_DE_COLEGA
            return odoo

        return preparar

    @pytest.mark.parametrize(("pedido", "edicion"), [({}, "organizador"), ({"invitados_editan": True}, "invitados")])
    def test_create_marks_who_may_edit_default_only_the_organizer(
        self, client, yo, odoo: FakeOdoo, pedido: dict, edicion: str
    ) -> None:
        assert _llamar(client, "POST", yo, "/eventos", json={**EVENTO_NUEVO, **pedido}).status_code == 201

        assert odoo.de("calendar.event", "create")[0][4][0]["pricing_edicion"] == edicion

    @pytest.mark.parametrize(
        ("edicion", "invitados_editan", "puede_editar"),
        [("organizador", False, False), ("invitados", True, True), (None, False, False)],
    )
    def test_an_attendee_may_edit_only_when_the_organizer_allows_and_never_deletes(
        self, client, yo, colega, de_colega, edicion: Optional[str], invitados_editan: bool, puede_editar: bool
    ) -> None:
        de_colega(edicion)

        fila = _llamar(client, "GET", yo, "/eventos", params=RANGO).json()[0]

        assert (fila["invitados_editan"], fila["puede_editar"], fila["puede_borrar"]) == (
            invitados_editan,
            puede_editar,
            False,
        )

    def test_the_organizer_may_edit_and_delete(self, client, yo, odoo: FakeOdoo) -> None:
        fila = _llamar(client, "GET", yo, "/eventos", params=RANGO).json()[0]

        assert (fila["puede_editar"], fila["puede_borrar"]) == (True, True)

    def test_the_organizer_lets_attendees_edit(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados_editan": True})

        assert respuesta.status_code == 200
        assert odoo.de("calendar.event", "write")[0][4] == [[7], {"pricing_edicion": "invitados"}]

    def test_an_attendee_cannot_delete_an_event_made_in_odoo(self, client, yo, colega, de_colega) -> None:
        # pricing_edicion empty: Odoo's own rules would let any employee delete it; Pricing keeps DELETE organizer-only
        odoo = de_colega(None)

        respuesta = _llamar(client, "DELETE", yo, "/eventos/7")

        assert respuesta.status_code == 403
        assert "organizador" in respuesta.json()["error"]["message"]
        assert odoo.de("calendar.event", "unlink") == []

    @pytest.mark.parametrize("equipo", [False, True])
    def test_an_attendee_cannot_change_who_edits_or_delete_even_with_ver_equipo(
        self, client, yo, colega, rol_ventas, grant_permiso, de_colega, equipo: bool
    ) -> None:
        if equipo:
            grant_permiso(rol_ventas, "odoo.ver_equipo")
        odoo = de_colega("invitados")

        cambio = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados_editan": False})
        borrado = _llamar(client, "DELETE", yo, "/eventos/7")

        for respuesta in (cambio, borrado):
            assert respuesta.status_code == 403
            assert "organizador" in respuesta.json()["error"]["message"]
        assert odoo.de("calendar.event", "write") == [] and odoo.de("calendar.event", "unlink") == []

    @pytest.mark.parametrize("lista", ["vacia", "con_el_organizador"])
    def test_an_attendee_allowed_to_edit_changes_who_attends_and_the_organizer_always_stays(
        self, client, yo, colega, de_colega, lista: str
    ) -> None:
        odoo = de_colega("invitados")
        odoo.resultados[("res.users", "read")] = [{"id": 42, "partner_id": [142, "Colega"]}]
        invitados = [] if lista == "vacia" else [colega.id]

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": invitados})

        assert respuesta.status_code == 200
        # the caller first (current rule), then the organizer's partner, added once
        assert odoo.de("calendar.event", "write")[0][4] == [[7], {"partner_ids": [[6, 0, [141, 142]]]}]
        assert odoo.de("res.users", "read")[0][4][0] == [42]

    def test_the_organizer_listing_himself_is_not_added_twice(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": [yo.id]})

        assert respuesta.status_code == 200
        # 141 once; 900 (Proveedor Externo, outside Pricing) stays.
        assert odoo.de("calendar.event", "write")[0][4] == [[7], {"partner_ids": [[6, 0, [141, 900]]]}]
        assert odoo.de("res.users", "read") == []

    def test_an_attendee_allowed_to_edit_keeps_the_guests_outside_pricing(self, client, yo, colega, de_colega) -> None:
        odoo = de_colega("invitados")
        odoo.resultados[("calendar.event", "read")] = [
            {**DE_COLEGA, "pricing_edicion": "invitados", "attendee_ids": [301, 302, 303]}
        ]
        odoo.resultados[("calendar.attendee", "search_read")] = ASISTENTES_DE_COLEGA + [
            {"id": 303, "partner_id": [900, "Proveedor Externo"], "state": "needsAction"}
        ]
        odoo.resultados[("res.users", "read")] = [{"id": 42, "partner_id": [142, "Colega"]}]

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": []})

        assert respuesta.status_code == 200
        assert odoo.de("calendar.event", "write")[0][4] == [[7], {"partner_ids": [[6, 0, [141, 142, 900]]]}]
        assert odoo.de("calendar.attendee", "search_read")[0][4] == [[["id", "in", [301, 302, 303]]]]

    def test_an_attendee_without_permission_cannot_change_who_attends(self, client, yo, colega, de_colega) -> None:
        odoo = de_colega("organizador")

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": []})

        assert respuesta.status_code == 403
        assert odoo.de("calendar.event", "write") == []

    @pytest.mark.parametrize("usuarios", [[], [{"id": 42, "partner_id": False}]], ids=["hidden", "partner_false"])
    def test_an_organizer_whose_partner_odoo_hides_is_never_dropped(
        self, client, yo, colega, de_colega, usuarios: list
    ) -> None:
        odoo = de_colega("invitados")
        odoo.resultados[("res.users", "read")] = usuarios

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": []})

        assert respuesta.status_code == 422
        assert "organizador" in respuesta.json()["error"]["message"]
        assert odoo.de("calendar.event", "write") == []

    def test_with_team_view_an_attendee_allowed_to_edit_changes_who_attends_and_keeps_the_organizer(
        self, client, yo, colega, rol_ventas, grant_permiso, de_colega
    ) -> None:
        grant_permiso(rol_ventas, "odoo.ver_equipo")
        odoo = de_colega("invitados")
        odoo.resultados[("res.users", "read")] = [{"id": 42, "partner_id": [142, "Colega"]}]

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": []})

        assert respuesta.status_code == 200
        assert odoo.de("calendar.event", "write")[0][4] == [[7], {"partner_ids": [[6, 0, [141, 142]]]}]

    def test_the_organizer_comes_from_the_event_already_read(self, client, yo, colega, de_colega) -> None:
        odoo = de_colega("invitados")
        odoo.resultados[("res.users", "read")] = [{"id": 42, "partner_id": [142, "Colega"]}]

        assert _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados": []}).status_code == 200

        # one read to check who may edit, one to answer with the saved event; no extra read for the organizer
        assert len(odoo.de("calendar.event", "read")) == 2

    def test_an_attendee_allowed_to_edit_cannot_resend_the_choice_or_delete(
        self, client, yo, colega, de_colega
    ) -> None:
        # even re-sending the value the event already has is the organizer's alone
        odoo = de_colega("invitados")

        cambio = _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados_editan": True})
        borrado = _llamar(client, "DELETE", yo, "/eventos/7")

        for respuesta in (cambio, borrado):
            assert respuesta.status_code == 403
            assert "organizador" in respuesta.json()["error"]["message"]
        assert odoo.de("calendar.event", "write") == [] and odoo.de("calendar.event", "unlink") == []

    @pytest.mark.parametrize("edicion", ["organizador", None])
    def test_pricing_refuses_an_attendee_edit_the_organizer_did_not_allow(
        self, client, yo, colega, de_colega, edicion: Optional[str]
    ) -> None:
        # owner 10/12: Odoo keeps its native rules (any employee may edit there); the choice is enforced by Pricing
        odoo = de_colega(edicion)

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7", json={"nombre": "x"})

        assert respuesta.status_code == 403
        assert "organizador" in respuesta.json()["error"]["message"]
        assert odoo.de("calendar.event", "write") == []

    def test_an_attendee_edits_when_the_organizer_allows(self, client, yo, colega, de_colega) -> None:
        odoo = de_colega("invitados")

        assert _llamar(client, "PATCH", yo, "/eventos/7", json={"nombre": "x"}).status_code == 200
        assert odoo.de("calendar.event", "write")[0][4] == [[7], {"name": "x"}]

    def test_invitados_editan_cannot_be_null(self, client, yo, odoo: FakeOdoo) -> None:
        assert _llamar(client, "PATCH", yo, "/eventos/7", json={"invitados_editan": None}).status_code == 422
        assert odoo.llamadas == []


class TestResponder:
    """The person answers an invitation: Odoo's own `calendar.attendee` actions on HIS attendee row, with his key."""

    @pytest.mark.parametrize(
        ("estado", "metodo"),
        [("accepted", "do_accept"), ("declined", "do_decline"), ("tentative", "do_tentative")],
    )
    def test_answers_with_odoo_own_action_on_my_attendee_row(
        self, client, yo, colega, odoo: FakeOdoo, estado: str, metodo: str
    ) -> None:
        odoo.resultados[("calendar.event", "read")] = [DE_COLEGA]
        odoo.resultados[("calendar.attendee", "search_read")] = ASISTENTES_DE_COLEGA

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7/respuesta", json={"estado": estado})

        assert respuesta.status_code == 200
        assert respuesta.json()["id"] == 7
        uid, key, _model, _metodo, args, _kwargs = odoo.de("calendar.attendee", "search")[0]
        assert (uid, key) == (41, KEY_A)
        assert args == [[["event_id", "=", 7], ["partner_id", "=", 141]]]
        llamada = odoo.de("calendar.attendee", metodo)
        assert len(llamada) == 1 and llamada[0][:2] == (41, KEY_A) and llamada[0][4] == [[302]]
        assert odoo.de("calendar.event", "write") == []

    def test_not_an_attendee_is_404_and_nothing_is_answered(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("calendar.attendee", "search")] = []

        respuesta = _llamar(client, "PATCH", yo, "/eventos/7/respuesta", json={"estado": "accepted"})

        assert respuesta.status_code == 404
        assert not any(c[3].startswith("do_") for c in odoo.llamadas)

    @pytest.mark.parametrize(
        "cuerpo", [{"estado": "needsAction"}, {"estado": None}, {}, {"estado": "accepted", "x": 1}]
    )
    def test_only_accepted_declined_or_tentative(self, client, yo, odoo: FakeOdoo, cuerpo: dict) -> None:
        assert _llamar(client, "PATCH", yo, "/eventos/7/respuesta", json=cuerpo).status_code == 422
        assert odoo.llamadas == []


class TestPersonas:
    """`GET /personas`: who the attendee and team pickers offer. The frontend called a route that did not exist
    (`/odoo/personas`, 404), so the pickers were empty and nobody could be invited."""

    def test_only_other_active_users_with_a_live_twin_by_name_without_keys_or_emails(
        self, client, db, yo, colega, rol_ventas, odoo: FakeOdoo
    ) -> None:
        berta = _usuario(db, rol_ventas, "berta")
        guardar_credencial(db, berta.id, 43, KEY_B, VENCE, odoo_partner_id=143)
        sin_partner = _usuario(db, rol_ventas, "sinpartner")
        guardar_credencial(db, sin_partner.id, 44, KEY_B, VENCE)
        revocado = _usuario(db, rol_ventas, "revocado")
        guardar_credencial(db, revocado.id, 45, KEY_B, VENCE, odoo_partner_id=145)
        revocar_credencial(db, revocado.id)
        inactivo = _usuario(db, rol_ventas, "inactivo")
        guardar_credencial(db, inactivo.id, 46, KEY_B, VENCE, odoo_partner_id=146)
        inactivo.activo = False
        _usuario(db, rol_ventas, "singemelo")
        db.commit()

        respuesta = _llamar(client, "GET", yo, "/personas")

        assert respuesta.status_code == 200
        assert respuesta.json() == [
            {"usuario_id": berta.id, "nombre": "berta"},
            {"usuario_id": colega.id, "nombre": "colega"},
        ]
        assert odoo.llamadas == []

    def test_403_without_the_permission(self, client, db, active_user, colega, odoo: FakeOdoo) -> None:
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
        db.commit()

        respuesta = _llamar(client, "GET", active_user, "/personas")

        assert respuesta.status_code == 403
        assert PERMISO_USAR in respuesta.text
