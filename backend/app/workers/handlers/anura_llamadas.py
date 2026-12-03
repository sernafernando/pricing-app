"""`anura.llamadas`: every 5 min, read Anura's call history and store it in Pricing (anura-etapa1 S1, S5).

No cron: a schedule-only handler on the main worker (`pricing-worker.service` / `REGISTRY`), in its own thread so a
slow Anura never delays `order_metrics.drain`. The first runs are the backfill (`app.services.anura.llamadas`).
Read-only toward Anura. Unset `ANURA_CLIENT_ID` / `ANURA_CLIENT_PASSWORD` / `ANURA_REFRESH_TOKEN` = nothing runs.

Token (S5): the access token is cached in this handler across runs. When Anura refuses the offline token, the handler
logs it and alerts the owner ONCE, then stops polling until the worker restarts (with a new `ANURA_REFRESH_TOKEN`); it
never requests a new offline token. When Anura rotates the refresh token, the new one is stored in `anura_credencial`
(`app.services.anura.credencial`) and used from then on, also after a restart, until the owner loads a different
`ANURA_REFRESH_TOKEN`. A 429 on the token is not a refusal: the same token is retried next run, and the owner is alerted
only when it lasts `RATE_LIMIT_ALERTA_CORRIDAS` runs in a row. A network error or a failed call is only retried on
the next run. Errors are reported by status code or exception type: never a token, a number or a name.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from typing import Any, Callable, Optional

import httpx

from app.core import database
from app.core.config import settings
from app.services.anura import credencial
from app.services.anura.client import AnuraClient, AnuraError, AnuraRateLimitError, AnuraTokenError, AnuraTokens
from app.services.anura.llamadas import SessionFactory, sincronizar
from app.services.wabot_client import send_to_owner
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "anura.llamadas"
ALERTA_TOKEN = (
    "Pricing: Anura rechazó el token de acceso (ANURA_REFRESH_TOKEN). La lectura de llamadas quedó detenida. "
    "Hay que cargar un token nuevo en el .env del backend y reiniciar el worker."
)
# A 429 on the token is retried every run; the owner hears of it only when it lasts this many runs in a row (1 h).
RATE_LIMIT_ALERTA_CORRIDAS = 12
ALERTA_RATE_LIMIT = (
    "Pricing: Anura responde 429 (demasiados pedidos) al renovar el acceso desde hace una hora. La lectura de "
    "llamadas sigue reintentando cada 5 minutos con el mismo token; si no se normaliza, consultar con Anura."
)


def _configured() -> bool:
    return bool(settings.ANURA_CLIENT_ID and settings.ANURA_CLIENT_PASSWORD and settings.ANURA_REFRESH_TOKEN)


class AnuraLlamadasHandler:
    name = HANDLER_NAME
    channels: tuple[str, ...] = ()
    interval: Optional[timedelta] = timedelta(minutes=5)
    run_at_local: Optional[time] = None
    own_thread = True
    deadline_seconds = 240

    def __init__(
        self,
        *,
        client_factory: Optional[Callable[[AnuraTokens], Any]] = None,
        session_factory: Optional[SessionFactory] = None,
        now: Optional[Callable[[], datetime]] = None,
        token_transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._client_factory = client_factory or (lambda tokens: AnuraClient(settings.ANURA_API_URL, tokens))
        self._session_factory = session_factory or (lambda: database.get_background_db())
        self._now = now or (lambda: datetime.now(UTC))
        self._token_transport = token_transport
        self._tokens: Optional[AnuraTokens] = None
        self._token_rechazado = False
        self._limitado_corridas = 0

    def _token_source(self) -> AnuraTokens:
        """The token client, built once per process from the stored rotated refresh token (or the `.env` one)."""
        if self._tokens is None:
            env_token = settings.ANURA_REFRESH_TOKEN
            with self._session_factory() as db:
                refresh = credencial.refresh_vigente(db, env_token)
            self._tokens = AnuraTokens(
                settings.ANURA_TOKEN_URL,
                client_id=settings.ANURA_CLIENT_ID,
                client_password=settings.ANURA_CLIENT_PASSWORD,
                refresh_token=refresh,
                transport=self._token_transport,
                on_rotate=lambda nuevo: self._guardar_rotado(env_token, nuevo),
            )
        return self._tokens

    def _guardar_rotado(self, env_token: str, nuevo: str) -> None:
        """Persist a rotated refresh token. A failed write keeps it in memory for this process and logs the error
        type only (never the token): the next restart would start from the previous one."""
        try:
            with self._session_factory() as db:
                credencial.guardar_rotado(db, env_token, nuevo)
        except Exception as exc:  # noqa: BLE001 -- the type only, never the text
            logger.warning("%s: rotated refresh token not stored (%s)", HANDLER_NAME, type(exc).__name__)
            return
        logger.info("%s: rotated refresh token stored", HANDLER_NAME)

    def run(self, ctx: WorkerContext) -> JobResult:
        if not _configured():
            return JobResult(success=True, detail={"skipped": "anura_not_configured"})
        if self._token_rechazado:
            return JobResult(success=True, detail={"skipped": "anura_token_refused"})
        try:
            tokens = self._token_source()
        except Exception as exc:  # noqa: BLE001 -- reading the stored token failed: retried next run, type only
            logger.warning("%s: %s", HANDLER_NAME, type(exc).__name__)
            return JobResult(success=False, detail={"error": type(exc).__name__}, error=type(exc).__name__)
        client = self._client_factory(tokens)
        try:
            return self._run(ctx, client)
        finally:
            close = getattr(client, "close", None)
            if close:
                close()

    def _run(self, ctx: WorkerContext, client: Any) -> JobResult:
        def should_stop() -> bool:
            return ctx.stop_requested() or self._now() >= ctx.deadline

        try:
            detail = sincronizar(
                self._session_factory,
                client,
                now=self._now(),
                should_stop=should_stop,
                tiempo_restante=lambda: (ctx.deadline - self._now()).total_seconds(),
            )
        except AnuraRateLimitError as exc:
            return self._limitado(exc)
        except AnuraTokenError as exc:
            self._limitado_corridas = 0
            self._token_rechazado = True
            logger.error("%s: %s; polling stopped until the worker restarts", HANDLER_NAME, exc)
            logger.info("%s: owner alert %s", HANDLER_NAME, send_to_owner(ALERTA_TOKEN))
            return JobResult(success=False, detail={"error": str(exc)}, error=str(exc))
        except AnuraError as exc:
            self._limitado_corridas = 0
            logger.warning("%s: %s", HANDLER_NAME, exc)
            return JobResult(success=False, detail={"error": str(exc)}, error=str(exc))
        except Exception as exc:  # noqa: BLE001 -- the type only, never the text (it may hold a number or a name)
            self._limitado_corridas = 0
            logger.warning("%s: %s", HANDLER_NAME, type(exc).__name__)
            return JobResult(success=False, detail={"error": type(exc).__name__}, error=type(exc).__name__)
        self._limitado_corridas = 0
        return JobResult(success=True, detail=detail)

    def _limitado(self, exc: AnuraRateLimitError) -> JobResult:
        """A 429 on the token: back off to the next run (5 min) with the same refresh token, polling never stops.
        The owner is alerted once when it reaches `RATE_LIMIT_ALERTA_CORRIDAS` runs in a row."""
        self._limitado_corridas += 1
        logger.warning("%s: %s (%d runs in a row)", HANDLER_NAME, exc, self._limitado_corridas)
        if self._limitado_corridas == RATE_LIMIT_ALERTA_CORRIDAS:
            logger.info("%s: owner alert %s", HANDLER_NAME, send_to_owner(ALERTA_RATE_LIMIT))
        return JobResult(success=False, detail={"error": str(exc)}, error=str(exc))


sync = AnuraLlamadasHandler()
