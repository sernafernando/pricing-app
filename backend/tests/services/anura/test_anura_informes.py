"""Anura's daily report (`informes.total_llamadas`), read through the real client over a fake transport."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from app.services.anura.client import AnuraClient, AnuraError
from app.services.anura.informes import total_llamadas


class _Tokens:
    def access_token(self) -> str:
        return "access-1"

    def invalidate(self) -> None: ...


def _client(pedidas: list[httpx.Request], respuesta: httpx.Response) -> AnuraClient:
    def handler(request: httpx.Request) -> httpx.Response:
        pedidas.append(request)
        return respuesta

    return AnuraClient("https://api.test/GCAPI/rest", _Tokens(), transport=httpx.MockTransport(handler))


def test_the_day_s_total_adds_up_every_status_of_anura_s_report() -> None:
    pedidas: list[httpx.Request] = []
    informe = httpx.Response(200, json=[{"name": "ANSWER", "value": 30.0}, {"name": "CANCEL", "value": 4.0}])

    assert total_llamadas(_client(pedidas, informe), date(2026, 12, 31), "all") == 34

    [pedida] = pedidas
    assert pedida.method == "GET" and pedida.url.path.endswith("/tenants/stats/calls/status")
    assert dict(pedida.url.params) == {
        "startDate": "2026-12-31 00:00",
        "endDate": "2027-01-01 00:00",
        "direction": "all",
    }


def test_a_day_without_calls_is_zero() -> None:
    assert total_llamadas(_client([], httpx.Response(204)), date(2026, 12, 2), "all") == 0


@pytest.mark.parametrize("body", [{"total": 3}, [{"name": "ANSWER"}], ["x"], [{"value": True}]])
def test_a_report_in_another_shape_is_an_error_not_a_wrong_total(body: object) -> None:
    with pytest.raises(AnuraError):
        total_llamadas(_client([], httpx.Response(200, json=body)), date(2026, 12, 2), "all")
