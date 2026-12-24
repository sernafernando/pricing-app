"""Asking ARCA for the own tax registry: only active partners at night, bounded and resumable, and on demand when a
customer's card is opened. ARCA down never blocks and never erases data."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import pytest
from sqlalchemy.exc import OperationalError

from app.models.partner_tax_status import PartnerTaxReview, PartnerTaxStatus
from app.models.tb_customer import TBCustomer
from app.services.afip_service import AfipServiceError
from app.services.partner_tax import refresh, registry, review
from tests.services.partner_tax.conftest import (
    CUIT,
    CUIT_2,
    CUIT_3,
    FC,
    NOW,
    RI,
    TODAY,
    FakeAfip,
    customer,
    document,
    own_record,
    supplier,
    switch_on,
)

pytestmark = pytest.mark.usefixtures("fiscal_classes")
DOWN = AfipServiceError("sin respuesta")


@pytest.fixture(autouse=True)
def _inline(monkeypatch) -> None:
    async def inline(func, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(refresh, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(refresh, "run_in_threadpool", inline)


def _run(open_session, afip, *, now=NOW, today=TODAY, keep_going=lambda: True):
    return asyncio.run(refresh.run_night(open_session, today=today, keep_going=keep_going, afip=afip, now=now))


def _three(db) -> None:
    for i, cuit in enumerate((CUIT, CUIT_2, CUIT_3), start=1):
        customer(db, i, cuit)
        document(db, i, cust_id=i)


class TestActive:
    def test_customers_with_a_sale_and_suppliers_with_a_purchase_in_the_window(self, db) -> None:
        customer(db, 1, CUIT)
        document(db, 1, cust_id=1, days_ago=90)
        supplier(db, 9, CUIT_2)
        document(db, 2, supp_id=9, df_id=1)

        assert set(refresh.active_numbers(db, today=TODAY, active_days=90)) == {CUIT, CUIT_2}

    def test_leaves_out_old_other_documents_and_non_cuits(self, db) -> None:
        customer(db, 1, CUIT)
        document(db, 1, cust_id=1, days_ago=91)
        customer(db, 2, CUIT_2)
        document(db, 2, cust_id=2, df_id=1)
        customer(db, 3, "30111222", tnt_id=5)
        document(db, 3, cust_id=3)

        assert set(refresh.active_numbers(db, today=TODAY, active_days=90)) == set()

    def test_goes_by_the_number_not_by_the_document_type(self, db) -> None:
        # gbs 23/12: 113 customers typed DNI hold 11 digits, and other types hold numbers that are not CUITs.
        customer(db, 1, CUIT, tnt_id=5)
        document(db, 1, cust_id=1)

        assert set(refresh.active_numbers(db, today=TODAY, active_days=90)) == {CUIT}


class TestNight:
    def test_off_asks_nothing_and_writes_nothing(self, db, open_session) -> None:
        _three(db)
        afip = FakeAfip({})

        assert _run(open_session, afip) is None
        assert afip.asked == []
        assert db.query(PartnerTaxStatus).count() == 0

    def test_stores_answers_and_lists_differences_without_touching_the_condition(self, db, open_session) -> None:
        switch_on(db)
        _three(db)

        summary = _run(open_session, FakeAfip({CUIT: RI, CUIT_2: RI, CUIT_3: RI}))

        assert (summary.marked, summary.asked, summary.failed, summary.pending) == (3, 3, 0, 0)
        assert db.query(PartnerTaxReview).count() == 3
        assert {c.fc_id for c in db.query(TBCustomer)} == {FC["MONO"]}

    def test_a_stopped_run_resumes_where_it_was(self, db, open_session) -> None:
        switch_on(db)
        _three(db)
        afip = FakeAfip({CUIT: RI, CUIT_2: RI, CUIT_3: RI})
        turns = iter([True, False])

        first = _run(open_session, afip, keep_going=lambda: next(turns))
        second = _run(open_session, afip)

        assert (first.asked, first.pending) == (1, 2)
        assert (second.marked, second.asked, second.pending) == (None, 2, 0)
        assert sorted(afip.asked) == sorted([CUIT, CUIT_2, CUIT_3])

    @pytest.mark.parametrize(("days", "asked"), [(29, 0), (30, 1)])
    def test_asks_again_only_after_the_period(self, db, open_session, days, asked) -> None:
        switch_on(db)
        customer(db, 1)
        document(db, 1, cust_id=1)
        registry.record_answer(db, CUIT, RI, source="nightly", now=NOW - timedelta(days=days))

        assert _run(open_session, FakeAfip({CUIT: RI})).asked == asked

    def test_a_condition_changed_after_the_answer_is_listed_without_asking(self, db, open_session) -> None:
        switch_on(db)
        customer(db, 1)
        document(db, 1, cust_id=1)
        registry.record_answer(db, CUIT, RI, source="tn_order", now=NOW - timedelta(days=1))

        assert _run(open_session, FakeAfip({})).asked == 0
        assert db.query(PartnerTaxReview).count() == 1

    def test_arca_down_stops_after_three_and_they_wait_their_turn(self, db, open_session) -> None:
        switch_on(db)
        _three(db)
        customer(db, 4, "20111111112")
        document(db, 4, cust_id=4)
        afip = FakeAfip({c: DOWN for c in (CUIT, CUIT_2, CUIT_3)} | {"20111111112": DOWN})

        summary = _run(open_session, afip)
        assert (summary.asked, summary.failed, summary.arca_down) == (3, 3, True)

        again = _run(open_session, FakeAfip({c: RI for c in afip.answers}))
        assert again.asked == 1  # the three that failed wait 12 h

        later = _run(open_session, FakeAfip({c: RI for c in afip.answers}), now=NOW + timedelta(hours=12))
        assert (later.asked, later.pending) == (3, 0)

    def test_a_constancia_outage_counts_as_arca_down(self, db, open_session) -> None:
        switch_on(db)
        _three(db)

        summary = _run(open_session, FakeAfip({c: {"constanciaError": "x"} for c in (CUIT, CUIT_2, CUIT_3)}))

        assert (summary.failed, summary.arca_down) == (3, True)

    def test_an_answer_that_cannot_be_processed_does_not_stop_the_others(self, db, open_session) -> None:
        switch_on(db)
        _three(db)
        broken = {**RI, "categoria": ["not an object"]}

        summary = _run(open_session, FakeAfip({CUIT: broken, CUIT_2: RI, CUIT_3: RI}))

        assert (summary.asked, summary.failed, summary.arca_down) == (3, 1, False)
        assert db.get(PartnerTaxStatus, CUIT).last_error == "respuesta_invalida"

    def test_a_storage_error_is_not_reported_as_an_invalid_answer(self, db, open_session, monkeypatch) -> None:
        def broken(*args, **kwargs):
            raise OperationalError("dato privado", {}, Exception())

        switch_on(db)
        _three(db)
        monkeypatch.setattr(review, "compare", lambda db, cuits, **kw: broken() if len(set(cuits)) == 1 else 0)

        _run(open_session, FakeAfip({CUIT: RI, CUIT_2: RI, CUIT_3: RI}))

        assert db.get(PartnerTaxStatus, CUIT_3).last_error == "error_guardado"

    def test_cuits_that_failed_go_after_the_ones_never_asked(self, db, open_session) -> None:
        switch_on(db)
        _three(db)
        registry.record_error(db, CUIT, now=NOW - timedelta(days=1))
        afip = FakeAfip({CUIT: DOWN, CUIT_2: RI, CUIT_3: RI})

        _run(open_session, afip)

        assert afip.asked == [CUIT_3, CUIT_2, CUIT]

    def test_a_cuit_written_with_other_separators_is_listed_and_stays(self, db, open_session) -> None:
        switch_on(db)
        customer(db, 1, "20 99999999 9")
        document(db, 1, cust_id=1)
        _run(open_session, FakeAfip({CUIT: RI}))

        _run(open_session, FakeAfip({}), now=NOW + timedelta(days=1), today=TODAY + timedelta(days=1))
        assert db.query(PartnerTaxReview).count() == 1

        review.compare(db, [CUIT], now=NOW)
        assert db.query(PartnerTaxReview).count() == 1

    def test_no_cuit_reaches_the_logs(self, db, open_session, caplog) -> None:
        switch_on(db)
        _three(db)

        with caplog.at_level(logging.DEBUG):
            _run(open_session, FakeAfip({CUIT: RI, CUIT_2: DOWN, CUIT_3: AfipServiceError("x", "No existe persona")}))

        ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app."))
        assert not any(c in ours for c in (CUIT, CUIT_2, CUIT_3))


class TestCard:
    def test_due_only_with_the_switch_on_and_old_data(self, db) -> None:
        customer(db, 1, "20-99999999-9")
        customer(db, 2, "30111222", tnt_id=5)
        assert refresh.card_cuit_due(db, 1, now=NOW) is None  # off
        switch_on(db)
        assert refresh.card_cuit_due(db, 1, now=NOW) == CUIT
        assert refresh.card_cuit_due(db, 2, now=NOW) is None

        registry.record_answer(db, CUIT, RI, source="nightly", now=NOW)
        assert refresh.card_cuit_due(db, 1, now=NOW + timedelta(days=29)) is None
        assert refresh.card_cuit_due(db, 1, now=NOW + timedelta(days=31)) == CUIT

    def test_a_recent_failure_is_not_retried_on_every_open(self, db) -> None:
        switch_on(db)
        customer(db, 1)
        registry.record_error(db, CUIT, now=NOW)

        assert refresh.card_cuit_due(db, 1, now=NOW + timedelta(minutes=59)) is None
        assert refresh.card_cuit_due(db, 1, now=NOW + timedelta(hours=2)) == CUIT

    def test_the_document_is_the_one_the_condition_belongs_to(self, db) -> None:
        switch_on(db)
        customer(db, 1)
        own_record(db, 1, CUIT_2)
        document(db, 1, cust_id=1)

        # GBP's, as the condition: our record is an older copy.
        assert refresh.card_cuit_due(db, 1, now=NOW) == CUIT
        assert set(refresh.active_numbers(db, today=TODAY, active_days=90)) == {CUIT}

    @pytest.mark.parametrize("in_gbp", [None, "", "-"])
    def test_the_document_is_our_records_when_gbp_has_none(self, db, in_gbp) -> None:
        switch_on(db)
        customer(db, 1, in_gbp)
        own_record(db, 1, CUIT_2)
        document(db, 1, cust_id=1)

        assert refresh.card_cuit_due(db, 1, now=NOW) == CUIT_2
        assert set(refresh.active_numbers(db, today=TODAY, active_days=90)) == {CUIT_2}

    @pytest.fixture()
    def card(self, client, db, auth_headers, rol_ventas, grant_permiso, monkeypatch):
        grant_permiso(rol_ventas, "clientes.ver")
        customer(db, 1)
        calls: list[tuple[int, str]] = []

        async def fake(cust_id: int, cuit: str) -> None:
            calls.append((cust_id, cuit))

        monkeypatch.setattr(refresh, "refresh_from_card", fake)

        def open_card():
            r = client.get("/api/clientes/1", headers=auth_headers)
            assert r.status_code == 200, r.text
            return calls

        return open_card

    def test_opening_the_card_refreshes_only_with_the_switch_on(self, db, card) -> None:
        assert card() == []
        switch_on(db)
        assert card() == [(1, CUIT)]

    def test_a_registry_failure_does_not_break_the_card(self, card, monkeypatch) -> None:
        def broken(*args, **kwargs):
            raise OperationalError("dato privado", {}, Exception())

        monkeypatch.setattr(registry, "read_config", broken)

        assert card() == []

    def test_the_background_refresh_stores_and_lists(self, db, open_session, monkeypatch) -> None:
        customer(db, 1)

        monkeypatch.setattr(refresh, "get_background_db", open_session)
        monkeypatch.setattr(refresh.corrector, "AfipService", lambda: FakeAfip({CUIT: RI}))

        asyncio.run(refresh.refresh_from_card(1, CUIT))

        assert db.get(PartnerTaxStatus, CUIT).source == "customer_card"
        assert db.query(PartnerTaxReview).one().partner_id == 1

    def test_an_answer_that_cannot_be_processed_is_stamped_and_not_raised(
        self, db, open_session, monkeypatch, caplog
    ) -> None:
        monkeypatch.setattr(refresh, "get_background_db", open_session)
        broken = {**RI, "categoria": ["not an object"]}
        monkeypatch.setattr(refresh.corrector, "AfipService", lambda: FakeAfip({CUIT: broken}))
        switch_on(db)
        customer(db, 1)

        asyncio.run(refresh.refresh_from_card(1, CUIT))

        assert db.get(PartnerTaxStatus, CUIT).last_error == "respuesta_invalida"
        assert refresh.card_cuit_due(db, 1) is None
        assert CUIT not in caplog.text
