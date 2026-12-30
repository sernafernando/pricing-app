"""Owner (30/12): a chat is marked "Listo" by itself only when the customer closes it with something like "gracias",
"ok" or a sticker. When in doubt, not: the whole message must be a closing, never "contains gracias". Invented texts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.whatsapp.closing import asks, is_closing, promises


def _message(body: str | None = None, kind: str = "conversation", **extra) -> SimpleNamespace:
    fields = {"has_media": False, "contactos": None, "revoked_at": None, "reply_to_body": None, **extra}
    return SimpleNamespace(body=body, kind=kind, **fields)


@pytest.mark.parametrize(
    "body",
    [
        "gracias",
        "Gracias!!",
        "GRACIAS.",
        "graciasss",
        "Muchas gracias 🙏🏽",
        "Muchísimas gracias",
        "ok",
        "Okkk",
        "okey",
        "dale",
        "Perfecto, gracias",
        "ok dale, muchas gracias!",
        "buenísimo\ngracias",
        "👍",
        "👍🏻👍🏻",
        "❤️",
        "🙏 😊",
    ],
)
def test_a_closing(body: str) -> None:
    assert is_closing(_message(body)) is True


@pytest.mark.parametrize(
    "body",
    [
        "gracias, ¿y cuánto sale el envío?",
        "ok?",
        "gracias quiero 2",
        "gracias por nada",
        "dale, mandame 3",
        "ok 2",
        "no gracias",
        "si",
        "listo",  # it may say "I already paid"
        "😡",
        "👍 5",
        "okupado",
        "...",
        "",
        "   ",
        None,
    ],
)
def test_anything_more_or_in_doubt_is_not(body: str | None) -> None:
    assert is_closing(_message(body)) is False


def test_a_sticker_is_a_closing_with_its_file() -> None:
    assert is_closing(_message(None, "stickerMessage", has_media=True)) is True


def test_a_text_that_quotes_another_message_is_a_closing_too() -> None:
    assert is_closing(_message("gracias", "extendedTextMessage", reply_to_body="Sale mañana")) is True


@pytest.mark.parametrize("kind", ["conversation", "stickerMessage"])
def test_an_answer_to_a_quoted_question_is_not(kind: str) -> None:
    """Quoting "¿te lo reservo?" with "dale" confirms a purchase, however long ago it was asked."""
    assert is_closing(_message("dale", kind, reply_to_body="¿te lo reservo?")) is False


@pytest.mark.parametrize("kind", ["imageMessage", "audioMessage", "documentMessage", "locationMessage", None])
def test_a_photo_an_audio_or_an_unknown_kind_is_not(kind: str | None) -> None:
    assert is_closing(_message("gracias", kind, has_media=kind is not None)) is False


def test_a_deleted_message_is_not() -> None:
    assert is_closing(_message("gracias", revoked_at="2026-12-30")) is False


def test_asks() -> None:
    assert asks("¿Te lo reservo?") and asks("te lo reservo?") and asks("¿Te lo reservo")
    assert not asks("Sale $10") and not asks(None)


@pytest.mark.parametrize(
    "ours",
    [
        "decime si te lo reservo",
        "Decime si querés que lo separe.",
        "Tengo dos, DECIME CUÁL preferís",
        "decinos cuántos necesitás",
        "Me decís si te sirve",
        "dígame si lo factura a la empresa",
        "Cuando puedas confirmame si lo pasás a buscar",
        "avisame\nY decime  si te lo mando",
        "Avisame si lo querés",
        "Avisame cuál preferís",
        "Me avisás si lo querés",
        "Me confirmás si lo retirás",
        "Confirmame la dirección",
        "Pasame tu DNI",
        "Me pasás el CUIT",
        "Mandame una foto de la etiqueta",
    ],
)
def test_we_also_ask_without_a_question_sign(ours) -> None:
    """Owner 30/12: "decime si..." is a question of ours."""
    assert asks(ours)


@pytest.mark.parametrize(
    "ours",
    [
        "Sale $10",
        "Como me dijiste, si llueve no sale",
        "Cualquier duda decime",
        "Cualquier cosa avisame",
        "te confirmo si hay",
    ],
)
def test_what_only_resembles_it_asks_nothing(ours) -> None:
    assert not asks(ours)


@pytest.mark.parametrize(
    "ours",
    [
        "Dejame averiguar y te aviso",
        "Déjame consultarlo con el depósito",
        "Ahí averiguo",
        "Lo consulto y te digo",
        "Te aviso apenas llegue",
        "te confirmo a la tarde",
        "Le confirmamos mañana",
        "Me fijo y te escribo",
        "Estoy chequeando el stock",
        "Voy a preguntar",
        "Tengo que verificarlo",
        "En breve le respondemos",
        "En un rato te paso el precio",
        "Ya te mando la cotización",
        "Te lo paso cuando lo tenga",
        "Dame un minuto",
        "Esperame que lo veo",
        "A la brevedad te contactamos",
        "Mañana te paso el presupuesto",
        "Te llamo mañana",
        "Lo veo y te digo",
        "Lo estoy viendo",
        "Dame 5 minutos",
        "Aguardá un momento",
        "Esperá un minuto",
        "Te mantengo al tanto",
    ],
)
def test_a_text_of_ours_that_promises_an_answer(ours) -> None:
    assert promises(ours)


@pytest.mark.parametrize(
    "ours",
    [
        None,
        "",
        "Sale $10",
        "Sí, hay stock",
        "Sale mañana",
        "Te paso el precio: $10",
        "Te mando la factura",
        "Cualquier cosa avisame",
        "Cualquier duda podés consultar por acá",
        "¡Gracias a vos! Que tengas buen día",
        "El pedido ya fue despachado",
        "Ya está confirmado",
    ],
)
def test_an_answer_of_ours_promises_nothing(ours) -> None:
    assert not promises(ours)


def test_quoting_a_promise_of_ours_is_not_a_closing() -> None:
    assert not is_closing(_message("dale", reply_to_body="Te averiguo y te aviso"))
