"""The refresh token in use (anura-etapa1 S5): kept in `anura_credencial` so every process and restart uses it.

Keycloak may answer a refresh with a new refresh token and stop accepting the old one, and the worker replaces the
whole session before Anura ends it (`renovacion`). Either way the new one is stored (one row, id 1) with the sha256 of
the `.env` token configured at that moment. The stored token is used while the `.env` token is still that one, or
there is none: when a person loads a new `ANURA_REFRESH_TOKEN`, the `.env` wins. The token is a secret: nothing here
logs or returns it anywhere but to the token client.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.anura import AnuraCredencial


def huella(token: Optional[str]) -> str:
    """The sha256 of a token: enough to tell whether the `.env` token changed, without storing it."""
    return hashlib.sha256((token or "").encode()).hexdigest()


def en_uso(fila: AnuraCredencial, env_token: Optional[str]) -> bool:
    """Whether the stored token is the one to use: no `.env` token, or the same one as when it was stored."""
    return not env_token or fila.origen_env == huella(env_token)


def refresh_vigente(db: Session, env_token: Optional[str]) -> str:
    """The refresh token to start from: the stored one while it is in use, else the `.env` one ("" = none)."""
    row = db.get(AnuraCredencial, 1)
    if row is not None and en_uso(row, env_token):
        return row.refresh_token
    return env_token or ""


def guardar_rotado(
    db: Session,
    env_token: Optional[str],
    refresh_token: str,
    *,
    desde: Optional[str] = None,
    now: Optional[datetime] = None,
) -> bool:
    """Store the token a refresh rotated to, and commit. `desde` is the stored token that refresh started from: when
    the store holds another one by now (the worker renewed the session meanwhile), nothing is written and it returns
    False. The session keeps its start date, unless it is a new `.env` token's: that one starts now."""
    now = now or datetime.now(UTC)
    row = db.scalar(select(AnuraCredencial).where(AnuraCredencial.id == 1).with_for_update())
    if row is None or not en_uso(row, env_token):
        guardar_nuevo(db, env_token, refresh_token, sesion_desde=now)
    elif desde is not None and row.refresh_token != desde:
        db.rollback()
        return False
    else:
        row.refresh_token = refresh_token
        row.actualizado_at = now
    db.commit()
    return True


def guardar_nuevo(db: Session, env_token: Optional[str], refresh_token: str, *, sesion_desde: datetime) -> None:
    """Put a new session's token in use (upsert of the single row). The caller commits."""
    valores = {
        "refresh_token": refresh_token,
        "origen_env": huella(env_token),
        "sesion_desde": sesion_desde,
        "actualizado_at": datetime.now(UTC),
    }
    db.execute(
        insert(AnuraCredencial)
        .values(id=1, **valores)
        .on_conflict_do_update(index_elements=[AnuraCredencial.id], set_=valores)
    )
