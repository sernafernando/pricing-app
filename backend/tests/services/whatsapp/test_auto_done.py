"""Owner (30/12): the system marks a chat "Listo" when we had answered and the customer only closed it ("gracias",
"ok", a sticker); one test per rule of whatsapp-listo-automatico-tarea.md. Invented data."""

# ruff: noqa: F811 -- the shared fixture is imported and re-named by the tests that use it

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from app.core.constants import SYSTEM_USERNAME
from app.models.auditoria import Auditoria, TipoAccion
from app.models.crm_clasificacion import CrmClasificacion
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappEnvio, WhatsappFamiliar, WhatsappMessage
from app.services import crm_actividad
from app.services import whatsapp_bandeja as inbox
from app.services.crm_clasificaciones import marcar_cierre
from app.services.whatsapp import auto_done
from app.services.whatsapp.live import Changes
from app.services.whatsapp_accesos import Lector
from tests.routers.test_whatsapp_bandeja import bandeja  # noqa: F401 -- fixture

# Yesterday at noon in Buenos Aires: minutes around it never change day, and what is written "now" comes after.
NOW = (datetime.now(UTC) - timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)
READER = Lector(usuario_id=0, sm_id=None)
_ids = count(1)


@pytest.fixture()
def system(db, active_user) -> Usuario:
    user = db.query(Usuario).filter(Usuario.username == SYSTEM_USERNAME).one_or_none()
    if user is None:
        user = Usuario(username=SYSTEM_USERNAME, nombre="Sistema", rol_id=active_user.rol_id, activo=False)
        db.add(user)
        db.flush()
    return user


@pytest.fixture()
def chat(db, bandeja, system):
    """An empty chat of the shared line."""
    chat = bandeja["suelto"]
    db.query(WhatsappMessage).filter(WhatsappMessage.chat_id == chat.id).delete()
    chat.last_inbound_at = chat.last_outbound_at = chat.last_message_at = None
    return chat


def _write(db, chat, body, minutes_ago: float, *, from_me=False, kind="conversation", **extra) -> WhatsappMessage:
    ts = NOW - timedelta(minutes=minutes_ago)
    stored = ts + timedelta(seconds=2)  # a message always reaches us after it was written
    n = next(_ids)
    message = WhatsappMessage(
        id=700_000 + n,
        waha_id=f"auto-{n}",
        phone_id=chat.phone_id,
        chat_id=chat.id,
        from_me=from_me,
        ts=ts,
        created_at=stored,
        kind=kind,
        body=body,
        has_media=extra.pop("has_media", kind.endswith("stickerMessage")),
        **extra,
    )
    db.add(message)
    side = "last_outbound_at" if from_me else "last_inbound_at"
    setattr(chat, side, ts)
    chat.last_message_at = ts
    db.flush()
    return message


def _review(db, message: WhatsappMessage, *, new=True, edited=False) -> None:
    changes = Changes()
    changes.add(message.chat_id, message.id, new=new)
    auto_done.review(db, changes, edited=edited, now=NOW)


def _mark(db, chat):
    db.expire_all()
    return db.query(CrmClasificacion).filter(CrmClasificacion.whatsapp_chat_id == chat.id).one_or_none()


def _shown(db, chat) -> str | None:
    """The mark the inbox shows on the chat, by its own rule."""
    [row] = inbox._chats(db, [inbox.C.id == chat.id], READER, NOW)
    return row.cierre


def _closed_by_system(db, chat, system) -> bool:
    mark = _mark(db, chat)
    by_system = mark is not None and (mark.tipo, mark.clasificado_por) == ("no_correspondia", system.id)
    [row] = inbox._chats(db, [inbox.C.id == chat.id], READER, NOW)
    assert (row.cierre, row.closed_by_system) == ("no_correspondia" if by_system else None, by_system)
    return by_system


def test_thanks_after_our_answer_is_marked_by_the_system_and_audited(db, chat, system):
    _write(db, chat, "Sale $10", 10, from_me=True)
    _review(db, _write(db, chat, "Muchas gracias!", 5))
    assert _closed_by_system(db, chat, system)
    mark = _mark(db, chat)
    assert mark.fecha == crm_actividad.dia_de(NOW - timedelta(minutes=5))
    audit = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_CHAT_CIERRE).one()
    assert (audit.usuario_id, audit.entidad_id, audit.valores_nuevos["tipo"]) == (system.id, chat.id, "no_correspondia")


def test_a_sticker_is_marked(db, chat, system):
    _write(db, chat, "Listo, despachado", 10, from_me=True)
    _review(db, _write(db, chat, None, 5, kind="stickerMessage"))
    assert _closed_by_system(db, chat, system)


def test_a_chat_we_never_answered_is_not_marked(db, chat, system):
    _review(db, _write(db, chat, "gracias", 5))
    assert _mark(db, chat) is None


def test_every_message_since_our_answer_counts(db, chat, system):
    _write(db, chat, "Hola", 10, from_me=True)
    _write(db, chat, "quiero 2", 6)
    _review(db, _write(db, chat, "gracias", 5))
    assert _mark(db, chat) is None


def test_ok_thanks_and_a_sticker_are_marked(db, chat, system):
    _write(db, chat, "¿tenés stock?", 12)  # before our answer: it does not count
    _write(db, chat, "Sí, sale mañana", 10, from_me=True)
    _write(db, chat, "ok", 6)
    _write(db, chat, "gracias", 5)
    _review(db, _write(db, chat, None, 4, kind="stickerMessage"))
    assert _closed_by_system(db, chat, system)


@pytest.mark.parametrize("closing", [("dale", "conversation"), (None, "stickerMessage")])
@pytest.mark.parametrize("ours", [["¿Te lo reservo?"], ["¿Te lo reservo?", "Sale $10"], ["decime si te lo reservo"]])
def test_an_answer_to_our_question_is_not_marked(db, chat, system, ours, closing):
    """ "¿te lo reservo?" -> "dale" confirms a purchase, also with one more message of ours right after the question."""
    _write(db, chat, "hola", 20)
    for i, text in enumerate(ours):
        _write(db, chat, text, 10 - i, from_me=True)
    _review(db, _write(db, chat, closing[0], 5, kind=closing[1]))
    assert _mark(db, chat) is None


@pytest.mark.parametrize("closing", [("dale, gracias", "conversation"), (None, "stickerMessage")])
@pytest.mark.parametrize("ours", [["Dejame averiguar y te aviso"], ["Te confirmo en un rato", "Que tengas buen día"]])
def test_after_a_promise_of_ours_it_stays_pending(db, chat, system, ours, closing):
    """Owner 30/12: "dejalo en sin responder". We still owe the answer."""
    _write(db, chat, "¿tenés stock?", 20)
    for i, text in enumerate(ours):
        _write(db, chat, text, 10 - i, from_me=True)
    _review(db, _write(db, chat, closing[0], 5, kind=closing[1]))
    assert _mark(db, chat) is None


def test_a_promise_the_customer_already_answered_does_not_stop_the_next_closing(db, chat, system):
    _write(db, chat, "Dejame averiguar y te aviso", 20, from_me=True)
    _review(db, _write(db, chat, "dale", 15))
    assert _mark(db, chat) is None
    _write(db, chat, "Sí, hay stock: sale $10", 10, from_me=True)
    _review(db, _write(db, chat, "gracias", 5))
    assert _closed_by_system(db, chat, system)


@pytest.mark.parametrize(
    "ours",
    [
        {"kind": "audioMessage"},
        {"kind": "videoMessage"},
        {"kind": "ptvMessage"},
        {"kind": "viewOnceMessage", "media_mimetype": "audio/ogg; codecs=opus"},
    ],
)
@pytest.mark.parametrize("then", [[], ["Sale $10"]])
def test_after_an_audio_or_a_video_of_ours_without_text_it_is_not_marked(db, chat, system, ours, then):
    """Nobody can tell whether it asked something: in doubt the chat stays pending."""
    _write(db, chat, "hola", 20)
    _write(db, chat, None, 10, from_me=True, has_media=True, **ours)
    for text in then:
        _write(db, chat, text, 9, from_me=True)
    _review(db, _write(db, chat, "dale", 5))
    assert _mark(db, chat) is None


@pytest.mark.parametrize(
    "ours", [("videoMessage", "Así queda instalado"), ("imageMessage", None), ("documentMessage", None)]
)
def test_after_a_video_with_text_a_photo_or_a_file_of_ours_it_is_marked(db, chat, system, ours):
    _write(db, chat, ours[1], 10, from_me=True, kind=ours[0], has_media=True)
    _review(db, _write(db, chat, "gracias", 5))
    assert _closed_by_system(db, chat, system)


def test_a_question_the_customer_already_answered_does_not_stop_it(db, chat, system):
    _write(db, chat, "¿Te lo reservo?", 20, from_me=True)
    _write(db, chat, "Sí, 2", 15)
    _write(db, chat, "Reservado", 10, from_me=True)
    _review(db, _write(db, chat, "gracias", 5))
    assert _closed_by_system(db, chat, system)


def test_the_customer_writes_again_and_the_mark_goes(db, chat, system):
    """Also when the new message was written in the same second as the closing: it is not hidden behind the mark."""
    _write(db, chat, "Sale $10", 10, from_me=True)
    _review(db, _write(db, chat, "gracias", 5))
    assert _closed_by_system(db, chat, system)
    _review(db, _write(db, chat, "¿y el envío?", 5))
    assert _mark(db, chat) is None
    moves = [
        (a.valores_anteriores["tipo"], a.valores_nuevos["tipo"], a.usuario_id)
        for a in db.query(Auditoria).order_by(Auditoria.id)
        if a.tipo_accion == TipoAccion.WHATSAPP_CHAT_CIERRE
    ]
    assert moves == [(None, "no_correspondia", system.id), ("no_correspondia", None, system.id)]


def test_one_more_closing_keeps_it_closed(db, chat, system):
    _write(db, chat, "Sale $10", 10, from_me=True)
    _review(db, _write(db, chat, "ok", 5))
    _review(db, _write(db, chat, "gracias", 4))
    assert _closed_by_system(db, chat, system)
    assert db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_CHAT_CIERRE).count() == 1


def test_an_edit_that_adds_a_question_takes_the_mark_off(db, chat, system):
    _write(db, chat, "Sale $10", 10, from_me=True)
    message = _write(db, chat, "gracias", 5)
    _review(db, message)
    message.body = "gracias, ¿y el envío?"
    db.flush()
    _review(db, message, new=False)  # a tick: it reads nothing
    assert _closed_by_system(db, chat, system)
    _review(db, message, new=False, edited=True)
    assert _mark(db, chat) is None


def test_an_edit_whose_review_fails_once_still_takes_the_mark_off(db, chat, system, monkeypatch):
    """No later message reopens it, and the poll does not see edits: it is tried again on the spot."""
    _write(db, chat, "Sale $10", 10, from_me=True)
    message = _write(db, chat, "gracias", 5)
    _review(db, message)
    message.body = "gracias, ¿y el envío?"
    db.commit()
    real, calls = auto_done._review_chat, []

    def fails_once(*args):
        calls.append(args)
        if len(calls) == 1:
            raise ValueError("connection lost")
        real(*args)

    monkeypatch.setattr(auto_done, "_review_chat", fails_once)
    _review(db, message, new=False, edited=True)
    assert len(calls) == 2 and _mark(db, chat) is None


def test_an_edit_or_a_tick_never_marks(db, chat, system):
    _write(db, chat, "Sale $10", 10, from_me=True)
    message = _write(db, chat, "gracias", 5)
    _review(db, message, new=False)
    _review(db, message, new=False, edited=True)
    assert _mark(db, chat) is None


def test_undone_by_a_person_it_is_not_marked_again_until_we_write(db, chat, system, active_user):
    _write(db, chat, "Sale $10", 10, from_me=True)
    message = _write(db, chat, "gracias", 5)
    _review(db, message)
    marcar_cierre(db, chat, active_user.id, None)
    _review(db, message)  # the same message told again
    _review(db, _write(db, chat, "ok", 4))  # and one more closing of the same turn
    assert _mark(db, chat) is None
    db.query(Auditoria).update({Auditoria.fecha: (NOW - timedelta(minutes=3)).replace(tzinfo=None)})
    _write(db, chat, "Te esperamos", 2, from_me=True)
    _review(db, _write(db, chat, "gracias", 1))
    assert _closed_by_system(db, chat, system)


def test_a_mark_of_a_person_that_stands_is_never_touched(db, chat, system, active_user):
    _write(db, chat, "Sale $10", 10, from_me=True)
    message = _write(db, chat, "gracias", 5)
    marcar_cierre(db, chat, active_user.id, "contactado_mail")
    _review(db, message)
    mark = _mark(db, chat)
    assert (mark.tipo, mark.clasificado_por) == ("contactado_mail", active_user.id)
    [row] = inbox._chats(db, [inbox.C.id == chat.id], READER, NOW)
    assert (row.cierre, row.closed_by_system) == ("contactado_mail", False)


def test_a_persons_mark_the_customer_reopened_gives_way_and_stays_in_the_audit(db, chat, system, active_user):
    """Someone marks it with our message last; the customer answers "gracias" the same day."""
    _write(db, chat, "hola", 20)
    _write(db, chat, "Sale $10", 10, from_me=True)
    marcar_cierre(db, chat, active_user.id, "contactado_mail")
    _mark(db, chat).clasificado_at = NOW - timedelta(minutes=9)
    db.flush()
    _review(db, _write(db, chat, "¿y el envío?", 6))  # not a closing: the person's row is left as it was
    assert _mark(db, chat).clasificado_por == active_user.id and _shown(db, chat) is None
    _write(db, chat, "Gratis", 5, from_me=True)
    thanks = _write(db, chat, "gracias", 4)
    _review(db, thanks, new=False, edited=True)  # an edit never marks
    assert _mark(db, chat).clasificado_por == active_user.id
    _review(db, thanks)
    assert _closed_by_system(db, chat, system)
    assert _mark(db, chat).usuario_id == system.id
    audit = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.WHATSAPP_CHAT_CIERRE).order_by(Auditoria.id)
    assert [(a.usuario_id, a.valores_nuevos["tipo"]) for a in audit] == [
        (active_user.id, "contactado_mail"),
        (system.id, "no_correspondia"),
    ]


def test_a_class_of_mi_dia_is_never_overwritten(db, chat, system, active_user):
    _write(db, chat, "Sale $10", 10, from_me=True)
    message = _write(db, chat, "gracias", 5)
    db.add(
        CrmClasificacion(
            usuario_id=active_user.id,
            fecha=crm_actividad.dia_de(NOW - timedelta(minutes=5)),
            origen="whatsapp",
            whatsapp_chat_id=chat.id,
            tipo="cotizacion",
            clasificado_por=active_user.id,
            clasificado_at=NOW,
        )
    )
    db.flush()
    _review(db, message)
    assert _mark(db, chat).tipo == "cotizacion"


@pytest.mark.parametrize("key", ["interno", "descartado", "grupo", "familiar"])
def test_internos_discarded_groups_and_familiares_are_left_alone(db, bandeja, system, key):
    chat = bandeja["suelto" if key in ("familiar", "grupo") else key]
    if key == "familiar":
        db.add(WhatsappFamiliar(phone_id=chat.phone_id, numero=chat.peer_phone))
    if key == "grupo":
        chat.is_group = True
    _write(db, chat, "Sale $10", 10, from_me=True)
    if key == "descartado":
        chat.link_status_at = NOW  # discarded after the last message: it did not write again
    _review(db, _write(db, chat, "gracias", 5))
    assert _mark(db, chat) is None


def test_an_old_message_loaded_now_is_not_marked(db, chat, system):
    """A line linked today brings its old messages: only fresh ones are marked."""
    _write(db, chat, "Sale $10", 60 * 24 * 3 + 10, from_me=True)
    _review(db, _write(db, chat, "gracias", 60 * 24 * 3))
    assert _mark(db, chat) is None


def test_a_failure_is_logged_and_never_reaches_the_caller(db, chat, system, monkeypatch, caplog):
    _write(db, chat, "Sale $10", 10, from_me=True)
    message = _write(db, chat, "gracias", 5)
    db.commit()

    def broken(*args, **kwargs):
        raise ValueError("texto del cliente")

    monkeypatch.setattr(auto_done, "_review_chat", broken)
    _review(db, message)
    assert db.get(WhatsappMessage, message.id) is not None
    assert "ValueError" in caplog.text and "texto del cliente" not in caplog.text


@pytest.mark.parametrize("ours_after", [False, True])
def test_never_when_our_last_answer_to_a_lent_chat_left_by_another_line(db, chat, active_user, ours_after):
    """That answer (maybe a question) is not among this chat's messages; one of its own since then counts again."""
    _write(db, chat, "Sale $10", 10, from_me=True)
    sent = WhatsappEnvio(
        client_id="by-another-line",
        usuario_id=active_user.id,
        chat_id=chat.id,
        via_phone_id=chat.phone_id,
        texto="¿Te lo reservo?",
        estado="enviado",
        created_at=NOW - timedelta(minutes=8),
    )
    db.add(sent)
    db.flush()
    if ours_after:
        _write(db, chat, "Reservado", 6, from_me=True)
    _review(db, _write(db, chat, "dale", 5))
    assert (_mark(db, chat) is not None) is ours_after
