"""Reconcile: GET the session's messages since the last one seen and store them once (Postgres: ON CONFLICT)."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.models.whatsapp import WhatsappChat, WhatsappEnvio, WhatsappMessage, WhatsappPhone
from app.services.whatsapp.reconcile import OVERLAP, reconcile_phone
from app.services.whatsapp_lineas import LineaError, escribir_numero
from app.services.whatsapp.waha_client import SesionWaha, WahaError
from tests.services.whatsapp import waha_payloads as p

pytestmark = pytest.mark.postgres

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)
PROPIO, AJENO = "5491100000860", "5491100000907"
# whatsapp_envios: `store_messages` links our own messages to the Pricing sends (20270108_whatsapp_envios)
TABLES = [WhatsappPhone.__table__, WhatsappChat.__table__, WhatsappMessage.__table__, WhatsappEnvio.__table__]


@pytest.fixture
def sessions():
    from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types  # noqa: PLC0415

    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"wa_{uuid.uuid4().hex[:12]}"
    admin = create_engine(POSTGRES_TEST_URL)
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    _restore_pristine_pg_types(TABLES)
    with eng.begin() as conn:  # the chat's linked_by / link_status_by point at a user (20261213_whatsapp_vinculos)
        conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
    WhatsappPhone.metadata.create_all(eng, tables=TABLES)
    factory = sessionmaker(bind=eng)

    @contextmanager
    def session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    try:
        with session() as db:
            db.add(WhatsappPhone(session="Ventas_General", label="General", numero=PROPIO))
            db.commit()
        yield session
    finally:
        eng.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


class FakeWaha:
    """GET-only double: serves `pages` for any offset, records every call."""

    def __init__(
        self,
        messages: list[dict[str, Any]],
        *,
        fail: Optional[WahaError] = None,
        contacts: Optional[list[dict[str, str]]] = None,
    ) -> None:
        self.messages = messages
        self.fail = fail
        self.contact_rows = p.CONTACTS if contacts is None else contacts
        self.calls: list[tuple] = []
        self.sesion = SesionWaha("WORKING", PROPIO)

    def session_info(self, session: str) -> SesionWaha:
        return self.sesion

    def messages_page(self, session: str, *, since: Optional[int], limit: int, offset: int) -> list[dict]:
        self.calls.append(("messages", session, since, limit, offset))
        if self.fail:
            raise self.fail
        hits = [m for m in self.messages if since is None or m["timestamp"] >= since]
        return hits[offset : offset + limit]

    def lids(self, session: str) -> dict[str, str]:
        self.calls.append(("lids", session))
        return {x["lid"]: x["pn"].split("@")[0] for x in p.LIDS}

    def contacts(self, session: str) -> dict[str, str]:
        self.calls.append(("contacts", session))
        return {c["id"]: c["name"] or c["pushname"] for c in self.contact_rows if c["name"] or c["pushname"]}


def _phone(session) -> WhatsappPhone:
    with session() as db:
        return db.scalars(select(WhatsappPhone)).one()


def _rows(session) -> list[tuple]:
    with session() as db:
        q = select(WhatsappMessage.waha_id, WhatsappMessage.ack, WhatsappChat.chat_key).join(WhatsappChat)
        return sorted(db.execute(q).all())


def _run(session, waha, **kw) -> dict:
    return reconcile_phone(session, waha, _phone(session).id, now=NOW, **kw)


HISTORY = [
    p.message("A1", ts=1796200000),
    p.message("A2", ts=1796200060, from_me=True, ack=1),
    p.message("G1", ts=1796200120, chat=p.GROUP, participant=p.GROUP_MEMBER_LID),
    p.message("U1", ts=1796200180, chat=p.UNMAPPED_LID),
]


def test_first_run_backfills_everything_and_records_the_newest_seen(sessions) -> None:
    waha = FakeWaha(HISTORY)
    result = _run(sessions, waha, page_size=2)
    assert result == {"inserted": 4, "pages": 2, "complete": True, "named": 1}
    assert waha.calls[0] == ("messages", "Ventas_General", None, 2, 0)
    assert ("lids", "Ventas_General") in waha.calls
    assert [r[0].split("_")[-1] for r in _rows(sessions)] == ["A1", "U1", p.GROUP_MEMBER_LID, "A2"]
    phone = _phone(sessions)
    assert phone.reconciled_until == datetime.fromtimestamp(1796200180, UTC)
    assert phone.last_reconciled_at == NOW
    with sessions() as db:
        chats = {c.chat_key: c for c in db.scalars(select(WhatsappChat))}
    assert set(chats) == {p.CUSTOMER_PHONE, p.GROUP, p.UNMAPPED_LID}
    customer = chats[p.CUSTOMER_PHONE]
    assert (customer.peer_phone, customer.jid, customer.is_group) == (p.CUSTOMER_PHONE, p.CUSTOMER_LID, False)
    assert customer.last_inbound_at == datetime.fromtimestamp(1796200000, UTC)
    assert customer.last_outbound_at == customer.last_message_at == datetime.fromtimestamp(1796200060, UTC)


def test_next_run_asks_since_the_last_seen_minus_the_overlap_and_stores_nothing_twice(sessions) -> None:
    _run(sessions, FakeWaha(HISTORY))
    newer = p.message("A3", ts=1796200300)
    acked = p.message("A2", ts=1796200060, from_me=True, ack=3)
    waha = FakeWaha([*HISTORY[:1], acked, *HISTORY[2:], newer])
    result = _run(sessions, waha)
    since = int((datetime.fromtimestamp(1796200180, UTC) - OVERLAP).timestamp())
    assert waha.calls[0] == ("messages", "Ventas_General", since, 1000, 0)
    assert result["inserted"] == 1
    rows = _rows(sessions)
    assert len(rows) == 5
    assert [r[1] for r in rows if r[0].endswith("_A2")] == [3]
    assert _phone(sessions).reconciled_until == datetime.fromtimestamp(1796200300, UTC)


def test_an_older_ack_never_lowers_the_stored_one(sessions) -> None:
    _run(sessions, FakeWaha([p.message("A2", ts=1796200060, from_me=True, ack=3)]))
    _run(sessions, FakeWaha([p.message("A2", ts=1796200060, from_me=True, ack=1)]))
    assert [r[1] for r in _rows(sessions)] == [3]


def _xmin(session, waha_suffix: str) -> str:
    with session() as db:
        return db.execute(
            text("SELECT xmin::text FROM whatsapp_messages WHERE waha_id LIKE :w"), {"w": f"%_{waha_suffix}"}
        ).scalar_one()


def test_a_re_read_message_whose_ack_did_not_rise_is_not_rewritten(sessions) -> None:
    """Every overlap re-read and resumed page would otherwise rewrite each stored row (a dead tuple per row)."""
    _run(sessions, FakeWaha([p.message("A2", ts=1796200060, from_me=True, ack=2)]))
    before = _xmin(sessions, "A2")
    _run(sessions, FakeWaha([p.message("A2", ts=1796200060, from_me=True, ack=2)]))
    _run(sessions, FakeWaha([p.message("A2", ts=1796200060, from_me=True, ack=None)]))
    assert _xmin(sessions, "A2") == before
    _run(sessions, FakeWaha([p.message("A2", ts=1796200060, from_me=True, ack=3)]))
    assert _xmin(sessions, "A2") != before
    assert [r[1] for r in _rows(sessions)] == [3]


def test_the_same_message_twice_in_one_page_is_stored_once(sessions) -> None:
    assert _run(sessions, FakeWaha([HISTORY[0], HISTORY[0]]))["inserted"] == 1


def test_a_stop_before_the_end_keeps_what_was_stored_and_where_the_pass_was_but_not_the_cursor(sessions) -> None:
    stops = iter([False, True])
    result = _run(sessions, FakeWaha(HISTORY), page_size=2, should_stop=lambda: next(stops))
    assert result == {"inserted": 2, "pages": 1, "complete": False}
    assert len(_rows(sessions)) == 2
    phone = _phone(sessions)
    assert (phone.reconciled_until, phone.pass_offset) == (None, 2)
    assert phone.pass_newest == datetime.fromtimestamp(1796200060, UTC)


def test_a_backfill_longer_than_one_run_resumes_and_finishes(sessions) -> None:
    """Every run is cut after one page: the pass resumes where it stopped instead of starting over."""
    waha = FakeWaha(HISTORY)
    results = []
    for _ in range(5):
        stops = iter([False, True])
        results.append(_run(sessions, waha, page_size=1, should_stop=lambda: next(stops)))
        if results[-1]["complete"]:
            break
    assert [r["complete"] for r in results] == [False, False, False, False, True]
    assert [c[4] for c in waha.calls if c[0] == "messages"] == [0, 1, 2, 3, 4]
    assert len(_rows(sessions)) == 4
    phone = _phone(sessions)
    assert phone.reconciled_until == datetime.fromtimestamp(1796200180, UTC)
    assert (phone.pass_offset, phone.pass_newest) == (None, None)


def test_a_waha_error_propagates_and_moves_nothing(sessions) -> None:
    with pytest.raises(WahaError):
        _run(sessions, FakeWaha(HISTORY, fail=WahaError("messages", status=503)))
    assert _rows(sessions) == []
    assert _phone(sessions).reconciled_until is None


def test_an_empty_session_completes_without_moving_the_cursor(sessions) -> None:
    assert _run(sessions, FakeWaha([])) == {"inserted": 0, "pages": 0, "complete": True, "named": 0}
    phone = _phone(sessions)
    assert (phone.reconciled_until, phone.last_reconciled_at) == (None, NOW)


def test_lids_are_read_only_when_a_page_has_an_unknown_lid(sessions) -> None:
    waha = FakeWaha([p.message("G1", chat=p.GROUP, participant=p.GROUP_MEMBER_LID)])
    _run(sessions, waha)
    assert [c for c in waha.calls if c[0] == "lids"] == []


def _names(session) -> dict[str, Optional[str]]:
    with session() as db:
        return {c.chat_key: c.contact_name for c in db.scalars(select(WhatsappChat))}


def test_a_complete_pass_stores_each_chats_contact_name_by_its_own_id_or_its_phone(sessions) -> None:
    """Owner L19: the linker shows and searches the WhatsApp contact name. A `@lid` chat finds its contact by the lid,
    a phone chat by `<phone>@c.us`; the saved name wins over the profile name; groups and nameless contacts get none."""
    other = p.message("O1", ts=1796200240, chat=f"{p.OTHER_PHONE}@c.us")
    result = _run(sessions, FakeWaha([*HISTORY, other]))
    assert result["named"] == 2
    assert _names(sessions) == {
        p.CUSTOMER_PHONE: p.CUSTOMER_PUSHNAME,
        p.OTHER_PHONE: p.SAVED_NAME,
        p.GROUP: None,
        p.UNMAPPED_LID: None,
    }


def test_a_name_is_updated_when_it_changes_and_kept_when_the_contact_loses_it(sessions) -> None:
    other = p.message("O1", ts=1796200240, chat=f"{p.OTHER_PHONE}@c.us")
    _run(sessions, FakeWaha([*HISTORY, other]))
    renamed = [{"id": f"{p.OTHER_PHONE}@c.us", "name": "Nombre Nuevo", "pushname": ""}]  # the lid contact is gone
    assert _run(sessions, FakeWaha([*HISTORY, other], contacts=renamed))["named"] == 1
    names = _names(sessions)
    assert (names[p.OTHER_PHONE], names[p.CUSTOMER_PHONE]) == ("Nombre Nuevo", p.CUSTOMER_PUSHNAME)
    assert _run(sessions, FakeWaha([*HISTORY, other], contacts=renamed))["named"] == 0


def test_a_cut_pass_reads_no_contacts(sessions) -> None:
    waha = FakeWaha(HISTORY)
    stops = iter([False, True])
    _run(sessions, waha, page_size=2, should_stop=lambda: next(stops))
    assert [c for c in waha.calls if c[0] == "contacts"] == []


def test_a_pass_that_ends_past_the_deadline_skips_the_contacts_but_still_moves_the_cursor(sessions) -> None:
    """The last page used up the run: the contact names wait for the next run instead of overrunning the deadline."""
    waha = FakeWaha(HISTORY)
    stops = iter([False, True])
    result = _run(sessions, waha, page_size=1000, should_stop=lambda: next(stops))
    assert result == {"inserted": 4, "pages": 1, "complete": True, "named": 0}
    assert [c for c in waha.calls if c[0] == "contacts"] == []
    assert _phone(sessions).reconciled_until == datetime.fromtimestamp(1796200180, UTC)


def test_overlap_is_ten_minutes() -> None:
    assert OVERLAP == timedelta(minutes=10)


def test_a_line_the_webhook_feeds_is_polled_every_30_minutes_the_others_every_5(sessions) -> None:
    """Owner L5 (whatsapp-vendedores-tarea.md): WAHA's webhook brings the messages; the poll stays as a slower
    fallback. A line with a webhook event in the last 30 minutes is polled only when its last poll is 30 minutes old;
    a line without one (webhook not configured yet, or down) keeps the 5-minute poll."""
    from app.workers.handlers.whatsapp_reconcile import _active_phones

    with sessions() as db:
        db.add_all(
            [
                # Ventas_General (from the fixture): never had a webhook event -> polled.
                WhatsappPhone(  # fed by the webhook, polled 10 minutes ago -> skipped
                    session="Vivo",
                    label="Vivo",
                    webhook_last_at=NOW - timedelta(minutes=2),
                    last_reconciled_at=NOW - timedelta(minutes=10),
                ),
                WhatsappPhone(  # fed by the webhook, last poll 31 minutes ago -> polled (the 30-minute fallback)
                    session="Vivo_Viejo",
                    label="Vivo",
                    webhook_last_at=NOW - timedelta(minutes=1),
                    last_reconciled_at=NOW - timedelta(minutes=31),
                ),
                WhatsappPhone(  # its webhook went quiet 40 minutes ago -> back to the 5-minute poll
                    session="Callado",
                    label="Callado",
                    webhook_last_at=NOW - timedelta(minutes=40),
                    last_reconciled_at=NOW - timedelta(minutes=6),
                ),
                WhatsappPhone(session="Apagado", label="Apagado", active=False),
            ]
        )
        db.commit()

    assert [s for _, s in _active_phones(sessions, NOW)] == ["Ventas_General", "Vivo_Viejo", "Callado"]


def test_the_poll_tells_the_open_inboxes_of_new_messages_and_raised_acks_only(sessions, monkeypatch) -> None:
    """The webhook misses events on every deploy (23/12: up to 319 a day): what only the poll sees is told as well."""
    from app.services.whatsapp import reconcile

    publicados: list[dict[int, dict[int, bool]]] = []
    monkeypatch.setattr(reconcile, "publish_changes", lambda _db, c: publicados.append(c.by_chat) if c else None)
    uno = p.message("A1", from_me=True, ack=1)
    _run(sessions, FakeWaha([uno]))
    with sessions() as db:
        m = db.query(WhatsappMessage).one()
        chat_id, primero = m.chat_id, m.id
    assert publicados == [{chat_id: {primero: True}}]

    publicados.clear()
    _run(sessions, FakeWaha([uno]))  # re-read by the overlap: nothing changed
    assert publicados == []

    _run(sessions, FakeWaha([{**uno, "ack": 3}, p.message("A2")]))
    with sessions() as db:
        segundo = db.query(WhatsappMessage.id).filter(WhatsappMessage.id != primero).scalar()
        leido = db.get(WhatsappMessage, primero)
        assert (leido.ack, leido.delivered_at, leido.read_at) == (3, None, None)  # the poll knows no real time
    assert publicados == [{chat_id: {primero: False, segundo: True}}]


@pytest.mark.parametrize(
    "sesion", [SesionWaha("WORKING", AJENO), SesionWaha("WORKING", None), SesionWaha("FAILED", None)]
)
def test_a_pass_never_reads_another_phone(sessions, sesion) -> None:
    waha = FakeWaha(HISTORY)
    waha.sesion = sesion
    with pytest.raises(WahaError):
        _run(sessions, waha)
    assert waha.calls == [] and _rows(sessions) == []
    assert _phone(sessions).last_reconciled_at is None


def test_a_phone_changed_in_the_middle_of_a_pass_stores_nothing_more(sessions) -> None:
    class Cambia(FakeWaha):
        def messages_page(self, session, **kw):
            pagina = super().messages_page(session, **kw)
            if kw["offset"]:
                self.sesion = SesionWaha("WORKING", AJENO)
            return pagina

    with pytest.raises(WahaError):
        _run(sessions, Cambia(HISTORY), page_size=2)
    assert len(_rows(sessions)) == 2 and _names(sessions) == {k: None for k in _names(sessions)}


def _tarjeta(ack: Optional[int] = None) -> dict[str, Any]:
    raw = p.message("TARJETA", kind="contactMessage", text_len=0, ack=ack)
    raw["vCards"] = ["BEGIN:VCARD\nFN:Diego Demo\nTEL;waid=5491100000355:x\nEND:VCARD"]
    return raw


def test_a_contact_card_is_stored_and_other_messages_keep_a_real_null(sessions) -> None:
    reconcile_phone(sessions, FakeWaha([_tarjeta(), p.message("TEXTO")]), _phone(sessions).id, now=NOW)
    with sessions() as db:
        filas = dict(db.query(WhatsappMessage.kind, WhatsappMessage.contactos).all())
        assert filas["contactMessage"] == [{"nombre": "Diego Demo", "telefonos": ["5491100000355"]}]
        assert db.query(WhatsappMessage).filter(WhatsappMessage.contactos.is_(None)).count() == 1


def test_a_card_stored_without_its_contact_gets_it_when_read_again_and_never_loses_it(sessions) -> None:
    phone = _phone(sessions).id
    sin_datos = {**_tarjeta(), "vCards": None}
    reconcile_phone(sessions, FakeWaha([sin_datos]), phone, now=NOW)
    with sessions() as db:
        assert db.query(WhatsappMessage).one().contactos is None
    reconcile_phone(sessions, FakeWaha([_tarjeta()]), phone, now=NOW)
    vacia = _tarjeta(ack=3)
    vacia["vCards"] = None
    reconcile_phone(sessions, FakeWaha([vacia]), phone, now=NOW)
    with sessions() as db:
        assert db.query(WhatsappMessage).one().contactos[0]["nombre"] == "Diego Demo"


def test_two_lines_never_get_the_same_number_at_once(sessions) -> None:
    """The second one waits for the first, whoever writes it, and then says whose number it is."""
    with sessions() as a, sessions() as b, ThreadPoolExecutor(1) as hilo:
        a.query(WhatsappPhone).one().numero = None
        a.add(WhatsappPhone(session="Otra", label="Otra", active=True))
        a.commit()
        una, otra = a.query(WhatsappPhone).order_by(WhatsappPhone.id).all()
        la_otra = b.get(WhatsappPhone, otra.id)
        la_otra.label = "Renombrada"  # as `editar`: a change of its own not flushed yet
        escribir_numero(a, una, PROPIO)
        espera = hilo.submit(escribir_numero, b, la_otra, PROPIO)
        with pytest.raises(TimeoutError):
            espera.result(timeout=1)
        a.commit()
        with pytest.raises(LineaError, match="General"):
            espera.result(timeout=10)
        assert la_otra.numero is None
