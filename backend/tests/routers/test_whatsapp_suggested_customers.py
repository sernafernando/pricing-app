"""`GET /whatsapp/chats/{id}/suggested-customers`: the existing customers a chat's number may be, by its phone or by a
CUIT or DNI written in the chat (owner 03/12: "para sugerir también podemos usar datos del chat, dni o cuit que seguro
le pasaron el dato por ahí"). It only suggests. Every name, number and document here is invented."""

# ruff: noqa: F811 -- the fixtures are imported and used by name

from __future__ import annotations

import pytest

from app.models.cliente_contacto import ClienteContacto
from app.models.tb_customer import TBCustomer
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappPhone
from tests.routers.test_whatsapp_bandeja import AHORA, bandeja, solo_ver, ver  # noqa: F401
from tests.routers.test_whatsapp_crear_cliente import _mensaje, vincular  # noqa: F401

URL = "/api/whatsapp/chats/{}/suggested-customers"
CUIT = "20123456786"


def _cliente(db, cust_id: int, taxnumber: str | None = None, **extra) -> None:
    db.add(TBCustomer(comp_id=1, cust_id=cust_id, cust_name=f"CLIENTE {cust_id}", cust_taxnumber=taxnumber, **extra))
    db.flush()


@pytest.fixture()
def pedir(client, auth_headers):
    def _pedir(chat) -> dict[int, list[tuple[str, str]]]:
        r = client.get(URL.format(chat.id), headers=auth_headers)
        assert r.status_code == 200, r.text
        return {c["cust_id"]: [(p["dato"], p["valor"]) for p in c["por"]] for c in r.json()}

    return _pedir


def test_every_customer_with_the_phone_says_so(client, db, auth_headers, bandeja, ver, vincular):
    # The chat's number is 5491100000004: written another way in GBP, and kept as our own contact.
    _cliente(
        db, 310, "20-12345678-6", cust_cellphone="011 15-0000-0004", cust_address="Calle Falsa 1", cust_city="Moron"
    )
    _cliente(db, 320)
    _cliente(db, 330, cust_phone1="351 000-0004")
    db.add(
        ClienteContacto(
            cust_id=320, tipo="telefono", valor="+5491100000004", valor_normalizado="1100000004", fuente="manual"
        )
    )
    db.flush()

    r = client.get(URL.format(bandeja["suelto"].id), headers=auth_headers)

    por = [{"dato": "TELEFONO", "valor": "1100000004"}]
    assert r.json() == [
        {
            "cust_id": 310,
            "cust_name": "CLIENTE 310",
            "cust_taxnumber": "20-12345678-6",
            "cust_address": "Calle Falsa 1",
            "cust_city": "Moron",
            "por": por,
        },
        {
            "cust_id": 320,
            "cust_name": "CLIENTE 320",
            "cust_taxnumber": None,
            "cust_address": None,
            "cust_city": None,
            "por": por,
        },
    ]


@pytest.mark.parametrize("guardado", ["20123456786", "20-12345678-6"])
def test_by_the_cuit_written_in_the_chat_however_it_is_stored(db, pedir, bandeja, ver, vincular, guardado):
    _cliente(db, 310, guardado)
    _mensaje(db, bandeja["suelto"], "s1", "Hola, mi CUIT es 20-12345678-6")
    assert pedir(bandeja["suelto"]) == {310: [("CUIT", CUIT)]}


@pytest.mark.parametrize("guardado", ["12345678", "12.345.678", "20-12345678-6"])
def test_by_the_dni_written_in_the_chat_also_inside_a_persons_cuit(db, pedir, bandeja, ver, vincular, guardado):
    _cliente(db, 310, guardado)
    _mensaje(db, bandeja["suelto"], "s1", "DNI 12.345.678")
    assert pedir(bandeja["suelto"]) == {310: [("DNI", "12345678")]}


def test_a_cuit_in_the_chat_finds_the_customer_kept_by_dni(db, pedir, bandeja, ver, vincular):
    _cliente(db, 310, "12345678")
    _mensaje(db, bandeja["suelto"], "s1", "20-12345678-6")
    assert pedir(bandeja["suelto"]) == {310: [("DNI", "12345678")]}


@pytest.mark.parametrize(
    "escrito,guardado",
    [
        ("DNI 12.345.678", "30-12345678-1"),  # a company's CUIT holds no DNI
        ("CUIT 20-12345678-6", "27-12345678-0"),  # another taxpayer
        ("CUIT 20-12345678-6 y DNI 28.999.888", "27-12345678-0"),
        ("DNI 12.345.678", "12345679"),
    ],
)
def test_a_doubtful_document_is_no_suggestion(db, pedir, bandeja, ver, vincular, escrito, guardado):
    _cliente(db, 310, guardado)
    _mensaje(db, bandeja["suelto"], "s1", escrito)
    assert pedir(bandeja["suelto"]) == {}


@pytest.mark.parametrize("extra", [{"from_me": True}, {"revoked_at": AHORA}])
def test_ours_and_deleted_messages_suggest_nothing(db, pedir, bandeja, ver, vincular, extra):
    _cliente(db, 310, CUIT)
    _mensaje(db, bandeja["suelto"], "s1", "CUIT 20-12345678-6", **extra)
    assert pedir(bandeja["suelto"]) == {}


def test_all_the_matches_show_the_one_with_more_data_first(client, db, auth_headers, pedir, bandeja, ver, vincular):
    _cliente(db, 310, "28999888")
    _cliente(db, 320, CUIT, cust_phone1="1100000004")
    for i in range(330, 335):  # five customers with the same DNI: none is left out
        _cliente(db, i, "30111222")
    _mensaje(db, bandeja["suelto"], "s1", "CUIT 20-12345678-6, DNI 28.999.888")
    _mensaje(db, bandeja["suelto"], "s2", "DNI 30.111.222")

    assert pedir(bandeja["suelto"]) == {
        320: [("TELEFONO", "1100000004"), ("CUIT", CUIT)],
        310: [("DNI", "28999888")],
        **{i: [("DNI", "30111222")] for i in range(330, 335)},
    }
    r = client.get(URL.format(bandeja["suelto"].id), headers=auth_headers)
    assert [c["cust_id"] for c in r.json()] == [320, 310, 330, 331, 332, 333, 334]


def test_it_links_nothing(db, pedir, bandeja, ver, vincular):
    _cliente(db, 310, cust_phone1="1100000004")
    assert list(pedir(bandeja["suelto"])) == [310]
    db.expire_all()
    fila = db.get(WhatsappChat, bandeja["suelto"].id)
    assert (fila.cust_id, fila.link_status) == (None, "pendiente")


class TestWhoReadsTheChat:
    """A document of a chat is told only to who may read that chat; the phone is the number itself."""

    @pytest.fixture()
    def escena(self, db, bandeja):
        chat = bandeja["de_beto"]  # 5491100000003, on Beto's own line
        _cliente(db, 310, cust_phone1="1100000003")
        _cliente(db, 320, CUIT)
        _mensaje(db, chat, "s1", "CUIT 20-12345678-6")
        return chat

    def test_without_whatsapp_ver_only_the_phone(self, pedir, escena, vincular):
        assert list(pedir(escena)) == [310]

    def test_on_a_line_he_does_not_read_only_the_phone(self, pedir, escena, solo_ver, vincular):
        assert list(pedir(escena)) == [310]

    def test_who_reads_the_line_gets_both(self, pedir, escena, ver, vincular):
        assert sorted(pedir(escena)) == [310, 320]

    def test_the_same_numbers_chat_on_a_line_he_reads_counts(self, db, pedir, bandeja, escena, solo_ver, vincular):
        general = WhatsappChat(
            phone_id=bandeja["suelto"].phone_id,
            chat_key=escena.peer_phone,
            jid=f"{escena.peer_phone}@c.us",
            peer_phone=escena.peer_phone,
            is_group=False,
            last_message_at=AHORA,
            last_inbound_at=AHORA,
        )
        db.add(general)
        db.flush()
        _cliente(db, 330, "28999888")
        _mensaje(db, general, "s2", "DNI 28.999.888")
        assert sorted(pedir(escena)) == [310, 330]

    @pytest.mark.parametrize("own,status", [(True, 200), (False, 404)])
    def test_a_familiar_chat_suggests_nothing(
        self, client, db, auth_headers, active_user, escena, ver, vincular, own, status
    ):
        """Nothing for its owner (it is never linked) and unknown to the others, even who reads every line."""
        owner = active_user.id if own else None
        db.get(WhatsappPhone, escena.phone_id).owner_usuario_id = owner
        db.add(WhatsappFamiliar(phone_id=escena.phone_id, numero=escena.peer_phone, duenio_usuario_id=owner))
        db.flush()
        r = client.get(URL.format(escena.id), headers=auth_headers)
        assert r.status_code == status
        assert not own or r.json() == []


def test_needs_to_link(client, auth_headers, bandeja, ver):
    assert client.get(URL.format(bandeja["suelto"].id), headers=auth_headers).status_code == 403


def test_an_unknown_chat_is_404(client, auth_headers, bandeja, ver, vincular):
    assert client.get(URL.format(999_999), headers=auth_headers).status_code == 404
