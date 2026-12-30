"""Owner (30/12): a chat is marked "Listo" by itself only when the customer closes it with something like "gracias",
"ok" or a sticker. When in doubt, not: the whole message must be a closing, never "contains gracias". Invented texts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.whatsapp.closing import asks, is_closing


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
