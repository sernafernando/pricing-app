"""Variables with "{" in Mail (owner 30/12: "hacelo en mails también"): who already uses Mail has them, `{nombre}` is the
recipient's, and what is changed while writing stays for that address. Invented data."""

from __future__ import annotations

import pytest
from sqlalchemy import event

from app.models.text_variable import TextVariableMailValue
from tests.routers.test_mail_templates import QUOTE, SHARE, _headers, _user, rol_deposito  # noqa: F401
from app.models.tb_customer import TBCustomer
from app.services.mail import sugerencias
from tests.services.mail_sugerencias_escena import armar

LAURA = "laura@lopez.example.org"
VALUES = "/api/mail/text-values"


@pytest.fixture()
def seller(active_user, rol_ventas, grant_permiso) -> dict:
    grant_permiso(rol_ventas, "mail.ver")
    return _headers(active_user)


@pytest.fixture()
def other(db, rol_deposito) -> dict:  # noqa: F811
    """Uses Mail, with no mailbox of their own."""
    user = _user(db, "Otro", rol_deposito)
    db.commit()
    return _headers(user)


@pytest.fixture()
def call(client):
    def call(method: str, url: str, headers: dict, expected: int = 200, params=None, **json):
        r = client.request(method, url, headers=headers, params=params, **({"json": json} if json else {}))
        assert r.status_code == expected, r.text
        return r.json() if r.content else None

    return call


@pytest.fixture()
def values(call):
    return lambda headers, address=LAURA: call("GET", VALUES, headers, params={"address": address})


@pytest.fixture()
def put(call):
    def put(headers, value, variable_id=None, address=LAURA, expected=204):
        return call("PUT", VALUES, headers, expected, {"address": address}, variable_id=variable_id, value=value)

    return put


def _variable(call, headers, name="horario", value="De 9 a 18", **more) -> int:
    return call("POST", "/api/text-variables", headers, 201, name=name, value=value, **more)["id"]


class TestWhoUsesThem:
    def test_who_uses_mail_has_variables_without_any_whatsapp_permission(self, call, seller):
        _variable(call, seller)
        assert [v["name"] for v in call("GET", "/api/text-variables", seller)["variables"]] == ["horario"]

    def test_who_uses_neither_has_none(self, client, auth_headers):
        assert client.get("/api/text-variables", headers=auth_headers).status_code == 403
        assert client.get(VALUES, params={"address": LAURA}, headers=auth_headers).status_code == 403
        r = client.put(
            VALUES, params={"address": LAURA}, headers=auth_headers, json={"variable_id": None, "value": "x"}
        )
        assert r.status_code == 403

    def test_mail_alone_does_not_share_nor_reach_whatsapp(self, client, call, seller):
        call("POST", "/api/text-variables", seller, 403, name="a", value="b", user_ids=[1])
        assert client.get("/api/whatsapp/quick-replies", headers=seller).status_code == 403


class TestWhoItIsFor:
    def test_the_contact_from_my_mail_and_the_customer_only_with_its_permission(
        self, db, seller, values, active_user, rol_ventas, grant_permiso
    ):
        armar(db, active_user.id)
        assert values(seller) == {"contact": "Laura Gómez", "company": None, "nombre": None, "variables": {}}
        grant_permiso(rol_ventas, "clientes.ver")
        assert values(seller, "  LAURA@Lopez.example.org ")["company"] == "LÓPEZ HERMANOS SA"

    def test_nobody_known_and_never_from_a_mailbox_that_is_not_mine(self, db, seller, other, values, active_user):
        armar(db, active_user.id)
        assert values(seller, "nadie@example.org")["contact"] is None
        assert values(other)["contact"] is None

    def test_looking_up_one_address_says_what_the_whole_list_says(self, db, seller, grant_permiso, active_user):
        grant_permiso(active_user, "clientes.ver")
        grant_permiso(active_user, "administracion.ver_proveedores")
        armar(db, active_user.id)
        # written with spaces and capitals, and one that is part of a longer one
        db.add_all(
            TBCustomer(comp_id=1, bra_id=1, cust_id=900 + i, cust_name=f"Firma {i}", cust_email=email)
            for i, email in enumerate(
                ["  Ana_B@Firma.example.org ", "ana.ana_b@firma.example.org", "anaxb@firma.example.org"]
            )
        )
        db.flush()
        everyone = sugerencias._todas(db, active_user)
        assert {s.tipo for s in everyone.values() if s} == {"mail", "cliente", "proveedor", "usuario"}
        assert everyone["ana_b@firma.example.org"].empresa == "Firma 0"
        for address, known in everyone.items():
            assert sugerencias.de_direccion(db, active_user, f" {address.upper()}") == known

    @pytest.mark.parametrize("address", ["", "x" * 321, "laura", "a@b.co\x00"])
    def test_only_an_address(self, client, seller, address):
        assert client.get(VALUES, params={"address": address}, headers=seller).status_code == 422


class TestChangedValues:
    def test_a_changed_name_stays_for_that_address_whoever_writes(self, seller, other, values, put):
        put(seller, "Lau", address="Laura@LOPEZ.example.org")
        assert values(other)["nombre"] == "Lau"
        assert values(other, "una@lopez.example.org")["nombre"] is None
        put(other, "Laurita")
        assert values(seller)["nombre"] == "Laurita"
        put(seller, None)
        assert values(other)["nombre"] is None

    def test_a_changed_variable_stays_only_there_and_the_variable_is_the_same(self, call, seller, values, put):
        v = _variable(call, seller)
        put(seller, "De 9 a 13", v)
        assert values(seller)["variables"] == {str(v): "De 9 a 13"}
        assert call("GET", "/api/text-variables", seller)["variables"][0]["value"] == "De 9 a 18"

    def test_a_variable_that_is_not_mine_is_neither_changed_nor_told(self, db, call, seller, other, values, put):
        v = _variable(call, seller)
        put(seller, "De 9 a 13", v)
        put(other, "x", v, expected=404)
        assert values(other)["variables"] == {}
        assert db.query(TextVariableMailValue).one().value == "De 9 a 13"

    def test_deleting_the_variable_takes_its_values(self, call, seller, values, put):
        v = _variable(call, seller)
        put(seller, "De 9 a 13", v)
        call("DELETE", f"/api/text-variables/{v}", seller, 204)
        assert values(seller)["variables"] == {}

    @pytest.mark.parametrize("value", ["", "  ", "x" * 501, "a\x00"])
    def test_a_wrong_value_is_refused(self, seller, put, value):
        put(seller, value, expected=422)


class TestTemplates:
    @pytest.fixture()
    def boss(self, admin_user, rol_admin, grant_permiso) -> dict:
        for code in ("mail.ver", SHARE):
            grant_permiso(rol_admin, code)
        return _headers(admin_user)

    @pytest.fixture()
    def answer(self, call):
        def answer(headers, template, share=True, expected=204):
            [asked] = template["own_variables"]
            url = f"/api/mail/templates/{template['id']}/variables/{asked['id']}"
            to = {k: asked[k] for k in ("user_ids", "role_ids")}
            return call("PUT", url, headers, expected, share=share, **to)

        return answer

    def test_a_private_variable_goes_with_a_shared_template_only_after_its_owner_says_so(
        self,
        client,
        call,
        boss,
        other,
        values,
        put,
        answer,
        rol_deposito,  # noqa: F811
    ):
        v = _variable(call, boss, "numero", "valor-0012")
        _variable(call, boss, "sin_usar", "x")
        made = call("POST", "/api/mail/templates", boss, 201, **QUOTE, role_ids=[rol_deposito.id])
        assert [(o["name"], o["shared"], o["to"]) for o in made["own_variables"]] == [
            ("numero", None, ["rol Depósito"])
        ]
        put(boss, "valor-0099", v)
        for url, params in (("/api/mail/templates", None), ("/api/text-variables", None), (VALUES, {"address": LAURA})):
            assert "valor-00" not in client.get(url, params=params, headers=other).text
        put(other, "x", v, expected=404)
        answer(other, made, expected=404)  # only its owner

        answer(boss, made)
        [template] = call("GET", "/api/mail/templates", other)
        assert template["variables"] == [
            {"id": v, "name": "numero", "value": "valor-0012", "mine": False, "shared_by": "Admin User"}
        ]
        assert call("GET", "/api/text-variables", other)["variables"] == []  # it is not theirs to use elsewhere
        put(other, "0013", v)
        assert values(other)["variables"] == {str(v): "0013"}

        answer(boss, made, share=False)
        assert call("GET", "/api/mail/templates", other)[0]["variables"] == []

    def test_more_receivers_is_another_question(self, db, call, boss, other, answer, rol_deposito, active_user):  # noqa: F811
        _variable(call, boss, "numero", "0012")
        body = {**QUOTE, "role_ids": [rol_deposito.id]}
        made = call("POST", "/api/mail/templates", boss, 201, **body)
        answer(boss, made)
        url = f"/api/mail/templates/{made['id']}"
        call("PUT", url, boss, **{**body, "user_ids": [active_user.id]})
        assert call("GET", "/api/mail/templates", other)[0]["variables"] == []
        answer(boss, made, expected=409)

    def test_one_in_the_subject_added_by_somebody_else_is_asked_to_its_owner(
        self, call, seller, boss, rol_ventas, active_user, admin_user, grant_permiso
    ):
        grant_permiso(rol_ventas, SHARE)
        to = {"user_ids": [admin_user.id]}
        t = call("POST", "/api/mail/templates", seller, 201, **QUOTE, **to)
        _variable(call, seller, "secreta", "no se ve")
        changed = call("PUT", f"/api/mail/templates/{t['id']}", boss, **{**QUOTE, "subject": "Va {secreta}"}, **to)
        assert (changed["variables"], changed["own_variables"]) == ([], [])
        [mine] = call("GET", "/api/mail/templates", seller)
        assert [o["name"] for o in mine["own_variables"]] == ["secreta"]

    def test_what_mail_already_fills_in_is_never_a_users_variable(self, call, boss, rol_deposito):  # noqa: F811
        for name in ("empresa", "mail", "mi_mail"):
            _variable(call, boss, name, "otra cosa")
        body = {**QUOTE, "body": "{empresa} {mail} {mi_mail}", "subject": ""}
        made = call("POST", "/api/mail/templates", boss, 201, **body, role_ids=[rol_deposito.id])
        assert (made["variables"], made["own_variables"]) == ([], [])

    def test_the_list_takes_the_same_queries_with_one_template_or_many(self, db, call, seller):
        def queries() -> int:
            seen = []
            listen = lambda *a: seen.append(a[2])  # noqa: E731
            event.listen(db.get_bind(), "before_cursor_execute", listen)
            call("GET", "/api/mail/templates", seller)
            event.remove(db.get_bind(), "before_cursor_execute", listen)
            return len(seen)

        _variable(call, seller, "numero", "0012")
        call("POST", "/api/mail/templates", seller, 201, **QUOTE)
        one = queries()
        for i in range(5):
            call("POST", "/api/mail/templates", seller, 201, **{**QUOTE, "name": f"T{i}"})
        assert queries() == one
