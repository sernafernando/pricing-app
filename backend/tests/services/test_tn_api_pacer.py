"""tn-ventas-directo PR 1 (verification 4): every TN read of the worker process goes through one per-process pacer that keeps
the shared store token under TN's ~2 requests/second leak rate (bucket of 40), and backs off further when TN's
`x-rate-limit-remaining` runs low, before any 429."""

from __future__ import annotations

import httpx

from app.services import tienda_nube_catalogo, tn_api_pacer, tn_orders_api


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(round(seconds, 3))
        self.now += seconds


def _pacer(clock: FakeClock) -> tn_api_pacer.TnPacer:
    return tn_api_pacer.TnPacer(clock=clock, sleep=clock.sleep)


def _response(remaining: str | None = None, reset_ms: str | None = None) -> httpx.Response:
    headers = {}
    if remaining is not None:
        headers["x-rate-limit-remaining"] = remaining
    if reset_ms is not None:
        headers["x-rate-limit-reset"] = reset_ms
    return httpx.Response(200, headers=headers)


def test_back_to_back_requests_are_spaced_at_two_per_second() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)

    for _ in range(3):
        pacer.wait()

    assert clock.slept == [0.5, 0.5]


def test_a_request_after_a_pause_does_not_wait() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    pacer.wait()
    clock.now += 2

    pacer.wait()

    assert clock.slept == []


def test_a_low_remaining_bucket_waits_for_tn_reset_capped() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    pacer.wait()

    pacer.observe(_response(remaining="2", reset_ms="3000"))
    pacer.wait()
    pacer.observe(_response(remaining="1", reset_ms="600000"))
    pacer.wait()

    assert clock.slept == [3.0, tn_api_pacer.MAX_RESET_WAIT_SECONDS]


def test_a_healthy_or_missing_bucket_header_changes_nothing() -> None:
    clock = FakeClock()
    pacer = _pacer(clock)
    pacer.wait()

    pacer.observe(_response(remaining="39", reset_ms="25"))
    pacer.observe(_response())
    pacer.observe(_response(remaining="x"))
    pacer.wait()

    assert clock.slept == [0.5]


def test_orders_and_catalog_reads_share_the_one_process_pacer() -> None:
    assert tn_orders_api.tn_api_pacer is tn_api_pacer
    assert tienda_nube_catalogo.tn_api_pacer is tn_api_pacer
    assert isinstance(tn_api_pacer.pacer, tn_api_pacer.TnPacer)
