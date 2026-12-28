"""Reading a contact card (vCard) as WhatsApp sends it: the name and the phones. Invented people."""

from __future__ import annotations

import pytest

from app.services.whatsapp.messages import map_message
from app.services.whatsapp.tarjetas import MAX_TARJETAS, leer_vcard
from tests.services.whatsapp import waha_payloads as p


def _vcard(*lineas: str, fin: str = "\n") -> str:
    return fin.join(["BEGIN:VCARD", "VERSION:3.0", *lineas, "END:VCARD"])


@pytest.mark.parametrize("fin", ["\n", "\r\n"])
def test_the_whatsapp_number_wins_over_how_it_was_written(fin) -> None:
    v = _vcard("N:Demo;Diego;;;", "FN:Diego Demo", "TEL;type=CELL;waid=5491100000355:+54 9 11 0000-0355", fin=fin)
    assert leer_vcard(v) == {"nombre": "Diego Demo", "telefonos": ["5491100000355"]}


def test_a_phone_without_whatsapp_stays_as_written_and_groups_are_read() -> None:
    v = _vcard("FN:Taller Demo", "item1.TEL:011 0000-0400", "item1.X-ABLabel:Trabajo", "item2.TEL;waid=5491100000401:x")
    assert leer_vcard(v) == {"nombre": "Taller Demo", "telefonos": ["011 0000-0400", "5491100000401"]}


def test_escapes_and_folded_lines() -> None:
    v = _vcard("FN:Demo\\, Compras\\; Ven", " tas", "TEL:0800")
    assert leer_vcard(v)["nombre"] == "Demo, Compras; Ventas"


@pytest.mark.parametrize(
    "lineas,mostrado,nombre",
    [
        (["N:Demo;Diego;;Sr.;"], None, "Sr. Diego Demo"),
        (["TEL:0800"], "Diego", "Diego"),
        (["FN:", "TEL:0800"], None, None),
    ],
)
def test_without_a_full_name(lineas, mostrado, nombre) -> None:
    assert leer_vcard(_vcard(*lineas), mostrado)["nombre"] == nombre


@pytest.mark.parametrize("v", [None, 7, "", "cualquier cosa"])
def test_what_is_not_a_card_is_empty_and_never_fails(v) -> None:
    assert leer_vcard(v) == {"nombre": None, "telefonos": []}


def test_nothing_in_a_card_grows_without_limit() -> None:
    v = _vcard("FN:" + "x" * 5000, *[f"TEL:{i:010d}" for i in range(50)], "TEL:" + "9" * 500)
    leido = leer_vcard(v)
    assert len(leido["nombre"]) == 200 and len(leido["telefonos"]) == 10
    assert all(len(t) <= 40 for t in leido["telefonos"])


def _mensaje(kind: str, proto: dict, vcards) -> dict:
    raw = p.message("3EB0C1", kind=kind, text_len=0)
    raw["_data"]["Message"][kind], raw["vCards"] = proto, vcards
    return raw


def test_a_single_card_is_mapped() -> None:
    v = _vcard("FN:Diego Demo", "TEL;waid=5491100000355:x")
    m = map_message(_mensaje("contactMessage", {"displayName": "Diego", "vcard": v}, [v]), {})
    assert m.contactos == [{"nombre": "Diego Demo", "telefonos": ["5491100000355"]}]


def test_several_cards_are_mapped_and_a_name_missing_in_one_comes_from_whatsapp() -> None:
    a, b = _vcard("FN:Ana Demo", "TEL:0800"), _vcard("TEL:0810")
    proto = {"contacts": [{"displayName": "Ana", "vcard": a}, {"displayName": "Beto Demo", "vcard": b}]}
    m = map_message(_mensaje("contactsArrayMessage", proto, [a, b]), {})
    assert [c["nombre"] for c in m.contactos] == ["Ana Demo", "Beto Demo"]


def test_the_cards_are_read_from_the_message_when_waha_lists_none() -> None:
    m = map_message(_mensaje("contactMessage", {"vcard": _vcard("FN:Diego Demo")}, None), {})
    assert m.contactos == [{"nombre": "Diego Demo", "telefonos": []}]


def test_any_other_message_has_no_cards_and_a_huge_list_is_cut() -> None:
    assert map_message(p.message("3EB0C2"), {}).contactos is None
    muchas = [_vcard(f"FN:Demo {i}") for i in range(MAX_TARJETAS + 5)]
    m = map_message(_mensaje("contactsArrayMessage", {"contacts": []}, muchas), {})
    assert len(m.contactos) == MAX_TARJETAS


def test_the_card_of_a_business_as_captured() -> None:
    """The structure of a stored one (28/12), values replaced."""
    v = (
        "BEGIN:VCARD\nVERSION:3.0\nN:;Nombre Demo;;;\nFN:Nombre Demo\nTEL;type=CELL;waid=5491100000001:+54 9 11 0000-0001\n"
        "X-WA-BIZ-NAME:Nombre Demo\nX-WA-BIZ-AUTOMATED-TYPE:x\nEND:VCARD"
    )
    raw = _mensaje("contactMessage", {"displayName": "Nombre Demo", "vcard": v}, [v])
    m = map_message(raw, {})
    assert (m.kind, m.body, m.has_media) == ("contactMessage", None, False)
    assert m.contactos == [{"nombre": "Nombre Demo", "telefonos": ["5491100000001"]}]


def test_what_the_database_refuses_is_dropped() -> None:
    """A NUL or half a surrogate pair cannot be stored: one such card would stop its whole page of messages."""
    v = _vcard("FN:Die\x00go \ud83d Demo", "TEL:0800\x00 1", "TEL;waid=549\x0011:x")
    assert leer_vcard(v, None) == {"nombre": "Diego Demo", "telefonos": ["0800 1", "54911"]}


@pytest.mark.parametrize("vcard", [None, "", "BEGIN:VCARD\nEND:VCARD"])
def test_a_card_with_nothing_to_read_counts_as_not_read(vcard) -> None:
    """So a later read, with its contact, completes it."""
    assert map_message(_mensaje("contactMessage", {"vcard": vcard}, None), {}).contactos is None
