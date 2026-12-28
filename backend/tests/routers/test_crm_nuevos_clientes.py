"""CRM D4a nuevos clientes and conversions (handoffs/crm-d4-plan.md L6 and its reading): a customer's first purchase is
its first por fuera document (credit notes and consumidor final excluded); it counts on that day for the seller on that
invoice (GBP `sm_id` -> `usuarios.sm_id`) as `nuevos_clientes`, and as `conversiones` too when a prospecto of that
customer was still followed up within the 90 days before. Invented data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import count

import pytest

from app.models.anura import AnuraLlamada
from app.models.commercial_transaction import CommercialTransaction
from app.models.crm_clasificacion import CrmClasificacion
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.models.whatsapp import WhatsappChat, WhatsappPhone
from app.services import crm_actividad as servicio
from tests.routers.test_crm_actividad import (
    _ART,
    CARGAR,
    DIA,
    HOY,
    LISTA,
    VER_EQUIPO,
    _usuario,
    conversaciones_falsas,
)

CLIENTE = 55
VENDEDOR_GBP = 31
COMPRA = date(2026, 12, 8)
_ids = count(30_000)


@pytest.fixture(autouse=True)
def hoy_fijo(monkeypatch) -> None:
    monkeypatch.setattr(servicio, "hoy", lambda: HOY)


@pytest.fixture(autouse=True)
def chats(monkeypatch):
    return conversaciones_falsas(monkeypatch)


@pytest.fixture()
def cargar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, CARGAR)


@pytest.fixture()
def vendedor(db, active_user):
    """The logged-in seller is GBP vendedor 31 (Admin > Usuarios)."""
    active_user.sm_id = VENDEDOR_GBP
    db.flush()
    return active_user


def _documento(
    db,
    fecha: date,
    tipo: str = "Fc",
    sm_id: int | None = VENDEDOR_GBP,
    cliente: str = "Cliente Uno",
    cust: int = CLIENTE,
    ct: int | None = None,
) -> VentaFueraOperacion:
    """A por fuera document of customer `cust`; with `sm_id`, loaded from GBP (header `ct`, by default a fresh one)
    with that seller on its header."""
    n = next(_ids)
    if sm_id is not None:
        ct = ct if ct is not None else n
        db.add(CommercialTransaction(ct_transaction=ct, comp_id=1, cust_id=cust, sm_id=sm_id))
    datos = {"cliente_codigo": str(cust)}
    doc = VentaFueraOperacion(
        origen="gbp" if ct else "pdf",
        ct_transaction=ct,
        empresa="GAUSS",
        vendedor="Vendedor",
        cliente=cliente,
        tipo=tipo,
        letra="A",
        punto_venta=1,
        numero=n,
        fecha=fecha,
        importe=Decimal("-100" if tipo == "Nc" else "100"),
        saldo=Decimal("0"),
        total_lineas=Decimal("-80" if tipo == "Nc" else "80"),
        **datos,
    )
    db.add(doc)
    db.flush()
    return doc


def _clase(db, usuario_id: int, fecha: date, tipo: str, cust_id: int = CLIENTE) -> None:
    """A class of a call of that day (rows set straight, so days outside the correction window can be seeded)."""
    llamada = AnuraLlamada(
        anura_id=next(_ids),
        fecha=datetime(fecha.year, fecha.month, fecha.day, 10, 0, tzinfo=_ART).astimezone(UTC),
        direccion="saliente",
        numero_externo="1144445555",
        estado="ANSWERED",
        segundos_facturados=40,
        cuenta_id=None,
    )
    db.add(llamada)
    db.flush()
    db.add(
        CrmClasificacion(
            usuario_id=usuario_id,
            fecha=fecha,
            origen="llamada",
            anura_llamada_id=llamada.id,
            tipo=tipo,
            cust_id=cust_id,
        )
    )
    db.flush()


def _dia(client, headers, fecha: date = COMPRA) -> dict:
    r = client.get(DIA.format(fecha.isoformat()), headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _contadores(dia: dict) -> tuple[int, int]:
    return dia["nuevos_clientes"], dia["conversiones"]


class TestNuevosClientes:
    def test_a_first_purchase_after_a_followed_prospecto_converts_for_the_invoice_seller(
        self, client, db, auth_headers, vendedor, admin_user, cargar
    ):
        """The conversion counts for the seller on the invoice, not for whoever classified the prospecto."""
        _clase(db, admin_user.id, date(2026, 11, 20), "prospecto_nuevo")
        _documento(db, COMPRA)
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (1, 1)
        assert _contadores(_dia(client, auth_headers, date(2026, 12, 7))) == (0, 0)

    def test_a_first_purchase_invoiced_from_pricing_counts_for_the_seller_of_the_sale(
        self, client, db, auth_headers, vendedor, admin_user, cargar
    ):
        """It has no GBP header: the operation itself says whose it is."""
        _clase(db, admin_user.id, date(2026, 11, 20), "prospecto_nuevo")
        document = _documento(db, COMPRA, sm_id=None)
        document.origen, document.sm_id = "pricing", VENDEDOR_GBP
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (1, 1)

    def test_the_seller_of_a_gbp_document_is_the_one_on_its_header(self, client, db, auth_headers, vendedor, cargar):
        document = _documento(db, COMPRA, sm_id=VENDEDOR_GBP + 1)
        document.sm_id = VENDEDOR_GBP
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (0, 0)

    def test_a_first_purchase_without_prospecto_is_a_new_customer_only(
        self, client, db, auth_headers, vendedor, cargar
    ):
        _documento(db, COMPRA)
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (1, 0)

    @pytest.mark.parametrize(
        ("clases", "conversion"),
        [
            # Prospecto long ago, but followed up 68 days before the purchase: no time limit while followed.
            ([(date(2026, 6, 1), "prospecto_nuevo"), (date(2026, 10, 1), "seguimiento")], 1),
            # The last follow-up 91 days before: the prospecto lapsed, a new customer without conversion.
            ([(date(2026, 6, 1), "prospecto_nuevo"), (date(2026, 9, 8), "cotizacion")], 0),
            # Exactly 90 days before still counts.
            ([(date(2026, 9, 9), "prospecto_nuevo")], 1),
        ],
    )
    def test_a_prospecto_lapses_after_90_days_without_follow_up(
        self, client, db, auth_headers, vendedor, cargar, clases, conversion
    ):
        for fecha, tipo in clases:
            _clase(db, vendedor.id, fecha, tipo)
        _documento(db, COMPRA)
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (1, conversion)

    def test_an_existing_customer_never_counts_again(self, client, db, auth_headers, vendedor, cargar):
        _documento(db, date(2026, 6, 1))  # already a customer
        _clase(db, vendedor.id, date(2026, 11, 20), "prospecto_nuevo")
        _documento(db, COMPRA)
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (0, 0)
        assert _contadores(_dia(client, auth_headers, date(2026, 6, 1))) == (1, 0)  # its own first purchase, back then

    def test_a_prospecto_after_the_first_purchase_is_no_conversion(self, client, db, auth_headers, vendedor, cargar):
        _documento(db, COMPRA)
        _clase(db, vendedor.id, date(2026, 12, 9), "prospecto_nuevo")
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (1, 0)

    def test_credit_notes_and_consumidor_final_are_no_purchase(self, client, db, auth_headers, vendedor, cargar):
        _documento(db, date(2026, 12, 1), tipo="Nc")  # a return is no purchase
        _documento(db, date(2026, 12, 2), cliente="CONSUMIDOR FINAL")  # the generic customer is nobody
        _documento(db, COMPRA)
        db.commit()
        assert _contadores(_dia(client, auth_headers, date(2026, 12, 1))) == (0, 0)
        assert _contadores(_dia(client, auth_headers, date(2026, 12, 2))) == (0, 0)
        assert _contadores(_dia(client, auth_headers)) == (1, 0)

    @pytest.mark.parametrize("sm_id", [None, 99])  # loaded from a PDF, without GBP seller; a seller linked to no user
    def test_a_first_purchase_without_a_linked_seller_counts_for_nobody(
        self, client, db, auth_headers, vendedor, cargar, sm_id
    ):
        _clase(db, vendedor.id, date(2026, 11, 20), "prospecto_nuevo")
        _documento(db, COMPRA, sm_id=sm_id)
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (0, 0)

    def test_the_team_sees_each_sellers_new_customers(
        self, client, db, admin_auth_headers, rol_ventas, rol_admin, grant_permiso, cargar
    ):
        grant_permiso(rol_admin, VER_EQUIPO)
        ana = _usuario(db, rol_ventas, "Vendedora Ana", sm_id=VENDEDOR_GBP)
        _documento(db, COMPRA)
        db.commit()
        r = client.get(
            LISTA,
            params={"desde": "2026-12-08", "hasta": "2026-12-08", "usuario_id": ana.id},
            headers=admin_auth_headers,
        )
        assert r.status_code == 200, r.text
        (dia,) = r.json()["vendedores"][0]["dias"]
        assert _contadores(dia) == (1, 0)

    def test_no_correspondia_alone_does_not_keep_a_prospecto_alive(self, client, db, auth_headers, vendedor, cargar):
        """A chat marked no_correspondia was no follow-up: the prospecto of 100 days ago lapsed."""
        _clase(db, vendedor.id, COMPRA - timedelta(days=100), "prospecto_nuevo")
        linea = WhatsappPhone(session="Linea_nc", label="Linea", owner_usuario_id=vendedor.id)
        db.add(linea)
        db.flush()
        chat = WhatsappChat(
            phone_id=linea.id, chat_key="5491177", jid="5491177@c.us", peer_phone="5491177", is_group=False
        )
        db.add(chat)
        db.flush()
        db.add(
            CrmClasificacion(
                usuario_id=vendedor.id,
                fecha=COMPRA - timedelta(days=10),
                origen="whatsapp",
                whatsapp_chat_id=chat.id,
                tipo="no_correspondia",
                cust_id=CLIENTE,
            )
        )
        _documento(db, COMPRA)
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (1, 0)

    def test_several_invoices_on_the_first_day_the_oldest_document_decides_the_seller(
        self, client, db, auth_headers, vendedor, rol_ventas, cargar
    ):
        """The lowest document id decides, whatever the order of the GBP headers."""
        otro = _usuario(db, rol_ventas, "Vendedor Otro", sm_id=77)
        _documento(db, COMPRA, ct=9_500)  # loaded first, seller 31 (the logged-in one)
        _documento(db, COMPRA, sm_id=77, ct=9_400)  # loaded later, with a lower GBP header
        db.commit()
        assert _contadores(_dia(client, auth_headers)) == (1, 0)
        assert otro.id != vendedor.id

    def test_the_team_listing_queries_do_not_grow_with_new_customers(
        self, client, db, admin_auth_headers, rol_ventas, rol_admin, grant_permiso, cargar, query_counter
    ):
        grant_permiso(rol_admin, VER_EQUIPO)
        _usuario(db, rol_ventas, "Vendedora Ana", sm_id=VENDEDOR_GBP)

        def leer() -> int:
            with query_counter() as counter:
                r = client.get(LISTA, params={"desde": "2026-12-06", "hasta": "2026-12-08"}, headers=admin_auth_headers)
            assert r.status_code == 200, r.text
            return len(counter.statements)

        _documento(db, date(2026, 12, 6), cust=601)
        db.commit()
        uno = leer()
        for i, fecha in enumerate([date(2026, 12, 6), date(2026, 12, 7), date(2026, 12, 7), date(2026, 12, 8)]):
            _documento(db, fecha, cust=602 + i)
        db.commit()
        assert leer() == uno
