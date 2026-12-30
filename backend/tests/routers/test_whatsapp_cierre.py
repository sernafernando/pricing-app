"""Owner (2026-12-11): "Contactado por mail" and "Listo (no requiere respuesta)" close an unanswered chat in the
WhatsApp inbox too: the same mark as CRM Mi día (shared), reversible (Deshacer), audited, and the "sin responder"
filter and counters respect it; a new message from the customer reopens the chat. Invented data."""

# ruff: noqa: F811 -- the shared fixtures are imported and re-named by the tests that use them

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.crm_clasificacion import CrmClasificacion
from app.models.whatsapp import WhatsappMessage
from app.services import crm_actividad
from app.services import whatsapp_bandeja as bandeja_service
from app.services.crm_whatsapp_conversaciones import Conversacion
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


@pytest.mark.parametrize("answered_after", [timedelta(0), timedelta(minutes=5), timedelta(days=1)])
def test_an_answered_chat_is_closed_too_and_a_new_customer_message_reopens_it(
    client, db, auth_headers, bandeja, responde, answered_after
):
    """Owner (30/12): "que esté siempre disponible", also when the last message is ours; "si el cliente contesta se
    sale". It was never "sin responder": no count moves."""
    gbp = bandeja["gbp"]
    gbp.last_outbound_at = gbp.last_inbound_at + answered_after
    db.flush()
    before = _sin_responder(client, auth_headers)
    r = client.put(CIERRE.format(gbp.id), json={"tipo": "no_correspondia"}, headers=auth_headers)
    assert (r.status_code, r.json()["cierre"]) == (200, "no_correspondia"), r.text
    assert _row(client, auth_headers, gbp)["cierre"] == "no_correspondia"
    assert _sin_responder(client, auth_headers) == before
    gbp.last_outbound_at = datetime.now(UTC) + timedelta(days=1)  # we write again: the mark stays
    db.flush()
    assert _row(client, auth_headers, gbp)["cierre"] == "no_correspondia"
    gbp.last_inbound_at = gbp.last_outbound_at + timedelta(minutes=1)  # the customer does: it goes
    db.flush()
    assert _row(client, auth_headers, gbp)["cierre"] is None


def test_a_chat_the_customer_never_wrote_in_is_closed_and_undone(client, db, auth_headers, bandeja, responde):
    gbp = bandeja["gbp"]
    gbp.last_outbound_at, gbp.last_inbound_at = gbp.last_inbound_at, None
    db.flush()
    assert client.put(CIERRE.format(gbp.id), json={"tipo": "no_correspondia"}, headers=auth_headers).status_code == 200
    assert _row(client, auth_headers, gbp)["cierre"] == "no_correspondia"
    # On a day the chat has no message of: whatever the customer writes later, Mi día never reads it as closed.
    assert db.query(CrmClasificacion).one().fecha < crm_actividad.dia_de(gbp.created_at)
    assert client.put(CIERRE.format(gbp.id), json={"tipo": None}, headers=auth_headers).status_code == 200
    assert _row(client, auth_headers, gbp)["cierre"] is None
    assert client.put(CIERRE.format(gbp.id), json={"tipo": "no_correspondia"}, headers=auth_headers).status_code == 200
    _wrote(db, gbp, timedelta(minutes=-1))
    assert _row(client, auth_headers, gbp)["cierre"] is None


@pytest.mark.parametrize("tipo", ["no_correspondia", "contactado_mail"])
@pytest.mark.parametrize("customer_wrote", [True, False])
def test_the_mark_of_an_answered_chat_changes_nothing_in_mi_dia(tipo, customer_wrote):
    now = datetime.now(UTC)
    chat = Conversacion(
        usuario_id=1,
        fecha=now.date(),
        whatsapp_chat_id=7,
        cust_id=None,
        nombre="Demo",
        tuvo_respuesta=True,
        primer_entrante=now - timedelta(hours=1) if customer_wrote else None,
        primera_respuesta=now if customer_wrote else None,
    )
    assert crm_actividad.estado_chat(chat, tipo) == crm_actividad.estado_chat(chat, None)


def test_a_chat_classified_in_mi_dia_takes_the_mark_too_and_neither_erases_the_other(
    client, db, auth_headers, active_user, bandeja, responde
):
    """Owner (30/12): "que esté siempre disponible". The class and the mark of a chat's day are two rows."""
    gbp = bandeja["gbp"]
    gbp.last_outbound_at = gbp.last_inbound_at + timedelta(minutes=5)
    day = crm_actividad.dia_de(gbp.last_inbound_at)
    db.add(
        CrmClasificacion(
            usuario_id=active_user.id,
            fecha=day,
            origen="whatsapp",
            whatsapp_chat_id=gbp.id,
            tipo="seguimiento",
            clasificado_por=active_user.id,
        )
    )
    db.flush()

    def stored() -> list[tuple]:
        return sorted((c.fecha, c.tipo) for c in db.query(CrmClasificacion).filter_by(whatsapp_chat_id=gbp.id))

    for tipo in ("no_correspondia", "contactado_mail"):  # set, then changed: still one mark
        r = client.put(CIERRE.format(gbp.id), json={"tipo": tipo}, headers=auth_headers)
        assert (r.status_code, r.json()["cierre"]) == (200, tipo), r.text
        assert _row(client, auth_headers, gbp)["cierre"] == tipo
        assert stored() == sorted([(day, "seguimiento"), (day, tipo)])
    assert client.put(CIERRE.format(gbp.id), json={"tipo": None}, headers=auth_headers).status_code == 200
    assert _row(client, auth_headers, gbp)["cierre"] is None
    assert stored() == [(day, "seguimiento")]


def _message(db, chat, ts, stored_at, **extra) -> WhatsappMessage:
    message = WhatsappMessage(
        waha_id=uuid4().hex,
        phone_id=chat.phone_id,
        chat_id=chat.id,
        ts=ts,
        created_at=stored_at,
        **{"from_me": False, "has_media": False, "body": "Una cosa más", **extra},
    )
    db.add(message)
    db.flush()
    return message


@pytest.mark.parametrize("last", [True, False])
def test_a_customer_message_that_arrives_late_reopens_the_chat(client, db, auth_headers, bandeja, responde, last):
    """menu on #2987: written 3 seconds before the mark, stored after it: nobody saw it, so it is not closed. `last`:
    or it is even older than the last one we had."""
    gbp = bandeja["gbp"]
    assert client.put(CIERRE.format(gbp.id), json={"tipo": "no_correspondia"}, headers=auth_headers).status_code == 200
    clase = db.query(CrmClasificacion).one()
    marked = clase.clasificado_at.replace(tzinfo=UTC)
    clase.fecha = crm_actividad.dia_de(gbp.last_inbound_at)
    waiting = gbp.last_inbound_at
    # What does not reopen it: our own message, one we already had, and old history loaded later.
    _message(db, gbp, waiting, marked + timedelta(seconds=2), from_me=True)
    _message(db, gbp, waiting, marked - timedelta(seconds=2))
    _message(db, gbp, waiting - timedelta(days=30), marked + timedelta(seconds=2))
    assert _row(client, auth_headers, gbp)["cierre"] == "no_correspondia"
    _message(db, gbp, waiting if last else waiting - timedelta(seconds=1), marked + timedelta(seconds=2))
    assert _row(client, auth_headers, gbp)["cierre"] is None
    assert gbp.id in _sin_responder(client, auth_headers)[0]


def test_a_message_the_screen_had_not_shown_refuses_the_mark(client, db, auth_headers, bandeja, responde):
    gbp = bandeja["gbp"]
    now = datetime.now(UTC)
    seen = _message(db, gbp, gbp.last_inbound_at, now)
    ours = _message(db, gbp, now, now, from_me=True)
    unseen = _message(db, gbp, gbp.last_inbound_at, now + timedelta(milliseconds=1))
    body = {"tipo": "no_correspondia"}
    r = client.put(CIERRE.format(gbp.id), json={**body, "ultimo_visto": seen.id}, headers=auth_headers)
    assert r.status_code == 409 and "mensaje nuevo" in r.text
    assert db.query(CrmClasificacion).count() == 0
    db.delete(unseen)  # only our own message is newer
    db.flush()
    assert ours.id > seen.id
    # Old history loaded later has a higher id too, on a page the screen may never load: it is not new.
    old = _message(db, gbp, gbp.last_inbound_at - timedelta(days=30), now)
    assert old.id > seen.id
    r = client.put(CIERRE.format(gbp.id), json={**body, "ultimo_visto": seen.id}, headers=auth_headers)
    assert r.status_code == 200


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


def test_a_chat_marked_before_the_hour_never_waits(client, db, auth_headers, bandeja, responde, monkeypatch):
    """Owner (30/12): the last message is the customer's and it cannot be marked. It can, from the first minute; "sin
    responder" keeps its hour, and a chat marked before it does not enter when the hour passes."""
    gbp = bandeja["gbp"]
    _wrote(db, gbp, timedelta(minutes=5))
    assert gbp.id not in _sin_responder(client, auth_headers)[0]
    assert client.put(CIERRE.format(gbp.id), json={"tipo": "no_correspondia"}, headers=auth_headers).status_code == 200
    assert _row(client, auth_headers, gbp)["cierre"] == "no_correspondia"
    monkeypatch.setattr(bandeja_service, "SIN_RESPONDER", timedelta(0))  # the hour passes
    ids, count = _sin_responder(client, auth_headers)
    assert gbp.id not in ids and count == len(ids)
    # The customer writes again: open, and waiting once its own hour passes.
    clase = db.query(CrmClasificacion).one()
    clase.clasificado_at = gbp.last_inbound_at - timedelta(seconds=1)
    db.flush()
    assert _row(client, auth_headers, gbp)["cierre"] is None
    assert gbp.id in _sin_responder(client, auth_headers)[0]
