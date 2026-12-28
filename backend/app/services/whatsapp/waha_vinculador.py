"""The WAHA calls that link a phone to a line, apart from the read client and the sender: only this client may start,
restart or log out a session and read its QR (its own allowlist; the other two are refused those paths).

The QR gives whoever scans it the whole line: it is returned to the caller and never logged, stored or put in an error.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import quote

import httpx

from app.services.whatsapp.waha_client import SesionWaha, WahaError, http_waha, leer_sesion

_SESION = r"/api/sessions/[^/]+"
PERMITIDOS_VINCULAR: dict[str, tuple[re.Pattern[str], ...]] = {
    "GET": (re.compile(_SESION), re.compile(r"/api/[^/]+/auth/qr")),
    "POST": tuple(re.compile(rf"{_SESION}/{accion}") for accion in ("start", "restart", "logout")),
}
# WAHA answers a logout after unpairing, stopping and starting the session again (some 5 s of fixed waits).
TIMEOUT = 30.0


class WahaVinculador:
    def __init__(
        self, base_url: str, api_key: str, *, transport: Optional[httpx.BaseTransport] = None, timeout: float = TIMEOUT
    ) -> None:
        self._http = http_waha(base_url, api_key, transport, timeout, PERMITIDOS_VINCULAR)

    def close(self) -> None:
        self._http.close()

    def _pedir(self, que: str, metodo: str, ruta: str) -> Any:
        try:
            respuesta = self._http.request(metodo, ruta)
        except httpx.HTTPError as exc:
            raise WahaError(que, kind=type(exc).__name__) from None
        if respuesta.status_code not in (200, 201):
            raise WahaError(que, status=respuesta.status_code) from None
        try:
            return respuesta.json()
        except ValueError:  # raised below: the decode error holds the body, and must not be chained
            pass
        raise WahaError(que, kind="InvalidJSON")

    def session_info(self, session: str) -> SesionWaha:
        return leer_sesion(self._pedir("session", "GET", f"/api/sessions/{quote(session, safe='')}"))

    def start(self, session: str) -> None:
        self._pedir("start", "POST", f"/api/sessions/{quote(session, safe='')}/start")

    def restart(self, session: str) -> None:
        self._pedir("restart", "POST", f"/api/sessions/{quote(session, safe='')}/restart")

    def logout(self, session: str) -> None:
        """Unlink the session's phone. WAHA also deletes what it had stored of it, its chats included."""
        self._pedir("logout", "POST", f"/api/sessions/{quote(session, safe='')}/logout")

    def qr(self, session: str) -> str:
        """The current QR as a base64 PNG."""
        cuerpo = self._pedir("qr", "GET", f"/api/{quote(session, safe='')}/auth/qr")
        datos = cuerpo.get("data") if isinstance(cuerpo, dict) else None
        if not isinstance(datos, str) or not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", datos):
            raise WahaError("qr", kind="InvalidAnswer")
        return datos
