"""`/api/odoo/tareas` (study §8.4, tests §8.5): a tasks proxy acting in Odoo with each user's OWN key.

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
BASE = "/api/odoo/tareas"
CAMPOS = [
    "name",
    "project_id",
    "stage_id",
    "user_ids",
    "date_deadline",
    "priority",
    "state",
    "tag_ids",
    "description",
    "sequence",
]
VINCULO = ["pricing_cust_id", "pricing_ref"]
CERRADAS = ["1_done", "1_canceled"]
TAREA = {
    "id": 9,
    "name": "Cotizar",
    "project_id": [3, "Ventas"],
    "stage_id": [11, "Nueva"],
    "user_ids": [41, 77],
    "date_deadline": "2020-12-05 15:00:00",
    "priority": "1",
    "state": "01_in_progress",
    "tag_ids": [5],
    "description": "<p>Llamar<br>al cliente &amp; cotizar</p>",
    "sequence": 10,
}
ETAPAS = [
    {"id": 11, "name": "Nueva", "fold": False, "sequence": 1},
    {"id": 12, "name": "Hecho", "fold": True, "sequence": 9},
]

Llamada = tuple[int, str, str, str, list, dict]


class FakeOdoo:
    """Answers `/jsonrpc` per (model, method) and records every call."""

    def __init__(self) -> None:
        self.llamadas: list[Llamada] = []
        self.resultados: dict[tuple[str, str], Any] = {
            ("project.project", "search_read"): [{"id": 3, "name": "Ventas"}, {"id": 4, "name": "Soporte"}],
            ("project.task", "read_group"): [{"project_id": [3, "Ventas"], "__count": 2}],
            ("project.task.type", "search_read"): ETAPAS,
            ("project.task.type", "search"): [11],
            ("project.task", "search_read"): [TAREA],
            ("project.task", "read"): [TAREA],
            ("project.task", "create"): 9,
            ("project.task", "write"): True,
            ("project.tags", "read"): [{"id": 5, "name": "Urgente"}],
            ("res.users", "read"): [{"id": 77, "name": "Externo"}],
        }
        self.error: Optional[tuple[str, str]] = None
        # per-call error: (model, method, args) -> (name, message) to fail only that call
        self.error_si: Optional[Callable[[str, str, list], Optional[tuple[str, str]]]] = None
        self.http_status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        _db, uid, key, model, method, args, kwargs = payload["params"]["args"]
        self.llamadas.append((uid, key, model, method, args, kwargs))
        if self.http_status != 200:
            return httpx.Response(self.http_status, text="down")
        error = self.error_si(model, method, args) if self.error_si is not None else None
        if self.error is not None or error is not None:
            nombre, mensaje = error or self.error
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
    ("GET", "/proyectos", {}),
    ("GET", "/proyectos/3/tablero", {}),
    ("GET", "/mias", {}),
    ("POST", "", {"json": {"proyecto_id": 3, "nombre": "x"}}),
    ("PATCH", "/9", {"json": {"nombre": "y"}}),
    ("POST", "/9/mover", {"json": {"etapa_id": 11}}),
    ("GET", "/9", {}),
]


class TestAcceso:
    @pytest.mark.parametrize(("metodo", "ruta", "kwargs"), ENDPOINTS)
    def test_every_endpoint_is_403_without_the_permission(
        self, client, db, active_user, odoo: FakeOdoo, metodo: str, ruta: str, kwargs: dict
    ) -> None:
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

        respuesta = _llamar(client, metodo, active_user, ruta, **kwargs)

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["message"] == "No tenés una clave de Odoo activa."
        assert odoo.llamadas == []

    def test_two_users_with_keys_each_act_with_only_their_own_uid_and_key(
        self, client, yo, colega, odoo: FakeOdoo
    ) -> None:
        assert _llamar(client, "GET", yo, "/mias").status_code == 200
        llamadas_yo = list(odoo.llamadas)
        odoo.llamadas.clear()

        assert _llamar(client, "GET", colega, "/mias").status_code == 200

        assert {(c[0], c[1]) for c in llamadas_yo} == {(41, KEY_A)}
        assert {(c[0], c[1]) for c in odoo.llamadas} == {(42, KEY_B)}
        assert odoo.de("project.task", "search_read")[0][4][0][0] == ["user_ids", "in", [42]]

    def test_no_query_or_body_parameter_can_name_whose_key_is_used(self, client, yo, colega, odoo: FakeOdoo) -> None:
        assert _llamar(client, "GET", yo, "/mias", params={"usuario_id": colega.id, "uid": 42}).status_code == 200
        cuerpo = {"proyecto_id": 3, "nombre": "x", "usuario_id": colega.id}
        assert _llamar(client, "POST", yo, "", json=cuerpo).status_code == 422
        assert {(c[0], c[1]) for c in odoo.llamadas} == {(41, KEY_A)}


class TestLeer:
    def test_projects_with_my_open_task_count(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/proyectos")

        assert respuesta.status_code == 200
        assert odoo.llamadas == [
            (
                41,
                KEY_A,
                "project.project",
                "search_read",
                [[["active", "=", True]]],
                {"fields": ["name"], "order": "sequence, name", "limit": 500},
            ),
            (
                41,
                KEY_A,
                "project.task",
                "read_group",
                [[["user_ids", "in", [41]], ["state", "not in", CERRADAS]], ["project_id"], ["project_id"]],
                {"lazy": False},
            ),
        ]
        assert respuesta.json() == [
            {"id": 3, "nombre": "Ventas", "mis_abiertas": 2},
            {"id": 4, "nombre": "Soporte", "mis_abiertas": 0},
        ]

    def test_board_skips_tasks_in_folded_stages_by_default(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/proyectos/3/tablero")

        assert respuesta.status_code == 200
        assert odoo.de("project.task.type", "search_read") == [
            (
                41,
                KEY_A,
                "project.task.type",
                "search_read",
                [[["project_ids", "in", 3]]],
                {"fields": ["name", "fold", "sequence"], "order": "sequence, id"},
            )
        ]
        assert odoo.de("project.task", "search_read") == [
            (
                41,
                KEY_A,
                "project.task",
                "search_read",
                [[["project_id", "=", 3], ["stage_id", "not in", [12]]]],
                {"fields": CAMPOS, "order": "sequence, id", "limit": 500},
            )
        ]
        cuerpo = respuesta.json()
        assert cuerpo["etapas"] == [
            {"id": 11, "nombre": "Nueva", "plegada": False},
            {"id": 12, "nombre": "Hecho", "plegada": True},
        ]
        assert [t["id"] for t in cuerpo["tareas"]] == [9]

    def test_board_with_plegadas_loads_every_task_of_the_project(self, client, yo, odoo: FakeOdoo) -> None:
        assert _llamar(client, "GET", yo, "/proyectos/3/tablero", params={"plegadas": 1}).status_code == 200

        assert odoo.de("project.task", "search_read")[0][4] == [[["project_id", "=", 3]]]

    def test_my_tasks_domain_order_and_the_full_row(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/mias")

        assert respuesta.status_code == 200
        assert odoo.llamadas == [
            (
                41,
                KEY_A,
                "project.task",
                "search_read",
                [[["user_ids", "in", [41]], ["state", "not in", CERRADAS]]],
                {"fields": CAMPOS, "order": "date_deadline asc, id asc", "limit": 500},
            ),
            (41, KEY_A, "project.tags", "read", [[5]], {"fields": ["name"]}),
            (41, KEY_A, "res.users", "read", [[77]], {"fields": ["name"]}),
        ]
        assert respuesta.json() == [
            {
                "id": 9,
                "nombre": "Cotizar",
                "proyecto": {"id": 3, "nombre": "Ventas"},
                "etapa_id": 11,
                "asignados": [{"usuario_id": yo.id, "nombre": None}, {"usuario_id": None, "nombre": "Externo"}],
                "vence": "2020-12-05T15:00:00Z",
                "vencida": True,
                "prioridad": 1,
                "estado": "01_in_progress",
                "etiquetas": ["Urgente"],
                "descripcion": "Llamar\nal cliente & cotizar",
                "cust_id": None,
                "ref": None,
                "orden": 10,
            }
        ]

    def test_a_revoked_twin_is_shown_with_odoos_name_not_as_the_pricing_user(
        self, client, db, yo, colega, odoo: FakeOdoo
    ) -> None:
        revocar_credencial(db, colega.id)
        db.commit()
        odoo.resultados[("project.task", "search_read")] = [{**TAREA, "user_ids": [42], "tag_ids": []}]
        odoo.resultados[("res.users", "read")] = [{"id": 42, "name": "Colega en Odoo"}]

        fila = _llamar(client, "GET", yo, "/mias").json()[0]

        assert fila["asignados"] == [{"usuario_id": None, "nombre": "Colega en Odoo"}]
        assert odoo.de("res.users", "read") == [(41, KEY_A, "res.users", "read", [[42]], {"fields": ["name"]})]

    def test_cust_id_without_clientes_ver_is_403_and_odoo_is_not_called(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/mias", params={"cust_id": 555})

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["message"] == "Permiso requerido: clientes.ver"
        assert odoo.llamadas == []

    def test_writing_a_customer_link_without_clientes_ver_is_403_and_odoo_is_not_called(
        self, client, yo, odoo: FakeOdoo
    ) -> None:
        casos = [
            ("POST", "", {"proyecto_id": 3, "nombre": "x", "cust_id": 555}),
            ("POST", "", {"proyecto_id": 3, "nombre": "x", "ref": "P-1"}),
            ("POST", "", {"proyecto_id": 3, "nombre": "x", "cust_id": None}),
            ("POST", "", {"proyecto_id": 3, "nombre": "x", "ref": None}),
            ("PATCH", "/9", {"cust_id": 555}),
            ("PATCH", "/9", {"ref": "P-1"}),
            ("PATCH", "/9", {"cust_id": None}),
        ]
        for metodo, ruta, cuerpo in casos:
            respuesta = _llamar(client, metodo, yo, ruta, json=cuerpo)

            assert respuesta.status_code == 403, (metodo, cuerpo)
            assert respuesta.json()["error"]["message"] == "Permiso requerido: clientes.ver"
        assert odoo.llamadas == []

    def test_writing_without_a_customer_link_needs_only_the_odoo_permission(self, client, yo, odoo: FakeOdoo) -> None:
        assert _llamar(client, "POST", yo, "", json={"proyecto_id": 3, "nombre": "x"}).status_code == 201
        assert _llamar(client, "PATCH", yo, "/9", json={"nombre": "y"}).status_code == 200

    def test_without_cust_id_my_tasks_need_only_the_odoo_permission(self, client, yo, odoo: FakeOdoo) -> None:
        assert _llamar(client, "GET", yo, "/mias").status_code == 200

    def test_cust_id_filters_and_reads_the_link_fields(
        self, client, yo, rol_ventas, grant_permiso, odoo: FakeOdoo
    ) -> None:
        grant_permiso(rol_ventas, "clientes.ver")
        odoo.resultados[("project.task", "search_read")] = [{**TAREA, "pricing_cust_id": 555, "pricing_ref": "P-1"}]

        respuesta = _llamar(client, "GET", yo, "/mias", params={"cust_id": 555})

        assert respuesta.status_code == 200
        _, _, _, _, args, kwargs = odoo.de("project.task", "search_read")[0]
        assert args[0][-1] == ["pricing_cust_id", "=", 555]
        assert kwargs["fields"] == CAMPOS + VINCULO
        assert (respuesta.json()[0]["cust_id"], respuesta.json()[0]["ref"]) == (555, "P-1")

    def test_without_cust_id_the_link_fields_are_never_named(self, client, yo, odoo: FakeOdoo) -> None:
        for _metodo, ruta, kwargs in ENDPOINTS:
            _llamar(client, _metodo, yo, ruta, **kwargs)

        assert odoo.llamadas
        assert "pricing" not in json.dumps([c[4:] for c in odoo.llamadas])


class TestObtener:
    """`GET /{id}` (study §9.5): one task's §8.4 row, for a bell notice's link."""

    def test_one_task_by_id_reads_only_that_task_and_returns_its_row(self, client, yo, odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "GET", yo, "/9")

        assert respuesta.status_code == 200
        assert odoo.de("project.task", "search_read") == [
            (41, KEY_A, "project.task", "search_read", [[["id", "=", 9]]], {"fields": CAMPOS, "limit": 1})
        ]
        fila = respuesta.json()
        assert (fila["id"], fila["nombre"], fila["etapa_id"], fila["proyecto"]) == (
            9,
            "Cotizar",
            11,
            {"id": 3, "nombre": "Ventas"},
        )
        assert fila["asignados"] == [{"usuario_id": yo.id, "nombre": None}, {"usuario_id": None, "nombre": "Externo"}]

    def test_a_task_gone_or_not_visible_is_404(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("project.task", "search_read")] = []

        respuesta = _llamar(client, "GET", yo, "/9")

        assert respuesta.status_code == 404
        assert respuesta.json()["error"]["message"] == "No existe en Odoo o no lo podés ver."


class TestEscribir:
    def test_create_defaults_to_the_first_stage_and_maps_assignees_to_twin_uids(
        self, client, yo, colega, odoo: FakeOdoo
    ) -> None:
        cuerpo = {
            "proyecto_id": 3,
            "nombre": "Llamar",
            "asignados": [colega.id, yo.id],
            "vence": "2026-12-20T18:00:00-03:00",
            "prioridad": 1,
            "descripcion": "Traer <lista>\n& precios",
        }

        respuesta = _llamar(client, "POST", yo, "", json=cuerpo)

        assert respuesta.status_code == 201
        assert odoo.de("project.task.type", "search") == [
            (
                41,
                KEY_A,
                "project.task.type",
                "search",
                [[["project_ids", "in", 3]]],
                {"limit": 1, "order": "sequence, id"},
            )
        ]
        assert odoo.de("project.task", "create") == [
            (
                41,
                KEY_A,
                "project.task",
                "create",
                [
                    {
                        "project_id": 3,
                        "name": "Llamar",
                        "stage_id": 11,
                        "user_ids": [[6, 0, [42, 41]]],
                        "date_deadline": "2026-12-20 21:00:00",
                        "priority": "1",
                        "description": "Traer &lt;lista&gt;<br>&amp; precios",
                    }
                ],
                {},
            )
        ]
        assert odoo.de("project.task", "read") == [(41, KEY_A, "project.task", "read", [[9]], {"fields": CAMPOS})]
        assert respuesta.json()["id"] == 9

    def test_create_with_a_stage_and_link_fields_skips_the_stage_lookup(
        self, client, yo, rol_ventas, grant_permiso, odoo: FakeOdoo
    ) -> None:
        grant_permiso(rol_ventas, "clientes.ver")
        cuerpo = {"proyecto_id": 3, "nombre": "x", "etapa_id": 12, "cust_id": 555, "ref": "P-1"}

        assert _llamar(client, "POST", yo, "", json=cuerpo).status_code == 201

        assert odoo.de("project.task.type", "search") == []
        assert odoo.de("project.task", "create")[0][4][0] == {
            "project_id": 3,
            "name": "x",
            "stage_id": 12,
            "user_ids": [[6, 0, []]],
            "pricing_cust_id": 555,
            "pricing_ref": "P-1",
        }
        assert odoo.de("project.task", "read")[0][5] == {"fields": CAMPOS + VINCULO}

    def test_assignees_without_a_live_twin_are_422_naming_them(self, client, db, yo, colega, odoo: FakeOdoo) -> None:
        revocar_credencial(db, colega.id)
        db.commit()

        cuerpo = {"proyecto_id": 3, "nombre": "x", "asignados": [colega.id, 9001]}

        respuesta = _llamar(client, "POST", yo, "", json=cuerpo)

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == f"Estos usuarios no tienen cuenta en Odoo: {colega.id}, 9001."
        assert odoo.llamadas == []

    def test_patch_writes_only_the_fields_sent(self, client, yo, odoo: FakeOdoo) -> None:
        cuerpo = {"prioridad": 0, "vence": None, "descripcion": None, "asignados": []}

        respuesta = _llamar(client, "PATCH", yo, "/9", json=cuerpo)

        assert respuesta.status_code == 200
        assert odoo.de("project.task", "write") == [
            (
                41,
                KEY_A,
                "project.task",
                "write",
                [[9], {"user_ids": [[6, 0, []]], "date_deadline": False, "priority": "0", "description": False}],
                {},
            )
        ]
        assert respuesta.json()["nombre"] == "Cotizar"

    def test_ids_below_one_and_too_many_assignees_are_422_without_calling_odoo(
        self, client, yo, odoo: FakeOdoo
    ) -> None:
        demasiados = list(range(1, 22))
        casos: list[tuple[str, str, dict]] = [
            ("GET", "/mias", {"params": {"cust_id": 0}}),
            ("POST", "", {"json": {"proyecto_id": 3, "nombre": "x", "cust_id": 0}}),
            ("POST", "", {"json": {"proyecto_id": 3, "nombre": "x", "asignados": [0]}}),
            ("POST", "", {"json": {"proyecto_id": 3, "nombre": "x", "asignados": demasiados}}),
            ("PATCH", "/9", {"json": {"cust_id": -1}}),
            ("PATCH", "/9", {"json": {"asignados": [-1]}}),
            ("PATCH", "/9", {"json": {"asignados": demasiados}}),
        ]
        for metodo, ruta, kwargs in casos:
            assert _llamar(client, metodo, yo, ruta, **kwargs).status_code == 422, (metodo, ruta, kwargs)
        assert odoo.llamadas == []

    def test_patch_can_still_clear_cust_id(self, client, yo, rol_ventas, grant_permiso, odoo: FakeOdoo) -> None:
        grant_permiso(rol_ventas, "clientes.ver")
        assert _llamar(client, "PATCH", yo, "/9", json={"cust_id": None}).status_code == 200

        assert odoo.de("project.task", "write")[0][4] == [[9], {"pricing_cust_id": False}]

    def test_patch_cannot_clear_the_name_stage_or_project(self, client, yo, odoo: FakeOdoo) -> None:
        for cuerpo in ({"nombre": None}, {"nombre": ""}, {"etapa_id": None}, {"proyecto_id": None}, {"prioridad": 2}):
            assert _llamar(client, "PATCH", yo, "/9", json=cuerpo).status_code == 422, cuerpo
        assert odoo.llamadas == []


def _tarjetas(*pares: tuple[int, int]) -> list[dict]:
    return [{"id": i, "sequence": s} for i, s in pares]


class TestMover:
    def test_after_a_neighbour_without_collision_writes_only_the_card(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("project.task", "search_read")] = _tarjetas((20, 5), (21, 10))

        respuesta = _llamar(client, "POST", yo, "/9/mover", json={"etapa_id": 11, "despues_de_id": 20})

        assert respuesta.status_code == 200
        assert odoo.llamadas[:3] == [
            (41, KEY_A, "project.task", "read", [[9]], {"fields": ["project_id"]}),
            (
                41,
                KEY_A,
                "project.task.type",
                "search",
                [[["id", "=", 11], ["project_ids", "in", 3]]],
                {"limit": 1},
            ),
            (
                41,
                KEY_A,
                "project.task",
                "search_read",
                [[["project_id", "=", 3], ["stage_id", "=", 11], ["id", "!=", 9]]],
                {"fields": ["sequence"], "order": "sequence, id", "limit": 500},
            ),
        ]
        assert [c[4] for c in odoo.de("project.task", "write")] == [[[9], {"stage_id": 11, "sequence": 6}]]
        assert respuesta.json()["id"] == 9

    def test_a_collision_writes_the_card_first_then_shifts_the_later_cards(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("project.task", "search_read")] = _tarjetas((20, 5), (21, 6), (22, 6), (23, 9))

        assert _llamar(client, "POST", yo, "/9/mover", json={"etapa_id": 11, "despues_de_id": 20}).status_code == 200

        assert [c[4] for c in odoo.de("project.task", "write")] == [
            [[9], {"stage_id": 11, "sequence": 6}],
            [[21, 22], {"sequence": 7}],
            [[23], {"sequence": 10}],
        ]

    def test_a_neighbour_write_refused_midway_leaves_the_card_already_moved(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("project.task", "search_read")] = _tarjetas((20, 5), (21, 6), (22, 6), (23, 9))
        odoo.error_si = lambda modelo, metodo, args: (
            ("odoo.exceptions.AccessError", "x") if metodo == "write" and args[0] == [21, 22] else None
        )

        respuesta = _llamar(client, "POST", yo, "/9/mover", json={"etapa_id": 11, "despues_de_id": 20})

        assert respuesta.status_code == 403
        assert [c[4] for c in odoo.de("project.task", "write")] == [
            [[9], {"stage_id": 11, "sequence": 6}],
            [[21, 22], {"sequence": 7}],
        ]

    def test_a_stage_of_another_project_is_422_and_nothing_is_written(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("project.task.type", "search")] = []

        respuesta = _llamar(client, "POST", yo, "/9/mover", json={"etapa_id": 99})

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == "La columna no es de este proyecto."
        assert odoo.de("project.task", "search_read") == []
        assert odoo.de("project.task", "write") == []

    def test_a_task_without_a_project_is_422_and_nothing_else_is_called(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("project.task", "read")] = [{"id": 9, "project_id": False}]

        respuesta = _llamar(client, "POST", yo, "/9/mover", json={"etapa_id": 11})

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == "La tarea no tiene proyecto: no se puede mover de columna."
        assert odoo.llamadas == [(41, KEY_A, "project.task", "read", [[9]], {"fields": ["project_id"]})]

    def test_without_a_neighbour_the_card_goes_first(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("project.task", "search_read")] = _tarjetas((20, 5), (21, 10))

        assert _llamar(client, "POST", yo, "/9/mover", json={"etapa_id": 11}).status_code == 200

        assert [c[4] for c in odoo.de("project.task", "write")] == [[[9], {"stage_id": 11, "sequence": 4}]]

    def test_a_neighbour_outside_the_stage_is_422_and_nothing_is_written(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.resultados[("project.task", "search_read")] = _tarjetas((20, 5))

        respuesta = _llamar(client, "POST", yo, "/9/mover", json={"etapa_id": 11, "despues_de_id": 99})

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == "La tarea de referencia no está en esa columna."
        assert odoo.de("project.task", "write") == []


class TestErrores:
    @pytest.mark.parametrize(
        ("nombre", "estado", "mensaje"),
        [
            ("odoo.exceptions.AccessError", 403, "No tenés permiso en Odoo para eso."),
            ("odoo.exceptions.MissingError", 404, "No existe en Odoo o no lo podés ver."),
            ("odoo.exceptions.ValidationError", 422, "La etapa no es de este proyecto"),
            ("odoo.exceptions.UserError", 422, "La etapa no es de este proyecto"),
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

    def test_odoo_down_is_503(self, client, yo, odoo: FakeOdoo) -> None:
        odoo.http_status = 502

        respuesta = _llamar(client, "GET", yo, "/mias")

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
