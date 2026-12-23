"""WAHA stage 1 PR3 (owner L13, L15, L17, L19): link WhatsApp chat numbers to GBP customers and keep each chat's
state. Linker A (`GET /api/whatsapp/numeros`) searches the unlinked numbers by digits or WhatsApp contact name;
linker B (`GET /api/whatsapp/numeros-para-vincular`) lists them per tab; `vincular` / `vinculo` / `estado` change a
chat. All gated by `whatsapp.vincular`, audited, and linking keeps the phone as the customer's contact (source
whatsapp). Invented numbers and names."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteContacto
from app.models.tb_customer import TBCustomer
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappNumeroInterno, WhatsappPhone
from app.services.whatsapp import live

NUMEROS = "/api/whatsapp/numeros"
LISTA = "/api/whatsapp/numeros-para-vincular"
VINCULAR = "/api/whatsapp/chats/{}/vincular"
VINCULO = "/api/whatsapp/chats/{}/vinculo"
ESTADO = "/api/whatsapp/chats/{}/estado"
CLIENTE, OTRO = 100, 200
AHORA = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def chats(db):
    """Chats on one phone: `nuevo`, `viejo` (pending), `prospecto`, `descartado` (discarded, silent since),
    `volvio` (discarded, wrote again after), `vinculado`, `interno` (our own number), `grupo` and `sin_numero`."""
    db.add_all(
        [
            TBCustomer(comp_id=1, cust_id=CLIENTE, cust_name="CLIENTE UNO", cust_phone1="011 4000-0001"),
            TBCustomer(comp_id=1, cust_id=OTRO, cust_name="CLIENTE DOS"),
        ]
    )
    phone = WhatsappPhone(session="Ventas_Prueba", label="Ventas prueba")
    db.add(phone)
    db.flush()

    def chat(key, peer, name=None, minutos=0, **extra):
        c = WhatsappChat(
            phone_id=phone.id,
            chat_key=key,
            jid=f"{key}@c.us",
            peer_phone=peer,
            contact_name=name,
            is_group=False,
            last_message_at=AHORA - timedelta(minutes=minutos),
            last_inbound_at=AHORA - timedelta(minutes=minutos),
            **extra,
        )
        db.add(c)
        return c

    out = {
        "nuevo": chat("5491100000001", "5491100000001", "José Pérez", 1),
        "viejo": chat("5491100000002", "5491100000002", "Ana Gómez", 50),
        "prospecto": chat(
            "5491100000003", "5491100000003", "Prospecto Tres", 10, link_status="prospecto", link_status_at=AHORA
        ),
        "descartado": chat(
            "5491100000004",
            "5491100000004",
            "Spam",
            90,
            link_status="no_cliente",
            link_status_at=AHORA - timedelta(minutes=60),
        ),
        "volvio": chat(
            "5491100000005",
            "5491100000005",
            "Volvió",
            5,
            link_status="no_cliente",
            link_status_at=AHORA - timedelta(minutes=60),
        ),
        "vinculado": chat("5491100000006", "5491100000006", "Ya Vinculado", 2, link_status="vinculado", cust_id=OTRO),
        "interno": chat("5491100000007", "5491100000007", "Depósito Gauss", 3),
        "sugerido": chat("5491100000008", "5491100000008", "Juan de GAUSS", 4),
        "sin_numero": chat("123@lid", None, "Sin Número", 6),
    }
    grupo = chat("120363@g.us", None, "Grupo", 7)
    grupo.is_group = True
    db.add(WhatsappNumeroInterno(phone="5491100000007", label="Depósito"))
    db.flush()
    return out


@pytest.fixture()
def vincular(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "whatsapp.vincular")


def _auditorias(db, tipo):
    return db.query(Auditoria).filter(Auditoria.tipo_accion == tipo).order_by(Auditoria.id).all()


def _ids(items):
    return [i["chat_id"] for i in items]


class TestLinkerA:
    def test_lists_pending_and_prospects_newest_first_with_the_contact_name(
        self, client, auth_headers, chats, vincular
    ):
        r = client.get(NUMEROS, headers=auth_headers)
        assert r.status_code == 200, r.text
        items = r.json()
        # Hidden: linked, discarded (silent), internal, groups and chats without a number. The discarded one that
        # wrote again is pending again; the "gauss" name alone is not internal.
        assert _ids(items) == [chats[k].id for k in ("nuevo", "sugerido", "volvio", "prospecto", "viejo")]
        assert items[0] == {
            "chat_id": chats["nuevo"].id,
            "telefono": "5491100000001",
            "nombre": "José Pérez",
            "telefono_whatsapp": "Ventas prueba",
            "estado": "pendiente",
            "volvio_a_escribir": False,
            "nota": None,
            "ultimo_mensaje": items[0]["ultimo_mensaje"],
            "lineas": 1,
        }
        assert items[2]["volvio_a_escribir"] is True

    @pytest.mark.parametrize(
        "q, esperado",
        [
            ("11 0000-0002", ["viejo"]),  # digits, local format: prefix 549 / 0 / 54 dropped
            ("+54 9 11 0000-0003", ["prospecto"]),
            ("11 15 0000-0002", ["viejo"]),  # an old mobile with the 15, normalized like the Anura calls
            ("0000000", ["nuevo", "sugerido", "volvio", "prospecto", "viejo"]),
            ("jose", ["nuevo"]),  # by name, accents folded, case-insensitive
            ("GÓMEZ", ["viejo"]),
            ("gauss", ["sugerido"]),
            ("jo_e", []),  # `_` and `%` are literal, never a LIKE wildcard
            ("jos%", []),
        ],
    )
    def test_searches_digits_or_the_whatsapp_name(self, client, auth_headers, chats, vincular, q, esperado):
        r = client.get(NUMEROS, params={"q": q}, headers=auth_headers)
        assert r.status_code == 200
        assert _ids(r.json()) == [chats[k].id for k in esperado]

    def test_needs_its_permission(self, client, auth_headers, chats):
        assert client.get(NUMEROS, headers=auth_headers).status_code == 403


class TestLinkerB:
    @pytest.mark.parametrize(
        "estado, esperado",
        [
            ("pendiente", ["nuevo", "sugerido", "volvio", "viejo"]),
            ("prospecto", ["prospecto"]),
            ("no_cliente", ["descartado"]),
            ("interno", ["interno", "sugerido"]),
        ],
    )
    def test_one_tab_per_state_with_counts(self, client, auth_headers, chats, vincular, estado, esperado):
        r = client.get(LISTA, params={"estado": estado}, headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert _ids(body["items"]) == [chats[k].id for k in esperado]
        # Every count is what its tab lists: Internos = the internal chat plus the "¿interno?" suggestion.
        assert body["conteos"] == {"pendiente": 4, "prospecto": 1, "no_cliente": 1, "interno": 2}

    def test_the_internal_tab_marks_name_suggestions_and_labels(self, client, auth_headers, chats, vincular):
        items = client.get(LISTA, params={"estado": "interno"}, headers=auth_headers).json()["items"]
        assert [(i["estado"], i["sugerido_interno"], i["interno"]) for i in items] == [
            ("interno", False, "Depósito"),
            ("pendiente", True, None),
        ]

    def test_an_inactive_internal_number_returns_its_chat_to_its_own_state(
        self, client, db, auth_headers, chats, vincular
    ):
        db.query(WhatsappNumeroInterno).update({"active": False})
        db.flush()
        body = client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).json()
        assert chats["interno"].id in _ids(body["items"])
        # Its name says "Gauss": it is a "¿interno?" suggestion again, next to the other one.
        assert body["conteos"]["interno"] == 2
        sugeridos = client.get(LISTA, params={"estado": "interno"}, headers=auth_headers).json()["items"]
        assert [(i["estado"], i["sugerido_interno"]) for i in sugeridos] == [("pendiente", True), ("pendiente", True)]


class TestVincular:
    def test_links_keeps_the_phone_as_contact_and_audits(self, client, db, auth_headers, chats, vincular, active_user):
        chat = chats["prospecto"]
        r = client.post(VINCULAR.format(chat.id), json={"cust_id": CLIENTE}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["numero"]["estado"] == "vinculado"
        # The customer's effective data, as the Clientes view shows it: the chat's phone after GBP's.
        assert [(t["valor"], t["fuente"]) for t in r.json()["cliente"]["telefonos"]] == [
            ("011 4000-0001", "gbp"),
            ("+5491100000003", "whatsapp"),
        ]
        assert r.json()["cliente"]["telefonos"][1]["id"] is not None
        db.refresh(chat)
        assert (chat.cust_id, chat.link_source, chat.linked_by, chat.link_status) == (
            CLIENTE,
            "manual",
            active_user.id,
            "vinculado",
        )
        contacto = db.query(ClienteContacto).one()
        assert (contacto.cust_id, contacto.valor_normalizado, contacto.fuente) == (CLIENTE, "1100000003", "whatsapp")
        (a,) = _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO)
        assert (a.item_id, a.entidad_tipo, a.entidad_id, a.usuario_id) == (
            None,
            "whatsapp_chat",
            chat.id,
            active_user.id,
        )
        # The state before, with its note, time and author: what Deshacer puts back.
        assert a.valores_anteriores == {
            "estado": "prospecto",
            "cust_id": None,
            "nota": None,
            "estado_at": a.valores_anteriores["estado_at"],
            "estado_por": None,
        }
        assert a.valores_anteriores["estado_at"].startswith("2026-12-03T12:00:00")
        assert a.valores_nuevos == {"estado": "vinculado", "cust_id": CLIENTE, "contacto_id": contacto.id}
        assert len(_auditorias(db, TipoAccion.CLIENTE_CONTACTO_AGREGADO)) == 1
        # Linked: gone from both linkers.
        assert chat.id not in _ids(client.get(NUMEROS, headers=auth_headers).json())

    def test_a_phone_the_customer_already_has_is_not_added_again(self, client, db, auth_headers, chats, vincular):
        chats["viejo"].peer_phone = "5491140000001"  # GBP's cust_phone1 011 4000-0001
        db.flush()
        r = client.post(VINCULAR.format(chats["viejo"].id), json={"cust_id": CLIENTE}, headers=auth_headers)
        assert r.status_code == 200
        assert db.query(ClienteContacto).count() == 0

    def test_an_old_15_mobile_in_gbp_is_the_same_phone(self, client, db, auth_headers, chats, vincular):
        """gga on #2459: GBP's `011 15 4000-0001` and the chat 5491140000001 are one phone (`services.telefonos`)."""
        db.get(TBCustomer, (1, CLIENTE)).cust_phone1 = "011 15 4000-0001"
        chats["viejo"].peer_phone = "5491140000001"
        db.flush()
        r = client.post(VINCULAR.format(chats["viejo"].id), json={"cust_id": CLIENTE}, headers=auth_headers)
        assert r.status_code == 200
        assert db.query(ClienteContacto).count() == 0

    @pytest.mark.parametrize(
        "chat, cust_id, status",
        [
            ("vinculado", CLIENTE, 409),  # already linked: unlink first
            ("interno", CLIENTE, 409),  # our own number
            ("nuevo", 999, 404),  # unknown customer
        ],
    )
    def test_refusals(self, client, db, auth_headers, chats, vincular, chat, cust_id, status):
        r = client.post(VINCULAR.format(chats[chat].id), json={"cust_id": cust_id}, headers=auth_headers)
        assert r.status_code == status
        assert _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO) == []

    def test_a_customer_gone_before_the_answer_is_404_and_nothing_is_linked(
        self, client, db, auth_headers, chats, vincular, monkeypatch
    ):
        """gga on #2459: the customer leaves the company 1 mirror between the link and its answer. A 404 must not
        leave the link saved: the customer's data is read before the commit, so the link is undone."""
        chat = chats["nuevo"]
        db.commit()  # the fixtures stay; only what the request writes is undone
        from app.services import cliente_contacto

        real, llamadas = cliente_contacto.datos_clientes, []

        def se_fue_al_responder(db, ids):  # adding the contact still sees it; the answer's read does not
            llamadas.append(ids)
            return real(db, ids) if len(llamadas) == 1 else {}

        monkeypatch.setattr(cliente_contacto, "datos_clientes", se_fue_al_responder)
        r = client.post(VINCULAR.format(chat.id), json={"cust_id": CLIENTE}, headers=auth_headers)
        monkeypatch.undo()
        assert r.status_code == 404
        db.expire_all()
        assert (db.get(WhatsappChat, chat.id).link_status, db.get(WhatsappChat, chat.id).cust_id) == ("pendiente", None)
        assert _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO) == []
        assert db.query(ClienteContacto).count() == 0

    def test_unknown_or_group_chat_is_404(self, client, db, auth_headers, chats, vincular):
        grupo = db.query(WhatsappChat).filter(WhatsappChat.is_group.is_(True)).one()
        for chat_id in (grupo.id, 999999):
            r = client.post(VINCULAR.format(chat_id), json={"cust_id": CLIENTE}, headers=auth_headers)
            assert r.status_code == 404

    def test_a_concurrent_link_is_a_conflict(self, client, db, auth_headers, chats, vincular, monkeypatch):
        """Read as pending, another user links it to another customer, then this link: 409, theirs stays."""
        chat = chats["nuevo"]
        visto = WhatsappChat(
            id=chat.id,
            phone_id=chat.phone_id,
            peer_phone=chat.peer_phone,
            is_group=False,
            link_status="pendiente",
            last_inbound_at=chat.last_inbound_at,
        )
        chat.link_status, chat.cust_id = "vinculado", OTRO
        db.flush()
        from app.services import whatsapp_vinculos

        monkeypatch.setattr(whatsapp_vinculos, "chat_individual", lambda db, chat_id, usuario_id=None: visto)
        r = client.post(VINCULAR.format(chat.id), json={"cust_id": CLIENTE}, headers=auth_headers)
        monkeypatch.undo()
        assert r.status_code == 409
        db.refresh(chat)
        assert chat.cust_id == OTRO
        assert _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO) == []
        assert db.query(ClienteContacto).count() == 0

    def test_unlink_back_to_pending_keeps_the_contact(self, client, db, auth_headers, chats, vincular):
        chat = chats["nuevo"]
        client.post(VINCULAR.format(chat.id), json={"cust_id": CLIENTE}, headers=auth_headers)
        r = client.delete(VINCULO.format(chat.id), headers=auth_headers)
        assert r.status_code == 200, r.text
        db.refresh(chat)
        assert (chat.cust_id, chat.link_source, chat.link_status) == (None, None, "pendiente")
        assert db.query(ClienteContacto).count() == 1
        ultima = _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO)[-1]
        assert (ultima.valores_anteriores, ultima.valores_nuevos) == (
            {"estado": "vinculado", "cust_id": CLIENTE},
            {"estado": "pendiente", "cust_id": None},
        )
        assert client.delete(VINCULO.format(chat.id), headers=auth_headers).status_code == 409

    def test_undo_removes_the_contact_this_link_added(self, client, db, auth_headers, chats, vincular):
        chat = chats["nuevo"]
        client.post(VINCULAR.format(chat.id), json={"cust_id": CLIENTE}, headers=auth_headers)
        (agregado,) = db.query(ClienteContacto).all()
        r = client.delete(VINCULO.format(chat.id), params={"quitar_contacto": "true"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["estado"] == "pendiente"
        db.refresh(agregado)
        assert agregado.borrado_at is not None
        (borrado,) = _auditorias(db, TipoAccion.CLIENTE_CONTACTO_BORRADO)
        assert (borrado.valores_anteriores["contacto_id"], borrado.valores_nuevos) == (agregado.id, None)

    def test_undo_finds_the_contact_of_a_link_audited_before_the_entity_columns(
        self, client, db, auth_headers, chats, vincular
    ):
        # a row written before `entidad_tipo`/`entidad_id` and not backfilled yet: the chat id sits in `item_id`
        chat = chats["nuevo"]
        client.post(VINCULAR.format(chat.id), json={"cust_id": CLIENTE}, headers=auth_headers)
        (agregado,) = db.query(ClienteContacto).all()
        (vinculo,) = _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO)
        vinculo.item_id, vinculo.entidad_tipo, vinculo.entidad_id = chat.id, None, None
        db.commit()
        r = client.delete(VINCULO.format(chat.id), params={"quitar_contacto": "true"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        db.refresh(agregado)
        assert agregado.borrado_at is not None

    def test_undo_keeps_a_contact_the_link_did_not_add(self, client, db, auth_headers, chats, vincular):
        chat = chats["nuevo"]
        previo = ClienteContacto(
            cust_id=CLIENTE, tipo="telefono", valor="+5491100000001", valor_normalizado="1100000001", fuente="manual"
        )
        db.add(previo)
        db.commit()
        client.post(VINCULAR.format(chat.id), json={"cust_id": CLIENTE}, headers=auth_headers)
        r = client.delete(VINCULO.format(chat.id), params={"quitar_contacto": "true"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        db.refresh(previo)
        assert previo.borrado_at is None
        assert _auditorias(db, TipoAccion.CLIENTE_CONTACTO_BORRADO) == []

    def test_needs_its_permission(self, client, auth_headers, chats):
        r = client.post(VINCULAR.format(chats["nuevo"].id), json={"cust_id": CLIENTE}, headers=auth_headers)
        assert r.status_code == 403


class TestEstado:
    def test_marks_a_prospect_with_a_note_audited(self, client, db, auth_headers, chats, vincular, active_user):
        chat = chats["nuevo"]
        r = client.put(
            ESTADO.format(chat.id), json={"estado": "prospecto", "nota": "pidió precio"}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
        assert (r.json()["estado"], r.json()["nota"]) == ("prospecto", "pidió precio")
        db.refresh(chat)
        assert (chat.link_status, chat.link_status_by, chat.link_status_note) == (
            "prospecto",
            active_user.id,
            "pidió precio",
        )
        (a,) = _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO)
        assert (a.valores_anteriores, a.valores_nuevos) == (
            {"estado": "pendiente", "cust_id": None},
            {"estado": "prospecto", "cust_id": None, "nota": "pidió precio"},
        )

    def test_discarding_hides_it_until_it_writes_again(self, client, db, auth_headers, chats, vincular):
        chat = chats["nuevo"]
        assert (
            client.put(ESTADO.format(chat.id), json={"estado": "no_cliente"}, headers=auth_headers).status_code == 200
        )
        assert chat.id not in _ids(client.get(NUMEROS, headers=auth_headers).json())
        db.refresh(chat)
        chat.last_inbound_at = chat.link_status_at + timedelta(seconds=1)  # a new inbound message
        db.flush()
        items = client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).json()["items"]
        (fila,) = [i for i in items if i["chat_id"] == chat.id]
        assert fila["volvio_a_escribir"] is True

    def test_a_chat_that_wrote_again_can_be_discarded_again(self, client, db, auth_headers, chats, vincular):
        chat = chats["volvio"]
        r = client.put(ESTADO.format(chat.id), json={"estado": "no_cliente"}, headers=auth_headers)
        assert r.status_code == 200
        assert r.json()["volvio_a_escribir"] is False
        # The audit keeps the state the user saw (pending again), not the stored one.
        assert _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO)[-1].valores_anteriores == {
            "estado": "pendiente",
            "cust_id": None,
        }

    def test_back_to_pending(self, client, db, auth_headers, chats, vincular):
        r = client.put(ESTADO.format(chats["descartado"].id), json={"estado": "pendiente"}, headers=auth_headers)
        assert r.status_code == 200
        assert r.json()["estado"] == "pendiente"

    @pytest.mark.parametrize(
        "chat, estado, status",
        [
            ("vinculado", "prospecto", 409),  # unlink first
            ("interno", "no_cliente", 409),  # removed from the internal list instead
            ("nuevo", "pendiente", 409),  # already there
            ("nuevo", "vinculado", 422),  # linking names a customer
            ("nuevo", "interno", 422),
        ],
    )
    def test_refusals(self, client, db, auth_headers, chats, vincular, chat, estado, status):
        r = client.put(ESTADO.format(chats[chat].id), json={"estado": estado}, headers=auth_headers)
        assert r.status_code == status
        assert _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO) == []

    def test_a_concurrent_change_is_a_conflict(self, client, db, auth_headers, chats, vincular, monkeypatch):
        chat = chats["nuevo"]
        visto = WhatsappChat(
            id=chat.id, phone_id=chat.phone_id, peer_phone=chat.peer_phone, is_group=False, link_status="pendiente"
        )
        chat.link_status, chat.link_status_at = "prospecto", AHORA
        db.flush()
        from app.services import whatsapp_vinculos

        monkeypatch.setattr(whatsapp_vinculos, "chat_individual", lambda db, chat_id, usuario_id=None: visto)
        r = client.put(ESTADO.format(chat.id), json={"estado": "no_cliente"}, headers=auth_headers)
        monkeypatch.undo()
        assert r.status_code == 409
        db.refresh(chat)
        assert chat.link_status == "prospecto"
        assert _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO) == []


class TestAcceso:
    """Every endpoint is gated in the backend; the Internos tab is reachable with `whatsapp.config` alone."""

    def test_the_other_endpoints_need_whatsapp_vincular(self, client, auth_headers, chats):
        assert client.get(LISTA, headers=auth_headers).status_code == 403
        assert client.delete(VINCULO.format(chats["vinculado"].id), headers=auth_headers).status_code == 403
        r = client.put(ESTADO.format(chats["nuevo"].id), json={"estado": "prospecto"}, headers=auth_headers)
        assert r.status_code == 403

    def test_whatsapp_config_alone_reaches_only_the_internos_tab(
        self, client, auth_headers, chats, rol_ventas, grant_permiso
    ):
        grant_permiso(rol_ventas, "whatsapp.config")
        r = client.get(LISTA, params={"estado": "interno"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert _ids(r.json()["items"]) == [chats["interno"].id, chats["sugerido"].id]
        assert client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).status_code == 403
        assert client.get(LISTA, headers=auth_headers).status_code == 403
        assert client.get(NUMEROS, headers=auth_headers).status_code == 403


class TestInternoExacto:
    def test_an_internal_number_matches_only_the_same_full_digits(self, client, db, auth_headers, chats, vincular):
        """Never by suffix: an entry with fewer digits does not catch chats of other area codes."""
        db.add(WhatsappNumeroInterno(phone="00000001", label="Corto"))
        db.add(WhatsappNumeroInterno(phone="1100000002", label="Sin país"))
        db.flush()
        items = client.get(NUMEROS, headers=auth_headers).json()
        assert {chats["nuevo"].id, chats["viejo"].id} <= set(_ids(items))


class TestInternoExactoAlEscribir:
    """Linking and state changes use the same exact match as the lists: a shorter entry does not block them."""

    @pytest.fixture()
    def cortos(self, db):
        db.add(WhatsappNumeroInterno(phone="00000001", label="Corto"))
        db.add(WhatsappNumeroInterno(phone="1100000002", label="Sin país"))
        db.flush()

    def test_links(self, client, auth_headers, chats, vincular, cortos):
        r = client.post(VINCULAR.format(chats["nuevo"].id), json={"cust_id": CLIENTE}, headers=auth_headers)
        assert r.status_code == 200, r.text

    def test_changes_state(self, client, auth_headers, chats, vincular, cortos):
        r = client.put(ESTADO.format(chats["viejo"].id), json={"estado": "prospecto"}, headers=auth_headers)
        assert r.status_code == 200, r.text


def test_a_number_that_is_not_a_phone_contact_still_links(client, db, auth_headers, chats, vincular):
    """A short peer number cannot be kept as a contact (422 there): the link is done, no contact is added."""
    corto = chats["nuevo"]
    corto.peer_phone = "1234567"
    db.flush()
    r = client.post(VINCULAR.format(corto.id), json={"cust_id": CLIENTE}, headers=auth_headers)
    assert r.status_code == 200, r.text
    db.refresh(corto)
    assert (corto.link_status, corto.cust_id) == ("vinculado", CLIENTE)
    assert db.query(ClienteContacto).count() == 0


MISMO = "5491100000101"


@pytest.fixture()
def tres_lineas(db):
    """The same number wrote to three lines (General, Ventas Agus, Ventas Mati; Ventas Agus last) and to a fourth one
    where it is a familiar nobody may see (a mark without an owner). Invented numbers and names."""
    db.add_all(
        [
            TBCustomer(comp_id=1, cust_id=CLIENTE, cust_name="CLIENTE UNO"),
            TBCustomer(comp_id=1, cust_id=OTRO, cust_name="CLIENTE DOS"),
        ]
    )
    lineas = {s: WhatsappPhone(session=s, label=s.replace("_", " ")) for s in ("General", "Ventas_Agus", "Ventas_Mati")}
    oculta = WhatsappPhone(session="Familiar", label="Familiar")
    db.add_all([*lineas.values(), oculta])
    db.flush()

    def chat(phone, minutos):
        c = WhatsappChat(
            phone_id=phone.id,
            chat_key=MISMO,
            jid=f"{MISMO}@c.us",
            peer_phone=MISMO,
            contact_name="Cliente Repetido",
            is_group=False,
            last_message_at=AHORA - timedelta(minutes=minutos),
            last_inbound_at=AHORA - timedelta(minutes=minutos),
        )
        db.add(c)
        return c

    out = {
        "General": chat(lineas["General"], 30),
        "Ventas_Agus": chat(lineas["Ventas_Agus"], 10),
        "Ventas_Mati": chat(lineas["Ventas_Mati"], 20),
        "oculto": chat(oculta, 1),
    }
    db.add(WhatsappFamiliar(phone_id=oculta.id, numero=MISMO))
    db.flush()
    return out


def _visibles(tres_lineas):
    return [tres_lineas[k] for k in ("General", "Ventas_Agus", "Ventas_Mati")]


class TestUnNumeroEnVariasLineas:
    """A number that wrote to several lines is one row (its latest visible chat, "+N líneas"), and every action on it
    applies to all its chats the user may see; a hidden (familiar) chat is never listed nor touched."""

    def test_one_row_per_number_with_its_lines(self, client, auth_headers, tres_lineas, vincular):
        body = client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).json()
        assert [(i["chat_id"], i["telefono_whatsapp"], i["lineas"]) for i in body["items"]] == [
            (tres_lineas["Ventas_Agus"].id, "Ventas Agus", 3)
        ]
        assert body["total"] == 1
        assert body["conteos"]["pendiente"] == 1
        assert _ids(client.get(NUMEROS, headers=auth_headers).json()) == [tres_lineas["Ventas_Agus"].id]

    def test_linking_links_every_visible_chat_of_the_number(self, client, db, auth_headers, tres_lineas, vincular):
        r = client.post(VINCULAR.format(tres_lineas["General"].id), json={"cust_id": CLIENTE}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["numero"]["lineas"] == 3
        for chat in tres_lineas.values():
            db.refresh(chat)
        assert [(c.link_status, c.cust_id) for c in _visibles(tres_lineas)] == [("vinculado", CLIENTE)] * 3
        assert (tres_lineas["oculto"].link_status, tres_lineas["oculto"].cust_id) == ("pendiente", None)
        assert db.query(ClienteContacto).count() == 1
        auditados = {a.entidad_id for a in _auditorias(db, TipoAccion.WHATSAPP_CHAT_ESTADO)}
        assert auditados == {c.id for c in _visibles(tres_lineas)}
        assert client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).json()["items"] == []

    def test_undo_unlinks_every_chat_and_removes_the_contact_once(
        self, client, db, auth_headers, tres_lineas, vincular
    ):
        client.post(VINCULAR.format(tres_lineas["General"].id), json={"cust_id": CLIENTE}, headers=auth_headers)
        r = client.delete(
            VINCULO.format(tres_lineas["Ventas_Mati"].id), params={"quitar_contacto": "true"}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
        for chat in tres_lineas.values():
            db.refresh(chat)
        assert [(c.link_status, c.cust_id) for c in _visibles(tres_lineas)] == [("pendiente", None)] * 3
        assert db.query(ClienteContacto).one().borrado_at is not None
        assert len(_auditorias(db, TipoAccion.CLIENTE_CONTACTO_BORRADO)) == 1

    def test_a_state_applies_to_every_visible_chat(self, client, db, auth_headers, tres_lineas, vincular):
        r = client.put(
            ESTADO.format(tres_lineas["Ventas_Agus"].id),
            json={"estado": "no_cliente", "nota": "Spam"},
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        for chat in tres_lineas.values():
            db.refresh(chat)
        assert [(c.link_status, c.link_status_note) for c in _visibles(tres_lineas)] == [("no_cliente", "Spam")] * 3
        assert (tres_lineas["oculto"].link_status, tres_lineas["oculto"].link_status_note) == ("pendiente", None)
        assert client.get(LISTA, params={"estado": "no_cliente"}, headers=auth_headers).json()["conteos"] == {
            "pendiente": 0,
            "prospecto": 0,
            "no_cliente": 1,
            "interno": 0,
        }


def test_a_number_on_one_line_is_listed_as_before(client, auth_headers, chats, vincular):
    """The single-line case is unchanged: every number its own row, one line each, same order and counts."""
    body = client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).json()
    assert [(i["chat_id"], i["lineas"]) for i in body["items"]] == [
        (chats[k].id, 1) for k in ("nuevo", "sugerido", "volvio", "viejo")
    ]
    assert body["conteos"] == {"pendiente": 4, "prospecto": 1, "no_cliente": 1, "interno": 2}


def test_undo_reverts_only_the_chats_that_link_linked(client, db, auth_headers, tres_lineas, vincular):
    """General was linked before (another link): linking the number now links the other lines, and its Deshacer
    unlinks only those, never the older link."""
    general = tres_lineas["General"]
    general.link_status, general.cust_id, general.linked_at = "vinculado", CLIENTE, AHORA - timedelta(days=1)
    db.flush()
    agus = tres_lineas["Ventas_Agus"]
    assert client.post(VINCULAR.format(agus.id), json={"cust_id": CLIENTE}, headers=auth_headers).status_code == 200
    r = client.delete(VINCULO.format(agus.id), params={"quitar_contacto": "true"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    for chat in tres_lineas.values():
        db.refresh(chat)
    assert [(c.link_status, c.cust_id) for c in _visibles(tres_lineas)] == [
        ("vinculado", CLIENTE),
        ("pendiente", None),
        ("pendiente", None),
    ]
    assert db.query(ClienteContacto).one().borrado_at is not None


def _estados(db, tres_lineas):
    for chat in tres_lineas.values():
        db.refresh(chat)
    return [(c.link_status, c.link_status_note, c.cust_id) for c in _visibles(tres_lineas)]


@pytest.mark.parametrize(
    "general, agus",
    [
        (("prospecto", "Llama el lunes"), ("pendiente", None)),
        (("no_cliente", "Spam"), ("prospecto", None)),
    ],
)
def test_undo_puts_each_chat_back_in_its_own_state_with_its_note(
    client, db, auth_headers, tres_lineas, vincular, general, agus
):
    """Deshacer is server side: every chat the link linked goes back to the state and note it had before."""
    for chat, (estado, nota) in ((tres_lineas["General"], general), (tres_lineas["Ventas_Agus"], agus)):
        chat.link_status, chat.link_status_note, chat.link_status_at = estado, nota, AHORA
    db.flush()
    antes = _estados(db, tres_lineas)
    agus_id = tres_lineas["Ventas_Agus"].id
    assert client.post(VINCULAR.format(agus_id), json={"cust_id": CLIENTE}, headers=auth_headers).status_code == 200
    r = client.delete(VINCULO.format(agus_id), params={"quitar_contacto": "true"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert (r.json()["estado"], r.json()["nota"]) == agus
    assert _estados(db, tres_lineas) == antes


def test_a_familiar_chat_is_never_the_row_nor_blocks_a_link(
    client, db, auth_headers, tres_lineas, vincular, active_user
):
    """The line owner sees his familiar chat with the number (the latest one): the row is still the latest
    non-familiar chat, linking it never 409s, and the familiar chat is not touched."""
    familiar = tres_lineas["oculto"]
    db.get(WhatsappPhone, familiar.phone_id).owner_usuario_id = active_user.id
    db.query(WhatsappFamiliar).update({"duenio_usuario_id": active_user.id})
    db.flush()
    (fila,) = client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).json()["items"]
    # The familiar chat never reaches the linker: not the row, not one of its lines.
    assert (fila["chat_id"], fila["lineas"]) == (tres_lineas["Ventas_Agus"].id, 3)
    r = client.post(VINCULAR.format(fila["chat_id"]), json={"cust_id": CLIENTE}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["numero"]["lineas"] == 3  # the same count as the list
    db.refresh(familiar)
    assert (familiar.link_status, familiar.cust_id) == ("pendiente", None)
    assert [e[0] for e in _estados(db, tres_lineas)] == ["vinculado"] * 3


def test_a_number_is_in_every_tab_one_of_its_chats_is_in(client, db, auth_headers, tres_lineas, vincular):
    """Ventas Agus (the latest) is linked, Ventas Mati a prospect and General still pending: the number stays in
    Pendientes (by its General chat) and in Prospectos (by Ventas Mati), counted once in each."""
    agus, mati, general = tres_lineas["Ventas_Agus"], tres_lineas["Ventas_Mati"], tres_lineas["General"]
    agus.link_status, agus.cust_id = "vinculado", CLIENTE
    mati.link_status, mati.link_status_at = "prospecto", AHORA
    db.flush()
    pendientes = client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).json()
    assert [(i["chat_id"], i["lineas"]) for i in pendientes["items"]] == [(general.id, 3)]
    assert _ids(client.get(LISTA, params={"estado": "prospecto"}, headers=auth_headers).json()["items"]) == [mati.id]
    assert {k: pendientes["conteos"][k] for k in ("pendiente", "prospecto")} == {"pendiente": 1, "prospecto": 1}
    assert _ids(client.get(NUMEROS, headers=auth_headers).json()) == [mati.id]


def test_unlinking_touches_only_the_chats_linked_to_that_customer(client, db, auth_headers, tres_lineas, vincular):
    general = tres_lineas["General"]
    general.link_status, general.cust_id = "vinculado", OTRO
    db.flush()
    agus = tres_lineas["Ventas_Agus"]
    assert client.post(VINCULAR.format(agus.id), json={"cust_id": CLIENTE}, headers=auth_headers).status_code == 200
    assert client.delete(VINCULO.format(agus.id), headers=auth_headers).status_code == 200
    assert [(e[0], e[2]) for e in _estados(db, tres_lineas)] == [
        ("vinculado", OTRO),
        ("pendiente", None),
        ("pendiente", None),
    ]


def _familiar_del_dueno(db, tres_lineas, active_user):
    """The fourth line's familiar chat becomes the line owner's own (he sees it)."""
    familiar = tres_lineas["oculto"]
    db.get(WhatsappPhone, familiar.phone_id).owner_usuario_id = active_user.id
    db.query(WhatsappFamiliar).update({"duenio_usuario_id": active_user.id})
    db.flush()
    return familiar


def test_a_familiar_chat_never_reaches_the_linker(client, db, auth_headers, tres_lineas, vincular, active_user):
    """Even for the line owner: General linked and his familiar chat pending, the number is in no pending row; a
    number that only wrote to his familiar line is not listed at all."""
    familiar = _familiar_del_dueno(db, tres_lineas, active_user)
    for k in ("General", "Ventas_Agus", "Ventas_Mati"):
        tres_lineas[k].link_status, tres_lineas[k].cust_id = "vinculado", CLIENTE
    db.flush()
    pendientes = client.get(LISTA, params={"estado": "pendiente"}, headers=auth_headers).json()
    assert familiar.id not in _ids(pendientes["items"]) and pendientes["conteos"]["pendiente"] == 0
    assert familiar.id not in _ids(client.get(NUMEROS, headers=auth_headers).json())
    for chat in _visibles(tres_lineas):
        db.delete(chat)
    db.flush()
    for estado in ("pendiente", "prospecto", "no_cliente", "interno"):
        assert client.get(LISTA, params={"estado": estado}, headers=auth_headers).json()["items"] == []


def test_a_familiar_chat_state_cannot_change(client, db, auth_headers, tres_lineas, vincular, active_user):
    familiar = _familiar_del_dueno(db, tres_lineas, active_user)
    r = client.put(ESTADO.format(familiar.id), json={"estado": "prospecto"}, headers=auth_headers)
    assert (r.status_code, r.json()["codigo"]) == (409, "chat_familiar")
    db.refresh(familiar)
    assert familiar.link_status == "pendiente"


def test_linking_and_unlinking_tell_the_open_inboxes_on_every_line(
    client, db, auth_headers, chats, vincular, monkeypatch
):
    """The chat's seller changes with its customer: the top bar's two counts follow (owner 23/12)."""
    avisados: list = []
    monkeypatch.setattr(live, "publish_assigned", lambda db, ids: avisados.append(ids))
    chat = chats["nuevo"]
    # The same number on another line of ours is linked with it: its readers may not see the chat of the address.
    other = WhatsappPhone(session="Otra_Prueba", label="Otra")
    db.add(other)
    db.flush()
    twin = WhatsappChat(
        phone_id=other.id, chat_key=chat.chat_key, jid=chat.jid, peer_phone=chat.peer_phone, is_group=False
    )
    db.add(twin)
    db.flush()
    both = sorted([chat.id, twin.id])
    assert client.post(VINCULAR.format(chat.id), json={"cust_id": 999}, headers=auth_headers).status_code == 404
    assert avisados == []
    assert client.post(VINCULAR.format(chat.id), json={"cust_id": CLIENTE}, headers=auth_headers).status_code == 200
    assert client.delete(VINCULO.format(chat.id), headers=auth_headers).status_code == 200
    assert [sorted(ids) for ids in avisados] == [both, both]
