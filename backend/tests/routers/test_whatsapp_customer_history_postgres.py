"""`GET /whatsapp/chats/{id}/history[/{source}]`: the history of a chat's customer (owner 03/12: "con todo el historial de
operaciones del cliente"). Each source only for who may open its own screen; what is not certainly the customer's goes
apart and is never added; nothing twice. On Postgres. Every name, number, document and amount here is invented."""

# ruff: noqa: F811 -- the fixtures are imported and used by name

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import count

import pytest

from app.models.commercial_transaction import CommercialTransaction
from app.models.marca_pm import MarcaPM
from app.models.mercadolibre_order_detail import MercadoLibreOrderDetail
from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.mercadolibre_user_data import MercadoLibreUserData
from app.models.item_transaction import ItemTransaction
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentOps
from app.models.producto import ProductoERP
from app.models.odoo_cliente import OdooCliente
from app.models.rma_caso import RmaCaso
from app.models.rma_caso_item import RmaCasoItem
from app.models.sale_order_header import SaleOrderHeader
from app.models.tb_customer import TBCustomer
from app.models.tb_rma_header import TbRMAHeader
from app.models.tienda_nube_order import TiendaNubeOrder
from app.models.tn_order import TnOrder
from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea, VentaFueraPdfCarga
from app.models.venta_pedido import VentaPedido
from app.models.whatsapp import WhatsappFamiliar
from app.services.ml_daily_metrics import board
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_whatsapp_bandeja import ANA, BETO, bandeja, solo_ver, ver  # noqa: F401

pytestmark = pytest.mark.postgres

URL = "/api/whatsapp/chats/{}/history"
CUSTOMER = 100  # the customer of the chat `gbp`
CUIT = "20123456786"
OTHER_CUIT = "27999999990"
NOW = datetime(2026, 12, 30, 15, tzinfo=UTC)
PERMISSIONS = {
    "fuera": ("ventas_fuera.ver_metricas_pdf", "ventas_fuera.ver_todos_vendedores"),
    "ml": ("ml_metricas.ver",),
    "tn": ("ventas_tn.ver_dashboard",),
    "orders": ("pedidos.ver_pendientes",),
    "guarantees": ("rma.ver",),
}
_ids = count(1)


@pytest.fixture(autouse=True)
def _now(monkeypatch):
    monkeypatch.setattr(board, "now_utc", lambda: NOW)


@pytest.fixture()
def chat(db, bandeja, ver):
    db.query(TBCustomer).filter_by(cust_id=CUSTOMER).one().cust_taxnumber = "20-12345678-6"
    db.flush()
    return bandeja["gbp"]


@pytest.fixture()
def grant(rol_ventas, grant_permiso):
    def _grant(*sources: str) -> None:
        for source in sources:
            for code in PERMISSIONS.get(source, (source,)):
                grant_permiso(rol_ventas, code)

    return _grant


@pytest.fixture()
def ask(client, auth_headers, chat):
    def _ask(source: str, status: int = 200, **params) -> dict:
        r = client.get(f"{URL.format(chat.id)}/{source}", params=params, headers=auth_headers)
        assert r.status_code == status, r.text
        return r.json()

    return _ask


@pytest.fixture()
def all_brands(monkeypatch):
    from app.services import pm_scope

    monkeypatch.setattr(pm_scope, "is_full_view", lambda *a, **k: True)


def _summary(page: dict) -> tuple:
    return page["total"], page["purchases"], page["last_purchase"]


def _row(page: dict, title: str) -> dict:
    return next(r for r in page["rows"] if r["title"].startswith(title))


def _texts(row: dict) -> list[str]:
    return [t["text"] for t in row["tags"]]


# --- Invented operations ---


def _product(db, item_id: int, brand: str = "DEMO") -> None:
    db.add(
        ProductoERP(
            item_id=item_id, codigo=f"779{item_id}", descripcion=f"Prod {item_id}", marca=brand, categoria="CAT"
        )
    )
    db.flush()


def _fuera(db, day: date, net: str, kind: str = "Fc", customer: int = CUSTOMER, seller: str = "ANA VENTAS") -> None:
    n = next(_ids)
    load = VentaFueraPdfCarga(empresa="Demo", desde=day, hasta=day, documentos=1, reemplazados=0, avisos=[])
    db.add(load)
    db.flush()
    amount = Decimal(net)
    op = VentaFueraOperacion(
        carga_id=load.id, empresa="Demo", vendedor=seller, cliente="CLIENTE DEMO", cliente_codigo=str(customer),
        tipo=kind, letra="A", punto_venta=4, numero=n, fecha=day, importe=amount * Decimal("1.21"), saldo=0,
        total_lineas=amount,
    )  # fmt: skip
    op.lineas = [
        VentaFueraOperacionLinea(
            renglon=1, codigo="7791", item_id=1, articulo="Cable demo", cantidad=1 if amount > 0 else -1, moneda="ARS",
            precio=amount, precio_costo=1, precio_costo_pp=1,
        )
    ]  # fmt: skip
    db.add(op)
    db.flush()


def _ml(
    db,
    *,
    buyer: str | None = CUIT,
    invoice_to: int | None = CUSTOMER,
    items=((1, 1, "1000"),),
    shipping=None,
    ops=None,
    **extra,
):
    n = next(_ids)
    order_id = 2_000_000_000_000_000 + n
    db.add(MercadoLibreUserData(mluser_id=n, billing_doc_number=buyer))
    db.add(
        MercadoLibreOrderHeader(
            **{"comp_id": 1, "mlo_id": n, "mluser_id": n, "mlorder_id": str(order_id), "mlo_iscancelled": False}
            | {"ml_date_created": datetime(2026, 11, 14, 10), "mlo_status": "paid"}
            | extra
        )
    )
    for i, (item_id, units, price) in enumerate(items):
        db.add(
            MercadoLibreOrderDetail(
                comp_id=1, mlo_id=n, mlod_id=n * 10 + i, item_id=item_id, mlo_title=f"Item {item_id}",
                mlo_quantity=units, mlo_unit_price=Decimal(price),
            )
        )  # fmt: skip
    if invoice_to:
        db.add(CommercialTransaction(ct_transaction=n, comp_id=1, mlo_id=n, cust_id=invoice_to))
    if shipping or ops:
        state = {"status": "paid", "payment_status": "approved"} | (ops or {})
        db.add(MlOrdersOps(order_id=order_id, seller_id=1, shipping_id=n, ml_last_updated=NOW, **state))
    if shipping:
        db.add(MlShipmentOps(shipment_id=n, order_id=order_id, status=shipping))
    db.flush()
    return n


def _fuera_naming(db, sale: int, kind: str = "Fc") -> None:
    """A por fuera document whose line's note names the Mercado Libre order, without its `mlo_id`."""
    _fuera(db, date(2026, 11, 15), "2000", kind=kind)
    db.query(VentaFueraOperacion).one().ct_transaction = 9001
    db.add(CommercialTransaction(ct_transaction=9001, comp_id=1, cust_id=CUSTOMER))
    db.add(ItemTransaction(comp_id=1, it_transaction=1, ct_transaction=9001, it_note2=f"Orden#{2 * 10**15 + sale}"))
    db.flush()


def _invoice_from_pdf(db, soh_id: int, seller: str = "ANA VENTAS", **transaction) -> None:
    """A por fuera invoice loaded from a PDF: it reaches GBP's transaction only by its letter, numbers and date."""
    _fuera(db, date(2026, 11, 15), "1000", seller=seller)
    op = db.query(VentaFueraOperacion).order_by(VentaFueraOperacion.id.desc()).first()
    db.add(
        CommercialTransaction(
            **{
                "ct_transaction": 9000 + soh_id,
                "comp_id": 1,
                "cust_id": CUSTOMER,
                "ct_kindOf": "A",
                "ct_soh_id": soh_id,
            }
            | {"ct_pointOfSale": 4, "ct_docNumber": f"{op.numero:08d}", "ct_date": datetime(2026, 11, 16)}
            | {"ct_soh_bra_id": 1}
            | transaction
        )
    )
    db.flush()


def _panel(ask, *sources: str) -> tuple:
    """What the panel adds: every source this user sees."""
    pages = [ask(s) for s in sources]
    return sum(p["total"] for p in pages), sum(p["purchases"] for p in pages)


def _tn(db, number: int, source: str = "doc", **extra) -> None:
    db.add(
        TnOrder(
            **{"tn_order_id": number, "number": number, "cliente_id": CUSTOMER, "cliente_match_source": source}
            | {"payment_status": "paid", "shipping_status": "shipped", "total": Decimal("96500")}
            | {"tn_created_at": datetime(2026, 11, 2, 12, tzinfo=UTC), "tn_updated_at": NOW, "raw": {}}
            | extra
        )
    )
    db.flush()


def _order(db, soh_id: int, **extra) -> None:
    db.add(
        SaleOrderHeader(
            **{"comp_id": 1, "bra_id": 1, "soh_id": soh_id, "cust_id": CUSTOMER, "export_id": 80, "export_activo": True}
            | {"soh_cd": datetime(2026, 12, 1, 9), "soh_total": Decimal("186400")}
            | extra
        )
    )
    db.flush()


def _case(db, number: str, **extra) -> RmaCaso:
    case = RmaCaso(
        **{"numero_caso": number, "estado": "abierto", "activo": True, "fecha_caso": date(2026, 11, 10)} | extra
    )
    case.items = [RmaCasoItem(producto_desc="Fuente 650 W")]
    db.add(case)
    db.flush()
    return case


# --- Who sees what ---


class TestPermissions:
    def test_reading_the_chat_gives_no_source(self, client, auth_headers, chat, ask):
        r = client.get(URL.format(chat.id), headers=auth_headers)
        assert r.json() == {"generic": False, "sources": []}
        for source in PERMISSIONS:
            ask(source, 403)

    @pytest.mark.parametrize("mine", PERMISSIONS)
    def test_each_permission_opens_only_its_source(self, client, auth_headers, chat, ask, grant, mine):
        grant(mine)
        assert client.get(URL.format(chat.id), headers=auth_headers).json()["sources"] == [mine]
        for source in PERMISSIONS:
            ask(source, 200 if source == mine else 403)

    def test_without_reading_the_inbox_nothing(self, client, auth_headers, bandeja, grant):
        grant(*PERMISSIONS)
        assert client.get(URL.format(bandeja["gbp"].id), headers=auth_headers).status_code == 403

    def test_a_chat_they_cannot_read_is_404(self, client, auth_headers, bandeja, solo_ver, grant):
        grant(*PERMISSIONS)
        url = URL.format(bandeja["pricing"].id)  # on Beto's own line
        assert client.get(url, headers=auth_headers).status_code == 404
        assert client.get(f"{url}/tn", headers=auth_headers).status_code == 404

    def test_a_chat_without_a_customer_has_none(self, client, auth_headers, db, bandeja, ver, grant):
        grant(*PERMISSIONS)
        chat = bandeja["suelto"]
        assert client.get(f"{URL.format(chat.id)}/tn", headers=auth_headers).status_code == 404
        assert client.get(URL.format(chat.id), headers=auth_headers).status_code == 404

    def test_a_familiar_chat_tells_nothing_even_with_a_customer(self, client, auth_headers, db, chat, ask, grant):
        grant(*PERMISSIONS)
        ask("tn")
        db.add(WhatsappFamiliar(phone_id=chat.phone_id, numero=chat.peer_phone))
        db.flush()
        assert client.get(URL.format(chat.id), headers=auth_headers).status_code == 404
        for source in PERMISSIONS:
            ask(source, 404)

    def test_tplink_solo_gets_neither_fuera_nor_ml(self, client, auth_headers, chat, ask, grant):
        grant(*PERMISSIONS, "tplink.solo")
        r = client.get(URL.format(chat.id), headers=auth_headers)
        assert r.json()["sources"] == ["tn", "orders", "guarantees"]
        ask("fuera", 403)
        ask("ml", 403)

    def test_a_shared_customer_number_has_no_history(self, client, auth_headers, db, chat, ask, grant):
        grant(*PERMISSIONS)
        db.add(TBCustomer(comp_id=1, cust_id=11, cust_name="CONSUMIDOR FINAL"))
        chat.cust_id = 11
        db.flush()
        assert client.get(URL.format(chat.id), headers=auth_headers).json() == {"generic": True, "sources": []}
        ask("tn", 404)


# --- Each source ---


class TestFuera:
    def test_documents_total_with_iva_and_returns(self, db, ask, grant):
        grant("fuera")
        _product(db, 1)
        _fuera(db, date(2026, 11, 24), "1000")
        _fuera(db, date(2026, 12, 2), "-200", kind="Nc")
        _fuera(db, date(2025, 3, 12), "500")
        _fuera(db, date(2026, 11, 25), "9000", customer=200)

        page = ask("fuera")
        assert [r["day"] for r in page["rows"]] == ["2026-12-02", "2026-11-24", "2025-03-12"]
        assert page["rows"][0]["title"].startswith("Nota de crédito A 0004-")
        assert _texts(page["rows"][0]) == ["Devolución"]
        assert page["rows"][1]["title"].startswith("Factura A 0004-")
        assert page["rows"][1]["detail"] == ["1 producto"]
        # The return lowers the total; it is no purchase, nor the last one.
        assert _summary(page) == (1573.0, 2, "2026-11-24")
        assert _summary(ask("fuera", recent=True)) == (968.0, 1, "2026-11-24")

    def test_a_limited_seller_sees_only_their_own(self, db, client, auth_headers, chat, ask, grant, active_user):
        grant("ventas_fuera.ver_metricas_pdf")
        _product(db, 1)
        _fuera(db, date(2026, 11, 24), "1000", seller="ANA VENTAS")
        _fuera(db, date(2026, 11, 25), "300", seller="BETO VENTAS")
        assert client.get(URL.format(chat.id), headers=auth_headers).json()["sources"] == []  # no seller of their own
        active_user.sm_id = BETO
        db.commit()
        assert _summary(ask("fuera")) == (363.0, 1, "2026-11-25")


@pytest.mark.usefixtures("all_brands")
class TestMercadoLibre:
    @pytest.fixture(autouse=True)
    def _ml_viewer(self, grant):
        grant("ml")

    def test_an_invoiced_sale_with_the_same_document_is_certain(self, db, ask):
        _ml(db, items=((1, 2, "500"), (2, 1, "250")), shipping="delivered")
        _ml(db, buyer="12345678")  # the DNI inside the customer's own CUIT
        page = ask("ml")
        assert _summary(page) == (2250.0, 2, "2026-11-14")
        row = _row(page, "Item 1, 2 unidades")
        assert (row["title"], row["amount"]) == ("Item 1, 2 unidades y 1 producto más", 1250.0)
        assert (_texts(row), row["doubt"]) == (["Entregada"], None)

    @pytest.mark.parametrize(
        "buyer,why", [(OTHER_CUIT, "el comprador tiene otro documento"), (None, "falta el documento del comprador")]
    )
    def test_an_invoice_with_another_buyer_is_doubtful_and_not_added(self, db, ask, buyer, why):
        _ml(db, buyer=buyer)
        page = ask("ml")
        assert why in page["rows"][0]["doubt"]
        assert _summary(page) == (0.0, 0, None)

    def test_without_an_invoice_it_joins_by_the_same_document(self, db, ask):
        _ml(db, invoice_to=None)
        page = ask("ml")
        assert _texts(page["rows"][0]) == ["Sin factura vinculada"]
        assert page["rows"][0]["detail"][1] == "Unida por el mismo CUIT"
        assert page["rows"][0]["doubt"] is None
        # Owner 30/12: paid, it is added although it is not invoiced.
        assert _summary(page) == (1000.0, 1, "2026-11-14")

    def test_when_it_is_invoiced_it_is_still_added_once(self, db, ask):
        n = _ml(db, invoice_to=None)
        before = _summary(ask("ml"))
        db.add(CommercialTransaction(ct_transaction=n, comp_id=1, mlo_id=n, cust_id=CUSTOMER))
        db.flush()
        page = ask("ml")
        assert _summary(page) == before == (1000.0, 1, "2026-11-14")
        assert _texts(page["rows"][0]) == []

    @pytest.mark.parametrize("extra", [{"mlo_status": "payment_required"}, {"mlo_status": None}])
    def test_without_an_invoice_nor_a_payment_it_is_not_added(self, db, ask, extra):
        _ml(db, invoice_to=None, **extra)
        page = ask("ml")
        assert _texts(page["rows"][0]) == ["Sin factura vinculada", "Sin pago confirmado"]
        assert _summary(page) == (0.0, 0, None)

    @pytest.mark.parametrize("invoice_to", [None, CUSTOMER])
    def test_a_returned_sale_is_not_added_and_one_returned_in_part_is(self, db, ask, invoice_to):
        _ml(db, invoice_to=invoice_to, ops={"payment_status": "refunded"})
        page = ask("ml")
        assert [(_texts(r), r["void"]) for r in page["rows"]] == [(["Devuelta"], True)]
        assert _summary(page) == (0.0, 0, None)
        _ml(db, invoice_to=invoice_to, ops={"status": "partially_refunded"})
        assert _summary(ask("ml")) == (1000.0, 1, "2026-11-14")

    def test_a_first_payment_given_back_and_another_collected_is_no_return(self, db, ask):
        n = _ml(db, invoice_to=None, ops={"payment_status": "refunded"})
        for i, status in enumerate(("refunded", "approved")):
            db.add(MlPaymentOps(payment_id=n * 10 + i, order_id=2_000_000_000_000_000 + n, status=status))
        db.flush()
        assert _summary(ask("ml")) == (1000.0, 1, "2026-11-14")

    @pytest.mark.parametrize("cart", [{"ml_pack_id": "77"}, {"ops": {"pack_id": 77}}])
    def test_a_cart_is_one_purchase_with_all_its_orders_added(self, db, ask, cart):
        _ml(db, **cart)
        _ml(db, invoice_to=None, **cart)
        page = ask("ml")
        assert (page["count"], _summary(page)) == (2, (2000.0, 1, "2026-11-14"))

    def test_an_order_of_that_cart_with_its_own_invoice_is_added(self, db, ask, grant):
        grant("fuera")
        n = _ml(db, invoice_to=None, ml_pack_id="77")
        _ml(db, ml_pack_id="77")
        _fuera_naming(db, n)
        assert _summary(ask("ml")) == (1000.0, 1, "2026-11-14")

    def test_a_credit_note_of_por_fuera_covers_no_sale(self, db, ask, grant):
        grant("fuera")
        _fuera_naming(db, _ml(db), kind="Nc")
        assert _summary(ask("ml")) == (1000.0, 1, "2026-11-14")

    @pytest.mark.parametrize("sees_fuera", [True, False])
    def test_a_sale_whose_invoice_is_a_por_fuera_document_is_added_once(self, db, ask, grant, sees_fuera):
        """The invoice names one order of the cart in its line's note and carries no `mlo_id`."""
        if sees_fuera:
            grant("fuera")
        n = _ml(db, invoice_to=None, ml_pack_id="77")
        _ml(db, invoice_to=None, ml_pack_id="77")
        _fuera_naming(db, n)
        page = ask("ml")
        assert page["count"] == 2
        if sees_fuera:
            assert {tuple(_texts(r)) for r in page["rows"]} == {("Ya suma en Por fuera",)}
            assert (_summary(page), ask("fuera")["purchases"]) == ((0.0, 0, None), 1)
        else:
            assert _summary(page) == (2000.0, 1, "2026-11-14")

    @pytest.mark.parametrize("buyer", ["12345678", OTHER_CUIT, "", None])
    def test_without_an_invoice_only_exactly_the_same_document(self, db, ask, buyer):
        _ml(db, buyer=buyer, invoice_to=None)
        assert ask("ml")["rows"] == []

    def test_without_an_invoice_never_when_two_customers_share_the_document(self, db, ask):
        _ml(db, invoice_to=None)
        db.add(TBCustomer(comp_id=1, cust_id=777, cust_name="OTRO", cust_taxnumber=CUIT))
        db.flush()
        assert ask("ml")["rows"] == []

    def test_a_sale_invoiced_to_another_customer_is_theirs(self, db, ask):
        _ml(db, invoice_to=200)
        assert ask("ml")["rows"] == []

    def test_a_cancelled_sale_is_shown_and_not_added(self, db, ask):
        _ml(db, mlo_iscancelled=True)
        _ml(db, mlo_iscancelled=True, invoice_to=None)
        page = ask("ml")
        assert [(_texts(r), r["void"]) for r in page["rows"]] == [(["Cancelada"], True)] * 2
        assert _summary(page) == (0.0, 0, None)


def test_a_pm_sees_only_the_lines_of_their_brands(db, ask, grant, active_user):
    grant("ml")
    _product(db, 1, "MIA")
    _product(db, 2, "AJENA")
    db.add(MarcaPM(marca="MIA", categoria="CAT", usuario_id=active_user.id))
    db.flush()
    _ml(db, items=((1, 1, "1000"), (2, 1, "7000")))
    _ml(db, items=((2, 1, "7000"),))
    page = ask("ml")
    assert [(r["title"], r["amount"]) for r in page["rows"]] == [("Item 1", 1000.0)]
    assert _summary(page) == (1000.0, 1, "2026-11-14")


def test_a_cart_is_covered_by_an_order_the_pm_does_not_see(db, ask, grant, active_user):
    grant("ml", "fuera")
    _product(db, 1, "MIA")
    _product(db, 2, "AJENA")
    db.add(MarcaPM(marca="MIA", categoria="CAT", usuario_id=active_user.id))
    db.flush()
    _ml(db, invoice_to=None, ml_pack_id="77")
    _fuera_naming(db, _ml(db, invoice_to=None, ml_pack_id="77", items=((2, 1, "1000"),)))
    page = ask("ml")
    assert [_texts(r) for r in page["rows"]] == [["Ya suma en Por fuera"]]
    assert _summary(page) == (0.0, 0, None)


def test_tienda_nube_adds_the_paid_ones_joined_by_document(db, ask, grant):
    grant("tn")
    _tn(db, 4471)
    _tn(db, 4472, "doc_cuit_dni", shipping_status="unpacked")
    _tn(db, 4473, payment_status="pending")
    _tn(db, 4474, status="cancelled")
    _tn(db, 4475, payment_status="partially_paid")
    _tn(db, 4476, payment_status="partially_refunded")
    _tn(db, 4477, payment_status="refunded")
    _tn(db, 3920, "phone")
    _tn(db, 3921, "email")
    _tn(db, 9999, cliente_id=200)
    page = ask("tn")
    assert {r["title"]: (_texts(r), r["doubt"]) for r in page["rows"]} == {
        "Pedido 4471": (["Enviado"], None),
        "Pedido 4472": (["Pagado"], None),
        "Pedido 4473": (["Sin pagar"], None),
        "Pedido 4474": (["Cancelado"], None),
        "Pedido 4475": (["Pagado en parte"], None),
        "Pedido 4476": (["Devuelto en parte"], None),
        "Pedido 4477": (["Devuelto"], None),
        "Pedido 3920": (["Enviado"], "Coincide solo el teléfono"),
        "Pedido 3921": (["Enviado"], "Coincide solo el email"),
    }
    assert _summary(page) == (193000.0, 2, "2026-11-02")


class TestOrders:
    def test_only_what_is_not_shown_elsewhere(self, db, ask, grant):
        grant("orders")
        _order(db, 20931)
        _order(db, 1, soh_mlid="2000000000000001")
        _order(db, 2, mlo_id=5)
        _order(db, 3, ws_internalid="77")
        _order(db, 4, tiendanube_number="NRO-1")
        _order(db, 5, export_activo=False)
        _order(db, 6, soh_borrado_en_gbp_at=datetime(2026, 12, 2))
        _order(db, 7, cust_id=200)
        _order(db, 8)
        db.add(CommercialTransaction(ct_transaction=900, comp_id=1, ct_soh_id=8, ct_soh_bra_id=1, cust_id=CUSTOMER))
        db.flush()
        page = ask("orders")
        assert [(r["title"], r["amount"], _texts(r)) for r in page["rows"]] == [
            ("N° 20931", 186400.0, ["Sin facturar"])
        ]
        assert _summary(page) == (0.0, 0, None)

    def test_the_sales_loaded_in_pricing_need_their_own_permission(self, db, ask, grant, active_user):
        db.add(OdooCliente(pricing_cust_id=CUSTOMER, nombre="FERRETERIA EL TALLER SRL", origen="backfill"))
        db.flush()
        common = {"pricing_cust_id": CUSTOMER, "stock_estado": "creado", "gbp_documento": "pedido", "gbp_bra_id": 1}
        db.add_all([VentaPedido(sm_id=ANA, gbp_soh_id=50, **common), VentaPedido(sm_id=BETO, gbp_soh_id=51, **common)])
        db.flush()
        _order(db, 50)
        _order(db, 51)

        grant("orders")
        assert [r["title"] for r in ask("orders")["rows"]] == ["N° 51", "N° 50"]

        # Both permissions: each sale once. One who sees only their own sales reads the other as GBP's order.
        grant("ventas_fuera.enter_orders")
        titles = [r["title"] for r in ask("orders")["rows"]]
        assert len(titles) == 2 and all(t.startswith("Venta de Pricing") for t in titles)
        active_user.sm_id = BETO
        db.commit()
        titles = sorted(r["title"] for r in ask("orders")["rows"])
        assert titles[0] == "N° 50" and titles[1].startswith("Venta de Pricing") and len(titles) == 2


def test_guarantees_by_number_and_apart_by_dni(db, ask, grant):
    grant("guarantees")
    mine = _case(db, "RMA-2026-0312", cust_id=CUSTOMER)
    mine.items[0].rmah_id = 71
    _case(db, "RMA-2026-0107", cliente_dni="12.345.678")
    _case(db, "RMA-2026-0108", cliente_dni="27-12345678-0")  # another taxpayer, with the same DNI inside
    _case(db, "RMA-2026-0109", cust_id=200, cliente_dni="12345678")
    _case(db, "RMA-2026-0110", cust_id=CUSTOMER, activo=False)
    for rma in (70, 71):  # 71 is already the case above
        db.add(TbRMAHeader(comp_id=1, rmah_id=rma, bra_id=1, cust_id=CUSTOMER, rmah_cd=datetime(2026, 1, rma - 60)))
    db.flush()
    page = ask("guarantees")
    assert {r["title"]: r["doubt"] for r in page["rows"]} == {
        "RMA-2026-0312 · Fuente 650 W": None,
        "RMA-2026-0107 · Fuente 650 W": "Coincide el DNI, sin número de cliente",
        "RMA de GBP N° 70": None,
    }
    assert _texts(_row(page, "RMA-2026-0312")) == ["Abierto"]
    assert _summary(page) == (0.0, 0, None)


def test_pages_keep_the_order_and_the_figures_of_all(db, ask, grant):
    grant("tn")
    for n in range(1, 6):
        _tn(db, n, tn_created_at=datetime(2026, 11, n, 12, tzinfo=UTC), total=Decimal(100))
    first, second = ask("tn", limit=3), ask("tn", limit=3, offset=3)
    assert [r["title"][-1] for r in first["rows"] + second["rows"]] == ["5", "4", "3", "2", "1"]
    assert first["count"] == second["count"] == 5
    assert _summary(first) == _summary(second) == (500.0, 5, "2026-11-05")


def test_a_case_without_number_whose_gbp_rma_is_the_customers_is_one_certain_row(db, ask, grant):
    grant("guarantees")
    _case(db, "RMA-2026-0200", cliente_dni="12345678").items[0].rmah_id = 80
    db.add(TbRMAHeader(comp_id=1, rmah_id=80, bra_id=1, cust_id=CUSTOMER, rmah_cd=datetime(2026, 1, 5)))
    db.flush()
    assert [(r["title"], r["doubt"]) for r in ask("guarantees")["rows"]] == [("RMA-2026-0200 · Fuente 650 W", None)]


def test_the_doubtful_never_keep_a_certain_one_off_the_page(db, ask, grant):
    grant("tn")
    _tn(db, 1, tn_created_at=datetime(2026, 1, 5, tzinfo=UTC))
    for n in range(2, 5):
        _tn(db, n, "phone")
    page = ask("tn", limit=2)
    assert [r["title"] for r in page["rows"]] == ["Pedido 1", "Pedido 4"]
    assert (page["count"], page["doubtful"]) == (4, 3)


# --- One sale, with its invoice in por fuera and also in its own channel: added once ---


def _tn_mirror(db, soh_id: int, number: int) -> None:
    db.add(TiendaNubeOrder(comp_id=1, tno_id=number, tno_orderid=number, bra_id=1, soh_id=soh_id))
    db.flush()


@pytest.mark.parametrize("link", ["mirror", "order"])
def test_a_tienda_nube_sale_invoiced_in_por_fuera_is_added_once(db, ask, grant, link):
    _tn(db, 4471, total=Decimal("1210"))
    _tn(db, 4472, total=Decimal("500"))
    if link == "mirror":
        _tn_mirror(db, 60, 4471)
    else:
        db.add(SaleOrderHeader(comp_id=1, bra_id=1, soh_id=60, cust_id=CUSTOMER, ws_internalid="4471"))
    _invoice_from_pdf(db, 60)

    grant("tn")  # who sees only Tienda Nube adds it there
    assert _panel(ask, "tn") == (1710.0, 2)
    assert _texts(_row(ask("tn"), "Pedido 4471")) == ["Enviado"]

    grant("fuera")
    assert _texts(_row(ask("tn"), "Pedido 4471")) == ["Enviado", "Ya suma en Por fuera"]
    assert _texts(_row(ask("tn"), "Pedido 4472")) == ["Enviado"]
    assert _panel(ask, "fuera", "tn") == (1710.0, 2)


def test_who_sees_only_por_fuera_adds_the_tienda_nube_invoice_there(db, ask, grant):
    grant("fuera")
    _tn(db, 4471, total=Decimal("1210"))
    _tn_mirror(db, 60, 4471)
    _invoice_from_pdf(db, 60)
    assert _panel(ask, "fuera") == (1210.0, 1)
    ask("tn", 403)


@pytest.mark.usefixtures("all_brands")
@pytest.mark.parametrize("link", ["transaction", "order", "order_mlid"])
@pytest.mark.parametrize("linked_invoice", [True, False])
def test_a_mercado_libre_sale_invoiced_in_por_fuera_is_added_once(db, ask, grant, link, linked_invoice):
    n = _ml(db, items=((1, 1, "1210"),), invoice_to=CUSTOMER if linked_invoice else None)
    _ml(db, items=((1, 1, "500"),))
    of_sale = {"order": {"mlo_id": n}, "order_mlid": {"soh_mlid": str(2 * 10**15 + n)}}.get(link)
    if of_sale:
        db.add(SaleOrderHeader(comp_id=1, bra_id=1, soh_id=61, cust_id=CUSTOMER, **of_sale))
    _invoice_from_pdf(db, 61, mlo_id=None if of_sale else n)

    grant("ml")  # who sees only Mercado Libre adds it there
    assert _panel(ask, "ml") == (1710.0, 2)
    grant("fuera")
    assert _panel(ask, "fuera", "ml") == (1710.0, 2)
    assert sorted(t for r in ask("ml")["rows"] for t in _texts(r)) == ["Ya suma en Por fuera"]


@pytest.mark.usefixtures("all_brands")
def test_a_limited_seller_keeps_the_sales_whose_invoice_is_not_theirs(db, ask, grant, active_user):
    grant("ventas_fuera.ver_metricas_pdf", "ml", "tn")
    active_user.sm_id = BETO
    _tn(db, 4471, total=Decimal("1210"))
    _tn_mirror(db, 60, 4471)
    _invoice_from_pdf(db, 60, seller="ANA VENTAS")
    n = _ml(db, items=((1, 1, "1210"),))
    _invoice_from_pdf(db, 61, seller="ANA VENTAS", mlo_id=n)
    db.commit()
    assert _panel(ask, "fuera", "ml", "tn") == (2420.0, 2)

    for op in db.query(VentaFueraOperacion):
        op.vendedor = "BETO VENTAS"
    db.commit()
    assert _summary(ask("tn")) == _summary(ask("ml")) == (0.0, 0, None)
    assert _panel(ask, "fuera", "ml", "tn") == (2420.0, 2)


def test_an_invoice_of_another_customer_with_the_same_number_covers_nothing(db, ask, grant):
    grant("fuera", "tn")
    _tn(db, 4471, total=Decimal("1210"))
    _tn_mirror(db, 60, 4471)
    _invoice_from_pdf(db, 60, cust_id=200)
    assert _summary(ask("tn")) == (1210.0, 1, "2026-11-02")


def test_a_document_deleted_in_gbp_does_not_hide_the_one_that_replaced_it(db, ask, grant):
    grant("fuera", "tn")
    _tn(db, 4471, total=Decimal("1210"))
    _tn_mirror(db, 60, 4471)
    _invoice_from_pdf(db, 60)
    key = db.query(CommercialTransaction).filter_by(ct_soh_id=60).one().ct_docNumber
    db.add(
        CommercialTransaction(
            ct_transaction=8000, comp_id=1, cust_id=CUSTOMER, ct_kindOf="A", ct_pointOfSale=4, ct_docNumber=key,
            ct_date=datetime(2026, 11, 15), ct_soh_id=59, ct_soh_bra_id=1, borrado_en_gbp_at=NOW,
        )
    )  # fmt: skip
    db.flush()
    assert _panel(ask, "fuera", "tn") == (1210.0, 1)


# --- Invoice, credit note, invoice (owner 30/12: "tiene que traer fc nc fc el historial") ---

ELSEWHERE = 200  # the customer number of the first invoice of the case that brought this


def _gbp(db, ct: int, day: date, total: str, kind: str = "Fc", customer: int = CUSTOMER, items=(), **extra) -> int:
    """A document as GBP keeps it: a note's total is positive and nothing in it names its invoice."""
    db.add(
        CommercialTransaction(
            **{"ct_transaction": ct, "comp_id": 1, "cust_id": customer, "sd_id": 1 if kind == "Fc" else 3}
            | {"ct_kindOf": "A", "ct_pointOfSale": 3, "ct_docNumber": f"{ct:08d}", "ct_total": Decimal(total)}
            | {"ct_date": datetime(day.year, day.month, day.day)}
            | extra
        )
    )
    for i, item in enumerate(items):
        db.add(ItemTransaction(comp_id=1, it_transaction=ct * 10 + i, ct_transaction=ct, item_id=item))
    db.flush()
    return ct


def _in_por_fuera(db, ct: int, day: date, total: str, kind: str = "Fc", seller: str = "ANA VENTAS") -> None:
    """That document loaded in por fuera from GBP."""
    net = Decimal(total) / Decimal("1.21")
    _fuera(db, day, str(net if kind == "Fc" else -net), kind=kind, seller=seller)
    op = db.query(VentaFueraOperacion).order_by(VentaFueraOperacion.id.desc()).first()
    op.ct_transaction, op.letra, op.punto_venta, op.numero = ct, "A", 3, ct
    db.flush()


def _rows(page: dict) -> list[tuple]:
    return [(r["day"], r["title"], r["amount"]) for r in page["rows"]]


OCT_16, OCT_27 = date(2026, 10, 16), date(2026, 10, 27)


@pytest.mark.usefixtures("all_brands")
class TestCreditNotes:
    @pytest.fixture()
    def reinvoiced(self, db):
        """The real shape: sold on Mercado Libre, invoiced under another customer number, credited there in full, and
        invoiced by hand to this customer: no order, no product, the next document of the same day."""
        n = _ml(db, items=((1, 1, "362691"),), invoice_to=None, ml_date_created=datetime(2026, 10, 9, 10))
        _gbp(db, 7744, OCT_16, "362691", customer=ELSEWHERE, items=(1,), mlo_id=n)
        _gbp(db, 7909, OCT_27, "362691", "Nc", customer=ELSEWHERE, items=(1,))
        _gbp(db, 7910, OCT_27, "362691")
        _in_por_fuera(db, 7910, OCT_27, "362691")

    @pytest.mark.parametrize("counted_in_ml", [False, True])
    def test_a_sale_invoiced_again_shows_its_three_documents_and_is_one_purchase(
        self, db, ask, grant, reinvoiced, counted_in_ml
    ):
        """Also when Métricas leaves the new invoice out because Mercado Libre counts the sale (`ml_reinvoices`): here
        that sale and its note cancel out, and the new invoice is the purchase."""
        db.query(VentaFueraOperacion).one().counted_in_ml = counted_in_ml
        db.flush()
        grant("ml", "fuera")
        ml, fuera = ask("ml"), ask("fuera")
        assert _rows(ml) == [
            ("2026-10-27", "Nota de crédito A 0003-00007909", -362691.0),
            ("2026-10-16", "Factura A 0003-00007744", 362691.0),
        ]
        assert _texts(ml["rows"][1]) == ["Anulada con nota de crédito"]
        assert ml["rows"][0]["detail"] == ["Anula la Factura A 0003-00007744"]
        assert ml["rows"][1]["detail"][1:] == ["Item 1"] and not any(r["doubt"] for r in ml["rows"])
        assert _rows(fuera) == [("2026-10-27", "Factura A 0003-00007910", 362691.0)]
        assert _texts(fuera["rows"][0]) == ["Misma venta, refacturada"]
        assert fuera["rows"][0]["detail"] == ["1 producto", "Reemplaza a la Factura A 0003-00007744"]
        assert _panel(ask, "ml", "fuera") == (362691.0, 1)
        assert (ml["last_purchase"], fuera["last_purchase"]) == (None, "2026-10-27")

    @pytest.mark.parametrize("seller,purchases", [("BETO VENTAS", 0), ("ANA VENTAS", 1)])
    def test_an_invoice_counted_in_mercado_libre_keeps_its_sellers_limit(
        self, db, ask, grant, reinvoiced, active_user, seller, purchases
    ):
        operation = db.query(VentaFueraOperacion).one()
        operation.counted_in_ml, operation.vendedor = True, seller
        grant("ventas_fuera.ver_metricas_pdf")
        active_user.sm_id = ANA
        db.commit()
        page = ask("fuera")
        assert (page["purchases"], page["total"]) == (purchases, 362691.0 * purchases)

    def test_order_minus_one_is_no_order(self, db, ask, grant, reinvoiced):
        """GBP writes -1 in a document without an order: it joins no sale, whatever hangs from that number."""
        grant("ml", "fuera", "tn")
        _tn(db, 4471, total=Decimal("362691"))
        _tn_mirror(db, -1, 4471)
        db.add(SaleOrderHeader(comp_id=1, bra_id=1, soh_id=-1, cust_id=CUSTOMER, mlo_id=555, ws_internalid="4471"))
        for t in db.query(CommercialTransaction).filter(CommercialTransaction.ct_transaction > 7000):
            t.ct_soh_id, t.ct_soh_bra_id = -1, 1
        db.query(CommercialTransaction).filter_by(ct_transaction=7910).one().mlo_id = -1
        db.flush()
        assert _texts(ask("fuera")["rows"][0]) == ["Misma venta, refacturada"]
        assert _texts(ask("tn")["rows"][0]) == ["Enviado"]
        assert (ask("ml")["count"], _panel(ask, "ml", "fuera")) == (2, (362691.0, 1))
        assert ask("tn")["total"] == 362691.0

    @pytest.mark.parametrize("customer", [CUSTOMER, ELSEWHERE])
    def test_a_new_invoice_that_por_fuera_leaves_out_is_shown_with_its_sale(self, db, ask, grant, customer):
        """Its seller is one por fuera excludes (44 of the 49 cases in prod): without it the purchase would vanish."""
        n = _ml(db, invoice_to=None)
        _gbp(db, 7001, date(2026, 11, 16), "1000", customer=customer, mlo_id=n)
        _gbp(db, 7002, date(2026, 11, 20), "1000", "Nc", customer=customer)
        _gbp(db, 7003, date(2026, 11, 20), "1000", ct_soh_id=-1, ct_soh_bra_id=1)
        grant("ml")
        assert [r["amount"] for r in ask("ml")["rows"]] == [1000.0, -1000.0, 1000.0]
        assert _texts(ask("ml")["rows"][0]) == ["Misma venta, refacturada"]
        assert _summary(ask("ml")) == (1000.0, 1, "2026-11-14")
        grant("fuera")
        assert _panel(ask, "ml", "fuera") == (1000.0, 1)

    @pytest.mark.parametrize("source", ["ml", "fuera"])
    @pytest.mark.parametrize(
        "credited,again,total,purchases", [("300", 0, 700.0, 1), ("1000", 0, 0.0, 0), ("1000", 1, 1000.0, 1)]
    )
    def test_a_new_invoice_with_its_own_note(self, db, ask, grant, source, credited, again, total, purchases):
        """Invoiced, credited, invoiced again, credited again, and a third time: por fuera has only the first one."""
        grant("ml", "fuera")
        n = _ml(db, invoice_to=None) if source == "ml" else None
        _gbp(db, 7001, date(2026, 11, 16), "1000", mlo_id=n)
        if source == "fuera":
            _in_por_fuera(db, 7001, date(2026, 11, 16), "1000")
        _gbp(db, 7002, date(2026, 11, 17), "1000", "Nc")
        _gbp(db, 7003, date(2026, 11, 17), "1000")
        _gbp(db, 7004, date(2026, 11, 18), credited, "Nc")
        if again:
            _gbp(db, 7005, date(2026, 11, 18), "1000")
        assert _panel(ask, "ml", "fuera") == (total, purchases)
        titles = [r["title"] for s in ("ml", "fuera") for r in ask(s)["rows"]]
        assert len(titles) == len(set(titles)) == 4 + again

    def test_a_new_por_fuera_invoice_that_it_leaves_out_too(self, db, ask, grant):
        grant("fuera")
        _gbp(db, 7001, OCT_16, "1210")
        _in_por_fuera(db, 7001, OCT_16, "1210")
        _gbp(db, 7002, OCT_27, "1210", "Nc")
        _gbp(db, 7003, OCT_27, "1210")
        page = ask("fuera")
        assert [r["amount"] for r in page["rows"]] == [1210.0, -1210.0, 1210.0]
        assert _summary(page) == (1210.0, 1, "2026-10-27")

    def test_each_one_only_with_the_permission_of_its_source(self, ask, grant, reinvoiced):
        grant("fuera")
        page = ask("fuera")
        assert (len(page["rows"]), _texts(page["rows"][0])) == (1, [])
        assert "7744" not in str(page) and "7909" not in str(page)

    def test_who_sees_only_mercado_libre_does_not_read_the_por_fuera_one(self, ask, grant, reinvoiced):
        grant("ml")
        page = ask("ml")
        assert (len(page["rows"]), _summary(page)) == (2, (0.0, 0, None))

    def test_a_sale_in_force_under_another_number_is_still_theirs(self, db, ask, grant):
        grant("ml", "fuera")
        n = _ml(db, invoice_to=None)
        _gbp(db, 7744, OCT_16, "1000", customer=ELSEWHERE, mlo_id=n)
        _gbp(db, 7909, OCT_27, "400", "Nc", customer=ELSEWHERE)
        assert ask("ml")["rows"] == []

    def test_a_note_of_a_mercado_libre_sale_loaded_in_por_fuera_goes_with_its_sale(self, db, ask, grant):
        """GBP issues them in the common series, so por fuera loads them."""
        n = _ml(db, invoice_to=None)
        _gbp(db, 7001, date(2026, 11, 16), "1000", items=(1,), mlo_id=n)
        _gbp(db, 7002, date(2026, 11, 20), "1000", "Nc", items=(1,))
        _in_por_fuera(db, 7002, date(2026, 11, 20), "1000", "Nc")
        grant("fuera")
        assert ask("fuera")["rows"] == []
        grant("ml")
        assert ask("fuera")["rows"] == []
        assert [r["amount"] for r in ask("ml")["rows"]] == [-1000.0, 1000.0]
        assert _panel(ask, "ml", "fuera") == (0.0, 0)

    @pytest.mark.parametrize("ops", [{"payment_status": "refunded"}, {"status": "cancelled"}])
    def test_a_return_of_mercado_libre_and_its_note_are_not_subtracted_twice(self, db, ask, grant, ops):
        grant("ml")
        _ml(db)
        n = _ml(db, invoice_to=None, ops=ops)
        _gbp(db, 7001, date(2026, 11, 16), "1000", mlo_id=n)
        _gbp(db, 7002, date(2026, 11, 20), "1000", "Nc")
        page = ask("ml")
        assert _summary(page) == (1000.0, 1, "2026-11-14")
        assert _texts(_row(page, "Nota de crédito")) == ["Devolución", "Ya descontada"]
        assert (_row(page, "Factura")["void"], _row(page, "Nota de crédito")["void"]) == (True, True)

    def test_a_partial_note_lowers_the_sale_and_it_is_still_a_purchase(self, db, ask, grant):
        grant("ml")
        n = _ml(db, invoice_to=None, ops={"status": "partially_refunded"})
        _gbp(db, 7001, date(2026, 11, 16), "1000", mlo_id=n)
        _gbp(db, 7002, date(2026, 11, 20), "300", "Nc")
        page = ask("ml")
        assert _summary(page) == (700.0, 1, "2026-11-14")
        assert _texts(_row(page, "Factura")) == ["Con nota de crédito"]
        assert _row(page, "Nota de crédito")["detail"] == ["Descuenta de la Factura A 0003-00007001"]

    def test_a_cart_with_one_order_returned_and_its_note(self, db, ask, grant):
        grant("ml")
        kept = _ml(db, invoice_to=None, ml_pack_id="77")
        _ml(db, invoice_to=None, ml_pack_id="77", items=((2, 1, "400"),), ops={"payment_status": "refunded"})
        _gbp(db, 7001, date(2026, 11, 16), "1400", items=(1, 2), mlo_id=kept)
        _gbp(db, 7002, date(2026, 11, 20), "400", "Nc", items=(2,))
        page = ask("ml")
        assert _summary(page) == (1000.0, 1, "2026-11-14")
        assert _row(page, "Nota de crédito")["amount"] == -400.0

    def test_a_mercado_libre_sale_invoiced_again_in_its_series(self, db, ask, grant):
        grant("ml")
        n = _ml(db, invoice_to=None)
        _gbp(db, 7001, date(2026, 11, 16), "1000", mlo_id=n)
        _gbp(db, 7002, date(2026, 11, 20), "1000", "Nc")
        _gbp(db, 7003, date(2026, 11, 20), "1000", mlo_id=n)
        page = ask("ml")
        assert [r["amount"] for r in page["rows"]] == [1000.0, -1000.0, 1000.0]
        assert _texts(page["rows"][0]) == ["Misma venta, refacturada"]
        assert _summary(page) == (1000.0, 1, "2026-11-14")

    @pytest.mark.parametrize("state,total", [({}, (0.0, 0, None)), ({"payment_status": "refunded"}, (0.0, 0, None))])
    def test_tienda_nube(self, db, ask, grant, state, total):
        grant("tn")
        _tn(db, 4471, total=Decimal("1210"), **state)
        _tn_mirror(db, 60, 4471)
        _gbp(db, 7001, date(2026, 11, 5), "1210", ct_soh_id=60, ct_soh_bra_id=1)
        _gbp(db, 7002, date(2026, 11, 9), "1210", "Nc")
        page = ask("tn")
        assert [r["amount"] for r in page["rows"]] == [-1210.0, 1210.0]
        assert _summary(page) == total

    def test_por_fuera_invoice_note_and_invoice(self, db, ask, grant):
        grant("fuera")
        _product(db, 1)
        for ct, day, kind in ((7001, OCT_16, "Fc"), (7002, OCT_27, "Nc"), (7003, OCT_27, "Fc")):
            _gbp(db, ct, day, "1210", kind)
            _in_por_fuera(db, ct, day, "1210", kind)
        page = ask("fuera")
        assert [r["amount"] for r in page["rows"]] == [1210.0, -1210.0, 1210.0]
        assert [_texts(r) for r in page["rows"]] == [
            ["Misma venta, refacturada"],
            ["Devolución"],
            ["Anulada con nota de crédito"],
        ]
        assert _summary(page) == (1210.0, 1, "2026-10-27")

    def test_an_invoice_and_its_note_that_por_fuera_leaves_out_are_shown_and_add_nothing(self, db, ask, grant):
        """Two equal invoices and a note of another series: the loader keeps one invoice and neither of the others."""
        grant("fuera")
        _gbp(db, 7001, OCT_27, "1210")
        _in_por_fuera(db, 7001, OCT_27, "1210")
        _gbp(db, 7002, OCT_27, "1210")
        _gbp(db, 7003, OCT_27, "1210", "Nc")
        page = ask("fuera")
        assert (page["count"], _summary(page)) == (3, (1210.0, 1, "2026-10-27"))
        assert [r["void"] for r in page["rows"]] == [True, True, False]

    def test_a_note_that_fits_two_invoices_lowers_the_total(self, db, ask, grant):
        grant("fuera")
        for ct in (7001, 7002):
            _gbp(db, ct, OCT_16, "1210")
            _in_por_fuera(db, ct, OCT_16, "1210")
        _gbp(db, 7003, OCT_27, "200", "Nc")
        page = ask("fuera")
        assert page["rows"][0]["detail"] == ["Puede ser de más de una factura"]
        assert _summary(page) == (2220.0, 2, "2026-10-16")
        # Never more than what those invoices added, however many notes there are.
        for ct in (7004, 7005, 7006):
            _gbp(db, ct, OCT_27, "1100", "Nc")
        assert ask("fuera")["total"] >= 0

    def test_a_doubtful_note_never_keeps_a_later_one_from_its_exact_invoice(self, db, ask, grant):
        grant("fuera")
        for ct, total in ((7001, "1000"), (7002, "1210")):
            _gbp(db, ct, OCT_16, total)
            _in_por_fuera(db, ct, OCT_16, total)
        _gbp(db, 7003, date(2026, 10, 20), "200", "Nc")  # of either one
        _gbp(db, 7004, OCT_27, "1210", "Nc")
        page = ask("fuera")
        assert page["rows"][0]["detail"] == ["Anula la Factura A 0003-00007002"]
        assert _summary(page) == (800.0, 1, "2026-10-16")

    @pytest.mark.parametrize("loaded", [True, False])
    def test_a_note_whose_invoice_is_nowhere_is_shown_and_lowers_nothing(self, db, ask, grant, loaded):
        grant("fuera")
        _product(db, 1)
        _gbp(db, 7003, OCT_27, "1210", "Nc")
        if loaded:
            _in_por_fuera(db, 7003, OCT_27, "1210", "Nc")
        page = ask("fuera")
        assert _texts(page["rows"][0]) == ["Devolución", "No encontramos la factura"]
        assert (page["rows"][0]["amount"], _summary(page)) == (-1210.0, (0.0, 0, None))
        # Nor from another purchase, too small to be the one.
        _gbp(db, 7001, OCT_16, "605")
        _in_por_fuera(db, 7001, OCT_16, "605")
        assert _summary(ask("fuera")) == (605.0, 1, "2026-10-16")

    @pytest.mark.parametrize("link", [{"mlo_id": 999}, {"df_id": 131}, "line"])
    def test_a_sale_our_copy_does_not_have_comes_with_its_invoice(self, db, ask, grant, link):
        """Mercado Libre's sales of early 2025: GBP has the invoice and the note, the sales table does not start yet."""
        grant("ml", "fuera")
        _gbp(db, 7001, date(2025, 2, 3), "1000", items=(1,), **({} if link == "line" else link))
        if link == "line":
            db.query(ItemTransaction).one().it_note2 = "Orden#2000000000000999"
        _gbp(db, 7002, date(2025, 2, 20), "300", "Nc", items=(1,))
        page = ask("ml")
        assert [r["amount"] for r in page["rows"]] == [-300.0, 1000.0]
        assert _summary(page) == (700.0, 1, "2025-02-03")
        _gbp(db, 7003, date(2025, 3, 1), "700", "Nc", items=(1,))
        page = ask("ml")
        assert (page["count"], _summary(page)) == (3, (0.0, 0, None))
        assert ask("fuera")["rows"] == []

    @pytest.mark.parametrize("link", [{"mlo_id": 999}, {"df_id": 131}])
    def test_a_sale_our_copy_does_not_have_is_added_by_its_invoice(self, db, ask, grant, link):
        """Owner 30/12: also without a note."""
        grant("fuera")
        _gbp(db, 7001, date(2025, 2, 3), "1000", **link)
        assert ask("fuera")["rows"] == []
        grant("ml")
        page = ask("ml")
        assert _rows(page) == [("2025-02-03", "Factura A 0003-00007001", 1000.0)]
        assert (page["rows"][0]["detail"], _texts(page["rows"][0])) == (["Solo tenemos la factura"], [])
        assert _summary(page) == (1000.0, 1, "2025-02-03")
        assert ask("fuera")["rows"] == []
        assert ask("ml", recent=True)["count"] == 0

    @pytest.mark.parametrize("buyer,rows,total", [(CUIT, 1, 1000.0), (OTHER_CUIT, 0, 0.0)])
    def test_a_sale_our_copy_has_is_never_shown_by_its_invoice_too(self, db, ask, grant, buyer, rows, total):
        """The invoice carries no `mlo_id`, only the order in its line; a buyer with another document is not joined."""
        grant("ml")
        n = _ml(db, buyer=buyer, invoice_to=None)
        _gbp(db, 7001, date(2026, 11, 15), "1000", items=(1,), df_id=131)
        db.query(ItemTransaction).one().it_note2 = f"Orden#{2 * 10**15 + n}"
        db.flush()
        page = ask("ml")
        assert (page["count"], page["total"]) == (rows, total)
        assert "7001" not in str(page)

    def test_a_cart_with_an_order_in_our_copy_is_added_once(self, db, ask, grant):
        grant("ml")
        n = _ml(db, invoice_to=None, ml_pack_id="77")
        _gbp(db, 7001, date(2026, 11, 15), "1400", items=(1,), mlo_id=n)
        db.query(ItemTransaction).one().it_note2 = f"Orden#{2 * 10**15 + n} Orden#2000000000000999"
        db.flush()
        page = ask("ml")
        assert (page["count"], page["purchases"]) == (1, 1) and "7001" not in str(page)

    @pytest.mark.parametrize("names", [None, "Orden#77"])
    @pytest.mark.parametrize("note", [True, False])
    def test_a_loose_sale_and_an_invoice_that_does_not_lead_to_it_are_one(self, db, ask, grant, names, note):
        """The invoice names nothing, or the cart: same total and a few days after, it is that sale's."""
        grant("ml")
        _ml(db, invoice_to=None, ml_pack_id="77" if names else None)
        _gbp(db, 7001, date(2026, 11, 16), "1000", items=(1,), df_id=131)
        db.query(ItemTransaction).one().it_note2 = names
        if note:
            _gbp(db, 7002, date(2026, 11, 20), "300", "Nc", items=(1,))
        db.flush()
        assert _summary(ask("ml")) == (700.0 if note else 1000.0, 1, "2026-11-14")

    @pytest.mark.parametrize("names", [None, "Orden#77"])
    @pytest.mark.parametrize(
        "gone", [{"mlo_iscancelled": True}, {"ops": {"status": "paid", "payment_status": "refunded"}}]
    )
    def test_a_returned_sale_does_not_come_back_by_an_invoice_that_does_not_lead_to_it(
        self, db, ask, grant, names, gone
    ):
        grant("ml")
        _ml(db, invoice_to=None, ml_pack_id="77" if names else None, **gone)
        _gbp(db, 7001, date(2026, 11, 16), "1000", items=(1,), df_id=131)
        db.query(ItemTransaction).one().it_note2 = names
        db.flush()
        assert _summary(ask("ml")) == (0.0, 0, None)

    def test_the_invoice_is_of_the_sale_in_force_not_of_the_cancelled_one(self, db, ask, grant):
        """Cancelled and bought again: one invoice."""
        grant("ml")
        _ml(db, invoice_to=None, mlo_iscancelled=True, ml_date_created=datetime(2026, 11, 15, 10))
        _ml(db, invoice_to=None)
        _gbp(db, 7001, date(2026, 11, 16), "1000", items=(1,), df_id=131)
        assert _summary(ask("ml")) == (1000.0, 1, "2026-11-14")

    @pytest.mark.parametrize(
        "invoice,total",
        [("1400", 1400.0), ("400", 400.0), ("500", 400.0)],  # with the order we don't have; what is left; all of it
    )
    @pytest.mark.parametrize("names", ["Orden#77", "Orden#2000000000000999", None])
    def test_a_cart_with_a_cancelled_order(self, db, ask, grant, names, invoice, total):
        grant("ml")
        _ml(db, invoice_to=None, ml_pack_id="77", items=((1, 1, "400"),))
        _ml(db, invoice_to=None, ml_pack_id="77", items=((3, 1, "100"),), mlo_iscancelled=True)
        _gbp(db, 7001, date(2026, 11, 16), invoice, items=(1, 2), df_id=131)
        db.query(ItemTransaction).filter_by(item_id=2).one().it_note2 = names
        db.flush()
        assert _summary(ask("ml")) == (total, 1, "2026-11-14")

    def test_a_cart_in_force_goes_before_a_cancelled_sale_of_the_same_total(self, db, ask, grant):
        grant("ml")
        _ml(db, invoice_to=None, items=((1, 1, "1400"),), mlo_iscancelled=True)
        _ml(db, invoice_to=None, ml_pack_id="77", items=((1, 1, "400"),))
        _gbp(db, 7001, date(2026, 11, 16), "1400", items=(1, 2), df_id=131)
        assert _summary(ask("ml")) == (1400.0, 1, "2026-11-14")

    def test_a_cart_partly_in_our_copy_is_its_invoice(self, db, ask, grant):
        """The invoice names the order we don't have; the other one of the cart is among its products."""
        grant("ml")
        _ml(db, invoice_to=None, ml_pack_id="77", items=((1, 1, "400"),))
        _gbp(db, 7001, date(2026, 11, 16), "1400", items=(1, 2), df_id=131)
        db.query(ItemTransaction).filter_by(item_id=2).one().it_note2 = "Orden#2000000000000999"
        _gbp(db, 7002, date(2026, 11, 20), "300", "Nc", items=(1,))
        assert _summary(ask("ml")) == (1100.0, 1, "2026-11-14")

    @pytest.mark.parametrize(
        "day,total,sale",
        [
            (date(2026, 12, 10), "1000", {}),  # weeks later
            (date(2026, 11, 10), "1000", {}),  # invoiced before the sale
            (date(2026, 11, 16), "1500", {}),  # another amount, no cart
            (date(2026, 11, 16), "1500", {"ml_pack_id": "77", "items": ((9, 1, "1000"),)}),  # a cart of other products
        ],
    )
    def test_an_invoice_of_another_purchase_still_adds(self, db, ask, grant, day, total, sale):
        grant("ml")
        _ml(db, invoice_to=None, **sale)
        _gbp(db, 7001, day, total, items=(1,), df_id=131)
        page = ask("ml")
        assert (page["total"], page["purchases"]) == (1000.0 + float(total), 2)

    def test_each_loose_sale_takes_one_invoice(self, db, ask, grant):
        grant("ml")
        _ml(db, invoice_to=None)
        for ct in (7001, 7002):
            _gbp(db, ct, date(2026, 11, 16), "1000", items=(1,), df_id=131)
        page = ask("ml")
        assert (page["total"], page["purchases"]) == (2000.0, 2)

    @pytest.mark.parametrize("link", [{"mlo_id": 999}, {"df_id": 131}])
    def test_a_mercado_libre_note_without_its_invoice_asks_for_that_permission(self, db, ask, grant, link):
        grant("fuera")
        _gbp(db, 7002, date(2026, 11, 20), "300", "Nc", **link)
        assert ask("fuera")["rows"] == []
        grant("ml")
        assert ask("fuera")["rows"] == []
        page = ask("ml")
        assert (page["count"], page["total"]) == (1, 0.0)

    def test_two_invoices_of_one_sale_our_copy_does_not_have_are_one_purchase(self, db, ask, grant):
        grant("ml")
        for ct in (7001, 7002):
            _gbp(db, ct, date(2025, 2, 3), "500", mlo_id=999)
        assert _summary(ask("ml")) == (1000.0, 1, "2025-02-03")

    def test_one_that_only_its_line_names_is_added_too(self, db, ask, grant):
        """Neither `mlo_id` nor a Mercado Libre series."""
        grant("ml")
        _gbp(db, 7001, date(2025, 2, 3), "1000", items=(1,), df_id=105)
        db.query(ItemTransaction).one().it_note2 = "Orden#2000000000000999"
        db.flush()
        assert _summary(ask("ml")) == (1000.0, 1, "2025-02-03")

    @pytest.mark.parametrize("link", [{"mlo_id": 999}, {"soh_mlid": "2000000000000999"}])
    @pytest.mark.parametrize("branch,total", [(1, 1000.0), (2, 0.0)])
    def test_one_that_only_its_order_names_is_added_too(self, db, ask, grant, link, branch, total):
        """The order is that very number of that very branch."""
        grant("ml")
        _gbp(db, 7001, date(2025, 2, 3), "1000", df_id=105, ct_soh_id=5, ct_soh_bra_id=1)
        db.add(SaleOrderHeader(comp_id=1, bra_id=branch, soh_id=5, cust_id=CUSTOMER, **link))
        db.flush()
        assert ask("ml")["total"] == total

    def test_one_that_mercado_libre_gave_back_is_not_added(self, db, ask, grant):
        grant("ml")
        _gbp(db, 7001, date(2026, 4, 3), "1000", items=(1,), df_id=131)
        db.query(ItemTransaction).one().it_note2 = "Orden#2000000000000999"
        db.add(MlOrdersOps(order_id=2000000000000999, seller_id=1, ml_last_updated=NOW, status="cancelled"))
        db.flush()
        page = ask("ml")
        assert (page["rows"][0]["void"], _summary(page)) == (True, (0.0, 0, None))

    def test_one_already_in_por_fuera_is_added_there_only(self, db, ask, grant):
        grant("ml", "fuera")
        _gbp(db, 7001, OCT_16, "1210", df_id=131)
        _in_por_fuera(db, 7001, OCT_16, "1210")
        assert _panel(ask, "ml", "fuera") == (1210.0, 1)
        assert ask("ml")["rows"] == []

    @pytest.mark.parametrize("seed", range(12))
    def test_no_total_is_ever_negative(self, db, ask, grant, seed):
        """Any mix of invoices and notes: in the copy or not, returned or not, tied or not, old or recent."""
        grant("ml", "fuera")
        pick = random.Random(seed)
        for ct in range(7001, 7021):
            day = date(2025, 10, 1) + timedelta(days=(ct - 7001) * 20 + pick.randrange(20))
            total, items = pick.choice(["500", "800", "1000", "1000"]), pick.choice([(), (1,), (2,), (1, 2)])
            if pick.random() < 0.5:
                _gbp(db, ct, day, total, "Nc", items=items)
                if pick.random() < 0.4:
                    _in_por_fuera(db, ct, day, total, "Nc")
                continue
            where = pick.choice(["fuera", "nowhere", "missing", "sale", "returned"])
            sold = str(int(total) - pick.choice([0, 90]))  # the invoice may add the shipping
            state = {"payment_status": "refunded"} if where == "returned" else None
            moment = datetime(day.year, day.month, day.day)
            mlo_id = {"missing": 10**6 + ct}.get(where)
            if where in ("sale", "returned"):
                mlo_id = _ml(db, invoice_to=None, items=((1, 1, sold),), ops=state, ml_date_created=moment)
            _gbp(db, ct, day, total, items=items, mlo_id=mlo_id)
            if where == "fuera":
                _in_por_fuera(db, ct, day, total)
        for source in ("ml", "fuera"):
            for recent in (True, False):
                assert ask(source, recent=recent)["total"] >= 0

    @pytest.mark.parametrize("source", ["fuera", "ml"])
    def test_in_the_last_12_months_a_note_of_an_older_purchase_lowers_nothing(self, db, ask, grant, source):
        grant(source)
        old, new = date(2025, 12, 1), date(2026, 1, 20)
        _gbp(db, 7001, old, "1210", mlo_id=999 if source == "ml" else None)
        if source == "fuera":
            _in_por_fuera(db, 7001, old, "1210")
        _gbp(db, 7002, new, "1210", "Nc")
        assert _summary(ask(source)) == (0.0, 0, None)
        page = ask(source, recent=True)
        assert _texts(page["rows"][0]) == ["Devolución", "De una compra anterior"]
        assert (page["count"], _summary(page)) == (1, (0.0, 0, None))

    def test_a_deleted_or_cancelled_note_is_no_note(self, db, ask, grant):
        grant("fuera")
        _gbp(db, 7001, OCT_16, "1210")
        _in_por_fuera(db, 7001, OCT_16, "1210")
        _gbp(db, 7002, OCT_27, "1210", "Nc", borrado_en_gbp_at=NOW)
        _gbp(db, 7003, OCT_27, "1210", "Nc", ct_isCancelled=True)
        page = ask("fuera")
        assert (page["count"], _summary(page)) == (1, (1210.0, 1, "2026-10-16"))

    def test_the_original_line_wins_over_the_amount(self, db, ask, grant):
        grant("fuera")
        for ct, total in ((7001, "1210"), (7002, "605")):
            _gbp(db, ct, OCT_16, total, items=(1,))
            _in_por_fuera(db, ct, OCT_16, total)
        _gbp(db, 7003, OCT_27, "605", "Nc", items=(1,))
        db.query(ItemTransaction).filter_by(ct_transaction=7003).one().it_transaction_original = 70010
        db.flush()
        assert ask("fuera")["rows"][0]["detail"] == ["Descuenta de la Factura A 0003-00007001"]

    def test_a_second_equal_purchase_is_no_replacement(self, db, ask, grant):
        grant("fuera")
        for ct, day in ((7001, OCT_16), (7002, OCT_27)):
            _gbp(db, ct, day, "1210")
            _in_por_fuera(db, ct, day, "1210")
        page = ask("fuera")
        assert [_texts(r) for r in page["rows"]] == [[], []]
        assert _summary(page) == (2420.0, 2, "2026-10-27")

    def test_a_limited_seller_does_not_see_the_notes_of_others(self, db, ask, grant, active_user):
        grant("ventas_fuera.ver_metricas_pdf")
        active_user.sm_id = BETO
        db.commit()
        _gbp(db, 7001, OCT_16, "1210")
        _in_por_fuera(db, 7001, OCT_16, "1210", seller="ANA VENTAS")
        _gbp(db, 7002, OCT_27, "1210", "Nc")
        _gbp(db, 7003, OCT_27, "99", "Nc")
        assert ask("fuera")["rows"] == []


def test_a_pm_sees_an_invoice_without_its_sale_only_if_all_of_it_is_theirs(db, ask, grant, active_user):
    grant("ml")
    _product(db, 1, "MIA")
    _product(db, 2, "AJENA")
    db.add(MarcaPM(marca="MIA", categoria="CAT", usuario_id=active_user.id))
    db.flush()
    for ct, items in ((7001, (1,)), (7002, (2,)), (7003, (1, 2)), (7004, ())):
        _gbp(db, ct, date(2025, 2, 3), "1000", items=items, mlo_id=ct)
    page = ask("ml")
    assert [r["title"] for r in page["rows"]] == ["Factura A 0003-00007001"]
    assert _summary(page) == (1000.0, 1, "2025-02-03")


def test_a_pm_reads_only_their_part_of_a_note(db, ask, grant, active_user):
    grant("ml")
    _product(db, 1, "MIA")
    _product(db, 2, "AJENA")
    db.add(MarcaPM(marca="MIA", categoria="CAT", usuario_id=active_user.id))
    db.flush()
    n = _ml(db, items=((1, 1, "1000"), (2, 1, "7000")), invoice_to=None)
    _gbp(db, 7001, date(2026, 11, 16), "8000", items=(1, 2), mlo_id=n)
    _gbp(db, 7002, date(2026, 11, 18), "500", "Nc", items=(2,))
    page = ask("ml")
    assert ([r["amount"] for r in page["rows"]], page["total"]) == ([1000.0], 1000.0)
    _gbp(db, 7003, date(2026, 11, 20), "7500", "Nc", items=(1, 2))
    page = ask("ml")
    # Not the note of the other brand, nor the whole amount of the one that mixes both.
    assert [r["amount"] for r in page["rows"]] == [-1000.0, 1000.0]
    assert _summary(page) == (0.0, 0, None)


def test_a_pm_reads_their_own_note_and_the_rest_of_their_part(db, ask, grant, active_user):
    grant("ml")
    _product(db, 1, "MIA")
    _product(db, 2, "AJENA")
    db.add(MarcaPM(marca="MIA", categoria="CAT", usuario_id=active_user.id))
    db.flush()
    n = _ml(db, items=((1, 1, "1000"), (2, 1, "7000")), invoice_to=None)
    _gbp(db, 7001, date(2026, 11, 16), "8000", items=(1, 2), mlo_id=n)
    _gbp(db, 7002, date(2026, 11, 18), "300", "Nc", items=(1,))
    page = ask("ml")
    assert ([r["amount"] for r in page["rows"]], page["total"]) == ([-300.0, 1000.0], 700.0)
    _gbp(db, 7003, date(2026, 11, 20), "7700", "Nc", items=(1, 2))
    page = ask("ml")
    assert ([r["amount"] for r in page["rows"]], _summary(page)) == ([-700.0, -300.0, 1000.0], (0.0, 0, None))
