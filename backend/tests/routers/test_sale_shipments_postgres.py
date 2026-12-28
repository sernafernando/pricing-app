# ruff: noqa: F811 - the fixtures of the invoices' tests are imported by name
"""The shipment of a venta por fuera (odoo-roadmap F): loaded and corrected from the sale, its cost in the markup as in
ventas por fuera, and what an invoice, a credit note and annulling the sale do to it. On Postgres. Invented data."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from threading import Barrier
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.document_message import DocumentMessage
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_envio_audit import EtiquetaEnvioAudit
from app.models.logistica import Logistica
from app.models.logistica_costo_cordon import LogisticaCostoCordon
from app.models.odoo_cliente import OdooCliente
from app.models.operador import Operador
from app.models.operador_actividad import OperadorActividad
from app.models.tb_customer import TBCustomer
from app.models.transporte import Transporte
from app.models.usuario import AuthProvider, Usuario
from app.models.venta_pedido import ANULADO, CONFIRMADO, VentaPedido, VentaPedidoLinea, NOTA_CREDITO, VentaDocumento
from app.routers import ventas_fuera_pedidos as router
from app.schemas.sale_shipments import NewShipmentIn
from app.services import sale_shipments
from app.services.etiquetas import manual_shipment
from app.services.ventas_fuera_pedidos import CambioAjeno
from tests.services.odoo.test_odoo_facturas import CATALOGO
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_ventas_fuera_facturas_postgres import (  # noqa: F401 - fixtures
    FACTURAR,
    _emitida,
    _facturar,
    _ver,
    odoo,
    venta,
    worker,
)
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401 - fixtures
    ANA,
    BETO,
    CABLE,
    CLIENTE,
    PERMISO,
    URL,
    VER_MARKUP,
    _con_total,
    _guardar,
    _linea,
    _mensaje,
    _pedido,
    client,
    db,
    usuario,
)

pytestmark = pytest.mark.postgres

LOAD = "pedidos.crear_envio_flex"
COSTS = "envios_flex.config"
SEE = "envios_flex.ver"
OTHER = 504
SHIPPING_ITEM = 460


@pytest.fixture(autouse=True)
def _open(db: Session, usuario: Usuario, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SALE_SHIPMENTS_ENABLED", True)
    monkeypatch.setattr(db, "close", lambda: None)  # the request's session is the test's
    # What the customer is charged for it is another file: test_sale_shipping_charge_postgres.
    monkeypatch.setattr(sale_shipments.sale_shipping_charge, "put", lambda *_, **__: [])
    located: list[str] = []

    async def geocode(shipping_id: str, **_) -> None:
        located.append(shipping_id)

    monkeypatch.setattr(router, "_geocode_envio_manual", geocode)
    db.info["located"] = located
    usuario._permisos_cache = {PERMISO, LOAD}


@pytest.fixture()
def carrier(db: Session) -> Logistica:
    """It charges $ 3.500 to the postcode 1000, an amount without VAT."""
    carrier = Logistica(nombre="Logística Demo", activa=True)
    db.add_all([carrier, CodigoPostalCordon(codigo_postal="1000", cordon="Cordón 1", localidad="Ciudad Demo")])
    db.flush()
    db.add(LogisticaCostoCordon(logistica_id=carrier.id, cordon="Cordon 1", costo=3500, vigente_desde=date(2026, 1, 1)))
    db.flush()
    return carrier


def _data(**changes) -> dict:
    return {
        "fecha_envio": "2026-12-29",
        "receiver_name": "Comercio Demo SA",
        "street_name": "Calle Inventada",
        "street_number": "742",
        "zip_code": "1000",
        "city_name": "Ciudad Demo",
        **changes,
    }


def _load(client: TestClient, sale: dict, **changes):
    return client.post(f"{URL}/{sale['id']}/envios", json=_data(**changes))


def _loaded(client: TestClient, sale: dict, **changes) -> dict:
    r = _load(client, sale, **changes)
    assert r.status_code == 201, r.text
    return r.json()["shipments"][-1]


def _view(client: TestClient, sale: dict) -> dict:
    r = client.get(f"{URL}/{sale['id']}/envios")
    assert r.status_code == 200, r.text
    return r.json()


def _row(db: Session, shipping_id: str) -> EtiquetaEnvio:
    return db.scalars(
        select(EtiquetaEnvio).where(EtiquetaEnvio.shipping_id == shipping_id).execution_options(populate_existing=True)
    ).one()


def _history(db: Session) -> list[str]:
    return list(db.scalars(select(DocumentMessage.body).order_by(DocumentMessage.id)))


def _credited(client: TestClient, sale: dict, worker) -> dict:
    invoice = _emitida(client, sale, worker)
    r = client.post(f"{URL}/{sale['id']}/documentos/{invoice['id']}/acreditar", json={"motivo": "Otros datos"})
    assert r.status_code == 202, r.text
    assert worker() == {"issued": 1}
    return invoice


def _cancel(client: TestClient, sale: dict, reason: str = "El cliente se arrepintió"):
    return client.post(f"{URL}/{sale['id']}/anular", json={"motivo": reason})


# --- Loading it --------------------------------------------------------------------------------------------------


def test_a_saved_draft_loads_its_shipment(client, db, usuario, carrier) -> None:
    card = db.scalars(select(TBCustomer).where(TBCustomer.cust_id == CLIENTE)).one()
    card.cust_address, card.cust_zip, card.cust_phone1 = "Calle Inventada 742", "1000", "1100000000"
    db.add(Logistica(nombre="Logística Vieja", activa=False))
    db.add(Transporte(nombre="Transporte Demo", activa=True, direccion="Terminal Demo 1"))
    db.flush()
    sale = _guardar(client)

    empty = _view(client, sale)
    assert (empty["enabled"], empty["can_load"], empty["shipments"]) == (True, True, [])
    assert empty["prefill"] == {
        "receiver_name": "Comercio Demo SA",
        "phone": "1100000000",
        "street_name": "Calle Inventada",
        "street_number": "742",
        "zip_code": "1000",
        "city_name": "Ciudad Demo",
    }
    assert [c["nombre"] for c in empty["logisticas"]] == ["Logística Demo"]
    assert [t["nombre"] for t in empty["transportes"]] == ["Transporte Demo"]

    shipment = _loaded(client, sale, logistica_id=carrier.id, comment="  Tocar timbre ", deposito_mensaje=" ")
    assert (shipment["status"], shipment["logistica"], shipment["comment"]) == (
        "ready_to_ship",
        "Logística Demo",
        "Tocar timbre",
    )
    assert (shipment["can_correct"], shipment["flag"], shipment["previous_customer"]) == (True, None, None)
    row = _row(db, shipment["shipping_id"])
    assert row.shipping_id.startswith("MAN_") and row.es_manual
    assert (row.sale_order_id, row.manual_cust_id, row.creado_por_usuario_id) == (sale["id"], CLIENTE, usuario.id)
    assert (row.manual_status, row.manual_deposito_mensaje, row.manual_soh_id) == ("ready_to_ship", None, None)
    assert _history(db) == ["Creó la venta", f"Cargó el envío {row.shipping_id}"]
    assert db.info["located"] == [row.shipping_id]


def test_a_second_one_is_asked_for_on_purpose(client, db) -> None:
    sale = _guardar(client)
    first = _loaded(client, sale)
    r = _load(client, sale)
    assert r.status_code == 409 and "ya tiene un envío" in _mensaje(r)
    assert _loaded(client, sale, seen=1)["shipping_id"] != first["shipping_id"]
    for s in _view(client, sale)["shipments"]:
        _row(db, s["shipping_id"]).flag_envio = "envio_cancelado"
    db.flush()
    assert _load(client, sale).status_code == 201  # the cancelled ones do not count


def test_a_second_one_sent_twice_is_one(client) -> None:
    """The first answer was lost, and the person tries again."""
    sale = _guardar(client)
    _loaded(client, sale)
    assert _load(client, sale, seen=1).status_code == 201
    r = _load(client, sale, seen=1)
    assert r.status_code == 409 and "Fijate en la caja" in _mensaje(r)
    assert len(_view(client, sale)["shipments"]) == 2


@pytest.fixture()
def committed(engine: Engine) -> Iterator[SimpleNamespace]:
    """A sale and a user that other connections see."""
    with Session(engine) as s:
        user = Usuario(
            username="concurrente",
            email="concurrente@example.com",
            nombre="Concurrente Demo",
            password_hash="x",
            auth_provider=AuthProvider.LOCAL,
            activo=True,
        )
        customer = OdooCliente.desde_gbp(
            599,
            nombre="Cliente Demo",
            documento_tipo="CUIT",
            documento="30000000007",
            condicion_fiscal="Responsable Inscripto",
            origen="alta",
        )
        s.add_all([user, customer])
        s.flush()
        sale = VentaPedido(pricing_cust_id=599, sm_id=ANA, creado_por_usuario_id=user.id)
        s.add(sale)
        s.commit()
        ids = SimpleNamespace(sale=sale.id, user=user.id)
    yield ids
    with Session(engine) as s:
        s.execute(delete(EtiquetaEnvio))
        s.execute(delete(DocumentMessage))
        s.execute(delete(VentaPedido).where(VentaPedido.id == ids.sale))
        s.execute(delete(OdooCliente).where(OdooCliente.pricing_cust_id == 599))
        s.execute(delete(Usuario).where(Usuario.id == ids.user))
        s.commit()


def test_two_at_once_make_one(engine, committed) -> None:
    start = Barrier(2)

    def load(_: int) -> bool:
        with Session(engine) as s:
            start.wait()
            try:
                user = SimpleNamespace(id=committed.user, sm_id=None)
                sale_shipments.load(s, user, committed.sale, NewShipmentIn(**_data()))
            except CambioAjeno:
                return False
            s.commit()
            return True

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(load, range(2))) == [False, True]


def test_two_in_the_same_second_have_their_own_number(engine, committed, monkeypatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None) -> datetime:
            return datetime(2026, 12, 28, 9, 0, 0, tzinfo=tz)

    monkeypatch.setattr(manual_shipment, "datetime", Clock)

    def create(s: Session) -> str:
        return manual_shipment.create(s, fecha_envio=date(2026, 12, 29)).shipping_id

    def second() -> str:
        with Session(engine) as s:
            number = create(s)
            s.commit()
            return number

    with Session(engine) as first, ThreadPoolExecutor(1) as pool:
        number = create(first)
        waiting = pool.submit(second)  # it counts none, and waits for the first to end
        with pytest.raises(TimeoutError):
            waiting.result(timeout=0.5)
        first.commit()
        assert (number, waiting.result(timeout=10)) == ("MAN_20261228090000_1", "MAN_20261228090000_2")


def test_who_may(client, db, usuario) -> None:
    sale = _guardar(client)
    shipment = _loaded(client, sale)
    path = f"{URL}/{sale['id']}/envios"

    usuario._permisos_cache = {PERMISO}
    seen = _view(client, sale)
    assert (seen["can_load"], seen["prefill"], seen["logisticas"]) == (False, None, [])
    assert seen["shipments"][0]["can_correct"] is False
    assert client.post(path, json=_data(seen=1)).status_code == 403
    assert client.put(f"{path}/{shipment['shipping_id']}", json=_data()).status_code == 403

    usuario._permisos_cache = {LOAD, SEE}
    assert client.get(path).status_code == 403
    assert client.post(path, json=_data(seen=1)).status_code == 403

    usuario._permisos_cache = {PERMISO, LOAD}
    usuario.sm_id = BETO  # the sale is Ana's
    assert client.get(path).status_code == 403
    assert client.post(path, json=_data(seen=1)).status_code == 403
    assert client.put(f"{path}/{shipment['shipping_id']}", json=_data()).status_code == 403
    assert _cancel(client, sale).status_code == 403


def test_switched_off_nothing_is_loaded(client, db, monkeypatch) -> None:
    sale = _guardar(client)
    shipment = _loaded(client, sale)
    monkeypatch.setattr(settings, "SALE_SHIPMENTS_ENABLED", False)
    seen = _view(client, sale)
    assert (seen["enabled"], seen["can_load"], len(seen["shipments"])) == (False, False, 1)
    r = _load(client, sale, seen=1)
    assert r.status_code == 409 and "todavía no está habilitado" in _mensaje(r)
    path = f"{URL}/{sale['id']}/envios/{shipment['shipping_id']}"
    assert client.put(path, json=_data(phone="1")).status_code == 409


def test_it_is_off_unless_somebody_turns_it_on() -> None:
    assert type(settings).model_fields["SALE_SHIPMENTS_ENABLED"].default is False


def test_a_carrier_out_of_use_is_not_chosen(client, db) -> None:
    old = Logistica(nombre="Logística Vieja", activa=False)
    db.add(old)
    db.flush()
    sale = _guardar(client)
    assert _load(client, sale, logistica_id=old.id).status_code == 422
    assert _load(client, sale, transporte_id=999).status_code == 422
    assert _load(client, sale, zip_code="  ").status_code == 422
    assert _view(client, sale)["shipments"] == []


# --- Correcting it -----------------------------------------------------------------------------------------------


def test_it_is_corrected_until_it_is_scanned(client, db, carrier) -> None:
    sale = _guardar(client)
    number = _loaded(client, sale)["shipping_id"]
    path = f"{URL}/{sale['id']}/envios/{number}"
    row = _row(db, number)
    row.latitud, row.longitud = -34.0, -58.0
    db.flush()

    r = client.put(path, json=_data(phone="1100000000", logistica_id=carrier.id))
    assert r.status_code == 200, r.text
    row = _row(db, number)
    assert (row.manual_phone, row.logistica_id, row.latitud) == ("1100000000", carrier.id, -34.0)
    line = db.scalars(select(DocumentMessage).order_by(DocumentMessage.id.desc())).first()
    assert line.body == f"Corrigió el envío {number}"
    assert line.changes == [
        {"label": "Teléfono", "before": None, "after": "1100000000"},
        {"label": "Logística", "before": None, "after": "Logística Demo"},
    ]
    assert db.info["located"] == [number]

    client.put(path, json=_data(street_number="900"))
    assert _row(db, number).latitud is None  # it is looked for again
    assert db.info["located"] == [number, number]

    lines = len(_history(db))
    assert client.put(path, json=_data(street_number="900")).status_code == 200
    assert len(_history(db)) == lines  # nothing changed

    _row(db, number).pistoleado_at = datetime.now(UTC)
    db.flush()
    r = client.put(path, json=_data())
    assert r.status_code == 409 and "Envíos" in _mensaje(r)
    assert _view(client, sale)["shipments"][0]["can_correct"] is False


def test_the_shipment_of_another_sale_is_not_corrected(client) -> None:
    one, other = _guardar(client), _guardar(client)
    number = _loaded(client, one)["shipping_id"]
    assert client.put(f"{URL}/{other['id']}/envios/{number}", json=_data()).status_code == 409


# --- Its cost ----------------------------------------------------------------------------------------------------


def _with_costs(db: Session, sale: dict, shipping_price: str | None = None) -> None:
    """The cables cost $ 80 each; the mouse has no cost, so it is out of the markup."""
    pedido = db.get(VentaPedido, sale["id"], populate_existing=True)
    for line in pedido.lineas:
        line.unit_cost = Decimal(80) if line.item_id == CABLE else None
    if shipping_price:
        pedido.lineas.append(
            VentaPedidoLinea(
                renglon=9,
                item_id=SHIPPING_ITEM,
                descripcion="Gastos de Envio",
                cantidad=1,
                precio_neto=Decimal(shipping_price),
                iva=21,
            )
        )
    db.flush()


def test_the_cost_is_only_for_who_sees_it(client, db, usuario, carrier) -> None:
    sale = _guardar(client)
    _with_costs(db, sale, "4000")
    shipment = _loaded(client, sale, logistica_id=carrier.id)
    assert (shipment["cost"], shipment["cost_source"]) == (None, None)
    usuario._permisos_cache = {PERMISO, COSTS}
    seen = _view(client, sale)
    assert (seen["shipments"][0]["cost"], seen["shipments"][0]["cost_source"]) == ("3500.00", "real_flex")
    assert seen["markup"] is None
    usuario._permisos_cache = {PERMISO, VER_MARKUP}
    seen = _view(client, sale)
    assert (seen["shipments"][0]["cost"], seen["markup"]) == (None, None)


def test_the_cost_always_counts_in_the_markup_and_once(client, db, usuario, carrier) -> None:
    """Charged: (3 x 100,50 + 4.000) / (3 x 80 + 3.500) - 1. When we pay it: 3 x 100,50 / (3 x 80 + 3.500) - 1."""
    usuario._permisos_cache = {PERMISO, LOAD, COSTS, VER_MARKUP}
    charged, free = _guardar(client), _guardar(client)
    _with_costs(db, charged, "4000")
    _with_costs(db, free)
    for sale in (charged, free):
        _loaded(client, sale, logistica_id=carrier.id)
    assert _view(client, charged)["markup"] == "15.01"
    assert _view(client, free)["markup"] == "-91.94"
    # A cost on the shipping line itself, or a second shipping line, does not count it again. What each charges, does.
    pedido = db.get(VentaPedido, charged["id"])
    pedido.lineas[-1].unit_cost = Decimal(3500)
    pedido.lineas.append(
        VentaPedidoLinea(
            renglon=10,
            item_id=SHIPPING_ITEM,
            descripcion="Gastos de Envio",
            cantidad=1,
            precio_neto=Decimal(1),
            unit_cost=Decimal(3500),
            iva=21,
        )
    )
    db.flush()
    assert _view(client, charged)["markup"] == "15.04"

    _loaded(client, charged, logistica_id=carrier.id, seen=1)
    assert _view(client, charged)["markup"] == "-40.57"  # both are paid


def test_a_sale_without_any_product_cost_has_no_markup(client, db, usuario, carrier) -> None:
    usuario._permisos_cache = {PERMISO, LOAD, COSTS, VER_MARKUP}
    sale = _guardar(client)
    for line in db.get(VentaPedido, sale["id"], populate_existing=True).lineas:
        line.unit_cost = None
    db.flush()
    _loaded(client, sale, logistica_id=carrier.id)
    assert _view(client, sale)["markup"] is None


def test_without_a_tariff_it_is_estimated_or_not_known(client, db, usuario, carrier) -> None:
    usuario._permisos_cache = {PERMISO, LOAD, COSTS, VER_MARKUP}
    sale = _guardar(client)
    _with_costs(db, sale, "4000")
    _loaded(client, sale)  # nobody chose who takes it
    seen = _view(client, sale)
    assert (seen["shipments"][0]["cost"], seen["shipments"][0]["cost_source"]) == (None, "desconocido")
    assert seen["markup"] is None
    for n in range(3):
        db.add(
            EtiquetaEnvio(
                shipping_id=f"MAN_antes_{n}",
                es_manual=True,
                fecha_envio=date(2026, 12, 29) - timedelta(days=n + 1),
                manual_zip_code="1000",
                logistica_id=carrier.id,
            )
        )
    db.flush()
    (shipment,) = _view(client, sale)["shipments"]
    assert (shipment["cost"], shipment["cost_source"]) == ("3500.00", "estimado_cp")


# --- Its label and the Envíos screen ------------------------------------------------------------------------------


def test_the_label_has_the_products_of_the_sale(client, db, usuario) -> None:
    sale = _guardar(client)
    _with_costs(db, sale, "4000")
    number = _loaded(client, sale)["shipping_id"]
    usuario._permisos_cache = {SEE}
    r = client.get(f"/api/etiquetas-envio/{number}/etiqueta-manual")
    assert r.status_code == 200, r.text
    assert f"Venta {sale['id']}" in r.text
    assert "C7001 - C7002" in r.text
    assert "Comercio Demo SA" in r.text and "Calle Inventada 742" in r.text


def test_envios_says_whether_the_sale_is_invoiced(client, db, usuario, venta, worker) -> None:
    usuario._permisos_cache |= {LOAD, SEE}
    number = _loaded(client, venta)["shipping_id"]

    def shown() -> tuple:
        r = client.get("/api/etiquetas-envio", params={"fecha_envio": "2026-12-29"})
        assert r.status_code == 200, r.text
        (row,) = [e for e in r.json() if e["shipping_id"] == number]
        return row["sale_order_id"], row["ssos_name"]

    assert shown() == (venta["id"], "Sin facturar")
    _credited_after(client, venta, worker, lambda: shown() == (venta["id"], "Facturado"))
    assert shown() == (venta["id"], "Sin facturar")
    # Credited in part, the invoice is still the sale's.
    note = db.scalars(select(VentaDocumento).where(VentaDocumento.clase == NOTA_CREDITO)).one()
    note.lineas[0].cantidad -= 1
    db.flush()
    assert shown() == (venta["id"], "Facturado")


def _credited_after(client, sale, worker, check) -> None:
    invoice = _emitida(client, sale, worker)
    assert check()
    path = f"{URL}/{sale['id']}/documentos/{invoice['id']}/acreditar"
    assert client.post(path, json={"motivo": "Otros datos"}).status_code == 202
    assert worker() == {"issued": 1}


def test_what_is_done_in_envios_is_in_the_history(client, db, usuario) -> None:
    sale = _guardar(client)
    number = _loaded(client, sale)["shipping_id"]
    usuario._permisos_cache = {PERMISO, LOAD, COSTS, "envios_flex.eliminar"}
    flag = {"flag_envio": "envio_cancelado", "motivo": "Dirección mal"}
    assert client.put(f"/api/etiquetas-envio/{number}/flag", json=flag).status_code == 200
    (shipment,) = _view(client, sale)["shipments"]
    assert (shipment["flag"], shipment["flag_reason"], shipment["can_correct"]) == (
        "envio_cancelado",
        "Dirección mal",
        False,
    )
    masivo = {"shipping_ids": [number], "flag_envio": None}
    assert client.put("/api/etiquetas-envio/flag-masivo", json=masivo).status_code == 200
    # Sent again, it changes nothing and says nothing.
    assert client.put("/api/etiquetas-envio/flag-masivo", json=masivo).status_code == 200
    r = client.request("DELETE", "/api/etiquetas-envio", json={"shipping_ids": [number]})
    assert r.status_code == 200, r.text
    assert _view(client, sale)["shipments"] == []
    assert db.scalars(select(EtiquetaEnvioAudit.sale_order_id)).all() == [sale["id"]]
    assert _history(db)[-3:] == [
        f"Marcó como cancelado el envío {number}. Dirección mal",
        f"Volvió a poner en circuito el envío {number}",
        f"Borró en Envíos el envío {number}",
    ]


# --- The sale moves ----------------------------------------------------------------------------------------------


def test_other_invoice_data_is_the_same_sale_and_the_same_shipment(
    client, db, usuario, odoo, venta, worker, monkeypatch
) -> None:
    monkeypatch.setitem(CATALOGO, ("res.partner", "pricing_cust_id", OTHER), 41)
    usuario._permisos_cache |= {LOAD}
    db.add(TBCustomer(comp_id=1, cust_id=OTHER, cust_name="Distribuidora Demo SRL", cust_taxnumber="30-00000002-3"))
    db.add(
        OdooCliente.desde_gbp(
            OTHER,
            nombre="Distribuidora Demo SRL",
            documento_tipo="CUIT",
            documento="30000000023",
            condicion_fiscal="Responsable Inscripto",
            origen="alta",
        )
    )
    db.flush()
    db.get(OdooCliente, OTHER).marcar_odoo_creado(41)
    db.flush()
    number = _loaded(client, venta)["shipping_id"]
    first = _credited(client, venta, worker)

    seen = _ver(client, venta)
    assert (seen["needs_decision"], seen["puede_facturar"], seen["can_cancel"]) == (True, False, True)
    assert _view(client, venta)["shipments"][0]["flag"] is None  # a credit note cancels nothing
    now = client.get(f"{URL}/{venta['id']}").json()
    r = _facturar(client, now)  # nothing else is issued until somebody decides
    worker()
    assert (r.json()["needs_decision"], odoo.emitidas) == (True, 2)

    draft = client.post(f"{URL}/{venta['id']}/abrir").json()
    assert (draft["estado"], draft["editable"]) == ("borrador", True)
    seen = _ver(client, draft)
    assert (seen["needs_decision"], seen["puede_facturar"]) == (False, True)
    lines = [
        _linea(cantidad=3, linea_id=draft["lineas"][0]["id"]),
        _linea("1000", item_id=draft["lineas"][1]["item_id"]),
    ]
    body = _con_total(client, _pedido(pricing_cust_id=OTHER, lineas=lines))
    r = client.put(f"{URL}/{venta['id']}", json=body | {"actualizado_el": draft["actualizado_el"]})
    assert r.status_code == 200, r.text
    corrected = r.json()

    (shipment,) = _view(client, venta)["shipments"]
    assert (shipment["shipping_id"], shipment["receiver_name"]) == (number, "Comercio Demo SA")
    assert shipment["previous_customer"] == "Comercio Demo SA"

    odoo.partner = dict.fromkeys(odoo.partner, False)  # the fake has one card: now it is the other customer's
    second = _emitida(client, corrected, worker)
    assert (second["id"] != first["id"], second["numero"], odoo.emitidas) == (True, "00001-00000003", 3)
    seen = _ver(client, venta)
    assert seen["receptor"]["documento"] == "30000000023"
    assert [d["puede_acreditar"] for d in seen["documentos"]] == [False, False, True]
    assert (seen["needs_decision"], seen["can_cancel"], seen["puede_facturar"]) == (False, False, False)
    assert _cancel(client, venta).status_code == 409
    assert client.post(f"{URL}/{venta['id']}/abrir").status_code == 409
    assert _row(db, number).flag_envio is None
    # Two clicks are one invoice also the second time.
    again = client.get(f"{URL}/{venta['id']}").json()
    assert len(_facturar(client, again).json()["documentos"]) == 3

    path = f"{URL}/{venta['id']}/envios/{number}"
    assert client.put(path, json=_data()).json()["shipments"][0]["previous_customer"] is None  # looked at


def test_a_credit_note_on_its_way_decides_nothing_yet(client, venta, worker) -> None:
    invoice = _emitida(client, venta, worker)
    path = f"{URL}/{venta['id']}/documentos/{invoice['id']}/acreditar"
    seen = client.post(path, json={"motivo": "Otros datos"}).json()
    assert (seen["needs_decision"], seen["can_cancel"]) == (False, False)
    assert client.post(f"{URL}/{venta['id']}/abrir").status_code == 409
    assert _cancel(client, venta).status_code == 409


def test_a_refused_second_invoice_is_sent_again(client, db, odoo, venta, worker) -> None:
    _credited(client, venta, worker)
    draft = client.post(f"{URL}/{venta['id']}/abrir").json()
    odoo.productos.pop(CABLE)
    assert _facturar(client, draft).status_code == 202
    worker()
    seen = _ver(client, venta)
    assert (seen["documentos"][-1]["estado"], seen["needs_decision"]) == ("rechazado", False)
    odoo.productos[CABLE] = 101
    now = client.get(f"{URL}/{venta['id']}").json()
    r = _facturar(client, now)
    assert r.status_code == 202, r.text
    assert len(r.json()["documentos"]) == 3  # the same one again


def test_without_a_sale_there_is_no_shipment(client, db, usuario) -> None:
    sale = _guardar(client)
    number = _loaded(client, sale)["shipping_id"]
    assert _cancel(client, sale, " ").status_code == 422
    r = _cancel(client, sale)
    assert r.status_code == 200, r.text
    assert (r.json()["estado"], r.json()["editable"]) == ("anulado", False)
    row = _row(db, number)
    assert (row.flag_envio, row.flag_envio_usuario_id) == ("envio_cancelado", usuario.id)
    assert row.flag_envio_motivo == f"Se anuló la venta N° {sale['id']}: El cliente se arrepintió"
    lines = _history(db)
    assert lines[-2:] == ["Anuló la venta: El cliente se arrepintió", f"Se canceló el envío {number}"]
    assert _cancel(client, sale).status_code == 200  # a second click
    assert _history(db) == lines
    assert _load(client, sale).status_code == 409
    seen = _view(client, sale)
    assert (seen["can_load"], seen["shipments"][0]["can_correct"]) == (False, False)
    documents = _ver(client, sale)
    assert (documents["sale_state"], documents["can_cancel"], documents["motivos"]) == ("anulado", False, [])
    r = client.put(f"{URL}/{sale['id']}", json=_con_total(client, _pedido()) | {"actualizado_el": sale["creado_el"]})
    assert r.status_code == 409


@pytest.mark.parametrize("left", ["scanned", "one_package", "shipped"])
def test_one_that_left_is_not_cancelled_by_itself(client, db, left) -> None:
    sale = _guardar(client)
    row = _row(db, _loaded(client, sale)["shipping_id"])
    if left == "scanned":
        row.pistoleado_at = datetime.now(UTC)
    elif left == "one_package":
        row.pistoleado_bultos = '[{"bulto": 1}]'
    else:
        row.manual_status = "shipped"
    db.flush()
    assert _cancel(client, sale).status_code == 200
    assert _view(client, sale)["shipments"][0]["flag"] is None


def test_an_invoiced_sale_is_annulled_after_its_credit_note(client, db, usuario, venta, worker) -> None:
    usuario._permisos_cache |= {LOAD}
    number = _loaded(client, venta)["shipping_id"]
    assert _facturar(client, venta).status_code == 202
    r = _cancel(client, venta)
    assert r.status_code == 409 and "nota de crédito" in _mensaje(r)  # it is being sent
    worker()
    assert _cancel(client, venta).status_code == 409
    assert db.get(VentaPedido, venta["id"]).estado == CONFIRMADO
    invoice = _ver(client, venta)["documentos"][0]
    path = f"{URL}/{venta['id']}/documentos/{invoice['id']}/acreditar"
    assert client.post(path, json={"motivo": "Devolución"}).status_code == 202
    worker()
    usuario._permisos_cache -= {FACTURAR}  # who loads sales may annul them
    assert _cancel(client, venta).status_code == 200
    assert _row(db, number).flag_envio == "envio_cancelado"


# --- An annulled sale in the depot -------------------------------------------------------------------------------

DAY = "2026-12-29"
SCAN = "envios_flex.pistoleado"


@pytest.fixture()
def depot(client, db, usuario, carrier) -> SimpleNamespace:
    """Two of a sale, one that Preparación cancelled by hand and one of ML, all of the same day and carrier."""
    usuario._permisos_cache = {PERMISO, LOAD, SEE, SCAN, "envios_flex.exportar"}
    operator = Operador(pin="9871", nombre="Operador Demo", activo=True)
    db.add(operator)
    db.flush()
    sale, other = _guardar(client), _guardar(client)
    number = _loaded(client, sale, logistica_id=carrier.id)["shipping_id"]
    kept = _loaded(client, other, logistica_id=carrier.id)["shipping_id"]
    common = {"fecha_envio": date.fromisoformat(DAY), "logistica_id": carrier.id}
    db.add_all(
        [
            EtiquetaEnvio(shipping_id="MAN_DEMO_1", es_manual=True, flag_envio="envio_cancelado", **common),
            EtiquetaEnvio(shipping_id="48000000001", **common),
        ]
    )
    db.flush()

    def scan(shipping_id: str, **more):
        return client.post(
            "/api/etiquetas-envio/pistolear",
            json={
                "shipping_id": shipping_id,
                "caja": "CAJA 1",
                "logistica_id": carrier.id,
                "operador_id": operator.id,
                **more,
            },
        )

    return SimpleNamespace(sale=sale, number=number, kept=kept, other=other, scan=scan)


def _seen_by_the_depot(client: TestClient) -> dict:
    """The numbers of every list, and every count, of that day."""

    def get(path: str, **params):
        r = client.get(f"/api/etiquetas-envio{path}", params=params)
        assert r.status_code == 200, r.text
        return r

    span = {"fecha_desde": DAY, "fecha_hasta": DAY}
    page = get("", fecha_envio=DAY, page=1).json()
    sheet = load_workbook(BytesIO(get("/export", columnas="shipping_id", **span).content)).active
    (day,) = get("/estadisticas-por-dia", **span).json()["dias"]
    return {
        "list": {e["shipping_id"] for e in get("", fecha_envio=DAY).json()},
        "page": {e["shipping_id"] for e in page["items"]},
        "export": {str(row[0]) for row in sheet.iter_rows(min_row=2, values_only=True)},
        "counts": [
            page["total"],
            get("/check-updates", fecha_envio=DAY).json()["count"],
            get("/estadisticas", fecha_envio=DAY).json()["total"],
            day["total"],
            get("/pistoleado/stats", fecha=DAY).json()["total_etiquetas"],
        ],
    }


def test_the_depot_does_not_see_the_shipment_of_an_annulled_sale(client, depot) -> None:
    rest = {depot.kept, "MAN_DEMO_1", "48000000001"}
    everything = rest | {depot.number}
    assert _seen_by_the_depot(client) == {
        "list": everything,
        "page": everything,
        "export": everything,
        "counts": [4] * 5,
    }
    assert _cancel(client, depot.sale).status_code == 200
    assert _seen_by_the_depot(client) == {"list": rest, "page": rest, "export": rest, "counts": [3] * 5}
    assert _view(client, depot.sale)["shipments"][0]["flag"] == "envio_cancelado"


@pytest.mark.parametrize("carrier_id", ["its", "none"])
def test_its_label_is_refused_and_nothing_is_stored(client, db, depot, carrier_id) -> None:
    if carrier_id == "none":
        _row(db, depot.number).logistica_id = None
    db.flush()
    assert _cancel(client, depot.sale).status_code == 200
    before = _row(db, depot.number).logistica_id
    for more in ({}, {"forzar_asignacion": True}, {"bulto": 1, "total_bultos": 2}):
        r = depot.scan(depot.number, **more)
        assert r.status_code == 410, r.text
        assert r.json()["error"]["code"] == "VENTA_ANULADA"
        assert (
            r.json()["error"]["message"]
            == f"Venta N° {depot.sale['id']} anulada: el paquete {depot.number} no se despacha. Separalo."
        )
    row = _row(db, depot.number)
    assert (row.pistoleado_at, row.pistoleado_bultos, row.total_bultos) == (None, None, None)
    assert row.logistica_id == before
    assert db.scalars(select(OperadorActividad)).all() == []


def test_the_others_are_scanned_as_before(client, db, depot) -> None:
    assert _cancel(client, depot.sale).status_code == 200
    # Also one that Preparación cancelled by hand, of a sale that goes on or of none.
    _row(db, depot.kept).flag_envio = "envio_cancelado"
    db.flush()
    for number in (depot.kept, "MAN_DEMO_1", "48000000001"):
        assert depot.scan(number).status_code == 200
        assert _row(db, number).pistoleado_at is not None
        again = depot.scan(number)
        assert (again.status_code, again.json()["error"]["code"]) == (409, "YA_PISTOLEADA")


@pytest.mark.parametrize("left", ["one_package", "shipped"])
def test_what_was_not_scanned_before_the_annulment_is_refused(client, db, depot, left) -> None:
    """It stays in the lists: somebody has to go and get what left. But there is nothing more of it to scan."""
    if left == "one_package":
        assert depot.scan(depot.number, bulto=1, total_bultos=2).status_code == 200
    else:
        _row(db, depot.number).manual_status = "shipped"
        db.flush()
    scanned = _row(db, depot.number).pistoleado_bultos
    assert _cancel(client, depot.sale).status_code == 200
    seen = _seen_by_the_depot(client)
    assert depot.number in seen["list"] & seen["page"] & seen["export"]
    assert seen["counts"] == [4, 4, 4, 4, 3]  # the last one, of what there is to scan
    for package in (1, 2):
        r = depot.scan(depot.number, bulto=package, total_bultos=2)
        assert (r.status_code, r.json()["error"]["code"]) == (410, "VENTA_ANULADA")
    row = _row(db, depot.number)
    assert (row.pistoleado_at, row.pistoleado_bultos) == (None, scanned)


def test_one_scanned_before_the_annulment_reads_as_before(client, depot) -> None:
    assert depot.scan(depot.number).status_code == 200
    assert _cancel(client, depot.sale).status_code == 200
    seen = _seen_by_the_depot(client)
    assert depot.number in seen["list"] & seen["page"] & seen["export"]
    assert seen["counts"] == [4] * 5
    assert depot.scan(depot.number).status_code == 409


def test_a_scan_that_waited_for_the_annulment_is_refused(engine, committed) -> None:
    """The scan had read the shipment before the sale was annulled."""
    with Session(engine) as s:
        user = SimpleNamespace(id=committed.user, sm_id=None)
        number = sale_shipments.load(s, user, committed.sale, NewShipmentIn(**_data())).shipping_id
        s.commit()
    with Session(engine) as scan, Session(engine) as annul, ThreadPoolExecutor(1) as pool:
        shipment = scan.scalars(select(EtiquetaEnvio).where(EtiquetaEnvio.shipping_id == number)).one()
        annul.get(VentaPedido, committed.sale).estado = ANULADO
        assert sale_shipments.cancel_for_sale(annul, committed.sale, "Se arrepintió", committed.user) == 1
        waiting = pool.submit(sale_shipments.take_for_scan, scan, shipment)
        with pytest.raises(TimeoutError):
            waiting.result(timeout=1)
        annul.commit()
        assert waiting.result(timeout=10) is False
        assert shipment.flag_envio == "envio_cancelado"
