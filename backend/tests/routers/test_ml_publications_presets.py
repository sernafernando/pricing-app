"""Publicaciones ML column layouts and presets (S2 storage, S3 permission, S4).

`/api/ml-publications/layouts/{vista}` keeps one column layout (visibility + order) and the remembered preset per
user and view; `/api/ml-publications/presets` holds the personal presets of each user and the shared ones. Every
endpoint needs the screen's access; the Auditoría view also needs `ml_publicaciones.ver_auditoria_stock`; shared
presets are written only with `ml_publicaciones.presets_compartidos`. Each test asserts the status code AND what
the tables hold afterwards.

Cast: `admin` (ADMIN: screen, shared presets, auditoría), `ana` and `beto` (VENTAS: screen only), `nadie` (no
screen access).
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.core.security import get_password_hash
from app.models.ml_publicaciones_preset import MlPublicacionesLayout, MlPublicacionesPreset
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from tests.conftest import make_access_token

LAYOUTS = "/api/ml-publications/layouts"
PRESETS = "/api/ml-publications/presets"
VER = "productos.ver"
COMPARTIDOS = "ml_publicaciones.presets_compartidos"
AUDITORIA = "ml_publicaciones.ver_auditoria_stock"

COLUMNS = {"visibility": {"ventas_30d": True, "markup": False}, "order": ["markup", "ventas_30d"]}
PAYLOAD = {"columns": COLUMNS, "params": {"estado": "active", "orden": "facturado_30d", "dir": "desc"}}


def _user(db, rol, username: str) -> Usuario:
    user = Usuario(
        username=username,
        email=f"{username}@example.com",
        nombre=username.title(),
        password_hash=get_password_hash("TestPass123!"),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


def _headers(user: Usuario) -> dict:
    return {"Authorization": f"Bearer {make_access_token(user)}"}


@pytest.fixture()
def cast(db, rol_admin, rol_ventas, admin_user, grant_permiso):
    """The four users of these tests, with their headers and ids."""
    from app.models.rol import Rol

    for codigo in (VER, COMPARTIDOS, AUDITORIA):
        grant_permiso(rol_admin, codigo)
    grant_permiso(rol_ventas, VER)
    rol_nada = Rol(codigo="NADA", nombre="Nada", es_sistema=False, orden=99, activo=True)
    db.add(rol_nada)
    db.flush()
    ana = _user(db, rol_ventas, "ana")
    beto = _user(db, rol_ventas, "beto")
    nadie = _user(db, rol_nada, "nadie")
    db.commit()
    return {
        "admin": _headers(admin_user),
        "ana": _headers(ana),
        "beto": _headers(beto),
        "nadie": _headers(nadie),
        "ids": {"admin": admin_user.id, "ana": ana.id, "beto": beto.id},
    }


def _count(db, model) -> int:
    db.expire_all()
    return db.execute(select(func.count()).select_from(model)).scalar_one()


def _preset(db, preset_id: int) -> MlPublicacionesPreset | None:
    db.expire_all()
    return db.get(MlPublicacionesPreset, preset_id)


def _layout(db, usuario_id: int, vista: str) -> MlPublicacionesLayout | None:
    db.expire_all()
    return db.execute(
        select(MlPublicacionesLayout).where(
            MlPublicacionesLayout.usuario_id == usuario_id, MlPublicacionesLayout.vista == vista
        )
    ).scalar_one_or_none()


def _create(client, headers, *, vista="publicacion", nombre="Mi preset", compartido=False, payload=None):
    body = {"vista": vista, "nombre": nombre, "compartido": compartido, "payload": payload or PAYLOAD}
    return client.post(PRESETS, headers=headers, json=body)


def _created(client, headers, **kwargs) -> dict:
    response = _create(client, headers, **kwargs)
    assert response.status_code == 201, response.text
    return response.json()


def _list(client, headers, vista="publicacion") -> list[dict]:
    response = client.get(PRESETS, headers=headers, params={"vista": vista})
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------------------------------------------
# Access
# --------------------------------------------------------------------------------------------------------------


class TestAccess:
    def test_every_endpoint_needs_the_screen_access(self, client, db, cast):
        h = cast["nadie"]
        assert client.get(f"{LAYOUTS}/publicacion", headers=h).status_code == 403
        assert client.put(f"{LAYOUTS}/publicacion", headers=h, json={"columns": COLUMNS}).status_code == 403
        assert client.get(PRESETS, headers=h, params={"vista": "publicacion"}).status_code == 403
        assert _create(client, h).status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0
        assert _count(db, MlPublicacionesLayout) == 0

    def test_auditoria_needs_its_permission(self, client, db, cast):
        h = cast["ana"]
        assert client.get(f"{LAYOUTS}/auditoria", headers=h).status_code == 403
        assert client.put(f"{LAYOUTS}/auditoria", headers=h, json={"columns": COLUMNS}).status_code == 403
        assert client.get(PRESETS, headers=h, params={"vista": "auditoria"}).status_code == 403
        assert _create(client, h, vista="auditoria").status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0
        assert _count(db, MlPublicacionesLayout) == 0

    def test_auditoria_works_with_its_permission(self, client, db, cast):
        created = _created(client, cast["admin"], vista="auditoria")
        assert created["vista"] == "auditoria"
        assert client.put(f"{LAYOUTS}/auditoria", headers=cast["admin"], json={"columns": COLUMNS}).status_code == 200
        assert _layout(db, cast["ids"]["admin"], "auditoria").column_layout == COLUMNS

    def test_auditoria_in_metricas_needs_no_publicaciones_ml_permission(self, client, db, cast, grant_permiso):
        """The Auditoría moved to Métricas ML (metricas-auditoria): its own permission opens its view there."""
        from app.models.rol import Rol

        rol = Rol(codigo="AUDITA", nombre="Audita", es_sistema=False, orden=98, activo=True)
        db.add(rol)
        db.flush()
        for codigo in ("ml_metricas.ver", AUDITORIA):
            grant_permiso(rol, codigo)
        carla = _user(db, rol, "carla")
        db.commit()
        h = _headers(carla)
        assert client.put(f"{LAYOUTS}/auditoria", headers=h, json={"columns": COLUMNS}).status_code == 200
        assert _layout(db, carla.id, "auditoria").column_layout == COLUMNS
        assert client.get(PRESETS, headers=h, params={"vista": "auditoria"}).status_code == 200
        assert _create(client, h, vista="auditoria").status_code == 201
        assert client.get(f"{LAYOUTS}/publicacion", headers=h).status_code == 403

    def test_an_unknown_vista_is_422(self, client, db, cast):
        h = cast["ana"]
        assert client.get(f"{LAYOUTS}/otra", headers=h).status_code == 422
        assert client.put(f"{LAYOUTS}/otra", headers=h, json={"columns": COLUMNS}).status_code == 422
        assert client.get(PRESETS, headers=h, params={"vista": "otra"}).status_code == 422
        assert _create(client, h, vista="otra").status_code == 422
        assert _count(db, MlPublicacionesPreset) == 0
        assert _count(db, MlPublicacionesLayout) == 0


# --------------------------------------------------------------------------------------------------------------
# Layouts
# --------------------------------------------------------------------------------------------------------------


class TestLayouts:
    def test_nothing_saved_reads_nulls(self, client, db, cast):
        response = client.get(f"{LAYOUTS}/producto", headers=cast["ana"])
        assert response.status_code == 200
        assert response.json() == {"columns": None, "preset_activo_id": None}
        assert _count(db, MlPublicacionesLayout) == 0

    def test_put_then_get_roundtrips_per_user_and_view(self, client, db, cast):
        preset = _created(client, cast["ana"])
        body = {"columns": COLUMNS, "preset_activo_id": preset["id"]}

        response = client.put(f"{LAYOUTS}/publicacion", headers=cast["ana"], json=body)

        assert response.status_code == 200
        assert response.json() == body
        assert client.get(f"{LAYOUTS}/publicacion", headers=cast["ana"]).json() == body
        stored = _layout(db, cast["ids"]["ana"], "publicacion")
        assert stored.column_layout == COLUMNS
        assert stored.preset_activo_id == preset["id"]
        # Another view and another user stay empty.
        assert client.get(f"{LAYOUTS}/precios", headers=cast["ana"]).json() == {
            "columns": None,
            "preset_activo_id": None,
        }
        assert client.get(f"{LAYOUTS}/publicacion", headers=cast["beto"]).json() == {
            "columns": None,
            "preset_activo_id": None,
        }

    def test_a_second_put_overwrites_the_same_row(self, client, db, cast):
        client.put(f"{LAYOUTS}/precios", headers=cast["ana"], json={"columns": COLUMNS, "preset_activo_id": None})
        other = {"visibility": {"markup": True}, "order": ["markup"]}

        response = client.put(
            f"{LAYOUTS}/precios", headers=cast["ana"], json={"columns": other, "preset_activo_id": None}
        )

        assert response.status_code == 200
        assert _count(db, MlPublicacionesLayout) == 1
        assert _layout(db, cast["ids"]["ana"], "precios").column_layout == other

    def test_restablecer_stores_nulls(self, client, db, cast):
        preset = _created(client, cast["ana"])
        client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": COLUMNS, "preset_activo_id": preset["id"]}
        )

        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": None, "preset_activo_id": None}
        )

        assert response.status_code == 200
        assert response.json() == {"columns": None, "preset_activo_id": None}
        stored = _layout(db, cast["ids"]["ana"], "publicacion")
        assert stored is None or (stored.column_layout is None and stored.preset_activo_id is None)
        assert client.get(f"{LAYOUTS}/publicacion", headers=cast["ana"]).json() == {
            "columns": None,
            "preset_activo_id": None,
        }

    def test_another_users_personal_preset_is_404_and_nothing_stored(self, client, db, cast):
        preset = _created(client, cast["beto"])

        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": COLUMNS, "preset_activo_id": preset["id"]}
        )

        assert response.status_code == 404
        assert _layout(db, cast["ids"]["ana"], "publicacion") is None

    def test_a_preset_of_another_vista_is_404(self, client, db, cast):
        preset = _created(client, cast["ana"], vista="precios")

        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": None, "preset_activo_id": preset["id"]}
        )

        assert response.status_code == 404
        assert _layout(db, cast["ids"]["ana"], "publicacion") is None

    def test_an_unknown_preset_is_404(self, client, db, cast):
        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": None, "preset_activo_id": 999999}
        )
        assert response.status_code == 404
        assert _count(db, MlPublicacionesLayout) == 0

    def test_a_shared_preset_can_be_remembered_by_anyone(self, client, db, cast):
        shared = _created(client, cast["admin"], compartido=True, nombre="Equipo")

        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": None, "preset_activo_id": shared["id"]}
        )

        assert response.status_code == 200
        assert _layout(db, cast["ids"]["ana"], "publicacion").preset_activo_id == shared["id"]

    def test_deleting_the_preset_nulls_the_remembered_one(self, client, db, cast):
        preset = _created(client, cast["ana"])
        client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": COLUMNS, "preset_activo_id": preset["id"]}
        )

        assert client.delete(f"{PRESETS}/{preset['id']}", headers=cast["ana"]).status_code == 204

        stored = _layout(db, cast["ids"]["ana"], "publicacion")
        assert stored.preset_activo_id is None
        assert stored.column_layout == COLUMNS
        assert client.get(f"{LAYOUTS}/publicacion", headers=cast["ana"]).json() == {
            "columns": COLUMNS,
            "preset_activo_id": None,
        }

    def test_a_remembered_preset_no_longer_visible_reads_null(self, client, db, cast):
        preset = _created(client, cast["beto"])
        # Planted directly: a row pointing at a preset this user cannot see (the API never stores one).
        db.add(MlPublicacionesLayout(usuario_id=cast["ids"]["ana"], vista="publicacion", preset_activo_id=preset["id"]))
        db.commit()

        response = client.get(f"{LAYOUTS}/publicacion", headers=cast["ana"])

        assert response.status_code == 200
        assert response.json() == {"columns": None, "preset_activo_id": None}

    @pytest.mark.parametrize(
        "columns",
        [
            {"visibility": {"Markup": True}, "order": []},  # bad key
            {"visibility": {}, "order": ["a-b"]},  # bad key
            {"visibility": {}, "order": ["markup", "markup"]},  # duplicate order
            {"visibility": {}, "order": [], "extra": 1},  # extra field
            {"visibility": {f"c{i}": True for i in range(201)}, "order": []},  # too many entries
        ],
    )
    def test_an_invalid_layout_is_422_and_nothing_stored(self, client, db, cast, columns):
        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": columns, "preset_activo_id": None}
        )
        assert response.status_code == 422
        assert _count(db, MlPublicacionesLayout) == 0

    def test_an_extra_body_field_is_422(self, client, db, cast):
        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": None, "preset_activo_id": None, "x": 1}
        )
        assert response.status_code == 422
        assert _count(db, MlPublicacionesLayout) == 0

    def test_widths_roundtrip_with_the_layout(self, client, db, cast):
        columns = {**COLUMNS, "widths": {"titulo": 520, "markup": 40, "ventas_30d": 2000}}
        body = {"columns": columns, "preset_activo_id": None}

        response = client.put(f"{LAYOUTS}/publicacion", headers=cast["ana"], json=body)

        assert response.status_code == 200
        assert response.json() == body
        assert client.get(f"{LAYOUTS}/publicacion", headers=cast["ana"]).json() == body
        assert _layout(db, cast["ids"]["ana"], "publicacion").column_layout == columns

    def test_a_layout_saved_before_widths_reads_back_unchanged(self, client, db, cast):
        """Rows stored before the widths existed hold only visibility and order: they keep reading the same."""
        client.put(f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": COLUMNS, "preset_activo_id": None})

        assert _layout(db, cast["ids"]["ana"], "publicacion").column_layout == COLUMNS
        assert client.get(f"{LAYOUTS}/publicacion", headers=cast["ana"]).json()["columns"] == COLUMNS

    @pytest.mark.parametrize(
        "widths",
        [
            {"titulo": 39},  # under the minimum
            {"titulo": 2001},  # over the maximum
            {"titulo": "300"},  # not a number
            {"titulo": 300.5},  # not whole
            {"titulo": True},  # a bool is no width
            {"Titulo": 300},  # bad key
            {f"c{i}": 100 for i in range(201)},  # too many entries
        ],
    )
    def test_an_invalid_width_is_422_and_nothing_stored(self, client, db, cast, widths):
        columns = {**COLUMNS, "widths": widths}
        response = client.put(
            f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": columns, "preset_activo_id": None}
        )
        assert response.status_code == 422
        assert _count(db, MlPublicacionesLayout) == 0


# --------------------------------------------------------------------------------------------------------------
# Presets: visibility and ownership
# --------------------------------------------------------------------------------------------------------------


class TestPresetVisibility:
    def test_create_personal_returns_the_item_and_stores_it(self, client, db, cast):
        response = _create(client, cast["ana"], nombre="  Ventas fuertes  ")

        assert response.status_code == 201
        body = response.json()
        assert body["vista"] == "publicacion"
        assert body["nombre"] == "Ventas fuertes"
        assert body["compartido"] is False
        assert body["editable"] is True
        assert body["payload"] == PAYLOAD
        assert body["updated_at"]
        stored = _preset(db, body["id"])
        assert stored.usuario_id == cast["ids"]["ana"]
        assert stored.created_by == cast["ids"]["ana"]
        assert stored.nombre == "Ventas fuertes"
        assert stored.payload == PAYLOAD

    def test_another_users_personal_preset_is_not_listed(self, client, db, cast):
        _created(client, cast["beto"], nombre="De Beto")
        mine = _created(client, cast["ana"], nombre="De Ana")

        listed = _list(client, cast["ana"])

        assert [p["id"] for p in listed] == [mine["id"]]

    def test_another_users_personal_preset_is_404_on_put_and_delete(self, client, db, cast):
        preset = _created(client, cast["beto"], nombre="De Beto")

        put = client.put(
            f"{PRESETS}/{preset['id']}",
            headers=cast["ana"],
            json={"nombre": "Robado", "payload": {"columns": COLUMNS, "params": {}}},
        )
        delete = client.delete(f"{PRESETS}/{preset['id']}", headers=cast["ana"])

        assert put.status_code == 404
        assert delete.status_code == 404
        stored = _preset(db, preset["id"])
        assert stored.nombre == "De Beto"
        assert stored.payload == PAYLOAD

    def test_another_users_personal_preset_is_404_even_for_an_admin(self, client, db, cast):
        preset = _created(client, cast["beto"], nombre="De Beto")
        assert client.delete(f"{PRESETS}/{preset['id']}", headers=cast["admin"]).status_code == 404
        assert _preset(db, preset["id"]) is not None

    def test_shared_preset_is_visible_but_not_editable_without_permission(self, client, db, cast):
        shared = _created(client, cast["admin"], nombre="Equipo", compartido=True)

        listed = _list(client, cast["ana"])

        assert [(p["id"], p["compartido"], p["editable"]) for p in listed] == [(shared["id"], True, False)]
        assert _list(client, cast["admin"])[0]["editable"] is True

    def test_listing_is_shared_first_then_by_name_and_per_vista(self, client, db, cast):
        _created(client, cast["admin"], nombre="zeta", compartido=True)
        _created(client, cast["admin"], nombre="Alfa", compartido=True)
        _created(client, cast["ana"], nombre="beta")
        _created(client, cast["ana"], nombre="Aaa")
        _created(client, cast["ana"], nombre="Otra vista", vista="precios")

        listed = _list(client, cast["ana"])

        assert [p["nombre"] for p in listed] == ["Alfa", "zeta", "Aaa", "beta"]

    def test_listing_several_vistas_is_one_list_with_each_presets_vista(self, client, db, cast):
        _created(client, cast["admin"], nombre="zeta", compartido=True)
        _created(client, cast["ana"], nombre="beta", vista="producto")
        _created(client, cast["ana"], nombre="Aaa", vista="agrupado")
        _created(client, cast["ana"], nombre="Fuera", vista="precios")

        response = client.get(PRESETS, headers=cast["ana"], params={"vista": ["publicacion", "producto", "agrupado"]})

        assert response.status_code == 200, response.text
        assert [(p["nombre"], p["vista"], p["editable"]) for p in response.json()] == [
            ("zeta", "publicacion", False),
            ("Aaa", "agrupado", True),
            ("beta", "producto", True),
        ]

    def test_listing_several_vistas_needs_every_one_of_them(self, client, db, cast):
        response = client.get(PRESETS, headers=cast["ana"], params={"vista": ["publicacion", "auditoria"]})

        assert response.status_code == 403

    def test_unknown_preset_is_404(self, client, db, cast):
        assert client.put(f"{PRESETS}/999999", headers=cast["ana"], json={"nombre": "x"}).status_code == 404
        assert client.delete(f"{PRESETS}/999999", headers=cast["ana"]).status_code == 404


# --------------------------------------------------------------------------------------------------------------
# Presets: writes and permission
# --------------------------------------------------------------------------------------------------------------


class TestPresetWrites:
    def test_owner_renames_and_overwrites(self, client, db, cast):
        preset = _created(client, cast["ana"])
        new_payload = {"columns": {"visibility": {}, "order": ["markup"]}, "params": {"modo": "cuotas"}}

        response = client.put(
            f"{PRESETS}/{preset['id']}", headers=cast["ana"], json={"nombre": "Nuevo", "payload": new_payload}
        )

        assert response.status_code == 200
        assert response.json()["nombre"] == "Nuevo"
        assert response.json()["payload"] == new_payload
        stored = _preset(db, preset["id"])
        assert stored.nombre == "Nuevo"
        assert stored.payload == new_payload

    def test_owner_overwrites_with_widths_and_an_old_preset_keeps_reading(self, client, db, cast):
        old = _created(client, cast["ana"], nombre="Viejo")
        preset = _created(client, cast["ana"])
        columns = {**COLUMNS, "widths": {"titulo": 360}}
        new_payload = {"columns": columns, "params": PAYLOAD["params"]}

        response = client.put(f"{PRESETS}/{preset['id']}", headers=cast["ana"], json={"payload": new_payload})

        assert response.status_code == 200
        assert response.json()["payload"] == new_payload
        assert _preset(db, preset["id"]).payload == new_payload
        by_id = {item["id"]: item for item in _list(client, cast["ana"])}
        assert by_id[preset["id"]]["payload"] == new_payload
        # A preset saved without widths lists exactly as it was stored.
        assert by_id[old["id"]]["payload"] == PAYLOAD
        assert _preset(db, old["id"]).payload == PAYLOAD

    def test_owner_deletes(self, client, db, cast):
        preset = _created(client, cast["ana"])
        assert client.delete(f"{PRESETS}/{preset['id']}", headers=cast["ana"]).status_code == 204
        assert _preset(db, preset["id"]) is None

    def test_shared_create_needs_the_permission(self, client, db, cast):
        response = _create(client, cast["ana"], compartido=True)
        assert response.status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0

    def test_shared_create_with_the_permission(self, client, db, cast):
        body = _created(client, cast["admin"], compartido=True, nombre="Equipo")
        assert body["compartido"] is True
        assert body["editable"] is True
        stored = _preset(db, body["id"])
        assert stored.usuario_id is None
        assert stored.created_by == cast["ids"]["admin"]

    def test_shared_edit_and_delete_need_the_permission(self, client, db, cast):
        shared = _created(client, cast["admin"], compartido=True, nombre="Equipo")

        put = client.put(f"{PRESETS}/{shared['id']}", headers=cast["ana"], json={"nombre": "Mío"})
        delete = client.delete(f"{PRESETS}/{shared['id']}", headers=cast["ana"])

        assert put.status_code == 403
        assert delete.status_code == 403
        assert _preset(db, shared["id"]).nombre == "Equipo"

    def test_shared_edit_and_delete_with_the_permission(self, client, db, cast):
        shared = _created(client, cast["admin"], compartido=True, nombre="Equipo")

        put = client.put(f"{PRESETS}/{shared['id']}", headers=cast["admin"], json={"nombre": "Equipo 2"})
        assert put.status_code == 200
        assert _preset(db, shared["id"]).nombre == "Equipo 2"

        assert client.delete(f"{PRESETS}/{shared['id']}", headers=cast["admin"]).status_code == 204
        assert _preset(db, shared["id"]) is None

    def test_duplicate_personal_name_is_409_case_insensitive(self, client, db, cast):
        _created(client, cast["ana"], nombre="Ventas")
        response = _create(client, cast["ana"], nombre="  vENTAS ")
        assert response.status_code == 409
        assert _count(db, MlPublicacionesPreset) == 1

    def test_same_name_for_another_user_or_another_vista_is_fine(self, client, db, cast):
        _created(client, cast["ana"], nombre="Ventas")
        _created(client, cast["beto"], nombre="Ventas")
        _created(client, cast["ana"], nombre="Ventas", vista="precios")
        assert _count(db, MlPublicacionesPreset) == 3

    def test_duplicate_shared_name_is_409(self, client, db, cast):
        _created(client, cast["admin"], nombre="Equipo", compartido=True)
        response = _create(client, cast["admin"], nombre="equipo", compartido=True)
        assert response.status_code == 409
        assert _count(db, MlPublicacionesPreset) == 1

    def test_rename_to_a_taken_name_is_409(self, client, db, cast):
        _created(client, cast["ana"], nombre="Uno")
        dos = _created(client, cast["ana"], nombre="Dos")

        response = client.put(f"{PRESETS}/{dos['id']}", headers=cast["ana"], json={"nombre": "UNO"})

        assert response.status_code == 409
        assert _preset(db, dos["id"]).nombre == "Dos"

    def test_renaming_to_its_own_name_in_other_case_is_fine(self, client, db, cast):
        uno = _created(client, cast["ana"], nombre="Uno")
        response = client.put(f"{PRESETS}/{uno['id']}", headers=cast["ana"], json={"nombre": "UNO"})
        assert response.status_code == 200
        assert _preset(db, uno["id"]).nombre == "UNO"

    @pytest.mark.parametrize("nombre", ["Predeterminado", " predeterminado "])
    def test_predeterminado_is_reserved(self, client, db, cast, nombre):
        assert _create(client, cast["ana"], nombre=nombre).status_code == 409
        assert _create(client, cast["admin"], nombre=nombre, compartido=True).status_code == 409
        assert _count(db, MlPublicacionesPreset) == 0
        uno = _created(client, cast["ana"], nombre="Uno")
        assert client.put(f"{PRESETS}/{uno['id']}", headers=cast["ana"], json={"nombre": nombre}).status_code == 409
        assert _preset(db, uno["id"]).nombre == "Uno"


# --------------------------------------------------------------------------------------------------------------
# Presets: payload validation (422 and nothing stored)
# --------------------------------------------------------------------------------------------------------------


def _big_params() -> dict[str, str]:
    """20 keys of 2000 chars each: every value is valid, the whole payload is over 32 KB."""
    return {f"p{i}": "x" * 2000 for i in range(20)}


INVALID_PAYLOADS = [
    pytest.param({"columns": {"visibility": {"Bad-Key": True}, "order": []}, "params": {}}, id="bad-column-key"),
    pytest.param({"columns": COLUMNS, "params": {"Estado": "x"}}, id="bad-param-key"),
    pytest.param({"columns": {"visibility": {}, "order": ["a", "a"]}, "params": {}}, id="duplicate-order"),
    pytest.param({"columns": COLUMNS, "params": {}, "extra": True}, id="extra-payload-field"),
    pytest.param({"columns": {**COLUMNS, "width": {}}, "params": {}}, id="extra-columns-field"),
    pytest.param({"columns": COLUMNS, "params": _big_params()}, id="oversized"),
    pytest.param({"columns": COLUMNS, "params": {"q": "x" * 2001}}, id="long-param-value"),
    pytest.param({"columns": COLUMNS, "params": {f"k{i}": "1" for i in range(81)}}, id="too-many-params"),
    pytest.param({"columns": COLUMNS, "params": {"estado": 1}}, id="non-string-param"),
    pytest.param({"columns": COLUMNS}, id="missing-params"),
]


class TestPresetValidation:
    @pytest.mark.parametrize("payload", INVALID_PAYLOADS)
    def test_invalid_payload_on_create_is_422_and_nothing_stored(self, client, db, cast, payload):
        response = _create(client, cast["ana"], payload=payload)
        assert response.status_code == 422, response.text
        assert _count(db, MlPublicacionesPreset) == 0

    @pytest.mark.parametrize("payload", INVALID_PAYLOADS)
    def test_invalid_payload_on_update_is_422_and_nothing_changes(self, client, db, cast, payload):
        preset = _created(client, cast["ana"])
        response = client.put(f"{PRESETS}/{preset['id']}", headers=cast["ana"], json={"payload": payload})
        assert response.status_code == 422, response.text
        assert _preset(db, preset["id"]).payload == PAYLOAD

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param(
                {"vista": "publicacion", "nombre": "x", "compartido": False, "payload": PAYLOAD, "y": 1},
                id="extra-field",
            ),
            pytest.param({"vista": "otra", "nombre": "x", "compartido": False, "payload": PAYLOAD}, id="bad-vista"),
            pytest.param(
                {"vista": "publicacion", "nombre": "   ", "compartido": False, "payload": PAYLOAD}, id="blank-name"
            ),
            pytest.param(
                {"vista": "publicacion", "nombre": "x" * 61, "compartido": False, "payload": PAYLOAD}, id="long-name"
            ),
        ],
    )
    def test_invalid_create_body_is_422_and_nothing_stored(self, client, db, cast, body):
        response = client.post(PRESETS, headers=cast["ana"], json=body)
        assert response.status_code == 422, response.text
        assert _count(db, MlPublicacionesPreset) == 0

    def test_extra_field_on_update_is_422(self, client, db, cast):
        preset = _created(client, cast["ana"])
        response = client.put(
            f"{PRESETS}/{preset['id']}", headers=cast["ana"], json={"nombre": "Otro", "vista": "precios"}
        )
        assert response.status_code == 422
        stored = _preset(db, preset["id"])
        assert (stored.nombre, stored.vista) == ("Mi preset", "publicacion")


def test_put_layout_that_loses_the_insert_race_updates_the_row_instead_of_failing(client, db, cast, monkeypatch):
    """Two first saves of the same view at once: the one that finds no row, inserts and hits the unique
    (usuario, vista) constraint must update the row the other one wrote, not answer 500."""
    from app.routers import ml_publications_presets as router_module

    db.add(MlPublicacionesLayout(usuario_id=cast["ids"]["ana"], vista="publicacion", column_layout=None))
    db.commit()
    real = router_module._layout_row
    calls = {"n": 0}

    def stale_first_read(*args, **kwargs):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(*args, **kwargs)

    monkeypatch.setattr(router_module, "_layout_row", stale_first_read)

    response = client.put(
        f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": COLUMNS, "preset_activo_id": None}
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"columns": COLUMNS, "preset_activo_id": None}
    assert _count(db, MlPublicacionesLayout) == 1
    assert _layout(db, cast["ids"]["ana"], "publicacion").column_layout == COLUMNS


def _delete_after_validation(db, monkeypatch) -> None:
    """The remembered preset is deleted by another request right after `put_layout` checked it."""
    from sqlalchemy import delete

    from app.routers import ml_publications_presets as router_module

    real = router_module._visible_preset

    def checked_then_deleted(session, preset_id, user):
        preset = real(session, preset_id, user)
        session.execute(delete(MlPublicacionesPreset).where(MlPublicacionesPreset.id == preset_id))
        session.commit()
        return preset

    monkeypatch.setattr(router_module, "_visible_preset", checked_then_deleted)


def test_first_layout_save_with_a_preset_deleted_meanwhile_is_404_and_stores_nothing(client, db, cast, monkeypatch):
    preset = _created(client, cast["ana"])
    _delete_after_validation(db, monkeypatch)

    response = client.put(
        f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": COLUMNS, "preset_activo_id": preset["id"]}
    )

    assert response.status_code == 404, response.text
    assert _count(db, MlPublicacionesLayout) == 0
    assert _preset(db, preset["id"]) is None


def test_layout_update_with_a_preset_deleted_meanwhile_is_404_and_keeps_the_saved_layout(client, db, cast, monkeypatch):
    preset = _created(client, cast["ana"])
    saved = {"visibility": {"markup": True}, "order": ["markup"]}
    first = client.put(f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": saved, "preset_activo_id": None})
    assert first.status_code == 200, first.text
    _delete_after_validation(db, monkeypatch)

    response = client.put(
        f"{LAYOUTS}/publicacion", headers=cast["ana"], json={"columns": COLUMNS, "preset_activo_id": preset["id"]}
    )

    assert response.status_code == 404, response.text
    layout = _layout(db, cast["ids"]["ana"], "publicacion")
    assert layout.column_layout == saved
    assert layout.preset_activo_id is None
    assert _count(db, MlPublicacionesLayout) == 1


# --------------------------------------------------------------------------------------------------------------
# Métricas ML (L60/L61): its own view, its screen's permissions and its own shared presets' permission
# --------------------------------------------------------------------------------------------------------------

METRICAS_VER = "ml_metricas.ver"
FUERA_VER = "ventas_fuera.ver_metricas_pdf"
METRICAS_COMPARTIDOS = "ml_metricas.presets_compartidos"
METRICAS_COLUMNS = {"visibility": {"markup": False}, "order": [], "widths": {"producto": 380, "facturado": 120}}
METRICAS_PAYLOAD = {"columns": METRICAS_COLUMNS, "params": {"rango": "30d", "agrupar": "publication"}}


@pytest.fixture()
def metricas_cast(db, cast, rol_admin, grant_permiso):
    """Users of Métricas ML: `mila` sees it through ML, `fede` through the PDF sales, `pablo` sees both screens and
    manages Publicaciones ML's shared presets only; the admin manages Métricas' too."""
    from app.models.rol import Rol

    grant_permiso(rol_admin, METRICAS_VER)
    grant_permiso(rol_admin, METRICAS_COMPARTIDOS)
    roles = {}
    for codigo, permisos in {
        "METRICAS": [METRICAS_VER],
        "FUERA": [FUERA_VER],
        "PUBADMIN": [VER, COMPARTIDOS, METRICAS_VER],
    }.items():
        rol = Rol(codigo=codigo, nombre=codigo.title(), es_sistema=False, orden=90, activo=True)
        db.add(rol)
        db.flush()
        for permiso in permisos:
            grant_permiso(rol, permiso)
        roles[codigo] = rol
    mila = _user(db, roles["METRICAS"], "mila")
    fede = _user(db, roles["FUERA"], "fede")
    pablo = _user(db, roles["PUBADMIN"], "pablo")
    db.commit()
    return {**cast, "mila": _headers(mila), "fede": _headers(fede), "pablo": _headers(pablo), "mila_id": mila.id}


class TestMetricas:
    def test_either_metricas_permission_opens_its_layout_and_presets(self, client, db, metricas_cast):
        for who in ("mila", "fede"):
            h = metricas_cast[who]
            body = {"columns": METRICAS_COLUMNS, "preset_activo_id": None}
            assert client.put(f"{LAYOUTS}/metricas", headers=h, json=body).status_code == 200, who
            assert client.get(f"{LAYOUTS}/metricas", headers=h).json() == body, who
            assert _created(client, h, vista="metricas", nombre=f"De {who}", payload=METRICAS_PAYLOAD)["editable"]
            assert [p["nombre"] for p in _list(client, h, vista="metricas")] == [f"De {who}"]
        assert _layout(db, metricas_cast["mila_id"], "metricas").column_layout == METRICAS_COLUMNS

    def test_metricas_users_do_not_reach_publicaciones_ml_views_and_back(self, client, db, metricas_cast):
        h = metricas_cast["mila"]
        assert client.get(f"{LAYOUTS}/publicacion", headers=h).status_code == 403
        assert client.put(f"{LAYOUTS}/publicacion", headers=h, json={"columns": COLUMNS}).status_code == 403
        assert client.get(PRESETS, headers=h, params={"vista": "producto"}).status_code == 403
        assert _create(client, h).status_code == 403
        # A Publicaciones ML user does not reach Métricas.
        ana = metricas_cast["ana"]
        assert client.get(f"{LAYOUTS}/metricas", headers=ana).status_code == 403
        assert client.put(f"{LAYOUTS}/metricas", headers=ana, json={"columns": METRICAS_COLUMNS}).status_code == 403
        assert client.get(PRESETS, headers=ana, params={"vista": "metricas"}).status_code == 403
        assert _create(client, ana, vista="metricas", payload=METRICAS_PAYLOAD).status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0
        assert _count(db, MlPublicacionesLayout) == 0

    def test_a_shared_metricas_preset_needs_its_own_permission(self, client, db, metricas_cast):
        pablo = metricas_cast["pablo"]
        # Publicaciones ML's shared presets' permission does not reach Métricas...
        response = _create(client, pablo, vista="metricas", compartido=True, payload=METRICAS_PAYLOAD)
        assert response.status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0
        # ...but still works on its own screen.
        assert _created(client, pablo, compartido=True, nombre="Pub compartido")["compartido"] is True
        shared = _created(client, metricas_cast["admin"], vista="metricas", compartido=True, payload=METRICAS_PAYLOAD)
        assert shared["editable"] is True

        listed = {p["id"]: p for p in _list(client, pablo, vista="metricas")}
        assert listed[shared["id"]]["editable"] is False
        renamed = client.put(f"{PRESETS}/{shared['id']}", headers=pablo, json={"nombre": "Otro"})
        assert renamed.status_code == 403
        assert client.delete(f"{PRESETS}/{shared['id']}", headers=pablo).status_code == 403
        assert _preset(db, shared["id"]).nombre == "Mi preset"

    def test_the_metricas_permission_overwrites_a_shared_metricas_preset(self, client, db, metricas_cast):
        admin = metricas_cast["admin"]
        shared = _created(client, admin, vista="metricas", compartido=True, payload=METRICAS_PAYLOAD)
        payload = {**METRICAS_PAYLOAD, "columns": {**METRICAS_COLUMNS, "widths": {"producto": 300}}}

        response = client.put(f"{PRESETS}/{shared['id']}", headers=admin, json={"payload": payload})

        assert response.status_code == 200
        assert _preset(db, shared["id"]).payload == payload
        # Anyone with the screen sees it, read-only without the permission.
        assert [p["editable"] for p in _list(client, metricas_cast["mila"], vista="metricas")] == [False]

    def test_by_id_endpoints_do_not_cross_screens(self, client, db, metricas_cast):
        admin, mila, ana = metricas_cast["admin"], metricas_cast["mila"], metricas_cast["ana"]
        pub_shared = _created(client, admin, compartido=True, nombre="Pub")
        met_shared = _created(client, admin, vista="metricas", compartido=True, nombre="Met", payload=METRICAS_PAYLOAD)
        # Métricas-only user vs a Publicaciones ML shared preset: no rename, overwrite, delete, nor remembering it.
        assert client.put(f"{PRESETS}/{pub_shared['id']}", headers=mila, json={"nombre": "X"}).status_code == 403
        assert (
            client.put(f"{PRESETS}/{pub_shared['id']}", headers=mila, json={"payload": METRICAS_PAYLOAD}).status_code
            == 403
        )
        assert client.delete(f"{PRESETS}/{pub_shared['id']}", headers=mila).status_code == 403
        body = {"columns": None, "preset_activo_id": pub_shared["id"]}
        assert client.put(f"{LAYOUTS}/metricas", headers=mila, json=body).status_code == 404
        # Publicaciones-only user vs a Métricas shared preset, the same.
        assert client.put(f"{PRESETS}/{met_shared['id']}", headers=ana, json={"nombre": "X"}).status_code == 403
        assert client.delete(f"{PRESETS}/{met_shared['id']}", headers=ana).status_code == 403
        body = {"columns": None, "preset_activo_id": met_shared["id"]}
        assert client.put(f"{LAYOUTS}/publicacion", headers=ana, json=body).status_code == 404
        # Nothing changed and no layout was stored.
        assert _preset(db, pub_shared["id"]).nombre == "Pub" and _preset(db, pub_shared["id"]).payload == PAYLOAD
        assert _preset(db, met_shared["id"]).nombre == "Met"
        assert _count(db, MlPublicacionesLayout) == 0


# Tienda (handoffs/tienda-a-pubml-plan.md P1, owner Q1 "la propuesta está bien"): its own view `tienda`, opened with
# Tienda's screen permission; its shared presets need `tienda.presets_compartidos` (Pricing and Gerencia), Ventas
# keeps only personal ones.
TIENDA_VER = "productos.ver_tienda"
TIENDA_COMPARTIDOS = "tienda.presets_compartidos"
TIENDA_COLUMNS = {
    "visibility": {"cuota_3": False, "costo": True},
    "order": ["codigo", "costo"],
    "widths": {"descripcion": 320},
}
TIENDA_PAYLOAD = {"columns": TIENDA_COLUMNS, "params": {"stock": "con_stock", "marcas": "TP-LINK"}}


@pytest.fixture()
def tienda_cast(db, cast, rol_admin, grant_permiso):
    """`vera` sells (Tienda only, personal presets), `pia` prices (Tienda + its shared presets); the admin has both."""
    from app.models.rol import Rol

    grant_permiso(rol_admin, TIENDA_VER)
    grant_permiso(rol_admin, TIENDA_COMPARTIDOS)
    roles = {}
    for codigo, permisos in {"TVENTAS": [TIENDA_VER], "TPRICING": [TIENDA_VER, TIENDA_COMPARTIDOS]}.items():
        rol = Rol(codigo=codigo, nombre=codigo.title(), es_sistema=False, orden=90, activo=True)
        db.add(rol)
        db.flush()
        for permiso in permisos:
            grant_permiso(rol, permiso)
        roles[codigo] = rol
    vera = _user(db, roles["TVENTAS"], "vera")
    pia = _user(db, roles["TPRICING"], "pia")
    db.commit()
    return {**cast, "vera": _headers(vera), "pia": _headers(pia), "vera_id": vera.id}


class TestTienda:
    def test_tienda_users_save_their_layout_and_personal_presets(self, client, db, tienda_cast):
        vera = tienda_cast["vera"]
        body = {"columns": TIENDA_COLUMNS, "preset_activo_id": None}
        assert client.put(f"{LAYOUTS}/tienda", headers=vera, json=body).status_code == 200
        assert client.get(f"{LAYOUTS}/tienda", headers=vera).json() == body
        created = _created(client, vera, vista="tienda", nombre="Mi lista", payload=TIENDA_PAYLOAD)
        assert created["editable"] is True and created["compartido"] is False
        assert [p["nombre"] for p in _list(client, vera, vista="tienda")] == ["Mi lista"]
        assert _layout(db, tienda_cast["vera_id"], "tienda").column_layout == TIENDA_COLUMNS

    def test_ventas_cannot_share_but_sees_shared_ones_read_only(self, client, db, tienda_cast):
        vera, pia = tienda_cast["vera"], tienda_cast["pia"]
        response = _create(client, vera, vista="tienda", compartido=True, payload=TIENDA_PAYLOAD)
        assert response.status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0

        shared = _created(
            client, pia, vista="tienda", compartido=True, nombre="Lista comercial", payload=TIENDA_PAYLOAD
        )
        assert shared["compartido"] is True and shared["editable"] is True
        listed = {p["id"]: p for p in _list(client, vera, vista="tienda")}
        assert listed[shared["id"]]["editable"] is False
        assert client.put(f"{PRESETS}/{shared['id']}", headers=vera, json={"nombre": "Otra"}).status_code == 403
        assert client.delete(f"{PRESETS}/{shared['id']}", headers=vera).status_code == 403
        assert _preset(db, shared["id"]).nombre == "Lista comercial"

    def test_tienda_and_ml_screens_do_not_cross(self, client, db, tienda_cast):
        vera, ana, pia = tienda_cast["vera"], tienda_cast["ana"], tienda_cast["pia"]
        # A Tienda-only user does not reach the Publicaciones ML views.
        assert client.get(f"{LAYOUTS}/publicacion", headers=vera).status_code == 403
        assert _create(client, vera).status_code == 403
        # A Publicaciones ML user without Tienda does not reach Tienda's view.
        assert client.get(f"{LAYOUTS}/tienda", headers=ana).status_code == 403
        assert client.get(PRESETS, headers=ana, params={"vista": "tienda"}).status_code == 403
        assert _create(client, ana, vista="tienda", payload=TIENDA_PAYLOAD).status_code == 403
        # Tienda's shared permission does not write Publicaciones ML's shared presets, nor the reverse.
        pub_shared = _created(client, tienda_cast["admin"], compartido=True, nombre="Pub")
        assert client.put(f"{PRESETS}/{pub_shared['id']}", headers=pia, json={"nombre": "X"}).status_code == 403
        assert _preset(db, pub_shared["id"]).nombre == "Pub"
        assert _count(db, MlPublicacionesLayout) == 0

    def test_nobody_without_tienda_reaches_it(self, client, db, tienda_cast):
        nadie = tienda_cast["nadie"]
        assert client.get(f"{LAYOUTS}/tienda", headers=nadie).status_code == 403
        assert client.get(PRESETS, headers=nadie, params={"vista": "tienda"}).status_code == 403


WHATSAPP_VER = "whatsapp.ver"
# The inbox's sections (owner 04/12: "la vista de whatsapp tendría que poderse mover cada sección a gusto del que la
# usa"): their order and the width in px of the chat list and the customer panel; the conversation takes the rest.
WHATSAPP_COLUMNS = {
    "visibility": {"lista": True, "conversacion": True, "panel": True},
    "order": ["panel", "conversacion", "lista"],
    "widths": {"lista": 360, "panel": 420},
}


@pytest.fixture()
def whatsapp_cast(db, cast, rol_admin, grant_permiso):
    """`wanda` reads the WhatsApp inbox only; the admin also has it."""
    from app.models.rol import Rol

    grant_permiso(rol_admin, WHATSAPP_VER)
    rol = Rol(codigo="WVENTAS", nombre="Wventas", es_sistema=False, orden=91, activo=True)
    db.add(rol)
    db.flush()
    grant_permiso(rol, WHATSAPP_VER)
    wanda = _user(db, rol, "wanda")
    db.commit()
    return {**cast, "wanda": _headers(wanda), "wanda_id": wanda.id}


class TestWhatsapp:
    def test_an_inbox_user_saves_and_resets_the_sections_of_his_own_inbox(self, client, db, whatsapp_cast):
        wanda = whatsapp_cast["wanda"]
        assert client.get(f"{LAYOUTS}/whatsapp", headers=wanda).json() == {"columns": None, "preset_activo_id": None}
        body = {"columns": WHATSAPP_COLUMNS, "preset_activo_id": None}
        assert client.put(f"{LAYOUTS}/whatsapp", headers=wanda, json=body).status_code == 200
        assert client.get(f"{LAYOUTS}/whatsapp", headers=wanda).json() == body
        assert _layout(db, whatsapp_cast["wanda_id"], "whatsapp").column_layout == WHATSAPP_COLUMNS
        # Each user keeps his own: the admin's inbox is untouched.
        assert client.get(f"{LAYOUTS}/whatsapp", headers=whatsapp_cast["admin"]).json()["columns"] is None
        reset = {"columns": None, "preset_activo_id": None}
        assert client.put(f"{LAYOUTS}/whatsapp", headers=wanda, json=reset).status_code == 200
        assert _layout(db, whatsapp_cast["wanda_id"], "whatsapp").column_layout is None

    def test_whatsapp_and_the_other_screens_do_not_cross(self, client, db, whatsapp_cast):
        wanda, ana, nadie = whatsapp_cast["wanda"], whatsapp_cast["ana"], whatsapp_cast["nadie"]
        body = {"columns": WHATSAPP_COLUMNS, "preset_activo_id": None}
        # An inbox-only user does not reach the other screens' views, nor writes presets of his own view's screen.
        assert client.get(f"{LAYOUTS}/publicacion", headers=wanda).status_code == 403
        assert client.get(f"{LAYOUTS}/tienda", headers=wanda).status_code == 403
        assert client.get(f"{LAYOUTS}/metricas", headers=wanda).status_code == 403
        # Without whatsapp.ver nobody reaches the inbox's view.
        assert client.put(f"{LAYOUTS}/whatsapp", headers=ana, json=body).status_code == 403
        assert client.get(f"{LAYOUTS}/whatsapp", headers=nadie).status_code == 403
        assert _count(db, MlPublicacionesLayout) == 0
        assert _count(db, MlPublicacionesPreset) == 0

    def test_the_inbox_view_has_no_presets_personal_or_shared(self, client, db, whatsapp_cast):
        # Its layout is the only thing kept for the inbox: the presets endpoints refuse the view (422).
        for quien in (whatsapp_cast["wanda"], whatsapp_cast["admin"]):
            assert client.get(PRESETS, headers=quien, params={"vista": "whatsapp"}).status_code == 422
            for compartido in (False, True):
                assert _create(client, quien, vista="whatsapp", compartido=compartido).status_code == 422
        assert _count(db, MlPublicacionesPreset) == 0

    def test_a_section_width_out_of_range_is_refused_and_nothing_is_stored(self, client, db, whatsapp_cast):
        malo = {**WHATSAPP_COLUMNS, "widths": {"lista": 20}}
        response = client.put(f"{LAYOUTS}/whatsapp", headers=whatsapp_cast["wanda"], json={"columns": malo})
        assert response.status_code == 422

    def test_each_user_keeps_his_own_floating_window_choice_apart_from_the_sections(self, client, db, whatsapp_cast):
        # Owner 30/12: "que venga tildado y que se pueda destildar si el usuario no lo quiere". Nothing saved = ticked.
        wanda, url = whatsapp_cast["wanda"], f"{LAYOUTS}/whatsapp_ventana"
        ticked = {"columns": None, "preset_activo_id": None}
        assert client.get(url, headers=wanda).json() == ticked
        sections = {"columns": WHATSAPP_COLUMNS, "preset_activo_id": None}
        client.put(f"{LAYOUTS}/whatsapp", headers=wanda, json=sections)
        # With the size he dragged it to (owner 30/12: "que lo ajuste cada uno a su gusto y guarde eso").
        size = {"ancho": 520, "alto": 700}
        off = {"columns": {"visibility": {"flotante": False}, "order": [], "widths": size}, "preset_activo_id": None}
        assert client.put(url, headers=wanda, json=off).status_code == 200
        assert client.get(url, headers=wanda).json() == off
        assert client.get(f"{LAYOUTS}/whatsapp", headers=wanda).json() == sections
        assert client.get(url, headers=whatsapp_cast["admin"]).json() == ticked
        assert client.get(url, headers=whatsapp_cast["nadie"]).status_code == 403
        assert client.put(url, headers=whatsapp_cast["ana"], json=off).status_code == 403
        assert client.get(PRESETS, headers=wanda, params={"vista": "whatsapp_ventana"}).status_code == 422


# Métricas por fuera "Clientes" ranking (metricas-fuera-ranking-clientes, owner L3 "hacé que las columnas se pueda
# resizear"): its own view `metricas_clientes` keeps each user's column widths, opened with the por fuera screen.
FUERA_VER = "ventas_fuera.ver_metricas_pdf"
CLIENTES_COLUMNS = {"visibility": {"cuit": True}, "order": ["nombre", "venta"], "widths": {"nombre": 320}}


class TestMetricasClientes:
    def test_a_por_fuera_user_saves_the_ranking_column_widths(self, client, db, cast, rol_ventas, grant_permiso):
        grant_permiso(rol_ventas, FUERA_VER)
        db.commit()
        body = {"columns": CLIENTES_COLUMNS, "preset_activo_id": None}
        assert client.put(f"{LAYOUTS}/metricas_clientes", headers=cast["ana"], json=body).status_code == 200
        assert client.get(f"{LAYOUTS}/metricas_clientes", headers=cast["ana"]).json() == body
        assert _layout(db, cast["ids"]["ana"], "metricas_clientes").column_layout == CLIENTES_COLUMNS

    def test_only_the_por_fuera_screen_reaches_it(self, client, db, cast, rol_ventas, grant_permiso):
        # ML metrics alone do not open the por fuera ranking's layout.
        grant_permiso(rol_ventas, "ml_metricas.ver")
        db.commit()
        assert client.get(f"{LAYOUTS}/metricas_clientes", headers=cast["ana"]).status_code == 403
        assert client.get(f"{LAYOUTS}/metricas_clientes", headers=cast["nadie"]).status_code == 403
        assert _count(db, MlPublicacionesLayout) == 0


# Preparación → Etiquetas ML (handoffs/etiquetas-presets-mensajeria-tarea.md S1): its own view `etiquetas_ml`, opened
# with the tab's permission. Its presets are shared only: everyone with the tab sees and applies them, and only
# `envios_flex.config` creates, edits or deletes them.
ETIQUETAS_VER = "preparacion.etiquetas_ml"
ETIQUETAS_CONFIG = "envios_flex.config"
ETIQUETAS_PAYLOAD = {
    "columns": {"visibility": {}, "order": []},
    "params": {"tipo": "flex", "precio_max": "150000", "mensajeria": "3"},
}


@pytest.fixture()
def etiquetas_cast(db, cast, grant_permiso):
    """`olga` prints labels (tab only), `cata` configures them (tab + envios_flex.config). Mensajerías: 3 Moto Sur
    (active), 4 Vieja (inactive)."""
    from app.models.logistica import Logistica
    from app.models.rol import Rol

    db.add_all([Logistica(id=3, nombre="Moto Sur", activa=True), Logistica(id=4, nombre="Vieja", activa=False)])

    roles = {}
    for codigo, permisos in {"EOPER": [ETIQUETAS_VER], "ECONFIG": [ETIQUETAS_VER, ETIQUETAS_CONFIG]}.items():
        rol = Rol(codigo=codigo, nombre=codigo.title(), es_sistema=False, orden=91, activo=True)
        db.add(rol)
        db.flush()
        for permiso in permisos:
            grant_permiso(rol, permiso)
        roles[codigo] = rol
    olga = _user(db, roles["EOPER"], "olga")
    cata = _user(db, roles["ECONFIG"], "cata")
    db.commit()
    return {**cast, "olga": _headers(olga), "cata": _headers(cata)}


class TestEtiquetasMl:
    def test_config_creates_a_shared_preset_that_the_operator_sees_read_only(self, client, db, etiquetas_cast):
        olga, cata = etiquetas_cast["olga"], etiquetas_cast["cata"]
        shared = _created(
            client, cata, vista="etiquetas_ml", compartido=True, nombre="Moto seguro", payload=ETIQUETAS_PAYLOAD
        )
        assert shared["compartido"] is True and shared["editable"] is True
        listed = _list(client, olga, vista="etiquetas_ml")
        assert [(p["nombre"], p["editable"], p["payload"]["params"]) for p in listed] == [
            ("Moto seguro", False, ETIQUETAS_PAYLOAD["params"])
        ]
        assert client.put(f"{PRESETS}/{shared['id']}", headers=olga, json={"nombre": "Otra"}).status_code == 403
        assert client.delete(f"{PRESETS}/{shared['id']}", headers=olga).status_code == 403
        assert _preset(db, shared["id"]).nombre == "Moto seguro"

    def test_the_operator_cannot_create_shared_nor_personal_presets(self, client, db, etiquetas_cast):
        olga = etiquetas_cast["olga"]
        assert (
            _create(client, olga, vista="etiquetas_ml", compartido=True, payload=ETIQUETAS_PAYLOAD).status_code == 403
        )
        assert _create(client, olga, vista="etiquetas_ml", payload=ETIQUETAS_PAYLOAD).status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0

    def test_not_even_config_creates_a_personal_one(self, client, db, etiquetas_cast):
        response = _create(client, etiquetas_cast["cata"], vista="etiquetas_ml", payload=ETIQUETAS_PAYLOAD)
        assert response.status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0

    def test_without_the_tab_nothing_is_reached(self, client, db, etiquetas_cast):
        ana = etiquetas_cast["ana"]
        assert client.get(PRESETS, headers=ana, params={"vista": "etiquetas_ml"}).status_code == 403
        assert _create(client, ana, vista="etiquetas_ml", compartido=True, payload=ETIQUETAS_PAYLOAD).status_code == 403
        assert _count(db, MlPublicacionesPreset) == 0

    def test_the_mensajeria_must_be_an_active_existing_one(self, client, db, etiquetas_cast):
        cata = etiquetas_cast["cata"]

        def con(mensajeria):
            return {**ETIQUETAS_PAYLOAD, "params": {**ETIQUETAS_PAYLOAD["params"], "mensajeria": mensajeria}}

        for invalida in ("4", "999", "moto", "²", "-3"):
            resp = _create(client, cata, vista="etiquetas_ml", compartido=True, nombre="X", payload=con(invalida))
            assert resp.status_code == 422, invalida
        assert _count(db, MlPublicacionesPreset) == 0
        ok = _created(client, cata, vista="etiquetas_ml", compartido=True, nombre="Moto", payload=con("3"))
        sin = {**ETIQUETAS_PAYLOAD, "params": {"tipo": "flex"}}
        assert _created(client, cata, vista="etiquetas_ml", compartido=True, nombre="Sin", payload=sin)["id"]
        # Overwriting it with an invalid one is refused too, and the preset keeps its mensajería.
        resp = client.put(f"{PRESETS}/{ok['id']}", headers=cata, json={"payload": con("4")})
        assert resp.status_code == 422
        assert _preset(db, ok["id"]).payload["params"]["mensajeria"] == "3"


# The Métricas screens' panels (metricas-auditoria S7, owner: "TODOS los paneles sean ocultables y movibles"): each
# user's panel order, the removed ones (`visibility` false) and the folded ones (`plegados`), one view per screen.
PANELES_COLUMNS = {
    "visibility": {"filtros": True, "kpis": False, "ventas_dia": True},
    "order": ["ventas_dia", "filtros", "kpis"],
    "plegados": ["filtros"],
}
PANEL_SCREENS = {
    "paneles_metricas": "ml_metricas.ver",
    "paneles_tienda_nube": "ventas_tn.ver_dashboard",
    "paneles_ventas_fuera": "ventas_fuera.ver_dashboard",
    "paneles_tplink": "dashboard_tplink.ver",
}


class TestPaneles:
    @pytest.mark.parametrize("vista", sorted(PANEL_SCREENS))
    def test_a_screen_user_saves_and_resets_his_own_panels(self, client, db, cast, rol_ventas, grant_permiso, vista):
        grant_permiso(rol_ventas, PANEL_SCREENS[vista])
        db.commit()
        body = {"columns": PANELES_COLUMNS, "preset_activo_id": None}
        assert client.get(f"{LAYOUTS}/{vista}", headers=cast["ana"]).json() == {
            "columns": None,
            "preset_activo_id": None,
        }
        assert client.put(f"{LAYOUTS}/{vista}", headers=cast["ana"], json=body).status_code == 200
        assert client.get(f"{LAYOUTS}/{vista}", headers=cast["ana"]).json() == body
        assert _layout(db, cast["ids"]["ana"], vista).column_layout == PANELES_COLUMNS
        reset = {"columns": None, "preset_activo_id": None}
        assert client.put(f"{LAYOUTS}/{vista}", headers=cast["ana"], json=reset).status_code == 200
        assert _layout(db, cast["ids"]["ana"], vista).column_layout is None

    @pytest.mark.parametrize("vista", sorted(PANEL_SCREENS))
    def test_only_its_screen_reaches_it(self, client, db, cast, rol_ventas, grant_permiso, vista):
        otra = next(permiso for v, permiso in PANEL_SCREENS.items() if PANEL_SCREENS[vista] != permiso)
        grant_permiso(rol_ventas, otra)
        db.commit()
        body = {"columns": PANELES_COLUMNS, "preset_activo_id": None}
        assert client.put(f"{LAYOUTS}/{vista}", headers=cast["ana"], json=body).status_code == 403
        assert client.get(f"{LAYOUTS}/{vista}", headers=cast["nadie"]).status_code == 403
        assert _count(db, MlPublicacionesLayout) == 0

    def test_panel_views_have_no_presets(self, client, db, cast):
        for vista in PANEL_SCREENS:
            assert client.get(PRESETS, headers=cast["admin"], params={"vista": vista}).status_code == 422
        assert _count(db, MlPublicacionesPreset) == 0

    def test_a_column_layout_without_folded_panels_reads_as_before(self, client, db, cast, rol_ventas, grant_permiso):
        # `plegados` is optional: a layout without it is stored and read without the key.
        grant_permiso(rol_ventas, "ml_metricas.ver")
        db.commit()
        body = {"columns": CLIENTES_COLUMNS, "preset_activo_id": None}
        assert client.put(f"{LAYOUTS}/metricas", headers=cast["ana"], json=body).status_code == 200
        assert client.get(f"{LAYOUTS}/metricas", headers=cast["ana"]).json() == body


def test_the_old_dashboard_permission_saves_the_metricas_panels(client, db, cast, rol_ventas, grant_permiso):
    """`/metricas-ml` also opens with `ventas_ml.ver_dashboard`: that user's panels are saved too."""
    grant_permiso(rol_ventas, "ventas_ml.ver_dashboard")
    db.commit()
    body = {"columns": PANELES_COLUMNS, "preset_activo_id": None}
    assert client.put(f"{LAYOUTS}/paneles_metricas", headers=cast["ana"], json=body).status_code == 200
    assert client.get(f"{LAYOUTS}/paneles_metricas", headers=cast["ana"]).json() == body
    assert client.get(f"{LAYOUTS}/paneles_tplink", headers=cast["ana"]).status_code == 403


def test_the_stock_audit_permission_alone_saves_the_metricas_panels(client, db, cast, rol_ventas, grant_permiso):
    """The stock audit moved to Métricas ML's panels (metricas-auditoria S2): its permission alone opens the page with
    only the audit's panels, and their order and folds are saved too."""
    grant_permiso(rol_ventas, "ml_publicaciones.ver_auditoria_stock")
    db.commit()
    body = {"columns": PANELES_COLUMNS, "preset_activo_id": None}
    assert client.put(f"{LAYOUTS}/paneles_metricas", headers=cast["ana"], json=body).status_code == 200
    assert client.get(f"{LAYOUTS}/paneles_metricas", headers=cast["ana"]).json() == body
    assert client.get(f"{LAYOUTS}/paneles_tienda_nube", headers=cast["ana"]).status_code == 403


def test_folded_panels_do_not_repeat(client, db, cast, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "ml_metricas.ver")
    db.commit()
    columns = {**PANELES_COLUMNS, "plegados": ["filtros", "filtros"]}
    body = {"columns": columns, "preset_activo_id": None}
    assert client.put(f"{LAYOUTS}/paneles_metricas", headers=cast["ana"], json=body).status_code == 422
