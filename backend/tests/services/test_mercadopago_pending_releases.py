"""What Mercado Pago still has to release: the copy the worker keeps and the answer, against a stand-in of Mercado
Pago's search. Every id and amount is invented."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from app.core.config import settings
from app.main import app
from app.mcp import tools
from app.models.mercadopago_releases import MpReleaseDay, MpReleasePayment
from app.services.mercadopago import cliente, informes, pending_releases

URL = "/api/mercadopago/pendientes"
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=informes.AR)
TODAY, TOMORROW, LAST = "2026-12-28", "2026-12-29", "2026-12-31"


def _payment(payment_id: int, day: str, net: float | None = 100.10, **changes) -> dict:
    return {
        "id": payment_id,
        "status": "approved",
        "money_release_status": "pending",
        "money_release_date": f"{day}T10:00:00.000-04:00",
        "date_created": f"2026-12-01T00:00:00.{payment_id % 1000:03d}-04:00",
        "operation_type": "regular_payment",
        "currency_id": "ARS",
        "collector_id": 123,
        "transaction_amount_refunded": 0,
        "transaction_details": {"net_received_amount": net},
        "payer": {"email": "comprador@example.com"},
        **changes,
    }


class Search:
    """Mercado Pago's search by release date."""

    def __init__(self) -> None:
        self.payments = [_payment(1, TODAY), _payment(2, TOMORROW), _payment(3, LAST)]
        self.calls: list[dict] = []
        self.fail: dict[str, int] = {}  # day -> HTTP code
        self.on_page = lambda params, rows: rows
        self.fail_furthest = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.path) == ("GET", "/v1/payments/search")
        p = dict(request.url.params)
        self.calls.append(p)
        assert p["range"] == "money_release_date" and p["collector.id"] == "123"
        if p["begin_date"][:10] in self.fail and p["limit"] != "1":
            return httpx.Response(self.fail[p["begin_date"][:10]], text="texto interno")
        if self.fail_furthest and p["limit"] == "1":
            return httpx.Response(400, text="texto interno")
        first, last = (datetime.fromisoformat(p[k]) for k in ("begin_date", "end_date"))
        rows = [r for r in self.payments if first <= datetime.fromisoformat(r["money_release_date"]) <= last]
        rows.sort(key=lambda r: r[p["sort"]], reverse=p["criteria"] == "desc")
        page = rows[int(p["offset"]) : int(p["offset"]) + int(p["limit"])]
        if p["limit"] != "1":
            page = self.on_page(p, page)
        return httpx.Response(200, json={"results": page, "paging": {"total": len(rows)}})

    @property
    def days_read(self) -> list[str]:
        return [c["begin_date"][:10] for c in self.calls if c["limit"] != "1"]


@pytest.fixture(autouse=True)
def mp(monkeypatch) -> Search:
    server = Search()
    monkeypatch.setattr(cliente, "TRANSPORTE", httpx.MockTransport(server))
    monkeypatch.setattr(cliente, "_load_token_from_mlwebhook", lambda: {"access_token": "SECRETO"})
    monkeypatch.setattr(settings, "ML_USER_ID", "123")
    monkeypatch.setattr(informes, "ahora", lambda: NOW)
    return server


@pytest.fixture()
def run(db):
    @contextmanager
    def session():
        yield db
        db.commit()

    return lambda **kwargs: pending_releases.refresh(session, **kwargs)


@pytest.fixture()
def see(client, auth_headers, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "mercadopago.ver_transferencias")

    def get() -> dict:
        answer = client.get(URL, headers=auth_headers)
        assert answer.status_code == 200, answer.text
        return answer.json()

    return get


def _later(monkeypatch, **delta) -> None:
    monkeypatch.setattr(informes, "ahora", lambda: NOW + timedelta(**delta))


def _amount(part: dict) -> tuple[int, Decimal]:
    return part["cantidad"], Decimal(part["importe"])


def test_without_the_permission_it_is_denied(client, auth_headers):
    assert client.get(URL, headers=auth_headers).status_code == 403


def test_nothing_read_yet_is_never_zero(see):
    answer = see()
    assert answer["total_pendiente"] is None and answer["hoy"]["pendiente"] is None
    assert answer["hoy"]["estado"] == "incompleto" and answer["hoy"]["motivo"] == "Todavía no se leyó"
    assert answer["saldo_disponible"]["importe"] is None and "sitio web" in answer["saldo_disponible"]["motivo"]


def test_each_day_with_its_sales_and_bonuses_and_the_total(see, run, mp):
    mp.payments += [
        _payment(4, TOMORROW, 50, operation_type="money_transfer"),
        _payment(5, TOMORROW, 7, operation_type="pos_payment"),
    ]
    assert run() == {"read": 4, "failed": 0}
    answer = see()
    assert [d["fecha"] for d in answer["proximos"]] == [TOMORROW, "2026-12-30", LAST]
    tomorrow = answer["proximos"][0]["pendiente"]
    assert _amount(tomorrow) == (3, Decimal("157.10"))
    assert _amount(tomorrow["ventas"]) == (1, Decimal("100.10"))
    assert _amount(tomorrow["bonificaciones"]) == (1, Decimal("50"))
    assert _amount(tomorrow["otros"]) == (1, Decimal("7"))
    assert _amount(answer["proximos"][1]["pendiente"]) == (0, Decimal(0))  # read, and nothing that day
    assert _amount(answer["total_pendiente"]) == (5, Decimal("357.30"))
    assert _amount(answer["total_pendiente"]["bonificaciones"]) == (1, Decimal("50"))
    assert answer["dias_incompletos"] == [] and answer["leido_desde"]


def test_today_is_split_by_status_and_a_refunded_one_is_never_credited(see, run, mp):
    mp.payments += [
        _payment(10, TODAY, 30, money_release_status="released"),
        _payment(11, TODAY, 500, status="refunded", money_release_status="released", transaction_amount_refunded=600),
        _payment(12, TODAY, 9, status="cancelled"),
    ]
    run()
    today = see()["hoy"]
    assert _amount(today["acreditado"]) == (1, Decimal(30)) and _amount(today["pendiente"]) == (1, Decimal("100.10"))
    assert today["aparte"] == []


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"status": "in_mediation"}, "mediación"),
        ({"status": "charged_back"}, "contracargo"),
        ({"status": "algo_nuevo"}, "algo_nuevo"),
        ({"transaction_amount_refunded": 1}, "devolución"),
        ({"currency_id": "USD"}, "USD"),
        ({"transaction_details": {}}, "sin importe"),
        ({"money_release_status": None}, "sin saber"),
    ],
)
def test_what_cannot_be_added_up_is_told_apart(see, run, mp, changes, reason):
    mp.payments.append(_payment(20, TOMORROW, 999, **changes))
    run()
    answer = see()
    (apart,) = answer["proximos"][0]["aparte"]
    assert reason in apart["motivo"] and apart["cantidad"] == 1
    assert _amount(answer["proximos"][0]["pendiente"]) == (1, Decimal("100.10"))
    assert "aparte" in answer["avisos"][0]


def test_a_day_ends_in_argentina_not_in_mercado_pagos_time(see, run, mp):
    mp.payments = [_payment(1, TODAY, money_release_date="2026-12-28T23:30:00.000-04:00")]  # 00:30 of the 29th
    run()
    answer = see()
    assert _amount(answer["hoy"]["pendiente"])[0] == 0 and _amount(answer["proximos"][0]["pendiente"])[0] == 1


def test_every_page_is_read(see, run, mp):
    mp.payments += [_payment(100 + n, TOMORROW, 1) for n in range(120)]
    run()
    assert _amount(see()["proximos"][0]["pendiente"]) == (121, Decimal("220.10"))
    assert mp.days_read.count(TOMORROW) == 3


@pytest.mark.parametrize(
    "broken",
    [
        lambda p, rows: rows[:-1],  # one is missing
        lambda p, rows: [{**r, "collector_id": 999} for r in rows],
        lambda p, rows: [{**r, "collector_id": None} for r in rows],
        lambda p, rows: [{**r, "money_release_date": "2027-01-05T10:00:00.000-04:00"} for r in rows],
        lambda p, rows: [{**r, "money_release_date": None} for r in rows],
        lambda p, rows: [{**r, "transaction_details": {"net_received_amount": "x"}} for r in rows],
    ],
)
def test_a_day_not_read_whole_has_no_amounts_and_there_is_no_total(see, run, mp, broken):
    mp.on_page = lambda p, rows: broken(p, rows) if p["begin_date"].startswith(TOMORROW) else rows
    assert run() == {"read": 3, "failed": 1}
    answer = see()
    tomorrow = answer["proximos"][0]
    assert tomorrow["estado"] == "incompleto" and tomorrow["motivo"] and tomorrow["pendiente"] is None
    assert answer["total_pendiente"] is None and answer["dias_incompletos"] == [TOMORROW]
    assert "no hay total" in answer["avisos"][0]
    assert answer["hoy"]["pendiente"]  # the days that were read are still told


def test_each_day_is_read_again_only_when_its_copy_is_old(run, mp, monkeypatch):
    run()
    mp.calls.clear()
    _later(monkeypatch, minutes=10)
    assert run() == {"read": 0, "failed": 0} and mp.calls == []
    _later(monkeypatch, minutes=15)
    run()
    assert mp.days_read == [TODAY] and len(mp.calls) == 1
    _later(monkeypatch, hours=2)
    mp.payments.append(_payment(30, "2027-01-02"))
    run()
    assert mp.days_read[1:] == [TODAY, TOMORROW, "2026-12-30", LAST, "2027-01-01", "2027-01-02"]


def test_a_payment_that_changes_day_or_goes_away_is_never_counted_twice(see, run, mp, monkeypatch, db):
    run()
    mp.payments = [_payment(1, TODAY), _payment(2, LAST)]
    _later(monkeypatch, hours=2)
    run()
    answer = see()
    assert _amount(answer["proximos"][0]["pendiente"])[0] == 0 and _amount(answer["proximos"][2]["pendiente"])[0] == 1
    assert db.query(MpReleasePayment).count() == 2


def test_a_failed_reading_keeps_the_good_copy_until_it_is_too_old(see, run, mp, monkeypatch):
    run()
    mp.fail = {TOMORROW: 400}
    _later(monkeypatch, hours=2)
    run()
    answer = see()
    assert answer["proximos"][0]["pendiente"] and answer["proximos"][0]["leido_at"].startswith("2026-12-28T12:00")
    _later(monkeypatch, hours=6, minutes=1)
    run()
    assert see()["proximos"][0]["pendiente"] is None and "HTTP 400" in see()["proximos"][0]["motivo"]


def test_an_old_reading_of_today_is_not_told_as_todays(see, run, monkeypatch):
    run()
    _later(monkeypatch, minutes=46)
    answer = see()
    assert answer["hoy"]["estado"] == "incompleto" and answer["total_pendiente"] is None


def test_asked_to_wait_it_stops_the_pass(run, mp):
    mp.fail = {TODAY: 429}
    assert run() == {"read": 0, "failed": 1}
    assert mp.days_read == [TODAY]


def test_mercado_pago_down_stops_the_pass_at_the_second_failure(run, mp):
    mp.fail = {TODAY: 500, TOMORROW: 500, LAST: 500}
    assert run() == {"read": 0, "failed": 2}


def test_a_day_that_always_fails_does_not_stop_the_others(see, run, mp):
    mp.fail = {TOMORROW: 500, "2026-12-30": 500}
    run()
    run()  # the ones that failed go last
    assert see()["dias_incompletos"] == [TOMORROW, "2026-12-30"]
    assert mp.days_read[3] == LAST


def test_if_the_furthest_day_is_not_known_the_rest_is_read_but_there_ends_up_no_total(see, run, mp, monkeypatch):
    run()
    mp.fail_furthest = True
    _later(monkeypatch, hours=2)
    assert run() == {"read": 3, "failed": 1}
    _later(monkeypatch, hours=6, minutes=1)
    run()
    answer = see()
    # New sales could go beyond the last day we know: that one gets old, and with it the total.
    assert answer["hoy"]["pendiente"] and answer["dias_incompletos"] == [LAST] and answer["total_pendiente"] is None


def test_a_later_payment_already_credited_is_told_apart(see, run, mp):
    mp.payments.append(_payment(40, TOMORROW, 5, money_release_status="released"))
    run()
    tomorrow = see()["proximos"][0]
    assert _amount(tomorrow["pendiente"])[0] == 1
    assert tomorrow["aparte"] == [{"motivo": "ya acreditado antes de su fecha", "cantidad": 1}]


def test_stopping_leaves_the_rest_for_the_next_pass(see, run):
    assert run(stop=lambda: True) == {"read": 0, "failed": 0}
    assert len(see()["dias_incompletos"]) == 4


def test_the_next_day_the_old_copy_goes_away(see, run, monkeypatch, db):
    run()
    _later(monkeypatch, days=1)
    run()
    assert see()["hoy"]["fecha"] == TOMORROW
    assert db.query(MpReleaseDay).order_by(MpReleaseDay.day).first().day.isoformat() == TOMORROW
    assert db.query(MpReleasePayment).filter_by(payment_id=1).count() == 0


def test_nothing_of_the_buyer_is_kept():
    assert {c.name for c in MpReleasePayment.__table__.columns} == {
        "payment_id", "day", "release_at", "status", "release_status", "operation_type", "currency", "net_amount",
        "refunded_amount",
    }  # fmt: skip


def test_the_tool_warns_about_the_balance_and_the_incomplete_days():
    tool = tools.build_catalog(app.openapi())["mercadopago_pendientes"]
    assert "never estimate it" in tool.spec.description and "null" in tool.spec.description
