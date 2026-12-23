"""Anura access shared by the `anura.llamadas` worker and the web process (recordings, stage 2).

Both turn the offline token into access tokens with the refresh grant (S5) and share the refresh token: each refresh
starts from the one stored in `anura_credencial` (`credencial.refresh_vigente`), and a rotated one is stored at once,
so whichever process rotates it, the other picks it up on its next refresh. Two refreshes at the very same moment
in the two processes can still race; the worker's 5 min cadence and the occasional play make that unlikely. When
Anura refuses the token, only the worker requests a new one (`renovacion`): the web process never does. It remembers
the refused one (every later play fails at once, without asking Keycloak) until the store holds another. Nothing here
logs a token.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional

import httpx

from app.core import database
from app.core.config import settings
from app.services.anura import credencial
from app.services.anura.client import AnuraClient, AnuraError, AnuraTokenError, AnuraTokens
from app.services.anura.llamadas import SessionFactory

logger = logging.getLogger(__name__)


def configurado(config: Any = None) -> bool:
    config = config or settings
    return bool(config.ANURA_CLIENT_ID and config.ANURA_CLIENT_PASSWORD)


def construir_tokens(
    session_factory: SessionFactory,
    *,
    transport: Optional[httpx.BaseTransport] = None,
    origen: str = "anura",
    config: Any = None,
) -> AnuraTokens:
    """A token client that starts every refresh from the stored refresh token and stores a rotated one. `config`
    holds the `ANURA_*` settings (the app's by default)."""
    config = config or settings
    env_token = config.ANURA_REFRESH_TOKEN

    leido: Optional[str] = None  # the stored token this client last read or wrote

    def vigente() -> str:
        nonlocal leido
        with session_factory() as db:
            leido = credencial.refresh_vigente(db, env_token)
        return leido

    def guardar(nuevo: str) -> bool:
        # A failed write keeps the token in memory for this process and logs the error type only (never the token).
        nonlocal leido
        try:
            with session_factory() as db:
                guardado = credencial.guardar_rotado(db, env_token, nuevo, desde=leido)
        except Exception as exc:  # noqa: BLE001 -- the type only, never the text
            logger.warning("%s: rotated refresh token not stored (%s)", origen, type(exc).__name__)
            return False
        if not guardado:
            logger.info("%s: the stored token was renewed meanwhile; the next refresh uses it", origen)
            return False
        leido = nuevo
        logger.info("%s: rotated refresh token stored", origen)
        return True

    return AnuraTokens(
        config.ANURA_TOKEN_URL,
        client_id=config.ANURA_CLIENT_ID,
        client_password=config.ANURA_CLIENT_PASSWORD,
        refresh_token=vigente(),
        transport=transport,
        on_rotate=guardar,
        refresh_vigente=vigente,
    )


_web_tokens: Optional[AnuraTokens] = None
_web_rechazado: Optional[str] = None  # the refresh token Anura refused: never sent again
_web_lock = threading.Lock()
_web_session_factory: SessionFactory = database.get_background_db
_web_transport: Optional[httpx.BaseTransport] = None


def cliente_web() -> AnuraClient:
    """An Anura client for one web request, on the web process's shared token client (built on first use).
    The caller closes it. A failure reading the stored token is an `AnuraError` with its type only."""
    global _web_tokens
    kind: Optional[str] = None
    with _web_lock:
        if _web_tokens is None:
            try:
                _web_tokens = construir_tokens(_web_session_factory, transport=_web_transport, origen="anura.web")
            except Exception as exc:  # noqa: BLE001 -- the type only: its text may name the database host
                kind = type(exc).__name__
    if kind is not None:  # raised outside the handler: the original exception is not chained
        raise AnuraError("token", kind=kind)
    return AnuraClient(settings.ANURA_API_URL, _WebTokens())


def _tokens_distintos_de(rechazado: str) -> Optional[AnuraTokens]:
    """A token client on the stored token when it is no longer the refused one, else None (also if it can't be read)."""
    try:
        tokens = construir_tokens(_web_session_factory, transport=_web_transport, origen="anura.web")
    except Exception as exc:  # noqa: BLE001 -- the type only: its text may name the database host
        logger.warning("anura.web: %s", type(exc).__name__)
        return None
    return tokens if tokens.refresh_en_uso and tokens.refresh_en_uso != rechazado else None


class _WebTokens:
    """The process-wide token client behind a lock: concurrent plays refresh it once, not in parallel."""

    def access_token(self) -> str:
        global _web_rechazado, _web_tokens
        with _web_lock:
            if _web_rechazado:
                tokens = _tokens_distintos_de(_web_rechazado)
                if tokens is None:
                    raise AnuraTokenError("token", kind="RefusedEarlier")
                _web_tokens, _web_rechazado = tokens, None
            assert _web_tokens is not None
            try:
                return _web_tokens.access_token()
            except AnuraTokenError as exc:
                _web_rechazado = _web_tokens.refresh_en_uso
                logger.error("anura.web: %s; recordings wait for the worker to renew the access", exc.detalle)
                raise

    def invalidate(self) -> None:
        with _web_lock:
            if _web_tokens is not None:
                _web_tokens.invalidate()
