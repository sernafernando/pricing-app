"""ML attachment proxies of Seriales (`/api/seriales/ml-attachment`, `/api/seriales/ml-claim-attachment`).

They answer an <img> tag, which sends no login: the URL itself is the credential. The messages endpoints (logged in)
hand out signed, short-lived URLs; the proxies refuse a missing, tampered or expired signature, and every key that
goes into the ML resource path is strictly validated (no '/', '?', '&', '..') and URL-encoded.
"""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

import app.routers.seriales_messages as seriales_messages
from app.services import adjuntos_firmados
from app.services.adjuntos_firmados import url_adjunto_mensaje, url_adjunto_reclamo


class _FakeClient:
    """httpx.Client stand-in: records the ML resource asked for and answers with an image."""

    pedidos: list[str] = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, params=None):
        _FakeClient.pedidos.append(params["resource"])
        return SimpleNamespace(status_code=200, headers={"content-type": "image/jpeg"}, content=b"\xff" * 2048)


@pytest.fixture(autouse=True)
def ml(monkeypatch):
    _FakeClient.pedidos = []
    monkeypatch.setattr(seriales_messages.httpx, "Client", _FakeClient)
    return _FakeClient.pedidos


def _path_y_query(url: str) -> tuple[str, dict]:
    parsed = urlparse(url)
    return parsed.path, {k: v[0] for k, v in parse_qs(parsed.query).items()}


class TestMessageAttachment:
    def test_signed_url_serves_the_file(self, client, ml):
        path, params = _path_y_query(url_adjunto_mensaje("123456_abc-DEF.jpg"))
        r = client.get(path, params=params)
        assert r.status_code == 200
        assert r.content == b"\xff" * 2048
        assert ml == ["/messages/attachments/123456_abc-DEF.jpg?tag=post_sale&site_id=MLA"]
        assert r.headers["cache-control"].startswith("private")

    def test_unsigned_is_401_and_never_reaches_ml(self, client, ml):
        r = client.get("/api/seriales/ml-attachment", params={"id": "123456_abc.jpg"})
        assert r.status_code == 401
        assert ml == []

    def test_tampered_id_is_401(self, client, ml):
        path, params = _path_y_query(url_adjunto_mensaje("123456_abc.jpg"))
        r = client.get(path, params={**params, "id": "999999_abc.jpg"})
        assert r.status_code == 401
        assert ml == []

    def test_expired_is_401(self, client, ml, monkeypatch):
        path, params = _path_y_query(url_adjunto_mensaje("123456_abc.jpg"))
        monkeypatch.setattr(adjuntos_firmados.time, "time", lambda: int(params["exp"]) + 1)
        assert client.get(path, params=params).status_code == 401
        assert ml == []

    @pytest.mark.parametrize("bad", ["a/b.jpg", "../x.jpg", "a?tag=x", "a&site_id=MLB", "..", "a..b", "", "a b.jpg"])
    def test_unsafe_id_is_400_even_when_signed(self, client, ml, bad, monkeypatch):
        exp, sig = adjuntos_firmados.firmar("ml-attachment", (bad,))
        r = client.get("/api/seriales/ml-attachment", params={"id": bad, "exp": exp, "sig": sig})
        assert r.status_code == 400
        assert ml == []

    @pytest.mark.parametrize("bad", ["a/b.jpg", "../x", "a?x", "a&b", "a..b"])
    def test_no_url_is_signed_for_an_unsafe_id(self, bad):
        assert url_adjunto_mensaje(bad) is None


class TestClaimAttachment:
    def test_signed_url_serves_the_file(self, client, ml):
        path, params = _path_y_query(url_adjunto_reclamo(5123456789, "foto_1.jpeg"))
        r = client.get(path, params=params)
        assert r.status_code == 200
        assert ml == ["/post-purchase/v1/claims/5123456789/attachments/foto_1.jpeg/download"]
        assert r.headers["content-disposition"] == 'inline; filename="foto_1.jpeg"'

    def test_unsigned_is_401(self, client, ml):
        r = client.get("/api/seriales/ml-claim-attachment", params={"claim_id": "5123456789", "filename": "a.jpg"})
        assert r.status_code == 401
        assert ml == []

    def test_signature_binds_the_claim(self, client, ml):
        path, params = _path_y_query(url_adjunto_reclamo(5123456789, "a.jpg"))
        r = client.get(path, params={**params, "claim_id": "5000000000"})
        assert r.status_code == 401
        assert ml == []

    @pytest.mark.parametrize(
        "claim_id,filename",
        [
            ("5123/../1", "a.jpg"),
            ("abc", "a.jpg"),
            ("5123456789", "../../orders/1"),
            ("5123456789", "a.jpg?x=1"),
            ("5123456789", "a&b.jpg"),
            ("5123456789", "a/b.jpg"),
        ],
    )
    def test_unsafe_keys_are_400_even_when_signed(self, client, ml, claim_id, filename):
        exp, sig = adjuntos_firmados.firmar("ml-claim-attachment", (claim_id, filename))
        r = client.get(
            "/api/seriales/ml-claim-attachment",
            params={"claim_id": claim_id, "filename": filename, "exp": exp, "sig": sig},
        )
        assert r.status_code == 400
        assert ml == []


class TestSignedUrlsInMessages:
    def test_claim_messages_carry_a_signed_url_per_attachment(self):
        from app.routers.seriales_claims import ClaimMessageResponse

        msg = ClaimMessageResponse(
            id=1,
            claim_id=5123456789,
            attachments=[
                {"filename": "foto_1.jpeg", "original_filename": "Foto.jpeg"},
                {"filename": "../x"},
                {"original_filename": "solo_original.png"},
            ],
        )
        urls = msg.attachment_urls
        assert set(urls) == {"foto_1.jpeg", "solo_original.png"}
        path, params = _path_y_query(urls["foto_1.jpeg"])
        assert path == "/api/seriales/ml-claim-attachment"
        assert params["claim_id"] == "5123456789"

    def test_order_messages_carry_a_signed_url_per_attachment(self):
        from app.routers.seriales_messages import OrderMessageResponse

        msg = OrderMessageResponse(attachments=["123_a.jpg", {"id": "456_b.pdf"}, {"filename": "a/b"}])
        assert set(msg.attachment_urls) == {"123_a.jpg", "456_b.pdf"}
        assert urlparse(msg.attachment_urls["456_b.pdf"]).path == "/api/seriales/ml-attachment"
