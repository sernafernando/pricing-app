"""Personal sidebar menu (ODD menu-personal S1, S2, S4, S5).

`/api/menu-personal` keeps, per user, the sidebar entries the user hid and the page chosen as home. Any logged-in
user reads and writes only their own; nothing here touches permissions. Each test asserts the status code AND what
the table holds afterwards.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.core.security import get_password_hash
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.usuario_menu_preferencias import UsuarioMenuPreferencias
from tests.conftest import make_access_token

URL = "/api/menu-personal"
VACIO = {"ocultos": [], "inicio": None}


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


@pytest.fixture()
def cast(db, rol_ventas):
    """Two users with no special permission: the menu is everyone's."""
    ana = _user(db, rol_ventas, "ana")
    beto = _user(db, rol_ventas, "beto")
    db.commit()
    return {
        "ana": {"Authorization": f"Bearer {make_access_token(ana)}"},
        "beto": {"Authorization": f"Bearer {make_access_token(beto)}"},
        "ids": {"ana": ana.id, "beto": beto.id},
    }


def _rows(db) -> list[tuple]:
    db.expire_all()
    rows = db.execute(select(UsuarioMenuPreferencias)).scalars().all()
    return sorted((r.usuario_id, list(r.ocultos), r.inicio) for r in rows)


def test_nothing_saved_reads_as_defaults_and_stores_nothing(client, db, cast) -> None:
    response = client.get(URL, headers=cast["ana"])
    assert response.status_code == 200
    assert response.json() == VACIO
    assert _rows(db) == []


def test_requires_a_session(client, db) -> None:
    assert client.get(URL).status_code in (401, 403)
    assert client.put(URL, json=VACIO).status_code in (401, 403)
    assert client.delete(URL).status_code in (401, 403)
    assert db.execute(select(func.count()).select_from(UsuarioMenuPreferencias)).scalar_one() == 0


def test_put_saves_the_callers_menu_and_get_returns_it(client, db, cast) -> None:
    body = {"ocultos": ["/rrhh/empleados", "/metricas-ml/cargas"], "inicio": "/tienda"}
    response = client.put(URL, headers=cast["ana"], json=body)
    assert response.status_code == 200
    assert response.json() == body
    assert client.get(URL, headers=cast["ana"]).json() == body
    assert _rows(db) == [(cast["ids"]["ana"], body["ocultos"], "/tienda")]


def test_put_replaces_the_previous_menu_in_the_same_row(client, db, cast) -> None:
    client.put(URL, headers=cast["ana"], json={"ocultos": ["/rrhh/empleados"], "inicio": "/tienda"})
    response = client.put(URL, headers=cast["ana"], json={"ocultos": ["/claims"], "inicio": None})
    assert response.status_code == 200
    assert _rows(db) == [(cast["ids"]["ana"], ["/claims"], None)]


def test_each_user_sees_and_writes_only_their_own(client, db, cast) -> None:
    client.put(URL, headers=cast["ana"], json={"ocultos": ["/claims"], "inicio": "/tienda"})
    assert client.get(URL, headers=cast["beto"]).json() == VACIO
    client.put(URL, headers=cast["beto"], json={"ocultos": [], "inicio": "/rma"})
    assert client.get(URL, headers=cast["ana"]).json() == {"ocultos": ["/claims"], "inicio": "/tienda"}
    assert _rows(db) == sorted([(cast["ids"]["ana"], ["/claims"], "/tienda"), (cast["ids"]["beto"], [], "/rma")])


def test_repeated_hidden_entries_are_stored_once_in_order(client, db, cast) -> None:
    response = client.put(URL, headers=cast["ana"], json={"ocultos": ["/claims", "/rma", "/claims"], "inicio": None})
    assert response.status_code == 200
    assert response.json()["ocultos"] == ["/claims", "/rma"]
    assert _rows(db) == [(cast["ids"]["ana"], ["/claims", "/rma"], None)]


def test_unknown_hidden_entry_422_names_the_path(client, db, cast) -> None:
    response = client.put(URL, headers=cast["ana"], json={"ocultos": ["/claims", "/no-existe"], "inicio": None})
    assert response.status_code == 422
    assert "/no-existe" in str(response.json()["detail"])
    assert _rows(db) == []


@pytest.mark.parametrize(
    "body",
    [
        {"ocultos": ["rrhh"], "inicio": None},  # not an app path
        {"ocultos": ["/no-existe"], "inicio": None},  # well-formed path that is no sidebar entry
        {"ocultos": ["/claims", "/metricas-ml?canal=fuera"], "inicio": None},  # one unknown among known ones
        {"ocultos": [], "inicio": "https://evil.example"},  # absolute URL
        {"ocultos": [], "inicio": "//evil.example"},  # protocol-relative URL
        {"ocultos": [], "inicio": "/\\evil.example"},  # backslash trick
        {"ocultos": [], "inicio": "/a b"},  # whitespace
        {"ocultos": [], "inicio": "/" + "a" * 255},  # longer than the column
        {"ocultos": [f"/p{i}" for i in range(201)], "inicio": None},  # too many entries
        {"ocultos": None, "inicio": None},
    ],
)
def test_invalid_payloads_are_422_and_store_nothing(client, db, cast, body) -> None:
    client.put(URL, headers=cast["ana"], json={"ocultos": ["/claims"], "inicio": "/tienda"})
    response = client.put(URL, headers=cast["ana"], json=body)
    assert response.status_code == 422
    assert _rows(db) == [(cast["ids"]["ana"], ["/claims"], "/tienda")]


def test_delete_restores_the_defaults_for_the_caller_only(client, db, cast) -> None:
    client.put(URL, headers=cast["ana"], json={"ocultos": ["/claims"], "inicio": "/tienda"})
    client.put(URL, headers=cast["beto"], json={"ocultos": ["/rma"], "inicio": None})
    response = client.delete(URL, headers=cast["ana"])
    assert response.status_code == 204
    assert client.get(URL, headers=cast["ana"]).json() == VACIO
    assert _rows(db) == [(cast["ids"]["beto"], ["/rma"], None)]
    # Restoring twice is not an error.
    assert client.delete(URL, headers=cast["ana"]).status_code == 204
