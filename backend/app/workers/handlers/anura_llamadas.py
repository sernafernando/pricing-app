"""`anura.llamadas`: every 5 min, read Anura's call history and store it in Pricing (anura-etapa1 S1, S5).

No cron: a schedule-only handler on the main worker (`pricing-worker.service` / `REGISTRY`), in its own thread so a
slow Anura never delays `order_metrics.drain`. The first runs are the backfill (`app.services.anura.llamadas`).
Read-only toward Anura. Unset `ANURA_CLIENT_ID` / `ANURA_CLIENT_PASSWORD` = nothing runs.

Token (S5): the access token is cached in this handler across runs. When Anura refuses the offline token (it
ends the session at about 20 days), `app.services.anura.renovacion` gets a new one, within its hard limits, and the
sync resumes in the same run; it also renews it ahead, at night. While it cannot, the runs do not call Anura, except
one plain refresh a day in case the token works again. Only production requests a token. When Anura rotates the refresh token, the new one is stored in `anura_credencial`
(`app.services.anura.credencial`) and used from then on, also after a restart, until the owner loads a different
`ANURA_REFRESH_TOKEN`. A 429 on the token is not a refusal: the same token is retried next run, and the owner is alerted of a 429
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
from app.services.anura import acceso, renovacion
from app.services.anura.client import AnuraClient, AnuraError, AnuraRateLimitError, AnuraTokenError, AnuraTokens
from app.services.anura.llamadas import SessionFactory, sincronizar
from app.services.wabot_client import send_to_owner
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

HANDLER_NAME = "anura.llamadas"
REINTENTO_RECHAZADO = timedelta(days=1)
# A 429 on the token is retried every run; the owner hears of it only when it lasts this many runs in a row (1 h).
RATE_LIMIT_ALERTA_CORRIDAS = 12
ALERTA_RATE_LIMIT = (
    "Pricing: Anura responde 429 (demasiados pedidos) al renovar el acceso desde hace una hora. La lectura de "
    "llamadas sigue reintentando cada 5 minutos con el mismo token; si no se normaliza, consultar con Anura."
)


def _configured() -> bool:
    return bool(settings.ANURA_CLIENT_ID and settings.ANURA_CLIENT_PASSWORD)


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
        self._rechazado: Optional[tuple[str, datetime]] = None  # the refused refresh token (secret), and when
        self._limitado_corridas = 0
        self._renovado_at: Optional[datetime] = None  # when Pricing last renewed the access by itself

    def _token_source(self) -> AnuraTokens:
        """The token client, built once per process (`acceso`): every refresh starts from the stored token."""
        if self._tokens is None:
            self._tokens = acceso.construir_tokens(
                self._session_factory, transport=self._token_transport, origen=HANDLER_NAME, config=settings
            )
        return self._tokens

    def run(self, ctx: WorkerContext) -> JobResult:
        if not _configured():
            return JobResult(success=True, detail={"skipped": "anura_not_configured"})
        if self._rechazado and self._now() - self._rechazado[1] >= REINTENTO_RECHAZADO:
            self._rechazado = None
        renovacion_previa: Optional[str] = None
        result: Optional[JobResult] = None
        for _ in range(3):  # refused, resumed with the token another process stored, refused again: renewed
            if self._rechazado is not None:
                renovacion_previa = self._renovar(self._rechazado[0])
                if renovacion_previa not in (renovacion.RENOVADA, renovacion.YA_RENOVADA):
                    return result or JobResult(
                        success=True, detail={"skipped": "anura_token_refused", "renovacion": renovacion_previa}
                    )
                self._rechazado = None
            result = self._corrida(ctx)
            if self._rechazado is None:
                break
        assert result is not None
        if result.success and renovacion_previa is None:
            self._adelantar()
        if result.success and self._renovado_at is not None:  # shown in the worker's `last_result`
            result = JobResult(
                success=True, detail={**result.detail, "acceso_renovado_at": self._renovado_at.isoformat()}
            )
        return result

    def _renovar(self, rechazado: Optional[str]) -> str:
        """Ask `renovacion` for a working token (None = ahead of time). Its state; an error is logged by type."""
        if settings.is_dev_or_test:  # its database does not know production's limits: it must never request one
            return renovacion.SOLO_PRODUCCION
        try:
            estado = renovacion.renovar(
                self._session_factory,
                settings,
                rechazado=rechazado,
                now=self._now,
                transport=self._token_transport,
                alertar=lambda mensaje: send_to_owner(mensaje),
            ).estado
        except Exception as exc:  # noqa: BLE001 -- the type only; the attempt, if made, is already recorded
            logger.warning("%s: renewal: %s", HANDLER_NAME, type(exc).__name__)
            return renovacion.ESPERA
        if estado in (renovacion.RENOVADA, renovacion.YA_RENOVADA):
            self._tokens = None
        if estado == renovacion.RENOVADA:
            self._renovado_at = self._now()
        return estado

    def _adelantar(self) -> None:
        """Renew before Anura ends the session, when it is time. The current token stays in use if it fails."""
        try:
            with self._session_factory() as db:
                toca = renovacion.toca_adelantar(db, settings, self._now())
                self._renovado_at = renovacion.renovado_at(db)
        except Exception as exc:  # noqa: BLE001 -- checked again next run
            logger.warning("%s: renewal: %s", HANDLER_NAME, type(exc).__name__)
            return
        if toca:
            self._renovar(None)

    def _corrida(self, ctx: WorkerContext) -> JobResult:
        """One sync with the current token. A refused token is left in `_rechazado`."""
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
            self._rechazado = (self._token_source().refresh_en_uso, self._now())
            logger.error("%s: %s", HANDLER_NAME, exc.detalle)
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
