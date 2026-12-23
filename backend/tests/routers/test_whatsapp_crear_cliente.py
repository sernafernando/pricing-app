"""WhatsApp "Crear cliente" (owner 23/12: "habría que hacer un botón que precargue el cliente para que haga la carga en
odoo y pricing" / "y si se carga se auto vincule"): what the chat offers to preload (`GET /whatsapp/chats/{id}/alta`)
and the link of the chat to the customer its create made, right away or when an unconfirmed create ends later.
GBP and Odoo are faked. Every name, number and document here is invented."""

# ruff: noqa: F811 -- the fixtures are imported and used by name

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from app.models.cliente_contacto import ClienteContacto
from app.models.odoo_cliente import ALTA_INCIERTA, AltaClienteEnCurso, OdooCliente
from app.models.tb_customer import TBCustomer
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappMessage
from app.services import whatsapp_alta, whatsapp_vinculos
from app.services.whatsapp import live
from app.services.gbp.clientes import GbpAltaIncierta, GbpAltaRechazada
from app.workers.handlers.odoo_clientes import OdooClientesHandler
from tests.api.endpoints.test_clientes_alta import (  # noqa: F401 - fixtures
    NUEVO,
    URL,
    _cuerpo,
    catalogos,
    con_permiso,
    erp,
    gbp,
    habilitada,
    odoo,
    vendedores,
)
from tests.routers.test_whatsapp_bandeja import AHORA, bandeja, solo_ver, ver  # noqa: F401
from tests.workers.handlers.test_odoo_clientes import MODULO, _ctx, _Sesiones

ALTA = "/api/whatsapp/chats/{}/alta"
DOCUMENTO = "12345678"


@pytest.fixture()
def vincular(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "whatsapp.vincular")


def _mensaje(db, chat, clave: str, body: str, hace: int = 1, **extra) -> None:
    extra.setdefault("from_me", False)
    db.add(
        WhatsappMessage(
            waha_id=clave,
            phone_id=chat.phone_id,
            chat_id=chat.id,
            ts=AHORA - timedelta(minutes=hace),
            body=body,
            has_media=False,
            **extra,
        )
    )
    db.flush()


def _chat(db, chat_id: int) -> WhatsappChat:
    db.expire_all()
    return db.get(WhatsappChat, chat_id)


class TestSugerencias:
    def _pedir(self, client, auth_headers, chat):
        r = client.get(ALTA.format(chat.id), headers=auth_headers)
        assert r.status_code == 200, r.text
        return r.json()

    def test_offers_what_the_customer_wrote_newest_first_without_repeats(
        self, client, db, auth_headers, bandeja, ver, vincular
    ):
        chat = bandeja["suelto"]
        _mensaje(db, chat, "s1", "Mi DNI es 30.111.222, gracias", 50)
        _mensaje(db, chat, "s2", "facturame al CUIT 20-12345678-6 y mandalo a Ana@Example.com.", 40)
        _mensaje(db, chat, "s3", "20123456786", 30)
        _mensaje(db, chat, "s4", "28999888", 20)

        assert self._pedir(client, auth_headers, chat) == {
            "clientes": [],
            "documentos": [
                {"tipo": "DNI", "numero": "28999888"},
                {"tipo": "CUIT", "numero": "20123456786"},
                {"tipo": "DNI", "numero": "30111222"},
            ],
            "emails": ["ana@example.com"],
            "alta_pendiente": None,
        }

    @pytest.mark.parametrize(
        "body,extra",
        [
            ("Nuestro CUIT es 20-12345678-6, mail ventas@example.com", {"from_me": True}),
            ("DNI 30111222", {"revoked_at": AHORA}),
            ("llamame al 1123456789", {}),
            ("El CUIT es 20-12345678-9", {}),  # wrong check digit
            ("sale $ 12.500.000 o 12.500.000 en cuotas", {}),
            ("pedido 45678901 del lunes", {}),
        ],
    )
    def test_never_offers_ours_deleted_ones_or_other_numbers(
        self, client, db, auth_headers, bandeja, ver, vincular, body, extra
    ):
        _mensaje(db, bandeja["suelto"], "s1", body, **extra)
        r = self._pedir(client, auth_headers, bandeja["suelto"])
        assert (r["documentos"], r["emails"]) == ([], [])

    def test_a_huge_message_without_spaces_does_not_stall_the_server(
        self, client, db, auth_headers, bandeja, ver, vincular
    ):
        _mensaje(db, bandeja["suelto"], "s1", "a" * 60_000)
        inicio = time.perf_counter()
        assert self._pedir(client, auth_headers, bandeja["suelto"])["emails"] == []
        assert time.perf_counter() - inicio < 1.5

    def test_the_customers_that_already_have_the_phone(self, client, db, auth_headers, bandeja, ver, vincular):
        # The chat's number is 5491100000004: written another way in GBP, and kept as our own contact.
        db.add_all(
            [
                TBCustomer(comp_id=1, cust_id=310, cust_name="POR GBP", cust_cellphone="011 15-0000-0004"),
                TBCustomer(comp_id=1, cust_id=320, cust_name="POR CONTACTO"),
                TBCustomer(comp_id=1, cust_id=330, cust_name="DE OTRO NUMERO", cust_phone1="351 000-0004"),
                ClienteContacto(
                    cust_id=320,
                    tipo="telefono",
                    valor="+5491100000004",
                    valor_normalizado="1100000004",
                    fuente="manual",
                ),
            ]
        )
        db.flush()
        assert self._pedir(client, auth_headers, bandeja["suelto"])["clientes"] == [
            {"cust_id": 310, "nombre": "POR GBP"},
            {"cust_id": 320, "nombre": "POR CONTACTO"},
        ]

    def test_needs_to_link_and_to_read(self, client, auth_headers, bandeja, rol_ventas, grant_permiso):
        url = ALTA.format(bandeja["suelto"].id)
        grant_permiso(rol_ventas, "whatsapp.vincular")
        assert client.get(url, headers=auth_headers).status_code == 403

    def test_needs_to_link(self, client, auth_headers, bandeja, ver):
        assert client.get(ALTA.format(bandeja["suelto"].id), headers=auth_headers).status_code == 403

    def test_a_chat_the_user_cannot_read_is_404(self, client, auth_headers, bandeja, solo_ver, vincular):
        assert client.get(ALTA.format(bandeja["de_beto"].id), headers=auth_headers).status_code == 404


@pytest.fixture()
def crear(client, auth_headers, con_permiso, catalogos, habilitada, gbp, erp, odoo):
    return lambda **cambios: client.post(URL, json=_cuerpo(**cambios), headers=auth_headers)


class TestCrearYVincular:
    def test_the_create_links_the_chat_by_itself(self, crear, db, bandeja, vincular, active_user) -> None:
        chat = bandeja["suelto"]

        r = crear(whatsapp_chat_id=chat.id)

        assert r.status_code == 201, r.text
        assert r.json()["chat_vinculado"] == chat.id
        fila = _chat(db, chat.id)
        assert (fila.cust_id, fila.link_status, fila.linked_by) == (NUEVO, "vinculado", active_user.id)
        # The chat's phone is kept as a contact of the customer, as any other link does (Pricing sees it at once).
        assert db.query(ClienteContacto).filter_by(cust_id=NUEVO, fuente="whatsapp").count() == 1

    def test_without_a_chat_nothing_is_linked(self, crear, db, bandeja, vincular) -> None:
        r = crear()
        assert r.status_code == 201 and r.json()["chat_vinculado"] is None
        assert db.query(WhatsappChat).filter(WhatsappChat.cust_id == NUEVO).count() == 0

    @pytest.mark.parametrize("caso", ["interno", "familiar", "inexistente"])
    def test_a_chat_that_cannot_be_linked_never_undoes_the_customer(self, crear, db, bandeja, vincular, gbp, caso):
        chat = bandeja["interno" if caso == "interno" else "suelto"]
        chat_id, antes = chat.id, chat.cust_id
        if caso == "familiar":
            db.add(WhatsappFamiliar(phone_id=chat.phone_id, numero=chat.peer_phone))
            db.commit()

        r = crear(whatsapp_chat_id=999_999 if caso == "inexistente" else chat_id)

        assert r.status_code == 201, r.text
        assert r.json()["cust_id"] == NUEVO and r.json()["chat_vinculado"] is None
        assert len(gbp.altas) == 1
        assert _chat(db, chat_id).cust_id == antes
        assert db.get(OdooCliente, NUEVO) is not None

    def test_without_the_permission_to_link_the_customer_is_created_and_the_chat_is_not(self, crear, db, bandeja):
        r = crear(whatsapp_chat_id=bandeja["suelto"].id)
        assert r.status_code == 201 and r.json()["chat_vinculado"] is None
        assert _chat(db, bandeja["suelto"].id).cust_id is None


OTRO_DOCUMENTO = {"documento_tipo": "CUIT", "documento": "20-12345678-6"}


def _en_otra_linea(db, bandeja) -> WhatsappChat:
    """The number of `suelto` on Beto's line."""
    chat = bandeja["suelto"]
    otro = WhatsappChat(
        phone_id=bandeja["de_beto"].phone_id,
        chat_key=chat.peer_phone,
        jid=chat.jid,
        peer_phone=chat.peer_phone,
        is_group=False,
        last_message_at=AHORA,
        link_status="pendiente",
    )
    db.add(otro)
    db.commit()
    return otro


class TestUnAltaPorChat:
    """One create at a time per number (review B1): GBP cannot undo a second customer."""

    def _detalle(self, client, auth_headers, chat_id):
        r = client.get(f"/api/whatsapp/chats/{chat_id}", headers=auth_headers)
        assert r.status_code == 200, r.text
        return r.json()["alta_pendiente"]

    def _en_curso(self, db, chat_id, usuario_id, documento=DOCUMENTO, hace=timedelta(0)) -> None:
        momento = datetime.now(UTC) - hace
        db.add(
            AltaClienteEnCurso(
                documento=documento,
                datos={"documento_tipo": "DNI", "whatsapp_chat_id": chat_id},
                creado_por_usuario_id=usuario_id,
                creado_el=momento,
                actualizado_el=momento,
            )
        )
        db.commit()

    @pytest.mark.parametrize("otra_linea", [False, True])
    def test_a_second_person_with_another_document_is_told_who_is_creating_it(
        self, client, auth_headers, crear, db, bandeja, ver, vincular, gbp, active_user, otra_linea
    ) -> None:
        self._en_curso(db, bandeja["suelto"].id, active_user.id)
        chat_id = _en_otra_linea(db, bandeja).id if otra_linea else bandeja["suelto"].id

        r = crear(**OTRO_DOCUMENTO, whatsapp_chat_id=chat_id)

        assert (r.status_code, r.json()["codigo"]) == (409, "chat_con_alta_pendiente")
        assert active_user.nombre in r.json()["detail"]
        assert gbp.altas == []
        assert db.query(AltaClienteEnCurso).count() == 1
        pendiente = self._detalle(client, auth_headers, chat_id)
        assert pendiente.pop("creado_el")
        assert pendiente == {
            "documento_tipo": "DNI",
            "documento": DOCUMENTO,
            "estado": "en_curso",
            "creado_por": active_user.nombre,
        }
        assert client.get(ALTA.format(chat_id), headers=auth_headers).json()["alta_pendiente"]["estado"] == "en_curso"

    def test_a_retry_with_another_document_after_an_unknown_outcome_is_refused(
        self, client, auth_headers, crear, db, bandeja, ver, vincular, gbp
    ) -> None:
        chat_id = bandeja["suelto"].id
        gbp.resultado = GbpAltaIncierta("sin respuesta")
        assert crear(whatsapp_chat_id=chat_id).status_code == 503

        r = crear(**OTRO_DOCUMENTO, whatsapp_chat_id=chat_id)

        assert (r.status_code, r.json()["codigo"]) == (409, "chat_con_alta_pendiente")
        assert len(gbp.altas) == 1
        assert self._detalle(client, auth_headers, chat_id)["estado"] == "por_confirmar"

    def test_a_create_that_died_is_shown_as_to_be_confirmed(
        self, client, auth_headers, db, bandeja, ver, vincular, active_user
    ) -> None:
        self._en_curso(db, bandeja["suelto"].id, active_user.id, hace=timedelta(hours=1))
        assert self._detalle(client, auth_headers, bandeja["suelto"].id)["estado"] == "por_confirmar"

    def test_the_same_document_keeps_its_own_answer(self, crear, db, bandeja, vincular, active_user) -> None:
        self._en_curso(db, bandeja["suelto"].id, active_user.id)
        assert crear(whatsapp_chat_id=bandeja["suelto"].id).json()["codigo"] == "alta_en_curso"

    def test_a_create_gbp_refuses_frees_the_chat(
        self, client, auth_headers, crear, db, bandeja, ver, vincular, gbp
    ) -> None:
        chat_id = bandeja["suelto"].id
        gbp.resultado = GbpAltaRechazada("no", codigo=-4)
        assert crear(whatsapp_chat_id=chat_id).status_code == 502
        assert self._detalle(client, auth_headers, chat_id) is None

        gbp.resultado = NUEVO
        assert crear(**OTRO_DOCUMENTO, whatsapp_chat_id=chat_id).status_code == 201

    def test_a_chat_already_linked_creates_nothing(self, crear, db, bandeja, vincular, gbp) -> None:
        r = crear(whatsapp_chat_id=bandeja["gbp"].id)
        assert (r.status_code, r.json()["codigo"]) == (409, "chat_ya_vinculado")
        assert "N° 100" in r.json()["detail"] and "FERRETERIA EL TALLER SRL" in r.json()["detail"]
        assert gbp.altas == [] and db.query(AltaClienteEnCurso).count() == 0

    def test_without_the_permission_to_link_it_is_refused_without_naming_anyone(
        self, crear, db, bandeja, active_user
    ) -> None:
        self._en_curso(db, bandeja["suelto"].id, active_user.id, documento="99999999")
        pendiente = crear(whatsapp_chat_id=bandeja["suelto"].id)
        vinculado = crear(whatsapp_chat_id=bandeja["gbp"].id)
        assert (pendiente.status_code, vinculado.status_code) == (409, 409)
        assert active_user.nombre not in pendiente.json()["detail"] and "99999999" not in pendiente.json()["detail"]
        assert "FERRETERIA" not in vinculado.json()["detail"]

    def test_a_chat_the_user_cannot_read_is_refused_without_naming_anyone(
        self, crear, db, bandeja, solo_ver, vincular, active_user, gbp
    ) -> None:
        self._en_curso(db, bandeja["de_beto"].id, active_user.id, documento="99999999")
        r = crear(whatsapp_chat_id=bandeja["de_beto"].id)
        assert (r.status_code, r.json()["codigo"]) == (409, "chat_con_alta_pendiente")
        assert active_user.nombre not in r.json()["detail"]
        assert gbp.altas == []

    def test_a_create_that_ends_during_the_check_is_seen_as_linked(
        self, crear, db, bandeja, vincular, active_user, gbp, monkeypatch
    ) -> None:
        """The other create links the chat and frees its claim, in one commit, between the two reads."""
        chat_id = bandeja["suelto"].id
        self._en_curso(db, chat_id, active_user.id, documento="99999999")
        leer = {n: getattr(whatsapp_alta, n) for n in ("cliente_del_chat", "reclamo_del_numero")}
        lecturas = []

        def leida(nombre):
            def lectura(sesion, *args, **kwargs):
                if len(lecturas) == 1:
                    sesion.query(AltaClienteEnCurso).delete()
                    sesion.query(WhatsappChat).filter_by(id=chat_id).update(
                        {"cust_id": 100, "link_status": "vinculado"}
                    )
                lecturas.append(nombre)
                return leer[nombre](sesion, *args, **kwargs)

            return lectura

        for nombre in leer:
            monkeypatch.setattr(whatsapp_alta, nombre, leida(nombre))
        assert crear(whatsapp_chat_id=chat_id).status_code == 409
        assert gbp.altas == []

    def test_only_who_may_link_sees_the_pending_create(
        self, client, auth_headers, db, bandeja, ver, active_user
    ) -> None:
        self._en_curso(db, bandeja["suelto"].id, active_user.id)
        assert self._detalle(client, auth_headers, bandeja["suelto"].id) is None

    def test_another_number_is_not_blocked(self, crear, db, bandeja, vincular, active_user) -> None:
        self._en_curso(db, bandeja["de_beto"].id, active_user.id, documento="99999999")
        assert crear(whatsapp_chat_id=bandeja["suelto"].id).status_code == 201


@pytest.fixture()
def avisos(db, monkeypatch) -> list:
    """The chats told to the open inboxes, each notice with whether its link was already committed."""
    llamadas = []

    def publicar(sesion, chat_ids):
        sesion.rollback()  # a link not committed yet would be lost here
        duenos = sesion.query(WhatsappChat.cust_id).filter(WhatsappChat.id.in_(chat_ids))
        llamadas.append((sorted(chat_ids), all(cust_id == NUEVO for (cust_id,) in duenos)))

    monkeypatch.setattr(live, "publish_assigned", publicar)
    return llamadas


class TestAltaQueTerminaDespues:
    """The create answered `gbp_incierto`: its claim keeps the chat, and whoever ends it links it."""

    def _incierta(self, crear, gbp, chat) -> None:
        gbp.resultado = GbpAltaIncierta("sin respuesta")
        r = crear(whatsapp_chat_id=chat.id)
        assert (r.status_code, r.json()["codigo"]) == (503, "gbp_incierto")

    def _fila_gbp(self, cust_id: int = NUEVO) -> dict:
        return {"comp_id": 1, "cust_id": cust_id, "cust_taxNumber": DOCUMENTO, "cust_name": f"EN GBP {cust_id}"}

    def _correr(self, db) -> None:
        db.get(AltaClienteEnCurso, DOCUMENTO).proximo_intento_el = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
        with patch(MODULO, _Sesiones(db)):
            assert OdooClientesHandler().run(_ctx()).success

    def test_the_worker_links_it_when_gbp_confirms(self, crear, db, bandeja, vincular, gbp, erp, active_user):
        chat_id = bandeja["suelto"].id
        self._incierta(crear, gbp, bandeja["suelto"])
        assert _chat(db, chat_id).cust_id is None

        erp.filas = [self._fila_gbp()]
        self._correr(db)

        fila = _chat(db, chat_id)
        assert (fila.cust_id, fila.linked_by) == (NUEVO, active_user.id)
        assert db.get(AltaClienteEnCurso, DOCUMENTO) is None
        assert len(gbp.altas) == 1

    def test_a_worker_that_dies_while_linking_leaves_the_create_to_the_next_run(
        self, crear, db, bandeja, vincular, gbp, erp, monkeypatch
    ) -> None:
        class Muerte(BaseException):
            pass

        def muere(*_a, **_k):
            raise Muerte

        chat_id = bandeja["suelto"].id
        self._incierta(crear, gbp, bandeja["suelto"])
        erp.filas = [self._fila_gbp()]
        with monkeypatch.context() as m:
            m.setattr(whatsapp_vinculos, "vincular", muere)
            with pytest.raises(Muerte):
                self._correr(db)
        db.rollback()
        assert db.get(AltaClienteEnCurso, DOCUMENTO) is not None
        assert db.get(OdooCliente, NUEVO) is None

        self._correr(db)
        assert _chat(db, chat_id).cust_id == NUEVO

    def test_a_link_that_breaks_never_blocks_the_customer(
        self, crear, db, bandeja, vincular, gbp, erp, monkeypatch
    ) -> None:
        def falla(sesion, *_a, **_k):
            sesion.query(WhatsappChat).update({"cust_id": 1})
            raise RuntimeError("boom")

        chat_id = bandeja["suelto"].id
        self._incierta(crear, gbp, bandeja["suelto"])
        erp.filas = [self._fila_gbp()]
        monkeypatch.setattr(whatsapp_vinculos, "vincular", falla)
        self._correr(db)
        assert db.get(OdooCliente, NUEVO) is not None
        assert _chat(db, chat_id).cust_id is None

    def test_the_worker_never_moves_a_chat_linked_meanwhile(self, crear, db, bandeja, vincular, gbp, erp) -> None:
        chat = bandeja["suelto"]
        self._incierta(crear, gbp, chat)
        chat.cust_id, chat.link_status = 100, "vinculado"
        db.commit()

        erp.filas = [self._fila_gbp()]
        self._correr(db)

        assert _chat(db, chat.id).cust_id == 100
        assert db.get(OdooCliente, NUEVO) is not None

    @pytest.mark.parametrize("ya_en_pricing", [False, True])
    def test_resolving_it_from_the_screen_links_it(
        self, client, auth_headers, crear, db, bandeja, vincular, gbp, erp, ya_en_pricing
    ) -> None:
        chat_id = bandeja["suelto"].id
        self._incierta(crear, gbp, bandeja["suelto"])
        if ya_en_pricing:
            fila = OdooCliente.desde_gbp(
                NUEVO, origen="alta", nombre="Ya Cargado", documento_tipo="DNI", documento="87654321"
            )
            db.add_all([fila, TBCustomer(comp_id=1, cust_id=NUEVO, cust_name="YA CARGADO")])
            db.commit()
        erp.filas = [self._fila_gbp()]

        r = client.post(
            f"{URL}/pendiente/resolver",
            json={"documento": DOCUMENTO, "accion": "vincular", "cust_id": NUEVO},
            headers=auth_headers,
        )

        assert r.status_code == 200, r.text
        assert r.json()["cliente"]["chat_vinculado"] == chat_id
        assert _chat(db, chat_id).cust_id == NUEVO

    def test_a_create_gbp_never_made_links_nothing(self, crear, db, bandeja, vincular, gbp, erp) -> None:
        self._incierta(crear, gbp, bandeja["suelto"])
        reclamo = db.get(AltaClienteEnCurso, DOCUMENTO)
        assert reclamo.estado == ALTA_INCIERTA
        reclamo.creado_el = datetime.now(UTC) - timedelta(hours=2)
        self._correr(db)
        assert db.get(AltaClienteEnCurso, DOCUMENTO) is None
        assert _chat(db, bandeja["suelto"].id).cust_id is None


class TestAvisoALasOtrasPantallas:
    """The automatic link tells the open inboxes and top bars, like the link made by hand (review A2)."""

    _incierta = TestAltaQueTerminaDespues._incierta
    _fila_gbp = TestAltaQueTerminaDespues._fila_gbp
    _correr = TestAltaQueTerminaDespues._correr

    def test_the_create_tells_every_line_of_the_number(self, crear, db, bandeja, vincular, avisos) -> None:
        otro = _en_otra_linea(db, bandeja)
        ids = sorted([bandeja["suelto"].id, otro.id])
        assert crear(whatsapp_chat_id=bandeja["suelto"].id).status_code == 201
        assert avisos == [(ids, True)]

    def test_the_worker_tells_it(self, crear, db, bandeja, vincular, gbp, erp, avisos) -> None:
        chat_id = bandeja["suelto"].id
        self._incierta(crear, gbp, bandeja["suelto"])
        erp.filas = [self._fila_gbp()]
        self._correr(db)
        assert avisos == [([chat_id], True)]

    def test_the_resolution_tells_it(
        self, client, auth_headers, crear, db, bandeja, vincular, gbp, erp, avisos
    ) -> None:
        chat_id = bandeja["suelto"].id
        self._incierta(crear, gbp, bandeja["suelto"])
        erp.filas = [self._fila_gbp()]
        cuerpo = {"documento": DOCUMENTO, "accion": "vincular", "cust_id": NUEVO}
        r = client.post(f"{URL}/pendiente/resolver", json=cuerpo, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert avisos == [([chat_id], True)]

    def test_nothing_linked_tells_nobody(self, crear, db, bandeja, avisos) -> None:
        assert crear(whatsapp_chat_id=bandeja["suelto"].id).status_code == 201  # no permission to link
        assert avisos == []

    def test_a_notice_that_fails_never_fails_the_create(self, crear, db, bandeja, vincular, monkeypatch) -> None:
        def falla(*_a):
            raise RuntimeError("boom")

        monkeypatch.setattr(live, "publish_assigned", falla)
        r = crear(whatsapp_chat_id=bandeja["suelto"].id)
        assert r.status_code == 201 and r.json()["odoo_estado"] == "creado"
        assert _chat(db, bandeja["suelto"].id).cust_id == NUEVO
