"""Mail bulk mailbox load (handoffs/mail-buzones-carga-masiva-tarea.md, S1-S5): the owner pastes the rows of a Sheet
(tab-separated) or uploads a CSV with the columns Cuenta, Mail, <server>, PW; a preview flags the rows that cannot be
created; the confirm creates the rest, each on its own, unassigned, with the password encrypted and never returned.
Invented data."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.core import secretos
from app.core.config import settings
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_dominio import MailDominio

ADMINISTRAR = "mail.administrar"
PREVIEW = "/api/mail/buzones/bulk/preview"
CREATE = "/api/mail/buzones/bulk"
HEADER = "Cuenta\tMail\tl0071635.ferozo.com\tPW"


@pytest.fixture(autouse=True)
def keys(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture()
def owner(rol_admin, grant_permiso) -> None:
    grant_permiso(rol_admin, ADMINISTRAR)


@pytest.fixture()
def domain(db) -> MailDominio:
    dominio = MailDominio(
        dominio="example.com",
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=587,
        usuario_es_direccion=True,
    )
    db.add(dominio)
    db.commit()
    return dominio


def _sheet(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


class TestPermission:
    def test_without_mail_administrar_both_endpoints_are_403(self, client, auth_headers):
        text = _sheet("ventas\tventas@example.com\t\tclave1")
        assert client.post(PREVIEW, json={"text": text}, headers=auth_headers).status_code == 403
        assert client.post(CREATE, json={"text": text}, headers=auth_headers).status_code == 403


class TestCreate:
    def test_s2_s5_creates_every_valid_row_from_the_domain_unassigned_with_the_password_encrypted(
        self, client, db, admin_auth_headers, owner, domain
    ):
        text = _sheet(
            "ventas\tVentas@Example.com\tx\tclave-uno",
            "compras\tcompras@example.com\t\tclave-dos",
            "info\tinfo@example.com\t\tclave-tres",
        )

        r = client.post(CREATE, json={"text": text}, headers=admin_auth_headers)

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["created"] == 3
        assert [(x["line"], x["status"], x["reason"]) for x in body["rows"]] == [
            (2, "created", None),
            (3, "created", None),
            (4, "created", None),
        ]
        for secret in ("clave-uno", "clave-dos", "clave-tres"):
            assert secret not in r.text
        buzones = {b.direccion: b for b in db.query(MailBuzon).all()}
        assert set(buzones) == {"ventas@example.com", "compras@example.com", "info@example.com"}
        ventas = buzones["ventas@example.com"]
        assert (ventas.nombre, ventas.usuario) == ("ventas", "ventas@example.com")
        assert (ventas.imap_host, ventas.imap_puerto, ventas.smtp_host, ventas.smtp_puerto) == (
            "imap.example.com",
            993,
            "smtp.example.com",
            587,
        )
        assert b"clave-uno" not in ventas.password_cifrada
        assert secretos.cifrador_mail().descifrar(ventas.password_cifrada) == "clave-uno"
        assert db.query(MailBuzonAsignacion).count() == 0

    def test_s3_s4_flagged_rows_are_skipped_with_their_reason_and_the_rest_is_created(
        self, client, db, admin_auth_headers, owner, domain
    ):
        db.add(
            MailBuzon(
                direccion="existe@example.com",
                nombre="Existe",
                imap_host="imap.example.com",
                imap_puerto=993,
                smtp_host="smtp.example.com",
                smtp_puerto=587,
                usuario="existe@example.com",
                password_cifrada=secretos.cifrador_mail().cifrar("vieja"),
            )
        )
        db.commit()
        text = _sheet(
            "ok\tok@example.com\t\tclave-ok",
            "existe\texiste@example.com\t\tclave-existe",
            "sinclave\tsinclave@example.com\t\t",
            "otro\tventas@otro-dominio.com\t\tclave-otro",
            "mal\tno-es-un-mail\t\tclave-mal",
            "repetido\tok@example.com\t\tclave-rep",
        )

        r = client.post(CREATE, json={"text": text}, headers=admin_auth_headers)

        assert r.status_code == 200, r.text
        assert r.json()["created"] == 1
        assert [(x["line"], x["address"], x["status"], x["reason"]) for x in r.json()["rows"]] == [
            (2, "ok@example.com", "created", None),
            (3, "existe@example.com", "skipped", "address_exists"),
            (4, "sinclave@example.com", "skipped", "missing_password"),
            (5, "ventas@otro-dominio.com", "skipped", "unknown_domain"),
            (6, "no-es-un-mail", "skipped", "invalid_email"),
            (7, "ok@example.com", "skipped", "repeated_in_list"),
        ]
        assert [b.direccion for b in db.query(MailBuzon).order_by(MailBuzon.direccion)] == [
            "existe@example.com",
            "ok@example.com",
        ]
        for secret in ("clave-ok", "clave-existe", "clave-otro", "clave-mal", "clave-rep"):
            assert secret not in r.text

    def test_without_encryption_keys_nothing_is_created(
        self, client, db, admin_auth_headers, owner, domain, monkeypatch
    ):
        monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", None)
        r = client.post(
            CREATE, json={"text": _sheet("ventas\tventas@example.com\t\tclave1")}, headers=admin_auth_headers
        )
        assert r.status_code == 503
        assert db.query(MailBuzon).count() == 0


class TestPreview:
    def test_s3_flags_each_row_and_creates_nothing(self, client, db, admin_auth_headers, owner, domain):
        text = _sheet(
            "ventas\tventas@example.com\t\tclave-uno",
            "sinclave\tsinclave@example.com\t\t",
            "otro\tventas@otro-dominio.com\t\tclave-otro",
        )

        r = client.post(PREVIEW, json={"text": text}, headers=admin_auth_headers)

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ready"] == 1
        assert [(x["line"], x["address"], x["name"], x["status"], x["reason"]) for x in body["rows"]] == [
            (2, "ventas@example.com", "ventas", "ready", None),
            (3, "sinclave@example.com", "sinclave", "skipped", "missing_password"),
            (4, "ventas@otro-dominio.com", "otro", "skipped", "unknown_domain"),
        ]
        assert "clave-uno" not in r.text and "clave-otro" not in r.text
        assert db.query(MailBuzon).count() == 0

    def test_s1_a_csv_with_columns_in_another_order_and_extra_columns_is_read_by_header(
        self, client, admin_auth_headers, owner, domain
    ):
        text = 'PW,Notas,Mail,Cuenta\n"clave,con coma",algo,ventas@example.com,Ventas\n\n'
        r = client.post(PREVIEW, json={"text": text}, headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert [(x["address"], x["name"], x["status"]) for x in r.json()["rows"]] == [
            ("ventas@example.com", "Ventas", "ready")
        ]

    def test_s1_without_the_mail_or_pw_column_is_422(self, client, admin_auth_headers, owner):
        r = client.post(
            PREVIEW, json={"text": "Cuenta\tMail\nventas\tventas@example.com\n"}, headers=admin_auth_headers
        )
        assert r.status_code == 422
        assert "Falta la columna PW" in r.text

    def test_more_than_500_rows_is_422(self, client, admin_auth_headers, owner):
        text = _sheet(*[f"u{i}\tu{i}@example.com\t\tc{i}" for i in range(501)])
        assert client.post(PREVIEW, json={"text": text}, headers=admin_auth_headers).status_code == 422


class TestEachRowOnItsOwn:
    def test_s4_a_row_the_database_refuses_is_reported_and_the_others_are_still_created(
        self, client, db, admin_auth_headers, owner, domain, monkeypatch
    ):
        """Review R3: a row that fails to save for any other reason is reported, never a 500 that hides which rows
        were already created."""
        from sqlalchemy.exc import OperationalError

        from app.services.mail import buzones

        real = buzones.crear

        def flaky(db, datos, quien):
            if datos["direccion"] == "falla@example.com":
                raise OperationalError("INSERT", {}, Exception("boom"))
            return real(db, datos, quien)

        monkeypatch.setattr(buzones, "crear", flaky)
        text = _sheet(
            "uno\tuno@example.com\t\tclave-uno",
            "falla\tfalla@example.com\t\tclave-falla",
            "dos\tdos@example.com\t\tclave-dos",
        )

        r = client.post(CREATE, json={"text": text}, headers=admin_auth_headers)

        assert r.status_code == 200, r.text
        assert [(x["address"], x["status"], x["reason"]) for x in r.json()["rows"]] == [
            ("uno@example.com", "created", None),
            ("falla@example.com", "skipped", "save_failed"),
            ("dos@example.com", "created", None),
        ]
        assert "clave-falla" not in r.text and "boom" not in r.text
        assert sorted(b.direccion for b in db.query(MailBuzon).all()) == ["dos@example.com", "uno@example.com"]

    def test_s3_a_cuenta_longer_than_100_characters_is_skipped(self, client, db, admin_auth_headers, owner, domain):
        text = _sheet(f"{'x' * 101}\tlargo@example.com\t\tclave")
        r = client.post(PREVIEW, json={"text": text}, headers=admin_auth_headers)
        assert [(x["status"], x["reason"]) for x in r.json()["rows"]] == [("skipped", "name_too_long")]
