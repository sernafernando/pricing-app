"""Shared fixtures for unit tests."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy.exc import OperationalError


@pytest.fixture(scope="session")
def cert_and_key() -> tuple[str, str]:
    """Self-signed cert + key PEM pair for the AFIP WSAA CMS-signing tests.

    Never registered with ARCA — signing correctness is verified locally by
    decoding the produced CMS (design option B: no homologación cert).
    Session-scoped because RSA keygen is the slowest thing in these tests and
    the pair is only ever read.
    """
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "pricing-app-test")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    return cert_pem, key_pem


@pytest.fixture(autouse=True)
def _no_shared_afip_tickets(monkeypatch):
    """ARCA's shared tickets live in the app's own database: here that lookup fails at once, as with the database down,
    so no test reads or stores one. `test_afip_tickets.py` puts its test session back."""

    @contextmanager
    def unavailable():
        raise OperationalError("shared AFIP tickets are off in tests", {}, Exception())
        yield

    monkeypatch.setattr("app.services.afip_tickets.get_background_db", unavailable)
    monkeypatch.setattr("app.services.afip_service._TA_EN_USO_WAITS", ())
    monkeypatch.setattr("app.services.afip_service._ta_refused_until", {})
