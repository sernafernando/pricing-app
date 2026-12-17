"""Mail signatures (handoffs/mail-firmas-tarea.md). Each mail user edits their own (S2), prefilled from their data
(S9); `mail.administrar` sees and changes everyone's and the general mailboxes' (S2, S4). From a general mailbox the
composer offers the user's and the mailbox's, from a personal one only the user's (S3). A mail with a signature goes
out as text + HTML, the signature sanitized by the server whatever the client sent (R). Invented data."""

from __future__ import annotations

import email
from email import policy

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_envio import MailBorrador
from app.models.mail_firma import MailFirma
from app.services.mail import envio as servicio

MIA = "/api/mail/firmas/mia"
OPCIONES = "/api/mail/firmas/opciones"
ADMIN = "/api/mail/firmas"
LOGO = "https://example.com/logo.png"
FIRMA = {"logo_url": LOGO, "contenido": "<p><strong>Test User</strong></p>", "cargo": "Ventas", "telefono": None}


@pytest.fixture(autouse=True)
def claves(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "mail.ver")


@pytest.fixture()
def escribir(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "mail.ver")
    grant_permiso(rol_ventas, "mail.escribir")


@pytest.fixture()
def administrar(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, "mail.ver")
    grant_permiso(rol_admin, "mail.administrar")


def _buzon(db, usuario, direccion: str) -> MailBuzon:
    b = MailBuzon(
        direccion=direccion,
        nombre=direccion.split("@")[0].title(),
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario=direccion,
        password_cifrada=cifrador_mail().cifrar("clave-inventada"),
        carpeta_enviados="INBOX.Sent",
    )
    db.add(b)
    db.flush()
    db.add(MailBuzonAsignacion(buzon_id=b.id, usuario_id=usuario.id))
    db.commit()
    return b


@pytest.fixture()
def general(db, active_user) -> MailBuzon:
    return _buzon(db, active_user, "ventas@example.com")


@pytest.fixture()
def personal(db, active_user) -> MailBuzon:
    return _buzon(db, active_user, active_user.email)


@pytest.fixture()
def servidor(monkeypatch):
    salida = {"smtp": []}
    monkeypatch.setattr(servicio, "enviar_smtp", lambda *a: salida["smtp"].append(a))
    monkeypatch.setattr(servicio, "copiar_a_enviados", lambda *a: None)
    return salida


class TestMiFirma:
    def test_without_mail_ver_it_is_403(self, client, auth_headers) -> None:
        assert client.get(MIA, headers=auth_headers).status_code == 403

    def test_unsaved_it_comes_prefilled_from_my_data(self, client, auth_headers, ver) -> None:
        r = client.get(MIA, headers=auth_headers)
        assert r.status_code == 200, r.text
        firma = r.json()
        assert firma["guardada"] is False
        assert firma["logo_url"] == settings.MAIL_FIRMA_LOGO_URL
        assert "<strong>Test User</strong>" in firma["contenido"]
        assert '<a href="mailto:test@example.com">test@example.com</a>' in firma["contenido"]
        assert firma["html"].startswith("<table")

    def test_i_save_and_read_back_my_own_sanitized(self, client, db, auth_headers, ver, active_user) -> None:
        sucia = {**FIRMA, "contenido": '<p onclick="x">Hola<script>alert(1)</script></p>', "telefono": "+54 11 1234"}
        r = client.put(MIA, json=sucia, headers=auth_headers)
        assert r.status_code == 200, r.text
        (fila,) = db.query(MailFirma).all()
        assert (fila.usuario_id, fila.buzon_id, fila.contenido) == (active_user.id, None, "<p>Hola</p>")
        assert (fila.cargo, fila.telefono, fila.logo_url) == ("Ventas", "+54 11 1234", LOGO)
        assert client.get(MIA, headers=auth_headers).json()["guardada"] is True

    def test_saving_twice_keeps_one_row(self, client, db, auth_headers, ver) -> None:
        client.put(MIA, json=FIRMA, headers=auth_headers)
        client.put(MIA, json={**FIRMA, "contenido": "<p>Otra</p>"}, headers=auth_headers)
        assert [f.contenido for f in db.query(MailFirma).all()] == ["<p>Otra</p>"]

    def test_a_logo_that_is_not_https_is_422(self, client, auth_headers, ver) -> None:
        r = client.put(MIA, json={**FIRMA, "logo_url": "http://example.com/a.png"}, headers=auth_headers)
        assert r.status_code == 422

    def test_the_template_is_built_from_the_given_data(self, client, auth_headers, ver) -> None:
        r = client.post(
            "/api/mail/firmas/plantilla",
            json={"nombre": "Ana", "cargo": "Compras", "email": "ana@example.com", "telefono": "+54 11 1"},
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        assert "<p>Compras</p>" in r.json()["contenido"] and "tel:+54111" in r.json()["contenido"]
        assert r.json()["logo_url"] == settings.MAIL_FIRMA_LOGO_URL


class TestOpciones:
    def test_a_general_mailbox_offers_mine_and_its_own(self, client, db, auth_headers, ver, general) -> None:
        db.add(MailFirma(buzon_id=general.id, logo_url=LOGO, contenido="<p>Ventas</p>"))
        db.commit()
        r = client.get(OPCIONES, params={"buzon_id": general.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        o = r.json()
        assert o["general"] is True and o["predeterminada"] == "propia"
        assert "Test User" in o["propia"]["contenido"]
        assert o["buzon"] == {"logo_url": LOGO, "contenido": "<p>Ventas</p>"}

    def test_a_general_mailbox_without_its_own_offers_only_mine(self, client, auth_headers, ver, general) -> None:
        o = client.get(OPCIONES, params={"buzon_id": general.id}, headers=auth_headers).json()
        assert o["general"] is True and o["buzon"] is None and o["propia"] is not None

    def test_a_personal_mailbox_uses_mine(self, client, db, auth_headers, ver, personal) -> None:
        db.add(MailFirma(buzon_id=personal.id, contenido="<p>No va</p>"))
        db.commit()
        o = client.get(OPCIONES, params={"buzon_id": personal.id}, headers=auth_headers).json()
        assert o["general"] is False and o["buzon"] is None and o["predeterminada"] == "propia"

    def test_a_mailbox_that_is_not_mine_is_404(self, client, db, auth_headers, ver, general) -> None:
        db.query(MailBuzonAsignacion).delete()
        db.commit()
        assert client.get(OPCIONES, params={"buzon_id": general.id}, headers=auth_headers).status_code == 404


class TestAdmin:
    def test_a_mail_user_cannot_see_or_change_others(self, client, auth_headers, ver, admin_user, general) -> None:
        assert client.get(ADMIN, headers=auth_headers).status_code == 403
        assert client.put(f"{ADMIN}/usuarios/{admin_user.id}", json=FIRMA, headers=auth_headers).status_code == 403
        assert client.put(f"{ADMIN}/buzones/{general.id}", json=FIRMA, headers=auth_headers).status_code == 403

    def test_the_admin_lists_every_user_and_mailbox(
        self, client, db, admin_auth_headers, administrar, active_user, general
    ) -> None:
        db.add(MailFirma(usuario_id=active_user.id, contenido="<p>Mía</p>"))
        db.commit()
        r = client.get(ADMIN, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        usuarios = {u["usuario_id"]: u for u in r.json()["usuarios"]}
        assert usuarios[active_user.id]["firma"]["contenido"] == "<p>Mía</p>"
        (buzon,) = r.json()["buzones"]
        assert (buzon["buzon_id"], buzon["general"], buzon["firma"]) == (general.id, True, None)

    def test_the_list_asks_the_users_mails_once_whatever_the_mailboxes(
        self, client, db, admin_auth_headers, administrar, active_user, general, personal
    ) -> None:
        from sqlalchemy import event

        consultas = []
        escuchar = lambda *a: consultas.append(a[2])  # noqa: E731 - statement
        event.listen(db.get_bind(), "before_cursor_execute", escuchar)
        try:
            r = client.get(ADMIN, headers=admin_auth_headers)
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", escuchar)
        assert r.status_code == 200, r.text
        assert {b["direccion"]: b["general"] for b in r.json()["buzones"]} == {
            "ventas@example.com": True,
            active_user.email: False,
        }
        assert sum("FROM usuarios" in c and "lower" in c.lower() for c in consultas) <= 1

    def test_the_admin_changes_a_users_and_a_mailboxs(
        self, client, db, admin_auth_headers, administrar, active_user, general
    ) -> None:
        r = client.put(f"{ADMIN}/usuarios/{active_user.id}", json=FIRMA, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        r = client.put(
            f"{ADMIN}/buzones/{general.id}", json={**FIRMA, "contenido": "<p>Ventas</p>"}, headers=admin_auth_headers
        )
        assert r.status_code == 200, r.text
        filas = {(f.usuario_id, f.buzon_id): f.contenido for f in db.query(MailFirma).all()}
        assert filas == {(active_user.id, None): FIRMA["contenido"], (None, general.id): "<p>Ventas</p>"}
        assert client.get(f"{ADMIN}/buzones/{general.id}", headers=admin_auth_headers).json()["guardada"] is True

    def test_an_unknown_user_or_mailbox_is_404(self, client, admin_auth_headers, administrar) -> None:
        assert client.put(f"{ADMIN}/usuarios/999999", json=FIRMA, headers=admin_auth_headers).status_code == 404
        assert client.put(f"{ADMIN}/buzones/999999", json=FIRMA, headers=admin_auth_headers).status_code == 404


def _partes(crudo: bytes) -> tuple[str, str | None]:
    m = email.message_from_bytes(crudo, policy=policy.default)
    texto = m.get_body(preferencelist=("plain",)).get_content()
    html = m.get_body(preferencelist=("html",))
    return texto, (html.get_content() if html is not None and html.get_content_type() == "text/html" else None)


class TestEnvio:
    def test_a_mail_with_a_signature_goes_out_as_text_and_html(
        self, client, auth_headers, escribir, general, servidor
    ) -> None:
        firma = {
            "logo_url": LOGO,
            "contenido": '<p><strong>Ana</strong></p><p onclick="x">Ventas<script>1</script></p>',
        }
        r = client.post(
            "/api/mail/enviar",
            json={
                "buzon_id": general.id,
                "para": ["c@example.org"],
                "asunto": "Hola",
                "cuerpo": "Hola <b>\nChau",
                "firma": firma,
            },
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        texto, html = _partes(servidor["smtp"][0][-1])
        assert texto.strip() == "Hola <b>\nChau\n\n-- \nAna\nVentas"
        assert "Hola &lt;b&gt;<br>Chau" in html and '<img src="https://example.com/logo.png"' in html
        assert "<strong>Ana</strong>" in html and "onclick" not in html and "<script" not in html

    def test_without_a_signature_it_stays_plain_text(self, client, auth_headers, escribir, general, servidor) -> None:
        r = client.post(
            "/api/mail/enviar",
            json={"buzon_id": general.id, "para": ["c@example.org"], "cuerpo": "Hola", "firma": None},
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        texto, html = _partes(servidor["smtp"][0][-1])
        assert texto.strip() == "Hola" and html is None

    def test_a_signature_logo_that_is_not_https_is_422(self, client, auth_headers, escribir, general, servidor) -> None:
        firma = {"logo_url": "javascript:alert(1)", "contenido": "<p>x</p>"}
        r = client.post(
            "/api/mail/enviar",
            json={"buzon_id": general.id, "para": ["c@example.org"], "firma": firma},
            headers=auth_headers,
        )
        assert r.status_code == 422 and servidor["smtp"] == []


class TestBorrador:
    def test_a_draft_keeps_its_signature_and_sends_with_it(
        self, client, db, auth_headers, escribir, general, servidor
    ) -> None:
        firma = {"logo_url": None, "contenido": "<p>Ana</p>"}
        r = client.post(
            "/api/mail/borradores",
            json={"buzon_id": general.id, "para": ["c@example.org"], "cuerpo": "Hola", "firma": firma},
            headers=auth_headers,
        )
        assert r.status_code == 201, r.text
        assert r.json()["firma"] == firma
        borrador_id = r.json()["id"]
        r = client.post("/api/mail/enviar", json={"borrador_id": borrador_id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        texto, html = _partes(servidor["smtp"][0][-1])
        assert texto.strip().endswith("-- \nAna") and '<p style="margin:0;">Ana</p>' in html

    def test_a_draft_signature_can_be_removed(self, client, db, auth_headers, escribir, general) -> None:
        r = client.post(
            "/api/mail/borradores",
            json={
                "buzon_id": general.id,
                "para": ["c@example.org"],
                "firma": {"logo_url": None, "contenido": "<p>A</p>"},
            },
            headers=auth_headers,
        )
        borrador_id = r.json()["id"]
        r = client.put(f"/api/mail/borradores/{borrador_id}", json={"asunto": "x"}, headers=auth_headers)
        assert r.json()["firma"] == {"logo_url": None, "contenido": "<p>A</p>"}  # not sent: kept
        r = client.put(f"/api/mail/borradores/{borrador_id}", json={"firma": None}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["firma"] is None
        assert db.get(MailBorrador, borrador_id).firma is None
