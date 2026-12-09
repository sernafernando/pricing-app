"""The only WAHA client that sends (W1): one text to one chat, `POST /api/sendText`. Kept apart from the read-only
`WahaClient`, so the read path (reconcile, media) can never send. Same allowlist and error hygiene: errors carry the
status code or the exception type, never the URL, the body or the key."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from app.services.whatsapp.waha_client import WahaError, http_waha


class WahaSender:
    def __init__(
        self, base_url: str, api_key: str, *, transport: Optional[httpx.BaseTransport] = None, timeout: float = 30.0
    ) -> None:
        self._http = http_waha(base_url, api_key, transport, timeout)

    def close(self) -> None:
        self._http.close()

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
