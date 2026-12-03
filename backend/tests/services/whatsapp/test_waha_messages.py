"""Mapping a WAHA message to the row we store, and the read-only WAHA client."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from app.services.whatsapp.messages import map_message, unresolved_lids
from app.services.whatsapp.waha_client import MAX_PAGES, WahaClient, WahaError
from tests.services.whatsapp import waha_payloads as p

LID_TO_PHONE = {p.CUSTOMER_LID: p.CUSTOMER_PHONE}


class TestMapMessage:
    def test_inbound_text_on_a_lid_chat_is_keyed_by_the_customer_phone(self) -> None:
        m = map_message(p.message("3EB0A1", ts=1796200000, text_len=12), LID_TO_PHONE)
        assert m.waha_id == f"false_{p.CUSTOMER_LID}_3EB0A1"
        assert (m.chat_key, m.peer_phone, m.chat_jid, m.is_group) == (
            p.CUSTOMER_PHONE,
            p.CUSTOMER_PHONE,
            p.CUSTOMER_LID,
            False,
        )
        assert (m.from_me, m.kind, m.body, m.ack, m.sender_jid) == (False, "conversation", "x" * 12, None, None)
        assert m.ts == datetime.fromtimestamp(1796200000, UTC)
        assert (m.has_media, m.media_mimetype, m.media_size, m.reply_to_waha_id) == (False, None, None, None)

    def test_outbound_keeps_its_ack(self) -> None:
        m = map_message(p.message("3EB0A2", from_me=True, ack=3), LID_TO_PHONE)
        assert (m.from_me, m.ack) == (True, 3)

    def test_media_keeps_metadata_only(self) -> None:
        raw = p.message("3EB0A3", kind="imageMessage", mimetype="image/jpeg", file_length=129050, text_len=0)
        m = map_message(raw, LID_TO_PHONE)
        assert (m.kind, m.has_media, m.media_mimetype, m.media_size, m.body) == (
            "imageMessage",
            True,
            "image/jpeg",
            129050,
            None,
        )

    def test_reply_points_to_the_quoted_message(self) -> None:
        m = map_message(p.message("3EB0A4", kind="extendedTextMessage", reply_to="3EB0A1"), LID_TO_PHONE)
        assert m.reply_to_waha_id == "3EB0A1"

    def test_group_message_is_keyed_by_the_group_with_its_sender(self) -> None:
        m = map_message(p.message("3EB0A5", chat=p.GROUP, participant=p.GROUP_MEMBER_LID), LID_TO_PHONE)
        assert (m.chat_key, m.peer_phone, m.is_group, m.sender_jid) == (p.GROUP, None, True, p.GROUP_MEMBER_LID)

    def test_a_lid_without_mapping_keeps_the_lid_as_key(self) -> None:
        m = map_message(p.message("3EB0A6", chat=p.UNMAPPED_LID), LID_TO_PHONE)
        assert (m.chat_key, m.peer_phone) == (p.UNMAPPED_LID, None)

    def test_a_phone_jid_chat_needs_no_mapping(self) -> None:
        m = map_message(p.message("3EB0A7", chat=f"{p.CUSTOMER_PHONE}@s.whatsapp.net"), {})
        assert (m.chat_key, m.peer_phone) == (p.CUSTOMER_PHONE, p.CUSTOMER_PHONE)

    @pytest.mark.parametrize("jid", ["120363000000000555@newsletter", "status@broadcast", "1234567890@broadcast"])
    def test_a_channel_or_broadcast_chat_is_never_taken_as_a_phone(self, jid: str) -> None:
        m = map_message(p.message("3EB0A9", chat=jid), {})
        assert (m.chat_key, m.peer_phone, m.is_group) == (jid, None, False)

    def test_without_id_timestamp_or_chat_it_is_skipped(self) -> None:
        for broken in ({**p.message("A"), "id": None}, {**p.message("B"), "timestamp": None}, {"id": "x"}):
            assert map_message(broken, LID_TO_PHONE) is None

    def test_unresolved_lids_lists_only_unknown_lid_chats(self) -> None:
        page = [p.message("1"), p.message("2", chat=p.UNMAPPED_LID), p.message("3", chat=p.GROUP)]
        assert unresolved_lids(page, LID_TO_PHONE) == {p.UNMAPPED_LID}


def _client(handler) -> WahaClient:
    return WahaClient("https://waha.test", "secret-key-123", transport=httpx.MockTransport(handler))


class TestWahaClient:
    def test_messages_page_is_a_get_with_the_key_in_the_header_only(self) -> None:
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=[p.message("1")])

        page = _client(handler).messages_page("Ventas_General", since=1796000000, limit=1000, offset=2000)
        assert len(page) == 1
        req = seen[0]
        assert req.method == "GET"
        assert req.url.path == "/api/Ventas_General/chats/all/messages"
        assert dict(req.url.params) == {
            "limit": "1000",
            "offset": "2000",
            "downloadMedia": "false",
            "sortBy": "timestamp",
            "sortOrder": "asc",
            "filter.timestamp.gte": "1796000000",
        }
        assert req.headers["X-Api-Key"] == "secret-key-123"
        assert "secret-key-123" not in str(req.url)

    def test_first_page_without_since_has_no_timestamp_filter(self) -> None:
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=[])

        _client(handler).messages_page("Ventas_General", since=None, limit=1000, offset=0)
        assert "filter.timestamp.gte" not in dict(seen[0].url.params)

    def test_lids_pages_until_a_short_page(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            offset = int(request.url.params["offset"])
            full = [{"lid": f"{i}@lid", "pn": f"54911{i:08d}@c.us"} for i in range(offset, offset + 500)]
            return httpx.Response(200, json=full if offset == 0 else p.LIDS)

        lids = _client(handler).lids("Ventas_General")
        assert len(lids) == 501
        assert lids[p.CUSTOMER_LID] == p.CUSTOMER_PHONE

    def test_contacts_is_a_get_paged_until_a_short_page_preferring_the_saved_name(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            offset = int(request.url.params["offset"])
            full = [{"id": f"54922{i:08d}@c.us", "name": "", "pushname": f"P{i}"} for i in range(offset, offset + 500)]
            return httpx.Response(200, json=full if offset == 0 else p.CONTACTS)

        contacts = _client(handler).contacts("Ventas_General")

        assert [r.method for r in seen] == ["GET", "GET"]
        assert [r.url.path for r in seen] == ["/api/contacts/all", "/api/contacts/all"]
        assert dict(seen[1].url.params) == {"session": "Ventas_General", "limit": "500", "offset": "500"}
        assert len(contacts) == 502  # 500 + the two named ones; the nameless contact is left out
        assert contacts[p.CUSTOMER_LID] == p.CUSTOMER_PUSHNAME
        assert contacts[f"{p.OTHER_PHONE}@c.us"] == p.SAVED_NAME
        assert p.UNMAPPED_LID not in contacts

    @pytest.mark.parametrize("call", ["lids", "contacts"])
    def test_a_listing_that_never_ends_stops_at_the_page_cap(self, call: str) -> None:
        """A server that ignores `offset` (always a full page) must not loop forever."""
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            row = {"lid": "1@lid", "pn": "5491100000001@c.us"} if call == "lids" else {"id": "1@lid", "name": "x"}
            return httpx.Response(200, json=[row] * 500)

        with pytest.raises(WahaError) as err:
            getattr(_client(handler), call)("Ventas_General")
        assert str(err.value) == f"WAHA {call}: TooManyPages"
        assert len(calls) == MAX_PAGES

    def test_close_releases_the_connection_pool(self) -> None:
        client = _client(lambda r: httpx.Response(200, json=[]))
        client.close()
        assert client._http.is_closed

    def test_a_200_that_is_not_json_is_a_waha_error_without_the_body(self) -> None:
        with pytest.raises(WahaError) as err:
            _client(lambda r: httpx.Response(200, text="<html>Cliente Uno 5491100000123</html>")).lids("Ventas_General")
        assert str(err.value) == "WAHA lids: InvalidJSON"
        assert err.value.__cause__ is None and err.value.__context__ is None

    @pytest.mark.parametrize("status", [401, 500])
    def test_an_http_error_says_only_the_status(self, status: int) -> None:
        with pytest.raises(WahaError) as err:
            _client(lambda r: httpx.Response(status, text="secret-key-123 echoed")).lids("Ventas_General")
        assert str(err.value) == f"WAHA lids: HTTP {status}"
        assert err.value.__cause__ is None

    def test_a_network_error_says_only_its_type(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"cannot reach {request.url} with secret-key-123")

        with pytest.raises(WahaError) as err:
            _client(handler).messages_page("Ventas_General", since=None, limit=10, offset=0)
        assert str(err.value) == "WAHA messages: ConnectError"
        assert err.value.__cause__ is None
