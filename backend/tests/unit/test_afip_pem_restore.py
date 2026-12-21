"""
`_restore_pem` must rebuild a loadable PEM from every shape AFIP_CERT/AFIP_KEY
can reach the process in.

The systemd form is the real prod failure: `EnvironmentFile=` drops the
backslash of an unquoted `\\n` and keeps the `n`, so a single-line PEM such as
`-----BEGIN X-----\\nMIIB...\\n-----END X-----\\n` arrives as
`-----BEGIN X-----nMIIB...n-----END X-----n` (verified with `systemd-run
-p EnvironmentFile=`). Base64 itself can contain `n`, so the separators must be
found by PEM line structure, never by deleting every `n`.

Cert/key are generated in the test (conftest `cert_and_key`), never real ones.
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from datetime import datetime, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs7

from app.services.afip_service import _build_tra, _restore_pem, _sign_cms


def _single_line_escaped(pem: str) -> str:
    return pem.replace("\n", "\\n")


def _double_escaped(pem: str) -> str:
    return pem.replace("\n", "\\\\n")


def _systemd_mangled(pem: str) -> str:
    # What systemd EnvironmentFile leaves of an unquoted single-line `\n` PEM.
    return _single_line_escaped(pem).replace("\\n", "n")


def _glued(pem: str) -> str:
    return pem.replace("\n", "")


def _crlf(pem: str) -> str:
    return pem.replace("\n", "\r\n")


def _crlf_escaped(pem: str) -> str:
    return pem.replace("\n", "\\r\\n")


FORMS: dict[str, Callable[[str], str]] = {
    "multiline": lambda pem: pem,
    "single_line_escaped": _single_line_escaped,
    "double_escaped": _double_escaped,
    "systemd_mangled": _systemd_mangled,
    "glued": _glued,
    "crlf": _crlf,
    "crlf_escaped": _crlf_escaped,
}


@pytest.fixture(scope="module")
def pkcs8_key_pem(cert_and_key: tuple[str, str]) -> str:
    key = serialization.load_pem_private_key(cert_and_key[1].encode(), password=None)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


def _assert_signs(cert_pem: str, key_pem: str) -> None:
    tra = _build_tra("ws_sr_padron_a4", now=datetime.now(timezone.utc))
    raw = base64.b64decode(_sign_cms(tra, cert_pem, key_pem), validate=True)
    embedded = pkcs7.load_der_pkcs7_certificates(raw)
    assert [c.subject for c in embedded] == [x509.load_pem_x509_certificate(cert_pem.encode()).subject]


class TestRestorePem:
    @pytest.mark.parametrize("form", list(FORMS))
    def test_certificate_rsa_key_pair_signs_from_every_form(self, form: str, cert_and_key: tuple[str, str]) -> None:
        cert_pem, key_pem = cert_and_key
        assert "BEGIN RSA PRIVATE KEY" in key_pem

        restored_cert = _restore_pem(FORMS[form](cert_pem))
        restored_key = _restore_pem(FORMS[form](key_pem))

        assert x509.load_pem_x509_certificate(restored_cert.encode()) == x509.load_pem_x509_certificate(
            cert_pem.encode()
        )
        _assert_signs(restored_cert, restored_key)

    @pytest.mark.parametrize("form", list(FORMS))
    def test_pkcs8_private_key_signs_from_every_form(
        self, form: str, cert_and_key: tuple[str, str], pkcs8_key_pem: str
    ) -> None:
        assert "BEGIN PRIVATE KEY" in pkcs8_key_pem

        restored_key = _restore_pem(FORMS[form](pkcs8_key_pem))

        _assert_signs(_restore_pem(FORMS[form](cert_and_key[0])), restored_key)

    def test_exact_systemd_form_is_rebuilt_byte_for_byte(self, cert_and_key: tuple[str, str]) -> None:
        cert_pem, key_pem = cert_and_key
        mangled = _systemd_mangled(cert_pem)
        assert "\n" not in mangled and "\\" not in mangled
        assert mangled.startswith("-----BEGIN CERTIFICATE-----n")

        assert _restore_pem(mangled) == cert_pem
        assert _restore_pem(_systemd_mangled(key_pem)) == key_pem

    def test_base64_n_characters_are_kept(self, cert_and_key: tuple[str, str]) -> None:
        # Guard against the naive fix (delete every `n`): the body really has them.
        cert_pem, _ = cert_and_key
        body = "".join(cert_pem.splitlines()[1:-1])
        restored_body = "".join(_restore_pem(_systemd_mangled(cert_pem)).splitlines()[1:-1])
        assert restored_body == body

    def test_empty_value_is_returned_as_is(self) -> None:
        assert _restore_pem("") == ""

    def test_value_without_pem_markers_is_left_for_cryptography_to_reject(self) -> None:
        assert _restore_pem("not-a-pem") == "not-a-pem"
