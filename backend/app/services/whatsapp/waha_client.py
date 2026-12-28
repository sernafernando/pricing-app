"""Read-only WAHA client: GET only, never sends, marks read or changes a session.

Pricing's WAHA key is an admin key, so every request (this client's and `WahaSender`'s) passes one allowlist,
`permitir`, run as an httpx request hook: a method and path outside it raise `WahaBloqueado` before any network I/O.

The API key travels in the `X-Api-Key` header only. Errors carry the status code (or the exception type) and nothing
else: no URL, no body, no chained exception, so neither the key nor a customer's data can reach a log.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional
from urllib.parse import quote

import httpx

from app.services.whatsapp.numero import numero_de

LIDS_PAGE = 500
CONTACTS_PAGE = 500
MAX_PAGES = 200  # 100,000 rows per listing: far above a phone's contacts; a server ignoring `offset` stops here


class WahaError(Exception):
    """A WAHA call failed: `what` names the call, `status` the HTTP code (None for a network error), `kind` the
    error kind otherwise (an httpx exception name, or TooLarge for media past its limit)."""

    def __init__(self, what: str, *, status: Optional[int] = None, kind: Optional[str] = None) -> None:
        self.what = what
        self.status = status
        self.kind = kind
        super().__init__(f"WAHA {what}: HTTP {status}" if status is not None else f"WAHA {what}: {kind}")


class WahaBloqueado(WahaError):
    """A request outside the allowlist: refused before it leaves."""

    def __init__(self) -> None:
        super().__init__("request", kind="NotAllowed")


@dataclass(frozen=True)
class SesionWaha:
    """A session as WAHA reports it: `estado` (WORKING, STOPPED, STARTING, SCAN_QR_CODE, FAILED...), None when the
    answer carries none, and the phone number connected to it (its digits), None when there is none."""

    estado: Optional[str]
    numero: Optional[str]


def leer_sesion(respuesta: Any) -> SesionWaha:
    datos = respuesta if isinstance(respuesta, dict) else {}
    estado = datos.get("status")
    return SesionWaha(estado if isinstance(estado, str) else None, numero_de(datos.get("me")))


_SEGMENTO = r"[^/]+"
# What the read client and the sender may ask WAHA: the reader's GETs and the inbox send (W1). Linking a phone has
# its own client and its own allowlist (`waha_vinculador`).
PERMITIDOS: dict[str, tuple[re.Pattern[str], ...]] = {
    "GET": tuple(
        re.compile(p)
        for p in (
            rf"/api/{_SEGMENTO}/chats/all/messages",
            rf"/api/{_SEGMENTO}/lids",
            r"/api/contacts/all",
            rf"/api/{_SEGMENTO}/chats/{_SEGMENTO}/messages/{_SEGMENTO}",
            rf"/api/files/{_SEGMENTO}(/{_SEGMENTO})*",
            rf"/api/sessions/{_SEGMENTO}",  # the sender reads the line's status before sending (read only)
        )
    ),
    # the sender's sends: a text, a photo, a file, contact cards (WAHA GOWS has no forward: a forward re-sends one of these)
    "POST": tuple(
        re.compile(p) for p in (r"/api/sendText", r"/api/sendImage", r"/api/sendFile", r"/api/sendContactVcard")
    ),
    "PUT": (re.compile(rf"/api/{_SEGMENTO}/chats/{_SEGMENTO}/messages/{_SEGMENTO}"),),  # the sender's edit of a text
}


def permitir(request: httpx.Request, permitidos: Mapping[str, tuple[re.Pattern[str], ...]] = PERMITIDOS) -> None:
    """httpx request hook: raise unless the method and the whole (decoded) path are allowlisted."""
    path = request.url.path
    if ".." in path or not any(p.fullmatch(path) for p in permitidos.get(request.method, ())):
        raise WahaBloqueado()


def http_waha(
    base_url: str,
    api_key: str,
    transport: Optional[httpx.BaseTransport],
    timeout: float,
    permitidos: Mapping[str, tuple[re.Pattern[str], ...]] = PERMITIDOS,
) -> httpx.Client:
    """The one way to build an HTTP client for WAHA: key in the header, every request through `permitir`."""
    return httpx.Client(
        base_url=base_url.rstrip("/"),
        headers={"X-Api-Key": api_key, "Accept": "application/json"},
        transport=transport,
        timeout=timeout,
        event_hooks={"request": [lambda request: permitir(request, permitidos)]},
    )


class WahaClient:
    def __init__(
        self, base_url: str, api_key: str, *, transport: Optional[httpx.BaseTransport] = None, timeout: float = 60.0
    ) -> None:
        self._http = http_waha(base_url, api_key, transport, timeout)

    def close(self) -> None:
        self._http.close()

    def _get(self, what: str, path: str, params: dict[str, Any]) -> Any:
        try:
            response = self._http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise WahaError(what, kind=type(exc).__name__) from None
        if response.status_code != 200:
            raise WahaError(what, status=response.status_code) from None
        try:
            return response.json()
        except ValueError:  # raised outside the handler: the decode error (which holds the body) is not chained
            pass
        raise WahaError(what, kind="InvalidJSON")

    def session_status(self, session: str) -> Optional[str]:
        """The session's status as WAHA reports it (WORKING, STOPPED, STARTING, SCAN_QR_CODE, FAILED), for the
        "Estado de WhatsApp" panel; None when the answer carries none."""
        return self.session_info(session).estado

    def session_info(self, session: str) -> SesionWaha:
        """The session's status and the number connected to it."""
        return leer_sesion(self._get("session", f"/api/sessions/{quote(session, safe='')}", {}))

    def messages_page(self, session: str, *, since: Optional[int], limit: int, offset: int) -> list[dict[str, Any]]:
        """One page of every chat's messages, oldest first, media not downloaded; `since` = epoch seconds (inclusive)."""
        # oldest first (WAHA's default is newest first): new messages land after the offset a resumed pass holds
        params: dict[str, Any] = {
            "limit": limit,
            "offset": offset,
            "downloadMedia": "false",
            "sortBy": "timestamp",
            "sortOrder": "asc",
        }
        if since is not None:
            params["filter.timestamp.gte"] = since
        return self._get("messages", f"/api/{quote(session)}/chats/all/messages", params) or []

    def lids(self, session: str) -> dict[str, str]:
        """WhatsApp's hidden ids (`…@lid`) to phone digits, every mapping the session knows."""
        out: dict[str, str] = {}
        offset = 0
        for _ in range(MAX_PAGES):
            page = self._get("lids", f"/api/{quote(session)}/lids", {"limit": LIDS_PAGE, "offset": offset}) or []
            for row in page:
                if row.get("lid") and row.get("pn"):
                    out[row["lid"]] = row["pn"].split("@")[0]
            if len(page) < LIDS_PAGE:
                return out
            offset += len(page)
        raise WahaError("lids", kind="TooManyPages")

    def contacts(self, session: str) -> dict[str, str]:
        """Each contact's id (`…@lid` or `…@c.us`) to its name: the one the seller saved, else the contact's WhatsApp
        profile name. Contacts with neither are left out."""
        out: dict[str, str] = {}
        offset = 0
        for _ in range(MAX_PAGES):
            params = {"session": session, "limit": CONTACTS_PAGE, "offset": offset}
            page = self._get("contacts", "/api/contacts/all", params) or []
            for row in page:
                name = (row.get("name") or row.get("pushname") or "").strip()
                if row.get("id") and name:
                    out[row["id"]] = name
            if len(page) < CONTACTS_PAGE:
                return out
            offset += len(page)
        raise WahaError("contacts", kind="TooManyPages")

    def message_media(
        self, session: str, chat_jid: str, message_id: str, destino: Any, *, max_bytes: int
    ) -> Optional[str]:
        """Download one message's media into the open binary file `destino` and return its mimetype; None when
        WhatsApp no longer has it (WAHA answers 404, or the message without a media url). A timeout or any other
        failure raises `WahaError`: WAHA being slow or down is not the file being gone.
        Raises `WahaError("media", kind="TooLarge")` past `max_bytes`. The file is asked by its path on this same
        WAHA (never another host), with the same key."""
        path = f"/api/{quote(session)}/chats/{quote(chat_jid)}/messages/{quote(message_id)}"
        try:
            message = self._get("message", path, {"downloadMedia": "true"})
        except WahaError as error:
            if error.status == 404:
                return None
            raise
        media = (message or {}).get("media") or {}
        if not media.get("url") or media.get("error"):
            return None
        url = httpx.URL(media["url"])
        try:
            with self._http.stream("GET", url.raw_path.decode()) as response:
                if response.status_code == 404:
                    return None
                if response.status_code != 200:
                    raise WahaError("media", status=response.status_code) from None
                leidos = 0
                for parte in response.iter_bytes():
                    leidos += len(parte)
                    if leidos > max_bytes:
                        raise WahaError("media", kind="TooLarge")
                    destino.write(parte)
                tipo = media.get("mimetype") or response.headers.get("content-type") or "application/octet-stream"
        except httpx.HTTPError as exc:
            raise WahaError("media", kind=type(exc).__name__) from None
        return tipo
