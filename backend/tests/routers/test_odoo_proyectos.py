"""`/api/odoo/tareas` project administration: create projects, choose who sees them, edit their stages.

Every route needs `odoo.calendario_tareas` (the base gate) AND `odoo.proyectos`; all of it acts in Odoo with the
person's OWN key. Odoo is the fake JSON-RPC transport of `test_odoo_tareas` (no network). Every key is INVENTED.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.models.equipo import Equipo, EquipoMiembro
from app.models.usuario import Usuario
from app.services.odoo.credenciales import guardar_credencial, revocar_credencial
from app.services.odoo.sync import PERMISO_PROYECTOS
from tests.routers import test_odoo_tareas as tareas_base
from tests.routers.test_odoo_tareas import BASE, KEY_A, VENCE, FakeOdoo, _headers, _usuario

# The tasks proxy's fixtures (fake Odoo; me = uid 41 / partner 141; a colleague = uid 42 / partner 142).
odoo = tareas_base.odoo
yo = tareas_base.yo
colega = tareas_base.colega

SIN_PERMISO = "Necesitás el permiso odoo.proyectos."
ETAPAS_PROYECTO = [
    {"id": 51, "name": "Pendiente", "fold": False},
    {"id": 52, "name": "En curso", "fold": False},
    {"id": 53, "name": "Hecho", "fold": True},
]


@pytest.fixture
def gestor(yo, rol_ventas, grant_permiso) -> Usuario:
    """`yo` (uid 41, partner 141) also holding `odoo.proyectos`."""
    grant_permiso(rol_ventas, PERMISO_PROYECTOS)
    return yo


@pytest.fixture
def sin_gemelo(db, rol_ventas) -> Usuario:
    """A Pricing user with no Odoo twin."""
    usuario = _usuario(db, rol_ventas, "singemelo")
    db.commit()
    return usuario


@pytest.fixture
def proyecto_en_odoo(odoo: FakeOdoo) -> FakeOdoo:
    """Project 7 followed by me (141), the colleague (142) and an outside partner (900)."""
    odoo.resultados.update(
        {
            ("project.project", "create"): 7,
            ("project.project", "read"): [{"id": 7, "name": "Ventas", "message_partner_ids": [141, 142, 900]}],
            ("project.project", "write"): True,
            ("project.project", "message_subscribe"): True,
            ("project.project", "message_unsubscribe"): True,
            ("project.task.type", "create"): 60,
            ("project.task.type", "write"): True,
            ("project.task.type", "search_read"): ETAPAS_PROYECTO,
            ("res.partner", "read"): [{"id": 900, "name": "Proveedor Externo"}],
        }
    )
    return odoo


def _llamar(client, metodo: str, usuario: Usuario, ruta: str, **kwargs: Any) -> httpx.Response:
    return client.request(metodo, f"{BASE}{ruta}", headers=_headers(usuario), **kwargs)


def _sin(llamadas: list, *metodos: str) -> list:
    """The calls as (model, method, args, kwargs), without the read-backs named in `metodos`."""
    return [(c[2], c[3], c[4], c[5]) for c in llamadas if (c[2], c[3]) not in metodos]


RUTAS_P: list[tuple[str, str, dict]] = [
    ("GET", "/equipos", {}),
    ("POST", "/proyectos", {"json": {"nombre": "Ventas", "miembros": []}}),
    ("GET", "/proyectos/7", {}),
    ("PATCH", "/proyectos/7", {"json": {"nombre": "Otro"}}),
    ("PUT", "/proyectos/7/etapas", {"json": {"etapas": [{"id": None, "nombre": "Nueva"}]}}),
]


class TestAcceso:
    @pytest.mark.parametrize(("metodo", "ruta", "kwargs"), RUTAS_P)
    def test_every_route_is_403_without_odoo_proyectos_and_never_reaches_odoo(
        self, client, yo, odoo: FakeOdoo, metodo: str, ruta: str, kwargs: dict
    ) -> None:
        respuesta = _llamar(client, metodo, yo, ruta, **kwargs)

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["message"] == SIN_PERMISO
        assert odoo.llamadas == []

    @pytest.mark.parametrize(("metodo", "ruta", "kwargs"), RUTAS_P)
    def test_every_route_still_needs_the_base_permission(
        self, client, db, active_user, rol_ventas, grant_permiso, odoo: FakeOdoo, metodo: str, ruta: str, kwargs: dict
    ) -> None:
        grant_permiso(rol_ventas, PERMISO_PROYECTOS)
        guardar_credencial(db, active_user.id, 41, KEY_A, VENCE, odoo_partner_id=141)
        db.commit()

        respuesta = _llamar(client, metodo, active_user, ruta, **kwargs)

        assert respuesta.status_code == 403
        assert "odoo.calendario_tareas" in respuesta.text
        assert odoo.llamadas == []

    def test_the_task_routes_keep_working_without_odoo_proyectos(self, client, yo, odoo: FakeOdoo) -> None:
        assert _llamar(client, "GET", yo, "/proyectos").status_code == 200
        assert _llamar(client, "GET", yo, "/9").status_code == 200


class TestEquipos:
    def test_teams_list_only_members_with_a_live_twin(
        self, client, db, gestor, colega, sin_gemelo, rol_ventas, odoo: FakeOdoo
    ) -> None:
        revocado = _usuario(db, rol_ventas, "revocado")
        guardar_credencial(db, revocado.id, 43, "odookey-CCCC-0123456789abcdef0123456789abcdef", VENCE, 143)
        revocar_credencial(db, revocado.id)
        ventas = Equipo(nombre="Ventas", es_global=False)
        compras = Equipo(nombre="Compras", es_global=False)
        db.add_all([ventas, compras])
        db.flush()
        for equipo, usuario in ((ventas, gestor), (ventas, colega), (ventas, sin_gemelo), (compras, revocado)):
            db.add(EquipoMiembro(equipo_id=equipo.id, usuario_id=usuario.id, rol="miembro"))
        db.commit()

        respuesta = _llamar(client, "GET", gestor, "/equipos")

        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json() == [
            {"id": compras.id, "nombre": "Compras", "usuario_ids": []},
            {"id": ventas.id, "nombre": "Ventas", "usuario_ids": sorted([gestor.id, colega.id])},
        ]
        assert odoo.llamadas == []


class TestCrear:
    def test_creates_a_followers_only_project_with_three_stages_and_its_members(
        self, client, gestor, colega, proyecto_en_odoo: FakeOdoo
    ) -> None:
        respuesta = _llamar(
            client, "POST", gestor, "/proyectos", json={"nombre": "  Ventas  ", "miembros": [colega.id]}
        )

        assert respuesta.status_code == 201, respuesta.text
        assert {(c[0], c[1]) for c in proyecto_en_odoo.llamadas} == {(41, KEY_A)}
        escrituras = _sin(
            proyecto_en_odoo.llamadas,
            ("project.project", "read"),
            ("project.task.type", "search_read"),
            ("res.partner", "read"),
        )
        assert escrituras == [
            ("project.project", "create", [{"name": "Ventas", "privacy_visibility": "followers"}], {}),
            ("project.task.type", "create", [{"name": "Pendiente", "sequence": 1, "project_ids": [[4, 7]]}], {}),
            ("project.task.type", "create", [{"name": "En curso", "sequence": 2, "project_ids": [[4, 7]]}], {}),
            ("project.task.type", "create", [{"name": "Hecho", "sequence": 3, "project_ids": [[4, 7]]}], {}),
            ("project.project", "message_subscribe", [[7]], {"partner_ids": [142, 141]}),
        ]
        assert respuesta.json() == {
            "id": 7,
            "nombre": "Ventas",
            "miembros": [
                {"usuario_id": gestor.id, "nombre": gestor.nombre},
                {"usuario_id": colega.id, "nombre": colega.nombre},
                {"usuario_id": None, "nombre": "Proveedor Externo"},
            ],
            "etapas": [
                {"id": 51, "nombre": "Pendiente", "plegada": False},
                {"id": 52, "nombre": "En curso", "plegada": False},
                {"id": 53, "nombre": "Hecho", "plegada": True},
            ],
        }

    def test_a_failure_after_the_project_exists_returns_its_id_and_logs_it(
        self, client, gestor, proyecto_en_odoo: FakeOdoo, caplog
    ) -> None:
        proyecto_en_odoo.error_si = lambda model, method, args: (
            ("odoo.exceptions.AccessError", "no")
            if (model, method) == ("project.project", "message_subscribe")
            else None
        )

        with caplog.at_level("WARNING"):
            respuesta = _llamar(client, "POST", gestor, "/proyectos", json={"nombre": "Ventas", "miembros": []})

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == (
            "El proyecto se creó (n.º 7) pero no se terminó de configurar: abrilo con «Editar proyecto» y volvé a guardar."
        )
        assert "Odoo project 7 created but its setup failed" in caplog.text

    def test_the_creator_is_a_follower_even_without_members(self, client, gestor, proyecto_en_odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "POST", gestor, "/proyectos", json={"nombre": "Solo", "miembros": []})

        assert respuesta.status_code == 201, respuesta.text
        assert proyecto_en_odoo.de("project.project", "message_subscribe")[0][4:] == ([[7]], {"partner_ids": [141]})

    def test_a_member_without_an_odoo_user_is_422_before_odoo(
        self, client, gestor, sin_gemelo, proyecto_en_odoo: FakeOdoo
    ) -> None:
        respuesta = _llamar(
            client, "POST", gestor, "/proyectos", json={"nombre": "Ventas", "miembros": [sin_gemelo.id]}
        )

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == "Alguno de los miembros no tiene usuario en Odoo."
        assert proyecto_en_odoo.llamadas == []

    @pytest.mark.parametrize("nombre", ["", "   ", "x" * 121])
    def test_the_name_is_1_to_120_characters_after_trimming(
        self, client, gestor, proyecto_en_odoo: FakeOdoo, nombre: str
    ) -> None:
        respuesta = _llamar(client, "POST", gestor, "/proyectos", json={"nombre": nombre, "miembros": []})

        assert respuesta.status_code == 422
        assert proyecto_en_odoo.llamadas == []


class TestDetalle:
    def test_maps_followers_to_pricing_users_and_keeps_outside_partners_by_name(
        self, client, gestor, colega, proyecto_en_odoo: FakeOdoo
    ) -> None:
        respuesta = _llamar(client, "GET", gestor, "/proyectos/7")

        assert respuesta.status_code == 200, respuesta.text
        assert _sin(proyecto_en_odoo.llamadas) == [
            ("project.project", "read", [[7]], {"fields": ["name", "message_partner_ids"]}),
            ("res.partner", "read", [[900]], {"fields": ["name"]}),
            (
                "project.task.type",
                "search_read",
                [[["project_ids", "in", [7]]]],
                {"fields": ["name", "fold"], "order": "sequence, id"},
            ),
        ]
        assert respuesta.json()["miembros"] == [
            {"usuario_id": gestor.id, "nombre": gestor.nombre},
            {"usuario_id": colega.id, "nombre": colega.nombre},
            {"usuario_id": None, "nombre": "Proveedor Externo"},
        ]

    def test_a_missing_project_is_404(self, client, gestor, proyecto_en_odoo: FakeOdoo) -> None:
        proyecto_en_odoo.error = ("odoo.exceptions.MissingError", "Record does not exist")

        respuesta = _llamar(client, "GET", gestor, "/proyectos/7")

        assert respuesta.status_code == 404


class TestEditar:
    def test_rename_only_writes_the_name(self, client, gestor, proyecto_en_odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "PATCH", gestor, "/proyectos/7", json={"nombre": " Ventas 2 "})

        assert respuesta.status_code == 200, respuesta.text
        assert proyecto_en_odoo.de("project.project", "write")[0][4] == [[7], {"name": "Ventas 2"}]
        assert proyecto_en_odoo.de("project.project", "message_subscribe") == []
        assert proyecto_en_odoo.de("project.project", "message_unsubscribe") == []

    def test_members_replace_the_pricing_followers_keeping_me_and_outside_partners(
        self, client, db, gestor, colega, rol_ventas, proyecto_en_odoo: FakeOdoo
    ) -> None:
        nuevo = _usuario(db, rol_ventas, "nuevo")
        guardar_credencial(db, nuevo.id, 44, "odookey-DDDD-0123456789abcdef0123456789abcdef", VENCE, 144)
        db.commit()

        respuesta = _llamar(client, "PATCH", gestor, "/proyectos/7", json={"miembros": [nuevo.id]})

        assert respuesta.status_code == 200, respuesta.text
        assert proyecto_en_odoo.de("project.project", "write") == []
        assert [c[4:] for c in proyecto_en_odoo.de("project.project", "message_subscribe")] == [
            ([[7]], {"partner_ids": [144]})
        ]
        # 141 (me) and 900 (no Pricing user) stay; only the colleague goes
        assert [c[4:] for c in proyecto_en_odoo.de("project.project", "message_unsubscribe")] == [
            ([[7]], {"partner_ids": [142]})
        ]

    def test_a_member_without_an_odoo_user_is_422(self, client, gestor, sin_gemelo, proyecto_en_odoo: FakeOdoo) -> None:
        respuesta = _llamar(client, "PATCH", gestor, "/proyectos/7", json={"miembros": [sin_gemelo.id]})

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == "Alguno de los miembros no tiene usuario en Odoo."
        assert proyecto_en_odoo.llamadas == []

    def test_null_name_is_refused(self, client, gestor, proyecto_en_odoo: FakeOdoo) -> None:
        assert _llamar(client, "PATCH", gestor, "/proyectos/7", json={"nombre": None}).status_code == 422
        assert proyecto_en_odoo.llamadas == []


class TestEtapas:
    def test_rename_add_and_reorder_write_names_and_sequences(self, client, gestor, proyecto_en_odoo: FakeOdoo) -> None:
        cuerpo = {
            "etapas": [
                {"id": 52, "nombre": "En curso"},
                {"id": None, "nombre": " Revisión "},
                {"id": 51, "nombre": "Por hacer"},
                {"id": 53, "nombre": "Hecho"},
            ]
        }

        respuesta = _llamar(client, "PUT", gestor, "/proyectos/7/etapas", json=cuerpo)

        assert respuesta.status_code == 200, respuesta.text
        assert _sin(proyecto_en_odoo.llamadas, ("project.project", "read"), ("project.task.type", "search_read")) == [
            ("project.task.type", "write", [[52], {"sequence": 1}], {}),
            ("project.task.type", "create", [{"name": "Revisión", "sequence": 2, "project_ids": [[4, 7]]}], {}),
            ("project.task.type", "write", [[51], {"sequence": 3, "name": "Por hacer"}], {}),
            ("project.task.type", "write", [[53], {"sequence": 4}], {}),
        ]
        assert respuesta.json() == [
            {"id": 51, "nombre": "Pendiente", "plegada": False},
            {"id": 52, "nombre": "En curso", "plegada": False},
            {"id": 53, "nombre": "Hecho", "plegada": True},
        ]

    def test_leaving_out_a_stage_is_422_and_writes_nothing(self, client, gestor, proyecto_en_odoo: FakeOdoo) -> None:
        cuerpo = {"etapas": [{"id": 51, "nombre": "Pendiente"}, {"id": 52, "nombre": "En curso"}]}

        respuesta = _llamar(client, "PUT", gestor, "/proyectos/7/etapas", json=cuerpo)

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == "No se pueden borrar etapas desde Pricing."
        assert _sin(proyecto_en_odoo.llamadas, ("project.project", "read"), ("project.task.type", "search_read")) == []

    def test_a_stage_of_another_project_is_422_and_writes_nothing(
        self, client, gestor, proyecto_en_odoo: FakeOdoo
    ) -> None:
        cuerpo = {"etapas": [{"id": i, "nombre": n} for i, n in ((51, "A"), (52, "B"), (53, "C"), (99, "Ajena"))]}

        respuesta = _llamar(client, "PUT", gestor, "/proyectos/7/etapas", json=cuerpo)

        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["message"] == "La etapa no es de este proyecto."
        assert _sin(proyecto_en_odoo.llamadas, ("project.project", "read"), ("project.task.type", "search_read")) == []

    def test_renaming_or_reordering_a_stage_shared_with_another_project_is_422_and_writes_nothing(
        self, client, gestor, proyecto_en_odoo: FakeOdoo
    ) -> None:
        proyecto_en_odoo.resultados[("project.task.type", "search_read")] = [
            {"id": 51, "name": "Pendiente", "fold": False, "sequence": 1, "project_ids": [7]},
            {"id": 52, "name": "En curso", "fold": False, "sequence": 2, "project_ids": [7, 8]},
        ]
        for etapas in (
            [{"id": 51, "nombre": "Pendiente"}, {"id": 52, "nombre": "Haciendo"}],  # rename the shared one
            [{"id": 52, "nombre": "En curso"}, {"id": 51, "nombre": "Pendiente"}],  # reorder it
        ):
            respuesta = _llamar(client, "PUT", gestor, "/proyectos/7/etapas", json={"etapas": etapas})

            assert respuesta.status_code == 422
            assert respuesta.json()["error"]["message"] == (
                "Esta etapa la usan otros proyectos; no se puede cambiar desde acá."
            )
        assert _sin(proyecto_en_odoo.llamadas, ("project.project", "read"), ("project.task.type", "search_read")) == []

    def test_a_shared_stage_left_as_it_is_does_not_block_adding_one(
        self, client, gestor, proyecto_en_odoo: FakeOdoo
    ) -> None:
        proyecto_en_odoo.resultados[("project.task.type", "search_read")] = [
            {"id": 51, "name": "Pendiente", "fold": False, "sequence": 1, "project_ids": [7, 8]},
        ]
        cuerpo = {"etapas": [{"id": 51, "nombre": "Pendiente"}, {"id": None, "nombre": "Propia"}]}

        respuesta = _llamar(client, "PUT", gestor, "/proyectos/7/etapas", json=cuerpo)

        assert respuesta.status_code == 200, respuesta.text
        assert _sin(proyecto_en_odoo.llamadas, ("project.project", "read"), ("project.task.type", "search_read")) == [
            ("project.task.type", "create", [{"name": "Propia", "sequence": 2, "project_ids": [[4, 7]]}], {}),
        ]

    @pytest.mark.parametrize("nombre", ["  ", "x" * 61])
    def test_a_stage_name_is_1_to_60_characters(self, client, gestor, proyecto_en_odoo: FakeOdoo, nombre: str) -> None:
        cuerpo = {"etapas": [{"id": None, "nombre": nombre}]}

        assert _llamar(client, "PUT", gestor, "/proyectos/7/etapas", json=cuerpo).status_code == 422
        assert proyecto_en_odoo.llamadas == []
