"""vpf-vendedores-multi PR3 (owner L7, WAHA L10/L14): a customer's contact data and vendedor kept in Pricing, never
in GBP. `POST/DELETE /api/clientes/{cust_id}/contactos` (`clientes.editar_contacto`). GBP's values win and come first; ours differing are listed after them. Every change is audited. Invented data."""

from __future__ import annotations

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteContacto
from app.models.tb_customer import TBCustomer
from app.models.tb_salesman import TBSalesman

GENERICO, PERSONA, OTRA, SIN = 100, 200, 300, 400
URL = "/api/clientes/{}/contactos"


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
        assert (a.item_id, a.usuario_id, a.valores_anteriores) == (GENERICO, active_user.id, None)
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
