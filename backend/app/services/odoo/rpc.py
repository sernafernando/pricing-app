"""JSON-RPC client to Odoo, always under ONE person's own identity (owner L4; study §3).

Every call is Odoo's `object.execute_kw(db, uid, key, model, method, args, kwargs)` on `/jsonrpc`, with the uid and API
key of the Pricing user it acts for (`Identidad`, built only by `app.services.odoo.credenciales`).

- Transport: the internal TLS endpoint (`ODOO_URL`, https only), verified against the internal CA (`ODOO_CA_BUNDLE`);
  one pooled `httpx.Client` per process, so calls reuse connections.
- Secrets: no request or response body is ever logged; a log line names only `model.method`, the Odoo uid and the
  duration. An error carries `model.method` and Odoo's own message, never the arguments or the key (and the key is
  masked out of Odoo's message, in case Odoo ever echoed it). `Identidad`'s repr hides the key.
"""

from __future__ import annotations

import itertools
import logging
import ssl
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import httpx

logger = logging.getLogger(__name__)

RUTA_JSONRPC = "/jsonrpc"


class OdooNoConfigurado(RuntimeError):
    """`ODOO_URL` / `ODOO_DB` unset, or the URL is not https: Odoo is off."""


class OdooError(RuntimeError):
    """An Odoo call failed. `operacion` is `model.method`; the message never holds the arguments or the key."""

    def __init__(self, operacion: str, mensaje: str) -> None:
        super().__init__(f"{operacion}: {mensaje}")
        self.operacion = operacion


class OdooCredencialesInvalidas(OdooError):
    """Odoo refused the key (expired, revoked, or the twin was archived). Study §8.1 calls it `OdooClaveInvalida`."""


class OdooPermiso(OdooError):
    """Odoo's AccessError: the person's own Odoo rights forbid it (an endpoint answers 403)."""


class OdooNoExiste(OdooError):
    """Odoo's MissingError: the record is gone or not visible to the person (404)."""


class OdooValidacion(OdooError):
    """Odoo's UserError or ValidationError: its own message is meant for the person (422)."""

    def __init__(self, operacion: str, mensaje: str) -> None:
        super().__init__(operacion, mensaje)
        self.mensaje_odoo = mensaje


class OdooMetodoInexistente(OdooError):
    """The addon installed in Odoo is older than this code: it does not have the method."""


class OdooNoResponde(OdooError):
    """Timeout, connection error, HTTP error or a non JSON-RPC answer (503)."""


OdooClaveInvalida = OdooCredencialesInvalidas

# Odoo's exception class (`error.data.name`) -> our error type; anything else is a plain OdooError.
_ERRORES_ODOO: dict[str, type[OdooError]] = {
    "odoo.exceptions.AccessDenied": OdooCredencialesInvalidas,
    "odoo.exceptions.AccessError": OdooPermiso,
    "odoo.exceptions.MissingError": OdooNoExiste,
    "odoo.exceptions.UserError": OdooValidacion,
    "odoo.exceptions.ValidationError": OdooValidacion,
}


@dataclass(frozen=True)
class Identidad:
    """Who a call acts as in Odoo: the twin's uid and that person's own API key. The key never shows in its repr."""

    uid: int
    key: str = field(repr=False)


class OdooRpc:
    """A pooled, CA-verified JSON-RPC client to one Odoo database."""

    def __init__(
        self,
        url: str,
        db: str,
        ca_bundle: Optional[str] = None,
        timeout: float = 15.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        if not url or not url.lower().startswith("https://"):
            raise OdooNoConfigurado("ODOO_URL must be an https:// URL")
        if not db:
            raise OdooNoConfigurado("ODOO_DB is not set")
        self._db = db
        self._ids = itertools.count(1)
        # Pinned to the internal CA, fail closed: no CA bundle (or one that cannot be read) means Odoo is off, never a
        # fallback to the system trust store. Only an injected transport (tests) carries no TLS at all.
        verificacion: ssl.SSLContext | bool = True
        if transport is None:
            if not ca_bundle:
                raise OdooNoConfigurado("ODOO_CA_BUNDLE is not set")
            fallo_ca: Optional[str] = None
            try:
                verificacion = ssl.create_default_context(cafile=ca_bundle)
            except (OSError, ssl.SSLError) as exc:
                fallo_ca = type(exc).__name__
            if fallo_ca is not None:
                raise OdooNoConfigurado(f"ODOO_CA_BUNDLE cannot be loaded ({fallo_ca})")
        self._client = httpx.Client(
            base_url=url.rstrip("/"),
            verify=verificacion,
            timeout=timeout,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            transport=transport,
        )

    def __repr__(self) -> str:
        return f"OdooRpc(db={self._db!r})"

    def close(self) -> None:
        self._client.close()

    def execute_kw(
        self,
        identidad: Identidad,
        model: str,
        method: str,
        args: Sequence[Any] = (),
        kwargs: Optional[dict] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        """`model.method(*args, **kwargs)` in Odoo as `identidad`; returns Odoo's result. `timeout` (seconds) replaces
        the client's own for this call."""
        operacion = f"{model}.{method}"
        payload = {
            "jsonrpc": "2.0",
            "method": "call",
            "id": next(self._ids),
            "params": {
                "service": "object",
                "method": "execute_kw",
                "args": [self._db, identidad.uid, identidad.key, model, method, list(args), dict(kwargs or {})],
            },
        }
        inicio = time.monotonic()
        # The httpx exception may hold the request (and so the key) in its text: it must not even stay attached as
        # `__context__` of what we raise (`from None` only hides it from tracebacks), so the error is raised OUTSIDE
        # the except block and only the exception's type name leaves.
        fallo: Optional[str] = None
        try:
            respuesta = self._client.post(
                RUTA_JSONRPC, json=payload, timeout=httpx.USE_CLIENT_DEFAULT if timeout is None else timeout
            )
        except httpx.HTTPError as exc:
            fallo = type(exc).__name__
        if fallo is not None:
            logger.warning("odoo %s uid=%s failed: %s", operacion, identidad.uid, fallo)
            raise OdooNoResponde(operacion, f"connection error ({fallo})")
        ms = (time.monotonic() - inicio) * 1000
        if respuesta.status_code != 200:
            logger.warning("odoo %s uid=%s HTTP %s %.0fms", operacion, identidad.uid, respuesta.status_code, ms)
            raise OdooNoResponde(operacion, f"HTTP {respuesta.status_code}")
        cuerpo: Any = None
        try:
            cuerpo = respuesta.json()
        except ValueError:
            fallo = "invalid JSON-RPC response"
        if fallo is None and not isinstance(cuerpo, dict):
            fallo = "invalid JSON-RPC response"
        if fallo is not None:
            raise OdooNoResponde(operacion, fallo)
        error = cuerpo.get("error")
        if error and not isinstance(error, dict):
            raise OdooNoResponde(operacion, "invalid JSON-RPC response")
        if error:
            datos = error.get("data")
            datos = datos if isinstance(datos, dict) else {}
            mensaje = str(datos.get("message") or error.get("message") or "error")
            if identidad.key:
                mensaje = mensaje.replace(identidad.key, "***")
            logger.warning("odoo %s uid=%s error %.0fms", operacion, identidad.uid, ms)
            if mensaje == f"The method '{operacion}' does not exist":  # an AttributeError, as many others
                raise OdooMetodoInexistente(operacion, mensaje)
            raise _ERRORES_ODOO.get(str(datos.get("name") or ""), OdooError)(operacion, mensaje)
        logger.info("odoo %s uid=%s %.0fms", operacion, identidad.uid, ms)
        return cuerpo.get("result")


_cliente: Optional[OdooRpc] = None
_lock = threading.Lock()


def cliente() -> OdooRpc:
    """The process-wide client from the settings (one connection pool)."""
    global _cliente
    if _cliente is None:
        with _lock:
            if _cliente is None:
                from app.core.config import settings

                _cliente = OdooRpc(
                    settings.ODOO_URL or "",
                    settings.ODOO_DB or "",
                    settings.ODOO_CA_BUNDLE,
                    settings.ODOO_TIMEOUT_SEGUNDOS,
                )
    return _cliente
