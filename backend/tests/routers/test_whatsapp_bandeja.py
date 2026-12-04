"""WAHA bandeja B1 (owner L7 Q3, L9, L20-L21): `GET /api/whatsapp/chats`, the inbox chat list for `whatsapp.ver`.
Each 1:1 chat with its last message, linked customer and effective vendedor (the customer's, else the phone's owner,
else none); filters mios / sin_responder / por_vincular / internos with their counts per line; the linkers' search
plus the linked customer. Invented numbers and names."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.cliente_contacto import ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.whatsapp import WhatsappChat, WhatsappMessage, WhatsappNumeroInterno, WhatsappPhone

CHATS = "/api/whatsapp/chats"
AHORA = datetime.now(timezone.utc)
ANA, BETO, GENERICO_ML = 30, 31, 10


@pytest.fixture()
def bandeja(db):
    """Two lines: the shared `general` (no owner) and `beto`'s phone. Chats: `gbp` (customer 100, GBP vendedor Ana,
    waiting 2 h), `pricing` (customer 200, generic GBP vendedor, Beto assigned in Pricing, answered), `de_beto`
    (pending on Beto's phone, waiting 30 min), `suelto` (pending on the shared line, waiting 3 h), `interno` and
    `descartado` (waiting 3 h, never "sin responder"), plus a group (never listed)."""
    db.add_all(
        [
            TBSalesman(comp_id=1, sm_id=ANA, sm_name="ANA VENTAS"),
            TBSalesman(comp_id=1, sm_id=BETO, sm_name="BETO VENTAS"),
            TBSalesman(comp_id=1, sm_id=GENERICO_ML, sm_name="VENDEDOR ML"),
            TBCustomer(comp_id=1, cust_id=100, cust_name="FERRETERIA EL TALLER SRL", sm_id=ANA),
            TBCustomer(comp_id=1, cust_id=200, cust_name="MATERIALES DEL OESTE SA", sm_id=GENERICO_ML),
            ClienteVendedor(cust_id=200, sm_id=BETO),
            WhatsappNumeroInterno(phone="5491100000005", label="Depósito"),
        ]
    )
    # Booleans set explicitly: SQLite keeps the server defaults ("true"/"false") as text.
    general = WhatsappPhone(session="Ventas_Prueba", label="Ventas general", active=True)
    beto = WhatsappPhone(session="Beto_Prueba", label="Beto", sm_id=BETO, active=True)
    db.add_all([general, beto])
    db.flush()

    def chat(phone, peer, name, entrada_hace, salida_hace=None, **extra):
        c = WhatsappChat(
            phone_id=phone.id,
            chat_key=peer,
            jid=f"{peer}@c.us",
            peer_phone=peer,
            contact_name=name,
            is_group=False,
            last_message_at=AHORA - min(entrada_hace, salida_hace or entrada_hace),
            last_inbound_at=AHORA - entrada_hace,
            last_outbound_at=AHORA - salida_hace if salida_hace else None,
            **extra,
        )
        db.add(c)
        db.flush()
        return c

    h = timedelta(hours=1)
    out = {
        "gbp": chat(general, "5491100000001", "Martín", 2 * h, link_status="vinculado", cust_id=100),
        "pricing": chat(beto, "5491100000002", "Lu", 3 * h, salida_hace=h, link_status="vinculado", cust_id=200),
        "de_beto": chat(beto, "5491100000003", "Carla Obras", h / 2),
        "suelto": chat(general, "5491100000004", None, 3.5 * h),
        "interno": chat(general, "5491100000005", "Depósito", 4 * h),
        "descartado": chat(
            general, "5491100000006", "Promo", 5 * h, link_status="no_cliente", link_status_at=AHORA - h
        ),
    }
    grupo = chat(general, "120363", "Grupo", h / 4)
    grupo.is_group = True

    def msg(c, key, hace, **extra):
        extra.setdefault("has_media", False)
        db.add(WhatsappMessage(waha_id=key, phone_id=c.phone_id, chat_id=c.id, ts=AHORA - hace, **extra))

    msg(out["gbp"], "m1", 3 * h, from_me=True, body="Hola")
    msg(out["gbp"], "m2", 2 * h, from_me=False, body="x" * 300)
    msg(out["pricing"], "m3", h, from_me=True, body="borrado", revoked_at=AHORA)
    msg(out["suelto"], "m4", 3.5 * h, from_me=False, kind="image", has_media=True)
    db.flush()
    return out


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "whatsapp.ver")


def _ids(r):
    assert r.status_code == 200, r.text
    return [i["chat_id"] for i in r.json()["items"]]


def test_needs_whatsapp_ver(client, auth_headers, bandeja):
    assert client.get(CHATS, headers=auth_headers).status_code == 403


def test_lists_every_one_to_one_chat_newest_first_with_counts_and_lines(
    client, auth_headers, bandeja, ver, active_user
):
    active_user.sm_id = BETO
    r = client.get(CHATS, headers=auth_headers)
    c = bandeja
    assert _ids(r) == [c[k].id for k in ("de_beto", "pricing", "gbp", "suelto", "interno", "descartado")]
    body = r.json()
    assert body["total"] == 6
    assert body["conteos"] == {"todos": 6, "mios": 2, "sin_responder": 2, "por_vincular": 2, "internos": 1}
    assert [x["linea"] for x in body["lineas"]] == ["Ventas general", "Beto"]


def test_each_chat_carries_its_customer_vendedor_and_last_message(client, auth_headers, bandeja, ver):
    items = {i["chat_id"]: i for i in client.get(CHATS, headers=auth_headers).json()["items"]}
    c = bandeja
    gbp, pricing, de_beto, suelto = (items[c[k].id] for k in ("gbp", "pricing", "de_beto", "suelto"))
    assert (gbp["cliente"], gbp["cust_id"], gbp["estado"], gbp["linea"]) == (
        "FERRETERIA EL TALLER SRL",
        100,
        "vinculado",
        "Ventas general",
    )
    # L9: the customer's vendedor (GBP's person; Pricing's over a generic one), else the phone's owner, else none.
    assert gbp["vendedor"] == {"sm_id": ANA, "nombre": "ANA VENTAS", "fuente": "gbp"}
    assert pricing["vendedor"] == {"sm_id": BETO, "nombre": "BETO VENTAS", "fuente": "pricing"}
    assert de_beto["vendedor"] == {"sm_id": BETO, "nombre": "BETO VENTAS", "fuente": "telefono"}
    assert suelto["vendedor"] == {"sm_id": None, "nombre": None, "fuente": None}
    # Last message: cut for the list; a deleted one shows no text; media without caption has none either.
    assert gbp["ultimo"] == {"de_mi": False, "tipo": None, "texto": "x" * 160, "tiene_media": False, "eliminado": False}
    assert pricing["ultimo"]["texto"] is None and pricing["ultimo"]["eliminado"] is True
    assert suelto["ultimo"] == {"de_mi": False, "tipo": "image", "texto": None, "tiene_media": True, "eliminado": False}
    assert de_beto["ultimo"] is None
    # Waiting more than an hour: since the customer's last message; answered or recent ones are not waiting.
    assert gbp["sin_responder_desde"] is not None and suelto["sin_responder_desde"] is not None
    assert pricing["sin_responder_desde"] is None and de_beto["sin_responder_desde"] is None


@pytest.mark.parametrize(
    "filtro, esperados",
    [
        ("mios", ["de_beto", "pricing"]),
        ("sin_responder", ["gbp", "suelto"]),  # internos and descartados never wait an answer
        ("por_vincular", ["de_beto", "suelto"]),
        ("internos", ["interno"]),
    ],
)
def test_filters(client, auth_headers, bandeja, ver, active_user, filtro, esperados):
    active_user.sm_id = BETO
    r = client.get(CHATS, params={"filtro": filtro}, headers=auth_headers)
    assert _ids(r) == [bandeja[k].id for k in esperados]
    assert r.json()["total"] == len(esperados)


def test_mios_is_empty_and_its_count_none_for_a_user_who_is_no_vendedor(client, auth_headers, bandeja, ver):
    r = client.get(CHATS, params={"filtro": "mios"}, headers=auth_headers)
    assert _ids(r) == []
    assert r.json()["conteos"]["mios"] is None


def test_a_line_narrows_the_list_and_its_counts(client, auth_headers, bandeja, ver):
    beto_id = bandeja["de_beto"].phone_id
    r = client.get(CHATS, params={"phone_id": beto_id}, headers=auth_headers)
    assert _ids(r) == [bandeja["de_beto"].id, bandeja["pricing"].id]
    assert r.json()["conteos"]["todos"] == 2


@pytest.mark.parametrize(
    "q, esperados",
    [
        ("taller", ["gbp"]),  # the linked customer's name
        ("carla", ["de_beto"]),  # the WhatsApp contact name
        ("11 0000-0004", ["suelto"]),  # the number, Argentine prefixes dropped
    ],
)
def test_search_by_chat_or_linked_customer(client, auth_headers, bandeja, ver, q, esperados):
    r = client.get(CHATS, params={"q": q}, headers=auth_headers)
    assert _ids(r) == [bandeja[k].id for k in esperados]


def test_pages(client, auth_headers, bandeja, ver):
    r = client.get(CHATS, params={"limit": 2, "offset": 2}, headers=auth_headers)
    assert _ids(r) == [bandeja["gbp"].id, bandeja["suelto"].id]
    assert r.json()["total"] == 6


DETALLE = "/api/whatsapp/chats/{}"
MENSAJES = "/api/whatsapp/chats/{}/mensajes"


def test_detail_and_messages_need_whatsapp_ver(client, auth_headers, bandeja):
    chat_id = bandeja["gbp"].id
    assert client.get(DETALLE.format(chat_id), headers=auth_headers).status_code == 403
    assert client.get(MENSAJES.format(chat_id), headers=auth_headers).status_code == 403


def test_detail_has_the_customer_data_and_its_other_chats(client, auth_headers, bandeja, ver, db):
    c = bandeja
    # The same customer on Beto's line, and the same number as `gbp` on Beto's line.
    otro_cliente = WhatsappChat(
        phone_id=c["de_beto"].phone_id,
        chat_key="5491100000009",
        jid="5491100000009@c.us",
        peer_phone="5491100000009",
        contact_name="Compras Taller",
        is_group=False,
        last_message_at=AHORA,
        link_status="vinculado",
        cust_id=100,
    )
    mismo_numero = WhatsappChat(
        phone_id=c["de_beto"].phone_id,
        chat_key="5491100000001",
        jid="5491100000001@c.us",
        peer_phone="5491100000001",
        contact_name="Martín",
        is_group=False,
        last_message_at=AHORA - timedelta(days=1),
    )
    db.add_all([otro_cliente, mismo_numero])
    db.flush()
    r = client.get(DETALLE.format(c["gbp"].id), headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chat"]["chat_id"] == c["gbp"].id and body["chat"]["cliente"] == "FERRETERIA EL TALLER SRL"
    assert body["cliente"]["vendedor"]["nombre"] == "ANA VENTAS"
    assert [o["chat_id"] for o in body["otros_chats"]] == [otro_cliente.id, mismo_numero.id]
    # An unlinked chat has no customer data; its other chats are only the same number elsewhere.
    sin = client.get(DETALLE.format(c["de_beto"].id), headers=auth_headers).json()
    assert sin["cliente"] is None and sin["otros_chats"] == []


def test_detail_and_messages_404_outside_the_inbox(client, auth_headers, bandeja, ver, db):
    grupo = db.query(WhatsappChat).filter(WhatsappChat.is_group.is_(True)).one()
    for chat_id in (grupo.id, 999999):
        assert client.get(DETALLE.format(chat_id), headers=auth_headers).status_code == 404
        assert client.get(MENSAJES.format(chat_id), headers=auth_headers).status_code == 404


@pytest.fixture()
def conversacion(db, bandeja):
    """`gbp` gets a longer thread: an edited answer, a reply quoting it, a reply quoting a message never stored, a
    deleted one and a document."""
    c = bandeja["gbp"]
    h = timedelta(hours=1)

    def msg(key, hace, **extra):
        extra.setdefault("has_media", False)
        m = WhatsappMessage(waha_id=key, phone_id=c.phone_id, chat_id=c.id, ts=AHORA - hace, **extra)
        db.add(m)
        db.flush()
        return m

    respuesta = msg("r1", 1.9 * h, from_me=True, body="Sale hoy", ack=3, edited_at=AHORA - 1.8 * h)
    cita = msg("r2", 1.5 * h, from_me=False, body="¿Y el saldo?", reply_to_waha_id="r1")
    huerfana = msg("r3", 1.4 * h, from_me=False, body="Como te dije", reply_to_waha_id="no-guardado")
    borrado = msg("r4", 1.3 * h, from_me=False, body="ups", revoked_at=AHORA)
    pdf = msg(
        "r5", 1.2 * h, from_me=True, kind="document", has_media=True, media_mimetype="application/pdf", media_size=96000
    )
    return [respuesta, cita, huerfana, borrado, pdf]


def test_messages_newest_page_oldest_first_with_quotes_edits_deletions_and_media(
    client, auth_headers, bandeja, conversacion, ver
):
    r = client.get(MENSAJES.format(bandeja["gbp"].id), headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    textos = [m["texto"] for m in body["items"]]
    assert textos == ["Hola", "x" * 300, "Sale hoy", "¿Y el saldo?", "Como te dije", None, None]
    assert body["hay_mas"] is False
    respuesta, cita, huerfana, borrado, pdf = body["items"][2:7]
    assert (respuesta["de_mi"], respuesta["ack"], respuesta["editado"]) == (True, 3, True)
    assert cita["cita"] == {"de_mi": True, "texto": "Sale hoy"}
    assert huerfana["cita"] == {"de_mi": None, "texto": None}
    assert borrado["eliminado"] is True and borrado["texto"] is None
    assert (pdf["tiene_media"], pdf["media_tipo"], pdf["media_bytes"]) == (True, "application/pdf", 96000)


def test_messages_page_backwards_from_a_message(client, auth_headers, bandeja, conversacion, ver):
    url = MENSAJES.format(bandeja["gbp"].id)
    ultima = client.get(url, params={"limit": 3}, headers=auth_headers).json()
    assert [m["texto"] for m in ultima["items"]] == ["Como te dije", None, None] and ultima["hay_mas"] is True
    anterior = client.get(url, params={"limit": 3, "antes_de": ultima["items"][0]["id"]}, headers=auth_headers).json()
    assert [m["texto"] for m in anterior["items"]] == ["x" * 300, "Sale hoy", "¿Y el saldo?"]
    assert anterior["hay_mas"] is True
    # A message of another chat is no cursor for this one.
    ajeno = conversacion[0].id
    otro = bandeja["suelto"].id
    assert client.get(MENSAJES.format(otro), params={"antes_de": ajeno}, headers=auth_headers).status_code == 404
