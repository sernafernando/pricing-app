"""Mail domains (handoffs/mail-dominios-servidor-tarea.md): `mail.administrar` loads each domain's IMAP and SMTP
server once, with a "the address is the user" flag, so a new mailbox of that domain is filled from it. Security is
the port's (IMAP 993 SSL; SMTP 465 SSL or 587 STARTTLS). Editing a domain never touches the mailboxes already
loaded. Invented data."""

from __future__ import annotations

import pytest

from app.models.mail_buzon import MailBuzon
from app.models.mail_dominio import MailDominio

LISTA = "/api/mail/dominios"
UNO = "/api/mail/dominios/{}"
ALTA = {
    "dominio": "Example.com",
    "imap_host": "imap.example.com",
    "imap_puerto": 993,
    "smtp_host": "smtp.example.com",
    "smtp_puerto": 587,
    "usuario_es_direccion": True,
}


@pytest.fixture()
def owner(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, "mail.administrar")


def _buzon(db, direccion: str, smtp_host: str = "smtp.example.com") -> MailBuzon:
    b = MailBuzon(
        direccion=direccion,
        nombre="Ventas",
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host=smtp_host,
        smtp_puerto=465,
        usuario=direccion,
        password_cifrada=b"token-inventado",
    )
    db.add(b)
    db.flush()
    return b


def _alta(client, headers, **cambios) -> dict:
    r = client.post(LISTA, json={**ALTA, **cambios}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


class TestPermiso:
    def test_without_mail_administrar_every_endpoint_is_403(self, client, auth_headers) -> None:
        assert client.get(LISTA, headers=auth_headers).status_code == 403
        assert client.post(LISTA, json=ALTA, headers=auth_headers).status_code == 403
        assert client.put(UNO.format(1), json=ALTA, headers=auth_headers).status_code == 403
        assert client.delete(UNO.format(1), headers=auth_headers).status_code == 403


class TestAbm:
    def test_create_lowercases_the_domain_and_lists_it_with_its_mailboxes(
        self, client, db, admin_auth_headers, owner
    ) -> None:
        _buzon(db, "ventas@example.com")
        _buzon(db, "otro@otro.com")
        creado = _alta(client, admin_auth_headers)
        assert creado["dominio"] == "example.com"
        assert creado["usuario_es_direccion"] is True
        (fila,) = client.get(LISTA, headers=admin_auth_headers).json()
        assert (fila["dominio"], fila["buzones"]) == ("example.com", 1)

    def test_an_at_sign_in_front_is_dropped_and_a_bad_domain_is_422(self, client, admin_auth_headers, owner) -> None:
        assert _alta(client, admin_auth_headers, dominio="@Example.com")["dominio"] == "example.com"
        for malo in ("sin-punto", "ana@example.com", "a b.com", ""):
            assert client.post(LISTA, json={**ALTA, "dominio": malo}, headers=admin_auth_headers).status_code == 422

    def test_only_the_tls_ports_are_taken(self, client, admin_auth_headers, owner) -> None:
        assert client.post(LISTA, json={**ALTA, "imap_puerto": 143}, headers=admin_auth_headers).status_code == 422
        assert client.post(LISTA, json={**ALTA, "smtp_puerto": 25}, headers=admin_auth_headers).status_code == 422

    def test_the_same_domain_twice_is_409(self, client, admin_auth_headers, owner) -> None:
        _alta(client, admin_auth_headers)
        r = client.post(LISTA, json={**ALTA, "dominio": "EXAMPLE.com"}, headers=admin_auth_headers)
        assert r.status_code == 409
        assert r.json()["error"]["message"] == "Ya hay un dominio example.com"

    def test_editing_a_domain_leaves_its_mailboxes_as_they_are(self, client, db, admin_auth_headers, owner) -> None:
        buzon = _buzon(db, "ventas@example.com")
        creado = _alta(client, admin_auth_headers)
        r = client.put(
            UNO.format(creado["id"]), json={**ALTA, "smtp_host": "mail.example.com"}, headers=admin_auth_headers
        )
        assert r.status_code == 200, r.text
        assert r.json()["smtp_host"] == "mail.example.com"
        db.refresh(buzon)
        assert buzon.smtp_host == "smtp.example.com"

    def test_deleting_a_domain_keeps_its_mailboxes(self, client, db, admin_auth_headers, owner) -> None:
        _buzon(db, "ventas@example.com")
        creado = _alta(client, admin_auth_headers)
        assert client.delete(UNO.format(creado["id"]), headers=admin_auth_headers).status_code == 204
        assert db.query(MailDominio).count() == 0
        assert db.query(MailBuzon).count() == 1

    def test_an_unknown_domain_is_404(self, client, admin_auth_headers, owner) -> None:
        assert client.put(UNO.format(999), json=ALTA, headers=admin_auth_headers).status_code == 404
        assert client.delete(UNO.format(999), headers=admin_auth_headers).status_code == 404
