"""Mail E4 (handoffs/mail-imap-plan.md §9, owner 14/12): a mail links by itself to the customer or supplier whose ABM
has its address (GBP's email or ours); otherwise it is "Sin vincular", and linking it by hand ADDS the address to the
customer's contacts (Pricing only, never GBP) or the supplier's, audited, and links every mail of that address.
The fichas list the linked mail of the user's own mailboxes. Invented data."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteContacto
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje
from app.models.proveedor import Proveedor
from app.models.proveedor_contacto import ProveedorContacto
from app.models.tb_customer import TBCustomer
from app.services.mail import vinculos

LISTA = "/api/mail/mensajes"


@pytest.fixture(autouse=True)
def claves(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture()
def buzon(db, active_user) -> MailBuzon:
    b = MailBuzon(
        direccion="ventas@example.com",
        nombre="Ventas",
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario="ventas@example.com",
        password_cifrada=cifrador_mail().cifrar("x"),
    )
    db.add(b)
    db.flush()
    db.add(MailBuzonAsignacion(buzon_id=b.id, usuario_id=active_user.id))
    db.commit()
    return b


def _mail(db, buzon, uid, contraparte, *, entrante=True) -> MailMensaje:
    m = MailMensaje(
        buzon_id=buzon.id,
        carpeta="INBOX" if entrante else "Sent",
        uidvalidity=1,
        uid=uid,
        entrante=entrante,
        de=contraparte if entrante else buzon.direccion,
        para=[buzon.direccion] if entrante else [contraparte],
        cc=[],
        contraparte=contraparte,
        asunto=f"Mail {uid}",
        fecha=datetime(2026, 12, 1 + uid, 10, 0, tzinfo=UTC),
    )
    db.add(m)
    db.flush()
    return m


@pytest.fixture()
def abm(db):
    db.add(TBCustomer(comp_id=1, cust_id=100, cust_name="Cliente GBP SA", cust_email=" Compras@Cliente.example "))
    db.add(TBCustomer(comp_id=1, cust_id=200, cust_name="Otro Cliente SRL"))
    db.add(
        ClienteContacto(
            cust_id=200, tipo="email", valor="ana@otro.example", valor_normalizado="ana@otro.example", fuente="manual"
        )
    )
    prov = Proveedor(nombre="Proveedor Ejemplo", origen="manual", activo=True, email="ventas@prov.example")
    db.add(prov)
    db.commit()
    return prov


class TestAutomatico:
    def test_links_by_gbp_email_our_contacts_and_supplier_email(self, db, buzon, abm):
        a = _mail(db, buzon, 1, "compras@cliente.example")
        b = _mail(db, buzon, 2, "ana@otro.example", entrante=False)
        c = _mail(db, buzon, 3, "ventas@prov.example")
        d = _mail(db, buzon, 4, "desconocido@example.org")
        db.commit()
        assert vinculos.vincular_pendientes(db) == 3
        db.refresh(a), db.refresh(b), db.refresh(c), db.refresh(d)
        assert (a.cliente_cust_id, a.vinculo_por) == (100, "direccion")
        assert (b.cliente_cust_id, b.vinculo_por) == (200, "direccion")
        assert (c.proveedor_id, c.cliente_cust_id) == (abm.id, None)
        assert (d.cliente_cust_id, d.proveedor_id, d.vinculo_por) == (None, None, None)


class TestManual:
    def test_linking_by_hand_adds_the_address_to_the_customer_and_links_its_mail(
        self, client, db, auth_headers, rol_ventas, grant_permiso, buzon, abm, active_user
    ):
        grant_permiso(rol_ventas, "mail.ver")
        grant_permiso(rol_ventas, "clientes.editar_contacto")
        uno = _mail(db, buzon, 1, "nuevo@cliente.example")
        dos = _mail(db, buzon, 2, "nuevo@cliente.example", entrante=False)
        db.commit()
        sin = client.get(LISTA, params={"vinculo": "sin_vincular"}, headers=auth_headers).json()
        assert [m["id"] for m in sin["mensajes"]] == [dos.id, uno.id]
        r = client.post(f"/api/mail/mensajes/{uno.id}/vincular", json={"cliente_cust_id": 100}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["vinculo"] == {"tipo": "cliente", "id": 100, "nombre": "Cliente GBP SA"}
        (contacto,) = db.query(ClienteContacto).filter_by(cust_id=100).all()
        assert (contacto.tipo, contacto.valor_normalizado, contacto.fuente, contacto.creado_por) == (
            "email",
            "nuevo@cliente.example",
            "mail",
            active_user.id,
        )
        db.refresh(uno), db.refresh(dos)
        assert (uno.cliente_cust_id, uno.vinculo_por, dos.cliente_cust_id) == (100, "manual", 100)
        tipos = {a.tipo_accion for a in db.query(Auditoria).all()}
        assert {TipoAccion.CLIENTE_CONTACTO_AGREGADO, TipoAccion.MAIL_VINCULADO} <= tipos
        ficha = client.get(LISTA, params={"cliente_cust_id": 100}, headers=auth_headers).json()
        assert sorted(m["id"] for m in ficha["mensajes"]) == sorted([uno.id, dos.id])

    def test_linking_to_a_supplier_adds_a_supplier_contact(
        self, client, db, auth_headers, rol_ventas, grant_permiso, buzon, abm
    ):
        grant_permiso(rol_ventas, "mail.ver")
        grant_permiso(rol_ventas, "administracion.gestionar_proveedores")
        m = _mail(db, buzon, 1, "pagos@prov.example")
        db.commit()
        r = client.post(f"/api/mail/mensajes/{m.id}/vincular", json={"proveedor_id": abm.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        (contacto,) = db.query(ProveedorContacto).filter_by(proveedor_id=abm.id).all()
        assert contacto.email == "pagos@prov.example"
        db.refresh(m)
        assert (m.proveedor_id, m.vinculo_por) == (abm.id, "manual")

    def test_each_kind_needs_its_own_abm_permission(
        self, client, db, auth_headers, rol_ventas, grant_permiso, buzon, abm
    ):
        grant_permiso(rol_ventas, "mail.ver")
        m = _mail(db, buzon, 1, "x@cliente.example")
        db.commit()
        url = f"/api/mail/mensajes/{m.id}/vincular"
        assert client.post(url, json={"cliente_cust_id": 100}, headers=auth_headers).status_code == 403
        assert client.post(url, json={"proveedor_id": abm.id}, headers=auth_headers).status_code == 403
        assert client.post(url, json={}, headers=auth_headers).status_code == 422
        assert db.query(ClienteContacto).filter_by(cust_id=100).count() == 0


class TestBuscadores:
    def test_pickers_need_the_abm_permission_and_find_by_name(
        self, client, db, auth_headers, rol_ventas, grant_permiso, abm, monkeypatch
    ):
        from app.services import crm_oportunidades

        grant_permiso(rol_ventas, "mail.ver")
        assert client.get("/api/mail/vincular/clientes", params={"q": "cli"}, headers=auth_headers).status_code == 403
        assert (
            client.get("/api/mail/vincular/proveedores", params={"q": "pro"}, headers=auth_headers).status_code == 403
        )
        grant_permiso(rol_ventas, "clientes.editar_contacto")
        grant_permiso(rol_ventas, "administracion.gestionar_proveedores")
        monkeypatch.setattr(
            crm_oportunidades, "buscar_clientes", lambda db, q, limit: db.query(TBCustomer).filter_by(cust_id=100).all()
        )
        clientes = client.get("/api/mail/vincular/clientes", params={"q": "cli"}, headers=auth_headers).json()
        assert clientes == [{"id": 100, "nombre": "Cliente GBP SA"}]
        proveedores = client.get("/api/mail/vincular/proveedores", params={"q": "ejem"}, headers=auth_headers).json()
        assert proveedores == [{"id": abm.id, "nombre": "Proveedor Ejemplo"}]
