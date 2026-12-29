# ruff: noqa: F811 - the fixtures of the other tests of the sale are imported by name
"""What a venta por fuera charges for its shipment (odoo-roadmap J): the line that goes in by itself, its price by zone
and size, the one that a person types, the one given for free, and what each does to the invoice, the markup and the
history. On Postgres. Invented data."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.document_message import DocumentMessage
from app.models.etiqueta_envio_logistica_historial import EtiquetaEnvioLogisticaHistorial
from app.models.logistica import Logistica
from app.models.logistica_costo_cordon import LogisticaCostoCordon
from app.models.logistica_cp_apagado import LogisticaCpApagado
from app.models.odoo_producto import OdooProducto
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfig
from app.models.shipping_price import SIZES, ZONES, SaleShippingCharge, ShippingPrice
from app.models.tb_item import TBItem
from app.models.transporte import Transporte
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.models.venta_pedido import VentaDocumento, VentaPedido
from app.routers import ventas_fuera_pedidos as router
from app.schemas.sale_shipments import NewShipmentIn
from app.services.odoo import on_choice
from app.services import sale_shipments, serial_loading, trial_products
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_sale_shipments_postgres import committed  # noqa: F401 - fixture
from tests.routers.test_ventas_fuera_facturas_postgres import (  # noqa: F401 - fixtures
    _emitida,
    _facturar,
    _ver,
    odoo,
    venta,
    worker,
)
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401 - fixtures
    CABLE,
    MOUSE,
    PERMISO,
    URL,
    VER_MARKUP,
    _calcular,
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

LOAD, COSTS = "pedidos.crear_envio_flex", "envios_flex.config"
FLAG, DELETE = "envios_flex.config", "envios_flex.eliminar"
ITEM = 460
# Cordón 1: 4.000, 8.500 and 14.000. The others, 1.000 more per zone away.
PRICES = {(z, s): Decimal(p) + 1000 * (i - 1) for i, z in enumerate(ZONES) for s, p in zip(SIZES, (4000, 8500, 14000))}


@pytest.fixture(autouse=True)
def _open(db: Session, usuario, monkeypatch: pytest.MonkeyPatch) -> None:
    """A cable is chico on its own, up to 10 are mediano; a mouse is chico."""
    monkeypatch.setattr(settings, "SALE_SHIPMENTS_ENABLED", True)
    monkeypatch.setattr(db, "close", lambda: None)  # the request's session is the test's

    async def geocode(**_) -> None:
        return None

    monkeypatch.setattr(router, "_geocode_envio_manual", geocode)
    db.add_all(ShippingPrice(zone=z, size=s, price=p, valid_from=date(2026, 1, 1)) for (z, s), p in PRICES.items())
    db.add_all(
        CodigoPostalCordon(codigo_postal=cp, cordon=zone)
        for cp, zone in (("1000", "CABA"), ("1600", "Cordón 1"), ("1800", "Cordón 2"), ("5000", None))
    )
    db.add(
        PreparacionEtiquetasConfig(
            id=1,
            chico_max_volumen_cm3=1000,
            chico_max_peso_kg=1,
            mediano_max_volumen_cm3=5000,
            mediano_max_peso_kg=10,
            grande_lado_cm=100,
        )
    )
    for item_id, code in ((CABLE, "CABLE"), (MOUSE, "MOUSE")):
        db.merge(TBItem(comp_id=1, item_id=item_id, item_code=code, item_weight=50, item_volume=500))
    db.add(OdooProducto(pricing_item_id=ITEM, odoo_product_id=103, odoo_template_id=103))
    db.flush()
    usuario._permisos_cache = {PERMISO, LOAD}


def _data(**changes) -> dict:
    return {
        "fecha_envio": "2026-12-29",
        "receiver_name": "Comercio Demo SA",
        "street_name": "Calle Inventada",
        "street_number": "742",
        "zip_code": "1600",
        "city_name": "Ciudad Demo",
        **changes,
    }


def _load(client, sale: dict, **changes):
    return client.post(f"{URL}/{sale['id']}/envios", json=_data(**changes))


def _loaded(client, sale: dict, **changes) -> dict:
    r = _load(client, sale, **changes)
    assert r.status_code == 201, r.text
    return r.json()["shipments"][-1]


def _correct(client, sale: dict, shipment: dict, **changes) -> dict:
    r = client.put(f"{URL}/{sale['id']}/envios/{shipment['shipping_id']}", json=_data(**changes))
    assert r.status_code == 200, r.text
    return r.json()["shipments"][0]


def _sale(client, sale: dict) -> dict:
    r = client.get(f"{URL}/{sale['id']}")
    assert r.status_code == 200, r.text
    return r.json()


def _charged(client, sale: dict) -> list[dict]:
    return [ln for ln in _sale(client, sale)["lineas"] if ln["item_id"] == ITEM]


def _one(client, sale: dict) -> dict:
    (line,) = _charged(client, sale)
    return line


def _lines(sale: dict, shipping: dict | None = None, **quantities) -> list[dict]:
    """The sale as the screen sends it again."""
    lines = []
    for ln in sale["lineas"]:
        line = {"item_id": ln["item_id"], "cantidad": ln["cantidad"], "linea_id": ln["id"]}
        if ln["item_id"] == ITEM and shipping is not None:
            line["shipping"] = shipping
        lines.append(line)
    return lines


def _save(client, sale: dict, lines: list[dict]):
    body = _con_total(client, _pedido(lineas=lines)) | {"actualizado_el": sale["actualizado_el"]}
    return client.put(f"{URL}/{sale['id']}", json=body)


def _saved(client, sale: dict, lines: list[dict]) -> dict:
    r = _save(client, sale, lines)
    assert r.status_code == 200, r.text
    return r.json()


def _small(client) -> dict:
    """One cable: chico."""
    return _guardar(client, lineas=[_linea("1000", "con_iva")])


def _history(db: Session) -> list[tuple[str, list]]:
    rows = db.execute(select(DocumentMessage.body, DocumentMessage.changes).order_by(DocumentMessage.id))
    return [(body, [(c["before"], c["after"]) for c in changes or []]) for body, changes in rows]


# --- It goes in by itself ----------------------------------------------------------------------------------------


def test_the_shipment_brings_its_line_with_the_price_of_its_zone_and_size(client, db) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale)
    after = _sale(client, sale)
    line = after["lineas"][-1]
    assert (line["item_id"], line["codigo"], line["descripcion"], line["cantidad"]) == (
        ITEM,
        "460",
        "Gastos de envío",
        1,
    )
    assert (line["precio_con_iva"], line["subtotal_con_iva"], line["iva"]) == ("4000.00", "4000.00", "21.00")
    assert after["total"] == "5000.00"
    assert after["actualizado_el"] != sale["actualizado_el"]
    assert (shipment["charge"]["zone"], shipment["charge"]["size"], shipment["charge"]["price"]) == (
        "Cordón 1",
        "chico",
        "4000.00",
    )
    assert not shipment["charge"]["price_by_hand"] and not shipment["charge"]["waived"]
    assert _history(db)[-1] == (f"Cargó el envío {shipment['shipping_id']}", [(None, "$ 4.000,00 con IVA")])


def test_the_depot_does_not_see_what_the_customer_is_charged(client, venta, usuario) -> None:
    usuario._permisos_cache = {PERMISO, LOAD}
    _loaded(client, venta)
    seller = client.get(f"{URL}/{venta['id']}/envios").json()
    assert (seller["shows_charge"], seller["can_load"], seller["can_charge"]) == (True, True, True)
    assert seller["shipments"][0]["charge"]["price"] == "8500.00"
    usuario._permisos_cache = {serial_loading.PERMISSION, LOAD}  # who scans, and does not enter sales
    r = client.get(f"{URL}/{venta['id']}/envios")
    depot = r.json()
    assert (r.status_code, depot["shows_charge"], depot["can_charge"]) == (200, False, False)
    assert depot["shipments"][0]["charge"] is None and "8500" not in r.text
    # Loading one asks for the permission of the sale: it is not offered.
    assert (depot["can_load"], depot["shipments"][0]["can_correct"], depot["prefill"]) == (False, False, None)


def test_the_whole_sale_makes_the_size(client) -> None:
    sale = _guardar(client)  # three cables and a mouse: 2.000 cm³
    assert _loaded(client, sale)["charge"]["size"] == "mediano"
    assert _one(client, sale)["precio_con_iva"] == "8500.00"


def test_the_cents_stay_those_typed_with_another_rate_beside(client, db) -> None:
    """A mouse of 10,5 % typed with IVA: with the shipping's 21 % the invoice still totals what each one says."""
    for price in ("1000.01", "999.99", "333.33", "0.07"):
        sale = _guardar(client, lineas=[_linea(price, "con_iva", item_id=MOUSE), _linea(price, "con_iva")])
        _loaded(client, sale, charge={"price": "777.77"})
        after = _sale(client, sale)
        assert Decimal(after["total"]) == 2 * Decimal(price) + Decimal("777.77")
        assert Decimal(after["neto"]) + sum(Decimal(i["importe"]) for i in after["iva"]) == Decimal(after["total"])


def test_with_a_transport_only_the_trip_to_it_is_charged(client, db) -> None:
    depot = Transporte(nombre="Transporte Demo", activa=True, cp="1000")
    db.add(depot)
    db.flush()
    sale = _small(client)
    shipment = _loaded(client, sale, zip_code="5000", transporte_id=depot.id)
    assert (shipment["charge"]["zone"], shipment["charge"]["price"]) == ("CABA", "3000.00")


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"zip_code": "5000"}, "no tiene zona"),
        ({"zip_code": "9999"}, "no tiene zona"),
        ({}, "elegí el tamaño"),
    ],
)
def test_what_is_not_known_is_asked_for(client, db, changes, why) -> None:
    sale = _small(client)
    if not changes:
        db.get(TBItem, (1, CABLE)).item_weight = None
        db.flush()
    r = _load(client, sale, **changes)
    assert r.status_code == 422 and why in _mensaje(r)
    db.rollback()
    assert _charged(client, sale) == []


def test_without_a_price_in_the_table_it_is_asked_for(client, db) -> None:
    db.execute(delete(ShippingPrice))
    sale = _small(client)
    r = _load(client, sale)
    assert r.status_code == 422 and "no hay un precio cargado para Cordón 1, chico" in _mensaje(r)


@pytest.mark.parametrize(
    ("charge", "price", "total"),
    [
        ({"price": "7000"}, "7000.00", "8000.00"),
        ({"waived": True}, "0.00", "1000.00"),
    ],
)
def test_the_person_says_it_when_the_table_does_not(client, charge, price, total) -> None:
    sale = _small(client)
    _loaded(client, sale, zip_code="5000", charge=charge)
    assert _one(client, sale)["precio_con_iva"] == price
    assert _sale(client, sale)["total"] == total


def test_the_size_that_a_person_chose_stays(client, db) -> None:
    db.get(TBItem, (1, CABLE)).item_weight = None
    db.flush()
    sale = _small(client)
    shipment = _loaded(client, sale, charge={"size": "grande"})
    assert (shipment["charge"]["price"], shipment["charge"]["size_by_hand"]) == ("14000.00", True)
    after = _saved(client, _sale(client, sale), [*_lines(_sale(client, sale)), _linea("10", item_id=MOUSE)])
    assert after["lineas"][-1]["shipping"]["size"] == "grande"


def test_a_sale_of_trial_products_is_charged_its_shipment(client, db, usuario) -> None:
    """They have no measures, so a person says the size. The shipping goes beside them, and saving again keeps it."""
    item_id = FIRST_TRIAL_ITEM
    db.add(
        TrialProduct(
            item_id=item_id, code="PRUEBA", name="Monitor de prueba", ean="2900000000001", vat=21, cost=1, price=2
        )
    )
    db.flush()
    usuario._permisos_cache |= {trial_products.PERMISSION}
    sale = _guardar(client, lineas=[_linea("1000", "con_iva", item_id=item_id)])
    r = _load(client, sale)
    assert r.status_code == 422 and "elegí el tamaño" in _mensaje(r)
    db.rollback()
    _loaded(client, sale, charge={"size": "chico"})
    after = _saved(client, _sale(client, sale), _lines(_sale(client, sale)))
    assert [ln["item_id"] for ln in after["lineas"]] == [item_id, ITEM]
    assert after["total"] == "5000.00"


def test_the_window_knows_the_price_before_saving(client) -> None:
    sale = _small(client)

    def asked(**params) -> dict:
        r = client.get(f"{URL}/{sale['id']}/envios/precio", params=params)
        assert r.status_code == 200, r.text
        return r.json()

    assert asked(zip_code="1600") == {"zone": "Cordón 1", "size": "chico", "price": "4000.00"}
    assert asked(zip_code="1600", size="grande") == {"zone": "Cordón 1", "size": "chico", "price": "14000.00"}
    assert asked(zip_code="5000") == {"zone": None, "size": "chico", "price": None}


# --- It changes with the shipment and with the products -----------------------------------------------------------


def test_another_address_is_another_price(client, db) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale)
    assert _correct(client, sale, shipment, zip_code="1800")["charge"]["price"] == "5000.00"
    assert (_one(client, sale)["precio_con_iva"], _sale(client, sale)["total"]) == ("5000.00", "6000.00")
    body, changes = _history(db)[-1]
    assert body.startswith("Corrigió el envío") and ("$ 4.000,00 con IVA", "$ 5.000,00 con IVA") in changes


def test_a_correction_that_moves_nothing_leaves_the_sale_as_it_was(client) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale)
    before = _sale(client, sale)
    _correct(client, sale, shipment, phone="1100000000")
    assert _sale(client, sale) == before


def test_more_products_are_another_size_and_another_price(client) -> None:
    sale = _small(client)
    _loaded(client, sale)
    sale = _sale(client, sale)
    lines = _lines(sale)
    lines[0] |= {"cantidad": 5}
    calculated = _calcular(client, lines)
    assert calculated["lineas"][-1]["shipping"]["size"] == "mediano"
    assert calculated["lineas"][-1]["precio_con_iva"] == "8500.00"
    assert _saved(client, sale, lines)["total"] == "13500.00"


def test_a_table_that_changes_does_not_move_a_loaded_one(client, db) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale)
    db.add(ShippingPrice(zone="Cordón 1", size="chico", price=9999, valid_from=date(2026, 1, 2)))
    db.flush()
    after = _saved(client, _sale(client, sale), _lines(_sale(client, sale)))
    assert after["lineas"][-1]["precio_con_iva"] == "4000.00"
    assert _correct(client, sale, shipment, phone="1100000000")["charge"]["price"] == "4000.00"


def test_a_price_that_cannot_be_worked_out_again_stays_and_says_so(client, db) -> None:
    sale = _small(client)
    _loaded(client, sale)
    db.get(TBItem, (1, MOUSE)).item_weight = None
    db.flush()
    lines = [*_lines(_sale(client, sale)), _linea("10", item_id=MOUSE)]
    shipping = _calcular(client, lines)["lineas"][1]["shipping"]
    assert (shipping["price"], shipping["outdated"]) == ("4000.00", True)
    assert _saved(client, _sale(client, sale), lines)["lineas"][-1]["precio_con_iva"] == "4000.00"


@pytest.mark.parametrize("said", [{}, {"charge": {}}])
def test_a_price_kept_does_not_stop_correcting_something_else(client, db, said) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale)
    db.get(TBItem, (1, MOUSE)).item_weight = None
    db.flush()
    lines = [*_lines(_sale(client, sale)), _linea("10", item_id=MOUSE)]
    saved = _saved(client, _sale(client, sale), lines)
    assert _correct(client, sale, shipment, phone="1100000000", **said)["charge"]["price"] == "4000.00"
    assert _sale(client, sale) == saved
    r = client.put(f"{URL}/{sale['id']}/envios/{shipment['shipping_id']}", json=_data(zip_code="1800", **said))
    assert r.status_code == 422 and "escribí cuánto se le cobra" in _mensaje(r)


def test_one_for_free_moves_to_a_place_without_a_price(client) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale, charge={"waived": True})
    charge = _correct(client, sale, shipment, zip_code="5000")["charge"]
    assert (charge["waived"], charge["price"]) == (True, "4000.00")


# --- A person's price --------------------------------------------------------------------------------------------


def test_a_typed_price_is_not_overwritten_and_the_table_s_is_offered(client, db) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale)
    after = _saved(client, _sale(client, sale), _lines(_sale(client, sale), {"price": "3500"}))
    assert (after["total"], after["lineas"][-1]["shipping"]["price_by_hand"]) == ("4500.00", True)
    assert _history(db)[-1] == ("Corrigió la venta", [("$ 4.000,00 con IVA", "$ 3.500,00 con IVA")])

    assert _correct(client, sale, shipment, zip_code="1800")["charge"]["price"] == "3500.00"
    sale = _sale(client, sale)
    shipping = _calcular(client, _lines(sale))["lineas"][-1]["shipping"]
    assert (shipping["price"], shipping["table_price"]) == ("3500.00", "5000.00")
    back = _saved(client, sale, _lines(sale, {"price": None}))["lineas"][-1]
    assert (back["precio_con_iva"], back["shipping"]["price_by_hand"]) == ("5000.00", False)


def test_the_price_of_the_whole_order_does_not_touch_it(client) -> None:
    sale = _small(client)
    _loaded(client, sale)
    r = client.post(
        f"{URL}/calcular",
        json={"lineas": _lines(_sale(client, sale)), "pedido": {"modo": "con_iva", "valor": "6000"}},
    )
    assert r.status_code == 200, r.text
    assert [ln["subtotal_con_iva"] for ln in r.json()["lineas"]] == ["2000.00", "4000.00"]


def test_it_has_no_cost_of_its_own_and_nobody_is_warned_of_it(client, usuario) -> None:
    usuario._permisos_cache = {PERMISO, LOAD, VER_MARKUP}
    sale = _small(client)
    _loaded(client, sale)
    calculated = _calcular(client, _lines(_sale(client, sale)))
    assert "Gastos de envío" not in calculated["sin_costo"]
    assert calculated["lineas"][-1]["motivo_markup"] is None


# --- Given for free ----------------------------------------------------------------------------------------------


def test_one_click_gives_it_for_free_and_another_charges_it_again(client, db, usuario) -> None:
    sale = _small(client)
    _loaded(client, sale)
    free = _saved(client, _sale(client, sale), _lines(_sale(client, sale), {"waived": True}))
    line = free["lineas"][-1]
    assert (free["total"], line["precio_con_iva"], line["shipping"]["price"]) == ("1000.00", "0.00", "4000.00")
    assert (line["shipping"]["waived"], line["shipping"]["waived_by"]) == (True, usuario.nombre)
    assert line["shipping"]["waived_at"] is not None
    assert _history(db)[-1] == ("Corrigió la venta", [("$ 4.000,00 con IVA", "Bonificado (eran $ 4.000,00)")])

    again = _saved(client, free, _lines(free, {"waived": False}))
    assert (again["total"], again["lineas"][-1]["shipping"]["waived_at"]) == ("5000.00", None)


def test_free_stays_free_when_the_address_changes(client) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale, charge={"waived": True})
    charge = _correct(client, sale, shipment, zip_code="1800")["charge"]
    assert (charge["waived"], charge["price"]) == (True, "5000.00")
    assert _sale(client, sale)["total"] == "1000.00"


def test_who_gave_it_is_the_first_one(client, db) -> None:
    sale = _small(client)
    _loaded(client, sale, charge={"waived": True})
    first = _sale(client, sale)
    again = _saved(client, first, _lines(first))
    assert again["lineas"][-1]["shipping"]["waived_at"] == first["lineas"][-1]["shipping"]["waived_at"]


def test_free_and_alone_in_its_rate_it_adds_no_vat_of_nothing(client) -> None:
    sale = _guardar(client, lineas=[_linea("1000", "con_iva", item_id=MOUSE)])
    _loaded(client, sale, charge={"waived": True})
    assert [i["tasa"] for i in _sale(client, sale)["iva"]] == ["10.50"]


# --- It goes away with the shipment -------------------------------------------------------------------------------


def _flag(client, usuario, shipment: dict, flag: str | None) -> None:
    usuario._permisos_cache = {PERMISO, LOAD, FLAG, DELETE, "envios_flex.ver"}
    body = {"flag_envio": flag, "motivo": "Demo"}
    r = client.put(f"/api/etiquetas-envio/{shipment['shipping_id']}/flag", json=body)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("many", [False, True])
def test_cancelled_in_envios_it_is_not_charged_and_back_it_is(client, db, usuario, many) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale, charge={"price": "3500"})

    def mark(flag: str | None) -> None:
        if not many:
            return _flag(client, usuario, shipment, flag)
        usuario._permisos_cache = {PERMISO, LOAD, FLAG}
        body = {"shipping_ids": [shipment["shipping_id"]], "flag_envio": flag}
        assert client.put("/api/etiquetas-envio/flag-masivo", json=body).status_code == 200

    before = _sale(client, sale)
    mark("envio_cancelado")
    after = _sale(client, sale)
    assert (after["total"], _charged(client, sale)) == ("1000.00", [])
    assert after["actualizado_el"] != before["actualizado_el"]
    assert _history(db)[-1][1] == [("$ 3.500,00 con IVA", None)]
    mark(None)
    assert (_one(client, sale)["precio_con_iva"], _sale(client, sale)["total"]) == ("3500.00", "4500.00")


def test_back_it_charges_what_it_did_also_when_the_table_cannot_say_it(client, db, usuario) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale)
    _flag(client, usuario, shipment, "envio_cancelado")
    db.get(TBItem, (1, CABLE)).item_weight = None
    db.flush()
    _flag(client, usuario, shipment, None)
    assert _one(client, sale)["precio_con_iva"] == "4000.00"
    assert _history(db)[-1][1] == [(None, "$ 4.000,00 con IVA")]


@pytest.mark.parametrize("zip_code", ["1800", "5000"])  # with a zone, and without one
def test_one_that_was_never_charged_is_not_when_it_goes_again(client, db, usuario, zip_code) -> None:
    sale = _small(client)
    first = _loaded(client, sale)
    second = _loaded(client, sale, seen=1, zip_code=zip_code)
    _flag(client, usuario, first, "envio_cancelado")
    _flag(client, usuario, second, "envio_cancelado")
    _flag(client, usuario, second, None)
    assert (_sale(client, sale)["total"], _charged(client, sale)) == ("1000.00", [])
    assert _history(db)[-1][1] == []


def test_deleted_in_envios_it_is_not_charged(client, db, usuario) -> None:
    sale = _small(client)
    shipment = _loaded(client, sale)
    usuario._permisos_cache = {PERMISO, LOAD, DELETE}
    body = {"shipping_ids": [shipment["shipping_id"]], "comment": "Demo"}
    r = client.request("DELETE", "/api/etiquetas-envio", json=body)
    assert r.status_code == 200, r.text
    assert (_sale(client, sale)["total"], _charged(client, sale)) == ("1000.00", [])
    assert db.scalars(select(SaleShippingCharge)).all() == []


def test_a_screen_that_was_open_does_not_save_over_it(client) -> None:
    sale = _small(client)
    _loaded(client, sale)
    r = _save(client, sale, _lines(sale))
    assert r.status_code == 409


def test_the_line_is_not_taken_out_nor_added_by_hand(client) -> None:
    sale = _small(client)
    _loaded(client, sale)
    sale = _sale(client, sale)
    assert _save(client, sale, _lines(sale)[:1]).status_code == 409
    r = client.post(f"{URL}/calcular", json={"lineas": [_linea("10", item_id=ITEM)]})
    assert r.status_code == 422 and "caja Envío" in _mensaje(r)


# --- More than one ------------------------------------------------------------------------------------------------


def _fix_phone(client, sale: dict, shipment: dict, **changes):
    url = f"{URL}/{sale['id']}/envios/{shipment['shipping_id']}"
    return client.put(url, json=_data(phone="11 5555-0000", **changes))


@pytest.mark.parametrize("zip_code", ["1800", "5000"])  # with a zone, and without one
def test_correcting_a_resend_that_is_not_charged_does_not_charge_it(client, db, usuario, zip_code) -> None:
    sale = _small(client)
    first = _loaded(client, sale)
    resend = _loaded(client, sale, seen=1, zip_code=zip_code)
    _flag(client, usuario, first, "envio_cancelado")
    before = _sale(client, sale)
    usuario._permisos_cache = {PERMISO, LOAD}
    r = _fix_phone(client, sale, resend, zip_code=zip_code)
    assert r.status_code == 200, r.text
    after = _sale(client, sale)
    assert (after["total"], after["lineas"], after["actualizado_el"]) == (
        "1000.00",
        before["lineas"],
        before["actualizado_el"],
    )
    assert _history(db)[-1][1] == [(None, "11 5555-0000")]
    # On purpose it is.
    assert _fix_phone(client, sale, resend, zip_code=zip_code, charge={"price": "100"}).status_code == 200
    assert _sale(client, sale)["total"] == "1100.00"


def test_nor_one_that_was_charged_before_another_took_its_place(client, usuario) -> None:
    sale = _small(client)
    first = _loaded(client, sale)
    _flag(client, usuario, first, "envio_cancelado")
    usuario._permisos_cache = {PERMISO, LOAD}
    second = _loaded(client, sale)
    _flag(client, usuario, first, None)  # the second one is charged: this one is not
    _flag(client, usuario, second, "envio_cancelado")
    usuario._permisos_cache = {PERMISO, LOAD}
    assert _fix_phone(client, sale, first).status_code == 200
    assert _sale(client, sale)["total"] == "1000.00"


def test_a_second_one_is_charged_only_when_somebody_says_so(client, db) -> None:
    sale = _small(client)
    _loaded(client, sale)
    second = _loaded(client, sale, seen=1)
    assert second["charge"] is None and len(_charged(client, sale)) == 1
    third = _loaded(client, sale, seen=2, zip_code="1800", charge={})
    assert third["charge"]["price"] == "5000.00"
    assert _sale(client, sale)["total"] == "10000.00"
    r = client.put(f"{URL}/{sale['id']}/envios/{second['shipping_id']}", json=_data(charge={"price": "100"}))
    assert r.status_code == 200, r.text
    assert _sale(client, sale)["total"] == "10100.00"


def test_two_at_once_charge_one(engine, committed) -> None:
    start = Barrier(2)

    def load(_: int) -> bool:
        with Session(engine) as s:
            start.wait()
            user = SimpleNamespace(id=committed.user, sm_id=None)
            try:
                sale_shipments.load(s, user, committed.sale, NewShipmentIn(**_data(charge={"price": "4000"})))
            except sale_shipments.CambioAjeno:
                return False
            s.commit()
            return True

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(load, range(2))) == [False, True]
    with Session(engine) as s:
        assert [ln.price_entered for ln in s.get(VentaPedido, committed.sale).lineas] == [Decimal(4000)]


# --- The invoice --------------------------------------------------------------------------------------------------


@pytest.fixture()
def ready(client, usuario, odoo, venta) -> dict:
    """The sale of the invoices' tests, $ 1.469,82, that can load a shipment."""
    odoo.productos[ITEM] = 103
    usuario._permisos_cache = {*usuario._permisos_cache, LOAD, FLAG, DELETE}
    return venta


def _odoo_line(odoo) -> dict:
    (move,) = [m for m in odoo.movimientos.values() if m.get("invoice_line_ids")]
    return next(ln for _, _, ln in move["invoice_line_ids"] if ln["product_id"] == 103)


def test_it_is_invoiced_with_its_price(client, odoo, ready, worker) -> None:
    _loaded(client, ready)
    sale = _sale(client, ready)
    assert sale["total"] == "9969.82"
    assert _emitida(client, sale, worker)["total"] == "9969.82"
    line = _odoo_line(odoo)
    assert (line["name"], line["quantity"]) == ("Gastos de envío", 1.0)
    assert round(line["price_unit"] * 1.21, 2) == 8500.0 and "discount" not in line


def test_free_it_is_invoiced_with_its_price_and_100_off(client, odoo, ready, worker) -> None:
    _loaded(client, ready, charge={"waived": True})
    sale = _sale(client, ready)
    assert _emitida(client, sale, worker)["total"] == "1469.82"
    line = _odoo_line(odoo)
    assert round(line["price_unit"] * 1.21, 2) == 8500.0 and line["discount"] == 100.0


def test_free_of_a_price_that_nobody_knew_it_is_a_line_at_0(client, odoo, ready, worker) -> None:
    _loaded(client, ready, zip_code="5000", charge={"waived": True})
    _emitida(client, _sale(client, ready), worker)
    line = _odoo_line(odoo)
    assert line["price_unit"] == 0 and "discount" not in line


def test_the_credit_note_takes_it_whole(client, db, odoo, ready, worker) -> None:
    _loaded(client, ready, charge={"waived": True})
    invoice = _emitida(client, _sale(client, ready), worker)
    r = client.post(f"{URL}/{ready['id']}/documentos/{invoice['id']}/acreditar", json={"motivo": "Demo"})
    assert r.status_code == 202 and worker() == {"issued": 1}
    lines = [d.lineas for d in db.scalars(select(VentaDocumento).order_by(VentaDocumento.id))]
    assert [ln.waived_price for ln in lines[0]] == [ln.waived_price for ln in lines[1]]
    assert lines[0][-1].waived_price is not None


def test_an_invoiced_sale_does_not_change(client, db, usuario, ready, worker) -> None:
    _emitida(client, ready, worker)
    before = _sale(client, ready)
    shipment = _loaded(client, ready)
    assert shipment["charge"] is None
    view = client.get(f"{URL}/{ready['id']}/envios").json()
    assert (view["can_load"], view["can_charge"]) == (True, False)
    assert _sale(client, ready) == before


def test_cancelled_after_the_invoice_it_leaves_when_the_sale_is_opened_again(client, usuario, ready, worker) -> None:
    shipment = _loaded(client, ready)
    invoice = _emitida(client, _sale(client, ready), worker)
    permissions = usuario._permisos_cache
    _flag(client, usuario, shipment, "envio_cancelado")
    usuario._permisos_cache = permissions
    assert _sale(client, ready)["total"] == "9969.82"  # what was invoiced
    client.post(f"{URL}/{ready['id']}/documentos/{invoice['id']}/acreditar", json={"motivo": "Demo"})
    assert worker()["issued"] == 1
    r = client.post(f"{URL}/{ready['id']}/abrir")
    assert r.status_code == 200, r.text
    assert (r.json()["total"], _charged(client, ready)) == ("1469.82", [])


def test_a_refused_invoice_is_not_sent_again_with_a_shipment_that_does_not_go(
    client, usuario, odoo, ready, worker
) -> None:
    shipment = _loaded(client, ready)
    odoo.arca = "rechaza"
    assert _facturar(client, _sale(client, ready)).status_code == 202
    assert worker() == {"refused": 1}
    permissions = usuario._permisos_cache
    _flag(client, usuario, shipment, "envio_cancelado")
    usuario._permisos_cache = permissions
    odoo.arca = "aprueba"
    assert any("un envío que ya no va" in m["texto"] for m in _ver(client, ready)["motivos"])
    assert _facturar(client, _sale(client, ready)).status_code == 422
    assert client.post(f"{URL}/{ready['id']}/abrir").json()["total"] == "1469.82"


def test_it_waits_for_its_item_to_be_in_odoo(client, db, ready) -> None:
    db.execute(delete(OdooProducto).where(OdooProducto.pricing_item_id == ITEM))
    _loaded(client, ready)
    assert [m["texto"] for m in _ver(client, ready)["motivos"]] == [f"Gastos de envío: {on_choice.NOT_ASKED}"]


# --- The markup ---------------------------------------------------------------------------------------------------


def test_what_is_charged_is_income_and_what_we_pay_counts_once(client, db, usuario) -> None:
    """Three cables at 100,50 that cost 80 each. Charged 8.500 / 1,21 and paid 3.500; for free, only paid."""
    usuario._permisos_cache = {PERMISO, LOAD, COSTS, VER_MARKUP}
    carrier = Logistica(nombre="Logística Demo", activa=True)
    db.add(carrier)
    db.flush()
    db.add(LogisticaCostoCordon(logistica_id=carrier.id, cordon="Cordon 1", costo=3500, vigente_desde=date(2026, 1, 1)))
    markups = []
    for charge in ({}, {"waived": True}):
        sale = _guardar(client)
        for line in db.get(VentaPedido, sale["id"], populate_existing=True).lineas:
            line.unit_cost = Decimal(80) if line.item_id == CABLE else None
        db.flush()
        _loaded(client, sale, logistica_id=carrier.id, charge=charge)
        markups.append(client.get(f"{URL}/{sale['id']}/envios").json()["markup"])
    cost = Decimal(3740)
    income = Decimal("301.5") + Decimal(8500) / Decimal("1.21")
    assert markups == [str(round((income / cost - 1) * 100, 2)), "-91.94"]


def test_switched_off_nothing_goes_in(client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "SALE_SHIPMENTS_ENABLED", False)
    sale = _small(client)
    assert _load(client, sale).status_code == 409
    assert _charged(client, sale) == []


def test_who_only_sees_the_sale_does_not_ask_for_prices(client, usuario) -> None:
    sale = _small(client)
    usuario._permisos_cache = {PERMISO}
    assert client.get(f"{URL}/{sale['id']}/envios/precio", params={"zip_code": "1600"}).status_code == 403


def test_the_question_of_the_zone_charges_nothing_and_accepted_it_charges_the_same(client, db) -> None:
    carrier = Logistica(nombre="Elite Demo", activa=True)
    db.add(carrier)
    db.flush()
    db.add(LogisticaCpApagado(logistica_id=carrier.id, codigo_postal="1600"))
    db.flush()
    sale = _small(client)
    data = {"logistica_id": carrier.id, "charge": {"price": "777.77"}}
    assert _load(client, sale, **data).status_code == 409
    assert _charged(client, sale) == []
    shipment = _loaded(client, sale, **data, asignar_igual=True)
    assert Decimal(shipment["charge"]["price"]) == Decimal("777.77")
    assert len(_charged(client, sale)) == 1
    accepted = db.query(EtiquetaEnvioLogisticaHistorial).filter_by(shipping_id=shipment["shipping_id"]).one()
    assert accepted.logistica_nueva_id == carrier.id
