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
def solo_ver(rol_ventas, grant_permiso) -> None:
    """Reads the inbox: the shared line, his own line and his customer grants (B1b)."""
    grant_permiso(rol_ventas, "whatsapp.ver")


@pytest.fixture()
def ver(solo_ver, rol_ventas, grant_permiso) -> None:
    """Reads every line (`whatsapp.ver_todas_lineas`), as the B1/B2 tests expect."""
    grant_permiso(rol_ventas, "whatsapp.ver_todas_lineas")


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
    assert body["conteos"] == {
        "todos": 6,
        "mios": 2,
        "sin_responder": 2,
        "mios_sin_responder": 0,
        "por_vincular": 2,
        "internos": 1,
    }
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


def test_pricings_vendedor_wins_over_gbps_person_in_the_list_and_mios(
    client, db, auth_headers, bandeja, ver, active_user
):
    """Owner 17/12: the seller assigned in Pricing overrides GBP's person (customers of sellers who left)."""
    db.add(ClienteVendedor(cust_id=100, sm_id=BETO))  # GBP says Ana
    db.flush()
    items = {i["chat_id"]: i for i in client.get(CHATS, headers=auth_headers).json()["items"]}
    assert items[bandeja["gbp"].id]["vendedor"] == {"sm_id": BETO, "nombre": "BETO VENTAS", "fuente": "pricing"}
    active_user.sm_id = BETO
    r = client.get(CHATS, params={"filtro": "mios"}, headers=auth_headers)
    assert bandeja["gbp"].id in _ids(r)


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


# --- Métricas por fuera "Clientes" ranking (metricas-fuera-ranking-clientes L2): each customer's readable chat ----

DE_CLIENTES = "/api/whatsapp/chats/de-clientes"


def test_customer_chats_need_whatsapp_ver(client, auth_headers, bandeja):
    assert client.post(DE_CLIENTES, json={"cust_ids": [100]}, headers=auth_headers).status_code == 403


def test_customer_chats_map_each_customer_to_its_newest_readable_chat(client, auth_headers, bandeja, ver, db):
    c = bandeja
    r = client.post(DE_CLIENTES, json={"cust_ids": [100, 200, 999]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    # A customer with no linked chat is left out: the ranking shows no WhatsApp icon for it.
    assert r.json() == {"chats": {"100": c["gbp"].id, "200": c["pricing"].id}}
    # The same customer also on Beto's line, more recent: the newest chat wins.
    c["de_beto"].link_status, c["de_beto"].cust_id = "vinculado", 100
    db.flush()
    r = client.post(DE_CLIENTES, json={"cust_ids": [100]}, headers=auth_headers)
    assert r.json() == {"chats": {"100": c["de_beto"].id}}
    assert client.post(DE_CLIENTES, json={"cust_ids": []}, headers=auth_headers).json() == {"chats": {}}


def test_customer_chats_only_among_the_lines_the_user_reads(client, auth_headers, bandeja, solo_ver, db):
    c = bandeja
    # Customer 200 only writes on Beto's line, and customer 100's newer chat is there too: both hidden.
    c["de_beto"].link_status, c["de_beto"].cust_id = "vinculado", 100
    db.flush()
    r = client.post(DE_CLIENTES, json={"cust_ids": [100, 200]}, headers=auth_headers)
    assert r.json() == {"chats": {"100": c["gbp"].id}}


def test_customer_chats_never_a_group_nor_the_test_session(client, auth_headers, bandeja, ver, db):
    grupo = db.query(WhatsappChat).filter(WhatsappChat.is_group.is_(True)).one()
    grupo.cust_id, grupo.link_status = 300, "vinculado"
    prueba = WhatsappPhone(session="test", label="Prueba", active=True)
    db.add(prueba)
    db.flush()
    db.add(
        WhatsappChat(
            phone_id=prueba.id,
            chat_key="5491100000010",
            jid="5491100000010@c.us",
            peer_phone="5491100000010",
            is_group=False,
            last_message_at=AHORA,
            link_status="vinculado",
            cust_id=400,
        )
    )
    db.flush()
    r = client.post(DE_CLIENTES, json={"cust_ids": [300, 400]}, headers=auth_headers)
    assert r.json() == {"chats": {}}


def test_customer_chats_refuse_too_many_ids(client, auth_headers, bandeja, ver):
    r = client.post(DE_CLIENTES, json={"cust_ids": list(range(1, 5002))}, headers=auth_headers)
    assert r.status_code == 422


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
    assert cita["cita"] == {"de_mi": True, "texto": "Sale hoy", "media_tipo": None}
    assert huerfana["cita"] == {"de_mi": None, "texto": None, "media_tipo": None}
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


# --- B1b: who reads which line (owner L-owner-0312-2/4) and the loans of a customer ------------------------------

ACCESOS = "/api/whatsapp/accesos"


def test_without_every_line_a_user_reads_the_shared_line_only(client, auth_headers, bandeja, solo_ver):
    c = bandeja
    r = client.get(CHATS, headers=auth_headers)
    assert _ids(r) == [c[k].id for k in ("gbp", "suelto", "interno", "descartado")]
    assert r.json()["conteos"]["todos"] == 4
    assert [x["linea"] for x in r.json()["lineas"]] == ["Ventas general"]
    # Another seller's chat: no detail and no messages, even by id.
    for chat_id in (c["de_beto"].id, c["pricing"].id):
        assert client.get(DETALLE.format(chat_id), headers=auth_headers).status_code == 404
        assert client.get(MENSAJES.format(chat_id), headers=auth_headers).status_code == 404


def test_the_line_owner_reads_his_own_line(client, auth_headers, bandeja, solo_ver, active_user):
    active_user.sm_id = BETO
    c = bandeja
    assert c["de_beto"].id in _ids(client.get(CHATS, headers=auth_headers))
    assert client.get(MENSAJES.format(c["pricing"].id), headers=auth_headers).status_code == 200


def test_other_chats_only_lists_readable_lines(client, auth_headers, bandeja, solo_ver, db):
    c = bandeja
    # The `gbp` customer also writes on Beto's line: hidden from a user who does not read it.
    c["de_beto"].link_status, c["de_beto"].cust_id = "vinculado", 100
    db.flush()
    assert client.get(DETALLE.format(c["gbp"].id), headers=auth_headers).json()["otros_chats"] == []


def test_the_test_session_and_inactive_phones_never_show(client, auth_headers, bandeja, ver, db):
    for session, active in (("test", True), ("Apagado_Prueba", False)):
        phone = WhatsappPhone(session=session, label=session, active=active)
        db.add(phone)
        db.flush()
        db.add(
            WhatsappChat(
                phone_id=phone.id,
                chat_key=session,
                jid="x@c.us",
                peer_phone="5491100000099",
                is_group=False,
                last_message_at=AHORA,
            )
        )
    db.flush()
    r = client.get(CHATS, headers=auth_headers)
    assert r.json()["total"] == 6 and [x["linea"] for x in r.json()["lineas"]] == ["Ventas general", "Beto"]


@pytest.fixture()
def config(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "whatsapp.config")
    grant_permiso(rol_ventas, "whatsapp.responder")


def _auditorias(db, tipo):
    from app.models.auditoria import Auditoria

    return db.query(Auditoria).filter(Auditoria.tipo_accion == tipo).all()


def test_a_customer_loan_opens_that_customers_chats_on_that_line(
    client, auth_headers, bandeja, solo_ver, config, active_user, db
):
    from app.models.auditoria import TipoAccion

    c = bandeja
    beto_line = c["pricing"].phone_id
    datos = {"usuario_id": active_user.id, "cust_id": 200, "phone_id": beto_line, "motivo": "Vacaciones de Beto"}
    r = client.post(ACCESOS, json=datos, headers=auth_headers)
    assert r.status_code == 201, r.text
    acceso = r.json()
    assert (acceso["linea"], acceso["usuario"], acceso["hasta"]) == ("Beto", "Test User", None)
    # The customer's linked chat on Beto's line shows; Beto's unlinked chat does not.
    ids = _ids(client.get(CHATS, headers=auth_headers))
    assert c["pricing"].id in ids and c["de_beto"].id not in ids
    assert client.get(MENSAJES.format(c["pricing"].id), headers=auth_headers).status_code == 200
    (alta,) = _auditorias(db, TipoAccion.WHATSAPP_ACCESO_OTORGADO)
    assert (alta.item_id, alta.entidad_tipo, alta.entidad_id) == (None, "cliente", 200)
    assert alta.valores_nuevos["phone_id"] == beto_line
    assert [a["id"] for a in client.get(ACCESOS, headers=auth_headers).json()] == [acceso["id"]]

    assert client.post(ACCESOS, json=datos, headers=auth_headers).status_code == 409
    # Taking it away closes the chat again, audited; twice is refused.
    assert client.delete(f"{ACCESOS}/{acceso['id']}", headers=auth_headers).status_code == 204
    assert client.get(DETALLE.format(c["pricing"].id), headers=auth_headers).status_code == 404
    assert len(_auditorias(db, TipoAccion.WHATSAPP_ACCESO_REVOCADO)) == 1
    assert client.delete(f"{ACCESOS}/{acceso['id']}", headers=auth_headers).status_code == 409
    assert client.get(ACCESOS, headers=auth_headers).json() == []


def test_grant_is_refused_on_the_shared_line_past_end_or_unknown_customer(
    client, auth_headers, bandeja, solo_ver, config, active_user
):
    c = bandeja
    base = {"usuario_id": active_user.id, "cust_id": 200, "phone_id": c["pricing"].phone_id}
    assert client.post(ACCESOS, json={**base, "phone_id": c["gbp"].phone_id}, headers=auth_headers).status_code == 422
    pasado = (AHORA - timedelta(days=2)).date().isoformat()
    assert client.post(ACCESOS, json={**base, "hasta": pasado}, headers=auth_headers).status_code == 422
    assert client.post(ACCESOS, json={**base, "cust_id": 999}, headers=auth_headers).status_code == 404
    assert client.post(ACCESOS, json={**base, "usuario_id": 99999}, headers=auth_headers).status_code == 404


def test_grant_is_refused_to_a_user_without_whatsapp_ver(
    client, auth_headers, bandeja, solo_ver, config, db, rol_ventas
):
    from app.models.permiso import Permiso
    from app.models.rol import Rol
    from app.models.usuario import Usuario

    deposito = Rol(codigo="DEPO", nombre="Depósito", es_sistema=False, orden=20, activo=True)
    db.add(deposito)
    db.flush()
    otro = Usuario(username="otro", nombre="Otro", rol_id=deposito.id, activo=True, password_hash="x")
    db.add(otro)
    db.flush()
    assert db.query(Permiso).filter(Permiso.codigo == "whatsapp.ver").count() == 1
    datos = {"usuario_id": otro.id, "cust_id": 200, "phone_id": bandeja["pricing"].phone_id}
    r = client.post(ACCESOS, json=datos, headers=auth_headers)
    assert r.status_code == 422 and "no tiene permiso" in str(r.json())


def test_only_the_line_owner_or_whatsapp_config_grants(
    client, auth_headers, bandeja, solo_ver, active_user, db, rol_ventas, grant_permiso
):
    from app.models.usuario import Usuario

    grant_permiso(rol_ventas, "whatsapp.responder")
    colega = Usuario(username="colega", nombre="Colega", rol_id=rol_ventas.id, activo=True, password_hash="x")
    db.add(colega)
    db.flush()
    c = bandeja
    datos = {"usuario_id": colega.id, "cust_id": 200, "phone_id": c["pricing"].phone_id}
    assert client.post(ACCESOS, json=datos, headers=auth_headers).status_code == 403
    active_user.sm_id = BETO  # Beto grants on his own line
    assert client.post(ACCESOS, json=datos, headers=auth_headers).status_code == 201


# --- B3b: a message's media (`GET /api/whatsapp/mensajes/{id}/media`), fetched from WAHA (GET only) and cached ---

MEDIA = "/api/whatsapp/mensajes/{}/media"


def _png(ancho=800, alto=600) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (ancho, alto), (200, 30, 30)).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture()
def waha(monkeypatch, tmp_path):
    """A fake WAHA behind httpx.MockTransport: `archivos[waha_id] = (mimetype, bytes)`; a missing id answers the
    message without media (expired on WhatsApp). Every request is recorded; the cache lives in `tmp_path`."""
    import httpx

    from app.core.config import settings
    from app.services import whatsapp_media

    estado = {"archivos": {}, "pedidos": []}

    def responder(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        estado["pedidos"].append(request.url.path)
        if estado.get("timeout"):
            raise httpx.ReadTimeout("WAHA is slow", request=request)
        partes = request.url.path.split("/")
        if partes[2] == "files":
            mimetype, cuerpo = estado["archivos"][partes[3]]
            return httpx.Response(200, headers={"content-type": mimetype}, content=cuerpo)
        waha_id = partes[-1]
        if waha_id not in estado["archivos"]:
            return httpx.Response(200, json={"id": waha_id, "hasMedia": True, "media": None})
        mimetype, _ = estado["archivos"][waha_id]
        return httpx.Response(
            200, json={"id": waha_id, "media": {"mimetype": mimetype, "url": f"http://waha.test/api/files/{waha_id}"}}
        )

    monkeypatch.setattr(settings, "WAHA_URL", "http://waha.test")
    monkeypatch.setattr(settings, "WAHA_API_KEY", "clave")
    monkeypatch.setattr(settings, "WHATSAPP_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setattr(whatsapp_media, "_transporte", lambda: httpx.MockTransport(responder))
    return estado


def _media(db, chat, key, **extra):
    m = WhatsappMessage(
        waha_id=key, phone_id=chat.phone_id, chat_id=chat.id, ts=AHORA, from_me=False, has_media=True, **extra
    )
    db.add(m)
    db.flush()
    return m


def test_media_needs_whatsapp_ver(client, auth_headers, bandeja, db, waha):
    m = _media(db, bandeja["suelto"], "img1", kind="image", media_mimetype="image/png")
    assert client.get(MEDIA.format(m.id), headers=auth_headers).status_code == 403


def test_media_is_streamed_from_waha_once_then_from_the_cache(client, auth_headers, bandeja, db, solo_ver, waha):
    m = _media(db, bandeja["suelto"], "img1", kind="image", media_mimetype="image/png")
    waha["archivos"]["img1"] = ("image/png", _png())
    for _ in range(2):
        r = client.get(MEDIA.format(m.id), headers=auth_headers)
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/png"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-disposition"].startswith("inline")
        assert r.content == waha["archivos"]["img1"][1]
    assert waha["pedidos"] == ["/api/Ventas_Prueba/chats/5491100000004@c.us/messages/img1", "/api/files/img1"]


def test_media_thumbnail_is_a_small_jpeg(client, auth_headers, bandeja, db, solo_ver, waha):
    import io

    from PIL import Image

    m = _media(db, bandeja["suelto"], "img1", kind="image", media_mimetype="image/png")
    waha["archivos"]["img1"] = ("image/png", _png(1600, 1200))
    r = client.get(MEDIA.format(m.id), params={"miniatura": True}, headers=auth_headers)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert max(Image.open(io.BytesIO(r.content)).size) <= 320


def test_another_sellers_media_is_404_and_waha_is_never_asked(client, auth_headers, bandeja, db, solo_ver, waha):
    ajeno = _media(db, bandeja["de_beto"], "img2", kind="image", media_mimetype="image/png")
    waha["archivos"]["img2"] = ("image/png", _png())
    sin_media = db.query(WhatsappMessage).filter_by(waha_id="m1").one()
    for mensaje_id in (ajeno.id, sin_media.id, 999999):
        r = client.get(MEDIA.format(mensaje_id), headers=auth_headers)
        assert r.status_code == 404
        assert "img2" not in r.text
    assert waha["pedidos"] == []


def test_the_test_session_media_is_404(client, auth_headers, bandeja, db, ver, waha):
    prueba = WhatsappPhone(session="test", label="Prueba", active=True)
    db.add(prueba)
    db.flush()
    c = WhatsappChat(phone_id=prueba.id, chat_key="549119", jid="549119@c.us", peer_phone="549119", is_group=False)
    db.add(c)
    db.flush()
    m = _media(db, c, "img3", kind="image", media_mimetype="image/png")
    waha["archivos"]["img3"] = ("image/png", _png())
    assert client.get(MEDIA.format(m.id), headers=auth_headers).status_code == 404
    assert waha["pedidos"] == []


def test_expired_media_is_410_and_not_asked_again(client, auth_headers, bandeja, db, solo_ver, waha):
    m = _media(db, bandeja["suelto"], "viejo", kind="image", media_mimetype="image/jpeg")
    for _ in range(2):
        r = client.get(MEDIA.format(m.id), headers=auth_headers)
        assert r.status_code == 410
        assert "ya no está disponible en WhatsApp" in r.text
    assert len(waha["pedidos"]) == 1


def test_media_over_the_size_limit_is_413_and_not_kept(client, auth_headers, bandeja, db, solo_ver, waha, monkeypatch):
    from pathlib import Path

    from app.core.config import settings

    monkeypatch.setattr(settings, "WHATSAPP_MEDIA_MAX_MB", 1)
    m = _media(db, bandeja["suelto"], "grande", kind="video", media_mimetype="video/mp4")
    waha["archivos"]["grande"] = ("video/mp4", b"\0" * (1024 * 1024 + 1))
    assert client.get(MEDIA.format(m.id), headers=auth_headers).status_code == 413
    # Nothing of the file is kept: only the marker that it is too large (B3c), so WAHA is not asked again.
    quedan = [p.suffix for p in Path(settings.WHATSAPP_MEDIA_DIR).rglob("*") if p.is_file()]
    assert quedan == [".grande"]
    assert client.get(MEDIA.format(m.id), headers=auth_headers).status_code == 413
    assert len([p for p in waha["pedidos"] if p.startswith("/api/files/")]) == 1


def test_a_type_a_browser_could_run_is_only_downloaded(client, auth_headers, bandeja, db, solo_ver, waha):
    m = _media(db, bandeja["suelto"], "pagina", kind="document", media_mimetype="text/html")
    waha["archivos"]["pagina"] = ("text/html", b"<script>alert(1)</script>")
    r = client.get(MEDIA.format(m.id), headers=auth_headers)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")


def test_the_cache_evicts_the_least_recently_used_files_above_its_cap(tmp_path):
    import os

    from app.services.whatsapp_media import _expulsar

    for i, nombre in enumerate(["viejo", "medio", "nuevo"]):
        (tmp_path / nombre).write_bytes(b"x" * 400)
        os.utime(tmp_path / nombre, (1000 + i, 1000 + i))
    _expulsar(tmp_path, 1000)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["medio", "nuevo"]
    _expulsar(tmp_path, 1000)  # under the cap: nothing more goes
    assert sorted(p.name for p in tmp_path.iterdir()) == ["medio", "nuevo"]


def test_an_unreadable_cache_entry_is_fetched_again(client, auth_headers, bandeja, db, solo_ver, waha):
    from pathlib import Path

    from app.core.config import settings

    m = _media(db, bandeja["suelto"], "img1", kind="image", media_mimetype="image/png")
    waha["archivos"]["img1"] = ("image/png", _png())
    assert client.get(MEDIA.format(m.id), headers=auth_headers).status_code == 200
    (meta,) = Path(settings.WHATSAPP_MEDIA_DIR).glob("*.json")
    meta.write_text("{roto")
    r = client.get(MEDIA.format(m.id), headers=auth_headers)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert len(waha["pedidos"]) == 4


def test_a_waha_timeout_is_503_and_asked_again_not_marked_gone(client, auth_headers, bandeja, db, solo_ver, waha):
    m = _media(db, bandeja["suelto"], "lento", kind="image", media_mimetype="image/png")
    waha["timeout"] = True
    r = client.get(MEDIA.format(m.id), headers=auth_headers)
    assert r.status_code == 503
    waha["timeout"] = False
    waha["archivos"]["lento"] = ("image/png", _png())
    assert client.get(MEDIA.format(m.id), headers=auth_headers).status_code == 200


def test_a_reply_finds_the_quoted_message_by_its_bare_whatsapp_id(client, auth_headers, bandeja, ver, db):
    """WAHA (GOWS) gives a reply's `replyTo.id` as the bare WhatsApp message id, while a stored message's `waha_id` is
    `<fromMe>_<chat jid>_<id>`: an answer sent today quoting the customer's message of yesterday shows that message,
    never "Mensaje no disponible". The same bare id in another chat is not this chat's quote."""
    c, otro = bandeja["gbp"], bandeja["suelto"]
    jid = "5491100000001@c.us"
    pregunta = WhatsappMessage(
        waha_id=f"false_{jid}_AC95D61C398F1FB3F0A10F097A691CD7",
        phone_id=c.phone_id,
        chat_id=c.id,
        ts=AHORA - timedelta(days=1),
        from_me=False,
        body="¿Tienen la cámara domo en stock?",
        has_media=False,
    )
    ajeno = WhatsappMessage(
        waha_id="false_5491100000002@c.us_3EB0AAAA0000000000000001",
        phone_id=otro.phone_id,
        chat_id=otro.id,
        ts=AHORA - timedelta(days=1),
        from_me=False,
        body="Mensaje de otro chat",
        has_media=False,
    )
    respuesta = WhatsappMessage(
        waha_id=f"true_{jid}_3EB0662F6C6B8D01AE2E7F",
        phone_id=c.phone_id,
        chat_id=c.id,
        ts=AHORA - timedelta(minutes=5),
        from_me=True,
        body="Sí, hay stock",
        reply_to_waha_id="AC95D61C398F1FB3F0A10F097A691CD7",
        has_media=False,
    )
    cruzada = WhatsappMessage(
        waha_id=f"true_{jid}_3EB0662F6C6B8D01AE2E80",
        phone_id=c.phone_id,
        chat_id=c.id,
        ts=AHORA - timedelta(minutes=4),
        from_me=True,
        body="Como te decía",
        reply_to_waha_id="3EB0AAAA0000000000000001",
        has_media=False,
    )
    db.add_all([pregunta, ajeno, respuesta, cruzada])
    db.flush()

    items = client.get(MENSAJES.format(c.id), headers=auth_headers).json()["items"]
    por_texto = {m["texto"]: m for m in items}
    assert por_texto["Sí, hay stock"]["cita"] == {
        "de_mi": False,
        "texto": "¿Tienen la cámara domo en stock?",
        "media_tipo": None,
    }
    assert por_texto["Como te decía"]["cita"] == {"de_mi": None, "texto": None, "media_tipo": None}


def test_two_stored_messages_with_the_same_bare_id_resolve_the_same_way_every_time(
    client, auth_headers, bandeja, ver, db
):
    """When two rows of a chat share a bare WhatsApp id, a quote picks the one sent by the other side of the reply
    (a reply answers the other party), then the oldest: never whichever row the database returns first."""
    c = bandeja["gbp"]
    jid = "5491100000003@c.us"

    def guardar(waha_id, hace, de_mi, texto, cita=None):
        m = WhatsappMessage(
            waha_id=waha_id,
            phone_id=c.phone_id,
            chat_id=c.id,
            ts=AHORA - hace,
            from_me=de_mi,
            body=texto,
            reply_to_waha_id=cita,
            has_media=False,
        )
        db.add(m)
        db.flush()

    # Ours first, so a pick by insertion or heap order would take it for both replies.
    guardar(f"true_{jid}_3EB0DUPLICADO0001", timedelta(days=2), True, "Nuestro mensaje")
    guardar(f"false_{jid}_3EB0DUPLICADO0001", timedelta(days=1), False, "Mensaje del cliente")
    guardar(f"true_{jid}_3EB0RESPUESTA0001", timedelta(minutes=5), True, "Le respondo", "3EB0DUPLICADO0001")
    guardar(f"false_{jid}_ACRESPUESTA00000002", timedelta(minutes=4), False, "Te contesto", "3EB0DUPLICADO0001")

    for _ in range(3):
        items = client.get(MENSAJES.format(c.id), headers=auth_headers).json()["items"]
        por_texto = {m["texto"]: m for m in items}
        assert por_texto["Le respondo"]["cita"] == {"de_mi": False, "texto": "Mensaje del cliente", "media_tipo": None}
        assert por_texto["Te contesto"]["cita"] == {"de_mi": True, "texto": "Nuestro mensaje", "media_tipo": None}
