"""Read-only Anura client (anura-etapa1 S4, S5).

Token rule (handoffs/anura-token-flujo.md): Anura DISABLES the API when the client_credentials (offline) token is
requested repeatedly, so this module never sends that grant. It turns the offline token from settings
(`ANURA_REFRESH_TOKEN`, no expiry) into a 300 s access token with `grant_type=refresh_token`, and reuses it until it
nearly expires. A refused refresh (a 4xx other than 429) raises `AnuraTokenError`: the caller stops polling, it never
falls back. A 429 raises `AnuraRateLimitError`: transient, the refresh token is kept and the next run retries.

Calls: GET only. Errors carry the call name and the HTTP status (or the exception type), never a URL, a body, a token,
a number or a name, and never chain the original exception.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Optional, Protocol

import httpx

EXPIRY_MARGIN = timedelta(seconds=30)
DEFAULT_EXPIRES_IN = 300
FECHA = "%Y-%m-%d %H:%M"
_INVALID = object()


class AnuraError(Exception):
    """An Anura call failed: `what` names it, `status` is the HTTP code (None for a network or decode error)."""

    def __init__(self, what: str, *, status: Optional[int] = None, kind: Optional[str] = None) -> None:
        self.what = what
        self.status = status
        super().__init__(f"Anura {what}: HTTP {status}" if status is not None else f"Anura {what}: {kind}")


class AnuraTokenError(AnuraError):
    """Anura refused the offline token: polling stops until the token in settings is replaced (never re-requested)."""


class AnuraRateLimitError(AnuraError):
    """Anura answered 429 to a refresh: transient, the refresh token is kept and the next run retries."""


class TokenSource(Protocol):
    def access_token(self) -> str: ...

    def invalidate(self) -> None: ...


class AnuraTokens:
    """The access token, from the refresh grant only, cached in memory until `EXPIRY_MARGIN` before it expires."""

    def __init__(
        self,
        token_url: str,
        *,
        client_id: str,
        client_password: str,
        refresh_token: str,
        transport: Optional[httpx.BaseTransport] = None,
        now: Optional[Callable[[], datetime]] = None,
        timeout: float = 20.0,
        on_rotate: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._url = token_url
        self._client_id = client_id
        self._auth = (client_id, client_password)
        self._refresh = refresh_token
        self._on_rotate = on_rotate
        self._transport = transport
        self._timeout = timeout
        self._now = now or (lambda: datetime.now(UTC))
        self._token: Optional[str] = None
        self._expires_at: Optional[datetime] = None

    def invalidate(self) -> None:
        self._token = None
        self._expires_at = None

    def access_token(self) -> str:
        now = self._now()
        if self._token and self._expires_at and now < self._expires_at - EXPIRY_MARGIN:
            return self._token
        form = {"grant_type": "refresh_token", "refresh_token": self._refresh, "client_id": self._client_id}
        try:
            with httpx.Client(transport=self._transport, timeout=self._timeout) as http:
                response = http.post(self._url, data=form, auth=self._auth)
        except httpx.HTTPError as exc:
            raise AnuraError("token", kind=type(exc).__name__) from None
        if response.status_code == 429:
            raise AnuraRateLimitError("token", status=429) from None
        if 400 <= response.status_code < 500:
            raise AnuraTokenError("token", status=response.status_code) from None
        if response.status_code != 200:
            raise AnuraError("token", status=response.status_code) from None
        token, expires_in, refresh = _token_of(response)
        self._token = token
        self._expires_at = now + timedelta(seconds=expires_in)
        if refresh and refresh != self._refresh:
            # Keycloak rotated the refresh token: the next refresh sends the new one, and the caller persists it.
            self._refresh = refresh
            if self._on_rotate:
                self._on_rotate(refresh)
        return token


def _token_of(response: httpx.Response) -> tuple[str, int, Optional[str]]:
    """(access token, its lifetime in seconds, the refresh token when the answer carries one)."""
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not body.get("access_token"):
        raise AnuraError("token", kind="InvalidJSON")
    refresh = body.get("refresh_token")
    expires_in = _segundos(body.get("expires_in"))
    if expires_in is None:
        raise AnuraError("token", kind="InvalidJSON")
    return str(body["access_token"]), expires_in, refresh if isinstance(refresh, str) and refresh else None


def _segundos(valor: Any) -> Optional[int]:
    """`expires_in` as whole seconds (missing = the 300 s default), or None when it is not a number."""
    if valor in (None, ""):
        return DEFAULT_EXPIRES_IN
    if isinstance(valor, bool):
        return None
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


class AnuraClient:
    """GET-only access to the tenant's call history (`/tenants/stats/cdrs/`)."""

    def __init__(
        self,
        base_url: str,
        tokens: TokenSource,
        *,
        transport: Optional[httpx.BaseTransport] = None,
        timeout: float = 60.0,
    ) -> None:
        self._tokens = tokens
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"), headers={"Accept": "application/json"}, transport=transport, timeout=timeout
        )

    def close(self) -> None:
        self._http.close()

    def cdrs(self, desde: datetime, hasta: datetime, *, timeout: Optional[float] = None) -> list[dict[str, Any]]:
        """Every call dialed in [desde, hasta] (Anura's local time, minute precision), as Anura returns them.
        `timeout` (seconds) bounds each phase of this request (connect, send, each read) below the client's default,
        so the caller's run budget bounds the wait."""
        params = {"startDate": desde.strftime(FECHA), "endDate": hasta.strftime(FECHA)}
        headers = {"Authorization": f"Bearer {self._tokens.access_token()}"}
        limite: Any = httpx.USE_CLIENT_DEFAULT if timeout is None else httpx.Timeout(timeout)
        try:
            response = self._http.get("/tenants/stats/cdrs/", params=params, headers=headers, timeout=limite)
        except httpx.HTTPError as exc:
            raise AnuraError("cdrs", kind=type(exc).__name__) from None
        if response.status_code in (401, 403):
            self._tokens.invalidate()
        if response.status_code not in (200, 204):
            raise AnuraError("cdrs", status=response.status_code) from None
        if response.status_code == 204 or not response.content.strip():
            return []
        body: Any = _INVALID
        try:
            body = response.json()
        except ValueError:  # raised below, outside the handler: the decode error (which holds the body) is not chained
            pass
        if body is None:
            return []
        if not isinstance(body, list):
            raise AnuraError("cdrs", kind="InvalidJSON")
        return body
