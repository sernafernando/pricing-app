"""What a person changes in a customer reaches Odoo with their own key (odoo-roadmap N), through the app's own routes and
its worker. Odoo is a stand-in with the addon's own rules; nothing leaves the test. Invented data."""

# ruff: noqa: F811 - the imported fixtures are used as arguments

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import update

from app.core.config import settings
from app.mcp import lectura, tools
from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteContacto
from app.models.cliente_correccion import ClienteCorreccion
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje
from app.models.notificacion import Notificacion
from app.models.odoo_cliente import OdooCliente
from app.models.odoo_customer_edit import OdooCustomerEdit
from app.models.rol import Rol
from app.models.tb_customer import TBCustomer
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.models.whatsapp import WhatsappChat, WhatsappPhone
from app.services import whatsapp_alta
from app.services.odoo import clientes, credenciales, customer_edits, own_key, sync
from app.services.odoo.rpc import OdooCredencialesInvalidas, OdooNoResponde, OdooPermiso
from app.workers.context import WorkerContext
from app.workers.handlers import odoo_clientes
from app.workers.handlers.odoo_sync import MAX_INTENTOS
from tests.conftest import make_access_token
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.services.odoo.test_odoo_clientes_addon import customers as addon

pytestmark = pytest.mark.postgres

CUSTOMER, NOT_IN_ODOO, CONTACT = 100, 200, 900
CARD = f"/api/clientes/{CUSTOMER}"
CONTACTS, TAKE = f"{CARD}/contactos", f"{CARD}/waiting-changes/take"
EDIT, EDIT_CONTACT, LINK, CREATE = "clientes.editar", "clientes.editar_contacto", "whatsapp.vincular", "clientes.crear"
FIELDS = ("name", "email", "phone", "street", "city", "zip")


class Odoo:
    """One contact, and who wrote what. `fails`: every call raises it. `meanwhile`: runs while Odoo answers."""

    def __init__(self) -> None:
        self.contact = dict.fromkeys(FIELDS, False) | {"name": "Cliente Demo", "email": "demo@example.com"}
        self.wrote: list[tuple[int, dict]] = []
        self.fails: Exception | None = None
        self.meanwhile = None
        self.has_user = False

    def execute_kw(self, who, model, method, args=(), kwargs=None, timeout=None):
        if self.fails:
            raise self.fails
        assert (model, who.key) == ("res.partner", f"key-{who.uid}")
        if method == "pricing_new_customer":
            self.wrote.append((who.uid, {"new": args[0]["pricing_cust_id"]}))
            return 901
        assert method == "pricing_edit_customer"
        number, values = args
        addon.check([{**values, addon.NUMBER: number}], FIELDS)
        assert number == CUSTOMER
        changed = addon.changes(self.contact, values)
        kept = [f for f in addon.ACCESS if f in changed] if self.has_user else []
        for field in kept:
            del changed[field]
        if changed:
            self.contact |= changed
            self.wrote.append((who.uid, changed))
        if self.meanwhile:
            self.meanwhile()
        return {"changed": bool(changed), "kept": kept}


@pytest.fixture(autouse=True)
def odoo(db, monkeypatch) -> Odoo:
    fake = Odoo()

    @contextmanager
    def same_session() -> Iterator:
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise

    for module in ("odoo.clientes", "odoo.customer_edits", "odoo.clientes_carga"):
        monkeypatch.setattr(f"app.services.{module}.get_background_db", same_session)
    monkeypatch.setattr(odoo_clientes, "get_background_db", same_session)
    monkeypatch.setattr(customer_edits, "cliente", lambda: fake)
    monkeypatch.setattr(clientes, "cliente", lambda: fake)
    monkeypatch.setattr(odoo_clientes.partner, "configurado", lambda: True)
    monkeypatch.setattr(own_key, "renovar_clave", lambda db, user: False)
    monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "ODOO_SALES_OWN_KEYS_ON", True)
    monkeypatch.setattr(settings, "ODOO_CUSTOMER_EDITS_OWN_KEYS_ON", True)
    return fake


@pytest.fixture(autouse=True)
def world(db, active_user, rol_ventas, grant_permiso) -> None:
    for code in (credenciales.PERMISO_USAR, EDIT, EDIT_CONTACT, LINK, "clientes.ver", "mail.ver"):
        grant_permiso(rol_ventas, code)
    db.add_all(
        [
            TBCustomer(comp_id=1, cust_id=CUSTOMER, cust_name="Cliente Demo", cust_email="demo@example.com"),
            TBCustomer(comp_id=1, cust_id=NOT_IN_ODOO, cust_name="Otro Demo"),
            OdooCliente.desde_gbp(
                CUSTOMER, origen="alta", nombre="Demo", documento_tipo="DNI", documento="12345678",
                odoo_partner_id=CONTACT, odoo_estado="creado",
            ),
        ]
    )  # fmt: skip
    credenciales.guardar_credencial(db, active_user.id, 77, "key-77", None)
    db.commit()


@pytest.fixture()
def call(client, db):
    """`call(user, method, url, status, **json)`. As in the app, what a refused request changed is lost."""

    def _call(user, method: str, url: str, status: int = 200, **json):
        headers = {"Authorization": f"Bearer {make_access_token(user)}"}
        r = client.request(method, url, headers=headers, **({"json": json} if json else {}))
        assert r.status_code == status, r.text
        if status >= 400:
            db.rollback()
        return r.json()

    return _call


@pytest.fixture()
def person(db, grant_permiso):
    """Another person, with these permissions and their own key, unless `uid` is None."""

    def _person(name: str, *codes: str, uid: int | None) -> Usuario:
        role = Rol(codigo=name.upper(), nombre=name, es_sistema=False, orden=50, activo=True)
        db.add(role)
        db.flush()
        for code in (credenciales.PERMISO_USAR, "clientes.ver", *codes):
            grant_permiso(role, code)
        user = Usuario(
            username=name, email=f"{name}@example.com", nombre=name, password_hash="x", rol=RolUsuario.VENTAS,
            rol_id=role.id, auth_provider=AuthProvider.LOCAL, activo=True,
        )  # fmt: skip
        db.add(user)
        db.flush()
        if uid:
            credenciales.guardar_credencial(db, user.id, uid, f"key-{uid}", None)
        db.commit()
        return user

    return _person


def _work(db) -> dict:
    """The worker once, with everything that waits due."""
    past = datetime.now(UTC) - timedelta(minutes=1)
    db.execute(update(OdooCustomerEdit).values(next_attempt_at=past))
    db.execute(update(OdooCliente).values(odoo_proximo_intento_el=past))
    db.commit()
    detail = odoo_clientes.OdooClientesHandler().run(
        WorkerContext(deadline=datetime.now(UTC) + timedelta(minutes=1))
    ).detail  # fmt: skip
    db.expire_all()
    return detail


def _waiting(db) -> dict[str, tuple[str, int | None]]:
    db.expire_all()
    return {e.field: (e.value, e.sender_id) for e in db.query(OdooCustomerEdit)}


def _lose_key(db, user) -> None:
    credenciales.revocar_credencial(db, user.id)
    db.commit()


def _bells(db) -> list[str]:
    return [n.mensaje for n in db.query(Notificacion).filter_by(tipo=clientes.TIPO_AVISO)]


# --- Who may write ------------------------------------------------------------------------------------------------


def test_a_change_goes_with_the_key_of_who_made_it_and_only_what_changed(call, db, odoo, active_user) -> None:
    card = call(active_user, "PATCH", CARD, cust_name="Cliente Demo", cust_phone1="11 0000-0000", cust_city="Rosario")
    assert card["waiting_changes"] == [
        {"what": what, "by": active_user.nombre, "without_key": False, "can_take": False, "needs_admin": False}
        for what in ("phone", "city")
    ]
    assert odoo.wrote == []
    assert _work(db)["edits"] == 1
    assert odoo.wrote == [(77, {"phone": "11 0000-0000", "city": "Rosario"})]
    assert (_waiting(db), call(active_user, "GET", CARD)["waiting_changes"]) == ({}, [])
    assert (_work(db)["edits"], len(odoo.wrote)) == (0, 1)


def test_saving_the_same_leaves_nothing_waiting(call, db, active_user) -> None:
    call(active_user, "PATCH", CARD, cust_name="Cliente Demo", cust_email="demo@example.com")
    assert _waiting(db) == {}


def _mail(db, user) -> MailMensaje:
    box = MailBuzon(
        direccion="ventas@example.com", nombre="Ventas", imap_host="x", imap_puerto=993, smtp_host="x",
        smtp_puerto=465, usuario="ventas@example.com", password_cifrada=b"x",
    )  # fmt: skip
    db.add(box)
    db.flush()
    db.add(MailBuzonAsignacion(buzon_id=box.id, usuario_id=user.id))
    sender = "nuevo@example.com"
    mail = MailMensaje(
        buzon_id=box.id, carpeta="INBOX", uidvalidity=1, uid=1, entrante=True, de=sender, contraparte=sender,
        para=[box.direccion], cc=[],
    )  # fmt: skip
    db.add(mail)
    db.commit()
    return mail


def _chat(db) -> WhatsappChat:
    phone = WhatsappPhone(session="Demo", label="Demo")
    db.add(phone)
    db.flush()
    number = "5491100000001"
    chat = WhatsappChat(phone_id=phone.id, chat_key=number, jid=f"{number}@c.us", peer_phone=number, is_group=False)
    db.add(chat)
    db.commit()
    return chat


@pytest.mark.parametrize(
    ("without", "status", "problem"),
    [("key", 403, "no_key"), ("permission", 403, "no_permission"), ("secret", 503, "not_configured")],
)
def test_without_a_key_nothing_is_saved_by_any_way(
    call, db, odoo, active_user, person, monkeypatch, without, status, problem
) -> None:
    contact = ClienteContacto(
        cust_id=CUSTOMER, tipo="telefono", valor="11 1111-1111", valor_normalizado="1111111111", fuente="manual"
    )
    db.add(contact)
    mail, chat = _mail(db, active_user), _chat(db)
    chat_id, mail_id, contact_id = chat.id, mail.id, contact.id
    if without == "key":
        _lose_key(db, active_user)
    elif without == "secret":
        monkeypatch.setattr(settings, "ODOO_CREDENTIALS_KEYS", "")
    else:
        monkeypatch.setattr(credenciales, "verificar_permiso", lambda db, user, code: False)
    for method, url, body in (
        ("PATCH", CARD, {"cust_name": "Cambiado"}),
        ("POST", CONTACTS, {"tipo": "telefono", "valor": "11 2222-2222"}),
        ("DELETE", f"{CONTACTS}/{contact_id}", {}),
        ("POST", f"/api/whatsapp/chats/{chat_id}/vincular", {"cust_id": NOT_IN_ODOO}),
        ("POST", f"/api/mail/mensajes/{mail_id}/vincular", {"cliente_cust_id": NOT_IN_ODOO}),
        ("POST", "/api/mail/acciones/vincular", {"ids": [mail_id], "cliente_cust_id": NOT_IN_ODOO}),
    ):
        answer = call(active_user, method, url, status, **body)
        assert (answer["codigo"], answer["problem"]) == ("sin_clave_odoo", problem), url
        assert answer["detail"].startswith(customer_edits.NEEDS_KEY)
    db.expire_all()
    assert db.query(TBCustomer.cust_name).filter_by(cust_id=CUSTOMER).scalar() == "Cliente Demo"
    assert (db.query(ClienteCorreccion).count(), _waiting(db)) == (0, {})
    assert [(c.id, c.borrado_at) for c in db.query(ClienteContacto)] == [(contact_id, None)]
    assert db.get(WhatsappChat, chat_id).cust_id is None and db.get(MailMensaje, mail_id).cliente_cust_id is None
    assert odoo.wrote == []


def test_a_phone_added_by_linking_a_chat_goes_too_and_undoing_it_empties_it(call, db, odoo, active_user) -> None:
    link = f"/api/whatsapp/chats/{_chat(db).id}"
    call(active_user, "POST", f"{link}/vincular", cust_id=CUSTOMER)
    _work(db)
    call(active_user, "DELETE", f"{link}/vinculo?quitar_contacto=true")
    _work(db)
    assert [uid for uid, _ in odoo.wrote] == [77, 77]
    assert odoo.wrote[0][1]["phone"].startswith("+549") and odoo.wrote[1][1] == {"phone": False}


def test_one_that_is_not_in_odoo_needs_the_key_and_goes_whole_with_the_load(call, db, active_user) -> None:
    call(active_user, "PATCH", f"/api/clientes/{NOT_IN_ODOO}", cust_name="Cambiado")
    assert _waiting(db) == {}
    _lose_key(db, active_user)
    call(active_user, "PATCH", f"/api/clientes/{NOT_IN_ODOO}", 403, cust_name="Otra vez")


@pytest.mark.parametrize("off", ["ODOO_SALES_OWN_KEYS_ON", "ODOO_CUSTOMER_EDITS_OWN_KEYS_ON"])
def test_with_a_switch_off_it_is_as_before(call, db, odoo, active_user, monkeypatch, off) -> None:
    monkeypatch.setattr(settings, off, False)
    _lose_key(db, active_user)
    card = call(active_user, "PATCH", CARD, cust_name="Cambiado")
    assert (card["cust_name"], card["waiting_changes"], _waiting(db)) == ("Cambiado", [], {})
    call(active_user, "POST", CONTACTS, 201, tipo="telefono", valor="11 2222-2222")
    assert "edits" not in _work(db)
    assert odoo.wrote == []


@pytest.mark.parametrize("code", sorted(sync.PERMISOS_EDITAR_CLIENTES))
def test_the_group_that_edits_follows_each_permission_and_the_switch(db, person, monkeypatch, code) -> None:
    user = person("ana", code, uid=None)
    assert sync.GRUPO_EDITAR_CLIENTES in sync.grupos_odoo(db, user)
    assert sync.GRUPO_EDITAR_CLIENTES not in sync.grupos_odoo(db, person("beto", uid=None))
    monkeypatch.setattr(settings, "ODOO_CUSTOMER_EDITS_OWN_KEYS_ON", False)
    assert sync.GRUPO_EDITAR_CLIENTES not in sync.grupos_odoo(db, user)


@pytest.mark.parametrize("code", [CREATE, EDIT, EDIT_CONTACT, LINK])
def test_whoever_needs_the_key_can_ask_for_it(call, person, code) -> None:
    call(person("ana", code, uid=None), "POST", "/api/clientes/alta/odoo-key", 503)
    call(person("beto", uid=None), "POST", "/api/clientes/alta/odoo-key", 403)


# --- Two values ---------------------------------------------------------------------------------------------------


def test_the_last_person_to_change_a_field_is_the_one_that_sends_it(call, db, odoo, active_user, person) -> None:
    ana = person("ana", EDIT, uid=78)
    call(active_user, "PATCH", CARD, cust_city="Rosario", cust_zip="2000")
    call(ana, "PATCH", CARD, cust_city="Funes")
    assert _waiting(db) == {"city": ("Funes", ana.id), "zip": ("2000", active_user.id)}
    assert _work(db)["edits"] == 2
    assert sorted(odoo.wrote) == [(77, {"zip": "2000"}), (78, {"city": "Funes"})]


def test_one_changed_while_odoo_answers_still_goes(call, db, odoo, active_user) -> None:
    call(active_user, "PATCH", CARD, cust_city="Rosario")

    def again() -> None:
        odoo.meanwhile = None
        call(active_user, "PATCH", CARD, cust_city="Funes")

    odoo.meanwhile = again
    _work(db)
    assert _waiting(db) == {"city": ("Funes", active_user.id)}
    _work(db)
    assert (odoo.contact["city"], _waiting(db)) == ("Funes", {})


def test_a_field_gbp_changed_meanwhile_is_no_longer_theirs(call, db, odoo, active_user) -> None:
    call(active_user, "PATCH", CARD, cust_city="Rosario", cust_zip="2000")
    db.execute(update(TBCustomer).where(TBCustomer.cust_id == CUSTOMER).values(cust_city="De GBP"))
    db.commit()
    assert [w["what"] for w in call(active_user, "GET", CARD)["waiting_changes"]] == ["zip"]
    _work(db)
    assert (odoo.wrote, _waiting(db)) == ([(77, {"zip": "2000"})], {})


# --- When it does not go ------------------------------------------------------------------------------------------


def test_while_odoo_fails_it_is_tried_again_and_told_once(call, db, odoo, active_user, person) -> None:
    person("admin_odoo", credenciales.PERMISO_GESTIONAR, uid=None)
    call(active_user, "PATCH", CARD, cust_city="Rosario")
    odoo.fails = OdooNoResponde("res.partner.pricing_edit_customer", "secret")
    for _ in range(MAX_INTENTOS + 1):
        detail = _work(db)
        assert (detail["edits"], detail["edits_failed"]) == (0, 1)
    row = db.query(OdooCustomerEdit).one()
    assert (row.attempts, "secret" in row.last_error) == (MAX_INTENTOS + 1, False)
    assert row.next_attempt_at > datetime.now(UTC)
    (bell,) = _bells(db)
    assert "Se sigue intentando" in bell
    odoo.fails = None
    _work(db)
    assert (odoo.wrote, _waiting(db)) == ([(77, {"city": "Rosario"})], {})


@pytest.fixture()
def stuck(call, db, odoo, active_user, person) -> None:
    """What `active_user` changed waits: their key stopped working before it went."""
    person("admin_odoo", credenciales.PERMISO_GESTIONAR, uid=None)
    call(active_user, "PATCH", CARD, cust_city="Rosario")
    odoo.fails = OdooCredencialesInvalidas("res.partner.pricing_edit_customer", "secret")
    for _ in range(3):
        assert _work(db)["edits_failed"] == 1
    odoo.fails = None


@pytest.mark.parametrize("taken", [True, False])
def test_without_the_group_in_odoo_somebody_else_can_take_it(call, db, odoo, active_user, person, taken) -> None:
    ana = person("ana", EDIT, uid=78)
    call(active_user, "PATCH", CARD, cust_city="Rosario")
    odoo.fails = OdooPermiso("res.partner.pricing_edit_customer", "secret")
    _work(db)
    assert db.query(OdooCustomerEdit).one().attempts == 0
    odoo.fails = None
    if taken:
        call(ana, "POST", TAKE)
    _work(db)  # or they got it back
    assert odoo.wrote == [(78 if taken else 77, {"city": "Rosario"})]


def test_only_the_email_of_a_contact_with_an_odoo_user_waits_for_an_administrator(
    call, db, odoo, active_user, person
) -> None:
    person("admin_odoo", credenciales.PERMISO_GESTIONAR, uid=None)
    ana = person("ana", EDIT, uid=78)
    call(active_user, "PATCH", CARD, cust_city="Rosario", cust_email="new@example.com")
    odoo.has_user = True
    for _ in range(2):
        _work(db)
    assert odoo.wrote == [(77, {"city": "Rosario"})] and odoo.contact["email"] == "demo@example.com"
    assert [(row.field, row.attempts) for row in db.query(OdooCustomerEdit)] == [("email", 0)]
    (told,) = _bells(db)  # once
    assert "su contacto tiene un usuario de Odoo" in told and str(CUSTOMER) in told and "example.com" not in told
    (waits,) = call(ana, "GET", CARD)["waiting_changes"]
    assert (waits["what"], waits["needs_admin"], waits["without_key"], waits["can_take"]) == (
        "email",
        True,
        False,
        False,
    )
    call(ana, "POST", TAKE, 409)

    odoo.contact["email"] = "new@example.com"  # the administrator, in Odoo
    _work(db)
    assert call(ana, "GET", CARD)["waiting_changes"] == [] and len(odoo.wrote) == 1


def test_another_change_made_meanwhile_does_not_wait_for_the_administrator(call, db, odoo, active_user) -> None:
    call(active_user, "PATCH", CARD, cust_city="Rosario", cust_email="new@example.com")
    odoo.has_user = True

    def once() -> None:
        odoo.meanwhile = None
        call(active_user, "PATCH", CARD, cust_city="Funes")

    odoo.meanwhile = once
    _work(db)
    waits = {w["what"]: w["needs_admin"] for w in call(active_user, "GET", CARD)["waiting_changes"]}
    assert waits == {"city": False, "email": True}


def test_the_chat_a_customer_was_created_from_is_linked_and_its_phone_waits_for_the_key(db, odoo, person) -> None:
    """The customer exists already: without a key its phone waits, and nothing is refused."""
    creator = person("sin_clave", LINK, uid=None)
    chat = _chat(db)
    assert whatsapp_alta.vincular_chat(db, chat.id, CUSTOMER, creator.id) == chat.id
    db.commit()
    assert db.query(ClienteContacto).filter_by(cust_id=CUSTOMER).count() == 1
    assert [(row.field, row.sender_id) for row in db.query(OdooCustomerEdit)] == [("phone", creator.id)]
    assert "1100000001" in db.query(OdooCustomerEdit).one().value
    _work(db)
    assert odoo.wrote == []


def test_the_mcp_does_not_say_who_made_a_change(call, db, active_user) -> None:
    call(active_user, "PATCH", CARD, cust_city="Rosario")
    card = call(active_user, "GET", CARD)
    assert card["waiting_changes"][0]["by"] == active_user.nombre
    (waits,) = tools.drop_keys(card, lectura.LECTURA["cliente"].drop_keys)["waiting_changes"]
    assert "by" not in waits and waits["what"] == "city"


def test_one_changed_while_it_is_being_read_is_not_taken_for_replaced(call, db, odoo, active_user, monkeypatch) -> None:
    call(active_user, "PATCH", CARD, cust_city="Rosario")
    read, again = customer_edits._values, [True]

    def and_then_it_changes(*args) -> dict:
        values = read(*args)
        if again and again.pop():
            call(active_user, "PATCH", CARD, cust_city="Funes")
        return values

    monkeypatch.setattr(customer_edits, "_values", and_then_it_changes)
    customer_edits.send(CUSTOMER, active_user.id)
    assert _waiting(db) == {"city": ("Funes", active_user.id)}


def test_who_lost_the_key_sends_it_once_they_have_another(stuck, call, db, odoo, active_user) -> None:
    (bell,) = _bells(db)
    assert "Pasarlo a mi nombre" in bell
    assert db.query(OdooCustomerEdit).one().attempts == 0
    theirs = {"what": "city", "by": active_user.nombre, "without_key": True, "can_take": False, "needs_admin": False}
    assert call(active_user, "GET", CARD)["waiting_changes"] == [theirs]
    call(active_user, "POST", TAKE, 409)
    credenciales.guardar_credencial(db, active_user.id, 77, "key-77", None)
    _work(db)
    assert odoo.wrote == [(77, {"city": "Rosario"})]


def test_another_person_who_may_edit_takes_it_with_their_key(stuck, call, db, odoo, active_user, person) -> None:
    only_reads, only_contacts = person("lee", uid=80), person("contactos", EDIT_CONTACT, uid=81)
    creates, keyless, ana = person("crea", CREATE, uid=82), person("sin", EDIT, uid=None), person("ana", EDIT, uid=78)
    for user in (only_reads, only_contacts, creates):
        assert [w["can_take"] for w in call(user, "GET", CARD)["waiting_changes"]] == [False]
    call(only_reads, "POST", TAKE, 403)
    call(only_contacts, "POST", TAKE, 403)
    call(creates, "POST", TAKE, 409)
    assert call(keyless, "POST", TAKE, 403)["codigo"] == "sin_clave_odoo"
    assert _waiting(db) == {"city": ("Rosario", active_user.id)}
    assert [w["can_take"] for w in call(ana, "GET", CARD)["waiting_changes"]] == [True]
    assert call(ana, "POST", TAKE) == [
        {"what": "city", "by": "ana", "without_key": False, "can_take": False, "needs_admin": False}
    ]
    call(ana, "POST", TAKE, 409)
    _work(db)
    assert odoo.wrote == [(78, {"city": "Rosario"})]
    (audit,) = db.query(Auditoria).filter_by(tipo_accion=TipoAccion.CUSTOMER_CHANGES_TAKEN)
    assert (audit.usuario_id, audit.valores_anteriores) == (ana.id, {"city": active_user.id})
    assert audit.valores_nuevos == {"city": ana.id}


def test_what_a_deleted_user_left_waits_for_somebody(call, db, odoo, person, admin_user) -> None:
    person("admin_odoo", credenciales.PERMISO_GESTIONAR, uid=None)
    left, ana = person("se_fue", EDIT, uid=79), person("ana", EDIT, CREATE, uid=78)
    call(left, "PATCH", CARD, cust_city="Rosario")
    db.add(
        OdooCliente.desde_gbp(
            NOT_IN_ODOO, origen="alta", nombre="Otro", documento_tipo="DNI", documento="23456789",
            creado_por_usuario_id=left.id,
        )
    )  # fmt: skip
    credenciales.revocar_credencial(db, left.id)
    db.commit()
    call(admin_user, "DELETE", f"/api/usuarios/{left.id}")
    for _ in range(2):
        _work(db)
    assert odoo.wrote == []
    told = _bells(db)
    assert len(told) == 2 and all("Pasarlo a mi nombre" in bell for bell in told)  # one each
    assert all(any(str(number) in bell for bell in told) for number in (CUSTOMER, NOT_IN_ODOO))
    for number, what in ((CUSTOMER, "city"), (NOT_IN_ODOO, "creation")):
        url = f"/api/clientes/{number}"
        waits = {"what": what, "by": None, "without_key": True, "can_take": True, "needs_admin": False}
        assert call(ana, "GET", url)["waiting_changes"] == [waits]
        call(ana, "POST", f"{url}/waiting-changes/take")
    _work(db)
    assert sorted(odoo.wrote, key=str) == [(78, {"city": "Rosario"}), (78, {"new": NOT_IN_ODOO})]
