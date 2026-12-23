"""Secrets encrypted at rest (handoffs/odoo-calendario-tareas-estudio.md §3).

A secret Pricing must store and later use in clear (today: each user's Odoo API key) is kept as a Fernet token:
AES-128-CBC plus HMAC-SHA256, so a changed byte is refused rather than decrypted into garbage. The encryption keys come
from the environment only (a comma-separated list, newest first), never from the database, so a database dump alone
reveals nothing.

Rotating the encryption key: put the new key FIRST in the list (old ones after it), run `rotar` over every stored token
in a one-off command, then drop the old key. `MultiFernet` encrypts with the first key and decrypts with any.

ARCA's access tickets have no key of their own: theirs is derived from the AFIP private key (`cifrador_afip`).

Nothing here logs, and no exception carries the secret or the token.
"""

from __future__ import annotations

import base64
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# What the key derived from the AFIP private key is for (HKDF `info`). Changing it makes stored tickets unreadable.
_USO_TICKET_AFIP = b"afip-access-ticket"


class SecretosNoConfigurados(RuntimeError):
    """No encryption key is configured: storing or reading a secret is refused."""


class SecretoIlegible(ValueError):
    """A stored token cannot be decrypted with any configured key (changed, or encrypted with a dropped key)."""


class Cifrador:
    """Encrypts and decrypts secrets with the configured keys. Holds the keys only; its repr shows none."""

    def __init__(self, claves: Optional[str]) -> None:
        partes = [c.strip() for c in (claves or "").split(",") if c.strip()]
        if not partes:
            raise SecretosNoConfigurados("no encryption key configured")
        try:
            self._fernet = MultiFernet([Fernet(c.encode()) for c in partes])
        except (ValueError, TypeError):
            # Fernet's own message never echoes the key, but say nothing about it either.
            raise SecretosNoConfigurados("an encryption key is not a valid Fernet key") from None

    def __repr__(self) -> str:
        return "Cifrador(<keys hidden>)"

    def cifrar(self, secreto: str) -> bytes:
        return self._fernet.encrypt(secreto.encode())

    def descifrar(self, token: bytes) -> str:
        try:
            return self._fernet.decrypt(bytes(token)).decode()
        except InvalidToken:
            raise SecretoIlegible("stored secret cannot be decrypted with the configured keys") from None

    def rotar(self, token: bytes) -> bytes:
        """The same secret re-encrypted with the newest key."""
        try:
            return self._fernet.rotate(bytes(token))
        except InvalidToken:
            raise SecretoIlegible("stored secret cannot be decrypted with the configured keys") from None


def cifrador_odoo() -> Cifrador:
    """The cipher of the per-user Odoo keys (`ODOO_CREDENTIALS_KEYS`)."""
    from app.core.config import settings

    return Cifrador(settings.ODOO_CREDENTIALS_KEYS)


def cifrador_mail() -> Cifrador:
    """The cipher of the company mailbox passwords (`MAIL_CREDENTIALS_KEYS`)."""
    from app.core.config import settings

    return Cifrador(settings.MAIL_CREDENTIALS_KEYS)


def cifrador_gbp_ws() -> Cifrador:
    """The cipher of the sellers' GBP web-service passwords (`GBP_WS_CREDENTIALS_KEYS`)."""
    from app.core.config import settings

    return Cifrador(settings.GBP_WS_CREDENTIALS_KEYS)


def cifrador_afip(clave_privada: str) -> Cifrador:
    """The cipher of ARCA's shared access tickets, with a key derived (HKDF-SHA256) from the AFIP private key: every
    process that asks ARCA already has it, and whoever has it can ask ARCA for tickets anyway. A renewed private key
    leaves the old tickets unreadable, which only means a new login."""
    if not clave_privada:
        raise SecretosNoConfigurados("no AFIP private key configured")
    kdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_USO_TICKET_AFIP)
    return Cifrador(base64.urlsafe_b64encode(kdf.derive(clave_privada.encode())).decode())
