"""vpf-vendedores-multi PR3 (owner L7, WAHA L10/L14): a customer's contact data and vendedor kept in Pricing, never
in GBP. `POST/DELETE /api/clientes/{cust_id}/contactos` (`clientes.editar_contacto`) and
`PUT /api/clientes/{cust_id}/vendedor` (`clientes.asignar_vendedor`, or the customer's current seller handing it
over; it overrides GBP's vendedor, owner 17/12).
GBP's values win and come first; ours differing are listed after them. Every change is audited. Invented data."""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteContacto, ClienteVendedor
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman
from app.models.whatsapp import WhatsappChat, WhatsappPhone
from app.services.whatsapp import live

GENERICO, PERSONA, OTRA, SIN = 100, 200, 300, 400
URL = "/api/clientes/{}/contactos"
VEND = "/api/clientes/{}/vendedor"


@pytest.fixture()
def mundo(db):
    db.add_all(
        [
            TBSalesman(comp_id=1, sm_id=10, sm_name="Vendedor ML"),
            TBSalesman(comp_id=1, sm_id=22, sm_name="VENDEDOR TN"),
            TBSalesman(comp_id=1, sm_id=5, sm_name="Vendedora Uno"),
            TBSalesman(comp_id=1, sm_id=6, sm_name="Vendedor Dos"),
            TBSalesman(comp_id=1, sm_id=7, sm_name="Vendedor Baja", sm_disabled=True),
            TBSalesman(comp_id=1, sm_id=9, sm_name="Alguien Sin Marca", sm_disabled=None),
            # Another company's salesperson: not a choice here.
            TBSalesman(comp_id=2, sm_id=8, sm_name="Otra Empresa"),
            TBCustomer(comp_id=1, cust_id=GENERICO, cust_name="CLIENTE ML", cust_phone1="011 4444-5555", sm_id=10),
            TBCustomer(comp_id=1, cust_id=PERSONA, cust_name="CLIENTE GBP", cust_email="gbp@example.com", sm_id=5),
            TBCustomer(comp_id=1, cust_id=SIN, cust_name="CLIENTE SIN VENDEDOR"),
        ]
    )
    db.flush()


@pytest.fixture()
def editar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "clientes.editar_contacto")


@pytest.fixture()
def asignar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "clientes.asignar_vendedor")


def _auditorias(db, tipo):
    return db.query(Auditoria).filter(Auditoria.tipo_accion == tipo).order_by(Auditoria.id).all()


class TestContactos:
    def test_adds_a_phone_after_gbp_s_and_audits_it(self, client, db, auth_headers, mundo, editar, active_user):
        r = client.post(URL.format(GENERICO), json={"tipo": "telefono", "valor": "11 2345-6789"}, headers=auth_headers)
        assert r.status_code == 201, r.text
        body = r.json()
        assert [(t["valor"], t["fuente"]) for t in body["telefonos"]] == [
            ("011 4444-5555", "gbp"),
            ("11 2345-6789", "manual"),
        ]
        assert body["telefonos"][0]["id"] is None
        assert body["emails"] == []
        fila = db.query(ClienteContacto).one()
        assert (fila.cust_id, fila.valor_normalizado, fila.creado_por) == (GENERICO, "1123456789", active_user.id)
        (a,) = _auditorias(db, TipoAccion.CLIENTE_CONTACTO_AGREGADO)
        assert (a.item_id, a.entidad_tipo, a.entidad_id) == (None, "cliente", GENERICO)
        assert (a.usuario_id, a.valores_anteriores) == (active_user.id, None)
        assert a.valores_nuevos == {
            "contacto_id": fila.id,
            "tipo": "telefono",
            "valor": "11 2345-6789",
            "fuente": "manual",
        }
        # GBP is never written.
        assert db.get(TBCustomer, (1, GENERICO)).cust_phone1 == "011 4444-5555"

    def test_refuses_what_the_customer_already_has_even_gbp_s(self, client, db, auth_headers, mundo, editar):
        same = client.post(
            URL.format(GENERICO), json={"tipo": "telefono", "valor": "+54 9 11 4444 5555"}, headers=auth_headers
        )
        assert same.status_code == 409
        mail = client.post(
            URL.format(PERSONA), json={"tipo": "email", "valor": "GBP@Example.com"}, headers=auth_headers
        )
        assert mail.status_code == 409
        assert db.query(ClienteContacto).count() == 0
        assert _auditorias(db, TipoAccion.CLIENTE_CONTACTO_AGREGADO) == []

    @pytest.mark.parametrize(
        "body",
        [{"tipo": "email", "valor": "no-es-mail"}, {"tipo": "telefono", "valor": "123"}, {"tipo": "fax", "valor": "1"}],
    )
    def test_refuses_an_invalid_value(self, client, auth_headers, mundo, editar, body):
        assert client.post(URL.format(GENERICO), json=body, headers=auth_headers).status_code == 422

    def test_an_email_differing_from_gbp_s_is_listed_after_it(self, client, auth_headers, mundo, editar):
        r = client.post(
            URL.format(PERSONA), json={"tipo": "email", "valor": "compras@example.com"}, headers=auth_headers
        )
        assert [(e["valor"], e["fuente"]) for e in r.json()["emails"]] == [
            ("gbp@example.com", "gbp"),
            ("compras@example.com", "manual"),
        ]

    def test_removes_ours_kept_and_audited(self, client, db, auth_headers, mundo, editar, active_user):
        added = client.post(URL.format(SIN), json={"tipo": "email", "valor": "x@example.com"}, headers=auth_headers)
        contacto_id = added.json()["emails"][0]["id"]
        r = client.delete(f"{URL.format(SIN)}/{contacto_id}", headers=auth_headers)
        assert r.status_code == 200
        assert r.json()["emails"] == []
        fila = db.get(ClienteContacto, contacto_id)
        assert fila.borrado_at is not None and fila.borrado_por == active_user.id
        (a,) = _auditorias(db, TipoAccion.CLIENTE_CONTACTO_BORRADO)
        assert a.valores_anteriores["valor"] == "x@example.com" and a.valores_nuevos is None
        # Removed, the same value can be added again.
        again = client.post(URL.format(SIN), json={"tipo": "email", "valor": "x@example.com"}, headers=auth_headers)
        assert again.status_code == 201
        # Another customer's contact is not found under this one.
        assert (
            client.delete(f"{URL.format(GENERICO)}/{again.json()['emails'][0]['id']}", headers=auth_headers).status_code
            == 404
        )

    def test_a_concurrent_duplicate_is_a_conflict_not_a_crash(
        self, client, db, auth_headers, mundo, editar, monkeypatch
    ):
        """Two users adding the same value at once: the second insert hits the unique index after its check passed."""
        from app.services import cliente_contacto as servicio

        db.add(
            ClienteContacto(
                cust_id=SIN, tipo="email", valor="x@example.com", valor_normalizado="x@example.com", fuente="manual"
            )
        )
        db.flush()
        real = servicio.datos_clientes
        monkeypatch.setattr(servicio, "datos_clientes", lambda session, ids: {i: servicio.DatosCliente() for i in ids})
        r = client.post(URL.format(SIN), json={"tipo": "email", "valor": "x@example.com"}, headers=auth_headers)
        monkeypatch.setattr(servicio, "datos_clientes", real)
        assert r.status_code == 409
        assert _auditorias(db, TipoAccion.CLIENTE_CONTACTO_AGREGADO) == []

    def test_a_concurrent_removal_audits_once(self, client, db, auth_headers, mundo, editar, monkeypatch):
        """Read the contact, another user removes it, then this removal: 404, no second audit."""
        added = client.post(URL.format(SIN), json={"tipo": "email", "valor": "y@example.com"}, headers=auth_headers)
        contacto_id = added.json()["emails"][0]["id"]
        fila = db.get(ClienteContacto, contacto_id)
        visto = ClienteContacto(
            id=fila.id,
            cust_id=SIN,
            tipo="email",
            valor="y@example.com",
            valor_normalizado="y@example.com",
            fuente="manual",
        )
        fila.borrado_at = fila.creado_at  # the other user's removal
        db.flush()
        monkeypatch.setattr(db, "scalar", lambda stmt: visto)
        r = client.delete(f"{URL.format(SIN)}/{contacto_id}", headers=auth_headers)
        monkeypatch.undo()
        assert r.status_code == 404
        assert _auditorias(db, TipoAccion.CLIENTE_CONTACTO_BORRADO) == []

    def test_needs_its_permission_and_a_known_customer(self, client, db, auth_headers, mundo, asignar):
        body = {"tipo": "telefono", "valor": "11 2345-6789"}
        assert client.post(URL.format(GENERICO), json=body, headers=auth_headers).status_code == 403
        assert client.delete(f"{URL.format(GENERICO)}/1", headers=auth_headers).status_code == 403
        assert client.post(URL.format(GENERICO), json=body).status_code == 401
        assert db.query(ClienteContacto).count() == 0

    def test_removing_a_contact_of_a_customer_gone_from_the_mirror_is_404(
        self, client, db, auth_headers, mundo, editar
    ):
        """A contact of ours whose customer is no longer in the company 1 mirror: 404, nothing removed, no audit."""
        fila = ClienteContacto(
            cust_id=999, tipo="email", valor="z@example.com", valor_normalizado="z@example.com", fuente="manual"
        )
        db.add(fila)
        db.flush()
        r = client.delete(f"{URL.format(999)}/{fila.id}", headers=auth_headers)
        assert r.status_code == 404
        db.refresh(fila)
        assert fila.borrado_at is None
        assert _auditorias(db, TipoAccion.CLIENTE_CONTACTO_BORRADO) == []

    def test_unknown_customer(self, client, auth_headers, mundo, editar):
        body = {"tipo": "telefono", "valor": "11 2345-6789"}
        assert client.post(URL.format(999), json=body, headers=auth_headers).status_code == 404


class TestVendedor:
    def test_assigns_over_a_generic_gbp_vendedor_both_shown(
        self, client, db, auth_headers, mundo, asignar, active_user
    ):
        r = client.put(VEND.format(GENERICO), json={"sm_id": 5}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["vendedor"] == {
            "sm_id": 5,
            "nombre": "Vendedora Uno",
            "fuente": "pricing",
            "gbp_sm_id": 10,
            "gbp_nombre": "Vendedor ML",
            "asignable": True,
        }
        assert db.get(ClienteVendedor, GENERICO).asignado_por == active_user.id
        r = client.put(VEND.format(GENERICO), json={"sm_id": 6}, headers=auth_headers)
        assert r.json()["vendedor"]["nombre"] == "Vendedor Dos"
        cambios = _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO)
        assert [(a.valores_anteriores, a.valores_nuevos) for a in cambios] == [
            (None, {"sm_id": 5, "vendedor": "Vendedora Uno"}),
            ({"sm_id": 5, "vendedor": "Vendedora Uno"}, {"sm_id": 6, "vendedor": "Vendedor Dos"}),
        ]
        assert all(a.item_id is None and a.usuario_id == active_user.id for a in cambios)
        assert all((a.entidad_tipo, a.entidad_id) == ("cliente", GENERICO) for a in cambios)
        assert db.get(TBCustomer, (1, GENERICO)).sm_id == 10

    def test_assigns_to_a_customer_without_one_and_removes_it(self, client, db, auth_headers, mundo, asignar):
        client.put(VEND.format(SIN), json={"sm_id": 5}, headers=auth_headers)
        r = client.put(VEND.format(SIN), json={"sm_id": None}, headers=auth_headers)
        assert r.json()["vendedor"] == {
            "sm_id": None,
            "nombre": None,
            "fuente": None,
            "gbp_sm_id": None,
            "gbp_nombre": None,
            "asignable": True,
        }
        assert db.get(ClienteVendedor, SIN) is None
        ultimo = _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO)[-1]
        assert (ultimo.valores_anteriores, ultimo.valores_nuevos) == ({"sm_id": 5, "vendedor": "Vendedora Uno"}, None)

    def test_the_permission_overrides_a_real_gbp_vendedor_and_removing_goes_back_to_it(
        self, client, db, auth_headers, mundo, asignar
    ):
        """Owner 17/12: "Que los usuarios que ya existe se puede sobreescribir el vendedor, por lo menos con un permiso
        especial" (customers of sellers who left). Pricing's wins over GBP's person; removing it shows GBP's again."""
        r = client.put(VEND.format(PERSONA), json={"sm_id": 6}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["vendedor"] == {
            "sm_id": 6,
            "nombre": "Vendedor Dos",
            "fuente": "pricing",
            "gbp_sm_id": 5,
            "gbp_nombre": "Vendedora Uno",
            "asignable": True,
        }
        assert db.get(TBCustomer, (1, PERSONA)).sm_id == 5  # GBP is never written
        r = client.put(VEND.format(PERSONA), json={"sm_id": None}, headers=auth_headers)
        assert r.status_code == 200
        assert (r.json()["vendedor"]["sm_id"], r.json()["vendedor"]["fuente"]) == (5, "gbp")
        assert db.get(ClienteVendedor, PERSONA) is None
        cambios = _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO)
        assert [(a.valores_anteriores, a.valores_nuevos) for a in cambios] == [
            (None, {"sm_id": 6, "vendedor": "Vendedor Dos"}),
            ({"sm_id": 6, "vendedor": "Vendedor Dos"}, None),
        ]

    def test_the_customers_seller_hands_it_to_another_without_the_permission(
        self, client, db, auth_headers, mundo, editar, active_user
    ):
        """Owner 17/12: "También el vendedor que lo tiene". Then it is no longer theirs to change."""
        active_user.sm_id = 5
        db.flush()
        r = client.put(VEND.format(PERSONA), json={"sm_id": 6}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert (r.json()["vendedor"]["sm_id"], r.json()["vendedor"]["asignable"]) == (6, False)
        assert db.get(ClienteVendedor, PERSONA).asignado_por == active_user.id
        (cambio,) = _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO)
        assert cambio.valores_nuevos == {"sm_id": 6, "vendedor": "Vendedor Dos"}
        assert client.put(VEND.format(PERSONA), json={"sm_id": 5}, headers=auth_headers).status_code == 403
        assert db.get(ClienteVendedor, PERSONA).sm_id == 6

    def test_the_seller_cannot_remove_it_only_hand_it_over(self, client, db, auth_headers, mundo, editar, active_user):
        active_user.sm_id = 5
        db.flush()
        assert client.put(VEND.format(PERSONA), json={"sm_id": None}, headers=auth_headers).status_code == 403
        assert _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO) == []

    def test_a_seller_lists_the_choices_to_hand_a_customer_over(self, client, db, auth_headers, mundo, active_user):
        active_user.sm_id = 5
        db.flush()
        r = client.get("/api/clientes/asignacion/vendedores", headers=auth_headers)
        assert r.status_code == 200
        assert {v["sm_id"] for v in r.json()} == {5, 6, 9}

    @pytest.mark.parametrize("sm_id", [22, 7, 8, 999])
    def test_only_an_enabled_person(self, client, auth_headers, mundo, asignar, sm_id):
        assert client.put(VEND.format(GENERICO), json={"sm_id": sm_id}, headers=auth_headers).status_code == 422

    def test_lists_exactly_who_can_be_assigned(self, client, auth_headers, mundo, asignar):
        """Company 1's enabled people (disabled unknown counts as enabled), never the generic placeholders, by name."""
        r = client.get("/api/clientes/asignacion/vendedores", headers=auth_headers)
        assert r.status_code == 200
        assert r.json() == [
            {"sm_id": 9, "nombre": "Alguien Sin Marca"},
            {"sm_id": 6, "nombre": "Vendedor Dos"},
            {"sm_id": 5, "nombre": "Vendedora Uno"},
        ]
        # Each one listed is accepted.
        for v in r.json():
            assert (
                client.put(VEND.format(GENERICO), json={"sm_id": v["sm_id"]}, headers=auth_headers).status_code == 200
            )

    def test_a_concurrent_first_assignment_is_a_conflict_not_a_crash(
        self, client, db, auth_headers, mundo, asignar, monkeypatch
    ):
        """Two users assigning a customer that has no row yet: the second insert hits the primary key."""
        db.add(ClienteVendedor(cust_id=GENERICO, sm_id=6))
        db.flush()
        monkeypatch.setattr(db, "get", lambda model, key: None)
        r = client.put(VEND.format(GENERICO), json={"sm_id": 5}, headers=auth_headers)
        assert r.status_code == 409
        assert _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO) == []

    def test_a_concurrent_removal_is_a_conflict_not_a_crash(
        self, client, db, auth_headers, mundo, asignar, monkeypatch
    ):
        """Read the assignment, another user removes it, then this removal: nothing left to remove, 409, no audit."""
        monkeypatch.setattr(db, "get", lambda model, key: ClienteVendedor(cust_id=GENERICO, sm_id=6))
        r = client.put(VEND.format(GENERICO), json={"sm_id": None}, headers=auth_headers)
        assert r.status_code == 409
        assert _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO) == []

    def test_a_concurrent_reassignment_is_a_conflict_not_a_crash(
        self, client, db, auth_headers, mundo, asignar, monkeypatch
    ):
        """Read assignment 5, another user reassigns it to 9, then this one to 6: 409, the other's 9 stays, no audit."""
        db.add(ClienteVendedor(cust_id=GENERICO, sm_id=9))
        db.flush()
        monkeypatch.setattr(db, "get", lambda model, key: ClienteVendedor(cust_id=GENERICO, sm_id=5))
        r = client.put(VEND.format(GENERICO), json={"sm_id": 6}, headers=auth_headers)
        monkeypatch.undo()
        assert r.status_code == 409
        db.expire_all()
        assert db.get(ClienteVendedor, GENERICO).sm_id == 9
        assert _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO) == []

    def test_removing_what_is_already_gone_changes_nothing(self, client, db, auth_headers, mundo, asignar):
        r = client.put(VEND.format(GENERICO), json={"sm_id": None}, headers=auth_headers)
        assert r.status_code == 200
        assert _auditorias(db, TipoAccion.CLIENTE_VENDEDOR_ASIGNADO) == []

    def test_the_customer_card_shows_pricings_seller_and_who_may_change_it(
        self, client, db, auth_headers, mundo, rol_ventas, grant_permiso, active_user
    ):
        """The card (`GET /api/clientes/{id}`, what "Ver ficha" opens) shows the seller in Pricing next to GBP's."""
        grant_permiso(rol_ventas, "clientes.ver")
        db.add(ClienteVendedor(cust_id=PERSONA, sm_id=6))
        db.flush()

        r = client.get(f"/api/clientes/{PERSONA}", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["vendedor_cliente"] == {
            "sm_id": 6,
            "nombre": "Vendedor Dos",
            "fuente": "pricing",
            "gbp_sm_id": 5,
            "gbp_nombre": "Vendedora Uno",
            "asignable": False,
        }
        assert r.json()["sm_name"] == "Vendedora Uno"  # GBP's, unchanged
        active_user.sm_id = 6
        db.flush()
        assert client.get(f"/api/clientes/{PERSONA}", headers=auth_headers).json()["vendedor_cliente"]["asignable"]

    def test_gbps_pricing_seller_is_a_placeholder(self, client, db, auth_headers, mundo, asignar, monkeypatch):
        """GBP's "Pricing" seller (every customer created from Pricing gets it) is never a real seller or a choice."""
        monkeypatch.setattr(settings, "GBP_VENDEDOR_PRICING_SM_ID", 99)
        db.add_all(
            [
                TBSalesman(comp_id=1, sm_id=99, sm_name="Pricing"),
                TBCustomer(comp_id=1, cust_id=500, cust_name="CLIENTE NUEVO", sm_id=99),
            ]
        )
        db.flush()
        r = client.put(VEND.format(500), json={"sm_id": 99}, headers=auth_headers)
        assert r.status_code == 422
        r = client.put(VEND.format(500), json={"sm_id": None}, headers=auth_headers)
        assert r.json()["vendedor"] == {
            "sm_id": None,
            "nombre": None,
            "fuente": None,
            "gbp_sm_id": 99,
            "gbp_nombre": "Pricing",
            "asignable": True,
        }
        opciones = client.get("/api/clientes/asignacion/vendedores", headers=auth_headers).json()
        assert 99 not in {v["sm_id"] for v in opciones}

    def test_needs_its_permission_unless_it_is_the_customers_seller(
        self, client, db, auth_headers, mundo, editar, active_user
    ):
        assert client.put(VEND.format(GENERICO), json={"sm_id": 5}, headers=auth_headers).status_code == 403
        active_user.sm_id = 6  # a seller, but not this customer's
        db.flush()
        assert client.put(VEND.format(PERSONA), json={"sm_id": 6}, headers=auth_headers).status_code == 403
        assert db.get(ClienteVendedor, GENERICO) is None and db.get(ClienteVendedor, PERSONA) is None

    def test_tells_the_open_inboxes_of_the_customers_chats(self, client, db, auth_headers, mundo, asignar, monkeypatch):
        phone = WhatsappPhone(session="Ventas_Prueba", label="Ventas prueba")
        db.add(phone)
        db.flush()
        chat = WhatsappChat(
            phone_id=phone.id,
            chat_key="k1",
            jid="k1@c.us",
            peer_phone="5491100000001",
            cust_id=GENERICO,
            link_status="vinculado",
            is_group=False,
        )
        db.add(chat)
        db.flush()
        avisados: list = []
        monkeypatch.setattr(live, "publish_assigned", lambda db, ids: avisados.append(ids))
        assert client.put(VEND.format(999), json={"sm_id": 5}, headers=auth_headers).status_code == 404
        assert avisados == []
        assert client.put(VEND.format(GENERICO), json={"sm_id": 5}, headers=auth_headers).status_code == 200
        assert avisados == [[chat.id]]
