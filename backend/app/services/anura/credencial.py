"""The refresh token Anura rotated to (anura-etapa1 S5): kept in `anura_credencial` so a worker restart uses it.

Keycloak may answer a refresh with a new refresh token and stop accepting the old one. The worker stores the new one
(one row, id 1) with the sha256 of the `.env` token it descends from. On start, the stored token is used only while
the `.env` token is still that one: when the owner loads a new `ANURA_REFRESH_TOKEN`, the `.env` wins. The token is a
secret: nothing here logs or returns it anywhere but to the token client.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.anura import AnuraCredencial


def huella(token: str) -> str:
    """The sha256 of a token: enough to tell whether the `.env` token changed, without storing it."""
    return hashlib.sha256(token.encode()).hexdigest()


def refresh_vigente(db: Session, env_token: str) -> str:
    """The refresh token to start from: the stored rotated one while it descends from this `.env` token, else it."""
    row = db.get(AnuraCredencial, 1)
    if row is not None and row.origen_env == huella(env_token):
        return row.refresh_token
    return env_token


def guardar_rotado(db: Session, env_token: str, refresh_token: str) -> None:
    """Store the rotated refresh token (upsert of the single row) and commit."""
    valores = {"refresh_token": refresh_token, "origen_env": huella(env_token), "actualizado_at": datetime.now(UTC)}
    db.execute(
        insert(AnuraCredencial)
        .values(id=1, **valores)
        .on_conflict_do_update(index_elements=[AnuraCredencial.id], set_=valores)
    )
    db.commit()
