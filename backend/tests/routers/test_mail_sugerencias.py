"""Address suggestions of Para / CC / CCO (owner 23/12: "sí, que sugiera direcciones"): who the user wrote to or heard
from in the mailboxes they read, plus customers, suppliers and Pricing users. Never from another mailbox, never a
customer or supplier their permisos hide."""

from __future__ import annotations

import pytest

from app.models.mail_buzon import MailBuzonAsignacion
from app.models.permiso import Permiso, RolPermisoBase
from tests.services.mail_sugerencias_escena import armar

URL = "/api/mail/sugerencias"


@pytest.fixture()
def pedir(client, db, auth_headers, active_user, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "mail.ver")
    armar(db, active_user.id)

    def pedir(q: str) -> list[dict]:
        r = client.get(URL, params={"q": q}, headers=auth_headers)
        assert r.status_code == 200, r.text
        return r.json()

    return pedir


def _dirs(filas: list[dict]) -> list[str]:
    return [f["direccion"] for f in filas]


def test_the_most_used_and_recent_first_only_from_my_mailboxes(pedir):
    # "secreto@" is only in a mailbox that is not mine; three mails of years ago weigh less than one of this week.
    assert _dirs(pedir("lopez")) == [
        "laura@lopez.example.org",
        "una@lopez.example.org",
        "viejo@lopez.example.org",
    ]


@pytest.mark.parametrize("q", ["laura gomez", "GÓMEZ", "gomez lau", "laura@lop"])
def test_matches_name_and_address_without_case_accents_or_order(pedir, q):
    assert pedir(q) == [
        {"direccion": "laura@lopez.example.org", "nombre": "Laura Gómez", "empresa": None, "tipo": "mail"}
    ]


def test_every_recipient_counts_and_never_my_own_mailbox(pedir):
    assert sorted(_dirs(pedir("varios.example"))) == [
        "copia@varios.example.org",
        "directo@varios.example.org",
        "oculta@varios.example.org",
        "segundo@varios.example.org",
    ]
    assert _dirs(pedir("ventas@example.com")) == []


def test_losing_a_mailbox_or_a_permiso_counts_on_the_next_search(pedir, db, active_user, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "clientes.ver")
    assert pedir("laura hermanos")[0]["empresa"] == "LÓPEZ HERMANOS SA"
    permiso = db.query(Permiso.id).filter_by(codigo="clientes.ver").scalar_subquery()
    db.query(RolPermisoBase).filter(RolPermisoBase.permiso_id == permiso).delete(synchronize_session=False)
    db.commit()
    assert pedir("laura hermanos") == []  # the kept mail never learned whose customer it is
    assert pedir("laura")[0]["empresa"] is None
    db.query(MailBuzonAsignacion).filter_by(usuario_id=active_user.id).delete()
    db.commit()
    assert pedir("laura") == []


def test_automatic_senders_broken_addresses_and_spam_are_out(pedir):
    assert pedir("avisos") == []


def test_customers_only_with_their_permiso(pedir, rol_ventas, grant_permiso):
    assert pedir("nunez") == []
    assert pedir("hermanos") == []  # nor does the mail's own address tell whose customer it is
    grant_permiso(rol_ventas, "clientes.ver")
    assert pedir("nuñez") == [
        {"direccion": d, "nombre": None, "empresa": "Núñez Computación", "tipo": "cliente"}
        for d in ("info@nunez.example.org", "pagos@nunez.example.org")
    ]
    assert pedir("lopez hermanos") == [  # the person of the mail, with the customer's name: once
        {
            "direccion": "laura@lopez.example.org",
            "nombre": "Laura Gómez",
            "empresa": "LÓPEZ HERMANOS SA",
            "tipo": "cliente",
        }
    ]


def test_the_company_shows_also_when_only_the_person_matches(pedir, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "clientes.ver")
    assert [(f["nombre"], f["empresa"]) for f in pedir("gomez")] == [("Laura Gómez", "LÓPEZ HERMANOS SA")]


@pytest.mark.parametrize("permiso", ["administracion.ver_proveedores", "administracion.ver_ordenes_compra"])
def test_suppliers_only_with_a_permiso_that_reads_them(pedir, rol_ventas, grant_permiso, permiso):
    assert pedir("mayorista") == []
    grant_permiso(rol_ventas, permiso)
    assert pedir("mayorista") == [
        {
            "direccion": "marta@sur.example.org",
            "nombre": "Marta Ríos",
            "empresa": "Mayorista Sur",
            "tipo": "proveedor",
        },
        {"direccion": "ventas@sur.example.org", "nombre": None, "empresa": "Mayorista Sur", "tipo": "proveedor"},
    ]


def test_active_pricing_users(pedir):
    assert pedir("sofia") == [
        {"direccion": "sofia0@example.com", "nombre": "Sofía Depósito", "empresa": None, "tipo": "usuario"}
    ]


@pytest.mark.parametrize("q", ["%%", "__", "\\\\"])
def test_wildcards_are_plain_text(pedir, rol_ventas, grant_permiso, q):
    grant_permiso(rol_ventas, "clientes.ver")
    assert pedir(q) == []


def test_needs_the_mail_permiso_and_two_letters(client, auth_headers, rol_ventas, grant_permiso):
    assert client.get(URL, params={"q": "la"}, headers=auth_headers).status_code == 403
    grant_permiso(rol_ventas, "mail.ver")
    assert client.get(URL, params={"q": "l"}, headers=auth_headers).status_code == 422
