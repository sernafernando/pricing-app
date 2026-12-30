"""WhatsApp quick replies and the users' own variables (owner 30/12): each user has theirs, who has the permission
shares them, and a value changed in a chat stays for that chat. Invented data."""

# ruff: noqa: F811 -- the inbox fixtures are imported and re-named by the tests that use them
from __future__ import annotations

import time
from contextlib import contextmanager

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from app.models.text_variable import TextVariable
from app.models.rol import Rol
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.models.whatsapp import WhatsappFamiliar
from app.models.whatsapp_quick_reply import WhatsappQuickReply
from app.services.text_variables import in_texts, key_of
from app.services.whatsapp import quick_replies
from tests.routers.test_mail_templates import _headers, _user
from tests.routers.test_whatsapp_bandeja import BETO, bandeja  # noqa: F401 -- shared fixture

REPLIES = "/api/whatsapp/quick-replies"
VARIABLES = "/api/text-variables"
SHARE = "whatsapp.share_quick_replies"


@pytest.fixture()
def call(client):
    def call(method: str, headers: dict, url: str, body=None, expected: int = 200):
        r = client.request(method, url, headers=headers, json=body)
        assert r.status_code == expected, r.text
        return r.json() if r.content else None

    return call


@pytest.fixture()
def seller(active_user, rol_ventas, grant_permiso) -> dict:
    grant_permiso(rol_ventas, "whatsapp.ver")
    grant_permiso(rol_ventas, "whatsapp.responder")
    return _headers(active_user)


@pytest.fixture()
def boss(admin_user, rol_admin, grant_permiso) -> dict:
    for code in ("whatsapp.ver", "whatsapp.responder", SHARE):
        grant_permiso(rol_admin, code)
    return _headers(admin_user)


@pytest.fixture()
def colleague(db, seller, rol_ventas) -> dict:
    return _headers(_user(db, "Colega", rol_ventas))


@contextmanager
def _reads():
    found = []

    def note(conn, cursor, statement, *rest):
        if statement.lstrip().upper().startswith("SELECT"):
            found.append(statement)

    event.listen(Engine, "after_cursor_execute", note)
    try:
        yield found
    finally:
        event.remove(Engine, "after_cursor_execute", note)


def _reply(shortcut: str = "precio", body: str = "Hola {nombre}", **more) -> dict:
    return {"shortcut": shortcut, "body": body, **more}


def _variable(name: str = "dirección", value: str = "Av. Siempreviva 742", **more) -> dict:
    return {"name": name, "value": value, **more}


def _mine(call, headers) -> list[dict]:
    return call("GET", headers, VARIABLES)["variables"]


def _answer(call, headers, reply: dict, share: bool = True, expected: int = 204) -> None:
    """The owner answers the only question of this reply: whether its receivers get what their variable puts."""
    [asked] = reply["own_variables"]
    to = {"user_ids": asked["user_ids"], "role_ids": asked["role_ids"]}
    call("PUT", headers, f"{REPLIES}/{reply['id']}/variables/{asked['id']}", {"share": share, **to}, expected)


def _values(chat) -> str:
    return f"/api/whatsapp/chats/{chat.id}/text-values"


class TestQuickReplies:
    def test_everybody_who_replies_has_their_own(self, call, seller, colleague):
        made = call("POST", seller, REPLIES, _reply(), 201)
        assert made == {
            **_reply(),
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
        assert call("GET", colleague, REPLIES) == []
        call("PUT", colleague, f"{REPLIES}/{made['id']}", _reply(), 404)
        changed = call("PUT", seller, f"{REPLIES}/{made['id']}", _reply("costo", "Otro"))
        assert (changed["shortcut"], changed["body"]) == ("costo", "Otro")
        call("DELETE", colleague, f"{REPLIES}/{made['id']}", expected=404)
        call("DELETE", seller, f"{REPLIES}/{made['id']}", expected=204)
        assert call("GET", seller, REPLIES) == []

    def test_a_shortcut_is_once_per_person_whatever_its_capitals_and_accents(self, call, seller, colleague):
        call("POST", seller, REPLIES, _reply("garantia"), 201)
        other = call("POST", seller, REPLIES, _reply("envio"), 201)
        refused = call("POST", seller, REPLIES, _reply("Garantía"), 409)
        assert "/Garantía" in str(refused)
        call("PUT", seller, f"{REPLIES}/{other['id']}", _reply("GARANTIA"), 409)
        call("PUT", seller, f"{REPLIES}/{other['id']}", _reply("Envío"))  # its own one
        call("POST", colleague, REPLIES, _reply("garantia"), 201)

    def test_pasting_many_reads_the_same_as_pasting_one(self, call, seller):
        rows = [_reply(f"a{i}", replace=True) for i in range(30)]
        call("POST", seller, f"{REPLIES}/many", rows, 204)
        with _reads() as one:
            call("POST", seller, f"{REPLIES}/many", rows[:1], 204)
        with _reads() as all_of_them:
            call("POST", seller, f"{REPLIES}/many", rows, 204)
        assert len(all_of_them) == len(one)

    def test_pasting_over_a_shared_one_of_mine_needs_the_permission(self, call, db, boss, admin_user, rol_ventas):
        to = {"role_ids": [rol_ventas.id]}
        call("POST", boss, REPLIES, _reply("precio", **to), 201)
        call("POST", boss, f"{REPLIES}/many", [_reply("precio", "Otro", replace=True)], 204)
        assert [(r["body"], r["role_ids"]) for r in call("GET", boss, REPLIES)] == [("Otro", [rol_ventas.id])]
        db.execute(
            text("DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :c)"),
            {"c": SHARE},
        )
        db.commit()
        call("POST", boss, f"{REPLIES}/many", [_reply("nueva"), _reply("precio", "Más", replace=True)], 403)
        assert [r["body"] for r in call("GET", boss, REPLIES)] == ["Otro"]

    def test_the_variables_of_many_authors_are_read_at_once(self, call, db, boss, rol_admin, rol_ventas, seller):
        to = {"role_ids": [rol_ventas.id]}

        def author(i: int) -> None:
            headers = _headers(_user(db, f"Autor {i}", rol_admin))
            call("POST", headers, VARIABLES, _variable("alias", f"alias {i}"), 201)
            made = call("POST", headers, REPLIES, _reply(f"r{i}", "{alias}", **to), 201)
            _answer(call, headers, made)

        author(1)
        with _reads() as one:
            call("GET", seller, REPLIES)
        for i in range(2, 6):
            author(i)
        with _reads() as many:
            replies = call("GET", seller, REPLIES)
        assert [r["variables"][0]["value"] for r in replies] == [f"alias {i}" for i in range(1, 6)]
        assert len(many) == len(one)

    def test_a_reply_uses_what_its_author_got_from_any_of_their_roles(
        self, call, db, boss, seller, active_user, rol_ventas
    ):
        extra = Rol(codigo="EXTRA", nombre="Extra")
        db.add(extra)
        db.flush()
        db.add(UsuarioRolAdicional(usuario_id=active_user.id, rol_id=extra.id))
        db.commit()
        for name, to in (
            ("a", {"role_ids": [extra.id]}),
            ("b", {"role_ids": [rol_ventas.id]}),
            ("c", {"user_ids": [active_user.id]}),
            ("d", {}),
        ):
            call("POST", boss, VARIABLES, _variable(name, f"valor {name}", **to), 201)
        made = call("POST", seller, REPLIES, _reply("x", "{a}{b}{c}{d}"), 201)
        assert sorted(v["value"] for v in made["variables"]) == ["valor a", "valor b", "valor c"]

    def test_shared_ones_are_used_and_not_changed(self, call, seller, colleague, boss, active_user):
        call("POST", seller, REPLIES, _reply(user_ids=[active_user.id]), 403)
        made = call("POST", boss, REPLIES, _reply(user_ids=[active_user.id]), 201)
        [got] = call("GET", seller, REPLIES)
        assert (got["mine"], got["for_me"], got["can_edit"], got["shared_by"]) == (False, True, False, "Admin User")
        assert (got["user_ids"], call("GET", colleague, REPLIES)) == ([], [])
        call("PUT", seller, f"{REPLIES}/{made['id']}", _reply(), 403)
        call("DELETE", seller, f"{REPLIES}/{made['id']}", expected=403)

    @pytest.mark.parametrize(
        "bad",
        [
            {"shortcut": ""},
            {"shortcut": "dos palabras"},
            {"shortcut": "/precio"},
            {"shortcut": "x" * 51},
            {"body": " \n"},
            {"body": "x" * 4097},
            {"body": "a\x00b"},
            {"user_ids": [999_999]},
            {"owner": 1},
        ],
    )
    def test_wrong_data_is_refused(self, call, boss, bad):
        call("POST", boss, REPLIES, {**_reply(), **bad}, 422)
        assert call("GET", boss, REPLIES) == []

    def test_many_at_once_all_or_none(self, call, seller, db):
        old = call("POST", seller, REPLIES, _reply("precio", "Viejo"), 201)
        rows = [_reply("horario", "De 9 a 18"), _reply("Precio", "Nuevo")]
        call("POST", seller, f"{REPLIES}/many", rows, 409)
        call("POST", seller, f"{REPLIES}/many", [_reply("a"), _reply("Á")], 409)
        assert [r["body"] for r in call("GET", seller, REPLIES)] == ["Viejo"]
        call("POST", seller, f"{REPLIES}/many", [rows[0], {**rows[1], "replace": True}], 204)
        got = call("GET", seller, REPLIES)
        assert [(r["shortcut"], r["body"]) for r in got] == [("horario", "De 9 a 18"), ("precio", "Nuevo")]
        assert got[1]["id"] == old["id"]
        call("POST", seller, f"{REPLIES}/many", [], 422)
        assert db.query(WhatsappQuickReply).count() == 2

    def test_who_can_share_changes_anothers_with_its_authors_shortcuts(self, call, db, boss, rol_admin, active_user):
        to = {"user_ids": [active_user.id]}
        made = call("POST", boss, REPLIES, _reply("precio", **to), 201)
        call("POST", boss, REPLIES, _reply("envio", **to), 201)
        colleague = _headers(_user(db, "Colega", rol_admin))
        call("POST", colleague, REPLIES, _reply("costo"), 201)
        call("PUT", colleague, f"{REPLIES}/{made['id']}", _reply("Envío", **to), 409)
        changed = call("PUT", colleague, f"{REPLIES}/{made['id']}", _reply("costo", "Otro", **to))
        assert (changed["shortcut"], changed["mine"], changed["shared_by"]) == ("costo", False, "Admin User")

    def test_who_only_receives_it_learns_nothing_by_trying(self, call, boss, seller, active_user):
        to = {"user_ids": [active_user.id]}
        call("POST", boss, VARIABLES, _variable("clave", "valor-1234"), 201)
        call("POST", boss, REPLIES, _reply("reservada"), 201)
        made = call("POST", boss, REPLIES, _reply("precio", **to), 201)
        for body in (_reply("precio", "{clave}"), _reply("precio", "{nada}"), _reply("reservada"), _reply("libre")):
            call("PUT", seller, f"{REPLIES}/{made['id']}", body, 403)

    def test_a_save_replaces_the_whole_reply_even_if_it_changed_meanwhile(self, call, db, seller, active_user):
        made = call("POST", seller, REPLIES, _reply("precio"), 201)
        row = db.get(WhatsappQuickReply, made["id"])
        assert row.shortcut == "precio"
        db.execute(text("UPDATE whatsapp_quick_replies SET shortcut = 'otro', shortcut_key = 'otro'"))
        data = {"shortcut": "precio", "body": "Nuevo", "user_ids": [], "role_ids": []}
        quick_replies.save(db, active_user, False, reply_id=made["id"], **data)
        saved = db.execute(text("SELECT shortcut, shortcut_key, body FROM whatsapp_quick_replies")).one()
        assert tuple(saved) == ("precio", "precio", "Nuevo")

    def test_needs_the_permission_to_reply(self, call, client, active_user, rol_ventas, grant_permiso):
        grant_permiso(rol_ventas, "whatsapp.ver")
        reader = _headers(active_user)
        assert client.get(REPLIES).status_code in (401, 403)
        for url in (REPLIES, VARIABLES, f"{VARIABLES}/recipients"):
            call("GET", reader, url, expected=403)
        call("POST", reader, REPLIES, _reply(), 403)
        call("POST", reader, VARIABLES, _variable(), 403)
        call("PUT", reader, f"{VARIABLES}/my-name", {"value": "Caro"}, 403)


class TestVariables:
    def test_everybody_has_their_own_and_changes_only_the_value(self, call, seller, colleague):
        made = call("POST", seller, VARIABLES, _variable(), 201)
        assert (made["name"], made["value"], made["mine"], made["can_edit"]) == (*_variable().values(), True, True)
        call("POST", seller, VARIABLES, _variable("DIRECCION"), 409)
        call("POST", colleague, VARIABLES, _variable("direccion", "Otra"), 201)
        changed = call("PUT", seller, f"{VARIABLES}/{made['id']}", {"value": "Nueva 1"})
        assert (changed["name"], changed["value"]) == ("dirección", "Nueva 1")
        assert [v["value"] for v in _mine(call, colleague)] == ["Otra"]
        call("PUT", colleague, f"{VARIABLES}/{made['id']}", {"value": "x"}, 404)
        call("DELETE", seller, f"{VARIABLES}/{made['id']}", expected=204)
        assert _mine(call, seller) == []

    @pytest.mark.parametrize(
        "bad",
        [
            {"name": "nombre"},
            {"name": "Mi_Nombre"},
            {"name": "FECHA"},
            {"name": " "},
            {"name": "a{b"},
            {"name": "a\nb"},
            {"name": "x" * 51},
            {"value": "  "},
            {"value": "Hola {nombre}"},
            {"value": "a\x00b"},
            {"value": "x" * 501},
        ],
    )
    def test_reserved_names_and_wrong_data_are_refused(self, call, seller, bad):
        call("POST", seller, VARIABLES, {**_variable(), **bad}, 422)
        assert _mine(call, seller) == []

    def test_a_name_that_grows_without_its_accents_fits(self, call, seller):
        name = "\ud55c" * 50  # one letter, three code points once decomposed
        assert call("POST", seller, VARIABLES, _variable(name), 201)["name"] == name
        assert len(key_of(name)) <= TextVariable.__table__.c.name_key.type.length
        assert len(key_of(name)) <= WhatsappQuickReply.__table__.c.shortcut_key.type.length

    def test_an_open_brace_and_a_long_text_is_read_at_once(self, db, active_user):
        start = time.perf_counter()
        assert in_texts(db, [(i, active_user.id, "{" + " " * 4095) for i in range(200)]) == {i: [] for i in range(200)}
        assert time.perf_counter() - start < 1

    def test_sharing_needs_the_permission_and_who_gets_it_only_uses_it(self, call, seller, boss, active_user):
        call("POST", seller, VARIABLES, _variable(user_ids=[active_user.id]), 403)
        call("GET", seller, f"{VARIABLES}/recipients", expected=403)
        assert "Test User" in [u["name"] for u in call("GET", boss, f"{VARIABLES}/recipients")["users"]]
        made = call("POST", boss, VARIABLES, _variable(user_ids=[active_user.id]), 201)
        [got] = _mine(call, seller)
        assert (got["value"], got["mine"], got["can_edit"], got["shared_by"]) == (
            made["value"],
            False,
            False,
            "Admin User",
        )
        call("PUT", seller, f"{VARIABLES}/{made['id']}", {"value": "x"}, 403)

    def test_a_shared_reply_carries_its_authors_variables(self, call, seller, boss, active_user):
        theirs = call("POST", boss, VARIABLES, _variable(value="Del jefe"), 201)
        call("POST", seller, VARIABLES, _variable("Direccion", "La mía"), 201)
        made = call("POST", boss, REPLIES, _reply("local", "En {DIRECCION}, {otra}", user_ids=[active_user.id]), 201)
        _answer(call, boss, made)
        call("POST", seller, REPLIES, _reply("propia", "En {direccion}"), 201)
        shared, own = call("GET", seller, REPLIES)
        assert shared["variables"] == [
            {"id": theirs["id"], "name": "dirección", "value": "Del jefe", "mine": False, "shared_by": "Admin User"}
        ]
        assert [(v["value"], v["mine"]) for v in own["variables"]] == [("La mía", True)]
        assert [v["value"] for v in _mine(call, seller)] == ["La mía"]  # only used inside the reply
        call("DELETE", boss, f"{VARIABLES}/{theirs['id']}", expected=204)
        assert call("GET", seller, REPLIES)[0]["variables"] == []


class TestAPrivateVariableInASharedReply:
    """Its value never reaches somebody else until its owner says so; meanwhile it is asked for."""

    SECRET = "valor-1234"

    @pytest.fixture()
    def to(self, active_user) -> dict:
        return {"user_ids": [active_user.id]}

    @pytest.fixture()
    def manager(self, db, boss, rol_admin) -> dict:
        """Another one who can share, and so change every shared reply."""
        return _headers(_user(db, "Colega", rol_admin))

    @pytest.fixture()
    def reply(self, call, boss):
        return lambda: next(r for r in call("GET", boss, REPLIES) if r["mine"])

    @pytest.fixture()
    def private(self, call, boss):
        return lambda: call("POST", boss, VARIABLES, _variable("clave", self.SECRET), 201)["id"]

    @pytest.fixture()
    def nobody_else_has_it(self, client, seller, manager):
        def check() -> None:
            for who in (seller, manager):
                for url in (REPLIES, VARIABLES):
                    got = client.get(url, headers=who)
                    assert got.status_code == 200 and self.SECRET not in got.text

        return check

    def test_created_before_the_reply(self, call, boss, private, to, nobody_else_has_it):
        v = private()
        made = call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        [asked] = made["own_variables"]
        assert (asked["id"], asked["name"], asked["shared"], asked["to"]) == (v, "clave", None, ["Test User"])
        nobody_else_has_it()

    def test_created_after_the_reply(self, call, boss, private, to, reply, nobody_else_has_it):
        made = call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        assert made["own_variables"] == []
        private()
        assert [a["shared"] for a in reply()["own_variables"]] == [None]
        nobody_else_has_it()

    def test_pasting_many_over_a_shared_one(self, call, boss, private, to, reply, nobody_else_has_it):
        private()
        call("POST", boss, REPLIES, _reply("pago", **to), 201)
        call("POST", boss, f"{REPLIES}/many", [_reply("pago", "A {clave}", replace=True)], 204)
        assert [a["shared"] for a in reply()["own_variables"]] == [None]
        nobody_else_has_it()

    @pytest.mark.parametrize("before", [True, False])
    def test_added_to_the_reply_by_somebody_else(
        self, call, boss, private, to, reply, manager, nobody_else_has_it, before
    ):
        if before:
            private()
        made = call("POST", boss, REPLIES, _reply("pago", **to), 201)
        changed = call("PUT", manager, f"{REPLIES}/{made['id']}", _reply("pago", "A {CLAVE}", **to))
        assert (changed["variables"], changed["own_variables"]) == ([], [])  # nor that its author has one
        if not before:
            private()
        assert [a["shared"] for a in reply()["own_variables"]] == [None]
        nobody_else_has_it()

    def test_mine_takes_the_place_of_a_shared_one(self, call, boss, private, to, reply, manager, admin_user, seller):
        everybody = {"user_ids": [admin_user.id, *to["user_ids"]]}
        call("POST", manager, VARIABLES, _variable("clave", "de todos", **everybody), 201)
        call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        assert [v["value"] for v in call("GET", seller, REPLIES)[0]["variables"]] == ["de todos"]
        private()
        assert call("GET", seller, REPLIES)[0]["variables"] == []
        assert [a["shared"] for a in reply()["own_variables"]] == [None]

    def test_one_shared_with_the_author_goes_only_to_who_has_it_too(self, call, boss, to, manager, admin_user, seller):
        call("POST", manager, VARIABLES, _variable("clave", self.SECRET, user_ids=[admin_user.id]), 201)
        made = call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        assert [v["value"] for v in made["variables"]] == [self.SECRET]
        assert made["own_variables"] == []  # it is not theirs to give
        assert call("GET", seller, REPLIES)[0]["variables"] == []

    def test_yes_gives_it_and_no_takes_it_back(self, call, boss, private, to, reply, seller, nobody_else_has_it):
        private()
        made = call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        _answer(call, boss, made)
        assert [v["value"] for v in call("GET", seller, REPLIES)[0]["variables"]] == [self.SECRET]
        assert _mine(call, seller) == []
        assert reply()["own_variables"][0]["shared"] is True
        _answer(call, boss, made, share=False)
        assert reply()["own_variables"][0]["shared"] is False  # answered: not asked again
        nobody_else_has_it()

    def test_only_its_owner_answers(self, call, boss, private, to, manager, seller, nobody_else_has_it):
        private()
        made = call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        for who in (manager, seller):
            _answer(call, who, made, expected=404)
        nobody_else_has_it()

    def test_who_only_manages_the_reply_does_not_get_it(self, client, call, boss, private, to, manager):
        private()
        _answer(call, boss, call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201))
        assert self.SECRET not in client.get(REPLIES, headers=manager).text

    def test_more_receivers_is_another_question(self, db, client, call, boss, private, to, reply, manager, seller):
        private()
        made = call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        _answer(call, boss, made)
        new = _user(db, "Nueva", db.query(Rol).filter_by(codigo="VENTAS").one())
        db.commit()
        body = _reply("pago", "Va {clave}", **to)
        call("PUT", manager, f"{REPLIES}/{made['id']}", body)
        assert reply()["own_variables"][0]["shared"] is True  # the same people: the same answer
        call("PUT", manager, f"{REPLIES}/{made['id']}", {**body, "user_ids": [*to["user_ids"], new.id]})
        assert reply()["own_variables"][0]["shared"] is None
        for who in (_headers(new), seller, manager):
            assert self.SECRET not in client.get(REPLIES, headers=who).text
        _answer(call, boss, made, expected=409)  # to those they saw, who are not all of them now
        _answer(call, boss, reply())
        assert self.SECRET in client.get(REPLIES, headers=_headers(new)).text

    def test_private_and_shared_again_is_another_question(self, call, boss, private, to, seller):
        private()
        made = call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        _answer(call, boss, made)
        assert call("PUT", boss, f"{REPLIES}/{made['id']}", _reply("pago", "A {clave}"))["own_variables"] == []
        call("PUT", boss, f"{REPLIES}/{made['id']}", _reply("pago", "A {clave}", **to))
        assert call("GET", seller, REPLIES)[0]["variables"] == []

    def test_deleted_and_made_again_is_another_question(self, call, boss, private, to, seller, reply):
        v = private()
        _answer(call, boss, call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201))
        call("DELETE", boss, f"{VARIABLES}/{v}", expected=204)
        private()
        assert reply()["own_variables"][0]["shared"] is None
        assert call("GET", seller, REPLIES)[0]["variables"] == []

    def test_one_already_shared_with_them_is_not_asked(self, call, boss, to, seller):
        call("POST", boss, VARIABLES, _variable("clave", "a la vista", **to), 201)
        made = call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        assert made["own_variables"] == []
        assert [v["value"] for v in call("GET", seller, REPLIES)[0]["variables"]] == ["a la vista"]

    def test_what_was_changed_in_a_chat_does_not_tell_it_either(
        self, call, boss, private, to, seller, bandeja, grant_permiso, rol_admin
    ):
        grant_permiso(rol_admin, "whatsapp.administrar")
        v = private()
        call("POST", boss, REPLIES, _reply("pago", "A {clave}", **to), 201)
        chat = bandeja["gbp"]
        call("PUT", boss, _values(chat), {"variable_id": v, "value": self.SECRET}, 204)
        assert call("GET", seller, _values(chat))["variables"] == {}
        call("PUT", seller, _values(chat), {"variable_id": v, "value": "x"}, 404)


class TestChangedValues:
    def test_the_name_stays_for_the_chat_and_whoever_replies_there(self, call, db, seller, colleague, bandeja):
        chat, other = bandeja["gbp"], bandeja["suelto"]
        empty = {"nombre": None, "variables": {}}
        assert call("GET", seller, _values(chat)) == empty
        call("PUT", seller, _values(chat), {"variable_id": None, "value": " Martina "}, 204)
        assert call("GET", colleague, _values(chat)) == {"nombre": "Martina", "variables": {}}
        call("PUT", colleague, _values(chat), {"variable_id": None, "value": "Tina"}, 204)
        assert call("GET", seller, _values(chat))["nombre"] == "Tina"
        assert call("GET", seller, _values(other)) == empty
        db.refresh(chat)
        assert chat.contact_name == "Martín"
        call("PUT", seller, _values(chat), {"variable_id": None, "value": None}, 204)
        assert call("GET", colleague, _values(chat)) == empty

    def test_a_variable_changed_in_a_chat(self, call, seller, colleague, boss, bandeja, active_user):
        chat, other = bandeja["gbp"], bandeja["suelto"]
        private = call("POST", seller, VARIABLES, _variable(), 201)["id"]
        in_reply = call("POST", boss, VARIABLES, _variable("alias", "demo.alias"), 201)["id"]
        _answer(call, boss, call("POST", boss, REPLIES, _reply("pago", "{alias}", user_ids=[active_user.id]), 201))
        for variable_id, value in ((private, "En la otra sucursal"), (in_reply, "otro.alias")):
            call("PUT", seller, _values(chat), {"variable_id": variable_id, "value": value}, 204)
        got = {"nombre": None, "variables": {str(private): "En la otra sucursal", str(in_reply): "otro.alias"}}
        assert call("GET", seller, _values(chat)) == got
        assert call("GET", seller, _values(other))["variables"] == {}
        # Somebody else's private variable: neither seen nor changed.
        assert call("GET", colleague, _values(chat))["variables"] == {}
        call("PUT", colleague, _values(chat), {"variable_id": private, "value": "x"}, 404)
        assert [v["value"] for v in _mine(call, seller)] == ["Av. Siempreviva 742"]
        call("DELETE", seller, f"{VARIABLES}/{private}", expected=204)
        assert call("GET", seller, _values(chat))["variables"] == {str(in_reply): "otro.alias"}

    def test_only_who_can_write_in_the_chat(self, call, db, seller, bandeja, active_user, rol_ventas, grant_permiso):
        chat = bandeja["de_beto"]
        body = {"variable_id": None, "value": "x"}
        call("GET", seller, _values(chat), expected=404)
        call("PUT", seller, _values(chat), body, 404)
        grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")  # reads it, still can't write there
        call("GET", seller, _values(chat), expected=403)
        call("PUT", seller, _values(chat), body, 403)
        active_user.sm_id = BETO
        db.flush()
        call("PUT", seller, _values(chat), body, 204)

    def test_a_familiar_chat_is_closed_to_the_rest(self, call, db, seller, bandeja):
        chat = bandeja["gbp"]
        body = {"variable_id": None, "value": "x"}
        call("PUT", seller, _values(chat), body, 204)
        db.add(WhatsappFamiliar(phone_id=chat.phone_id, numero=chat.peer_phone))
        db.flush()
        call("GET", seller, _values(chat), expected=404)
        call("PUT", seller, _values(chat), body, 404)

    def test_my_name_stays_for_me(self, call, seller, colleague):
        assert call("GET", seller, VARIABLES)["my_name"] is None
        call("PUT", seller, f"{VARIABLES}/my-name", {"value": "Caro"}, 204)
        call("PUT", seller, f"{VARIABLES}/my-name", {"value": "Caro de Ventas"}, 204)
        assert call("GET", seller, VARIABLES)["my_name"] == "Caro de Ventas"
        assert call("GET", colleague, VARIABLES)["my_name"] is None
        call("PUT", seller, f"{VARIABLES}/my-name", {"value": None}, 204)
        assert call("GET", seller, VARIABLES)["my_name"] is None

    @pytest.mark.parametrize("value", ["", " ", "a\x00b", "x" * 501])
    def test_wrong_values_are_refused(self, call, seller, bandeja, value):
        call("PUT", seller, _values(bandeja["gbp"]), {"variable_id": None, "value": value}, 422)
        call("PUT", seller, f"{VARIABLES}/my-name", {"value": value}, 422)
