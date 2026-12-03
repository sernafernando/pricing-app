"""Anura recordings (anura stage 2, S7, S9): the short-lived URL of a call's recording, and its audio streamed through
Pricing. GET only; nothing is stored. The URL (and its signature) never reaches a log line or an error, the
recording's own host included, since it is a secret while it lives."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from urllib.parse import parse_qs

import httpx
import pytest

from app.services.anura.client import AnuraClient, AnuraError, AnuraTokens, Grabacion, abrir_audio

AUDIO_URL = "https://rec.anura.test/media/call-777.mp3?X-Amz-Signature=sig-secret-123&X-Amz-Expires=60"
SECRETOS = ("sig-secret-123", "rec.anura.test", "call-777")


class FakeTokens:
    def __init__(self) -> None:
        self.dropped = 0

    def access_token(self) -> str:
        return "access-x"

    def invalidate(self) -> None:
        self.dropped += 1


def _api(requests: list[httpx.Request], response: httpx.Response) -> AnuraClient:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    return AnuraClient("https://api.test/GCAPI/rest", FakeTokens(), transport=httpx.MockTransport(handler))


def test_the_recording_url_is_one_get_by_the_call_id() -> None:
    requests: list[httpx.Request] = []
    client = _api(requests, httpx.Response(200, json=[{"url": AUDIO_URL, "mimeType": "audio/mpeg"}]))

    got = client.grabacion(777)

    assert got == Grabacion(url=AUDIO_URL, mime="audio/mpeg")
    (request,) = requests
    assert request.method == "GET"
    assert request.url.path == "/GCAPI/rest/tenants/recording/777/url"
    assert request.headers["authorization"] == "Bearer access-x"


def test_a_call_without_recording_is_none() -> None:
    assert _api([], httpx.Response(404)).grabacion(777) is None
    assert _api([], httpx.Response(200, json=[])).grabacion(777) is None


def test_only_an_https_audio_url_is_taken_and_an_unknown_type_is_mpeg() -> None:
    body = [
        {"url": "http://rec.anura.test/x.mp3", "mimeType": "audio/mpeg"},
        {"url": AUDIO_URL, "mimeType": "text/html"},
    ]
    assert _api([], httpx.Response(200, json=body)).grabacion(777) == Grabacion(url=AUDIO_URL, mime="audio/mpeg")
    only_http = [{"url": "http://rec.anura.test/x.mp3"}]
    assert _api([], httpx.Response(200, json=only_http)).grabacion(777) is None


def test_a_failed_recording_lookup_reports_the_status_only(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(AnuraError) as raised:
        _api([], httpx.Response(500, json={"url": AUDIO_URL})).grabacion(777)
    assert str(raised.value) == "Anura recording: HTTP 500"
    with pytest.raises(AnuraError) as raised:
        _api([], httpx.Response(200, json={"url": AUDIO_URL})).grabacion(777)
    assert str(raised.value) == "Anura recording: InvalidJSON"
    assert not any(secret in caplog.text for secret in SECRETOS)


def _audio(requests: list[httpx.Request], response: httpx.Response) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    return httpx.MockTransport(handler)


def test_the_audio_is_streamed_and_its_url_never_logged(caplog) -> None:
    caplog.set_level(logging.DEBUG)  # httpx logs every request URL at INFO: this one must not appear
    requests: list[httpx.Request] = []
    audio = abrir_audio(
        Grabacion(url=AUDIO_URL, mime="audio/mpeg"),
        transport=_audio(requests, httpx.Response(200, content=b"ID3-audio-bytes")),
    )

    assert b"".join(audio.chunks()) == b"ID3-audio-bytes"
    assert audio.mime == "audio/mpeg"
    (request,) = requests
    assert request.method == "GET" and "authorization" not in request.headers  # the URL is signed: no Anura token
    assert not any(secret in caplog.text for secret in SECRETOS)


def test_a_failed_audio_fetch_reports_the_status_only(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(AnuraError) as raised:
        abrir_audio(Grabacion(url=AUDIO_URL, mime="audio/mpeg"), transport=_audio([], httpx.Response(403)))
    assert str(raised.value) == "Anura audio: HTTP 403"

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    with pytest.raises(AnuraError) as raised:
        abrir_audio(Grabacion(url=AUDIO_URL, mime="audio/mpeg"), transport=httpx.MockTransport(boom))
    assert str(raised.value) == "Anura audio: ConnectError"
    assert raised.value.__cause__ is None and raised.value.__context__ is None
    assert not any(secret in caplog.text for secret in SECRETOS)


def test_a_malformed_url_is_an_anura_error_without_the_url() -> None:
    # httpx.InvalidURL is not an httpx.HTTPError: uncaught it would be a 500 whose traceback holds the signed URL.
    with pytest.raises(AnuraError) as raised:
        abrir_audio(Grabacion(url="https://[::1/call-777.mp3?X-Amz-Signature=sig-secret-123", mime="audio/mpeg"))
    assert str(raised.value) == "Anura audio: InvalidURL"
    assert raised.value.__cause__ is None and raised.value.__context__ is None


def test_a_redirect_is_never_followed() -> None:
    # Only the https URL Anura gave is fetched: a redirect (to http or anywhere else) is an error, not followed.
    requests: list[httpx.Request] = []
    redirect = httpx.Response(302, headers={"location": "http://rec.anura.test/plain.mp3"})
    with pytest.raises(AnuraError) as raised:
        abrir_audio(Grabacion(url=AUDIO_URL, mime="audio/mpeg"), transport=_audio(requests, redirect))
    assert str(raised.value) == "Anura audio: HTTP 302"
    assert len(requests) == 1


def test_every_refresh_starts_from_the_current_stored_refresh_token() -> None:
    # The worker and the web process share the refresh token: when one rotates it, the other's next refresh must
    # send the new one, not the one it held in memory.
    sent: list[str] = []
    vigente = ["stored-1"]

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(parse_qs(request.content.decode())["refresh_token"][0])
        return httpx.Response(200, json={"access_token": "a", "expires_in": 1})

    tokens = AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password="client-password-secret",
        refresh_token="from-env",
        transport=httpx.MockTransport(handler),
        now=lambda: datetime(2026, 12, 3, tzinfo=UTC),
        refresh_vigente=lambda: vigente[0],
    )

    tokens.access_token()
    vigente[0] = "stored-2"  # the other process rotated it
    tokens.access_token()

    assert sent == ["stored-1", "stored-2"]


def test_a_rotation_whose_write_failed_is_not_undone_by_the_stale_stored_token() -> None:
    # gbs/GGA on stage 2: Keycloak rotates to R2 but storing it fails, so the store still holds R1. The next refresh
    # must send R2 (in memory), not go back to the stale R1 that Keycloak no longer accepts.
    sent: list[str] = []
    stored = ["R1"]
    answers = ["R2", "R2"]

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(parse_qs(request.content.decode())["refresh_token"][0])
        return httpx.Response(200, json={"access_token": "a", "expires_in": 1, "refresh_token": answers.pop(0)})

    def guardar_falla(nuevo: str) -> None:
        return None  # the write failed: the store keeps R1

    tokens = AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password="client-password-secret",
        refresh_token="R1",
        transport=httpx.MockTransport(handler),
        now=lambda: datetime(2026, 12, 3, tzinfo=UTC),
        on_rotate=guardar_falla,
        refresh_vigente=lambda: stored[0],
    )

    tokens.access_token()
    tokens.access_token()

    assert sent == ["R1", "R2"]


def test_after_a_stored_rotation_a_later_failed_write_still_keeps_the_newest_token() -> None:
    # GGA on #2462: R1 -> R2 stored fine; the next read of the store fails, and R2 -> R3 is not stored (the store
    # holds R2). The refresh after that must send R3, not adopt the stored R2 as if another process had rotated it.
    sent: list[str] = []
    stored = ["R1"]
    answers = ["R2", "R3", "R3"]
    lecturas = iter(["R1", None, "R2"])  # None: that read fails

    def vigente() -> str:
        valor = next(lecturas)
        if valor is None:
            raise RuntimeError("db down")
        return valor

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(parse_qs(request.content.decode())["refresh_token"][0])
        return httpx.Response(200, json={"access_token": "a", "expires_in": 1, "refresh_token": answers.pop(0)})

    def guardar(nuevo: str) -> bool:
        if nuevo == "R3":
            return False  # this write failed
        stored[0] = nuevo
        return True

    tokens = AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password="client-password-secret",
        refresh_token="R1",
        transport=httpx.MockTransport(handler),
        now=lambda: datetime(2026, 12, 3, tzinfo=UTC),
        on_rotate=guardar,
        refresh_vigente=vigente,
    )

    for _ in range(3):
        tokens.access_token()

    assert sent == ["R1", "R2", "R3"]


def test_a_failed_read_of_the_stored_token_keeps_the_one_in_memory() -> None:
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(parse_qs(request.content.decode())["refresh_token"][0])
        return httpx.Response(200, json={"access_token": "a", "expires_in": 300})

    def caida() -> str:
        raise RuntimeError("db down")

    tokens = AnuraTokens(
        "https://sso.test/token",
        client_id="pricing",
        client_password="client-password-secret",
        refresh_token="from-env",
        transport=httpx.MockTransport(handler),
        refresh_vigente=caida,
    )

    tokens.access_token()

    assert sent == ["from-env"]
