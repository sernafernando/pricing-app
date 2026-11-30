"""tn-ventas-directo PR 1: the paged read of TN's `GET /v1/{store}/orders`. The poll filters by `updated_at_min`, the
backfill does not; TN's 404 "Last page is N" ends the list; a 429 is waited out (Retry-After or 1/2/4/8 s); any other
failure or the deadline makes the fetch partial."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.services import tn_api_pacer, tn_orders_api


def _deadline() -> datetime:
    return datetime.now(UTC) + timedelta(seconds=120)


def _orders(n: int, start: int = 0) -> list[dict]:
    return [{"id": start + i} for i in range(n)]


class RecordingPacer:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def wait(self) -> None:
        self.calls.append("wait")

    def observe(self, response: httpx.Response) -> None:
        self.calls.append(f"observe {response.status_code}")


@pytest.fixture()
def pacer(monkeypatch: pytest.MonkeyPatch) -> RecordingPacer:
    recording = RecordingPacer()
    monkeypatch.setattr(tn_api_pacer, "pacer", recording)
    return recording


@pytest.fixture()
def tn(monkeypatch: pytest.MonkeyPatch, pacer: RecordingPacer) -> list[tuple[str, dict]]:
    monkeypatch.setattr(tn_orders_api.settings, "TN_STORE_ID", "1")
    monkeypatch.setattr(tn_orders_api.settings, "TN_ACCESS_TOKEN", "t")
    return []


def _serve(monkeypatch: pytest.MonkeyPatch, calls: list, responses: list[httpx.Response]) -> None:
    queue = iter(responses)

    def get(self, url, *, params, **_):
        calls.append((url, dict(params)))
        response = next(queue)
        response.request = httpx.Request("GET", url)
        return response

    monkeypatch.setattr(httpx.Client, "get", get)


LAST_PAGE = httpx.Response(404, json={"code": 404, "message": "Not Found", "description": "Last page is 1"})


def test_the_backfill_pages_through_everything_until_a_short_page(tn, monkeypatch: pytest.MonkeyPatch) -> None:
    full = tn_orders_api.PER_PAGE
    _serve(monkeypatch, tn, [httpx.Response(200, json=_orders(full)), httpx.Response(200, json=_orders(3, full))])

    orders, completo = tn_orders_api.fetch_orders(updated_at_min=None, deadline=_deadline())

    assert completo is True and len(orders) == full + 3
    assert [p["page"] for _, p in tn] == [1, 2]
    assert all("updated_at_min" not in p for _, p in tn)
    assert tn[0][0] == "https://api.tiendanube.com/v1/1/orders"


def test_the_poll_sends_updated_at_min_in_utc(tn, monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, tn, [httpx.Response(200, json=_orders(1))])
    desde = datetime(2026, 11, 30, 6, 45, tzinfo=UTC)

    tn_orders_api.fetch_orders(updated_at_min=desde, deadline=_deadline())

    assert tn[0][1]["updated_at_min"] == "2026-11-30T06:45:00+00:00"


def test_tn_last_page_404_ends_the_list_complete_even_when_nothing_matched(tn, monkeypatch: pytest.MonkeyPatch) -> None:
    full = tn_orders_api.PER_PAGE
    _serve(monkeypatch, tn, [LAST_PAGE])
    assert tn_orders_api.fetch_orders(updated_at_min=datetime.now(UTC), deadline=_deadline()) == ([], True)

    tn.clear()
    _serve(monkeypatch, tn, [httpx.Response(200, json=_orders(full)), LAST_PAGE])
    orders, completo = tn_orders_api.fetch_orders(updated_at_min=None, deadline=_deadline())
    assert completo is True and len(orders) == full


def test_a_plain_404_is_a_failure_not_the_end(tn, monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, tn, [httpx.Response(404, json={"code": 404, "message": "Not Found"})])

    assert tn_orders_api.fetch_orders(updated_at_min=None, deadline=_deadline()) == ([], False)


def test_a_429_is_waited_out_honouring_retry_after_then_the_same_page_is_asked_again(
    tn, monkeypatch: pytest.MonkeyPatch
) -> None:
    _serve(
        monkeypatch,
        tn,
        [
            httpx.Response(429, headers={"retry-after": "2"}),
            httpx.Response(429),
            httpx.Response(200, json=_orders(1)),
        ],
    )
    waits: list[float] = []

    orders, completo = tn_orders_api.fetch_orders(updated_at_min=None, deadline=_deadline(), sleep_fn=waits.append)

    assert completo is True and len(orders) == 1
    assert waits == [2.0, 2.0]
    assert [p["page"] for _, p in tn] == [1, 1, 1]


def test_a_429_that_never_ends_makes_the_fetch_partial(tn, monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, tn, [httpx.Response(429)] * (tn_orders_api.MAX_RATE_LIMIT_ATTEMPTS + 1))
    waits: list[float] = []

    assert tn_orders_api.fetch_orders(updated_at_min=None, deadline=_deadline(), sleep_fn=waits.append) == ([], False)
    assert waits == [1.0, 2.0, 4.0, 8.0]


def test_a_server_error_after_some_pages_is_partial(tn, monkeypatch: pytest.MonkeyPatch) -> None:
    full = tn_orders_api.PER_PAGE
    _serve(monkeypatch, tn, [httpx.Response(200, json=_orders(full)), httpx.Response(503)])

    orders, completo = tn_orders_api.fetch_orders(updated_at_min=None, deadline=_deadline())

    assert completo is False and len(orders) == full


def test_running_out_of_time_is_partial(tn, monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, tn, [])

    assert tn_orders_api.fetch_orders(updated_at_min=None, deadline=datetime.now(UTC)) == ([], False)
    assert tn == []


def test_without_credentials_it_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tn_orders_api.settings, "TN_STORE_ID", None)

    with pytest.raises(RuntimeError, match="no configurados"):
        tn_orders_api.fetch_orders(updated_at_min=None, deadline=_deadline())


def test_every_request_waits_for_the_shared_pacer_and_reports_tn_bucket_to_it(
    tn, pacer: RecordingPacer, monkeypatch: pytest.MonkeyPatch
) -> None:
    _serve(monkeypatch, tn, [httpx.Response(429), httpx.Response(200, json=_orders(1))])

    tn_orders_api.fetch_orders(updated_at_min=None, deadline=_deadline(), sleep_fn=lambda _s: None)

    assert pacer.calls == ["wait", "observe 429", "wait", "observe 200"]
