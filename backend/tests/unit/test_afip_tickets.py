"""WSAA gives ONE ticket per certificate and service: a second login while it is valid is refused
(`coe.alreadyAuthenticated`). The API's workers and the background worker are different processes, so they share the
ticket, encrypted at rest. Every WSAA here is a mock; every credential is invented."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.core.secretos import SecretosNoConfigurados, cifrador_afip
from app.models.afip_ticket import AfipAccessTicket
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.services import afip_service, afip_tickets
from app.services import clientes_condicion_iva as corrector
from app.services.afip_service import AfipService, AfipServiceError, AfipTicketEnUso
from tests.unit.test_afip_wsaa import _login_ticket_response, _wsaa_envelope

WSID = "ws_sr_padron_a13"
TICKET = {"token": "TOKEN-ABC", "sign": "SIGN-XYZ"}
REFUSED = (
    '<?xml version="1.0"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"><soapenv:Body>'
    '<soapenv:Fault><faultcode xmlns:ns1="http://xml.apache.org/axis/">ns1:coe.alreadyAuthenticated</faultcode>'
    "<faultstring>El CEE ya posee un TA valido para el acceso al WSN solicitado</faultstring>"
    "</soapenv:Fault></soapenv:Body></soapenv:Envelope>"
)


class Wsaa:
    """Grants the first login and refuses the next ones while that ticket is valid, as WSAA does."""

    def __init__(self) -> None:
        self.logins = 0
        self.expiration = datetime.now(UTC) + timedelta(hours=12)
        self.granted = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.logins += 1
        if self.granted:
            return httpx.Response(500, text=REFUSED)
        self.granted = True
        return httpx.Response(200, text=_wsaa_envelope(_login_ticket_response(self.expiration)))


@pytest.fixture()
def wsaa(monkeypatch, cert_and_key, db) -> Wsaa:
    fake = Wsaa()
    cert, key = cert_and_key
    monkeypatch.setattr(settings, "AFIP_CUIT", "20000000006")
    monkeypatch.setattr(settings, "AFIP_ENVIRONMENT", "prod")
    monkeypatch.setattr(settings, "AFIP_CERT", cert)
    monkeypatch.setattr(settings, "AFIP_KEY", key)
    monkeypatch.setattr(afip_service, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake)))

    @contextmanager
    def session():
        yield db
        db.flush()

    async def inline(func, *args):
        return func(*args)

    monkeypatch.setattr(afip_tickets, "get_background_db", session)
    monkeypatch.setattr(afip_tickets, "run_in_threadpool", inline)
    monkeypatch.setattr(afip_service, "_TA_EN_USO_WAITS", (0, 0))
    _new_process()
    yield fake
    _new_process()


def _new_process() -> None:
    """Another process starts with nothing in memory."""
    afip_service._ta_cache.clear()
    afip_service._ta_locks.clear()
    afip_service._ta_refused_until.clear()


def _another_private_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def _ask() -> dict[str, str]:
    return asyncio.run(AfipService()._get_ta(WSID))


def test_another_process_uses_the_same_ticket_without_a_login(wsaa) -> None:
    assert _ask() == TICKET
    _new_process()

    assert _ask() == TICKET
    assert wsaa.logins == 1


def test_the_ticket_is_encrypted_at_rest_and_never_logged(wsaa, db, caplog) -> None:
    with caplog.at_level(logging.DEBUG):
        _ask()
        _new_process()
        _ask()

    row = db.query(AfipAccessTicket).one()
    for secret in TICKET.values():
        assert secret.encode() not in bytes(row.ticket_encrypted)
        assert secret not in repr(row)
        assert secret not in caplog.text


def test_a_login_refused_because_another_process_just_won_uses_its_ticket(wsaa, monkeypatch) -> None:
    _ask()
    _new_process()
    real, answers = afip_tickets._read, iter([None])
    # The first look misses: the other process had not saved it yet.
    monkeypatch.setattr(afip_tickets, "_read", lambda *a: next(answers, "real") and real(*a))

    assert _ask() == TICKET
    assert wsaa.logins == 2


def test_a_ticket_about_to_expire_is_still_used_when_arca_refuses_a_new_one(wsaa) -> None:
    wsaa.expiration = datetime.now(UTC) + timedelta(minutes=3)

    assert _ask() == TICKET
    assert _ask() == TICKET  # inside the 5-minute margin: asks for a new one and is refused
    assert wsaa.logins == 2


@pytest.mark.parametrize("change", ["key", "cert", "environment"])
def test_a_ticket_of_another_setup_is_not_used(wsaa, monkeypatch, change) -> None:
    _ask()
    _new_process()
    if change == "key":
        monkeypatch.setattr(settings, "AFIP_KEY", _another_private_key())
    elif change == "environment":
        monkeypatch.setattr(settings, "AFIP_ENVIRONMENT", "dev")
    else:
        original = afip_tickets._cert_id
        monkeypatch.setattr(afip_tickets, "_cert_id", lambda cert: original(cert + "otro"))

    with pytest.raises(AfipTicketEnUso):
        _ask()


def test_the_private_key_opens_the_ticket_however_it_was_loaded(wsaa, monkeypatch) -> None:
    _ask()
    _new_process()
    monkeypatch.setattr(settings, "AFIP_KEY", settings.AFIP_KEY.replace("\n", "\\n"))  # one line, as in an env file

    assert _ask() == TICKET
    assert wsaa.logins == 1


def test_a_key_is_never_derived_from_nothing() -> None:
    with pytest.raises(SecretosNoConfigurados):
        cifrador_afip("")


def test_a_refusal_with_no_shared_ticket_is_try_later(wsaa) -> None:
    wsaa.granted = True  # its owner died before storing it

    with pytest.raises(AfipTicketEnUso) as error:
        _ask()
    assert isinstance(error.value, AfipServiceError)
    assert "más tarde" in error.value.message


def test_a_refusal_is_waited_on_once_a_minute_even_under_steady_queries(wsaa, monkeypatch) -> None:
    looks: list[str] = []
    monkeypatch.setattr(afip_tickets, "_read", lambda *a: looks.append("look"))
    start = time.time()
    wsaa.granted = True

    # Two looks per query, before the login and after the refusal, plus the two waits when it does wait.
    for second, expected in ((0, 4), (30, 2), (61, 4)):
        monkeypatch.setattr(afip_service.time, "time", lambda now=start + second: now)
        looks.clear()
        with pytest.raises(AfipTicketEnUso):
            _ask()
        assert (second, len(looks)) == (second, expected)
    assert wsaa.logins == 3  # WSAA is still asked every time

    wsaa.granted = False  # the orphan ticket expired
    assert _ask() == TICKET


def test_a_ticket_that_could_not_be_shared_is_shared_later(wsaa, monkeypatch, db) -> None:
    session = afip_tickets.get_background_db

    @contextmanager
    def broken():
        raise OperationalError("dato privado", {}, Exception())
        yield

    monkeypatch.setattr(afip_tickets, "get_background_db", broken)
    _ask()
    monkeypatch.setattr(afip_tickets, "get_background_db", session)
    _ask()
    assert db.query(AfipAccessTicket).count() == 0  # not on every call

    afip_service._ta_cache[WSID]["share_again_at"] = 0.0
    assert _ask() == TICKET
    assert db.query(AfipAccessTicket).count() == 1
    assert wsaa.logins == 1


def test_a_database_failure_does_not_stop_the_login(wsaa, monkeypatch, caplog) -> None:
    @contextmanager
    def broken():
        raise OperationalError("dato privado", {}, Exception())
        yield

    monkeypatch.setattr(afip_tickets, "get_background_db", broken)

    assert _ask() == TICKET
    assert "dato privado" not in caplog.text


def test_try_later_leaves_the_customer_of_the_live_corrector_untouched(wsaa, db) -> None:
    db.add(TBFiscalClass(fc_id=3, fc_desc="Responsable Monotributo"))
    db.add(TBCustomer(comp_id=1, cust_id=1, cust_name="Cliente 1", cust_taxnumber="20999999999", tnt_id=1, fc_id=3))
    db.flush()
    wsaa.granted = True  # another process holds the ticket

    result = asyncio.run(corrector.verificar_al_usar(db, 1, fuente=corrector.FUENTE_TN_PEDIDO))

    assert result == corrector.ERROR_ARCA
    assert corrector.candidatos(db, [1])[1].verificada_el is None  # asked again on the next use
    assert corrector.condicion_iva_efectiva(db, [1]) == {1: "Responsable Monotributo"}
