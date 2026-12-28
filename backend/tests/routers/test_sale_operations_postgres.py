# ruff: noqa: F811 - the fixtures of the sales' tests are imported by name
"""The sales loaded in Pricing in Operaciones por Fuera (odoo-roadmap G): once each, never a test invoice, with what
their shipment cost counted once. On Postgres. Invented data."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text
from sqlalchemy.orm import Session

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.logistica_costo_cordon import LogisticaCostoCordon
from app.models.producto import ProductoERP
from app.models.tb_item import TBItem
from app.models.venta_fuera_envio import VentaFueraEnvio
from app.models.venta_fuera_pdf import (
    VentaFueraGbpRespaldo,
    VentaFueraLineaOverride,
    VentaFueraOperacion,
    VentaFueraOperacionLinea,
)
from app.models.venta_pedido import (
    ENVIANDO,
    EMITIDO,
    NOTA_CREDITO,
    NOTA_DEBITO,
    VentaDocumento,
    VentaDocumentoLinea,
    VentaPedido,
)
from app.services import sale_operations
from app.services import ventas_documentos_envio as envio
from app.services.ml_daily_metrics import board
from app.services.ventas_fuera_pdf import overrides
from app.services.ventas_fuera_pdf.envios import costear_envios
from app.services.ventas_fuera_pdf.ventas import VENTAS_FUERA_OFFSETS_SQL, VentasPdf
from app.workers.handlers.odoo_invoices import SYNC_EVERY, OdooInvoicesHandler
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_sales_list_postgres import _document, _sale
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401 - fixtures
    ANA,
    BETO,
    CABLE,
    CLIENTE,
    PERMISO,
    client,
    db,
    usuario,
)

pytestmark = pytest.mark.postgres

LIST = "/api/ventas-fuera-pdf/operaciones/listado"
SEE = {f"ventas_fuera.{p}" for p in ("ver_metricas_pdf", "ver_costo", "ver_ganancia", "ver_markup")}
EVERYBODY = "ventas_fuera.ver_todos_vendedores"
DAY = date(2026, 12, 28)
SHIPPING_ITEM = 460
TARIFF = Decimal("3500.00")


@pytest.fixture(autouse=True)
def _permissions(usuario) -> None:
    usuario._permisos_cache = SEE | {EVERYBODY, PERMISO}


@pytest.fixture()
def carrier(db: Session) -> Logistica:
    carrier = Logistica(nombre="Logística Demo", activa=True)
    db.add_all([carrier, CodigoPostalCordon(codigo_postal="1000", cordon="Cordón 1", localidad="Ciudad Demo")])
    db.flush()
    db.add(
        LogisticaCostoCordon(logistica_id=carrier.id, cordon="Cordon 1", costo=TARIFF, vigente_desde=date(2026, 1, 1))
    )
    db.flush()
    return carrier


def _issued(db: Session, sale: VentaPedido, number: int, charge: int | None = None, **changes) -> VentaDocumento:
    """An invoice of production of 2 cables at $ 50, and a shipping charge."""
    currency = {name: changes.pop(name) for name in ("moneda", "cotizacion") if name in changes}
    document = _document(db, sale, EMITIDO, number, **{"ambiente": "production"} | changes)
    for name, value in currency.items():
        setattr(document, name, value)
    db.flush()
    if charge is not None:
        document.lineas.append(
            VentaDocumentoLinea(
                renglon=2, item_id=SHIPPING_ITEM, descripcion="Gastos de Envio", cantidad=1, precio_neto=charge, iva=21
            )
        )
        db.flush()
    return document


def _credit(db: Session, invoice: VentaDocumento, number: int, charge: int | None = None, **changes) -> VentaDocumento:
    sale = db.get(VentaPedido, invoice.pedido_id)
    return _issued(db, sale, number, charge, clase=NOTA_CREDITO, origen_id=invoice.id, **changes)


def _shipment(db: Session, sale: VentaPedido, carrier: Logistica | None, **changes) -> EtiquetaEnvio:
    label = EtiquetaEnvio(
        **{
            "shipping_id": f"MAN_DEMO_{db.query(EtiquetaEnvio).count() + 1}",
            "fecha_envio": date(2026, 12, 29),
            "es_manual": True,
            "manual_zip_code": "1000",
            "logistica_id": carrier and carrier.id,
            "sale_order_id": sale.id,
        }
        | changes
    )
    db.add(label)
    db.flush()
    return label


def _elsewhere(db: Session, number: int, origen: str = "gbp", tipo: str = "Fc", **changes) -> VentaFueraOperacion:
    """A document loaded from GBP or a PDF: 2 cables, $ 121 with VAT."""
    sign = -1 if tipo == "Nc" else 1
    operation = VentaFueraOperacion(
        **{
            "origen": origen,
            "ct_transaction": number if origen == "gbp" else None,
            "empresa": "GRUPO GAUSS SRL",
            "vendedor": "Ana Demo",
            "sm_id": ANA,
            "cliente": "Comercio Demo SA",
            "cliente_codigo": str(CLIENTE),
            "tipo": tipo,
            "letra": "A",
            "punto_venta": 1,
            "numero": number,
            "fecha": DAY,
            "importe": sign * 121,
            "saldo": 0,
            "total_lineas": sign * 100,
            "recargo_financiero": 0,
        }
        | changes
    )
    operation.lineas = [
        VentaFueraOperacionLinea(
            renglon=1,
            item_id=CABLE,
            articulo="Cable demo",
            cantidad=sign * 2,
            moneda="ARS",
            precio=sign * 100,
            precio_costo=sign * 60,
            precio_costo_pp=0,
        )
    ]
    db.add(operation)
    db.flush()
    return operation


def _marker(db: Session) -> None:
    """Sales come from GBP since October."""
    since = date(2026, 10, 1)
    db.add(VentaFueraGbpRespaldo(desde=since, hasta=DAY, datos={}, aplicado_at=datetime.now(UTC)))
    db.flush()


def _sync(db: Session, today: date = DAY) -> dict:
    done = sale_operations.sync(db, today)
    db.expire_all()
    return done


def _charge_line(db: Session) -> VentaFueraOperacionLinea:
    return db.scalars(select(VentaFueraOperacionLinea).where(VentaFueraOperacionLinea.item_id == SHIPPING_ITEM)).one()


@pytest.fixture(autouse=True)
def shipping_product(db: Session) -> None:
    """As in production: the products of the shipping are only in GBP's mirror, never in `productos_erp`."""
    db.add_all(
        [
            TBItem(comp_id=1, item_id=SHIPPING_ITEM, item_code="3549", item_desc="Gastos de Envio"),
            TBItem(comp_id=1, item_id=2953, item_code="3550", item_desc="Envio tienda nube"),
        ]
    )
    db.flush()


def _list(client: TestClient, **params) -> dict:
    r = client.get(LIST, params={"desde": "2026-10-01", "hasta": "2027-01-31", "costo": "costo"} | params)
    assert r.status_code == 200, r.text
    return r.json()


def _shipping(db: Session) -> dict[int, list[tuple]]:
    """By document number: price and cost of its shipping lines."""
    rows = db.execute(
        select(VentaFueraOperacion.numero, VentaFueraOperacionLinea.precio, VentaFueraOperacionLinea.precio_costo)
        .join(VentaFueraOperacionLinea, VentaFueraOperacionLinea.operacion_id == VentaFueraOperacion.id)
        .where(VentaFueraOperacionLinea.item_id == SHIPPING_ITEM)
        .order_by(VentaFueraOperacion.numero, VentaFueraOperacionLinea.renglon)
    ).all()
    found: dict[int, list[tuple]] = {}
    for number, price, cost in rows:
        found.setdefault(number, []).append((int(price), int(cost)))
    return found


# --- Which ones enter --------------------------------------------------------------------------------------------


def test_an_issued_invoice_enters_once(client, db) -> None:
    sale = _sale(db)
    _issued(db, sale, 1)
    assert _sync(db) == {"operations": 1}
    assert _sync(db) == {}
    page = _list(client)
    (operation,) = page["operaciones"]
    assert (operation["tipo"], operation["letra"], operation["punto_venta"], operation["numero"]) == ("Fc", "A", 1, 1)
    assert (operation["fecha"], operation["cliente"], operation["vendedor"]) == (
        "2026-12-28",
        "Comercio Demo SA",
        "Ana Demo",
    )
    assert (operation["importe"], operation["venta"], operation["sale_id"]) == (121.0, 100.0, sale.id)
    (line,) = operation["lineas"]
    assert (line["codigo"], line["item_id"], line["cantidad"], line["precio"]) == (f"C{CABLE}", CABLE, 2.0, 100.0)
    assert (line["costo"], page["totales"]["documentos"]) == (2000.0, 1)  # the product's cost of that day, by 2


def test_what_is_not_a_sale_never_enters(db) -> None:
    _document(db, _sale(db), EMITIDO, 1)  # homologation: a test
    _document(db, _sale(db), ENVIANDO, proximo_intento_el=datetime.now(UTC))
    _issued(db, _sale(db, canal="tn", canal_pedido="900"), 2)  # Tienda Nube's metrics count it
    _issued(db, _sale(db), 3, numero="sin-numero")
    assert _sync(db) == {}
    assert db.query(VentaFueraOperacion).count() == 0


def test_a_sale_in_dollars_is_in_pesos(client, db) -> None:
    _issued(db, _sale(db, moneda="USD"), 1, moneda="USD", cotizacion=1000)
    _sync(db)
    (operation,) = _list(client)["operaciones"]
    assert (operation["importe"], operation["venta"], operation["lineas"][0]["moneda"]) == (121000.0, 100000.0, "ARS")


def test_an_invoice_its_credit_note_and_the_next_add_up_to_the_next(client, db) -> None:
    sale = _sale(db)
    first = _issued(db, sale, 1)
    _credit(db, first, 2, fecha=date(2026, 12, 29))
    _issued(db, sale, 3, fecha=date(2027, 1, 4))
    assert _sync(db) == {"operations": 3}
    page = _list(client, sort="fecha_asc")
    assert [(o["tipo"], o["fecha"], o["venta"]) for o in page["operaciones"]] == [
        ("Fc", "2026-12-28", 100.0),
        ("Nc", "2026-12-29", -100.0),
        ("Fc", "2027-01-04", 100.0),
    ]
    assert {o["sale_id"] for o in page["operaciones"]} == {sale.id}
    totals = page["totales"]
    assert (totals["venta"], totals["unidades"], totals["costo"]) == (100.0, 2.0, 2000.0)


# --- Never twice -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("switched", [True, False])
@pytest.mark.parametrize("origen", ["gbp", "pdf"])
def test_the_same_document_from_elsewhere_counts_once_and_it_is_ours(client, db, origen, switched) -> None:
    if switched:
        _marker(db)
    sale = _sale(db)
    _issued(db, sale, 1)
    _elsewhere(db, 1, origen)
    _elsewhere(db, 2)  # another one of GBP counts as always
    _sync(db)
    page = _list(client)
    assert {(o["numero"], o["sale_id"]) for o in page["operaciones"]} == {(1, sale.id), (2, None)}
    # The engines of offsets, sell in and sell out read the same.
    assert db.scalar(select(text("count(*)")).select_from(select(VentasPdf.it_transaction).subquery())) == 2
    assert db.scalar(text(f"SELECT count(*) FROM {VENTAS_FUERA_OFFSETS_SQL} v")) == 2


def test_without_sales_of_pricing_the_marker_decides_as_before(client, db) -> None:
    _marker(db)
    _elsewhere(db, 1)
    _elsewhere(db, 1, "pdf")
    _elsewhere(db, 2, "pdf")
    assert [o["numero"] for o in _list(client)["operaciones"]] == [1]


def test_the_same_sale_loaded_in_gbp_by_hand_is_told_and_nothing_is_removed(client, db, usuario) -> None:
    _marker(db)
    _issued(db, _sale(db), 1)
    _elsewhere(db, 50, importe=Decimal("121.40"))
    _elsewhere(db, 51, importe=130)
    _elsewhere(db, 52, fecha=date(2026, 12, 27))
    _elsewhere(db, 53, cliente_codigo="99")
    _sync(db)

    def told() -> dict:
        return {o["numero"]: o["possible_double"] for o in _list(client)["operaciones"] if o["possible_double"]}

    assert told() == {1: "Fc A 00001-00000050", 50: "Fc A 00001-00000001"}
    assert _list(client)["total"] == 5
    # Somebody credits it in GBP: solved.
    _elsewhere(db, 54, tipo="Nc", importe=Decimal("-121.40"), fecha=date(2026, 12, 30))
    assert told() == {}


def test_the_double_of_an_invoice_made_again_the_same_day_is_told(client, db) -> None:
    sale = _sale(db)
    first = _issued(db, sale, 1)
    _credit(db, first, 2)
    _issued(db, sale, 3)
    _elsewhere(db, 50)
    _sync(db)
    told = {o["numero"]: o["possible_double"] for o in _list(client)["operaciones"]}
    assert told == {1: None, 2: None, 3: "Fc A 00001-00000050", 50: "Fc A 00001-00000003"}


def test_the_double_of_another_seller_is_not_told(client, db, usuario) -> None:
    _issued(db, _sale(db), 1)
    _elsewhere(db, 50, vendedor="Beto Demo", sm_id=BETO)
    _sync(db)
    usuario.sm_id, usuario._permisos_cache = ANA, SEE | {PERMISO}
    assert [(o["numero"], o["possible_double"]) for o in _list(client)["operaciones"]] == [(1, None)]


def test_the_way_back_is_for_who_may_open_the_sale(client, db, usuario) -> None:
    sale = _sale(db)
    _issued(db, sale, 1)
    _sync(db)
    usuario._permisos_cache = SEE | {EVERYBODY}
    assert _list(client)["operaciones"][0]["sale_id"] is None
    usuario.sm_id, usuario._permisos_cache = BETO, SEE | {EVERYBODY, PERMISO}
    assert _list(client)["operaciones"][0]["sale_id"] is None  # the sale is Ana's
    usuario.sm_id = ANA
    assert _list(client)["operaciones"][0]["sale_id"] == sale.id


# --- What it cost to ship it -------------------------------------------------------------------------------------


def test_a_shipping_that_nothing_charges_is_a_row_of_its_own(client, db, carrier) -> None:
    sale = _sale(db)
    _issued(db, sale, 1)
    _shipment(db, sale, carrier)
    assert _sync(db) == {"operations": 1, "shipping": 1}
    assert _sync(db) == {}
    (operation,) = _list(client)["operaciones"]
    product, shipping = operation["lineas"]
    assert (shipping["articulo"], shipping["precio"], shipping["cantidad"], shipping["costo"]) == (
        "Gastos de envío",
        0.0,
        0.0,
        3500.0,
    )
    assert shipping["envio_vinculado"] == {"shipping_id": "MAN_DEMO_1", "fecha_envio": "2026-12-29", "via": "venta"}
    assert shipping["fuente_costo_envio"] == "real_manual"
    assert (operation["costo"], operation["total_gauss"]) == (5500.0, -5400.0)
    # As it is: no Costo D on the carrier's charge.
    (operation,) = _list(client, costo="costo_d")["operaciones"]
    assert operation["lineas"][1]["costo"] == 3500.0


@pytest.mark.parametrize(
    ("charge", "bought"), [(None, ["Cable demo"]), (1000, ["Cable demo", "Gastos de Envio"])], ids=["ours", "charged"]
)
def test_what_we_paid_is_no_purchase_of_the_customer(db, carrier, charge, bought) -> None:
    sale = _sale(db)
    _issued(db, sale, 1, charge)
    _shipment(db, sale, carrier)
    _sync(db)
    month = board.BoardFilter(date_from=date(2026, 12, 1), date_to=date(2026, 12, 31), canal="fuera", costo="costo")
    with board.Board(db, month, scope_pairs=None) as metrics:
        ((customer,), _, _) = metrics.fuera_por_cliente()
        (purchase,) = metrics.fuera_compras_cliente(customer.cliente)
    # Its cost counts all the same.
    assert customer.total_gauss == Decimal(100 + (charge or 0) - 2000) - TARIFF
    assert [line.articulo for line in purchase.lineas] == bought


def test_the_line_that_charges_it_has_its_cost(client, db, carrier) -> None:
    sale = _sale(db)
    _issued(db, sale, 1, charge=4000)
    _shipment(db, sale, carrier)
    _shipment(db, sale, carrier)
    _sync(db)
    assert _shipping(db) == {1: [(4000, 7000)]}
    (operation,) = _list(client)["operaciones"]
    assert (operation["venta"], operation["costo"]) == (4100.0, 9000.0)


def test_only_what_we_really_paid_counts(db, carrier) -> None:
    sale = _sale(db)
    _issued(db, sale, 1)
    label = _shipment(db, sale, None)  # nobody chose who takes it
    for n in range(3):  # there would be an estimate
        _shipment(db, sale, carrier, sale_order_id=None, fecha_envio=date(2026, 12, 20 + n))
    _sync(db)
    assert _shipping(db) == {}
    label.logistica_id = carrier.id
    db.flush()
    assert _sync(db) == {"shipping": 1}
    assert _shipping(db) == {1: [(0, 3500)]}
    label = db.get(EtiquetaEnvio, label.id)
    label.costo_override = Decimal(3000)
    db.flush()
    _sync(db)
    assert _shipping(db) == {1: [(0, 3000)]}
    label = db.get(EtiquetaEnvio, label.id)
    label.flag_envio = "envio_cancelado"
    db.flush()
    _sync(db)
    assert _shipping(db) == {}


def test_its_cost_goes_when_the_shipment_is_deleted(db, carrier) -> None:
    sale = _sale(db)
    _issued(db, sale, 1)
    label = _shipment(db, sale, carrier)
    _sync(db)
    db.delete(db.get(EtiquetaEnvio, label.id))
    db.flush()
    assert _sync(db) == {"shipping": 1}
    assert _shipping(db) == {}


def test_the_shipment_moves_to_the_invoice_that_stands(client, db, carrier) -> None:
    sale = _sale(db)
    first = _issued(db, sale, 1)
    _shipment(db, sale, carrier)
    _sync(db)
    _credit(db, first, 2)
    _sync(db)
    assert _shipping(db) == {1: [(0, 3500)]}  # it was paid all the same
    _issued(db, sale, 3)
    _sync(db)
    assert _shipping(db) == {3: [(0, 3500)]}
    totals = _list(client)["totales"]
    assert (totals["venta"], totals["costo"]) == (100.0, 5500.0)
    # One more invoice of the sale, which also stands, does not take it.
    _issued(db, sale, 4)
    _sync(db)
    assert _shipping(db) == {3: [(0, 3500)]}


def test_a_charge_that_was_given_back_leaves_only_what_we_paid(client, db, carrier) -> None:
    sale = _sale(db)
    invoice = _issued(db, sale, 1, charge=4000)
    _shipment(db, sale, carrier)
    _sync(db)
    _credit(db, invoice, 2, charge=4000)
    _sync(db)
    assert _shipping(db) == {1: [(4000, 0), (0, 3500)], 2: [(-4000, 0)]}
    totals = _list(client)["totales"]
    assert (totals["venta"], totals["costo"], totals["total_gauss"]) == (0.0, 3500.0, -3500.0)
    _issued(db, sale, 3, charge=4000)
    _sync(db)
    assert _shipping(db) == {1: [(4000, 0)], 2: [(-4000, 0)], 3: [(4000, 3500)]}


def test_a_shipment_that_counts_in_an_invoice_of_gbp_does_not_count_here(db, carrier) -> None:
    _marker(db)
    sale = _sale(db)
    _issued(db, sale, 1)
    label = _shipment(db, sale, carrier)
    _elsewhere(db, 50)
    db.add(VentaFueraEnvio(ct_transaction=50, etiqueta_id=label.id, estado="seguro", costo=TARIFF))
    db.flush()
    _sync(db)
    assert _shipping(db) == {}


def test_the_same_document_in_gbp_does_not_take_the_shipment(db, carrier) -> None:
    _marker(db)
    sale = _sale(db)
    _issued(db, sale, 1)
    label = _shipment(db, sale, carrier)
    _elsewhere(db, 1)
    db.add(VentaFueraEnvio(ct_transaction=1, etiqueta_id=label.id, estado="seguro", costo=TARIFF))
    db.flush()
    _sync(db)
    assert _shipping(db) == {1: [(0, 3500)]}


def test_a_cost_typed_by_hand_stays_and_is_the_only_one(db, carrier, usuario) -> None:
    sale = _sale(db)
    _issued(db, sale, 1, charge=4000)
    _shipment(db, sale, carrier)
    _sync(db)
    overrides.guardar(db, _charge_line(db).id, {"costo_unitario": 2800}, False, usuario.id)
    assert _sync(db) == {}
    assert _shipping(db) == {1: [(4000, 2800)]}


def test_a_cost_typed_by_hand_is_not_repeated_on_the_next_invoice(db, carrier, usuario) -> None:
    sale = _sale(db)
    invoice = _issued(db, sale, 1, charge=4000)
    _shipment(db, sale, carrier)
    _sync(db)
    overrides.guardar(db, _charge_line(db).id, {"costo_unitario": 2800}, False, usuario.id)
    _credit(db, invoice, 2, charge=4000)
    _issued(db, sale, 3, charge=4000)
    _sync(db)
    assert _shipping(db) == {1: [(4000, 2800)], 2: [(-4000, 0)], 3: [(4000, 0)]}


@pytest.mark.parametrize("cost", [0.5, 1])
def test_a_symbolic_cost_typed_by_hand_never_beats_the_real_one(client, db, carrier, usuario, cost) -> None:
    """As in GBP's sales (`envios_vinculados.COSTO_SIMBOLICO`), at once and for good."""
    sale = _sale(db)
    _issued(db, sale, 1, charge=4000)
    label = _shipment(db, sale, carrier)
    _sync(db)
    overrides.guardar(db, _charge_line(db).id, {"costo_unitario": cost}, False, usuario.id)
    assert _shipping(db) == {1: [(4000, 3500)]}
    assert _sync(db) == {}
    (operation,) = _list(client)["operaciones"]
    line = operation["lineas"][1]
    # What the person typed is still there, and the line says where its cost comes from.
    assert (line["costo"], line["override"]["costo_unitario"]) == (3500.0, cost)
    assert line["envios_reales"] == [{"shipping_id": "MAN_DEMO_1", "fecha_envio": "2026-12-29", "via": "venta"}]
    # It is a real cost like any other: it follows the shipments.
    _shipment(db, sale, carrier)
    _sync(db)
    assert _shipping(db) == {1: [(4000, 7000)]}
    db.query(EtiquetaEnvio).update({"flag_envio": "cancelado"})
    _sync(db)
    db.expire_all()
    assert _charge_line(db).precio_costo == Decimal(str(cost))
    assert label.flag_envio == "cancelado"


def test_a_symbolic_cost_does_not_stay_beside_the_real_one(db, carrier, usuario) -> None:
    sale = _sale(db)
    invoice = _issued(db, sale, 1, charge=4000)
    _sync(db)
    overrides.guardar(db, _charge_line(db).id, {"costo_unitario": 1}, False, usuario.id)
    assert _shipping(db) == {1: [(4000, 1)]}
    _shipment(db, sale, carrier)
    _credit(db, invoice, 2, charge=4000)
    _issued(db, sale, 3, charge=4000)
    _sync(db)
    assert _shipping(db) == {1: [(4000, 0)], 2: [(-4000, 0)], 3: [(4000, 3500)]}


def test_just_over_the_symbolic_cost_is_a_real_one(db, carrier, usuario) -> None:
    sale = _sale(db)
    _issued(db, sale, 1, charge=4000)
    _shipment(db, sale, carrier)
    _sync(db)
    overrides.guardar(db, _charge_line(db).id, {"costo_unitario": 1.01}, False, usuario.id)
    _sync(db)
    assert _charge_line(db).precio_costo == Decimal("1.01")


def test_an_old_invoice_with_a_shipment_of_today_has_its_cost(db, carrier) -> None:
    sale = _sale(db)
    _issued(db, sale, 1)
    later = DAY + sale_operations.SHIPPING_WINDOW + timedelta(days=2)
    _shipment(db, sale, carrier, fecha_envio=later)
    assert _sync(db, later) == {"operations": 1, "shipping": 1}
    assert _shipping(db) == {1: [(0, 3500)]}


def test_an_old_sale_is_not_looked_at_every_time(db, carrier) -> None:
    sale = _sale(db)
    _issued(db, sale, 1)
    label = _shipment(db, sale, carrier)
    _sync(db)
    label = db.get(EtiquetaEnvio, label.id)
    label.costo_override = Decimal(3000)
    db.flush()
    later = DAY + sale_operations.SHIPPING_WINDOW + timedelta(days=2)
    assert _sync(db, later) == {}
    # Invoiced again, it is of today, with its old invoice and shipment.
    _issued(db, sale, 2, fecha=later)
    assert _sync(db, later) == {"operations": 1, "shipping": 1}
    assert _shipping(db) == {1: [(0, 3000)]}


@pytest.mark.parametrize("charge", [None, 4000], ids=["ours", "charged"])
def test_recosting_the_shipping_lines_of_tienda_nube_leaves_it(db, carrier, charge) -> None:
    sale = _sale(db)
    _issued(db, sale, 1, charge)
    _shipment(db, sale, carrier)
    _sync(db)
    assert costear_envios(db, aplicar=True, commit=False) == []
    assert _shipping(db) == {1: [(charge or 0, 3500)]}


def test_the_limit_is_on_what_the_whole_line_costs(client, db, carrier, usuario) -> None:
    sale = _sale(db)
    _issued(db, sale, 1, charge=4000).lineas[1].cantidad = 2
    _shipment(db, sale, carrier)
    _sync(db)
    overrides.guardar(db, _charge_line(db).id, {"costo_unitario": 0.6}, False, usuario.id)
    line = _list(client)["operaciones"][0]["lineas"][1]
    assert (line["costo"], line["envios_reales"]) == (1.2, [])


def test_a_fix_on_the_row_of_its_own_does_not_take_the_shipping_away(client, db, carrier, usuario) -> None:
    """It has no units, so no cost can be typed on it (the screen offers no fix there): the real one stays, once."""
    sale = _sale(db)
    _issued(db, sale, 1)
    _shipment(db, sale, carrier)
    _sync(db)
    overrides.guardar(db, _charge_line(db).id, {"costo_unitario": 2800}, False, usuario.id)
    _sync(db)
    assert _list(client)["operaciones"][0]["costo"] == 5500.0


def test_recosting_leaves_the_real_cost_beside_a_symbolic_one(db, carrier, usuario) -> None:
    sale = _sale(db)
    invoice = _issued(db, sale, 1, charge=4000)
    invoice.lineas.append(
        VentaDocumentoLinea(
            renglon=3, item_id=SHIPPING_ITEM, descripcion="Gastos de Envio", cantidad=1, precio_neto=500, iva=21
        )
    )
    _shipment(db, sale, carrier)
    _sync(db)
    assert _shipping(db) == {1: [(4000, 3500), (500, 0)]}
    second = db.scalars(select(VentaFueraOperacionLinea).where(VentaFueraOperacionLinea.precio == 500)).one()
    overrides.guardar(db, second.id, {"costo_unitario": 1}, False, usuario.id)
    assert costear_envios(db, aplicar=True, commit=False) == []
    assert _shipping(db) == {1: [(4000, 3500), (500, 0)]}


def test_taking_a_typed_cost_away_brings_the_real_one_back(db, carrier, usuario) -> None:
    """At once: nothing looks at an old sale again."""
    sale = _sale(db)
    _issued(db, sale, 1, charge=4000)
    _shipment(db, sale, carrier)
    _sync(db)
    line_id = _charge_line(db).id
    overrides.guardar(db, line_id, {"costo_unitario": 2800}, False, usuario.id)
    assert _shipping(db) == {1: [(4000, 2800)]}
    overrides.quitar(db, line_id, usuario.id)
    db.expire_all()
    assert _shipping(db) == {1: [(4000, 3500)]}


@pytest.mark.parametrize(("typed", "counts"), [(1, 3500), (2800, 2800)])
def test_a_line_keeps_the_product_of_its_document_whatever_is_typed(
    client, db, carrier, usuario, typed, counts
) -> None:
    """The shipment counts once: typed, looked at again, taken away, and looked at again."""
    sale = _sale(db)
    _issued(db, sale, 1, charge=4000)
    _shipment(db, sale, carrier)
    _sync(db)
    line_id = _charge_line(db).id
    overrides.guardar(db, line_id, {"costo_unitario": typed}, False, usuario.id)
    for _ in range(2):
        db.expire_all()
        assert _shipping(db) == {1: [(4000, counts)]}
        assert _list(client)["totales"]["costo"] == 2000 + counts
        _sync(db)
    overrides.quitar(db, line_id, usuario.id)
    for _ in range(2):
        db.expire_all()
        assert _shipping(db) == {1: [(4000, 3500)]}
        _sync(db)


@pytest.mark.parametrize("charge", [None, 4000], ids=["ours", "charged"])
def test_another_product_on_the_shipping_line_does_not_lose_the_shipping(db, carrier, usuario, charge) -> None:
    """At once: nothing looks at an old sale again. And the line gets its own product back."""
    sale = _sale(db)
    _issued(db, sale, 1, charge)
    _shipment(db, sale, carrier)
    _sync(db)
    line_id = _charge_line(db).id
    overrides.guardar(db, line_id, {"item_id": CABLE}, False, usuario.id)
    db.expire_all()
    assert _shipping(db) == {1: [(0, 3500)]}
    overrides.quitar(db, line_id, usuario.id)
    db.expire_all()
    assert _shipping(db) == {1: [(charge or 0, 3500)]}


def test_a_product_whose_code_is_repeated_keeps_its_line(db, usuario) -> None:
    _issued(db, _sale(db), 1)
    _sync(db)
    db.add(ProductoERP(item_id=7099, codigo=f"C{CABLE}", descripcion="Otro cable", costo=0, activo=True))
    db.flush()
    line = db.scalars(select(VentaFueraOperacionLinea)).one()
    overrides.guardar(db, line.id, {"costo_unitario": 30}, False, usuario.id)
    assert (line.item_id, line.precio_costo) == (CABLE, 60)


def test_a_real_typed_cost_beside_a_symbolic_one_is_the_only_one(db, carrier, usuario) -> None:
    sale = _sale(db)
    invoice = _issued(db, sale, 1, charge=4000)
    invoice.lineas.append(
        VentaDocumentoLinea(
            renglon=3, item_id=SHIPPING_ITEM, descripcion="Gastos de Envio", cantidad=1, precio_neto=500, iva=21
        )
    )
    _shipment(db, sale, carrier)
    _sync(db)
    by_price = {
        int(line.precio): line.id
        for line in db.scalars(select(VentaFueraOperacionLinea).where(VentaFueraOperacionLinea.item_id == 460))
    }
    overrides.guardar(db, by_price[4000], {"costo_unitario": 1}, False, usuario.id)
    overrides.guardar(db, by_price[500], {"costo_unitario": 2800}, False, usuario.id)
    db.expire_all()
    assert _shipping(db) == {1: [(4000, 0), (500, 2800)]}


# --- Who writes them ---------------------------------------------------------------------------------------------


def test_what_fails_does_not_stop_the_rest(db, carrier, monkeypatch) -> None:
    broken, sale = _sale(db), _sale(db)
    _issued(db, broken, 1)
    _issued(db, sale, 2)
    _shipment(db, sale, carrier)

    def fails(*_):
        raise RuntimeError("demo")

    with monkeypatch.context() as m:
        m.setattr(sale_operations, "_update_shipping", fails)
        original = sale_operations._operation

        def operation(document, *args):
            if document.pedido_id == broken.id:
                raise RuntimeError("demo")
            return original(document, *args)

        m.setattr(sale_operations, "_operation", operation)
        assert _sync(db) == {"operations": 1}
    assert [o.numero for o in db.query(VentaFueraOperacion)] == [2]
    assert _sync(db) == {"operations": 1, "shipping": 1}


def test_a_shipping_that_fails_does_not_stop_the_others(db, carrier, monkeypatch) -> None:
    for number in (1, 2, 3):
        sale = _sale(db)
        _issued(db, sale, number)
        _shipment(db, sale, carrier)
    original = sale_operations._put_shipping

    def put(operation, *args):
        changed = original(operation, *args)
        if operation.numero == 2:
            raise RuntimeError("demo")
        return changed

    with monkeypatch.context() as m:
        m.setattr(sale_operations, "_put_shipping", put)
        assert _sync(db) == {"operations": 3, "shipping": 2}
    assert _shipping(db) == {1: [(0, 3500)], 3: [(0, 3500)]}
    assert _sync(db) == {"shipping": 1}


def test_a_cost_typed_while_it_runs_is_not_overwritten(db, carrier, monkeypatch) -> None:
    sale = _sale(db)
    _issued(db, sale, 1, charge=4000)
    _shipment(db, sale, carrier)
    _sync(db)
    _shipment(db, sale, carrier)
    original = sale_operations._shipments

    def shipments(*args):
        # Somebody saves it once the invoices were read: the session does not know.
        db.execute(
            text(
                "UPDATE ventas_fuera_operacion_lineas SET precio_costo = 2800, override_estado = 'aplicado' "
                "WHERE item_id = :item"
            ),
            {"item": SHIPPING_ITEM},
        )
        db.execute(
            insert(VentaFueraLineaOverride).values(
                origen="pricing",
                empresa="GRUPO GAUSS SRL",
                tipo="Fc",
                letra="A",
                punto_venta=1,
                numero=1,
                renglon=2,
                costo_unitario=2800,
                articulo="Gastos de Envio",
                cantidad=1,
                precio=4000,
                estado="aplicado",
            )
        )
        return original(*args)

    monkeypatch.setattr(sale_operations, "_shipments", shipments)
    assert _sync(db) == {}
    assert _shipping(db) == {1: [(4000, 2800)]}


def test_a_debit_note_adds_up_and_bears_no_shipping(client, db, carrier) -> None:
    sale = _sale(db)
    invoice = _issued(db, sale, 1)
    _issued(db, sale, 2, clase=NOTA_DEBITO, origen_id=invoice.id)
    _shipment(db, sale, carrier)
    _sync(db)
    assert sorted((o["tipo"], o["importe"]) for o in _list(client)["operaciones"]) == [("Fc", 121.0), ("Nd", 121.0)]
    assert _shipping(db) == {1: [(0, 3500)]}


def _worker(db: Session) -> OdooInvoicesHandler:
    @contextmanager
    def session():
        yield db

    return OdooInvoicesHandler(sesion=session)


def _run(worker: OdooInvoicesHandler):
    return worker.run(SimpleNamespace(stop_requested=lambda: False, deadline=datetime.now(UTC) + timedelta(minutes=4)))


def test_the_worker_writes_it_when_it_is_issued_and_looks_again_later(db, monkeypatch) -> None:
    sent: dict[str, int] = {}
    monkeypatch.setattr(envio, "enviar_pendientes", lambda *_: dict(sent))
    worker = _worker(db)
    assert _run(worker).success  # the first run after a restart looks
    _issued(db, _sale(db), 1)
    _run(worker)
    assert db.query(VentaFueraOperacion).count() == 0  # not every 5 seconds
    sent["issued"] = 1
    _run(worker)
    assert db.query(VentaFueraOperacion).count() == 1
    sent.clear()
    _issued(db, _sale(db), 2)  # a person entered it by hand
    worker._sync_due -= SYNC_EVERY
    _run(worker)
    assert db.query(VentaFueraOperacion).count() == 2


def test_a_failure_there_does_not_fail_the_invoices(db, monkeypatch) -> None:
    def fails(*_):
        raise RuntimeError("demo")

    monkeypatch.setattr(envio, "enviar_pendientes", lambda *_: {"issued": 1})
    monkeypatch.setattr(sale_operations, "sync", fails)
    result = _run(_worker(db))
    assert (result.success, result.detail) == (True, {"issued": 1})
