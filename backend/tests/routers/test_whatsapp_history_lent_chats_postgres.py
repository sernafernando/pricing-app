"""The customer's history (`GET /whatsapp/chats/{id}/history[/{source}]`) of a lent chat: it opens and closes with the
chat, and a loan never gives a source its reader could not open. On Postgres, everything invented."""

# ruff: noqa: F811 -- the fixtures are imported and used by name

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.models.whatsapp import WhatsappAccesoCliente, WhatsappFamiliar
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_whatsapp_bandeja import ANA, bandeja, solo_ver  # noqa: F401
from tests.routers.test_whatsapp_customer_history_postgres import PERMISSIONS, URL, _fuera, _now, _product, grant  # noqa: F401

pytestmark = pytest.mark.postgres

LENT, OTHER = 200, 100  # customers of two chats on Beto's line
DAY = timedelta(days=1)
LOANS = pytest.mark.parametrize("whole_line", [False, True], ids=["customer", "whole line"])


@pytest.fixture()
def chat(db, bandeja, solo_ver, grant):
    """Beto's chat with the lent customer, who has two purchases por fuera. The user opens every source's own screen."""
    grant(*PERMISSIONS)
    _product(db, 1)
    _fuera(db, date(2026, 11, 10), "1000", customer=LENT, seller="BETO VENTAS")
    _fuera(db, date(2026, 11, 12), "2000", customer=LENT, seller="ANA VENTAS")
    return bandeja["pricing"]


@pytest.fixture()
def lend(db, active_user, chat):
    def _lend(whole_line: bool = False, **changes) -> WhatsappAccesoCliente:
        data = {"puede_responder": True, "desde": datetime.now(timezone.utc) - DAY, "motivo": "Vacaciones"} | changes
        loan = WhatsappAccesoCliente(
            usuario_id=active_user.id, cust_id=None if whole_line else LENT, phone_id=chat.phone_id, **data
        )
        db.add(loan)
        db.flush()
        return loan

    return _lend


@pytest.fixture()
def ask(client, auth_headers):
    """The status of the history of a chat and of each of its sources."""

    def _ask(chat) -> dict[str, int]:
        url = URL.format(chat.id)
        paths = {"": url} | {source: f"{url}/{source}" for source in PERMISSIONS}
        return {name: client.get(path, headers=auth_headers).status_code for name, path in paths.items()}

    return _ask


OPEN = {name: 200 for name in ("", *PERMISSIONS)}
CLOSED = {name: 404 for name in OPEN}


@LOANS
@pytest.mark.parametrize("answers", [True, False], ids=["answers", "read only"])
def test_who_covers_sees_it_while_the_loan_lasts(client, auth_headers, db, chat, lend, ask, whole_line, answers):
    assert ask(chat) == CLOSED
    loan = lend(whole_line, puede_responder=answers)
    assert ask(chat) == OPEN
    page = client.get(f"{URL.format(chat.id)}/fuera", headers=auth_headers).json()
    assert (page["count"], page["purchases"]) == (2, 2)
    loan.hasta = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.flush()
    assert ask(chat) == CLOSED


@LOANS
@pytest.mark.parametrize("when", ["expired", "taken away", "not started"])
def test_a_loan_that_is_not_live_opens_nothing(chat, lend, ask, whole_line, when):
    now = datetime.now(timezone.utc)
    lend(
        whole_line,
        **{
            "expired": {"desde": now - 2 * DAY, "hasta": now - DAY},
            "taken away": {"revocado_at": now - timedelta(minutes=1)},
            "not started": {"desde": now + DAY},
        }[when],
    )
    assert ask(chat) == CLOSED


@LOANS
def test_a_familiar_chat_stays_closed(db, chat, lend, ask, whole_line):
    lend(whole_line)
    db.add(WhatsappFamiliar(phone_id=chat.phone_id, numero=chat.peer_phone))
    db.flush()
    assert ask(chat) == CLOSED


def test_a_customers_loan_opens_no_other_customer_of_the_line(db, bandeja, chat, lend, ask):
    other = bandeja["de_beto"]
    other.cust_id, other.link_status = OTHER, "vinculado"
    lend()
    assert ask(chat) == OPEN
    assert ask(other) == CLOSED
    chat.cust_id = OTHER  # linked to somebody else after it was lent
    db.flush()
    assert ask(chat) == CLOSED


class TestTheLoanGivesNoPermission:
    @pytest.fixture()
    def chat(self, bandeja, solo_ver):
        return bandeja["pricing"]

    def test_without_a_sources_permission_it_is_neither_listed_nor_read(
        self, client, auth_headers, chat, lend, ask, grant
    ):
        lend()
        url = URL.format(chat.id)
        assert client.get(url, headers=auth_headers).json()["sources"] == []
        assert ask(chat) == {"": 200} | {source: 403 for source in PERMISSIONS}
        grant("tn")
        assert client.get(url, headers=auth_headers).json()["sources"] == ["tn"]
        assert ask(chat) == {"": 200} | {source: 200 if source == "tn" else 403 for source in PERMISSIONS}

    def test_who_sees_only_their_own_sales_does_not_see_the_lenders(
        self, client, auth_headers, db, chat, lend, grant, active_user
    ):
        active_user.sm_id = ANA
        grant("ventas_fuera.ver_metricas_pdf")
        _product(db, 1)
        _fuera(db, date(2026, 11, 10), "1000", customer=LENT, seller="BETO VENTAS")
        _fuera(db, date(2026, 11, 12), "2000", customer=LENT, seller="ANA VENTAS")
        lend()
        page = client.get(f"{URL.format(chat.id)}/fuera", headers=auth_headers).json()
        assert [row["day"] for row in page["rows"]] == ["2026-11-12"]
        assert page["purchases"] == 1
