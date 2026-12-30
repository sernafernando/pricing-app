"""Owner (2026-12-11): "Contactado por mail" and "Listo (no requiere respuesta)" close an unanswered chat in the
WhatsApp inbox too: the same mark as CRM Mi día (shared), reversible (Deshacer), audited, and the "sin responder"
filter and counters respect it; a new message from the customer reopens the chat. Invented data."""

# ruff: noqa: F811 -- the shared fixtures are imported and re-named by the tests that use them

from datetime import UTC, datetime, timedelta

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.crm_clasificacion import CrmClasificacion
from app.services import whatsapp_bandeja as bandeja_service
from tests.routers.test_whatsapp_bandeja import CHATS, _ids, bandeja, solo_ver, ver  # noqa: F401 -- fixtures

CIERRE = "/api/whatsapp/chats/{}/cierre"


@pytest.fixture()
def responde(ver, rol_ventas, grant_permiso) -> None:
    """Closing a chat is a write: `whatsapp.responder`, like a send."""
    grant_permiso(rol_ventas, "whatsapp.responder")


def _sin_responder(client, headers):
    r = client.get(CHATS, params={"filtro": "sin_responder"}, headers=headers)
    return _ids(r), r.json()["conteos"]["sin_responder"]


def test_contactado_por_mail_takes_the_chat_out_of_sin_responder_until_undone(
    client, db, auth_headers, active_user, bandeja, responde
):
    gbp, suelto = bandeja["gbp"], bandeja["suelto"]
    r = client.put(CIERRE.format(gbp.id), json={"tipo": "contactado_mail"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert (r.json()["cierre"], r.json()["marcado_por"]) == ("contactado_mail", active_user.id)
    assert _sin_responder(client, auth_headers) == ([suelto.id], 1)
    [fila] = [i for i in client.get(CHATS, headers=auth_headers).json()["items"] if i["chat_id"] == gbp.id]
    assert (fila["cierre"], fila["sin_responder_desde"]) == ("contactado_mail", None)
    # The shared mark: the same row Mi día reads, on the day of the customer's last message.
    (clase,) = db.query(CrmClasificacion).all()
    assert (clase.whatsapp_chat_id, clase.tipo, clase.clasificado_por) == (gbp.id, "contactado_mail", active_user.id)
    r = client.put(CIERRE.format(gbp.id), json={"tipo": None}, headers=auth_headers)
    assert (r.status_code, r.json()["cierre"]) == (200, None)
    assert _sin_responder(client, auth_headers) == ([gbp.id, suelto.id], 2)
    auditoria = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_CHAT_CIERRE).all()
    assert [(a.valores_anteriores["tipo"], a.valores_nuevos["tipo"]) for a in auditoria] == [
        (None, "contactado_mail"),
        ("contactado_mail", None),
    ]
    assert {a.usuario_id for a in auditoria} == {active_user.id}


def test_listo_closes_it_and_a_new_customer_message_reopens_it(client, db, auth_headers, bandeja, responde):
    gbp = bandeja["gbp"]
    assert client.put(CIERRE.format(gbp.id), json={"tipo": "no_correspondia"}, headers=auth_headers).status_code == 200
    assert gbp.id not in _sin_responder(client, auth_headers)[0]
    clase = db.query(CrmClasificacion).one()
    gbp.last_inbound_at = clase.clasificado_at + timedelta(minutes=1)  # the customer wrote again after the mark
    gbp.last_message_at = gbp.last_inbound_at
    db.flush()
    gbp.last_inbound_at -= timedelta(hours=2)  # ...and that message is already over an hour old
    clase.clasificado_at = gbp.last_inbound_at - timedelta(minutes=1)
    db.flush()
    assert gbp.id in _sin_responder(client, auth_headers)[0]


def test_an_answered_chat_is_not_closed(client, db, auth_headers, bandeja, responde):
    gbp = bandeja["gbp"]
    gbp.last_outbound_at = gbp.last_inbound_at + timedelta(minutes=5)
    db.flush()
    r = client.put(CIERRE.format(gbp.id), json={"tipo": "contactado_mail"}, headers=auth_headers)
    assert r.status_code == 422
    assert db.query(CrmClasificacion).count() == 0


def test_a_chat_read_on_another_sellers_line_is_not_closed(client, db, auth_headers, bandeja, responde):
    """Reading every line (or a read-only grant) never lets anyone close a chat on another seller's own line."""
    r = client.put(CIERRE.format(bandeja["de_beto"].id), json={"tipo": "contactado_mail"}, headers=auth_headers)
    assert r.status_code == 403
    assert db.query(CrmClasificacion).count() == 0


def test_only_a_chat_the_user_reads_is_closed(client, db, auth_headers, bandeja, solo_ver, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "whatsapp.responder")
    # `de_beto` is on Beto's own line, which plain whatsapp.ver does not read.
    for chat_id in (bandeja["de_beto"].id, 999999):
        r = client.put(CIERRE.format(chat_id), json={"tipo": "contactado_mail"}, headers=auth_headers)
        assert r.status_code == 404, chat_id
    assert client.put(CIERRE.format(bandeja["gbp"].id), json={"tipo": "otro"}, headers=auth_headers).status_code == 422
    assert db.query(CrmClasificacion).count() == 0


def test_needs_whatsapp_responder_reading_is_not_enough(client, db, auth_headers, bandeja, ver):
    r = client.put(CIERRE.format(bandeja["gbp"].id), json={"tipo": "contactado_mail"}, headers=auth_headers)
    assert r.status_code == 403
    assert db.query(CrmClasificacion).count() == 0


def test_a_past_day_marked_from_mi_dia_never_closes_a_newer_message(
    client, db, auth_headers, active_user, bandeja, ver
):
    """GGA: the customer wrote on day 8 and again on day 10; a "Contactado por mail" on day 8 (set on day 10 from
    Mi día) leaves the day-10 message "sin responder"."""
    gbp = bandeja["gbp"]
    db.add(
        CrmClasificacion(
            usuario_id=active_user.id,
            fecha=(gbp.last_inbound_at - timedelta(days=2)).date(),
            origen="whatsapp",
            whatsapp_chat_id=gbp.id,
            tipo="contactado_mail",
            clasificado_por=active_user.id,
            clasificado_at=datetime.now(UTC),
        )
    )
    db.flush()
    assert gbp.id in _sin_responder(client, auth_headers)[0]


def _row(client, headers, chat):
    return next(i for i in client.get(CHATS, headers=headers).json()["items"] if i["chat_id"] == chat.id)


def _wrote(db, chat, ago: timedelta):
    chat.last_inbound_at = chat.last_message_at = datetime.now(UTC) - ago
    db.flush()


def test_the_buttons_do_not_wait_an_hour_and_the_marked_chat_never_waits(
    client, db, auth_headers, bandeja, responde, monkeypatch
):
    """Owner (30/12): the last message is the customer's and it cannot be marked. It can, from the first minute; "sin
    responder" keeps its hour, and a chat marked before it does not enter when the hour passes."""
    gbp = bandeja["gbp"]
    _wrote(db, gbp, timedelta(minutes=5))
    row = _row(client, auth_headers, gbp)
    assert (row["cerrable"], row["sin_responder_desde"], row["cierre"]) == (True, None, None)
    assert gbp.id not in _sin_responder(client, auth_headers)[0]
    assert client.put(CIERRE.format(gbp.id), json={"tipo": "no_correspondia"}, headers=auth_headers).status_code == 200
    row = _row(client, auth_headers, gbp)
    assert (row["cerrable"], row["cierre"]) == (False, "no_correspondia")
    assert client.get(f"{CHATS}/{gbp.id}", headers=auth_headers).json()["chat"]["cerrable"] is False
    monkeypatch.setattr(bandeja_service, "SIN_RESPONDER", timedelta(0))  # the hour passes
    ids, count = _sin_responder(client, auth_headers)
    assert gbp.id not in ids and count == len(ids)
    # The customer writes again: open, and waiting once its own hour passes.
    clase = db.query(CrmClasificacion).one()
    clase.clasificado_at = gbp.last_inbound_at - timedelta(seconds=1)
    db.flush()
    row = _row(client, auth_headers, gbp)
    assert (row["cerrable"], row["cierre"]) == (True, None)
    assert gbp.id in _sin_responder(client, auth_headers)[0]


def test_an_answered_chat_is_not_offered_the_buttons(client, db, auth_headers, bandeja, responde):
    gbp = bandeja["gbp"]
    _wrote(db, gbp, timedelta(minutes=5))
    for answered in (gbp.last_inbound_at, gbp.last_inbound_at + timedelta(minutes=1)):  # the same second counts as ours
        gbp.last_outbound_at = answered
        db.flush()
        assert _row(client, auth_headers, gbp)["cerrable"] is False


def test_an_interno_or_a_discarded_chat_is_not_offered_the_buttons(client, auth_headers, bandeja, responde):
    """As before: neither is ever "sin responder"."""
    for key in ("interno", "descartado"):
        assert _row(client, auth_headers, bandeja[key])["cerrable"] is False, key
    assert _row(client, auth_headers, bandeja["suelto"])["cerrable"] is True
