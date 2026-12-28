"""What we charge for a shipment, by zone and size (odoo-roadmap J): the table of Config Operaciones, and where the zone
and the size come from. On Postgres. Invented data."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

import app.main
from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.logistica import Logistica
from app.models.logistica_costo_cordon import LogisticaCostoCordon
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfig
from app.models.shipping_price import ShippingPrice
from app.models.tb_item import TBItem
from app.models.transporte import Transporte
from app.models.usuario import AuthProvider, Usuario
from app.services import shipping_prices
from app.services.costo_si.overrides import hoy
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite

pytestmark = pytest.mark.postgres

URL = "/api/config-operaciones/precios-envio"
TODAY = hoy()


@pytest.fixture()
def user(db: Session) -> Usuario:
    user = Usuario(
        username="ana",
        email="ana@example.com",
        nombre="Ana Demo",
        password_hash="x",
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    user._permisos_cache = {"envios_flex.config"}
    return user


@pytest.fixture()
def client(db: Session, user: Usuario) -> Iterator[TestClient]:
    api = app.main.app
    api.dependency_overrides[get_db] = lambda: db
    api.dependency_overrides[get_current_user] = lambda: user
    yield TestClient(api)
    api.dependency_overrides.clear()


def _price(zone: str, size: str, price: str, day: date = TODAY) -> dict:
    return {"zone": zone, "size": size, "price": price, "valid_from": day.isoformat()}


def _save(client: TestClient, *prices: dict):
    return client.put(URL, json={"prices": list(prices)})


def _zone(body: dict, zone: str) -> dict:
    return next(z for z in body["zones"] if z["zone"] == zone)


# --- The table ---------------------------------------------------------------------------------------------------


def test_it_starts_empty_with_its_four_zones(client) -> None:
    zones = client.get(URL).json()["zones"]
    assert [z["zone"] for z in zones] == ["CABA", "Cordón 1", "Cordón 2", "Cordón 3"]
    assert all(z["prices"] == {"chico": None, "mediano": None, "grande": None} for z in zones)
    assert all((z["cost_min"], z["cost_max"]) == (None, None) for z in zones)


def test_a_price_is_saved_and_the_one_before_is_kept(client, db, user) -> None:
    assert _save(client, _price("CABA", "chico", "4500"), _price("Cordón 1", "mediano", "8500")).status_code == 200
    body = _save(client, _price("CABA", "chico", "4800.50")).json()
    assert _zone(body, "CABA")["prices"]["chico"] == {
        "price": "4800.50",
        "valid_from": TODAY.isoformat(),
        "next_price": None,
        "next_from": None,
    }
    assert _zone(body, "Cordón 1")["prices"]["mediano"]["price"] == "8500.00"
    saved = db.scalars(select(ShippingPrice).order_by(ShippingPrice.id)).all()
    assert [(p.zone, p.price, p.user_id) for p in saved] == [
        ("CABA", Decimal("4500.00"), user.id),
        ("Cordón 1", Decimal("8500.00"), user.id),
        ("CABA", Decimal("4800.50"), user.id),
    ]


def test_a_price_from_another_day_waits_for_it(client, db) -> None:
    """Also when today's is corrected after it was typed."""
    later = TODAY + timedelta(days=7)
    _save(client, _price("CABA", "chico", "5000", later))
    body = _save(client, _price("CABA", "chico", "4500")).json()
    assert _zone(body, "CABA")["prices"]["chico"] == {
        "price": "4500.00",
        "valid_from": TODAY.isoformat(),
        "next_price": "5000.00",
        "next_from": later.isoformat(),
    }
    assert shipping_prices.price_of(db, "CABA", "chico", TODAY) == Decimal("4500")
    assert shipping_prices.price_of(db, "CABA", "chico", later) == Decimal("5000")


def test_only_a_later_price_is_no_price_today(client, db) -> None:
    later = TODAY + timedelta(days=1)
    body = _save(client, _price("CABA", "chico", "5000", later)).json()
    cell = _zone(body, "CABA")["prices"]["chico"]
    assert (cell["price"], cell["next_price"]) == (None, "5000.00")
    assert shipping_prices.price_of(db, "CABA", "chico", TODAY) is None


@pytest.mark.parametrize(
    "wrong",
    [
        _price("Cordon 1", "chico", "4500"),
        _price("CABA", "sin_medidas", "4500"),
        _price("CABA", "chico", "0"),
        _price("CABA", "chico", "-1"),
        _price("CABA", "chico", "10.555"),
        _price("CABA", "chico", "4500", TODAY - timedelta(days=1)),
    ],
)
def test_one_wrong_price_saves_none(client, db, wrong) -> None:
    assert _save(client, _price("CABA", "grande", "9000"), wrong).status_code == 422
    assert db.scalars(select(ShippingPrice)).all() == []


def test_only_who_edits_the_costs(client, user) -> None:
    user._permisos_cache = {"envios_flex.ver"}
    assert client.get(URL).status_code == 403
    assert _save(client, _price("CABA", "chico", "4500")).status_code == 403


def test_it_says_what_each_zone_costs_us_today(client, db) -> None:
    """The one in force of each carrier in use: the last typed, as Costos Envío shows it."""
    north, south, gone = (Logistica(nombre=n, activa=n != "Vieja") for n in ("Norte", "Sur", "Vieja"))
    db.add_all([north, south, gone])
    db.flush()
    for carrier, cost, day in (
        (north, 3000, TODAY - timedelta(days=30)),
        (north, 3500, TODAY),
        (north, 9999, TODAY + timedelta(days=1)),
        (south, 4600, TODAY),
        (gone, 100, TODAY),
    ):
        db.add(LogisticaCostoCordon(logistica_id=carrier.id, cordon="Cordon 1", costo=cost, vigente_desde=day))
        db.flush()
    zone = _zone(client.get(URL).json(), "Cordón 1")
    assert (zone["cost_min"], zone["cost_max"]) == ("3500.00", "4600.00")


# --- The zone ----------------------------------------------------------------------------------------------------


@pytest.fixture()
def postcodes(db: Session) -> None:
    db.add_all(
        [
            CodigoPostalCordon(codigo_postal="1000", cordon="CABA"),
            CodigoPostalCordon(codigo_postal="1600", cordon="Cordón 1"),
            CodigoPostalCordon(codigo_postal="5000", cordon=None),
        ]
    )
    db.flush()


@pytest.mark.parametrize(
    ("postcode", "zone"),
    [("1600", "Cordón 1"), (" B1600ABC ", "Cordón 1"), ("5000", None), ("9999", None), ("", None), (None, None)],
)
def test_the_zone_is_the_postcode_s(db, postcodes, postcode, zone) -> None:
    assert shipping_prices.zone_of(db, postcode, None) == zone


def test_with_a_transport_the_zone_is_the_transport_s(db, postcodes) -> None:
    """Owner, 28/12: we only charge the trip to it, wherever the customer is."""
    depot = Transporte(nombre="Transporte Demo", activa=True, cp="1000")
    nowhere = Transporte(nombre="Sin dirección", activa=True)
    db.add_all([depot, nowhere])
    db.flush()
    assert shipping_prices.zone_of(db, "5000", depot.id) == "CABA"
    assert shipping_prices.zone_of(db, "1600", depot.id) == "CABA"
    assert shipping_prices.zone_of(db, "1600", nowhere.id) is None  # never the customer's by mistake


# --- The size ----------------------------------------------------------------------------------------------------


@pytest.fixture()
def items(db: Session) -> None:
    db.add(
        PreparacionEtiquetasConfig(
            id=1,
            chico_max_volumen_cm3=1000,
            chico_max_peso_kg=1,
            mediano_max_volumen_cm3=10000,
            mediano_max_peso_kg=10,
            grande_lado_cm=100,
        )
    )
    db.add_all(
        [
            TBItem(comp_id=1, item_id=1, item_code="A", item_weight=200, item_volume=300),
            TBItem(comp_id=1, item_id=2, item_code="B", item_weight=200, item_wide=10, item_large=10, item_higth=3),
            TBItem(comp_id=1, item_id=3, item_code="C", item_weight=None, item_volume=300),
        ]
    )
    db.flush()


@pytest.mark.parametrize(
    ("products", "size"),
    [
        ([(1, 1)], "chico"),
        ([(1, 1), (2, 1)], "chico"),
        ([(1, 4)], "mediano"),  # 1200 cm³
        ([(1, 40)], "grande"),
        ([(1, 1), (3, 1)], None),  # one without its weight
        ([(1, 1), (99, 1)], None),  # one that GBP does not have
        ([], None),
    ],
)
def test_the_size_is_that_of_all_the_products_together(db, items, products, size) -> None:
    assert shipping_prices.size_of(db, products) == size


def test_without_its_cutoffs_there_is_no_size(db) -> None:
    db.add(TBItem(comp_id=1, item_id=1, item_code="A", item_weight=200, item_volume=300))
    db.flush()
    assert shipping_prices.size_of(db, [(1, 1)]) is None
