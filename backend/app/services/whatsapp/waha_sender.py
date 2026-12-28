"""The only WAHA client that sends (W1): one text to one chat, `POST /api/sendText`, one file, `POST /api/sendImage`
(photos) / `POST /api/sendFile` (anything else, as a document), contact cards, `POST /api/sendContactVcard`, or the edit of a sent text,
`PUT /api/{session}/chats/{chatId}/messages/{messageId}`, after reading the session's status (`GET /api/sessions/{session}`). Kept apart from the read-only `WahaClient`, so the read path (reconcile,
media) can never send. Same allowlist and error hygiene: errors carry the status code or the exception type, never
the URL, the body or the key."""

from __future__ import annotations

import base64
from typing import Any, Optional, Sequence

from urllib.parse import quote

import httpx

from app.services.whatsapp.waha_client import SesionWaha, WahaError, http_waha, leer_sesion


# Photos WhatsApp shows inline (`sendImage`); a GIF or anything else goes as a document (`sendFile`).
IMAGENES_EN_LINEA = {"image/jpeg", "image/png", "image/webp"}


class WahaSender:
    def __init__(
        self, base_url: str, api_key: str, *, transport: Optional[httpx.BaseTransport] = None, timeout: float = 30.0
    ) -> None:
        self._http = http_waha(base_url, api_key, transport, timeout)

    def close(self) -> None:
        self._http.close()

    def session_info(self, session: str) -> SesionWaha:
        """The session's status (WORKING when it can send; STOPPED, STARTING, SCAN_QR_CODE, FAILED otherwise) and the
        number connected to it."""
        try:
            response = self._http.get(f"/api/sessions/{quote(session, safe='')}")
        except httpx.HTTPError as exc:
            raise WahaError("session", kind=type(exc).__name__) from None
        if response.status_code != 200:
            raise WahaError("session", status=response.status_code) from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        return leer_sesion(answer)

    def send_text(self, session: str, chat_id: str, text: str, reply_to: Optional[str] = None) -> dict[str, Any]:
        """Send `text` to `chat_id` from `session`, quoting message `reply_to` (a WhatsApp message id) if given;
        returns WAHA's answer (the sent message, its `id` included)."""
        body: dict[str, Any] = {"session": session, "chatId": chat_id, "text": text}
        if reply_to:
            body["reply_to"] = reply_to
        try:
            response = self._http.post("/api/sendText", json=body)
        except httpx.HTTPError as exc:
            raise WahaError("sendText", kind=type(exc).__name__) from None
        if response.status_code not in (200, 201):
            raise WahaError("sendText", status=response.status_code) from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        return answer if isinstance(answer, dict) else {}

    def send_file(
        self,
        session: str,
        chat_id: str,
        datos: bytes,
        mimetype: str,
        nombre: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send a file to `chat_id` from `session`, base64 in the body (WAHA GOWS: `sendImage`/`sendFile` take `file.data`):
        a photo WhatsApp shows inline goes through `sendImage`, anything else through `sendFile` as a document. Optional
        `caption` and quoted message `reply_to`; returns WAHA's answer (the sent message, its `id` included)."""
        ruta = "/api/sendImage" if mimetype in IMAGENES_EN_LINEA else "/api/sendFile"
        body: dict[str, Any] = {
            "session": session,
            "chatId": chat_id,
            "file": {"mimetype": mimetype, "filename": nombre, "data": base64.b64encode(datos).decode()},
        }
        if caption:
            body["caption"] = caption
        if reply_to:
            body["reply_to"] = reply_to
        operacion = ruta.rsplit("/", 1)[-1]
        try:
            response = self._http.post(ruta, json=body)
        except httpx.HTTPError as exc:
            raise WahaError(operacion, kind=type(exc).__name__) from None
        if response.status_code not in (200, 201):
            raise WahaError(operacion, status=response.status_code) from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        return answer if isinstance(answer, dict) else {}

    def send_contacts(
        self, session: str, chat_id: str, contactos: Sequence[tuple[str, str]], reply_to: Optional[str] = None
    ) -> dict[str, Any]:
        """Send contact cards, `(name, phone in digits)` each, as one message to `chat_id`; returns WAHA's answer."""
        tarjetas = [{"fullName": n, "phoneNumber": f"+{t}", "whatsappId": t} for n, t in contactos]
        body: dict[str, Any] = {"session": session, "chatId": chat_id, "contacts": tarjetas}
        if reply_to:
            body["reply_to"] = reply_to
        try:
            response = self._http.post("/api/sendContactVcard", json=body)
        except httpx.HTTPError as exc:
            raise WahaError("sendContactVcard", kind=type(exc).__name__) from None
        if response.status_code not in (200, 201):
            raise WahaError("sendContactVcard", status=response.status_code) from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        return answer if isinstance(answer, dict) else {}

    def edit_text(self, session: str, chat_id: str, message_id: str, text: str) -> dict[str, Any]:
        """Change the text of message `message_id` (its WhatsApp id) of `chat_id`; returns WAHA's answer."""
        ruta = f"/api/{quote(session, safe='')}/chats/{quote(chat_id, safe='')}/messages/{quote(message_id, safe='')}"
        try:
            response = self._http.put(ruta, json={"text": text})
        except httpx.HTTPError as exc:
            raise WahaError("editMessage", kind=type(exc).__name__) from None
        if response.status_code not in (200, 201):
            raise WahaError("editMessage", status=response.status_code) from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        return answer if isinstance(answer, dict) else {}
