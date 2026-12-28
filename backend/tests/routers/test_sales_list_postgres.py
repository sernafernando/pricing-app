# ruff: noqa: F811 - the fixtures of the sales' tests are imported by name
"""The list of the sales loaded in Pricing (odoo-roadmap G): the state of each, its filters and counts, and who sees
which. On Postgres. Invented data."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.odoo_cliente import OdooCliente
from app.models.venta_pedido import (
    ANULADO,
    CERRADO,
    EMITIDO,
    ENVIANDO,
    FACTURA,
    NOTA_CREDITO,
    RECHAZADO,
    VentaDocumento,
    VentaDocumentoLinea,
    VentaPedido,
)
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401 - fixtures
    ANA,
    BETO,
    CABLE,
    CLIENTE,
    PERMISO,
    SOLO_GBP,
    URL,
    client,
    db,
    usuario,
)

pytestmark = pytest.mark.postgres

SOON = datetime(2026, 12, 28, 12, tzinfo=UTC)


def _sale(db: Session, **changes) -> VentaPedido:
    sale = VentaPedido(**{"pricing_cust_id": CLIENTE, "sm_id": ANA, "canal": "fuera"} | changes)
    db.add(sale)
    db.flush()
    return sale


def _document(db: Session, sale: VentaPedido, status: str, number: int = 0, units: int = 2, **changes):
    issued = {
        "odoo_move_id": 1000 + number,
        "ambiente": "homologation",
        "tipo": "3" if "origen_id" in changes else "1",
        "letra": "A",
        "numero": f"00001-{number:08d}",
        "fecha": date(2026, 12, 28),
        "cae": "86000000000001",
        "cae_vence": date(2027, 1, 7),
        "neto": Decimal(100),
        "importe_iva": Decimal(21),
        "total": Decimal(121),
    }
    document = VentaDocumento(
        pedido_id=sale.id,
        estado=status,
        receptor_cust_id=sale.pricing_cust_id,
        receptor_documento_tipo="CUIT",
        receptor_documento="30000000007",
        receptor_condicion_iva="Responsable Inscripto",
        moneda="ARS",
        cotizacion=1,
        **{"clase": FACTURA} | (issued if status == EMITIDO else {}) | changes,
    )
    document.lineas = [
        VentaDocumentoLinea(renglon=1, item_id=CABLE, descripcion="Cable demo", cantidad=units, precio_neto=50, iva=21)
    ]
    db.add(document)
    db.flush()
    return document


def _shipment(db: Session, sale: VentaPedido, status: str = "ready_to_ship", flag: str | None = None) -> None:
    number = db.query(EtiquetaEnvio).count()
    db.add(
        EtiquetaEnvio(
            shipping_id=f"MAN_DEMO_{number}",
            fecha_envio=date(2026, 12, 29),
            es_manual=True,
            manual_status=status,
            flag_envio=flag,
            sale_order_id=sale.id,
        )
    )
    db.flush()


def _read(client: TestClient, **params) -> dict:
    r = client.get(URL, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _ids(client: TestClient, **params) -> list[int]:
    return [p["id"] for p in _read(client, **params)["pedidos"]]


def _one_of_each(db: Session) -> dict[str, int]:
    """A sale in every state there is, some with more than one invoice."""
    sales = {}

    def add(state: str, **changes) -> VentaPedido:
        sale = _sale(db, **changes)
        sales[state] = sale.id
        return sale

    add("draft")
    _document(db, add("sending"), ENVIANDO, proximo_intento_el=SOON)
    _document(db, add("unanswered"), ENVIANDO, proximo_intento_el=SOON, intentos=1)
    _document(db, add("review"), ENVIANDO, proximo_intento_el=SOON, intentos=5)
    _document(db, add("refused"), RECHAZADO)  # and back to draft, to correct it
    _document(db, add("closed"), CERRADO, resuelto_nota="No salió")
    sale = add("invoiced")
    first = _document(db, sale, EMITIDO, 1)
    _document(db, sale, EMITIDO, 2, clase=NOTA_CREDITO, origen_id=first.id)
    # Invoiced again, and that one credited only in part.
    second = _document(db, sale, EMITIDO, 3)
    _document(db, sale, EMITIDO, 4, units=1, clase=NOTA_CREDITO, origen_id=second.id)
    sale = add("credited")
    first = _document(db, sale, EMITIDO, 5)
    _document(db, sale, EMITIDO, 6, clase=NOTA_CREDITO, origen_id=first.id)
    _document(db, sale, ENVIANDO, clase=NOTA_CREDITO, origen_id=first.id, proximo_intento_el=SOON)
    sale = add("cancelled", estado=ANULADO)
    _document(db, sale, RECHAZADO)
    return sales


def test_every_sale_is_in_one_state_and_each_has_its_filter(client, db) -> None:
    sales = _one_of_each(db)
    everything = _read(client)
    assert {p["state"]: p["id"] for p in everything["pedidos"]} == sales
    assert everything["counts"] == dict.fromkeys(sales, 1)
    assert everything["total"] == len(sales) == 9
    for state, sale_id in sales.items():
        page = _read(client, state=state)
        assert ([p["id"] for p in page["pedidos"]], page["total"]) == ([sale_id], 1)
        assert page["counts"] == everything["counts"]
    assert client.get(URL, params={"state": "sin_facturar"}).status_code == 422


def test_a_credit_note_on_its_way_does_not_move_the_sale(client, db) -> None:
    sale = _sale(db)
    invoice = _document(db, sale, EMITIDO, 1)
    _document(db, sale, ENVIANDO, clase=NOTA_CREDITO, origen_id=invoice.id, proximo_intento_el=SOON)
    assert _read(client)["counts"] == {"invoiced": 1}


def test_pages_are_newest_first_and_skip_nobody(client, db) -> None:
    ids = [_sale(db).id for _ in range(5)][::-1]
    pages = [_read(client, limit=2, offset=o) for o in (0, 2, 4, 6)]
    assert [[p["id"] for p in page["pedidos"]] for page in pages] == [ids[:2], ids[2:4], ids[4:], []]
    assert {page["total"] for page in pages} == {5}
    assert client.get(URL, params={"limit": 201}).status_code == 422


def test_it_finds_by_customer_document_sale_and_invoice(client, db) -> None:
    db.add(
        OdooCliente.desde_gbp(
            SOLO_GBP,
            nombre="Comercio Viejo SRL",
            documento_tipo="CUIT",
            documento="30000000015",
            condicion_fiscal="Responsable Inscripto",
            origen="alta",
        )
    )
    db.flush()
    demo, old = _sale(db), _sale(db, pricing_cust_id=SOLO_GBP)
    _document(db, old, EMITIDO, 77)
    for text in ("comercio demo", "30-00000000-7", "30000000007", str(demo.id), f" {demo.id} "):
        assert _ids(client, q=text) == [demo.id], text
    for text in ("viejo", "30000000015", "77", "00000077", "00001-00000077", "0001-0000007"):
        assert _ids(client, q=text) == [old.id], text
    assert _ids(client, q="Comercio") == [old.id, demo.id]
    # A short number is not looked for inside a CUIT.
    for text in ("000", "7" * 30, "²"):
        assert _ids(client, q=text) == [], text
    assert _read(client, q="viejo")["counts"] == {"invoiced": 1}


def test_the_days_are_the_ones_of_argentina(client, db) -> None:
    late = _sale(db, creado_el=datetime(2026, 12, 28, 2, 30, tzinfo=UTC))  # 23:30 of the 27th
    early = _sale(db, creado_el=datetime(2026, 12, 28, 3, 0, tzinfo=UTC))
    assert _ids(client, date_from="2026-12-28") == [early.id]
    assert _ids(client, date_to="2026-12-27") == [late.id]
    assert _ids(client, date_from="2026-12-27", date_to="2026-12-28") == [early.id, late.id]
    assert client.get(URL, params={"date_to": "9999-12-31"}).status_code == 422


def test_the_shipment_of_each_and_the_ones_without_one(client, db) -> None:
    none, two, out, annulled, sent = (_sale(db) for _ in range(5))
    _shipment(db, two, "delivered")
    _shipment(db, two, "ready_to_ship")
    _shipment(db, two, flag="duplicado")
    _shipment(db, out, flag="envio_cancelado")
    _shipment(db, annulled, flag="envio_cancelado")
    _shipment(db, sent, "delivered")
    _shipment(db, sent, "shipped")
    annulled.estado = ANULADO
    db.flush()
    page = _read(client)
    assert page["with_shipments"] is True
    assert {p["id"]: p["shipment"] for p in page["pedidos"]} == {
        none.id: None,
        two.id: {"status": "ready_to_ship", "flag": None, "count": 2},
        out.id: {"status": "ready_to_ship", "flag": "envio_cancelado", "count": 1},
        annulled.id: {"status": "ready_to_ship", "flag": "envio_cancelado", "count": 1},
        sent.id: {"status": "shipped", "flag": None, "count": 2},
    }
    without = _read(client, no_shipment=True)
    assert [p["id"] for p in without["pedidos"]] == [out.id, none.id]
    assert without["counts"] == {"draft": 2}


def test_shipments_are_not_mentioned_until_there_are(client, db, monkeypatch) -> None:
    _sale(db)
    monkeypatch.setattr(settings, "SALE_SHIPMENTS_ENABLED", False)
    assert _read(client)["with_shipments"] is False
    monkeypatch.setattr(settings, "SALE_SHIPMENTS_ENABLED", True)
    assert _read(client)["with_shipments"] is True


def test_who_sees_which(client, db, usuario) -> None:
    ana, beto = _sale(db), _sale(db, sm_id=BETO)
    _sale(db, canal="tn", canal_pedido="1", sm_id=None)
    _shipment(db, ana)
    everyone = _read(client)
    assert [p["id"] for p in everyone["pedidos"]] == [beto.id, ana.id]
    assert everyone["sellers"] == [{"sm_id": ANA, "nombre": "Ana Demo"}, {"sm_id": BETO, "nombre": "Beto Demo"}]
    assert _ids(client, seller_id=ANA) == [ana.id]
    usuario.sm_id = BETO
    usuario._permisos_cache = {PERMISO}
    own = _read(client)
    assert ([p["id"] for p in own["pedidos"]], own["counts"], own["sellers"]) == ([beto.id], {"draft": 1}, [])
    assert own["with_shipments"] is settings.SALE_SHIPMENTS_ENABLED
    assert _ids(client, seller_id=ANA) == _ids(client, q=str(ana.id)) == []
    usuario._permisos_cache = set()
    assert client.get(URL).status_code == 403
