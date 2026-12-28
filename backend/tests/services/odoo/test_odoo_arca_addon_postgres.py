"""The SQL of `pricing_bridge_invoice` on a real Postgres, in sessions that work as Odoo's (REPEATABLE READ): which
requests to ARCA are settled first, and that an invoice is never credited twice."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

import psycopg2
import pytest
from psycopg2 import errors
from psycopg2.extensions import ISOLATION_LEVEL_REPEATABLE_READ
from sqlalchemy.engine import make_url

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.odoo.test_odoo_arca_addon import arca

pytestmark = pytest.mark.postgres

INVOICE = 1
TOTAL = Decimal("121.00")


@pytest.fixture()
def connect() -> Iterator:
    """Opens sessions over a schema with the columns the SQL uses; everything is dropped at the end."""
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    url, schema = make_url(POSTGRES_TEST_URL), f"arca_{uuid.uuid4().hex[:8]}"
    opened = []

    def abrir():
        conn = psycopg2.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password,
            dbname=url.database,
            options=f"-csearch_path={schema} -clock_timeout=5000",
        )
        conn.set_isolation_level(ISOLATION_LEVEL_REPEATABLE_READ)
        opened.append(conn)
        return conn

    admin = abrir()
    with admin, admin.cursor() as cr:
        cr.execute(f"CREATE SCHEMA {schema}")
        cr.execute(
            "CREATE TABLE account_move (id serial PRIMARY KEY, reversed_entry_id int, move_type text, state text, "
            "amount_total numeric, afip_auth_code varchar, write_date timestamp)"
        )
        cr.execute(
            "CREATE TABLE pricing_afip_request "
            "(id int, move_id int, journal_id int, doc_type text, state text, environment text)"
        )
        cr.execute("ALTER TABLE account_move ADD COLUMN pricing_clave varchar UNIQUE")
        cr.execute("CREATE TABLE pricing_closed_key (clave varchar UNIQUE)")
        cr.execute("INSERT INTO account_move VALUES (1, NULL, 'out_invoice', 'posted', 121, '86000000000001', now())")
        cr.execute("SELECT setval('account_move_id_seq', 100)")
    yield abrir
    for conn in opened[1:]:
        conn.close()
    with admin, admin.cursor() as cr:
        cr.execute(f"DROP SCHEMA {schema} CASCADE")
    admin.close()


def _acreditar(cr, monto: Decimal = TOTAL, state: str = "draft", cae: str | None = None) -> int:
    """What `pricing_acreditar` does: take the invoice, and create the draft in the same transaction."""
    arca.take_credit(cr, INVOICE, 0, monto)
    cr.execute(
        "INSERT INTO account_move (reversed_entry_id, move_type, state, amount_total, afip_auth_code) "
        "VALUES (%s, 'out_refund', %s, %s, %s) RETURNING id",
        (INVOICE, state, monto, cae),
    )
    return cr.fetchone()[0]


def test_two_credit_notes_at_once_leave_only_one(connect) -> None:
    una, otra = connect(), connect()
    with una.cursor() as cr1, otra.cursor() as cr2:
        cr2.execute("SELECT count(*) FROM account_move WHERE move_type = 'out_refund'")  # its data is from now on
        assert cr2.fetchone()[0] == 0
        _acreditar(cr1)

        with pytest.raises(arca.CreditBusy):
            _acreditar(cr2)
        una.commit()

        # It still sees no credit note. Postgres refuses it, and Odoo repeats the call with the current data.
        with pytest.raises(errors.SerializationFailure):
            _acreditar(cr2)
        otra.rollback()
        with pytest.raises(arca.CreditExceeded):
            _acreditar(cr2)
        otra.rollback()
        cr2.execute("SELECT count(*), sum(amount_total) FROM account_move WHERE move_type = 'out_refund'")
        assert cr2.fetchone() == (1, TOTAL)


def test_two_partial_ones_at_once_never_add_up_to_more_than_the_invoice(connect) -> None:
    una, otra = connect(), connect()
    with una.cursor() as cr1, otra.cursor() as cr2:
        cr2.execute("SELECT 1 FROM account_move")
        _acreditar(cr1, Decimal(80))
        una.commit()
        with pytest.raises(errors.SerializationFailure):
            _acreditar(cr2, Decimal(80))
        otra.rollback()
        with pytest.raises(arca.CreditExceeded):
            _acreditar(cr2, Decimal(80))
        otra.rollback()
        _acreditar(cr2, Decimal(41))  # to the cent
        otra.commit()
        with pytest.raises(arca.CreditExceeded):
            _acreditar(cr1, Decimal("0.01"))


def test_before_sending_it_is_checked_again_without_counting_itself(connect) -> None:
    conn = connect()
    with conn.cursor() as cr:
        propia = _acreditar(cr)
        arca.take_credit(cr, INVOICE, propia, TOTAL)
        # A second one made by hand in Odoo, without passing through here.
        cr.execute(
            "INSERT INTO account_move (reversed_entry_id, move_type, state, amount_total) "
            "VALUES (1, 'out_refund', 'draft', 50)"
        )
        with pytest.raises(arca.CreditExceeded):
            arca.take_credit(cr, INVOICE, propia, TOTAL)


@pytest.mark.parametrize(("cae", "libre"), [(None, True), ("86000000000002", False)])
def test_a_cancelled_one_counts_only_if_arca_approved_it(connect, cae, libre) -> None:
    conn = connect()
    with conn.cursor() as cr:
        _acreditar(cr, state="cancel", cae=cae)
        if libre:
            _acreditar(cr)
        else:
            with pytest.raises(arca.CreditExceeded):
                _acreditar(cr)


def test_what_has_to_be_settled_before_sending(connect) -> None:
    conn = connect()
    with conn.cursor() as cr:
        cr.execute("INSERT INTO account_move (id, afip_auth_code) VALUES (2, NULL), (3, NULL)")
        filas = [
            (10, 1, 8, "6", "issued", "homologation"),
            (11, 2, 8, "6", "issued", "homologation"),  # approved, and its CAE was not saved
            (12, 3, 8, "6", "open", "homologation"),
            (13, 3, 8, "6", "absent", "homologation"),
            (14, 3, 8, "6", "rejected", "homologation"),
            (15, 3, 8, "6", "not_issued", "homologation"),
            (16, 3, 8, "1", "open", "homologation"),
            (17, 3, 9, "6", "open", "homologation"),
            (18, 99, 8, "6", "issued", "homologation"),  # its invoice is gone: a person has to know
            (19, 2, 8, "6", "solved", "homologation"),
            (20, 3, 8, "6", "open", "production"),  # the other ARCA knows nothing of it
        ]
        cr.executemany("INSERT INTO pricing_afip_request VALUES (%s, %s, %s, %s, %s, %s)", filas)
        cr.execute(arca.UNSETTLED, (8, "6", "homologation"))
        assert [fila[0] for fila in cr.fetchall()] == [11, 12, 13, 18]


# --- A key closed from Pricing --------------------------------------------------------------------------------------

CLAVE = "demo-1"


@pytest.fixture()
def fresca(connect):
    """New transactions, as Odoo's `registry.cursor()`."""

    @contextmanager
    def abrir() -> Iterator:
        conn = connect()
        try:
            with conn, conn.cursor() as cr:
                yield cr
        finally:
            conn.close()

    return abrir


def _borrador(cr, state: str = "draft", cae: str | None = None) -> int:
    cr.execute(
        "INSERT INTO account_move (pricing_clave, move_type, state, afip_auth_code) "
        "VALUES (%s, 'out_invoice', %s, %s) RETURNING id",
        (CLAVE, state, cae),
    )
    return cr.fetchone()[0]


def _pedido(cr, move_id: int, state: str) -> None:
    cr.execute(
        "INSERT INTO pricing_afip_request VALUES (1, %s, 8, '6', %s, 'homologation')",
        (move_id, state),
    )


@pytest.mark.parametrize(
    ("state", "cae", "pedido", "esperado"),
    [
        ("draft", None, None, arca.FREE),
        ("cancel", None, None, arca.FREE),
        ("draft", None, "rejected", arca.FREE),
        ("draft", None, "not_issued", arca.FREE),
        ("draft", None, "solved", arca.FREE),  # a person already said in Odoo what became of it
        ("draft", None, "open", arca.UNCERTAIN),
        ("draft", None, "absent", arca.UNCERTAIN),
        ("draft", None, "issued", arca.UNCERTAIN),
        ("posted", None, None, arca.POSTED),
        ("posted", "86000000000001", "issued", arca.WITH_CAE),
    ],
)
def test_what_can_be_closed(fresca, state, cae, pedido, esperado) -> None:
    with fresca() as cr:
        move_id = _borrador(cr, state, cae)
        if pedido:
            _pedido(cr, move_id, pedido)
    with fresca() as cr:
        assert arca.may_close(cr, fresca, CLAVE) == (esperado, move_id)


def test_a_key_without_a_draft_can_be_closed_and_closing_twice_is_the_same(fresca) -> None:
    with fresca() as cr:
        assert arca.may_close(cr, fresca, CLAVE) == (arca.FREE, None)
    with fresca() as cr:
        cr.execute("INSERT INTO pricing_closed_key VALUES (%s)", (CLAVE,))
    with fresca() as cr:
        assert arca.may_close(cr, fresca, CLAVE) == (arca.CLOSED, None)


def test_one_being_sent_is_busy(connect, fresca) -> None:
    with fresca() as cr:
        move_id = _borrador(cr)
    with fresca() as sending:
        assert arca.lock(sending, arca.INVOICE_LOCK, move_id)
        with connect().cursor() as cr:
            assert arca.may_close(cr, fresca, CLAVE)[0] == arca.BUSY


def test_a_draft_that_is_being_created_or_posted_is_busy(connect, fresca) -> None:
    creating = connect()
    with creating.cursor() as cr:
        _borrador(cr)
        arca.refuse_closed(cr, fresca, CLAVE)
        with connect().cursor() as closing:
            assert arca.may_close(closing, fresca, CLAVE) == (arca.BUSY, None)
        creating.commit()
        with connect().cursor() as closing:
            assert arca.may_close(closing, fresca, CLAVE)[0] == arca.FREE


def test_a_draft_that_arrives_while_or_after_closing_is_refused(connect, fresca) -> None:
    closing, late = connect(), connect()
    with closing.cursor() as cr, late.cursor() as other:
        other.execute("SELECT 1 FROM pricing_closed_key")  # it began before the key was closed: it would not see it
        assert arca.may_close(cr, fresca, CLAVE)[0] == arca.FREE
        cr.execute("INSERT INTO pricing_closed_key VALUES (%s)", (CLAVE,))
        with pytest.raises(arca.KeyBusy):
            arca.refuse_closed(other, fresca, CLAVE)
        closing.commit()
        with pytest.raises(arca.KeyClosed):
            arca.refuse_closed(other, fresca, CLAVE)
        arca.refuse_closed(other, fresca, "demo-2")


@pytest.mark.parametrize(
    ("cambio", "rival"),
    [
        ({}, 2),
        ({"state": "absent"}, 2),
        ({"state": "issued"}, 2),
        ({"state": "solved"}, None),
        ({"state": "rejected"}, None),
        ({"state": "not_issued"}, None),
        ({"move_id": 1}, None),  # an earlier attempt of the same invoice
        ({"number": 6}, None),
        ({"journal_id": 9}, None),
        ({"doc_type": "1"}, None),
        ({"environment": "production"}, None),
    ],
)
def test_who_else_may_have_that_number(fresca, cambio, rival) -> None:
    de_uno = {"move_id": 1, "journal_id": 8, "doc_type": "6", "state": "solved", "environment": "homologation"}
    de_uno["number"] = 5
    otro = {**de_uno, "move_id": 2, "state": "open", **cambio}
    with fresca() as cr:
        cr.execute("ALTER TABLE pricing_afip_request ADD COLUMN number int")
        for pedido in (de_uno, otro):
            cr.execute(
                "INSERT INTO pricing_afip_request (move_id, journal_id, doc_type, state, environment, number) VALUES "
                "(%(move_id)s, %(journal_id)s, %(doc_type)s, %(state)s, %(environment)s, %(number)s)",
                pedido,
            )
        assert arca.rival(cr, 1, de_uno) == rival
