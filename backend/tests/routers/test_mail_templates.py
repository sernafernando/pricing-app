"""Mail templates with editable placeholders (owner 17/12: "cada usuario puede crear sus plantillas y con permiso
especial crear las plantillas de varios usuarios, por ejemplo por roles o darselas por usuario"). Invented data."""

from __future__ import annotations

import pytest

from app.core.security import get_password_hash
from app.models.permiso import Permiso, RolPermisoBase
from app.models.rol import Rol
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from tests.conftest import make_access_token

URL = "/api/mail/templates"
SHARE = "mail.share_templates"
QUOTE = {"name": "Presupuesto", "subject": "Presupuesto {numero}", "body": "Hola {nombre}:\nTe paso {numero}."}


def _headers(user: Usuario) -> dict:
    return {"Authorization": f"Bearer {make_access_token(user)}"}


def _user(db, name: str, rol: Rol, *, active: bool = True) -> Usuario:
    user = Usuario(
        username=name.lower(),
        email=f"{name.lower()}@example.com",
        nombre=name,
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=active,
    )
    db.add(user)
    db.flush()
    return user


@pytest.fixture()
def rol_deposito(db, grant_permiso) -> Rol:
    rol = Rol(codigo="DEPOSITO", nombre="Depósito", es_sistema=False, orden=20, activo=True)
    db.add(rol)
    db.flush()
    grant_permiso(rol, "mail.ver")
    return rol


@pytest.fixture()
def seller(active_user, rol_ventas, grant_permiso) -> dict:
    grant_permiso(rol_ventas, "mail.ver")
    return _headers(active_user)


@pytest.fixture()
def boss(admin_user, rol_admin, grant_permiso) -> dict:
    """Holds the special permission."""
    grant_permiso(rol_admin, "mail.ver")
    grant_permiso(rol_admin, SHARE)
    return _headers(admin_user)


@pytest.fixture()
def call(client):
    def call(method: str, headers: dict, path: str = "", expected: int = 200, **json):
        r = client.request(method, URL + path, headers=headers, **({"json": json} if json else {}))
        assert r.status_code == expected, r.text
        return r.json() if r.content else None

    return call


def _names(rows: list[dict]) -> list[str]:
    return [r["name"] for r in rows]


def test_everybody_makes_changes_and_deletes_their_own(call, seller):
    made = call("POST", seller, expected=201, **QUOTE)
    assert made == {
        **QUOTE,
        "id": made["id"],
        "mine": True,
        "for_me": True,
        "can_edit": True,
        "shared_by": None,
        "user_ids": [],
        "role_ids": [],
        "variables": [],
        "own_variables": [],
    }
    assert call("GET", seller) == [made]
    changed = call("PUT", seller, f"/{made['id']}", name="Otra", subject="", body="Hola")
    assert (changed["name"], changed["subject"], changed["body"]) == ("Otra", "", "Hola")
    assert call("GET", seller) == [changed]
    call("DELETE", seller, f"/{made['id']}", expected=204)
    assert call("GET", seller) == []


def test_a_private_template_is_only_its_owners_even_for_who_can_share(call, seller, boss):
    made = call("POST", seller, expected=201, **QUOTE)
    assert call("GET", boss) == []
    call("PUT", boss, f"/{made['id']}", expected=404, **QUOTE)
    call("DELETE", boss, f"/{made['id']}", expected=404)
    assert _names(call("GET", seller)) == ["Presupuesto"]


@pytest.mark.parametrize("by", ["user", "role", "extra role"])
def test_shared_by_user_or_role_reaches_only_them_and_is_read_only(
    call, db, seller, boss, active_user, rol_ventas, rol_deposito, by
):
    other = _user(db, "Otro", rol_deposito if by != "role" else rol_ventas)
    outsider = _user(db, "Afuera", rol_deposito)
    extra = Rol(codigo="EXTRA", nombre="Extra", es_sistema=False, orden=30, activo=True)
    db.add(extra)
    db.flush()
    db.add(UsuarioRolAdicional(usuario_id=active_user.id, rol_id=extra.id))
    db.flush()
    who = {
        "user": {"user_ids": [active_user.id]},
        "role": {"role_ids": [rol_ventas.id]},
        "extra role": {"role_ids": [extra.id]},
    }[by]
    made = call("POST", boss, expected=201, **QUOTE, **who)
    assert (made["user_ids"], made["role_ids"]) == (who.get("user_ids", []), who.get("role_ids", []))

    [got] = call("GET", seller)
    assert got == {
        **QUOTE,
        "id": made["id"],
        "mine": False,
        "for_me": True,
        "can_edit": False,
        "shared_by": "Admin User",
        "user_ids": [],  # who else has it is not theirs to see
        "role_ids": [],
        "variables": [],
        "own_variables": [],
    }
    assert len(call("GET", _headers(other))) == (1 if by == "role" else 0)
    assert call("GET", _headers(outsider)) == []
    call("PUT", seller, f"/{made['id']}", expected=403, **QUOTE)
    call("DELETE", seller, f"/{made['id']}", expected=403)
    call("PUT", _headers(outsider), f"/{made['id']}", expected=404, **QUOTE)


def test_sharing_needs_the_special_permission(call, seller, active_user, rol_ventas):
    call("POST", seller, expected=403, **QUOTE, user_ids=[active_user.id])
    made = call("POST", seller, expected=201, **QUOTE)
    call("PUT", seller, f"/{made['id']}", expected=403, **QUOTE, role_ids=[rol_ventas.id])
    call("GET", seller, "/recipients", expected=403)
    assert call("GET", seller) == [made]


def test_who_can_share_manages_every_shared_template(call, db, boss, rol_admin, active_user, rol_ventas, seller):
    made = call("POST", boss, expected=201, **QUOTE, user_ids=[active_user.id])
    colleague = _headers(_user(db, "Colega", rol_admin))
    [seen] = call("GET", colleague)
    assert (seen["mine"], seen["for_me"], seen["can_edit"], seen["user_ids"]) == (False, False, True, [active_user.id])
    moved = call("PUT", colleague, f"/{made['id']}", **QUOTE, role_ids=[rol_ventas.id])
    assert (moved["user_ids"], moved["role_ids"], moved["shared_by"]) == ([], [rol_ventas.id], "Admin User")
    # Nobody left would hand it back as private to its creator, out of the colleague's sight: refused.
    call("PUT", colleague, f"/{made['id']}", expected=422, **QUOTE)
    assert len(call("GET", seller)) == 1
    call("DELETE", colleague, f"/{made['id']}", expected=204)
    assert call("GET", seller) == []


def test_without_the_permission_any_more_the_creator_only_uses_what_they_shared(
    call, db, boss, admin_user, rol_admin, active_user
):
    made = call("POST", boss, expected=201, **QUOTE, user_ids=[active_user.id])
    permiso = db.query(Permiso).filter(Permiso.codigo == SHARE).one()
    db.query(RolPermisoBase).filter_by(rol_id=rol_admin.id, permiso_id=permiso.id).delete()
    db.flush()
    db.expire_all()
    [seen] = call("GET", boss)
    assert (seen["mine"], seen["for_me"], seen["can_edit"]) == (True, True, False)
    call("PUT", boss, f"/{made['id']}", expected=403, **QUOTE)
    call("DELETE", boss, f"/{made['id']}", expected=403)


def test_recipients_are_the_active_users_and_roles(call, db, boss, admin_user, active_user, inactive_user, rol_ventas):
    db.add(Rol(codigo="VIEJO", nombre="Viejo", es_sistema=False, orden=40, activo=False))
    db.flush()
    data = call("GET", boss, "/recipients")
    assert data["users"] == [
        {"id": admin_user.id, "name": "Admin User"},
        {"id": active_user.id, "name": "Test User"},
    ]
    assert [r["name"] for r in data["roles"]] == ["Administrador", "Ventas"]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "  "},
        {"name": "x" * 101},
        {"body": " \n "},
        {"body": "x" * 20_001},
        {"subject": "dos\nlíneas"},
        {"user_ids": [999_999]},
        {"role_ids": [999_999]},
        {"owner_id": 1},
    ],
)
def test_wrong_data_is_refused_and_nothing_is_saved(call, boss, bad):
    call("POST", boss, expected=422, **{**QUOTE, **bad})
    assert call("GET", boss) == []


def test_needs_mail(call, client, auth_headers):
    assert client.get(URL).status_code in (401, 403)
    call("GET", auth_headers, expected=403)
    call("POST", auth_headers, expected=403, **QUOTE)
