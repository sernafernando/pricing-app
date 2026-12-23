"""Read-only Anura client (anura-etapa1 S4, S5).

Token rule (handoffs/anura-token-flujo.md): Anura DISABLES the API when the client_credentials (offline) token is
requested repeatedly, so this module never sends that grant (only `renovacion` does, with its limits). It turns the
offline token (the stored one, or `ANURA_REFRESH_TOKEN`) into a 300 s access token with `grant_type=refresh_token`,
and reuses it until it nearly expires. A refused refresh (a 4xx other than 429) raises `AnuraTokenError`: the worker
renews the token. A 429 raises `AnuraRateLimitError`: transient, the refresh token is kept and the next run retries.

Calls: GET only. Errors carry the call name and the HTTP status (or the exception type), never a URL, a body, a token,
a number or a name, and never chain the original exception. A refused token also carries the OAuth error code and
description (`detalle`), for the log.
"""

from __future__ import annotations

import contextvars
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Iterator, Optional, Protocol

import httpx

EXPIRY_MARGIN = timedelta(seconds=30)
DEFAULT_EXPIRES_IN = 300
FECHA = "%Y-%m-%d %H:%M"
_INVALID = object()


class AnuraError(Exception):
    """An Anura call failed: `what` names it, `status` is the HTTP code (None for a network or decode error)."""

    def __init__(
        self,
        what: str,
        *,
        status: Optional[int] = None,
        kind: Optional[str] = None,
        codigo: Optional[str] = None,
        descripcion: Optional[str] = None,
    ) -> None:
        self.what = what
        self.status = status
        self.codigo = codigo
        self.descripcion = descripcion
        super().__init__(f"Anura {what}: HTTP {status}" if status is not None else f"Anura {what}: {kind}")

    @property
    def detalle(self) -> str:
        """The error with the OAuth code and description Anura gave, for the log."""
        motivo = ": ".join(t for t in (self.codigo, self.descripcion) if t)
        return f"{self} ({motivo})" if motivo else str(self)


class AnuraTokenError(AnuraError):
    """Anura refused the refresh token, or there is none: it needs another one (`renovacion`)."""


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
        on_rotate: Optional[Callable[[str], Optional[bool]]] = None,  # True when it stored the rotated token
        refresh_vigente: Optional[Callable[[], str]] = None,
    ) -> None:
        self._url = token_url
        self._client_id = client_id
        self._auth = (client_id, client_password)
        self._refresh = refresh_token
        self._on_rotate = on_rotate
        self._refresh_vigente = refresh_vigente
        self._leido = refresh_token  # the stored token last seen (the starting one comes from the store or .env)
        self._transport = transport
        self._timeout = timeout
        self._now = now or (lambda: datetime.now(UTC))
        self._token: Optional[str] = None
        self._expires_at: Optional[datetime] = None

    @property
    def refresh_en_uso(self) -> str:
        """The refresh token the last refresh sent (a secret): what a refusal refers to."""
        return self._refresh

    def invalidate(self) -> None:
        self._token = None
        self._expires_at = None

    def _releer_refresh(self) -> None:
        """Start each refresh from the stored refresh token when it CHANGED since the last read (the worker and the
        web process share it, and either may rotate it). An unchanged stored token never replaces the one in memory:
        after a rotation whose write failed, the store still holds the old one Keycloak no longer accepts. A failed
        read keeps the one in memory."""
        if self._refresh_vigente is None:
            return
        try:
            vigente = self._refresh_vigente()
        except Exception:  # noqa: BLE001 -- best effort: the token in memory is still valid for this refresh
            return
        if vigente and vigente != self._leido:
            self._refresh = vigente
            self._leido = vigente

    def access_token(self) -> str:
        now = self._now()
        if self._token and self._expires_at and now < self._expires_at - EXPIRY_MARGIN:
            return self._token
        self._releer_refresh()
        if not self._refresh:
            raise AnuraTokenError("token", kind="NoToken")
        form = {"grant_type": "refresh_token", "refresh_token": self._refresh, "client_id": self._client_id}
        try:
            with httpx.Client(transport=self._transport, timeout=self._timeout) as http:
                response = http.post(self._url, data=form, auth=self._auth)
        except httpx.HTTPError as exc:
            raise AnuraError("token", kind=type(exc).__name__) from None
        if response.status_code == 429:
            raise AnuraRateLimitError("token", status=429) from None
        if 400 <= response.status_code < 500:
            codigo, descripcion = detalle_oauth(response, (self._refresh, self._auth[1]))
            raise AnuraTokenError(
                "token", status=response.status_code, codigo=codigo, descripcion=descripcion
            ) from None
        if response.status_code != 200:
            raise AnuraError("token", status=response.status_code) from None
        token, expires_in, refresh = _token_of(response)
        self._token = token
        self._expires_at = now + timedelta(seconds=expires_in)
        if refresh and refresh != self._refresh:
            # Keycloak rotated the refresh token: the next refresh sends the new one, and the caller persists it.
            self._refresh = refresh
            if self._on_rotate and self._on_rotate(refresh):
                self._leido = refresh  # stored: the store now holds it, so it is the stored token last seen
        return token


def detalle_oauth(response: httpx.Response, secretos: tuple[str, ...]) -> tuple[Optional[str], Optional[str]]:
    """The `error` and `error_description` of a refused token request, one line each, without the secrets sent."""
    try:
        body = response.json()
    except ValueError:
        return None, None
    if not isinstance(body, dict):
        return None, None

    def limpio(valor: Any, largo: int) -> Optional[str]:
        if not isinstance(valor, str):
            return None
        for secreto in secretos:
            if secreto:
                valor = valor.replace(secreto, "***")
        return " ".join(valor.split())[:largo] or None

    return limpio(body.get("error"), 80), limpio(body.get("error_description"), 200)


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


def _recortado(valor: Any, largo: int) -> Optional[str]:
    """A stripped text cut to its column's length, or None when it is not text or is blank."""
    return (valor.strip()[:largo] or None) if isinstance(valor, str) else None


class AnuraClient:
    """GET-only access to the tenant's call history (`/tenants/stats/cdrs/`), a call's extra info and its accounts."""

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

    def _get_json(self, what: str, path: str, timeout: Optional[float]) -> Any:
        """One GET with the bearer token: the decoded body, or None for a 204 or an empty answer. Same rules as
        `cdrs`: a 401/403 drops the cached token, any other status but 200/204 is an `AnuraError` with the status
        only, and neither the body nor the transport error is ever chained."""
        headers = {"Authorization": f"Bearer {self._tokens.access_token()}"}
        limite: Any = httpx.USE_CLIENT_DEFAULT if timeout is None else httpx.Timeout(timeout)
        try:
            response = self._http.get(path, headers=headers, timeout=limite)
        except httpx.HTTPError as exc:
            raise AnuraError(what, kind=type(exc).__name__) from None
        if response.status_code in (401, 403):
            self._tokens.invalidate()
        if response.status_code not in (200, 204):
            raise AnuraError(what, status=response.status_code) from None
        if response.status_code == 204 or not response.content.strip():
            return None
        body: Any = _INVALID
        try:
            body = response.json()
        except ValueError:  # raised below, outside the handler: the decode error (which holds the body) is not chained
            pass
        if body is _INVALID:
            raise AnuraError(what, kind="InvalidJSON")
        return body

    def cuentas(self, *, timeout: Optional[float] = None) -> dict[str, int]:
        """The tenant's accounts by name (`GET /tenants/config/accounts`, an array of `{id, name}`). A name two
        accounts share is left out: it cannot say which one it is."""
        body = self._get_json("accounts", "/tenants/config/accounts", timeout)
        if body is None:
            return {}
        if not isinstance(body, list):
            raise AnuraError("accounts", kind="InvalidJSON")
        cuentas: dict[str, int] = {}
        repetidos: set[str] = set()
        for item in body:
            if not isinstance(item, dict):
                continue
            nombre, ident = item.get("name"), item.get("id")
            if not isinstance(nombre, str) or not nombre.strip() or not str(ident).isdigit():
                continue
            nombre = nombre.strip()
            if nombre in cuentas:
                repetidos.add(nombre)
            cuentas[nombre] = int(ident)
        return {n: i for n, i in cuentas.items() if n not in repetidos}

    def cuentas_info(self, *, timeout: Optional[float] = None) -> list[dict[str, Any]]:
        """The tenant's accounts with their extension (`GET /tenants/config/accounts/info`, an array of
        AccountInfoDTO): `{id, nombre, extension, tipo}` each, the internos' labels. `extension` is the first entry of
        `extensionList` that is all digits (a voicemail also lists a feature code such as "*869"), else the first one;
        `tipo` is `type.name`. An entry without a numeric `account.id` is skipped."""
        body = self._get_json("accounts-info", "/tenants/config/accounts/info", timeout)
        if body is None:
            return []
        if not isinstance(body, list):
            raise AnuraError("accounts-info", kind="InvalidJSON")
        cuentas: list[dict[str, Any]] = []
        for item in body:
            account = item.get("account") if isinstance(item, dict) else None
            if not isinstance(account, dict) or not str(account.get("id", "")).isdigit():
                continue
            nombre = account.get("name")
            tipo = item.get("type")
            tipo = tipo.get("name") if isinstance(tipo, dict) else None
            extensiones = [str(e).strip() for e in item.get("extensionList") or [] if str(e).strip()]
            extension = next((e for e in extensiones if e.isdigit()), extensiones[0] if extensiones else None)
            cuentas.append(
                {
                    "id": int(account["id"]),
                    "nombre": _recortado(nombre, 120),
                    "extension": _recortado(extension, 20),
                    "tipo": _recortado(tipo, 40),
                }
            )
        return cuentas

    def extra_info(self, cdr_id: int, *, timeout: Optional[float] = None) -> dict[str, str]:
        """A call's extra info (`GET /tenants/stats/cdrs/{cdrId}/extra-info`): its `extraInfo` object (for a call
        routed through a group, `CDRX_DIAL_ACCOUNT_NAME` names the account that answered), or {} when it has none."""
        body = self._get_json("extra-info", f"/tenants/stats/cdrs/{int(cdr_id)}/extra-info", timeout)
        info = body.get("extraInfo") if isinstance(body, dict) else None
        if body is not None and not isinstance(body, dict):
            raise AnuraError("extra-info", kind="InvalidJSON")
        if not isinstance(info, dict):
            return {}
        return {str(k): v for k, v in info.items() if isinstance(v, str)}

    def grabacion(self, callid: int) -> Optional[Grabacion]:
        """The short-lived URL of a call's recording (`GET /tenants/recording/{callid}/url`, stage 2 S7), or None
        when the call has none. Only an https URL is taken; the URL is a secret and never leaves this object."""
        headers = {"Authorization": f"Bearer {self._tokens.access_token()}"}
        kind: Optional[str] = None
        try:
            response = self._http.get(f"/tenants/recording/{int(callid)}/url", headers=headers)
        except httpx.HTTPError as exc:
            kind = type(exc).__name__
        if kind is not None:  # raised outside the handler: the network error (which may hold the URL) is not chained
            raise AnuraError("recording", kind=kind)
        if response.status_code in (401, 403):
            self._tokens.invalidate()
        if response.status_code in (204, 404):
            return None
        if response.status_code != 200:
            raise AnuraError("recording", status=response.status_code)
        body: Any = _INVALID
        try:
            body = response.json()
        except ValueError:
            pass
        if not isinstance(body, list):
            raise AnuraError("recording", kind="InvalidJSON")
        for item in body:
            url = item.get("url") if isinstance(item, dict) else None
            if isinstance(url, str) and url.lower().startswith("https://"):
                return Grabacion(url=url, mime=_mime_audio(item.get("mimeType")))
        return None


@dataclass(frozen=True)
class Grabacion:
    """A recording's short-lived URL (a secret: kept out of the repr) and its audio type."""

    url: str = field(repr=False)
    mime: str


def _mime_audio(valor: Any) -> str:
    """The recording's type when it is an audio one, else `audio/mpeg` (Anura records mp3)."""
    if isinstance(valor, str) and valor.lower().startswith("audio/"):
        return valor
    return "audio/mpeg"


# httpx logs every request URL at INFO ("HTTP Request: GET <url>") and httpcore the host at DEBUG. A recording's
# URL is signed: while it is fetched, those records are dropped (logger filters are not inherited: one per logger).
_SIN_URL: contextvars.ContextVar[bool] = contextvars.ContextVar("anura_audio_sin_url", default=False)


class _SinUrl(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _SIN_URL.get()


for _nombre in ("httpx", "httpcore", "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy"):
    logging.getLogger(_nombre).addFilter(_SinUrl())


class AudioAnura:
    """An open recording download: `chunks()` streams its bytes and closes it at the end (or on `close()`)."""

    def __init__(self, http: httpx.Client, response: httpx.Response, mime: str) -> None:
        self._http = http
        self._response = response
        self.mime = mime

    def chunks(self) -> Iterator[bytes]:
        try:
            partes = self._response.iter_bytes()
            while True:
                marca = _SIN_URL.set(True)
                try:
                    parte = next(partes, None)
                finally:
                    _SIN_URL.reset(marca)
                if parte is None:
                    return
                yield parte
        finally:
            self.close()

    def close(self) -> None:
        self._response.close()
        self._http.close()


def abrir_audio(
    grabacion: Grabacion, *, transport: Optional[httpx.BaseTransport] = None, timeout: float = 30.0
) -> AudioAnura:
    """Open the recording's audio (GET, no Anura token: the URL is signed). Only that https URL is fetched: a
    redirect is an error, never followed (it could leave https). Errors carry the status or the exception type only,
    never the URL."""
    if not grabacion.url.lower().startswith("https://"):
        raise AnuraError("audio", kind="InsecureURL")
    http = httpx.Client(transport=transport, timeout=timeout, follow_redirects=False)
    kind: Optional[str] = None
    marca = _SIN_URL.set(True)
    try:
        response = http.send(http.build_request("GET", grabacion.url), stream=True)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:  # InvalidURL is not an HTTPError, and its text holds the URL
        kind = type(exc).__name__
    finally:
        _SIN_URL.reset(marca)
    if kind is not None:
        http.close()
        raise AnuraError("audio", kind=kind)
    if response.status_code != 200:
        response.close()
        http.close()
        raise AnuraError("audio", status=response.status_code)
    tipo = response.headers.get("content-type", "").split(";")[0].strip()
    return AudioAnura(http, response, tipo if tipo.lower().startswith("audio/") else grabacion.mime)
