"""Mail E1 (handoffs/mail-imap-plan.md §2): only `mail.administrar` (the owner) loads the company mailboxes. The
password is write-only: stored as a Fernet token, never returned, never in the audit. Each mailbox is assigned to
users and roles. "Probar conexión" logs into IMAP and SMTP and remembers the Sent folder. Invented data."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.core import secretos
from app.core.config import settings
from app.models.auditoria import Auditoria, TipoAccion
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.services.mail import buzones as servicio

ADMINISTRAR = "mail.administrar"
LISTA = "/api/mail/buzones"
UNO = "/api/mail/buzones/{}"
ASIGNAR = "/api/mail/buzones/{}/asignaciones"
PROBAR = "/api/mail/buzones/{}/probar"
CLAVE = "s3creta-de-prueba"

ALTA = {
    "direccion": "Ventas@Example.com",
    "nombre": "Ventas",
    "imap_host": "imap.example.com",
    "imap_puerto": 993,
    "smtp_host": "smtp.example.com",
    "smtp_puerto": 465,
    "usuario": "ventas@example.com",
    "password": CLAVE,
}


@pytest.fixture(autouse=True)
def claves(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture()
def owner(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, ADMINISTRAR)


def _alta(client, headers, **cambios) -> dict:
    r = client.post(LISTA, json={**ALTA, **cambios}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


class TestPermisos:
    def test_without_mail_administrar_every_endpoint_is_403(self, client, auth_headers):
        assert client.get(LISTA, headers=auth_headers).status_code == 403
        assert client.post(LISTA, json=ALTA, headers=auth_headers).status_code == 403
        assert client.put(UNO.format(1), json={"nombre": "x"}, headers=auth_headers).status_code == 403
        assert (
            client.put(ASIGNAR.format(1), json={"usuario_ids": [], "rol_ids": []}, headers=auth_headers).status_code
            == 403
        )
        assert client.post(PROBAR.format(1), headers=auth_headers).status_code == 403


class TestAlta:
    def test_password_is_stored_encrypted_and_never_returned_or_audited(self, client, db, admin_auth_headers, owner):
        creado = _alta(client, admin_auth_headers)
        assert creado["direccion"] == "ventas@example.com"
        assert creado["tiene_password"] is True
        assert CLAVE not in str(creado) and "password" not in {k for k in creado if k != "tiene_password"}
        (fila,) = db.query(MailBuzon).all()
        assert CLAVE.encode() not in fila.password_cifrada
        assert secretos.cifrador_mail().descifrar(fila.password_cifrada) == CLAVE
        (audit,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_BUZON_CREADO).all()
        assert (audit.entidad_tipo, audit.entidad_id) == ("mail_buzon", fila.id)
        assert CLAVE not in str(audit.valores_nuevos) and fila.password_cifrada.decode() not in str(
            audit.valores_nuevos
        )
        listado = client.get(LISTA, headers=admin_auth_headers).json()
        assert [b["direccion"] for b in listado] == ["ventas@example.com"]
        assert CLAVE not in str(listado)

    def test_same_address_twice_is_409(self, client, admin_auth_headers, owner):
        _alta(client, admin_auth_headers)
        assert (
            client.post(LISTA, json={**ALTA, "direccion": "ventas@example.com"}, headers=admin_auth_headers).status_code
            == 409
        )

    def test_without_encryption_keys_nothing_is_stored(self, client, db, admin_auth_headers, owner, monkeypatch):
        monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", None)
        r = client.post(LISTA, json=ALTA, headers=admin_auth_headers)
        assert r.status_code == 503
        assert CLAVE not in r.text
        assert db.query(MailBuzon).count() == 0


class TestEdicion:
    def test_edit_without_password_keeps_it_and_with_password_replaces_it(self, client, db, admin_auth_headers, owner):
        creado = _alta(client, admin_auth_headers)
        r = client.put(
            UNO.format(creado["id"]), json={"nombre": "Ventas web", "activo": False}, headers=admin_auth_headers
        )
        assert r.status_code == 200, r.text
        assert (r.json()["nombre"], r.json()["activo"]) == ("Ventas web", False)
        fila = db.get(MailBuzon, creado["id"])
        assert secretos.cifrador_mail().descifrar(fila.password_cifrada) == CLAVE
        client.put(UNO.format(creado["id"]), json={"password": "otra-clave"}, headers=admin_auth_headers)
        db.refresh(fila)
        assert secretos.cifrador_mail().descifrar(fila.password_cifrada) == "otra-clave"
        audits = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_BUZON_EDITADO).all()
        assert len(audits) == 2
        assert audits[1].valores_nuevos == {"password": "cambiada"}

    @pytest.mark.parametrize(
        "cambio",
        [
            {"imap_host": "imap.otro.example"},
            {"smtp_host": "smtp.otro.example"},
            {"smtp_puerto": 587},
            {"usuario": "x"},
        ],
    )
    def test_moving_the_login_elsewhere_needs_the_password_again(self, client, db, admin_auth_headers, owner, cambio):
        """Otherwise "Probar" would send the stored password to a host the editor picked."""
        creado = _alta(client, admin_auth_headers)
        r = client.put(UNO.format(creado["id"]), json=cambio, headers=admin_auth_headers)
        assert r.status_code == 422
        assert "contraseña" in r.text
        fila = db.get(MailBuzon, creado["id"])
        assert (fila.imap_host, fila.smtp_host, fila.smtp_puerto, fila.usuario) == (
            "imap.example.com",
            "smtp.example.com",
            465,
            "ventas@example.com",
        )
        ok = client.put(UNO.format(creado["id"]), json={**cambio, "password": "nueva"}, headers=admin_auth_headers)
        assert ok.status_code == 200, ok.text

    def test_only_tls_ports_are_accepted(self, client, admin_auth_headers, owner):
        assert client.post(LISTA, json={**ALTA, "imap_puerto": 143}, headers=admin_auth_headers).status_code == 422
        assert client.post(LISTA, json={**ALTA, "smtp_puerto": 25}, headers=admin_auth_headers).status_code == 422
        assert client.post(LISTA, json={**ALTA, "nombre": "   "}, headers=admin_auth_headers).status_code == 422

    def test_unknown_mailbox_is_404(self, client, admin_auth_headers, owner):
        assert client.put(UNO.format(999), json={"nombre": "x"}, headers=admin_auth_headers).status_code == 404


class TestAsignaciones:
    def test_put_replaces_the_users_and_roles_and_is_audited(
        self, client, db, admin_auth_headers, owner, active_user, rol_ventas, admin_user
    ):
        creado = _alta(client, admin_auth_headers)
        url = ASIGNAR.format(creado["id"])
        r = client.put(
            url, json={"usuario_ids": [active_user.id], "rol_ids": [rol_ventas.id]}, headers=admin_auth_headers
        )
        assert r.status_code == 200, r.text
        assert (r.json()["usuario_ids"], r.json()["rol_ids"]) == ([active_user.id], [rol_ventas.id])
        r = client.put(url, json={"usuario_ids": [admin_user.id], "rol_ids": []}, headers=admin_auth_headers)
        assert (r.json()["usuario_ids"], r.json()["rol_ids"]) == ([admin_user.id], [])
        filas = db.query(MailBuzonAsignacion).all()
        assert [(f.usuario_id, f.rol_id) for f in filas] == [(admin_user.id, None)]
        audits = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_BUZON_ASIGNADO).all()
        assert audits[-1].valores_anteriores == {"usuario_ids": [active_user.id], "rol_ids": [rol_ventas.id]}
        assert audits[-1].valores_nuevos == {"usuario_ids": [admin_user.id], "rol_ids": []}

    def test_the_list_shows_each_mailbox_with_its_own_assignments(
        self, client, admin_auth_headers, owner, active_user, rol_ventas
    ):
        uno = _alta(client, admin_auth_headers)
        dos = _alta(client, admin_auth_headers, direccion="compras@example.com", nombre="Compras")
        client.put(ASIGNAR.format(uno["id"]), json={"usuario_ids": [active_user.id]}, headers=admin_auth_headers)
        client.put(ASIGNAR.format(dos["id"]), json={"rol_ids": [rol_ventas.id]}, headers=admin_auth_headers)
        listado = client.get(LISTA, headers=admin_auth_headers).json()
        assert [(b["direccion"], b["usuario_ids"], b["rol_ids"]) for b in listado] == [
            ("compras@example.com", [], [rol_ventas.id]),
            ("ventas@example.com", [active_user.id], []),
        ]

    def test_unknown_user_or_role_is_422(self, client, admin_auth_headers, owner):
        creado = _alta(client, admin_auth_headers)
        r = client.put(
            ASIGNAR.format(creado["id"]), json={"usuario_ids": [99999], "rol_ids": []}, headers=admin_auth_headers
        )
        assert r.status_code == 422


class TestProbar:
    def test_ok_remembers_the_sent_folder_and_clears_the_error(
        self, client, db, admin_auth_headers, owner, monkeypatch
    ):
        vistos = {}

        def imap(host, puerto, usuario, password):
            vistos["imap"] = (host, puerto, usuario, password)
            return "INBOX.Sent"

        def smtp(host, puerto, usuario, password):
            vistos["smtp"] = (host, puerto, usuario, password)

        monkeypatch.setattr(servicio, "probar_imap", imap)
        monkeypatch.setattr(servicio, "probar_smtp", smtp)
        creado = _alta(client, admin_auth_headers)
        r = client.post(PROBAR.format(creado["id"]), headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"imap_ok": True, "smtp_ok": True, "carpeta_enviados": "INBOX.Sent", "error": None}
        assert vistos["imap"] == ("imap.example.com", 993, "ventas@example.com", CLAVE)
        assert vistos["smtp"] == ("smtp.example.com", 465, "ventas@example.com", CLAVE)
        fila = db.get(MailBuzon, creado["id"])
        assert (fila.carpeta_enviados, fila.ultimo_error) == ("INBOX.Sent", None)

    def test_a_failed_login_is_reported_without_the_password(self, client, db, admin_auth_headers, owner, monkeypatch):
        def imap(host, puerto, usuario, password):
            raise RuntimeError(f"LOGIN failed for {usuario} with {password}")

        monkeypatch.setattr(servicio, "probar_imap", imap)
        monkeypatch.setattr(servicio, "probar_smtp", lambda *a: None)
        creado = _alta(client, admin_auth_headers)
        r = client.post(PROBAR.format(creado["id"]), headers=admin_auth_headers)
        assert r.status_code == 200
        cuerpo = r.json()
        assert (cuerpo["imap_ok"], cuerpo["smtp_ok"]) == (False, True)
        assert cuerpo["error"].startswith("IMAP:")
        assert CLAVE not in cuerpo["error"]
        fila = db.get(MailBuzon, creado["id"])
        assert fila.ultimo_error == cuerpo["error"]
