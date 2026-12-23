"""`GET /tienda-nube-reconcile/precio-tn` (owner 16/12, L14: "Sí, que redondee igual"): the TN publisher asks the
backend for its price instead of computing it, so the publisher and the Vinculaciones TN pilot use the SAME function
(`precio_tn.precio_tn_item`) and can never diverge. GBP is faked: nothing leaves the test.
"""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.orm import sessionmaker

from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.services.tn_vinculaciones.baseline import precio_tn_nuestro

URL = "/api/tienda-nube-reconcile/precio-tn"
PUBLICAR = "admin.gestionar_tn_publicacion"


def _producto(db, item_id: int, precio_web: str | None, *, participa: bool = True) -> None:
    db.add(ProductoERP(item_id=item_id, codigo=f"EAN-{item_id}", descripcion=f"Producto {item_id}"))
    db.flush()
    precio = Decimal(precio_web) if precio_web is not None else None
    db.add(ProductoPricing(item_id=item_id, participa_web_transferencia=participa, precio_web_transferencia=precio))


def _porcentaje(db, valor: float) -> None:
    db.add(TiendaConfig(clave="porcentaje_tarjeta_tn", valor=valor))


@pytest.fixture()
def puede_publicar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, PUBLICAR)


def _precio(client, auth_headers, item_id: int, **params) -> dict:
    r = client.get(URL, headers=auth_headers, params={"item_id": item_id, **params})
    assert r.status_code == 200, r.text
    return r.json()


class TestPublisherEqualsPilot:
    def test_the_publisher_price_is_the_pilot_price_rounded_to_ten(
        self, client, db, auth_headers, puede_publicar
    ) -> None:
        # 1000 x 1.123445 = 1123.445 -> 1120, never the unrounded 1123.45 the publisher used to show.
        _producto(db, 10, "1000")
        _porcentaje(db, 12.3445)
        db.flush()

        body = _precio(client, auth_headers, 10)

        assert body == {"item_id": 10, "porcentaje": 12.3445, "precio_tn": "1120.00"}
        assert body["precio_tn"] == str(precio_tn_nuestro(db, 10))

    @pytest.mark.parametrize(("precio_web", "esperado"), [("1025", "1020.00"), ("1035", "1040.00")])
    def test_a_tie_rounds_to_the_even_ten_in_both(
        self, client, db, auth_headers, puede_publicar, precio_web, esperado
    ) -> None:
        _producto(db, 10, precio_web)
        _porcentaje(db, 0)
        db.flush()

        body = _precio(client, auth_headers, 10)

        assert body["precio_tn"] == esperado == str(precio_tn_nuestro(db, 10))

    def test_a_missing_percentage_reads_as_zero_in_both(self, client, db, auth_headers, puede_publicar) -> None:
        _producto(db, 10, "1234")
        db.flush()

        body = _precio(client, auth_headers, 10)

        assert body == {"item_id": 10, "porcentaje": 0.0, "precio_tn": "1230.00"}
        assert body["precio_tn"] == str(precio_tn_nuestro(db, 10))


def test_an_explicit_percentage_overrides_the_configured_one(client, db, auth_headers, puede_publicar) -> None:
    # The operator edited the publisher's "Recargo (%)": 1000 x 1.15 = 1150.
    _producto(db, 10, "1000")
    _porcentaje(db, 12.3445)
    db.flush()

    body = _precio(client, auth_headers, 10, porcentaje=15)

    assert body == {"item_id": 10, "porcentaje": 15.0, "precio_tn": "1150.00"}


@pytest.mark.parametrize(
    ("item_id", "precio_web", "participa"),
    [(10, "1000", False), (10, None, True), (99, None, None)],
    ids=["outside-web-transferencia", "no-web-price", "unknown-item"],
)
def test_no_price_outside_web_transferencia_or_without_a_web_price(
    client, db, auth_headers, puede_publicar, item_id, precio_web, participa
) -> None:
    if participa is not None:
        _producto(db, 10, precio_web, participa=participa)
    _porcentaje(db, 10)
    db.flush()

    body = _precio(client, auth_headers, item_id)

    assert body == {"item_id": item_id, "porcentaje": 10.0, "precio_tn": None}
    assert precio_tn_nuestro(db, item_id) is None


def test_it_needs_the_publish_permission(client, db, auth_headers) -> None:
    _producto(db, 10, "1000")
    db.flush()

    r = client.get(URL, headers=auth_headers, params={"item_id": 10})

    assert r.status_code == 403, r.text
    assert "No tienes permiso para gestionar la publicación de Tienda Nube" in r.text


@pytest.mark.parametrize(
    "params",
    [
        {"item_id": 10, "porcentaje": "abc"},
        {"item_id": 10, "porcentaje": "nan"},
        {"item_id": 10, "porcentaje": "inf"},
        {"item_id": 10, "porcentaje": "-1"},
        {"item_id": 10, "porcentaje": "1001"},
        {"item_id": 0},
        {},
    ],
    ids=["text", "nan", "inf", "negative", "too-high", "item-zero", "no-item"],
)
def test_an_invalid_query_is_rejected(client, db, auth_headers, puede_publicar, params) -> None:
    r = client.get(URL, headers=auth_headers, params=params)

    assert r.status_code == 422, r.text


def test_the_report_row_carries_the_item_id_the_publisher_asks_for(client, db, auth_headers, grant_permiso, rol_ventas):
    """The publisher reads the item from the reconcile row (`item_id`, GBP's `Item_ID`), the same key the row's
    `precio_web_transferencia` was joined on."""

    @contextmanager
    def _misma_base():
        session = sessionmaker(bind=db.connection())()
        try:
            yield session
        finally:
            session.close()

    grant_permiso(rol_ventas, "admin.ver_tn_reconciliacion")
    _producto(db, 555, "1000")
    db.flush()
    filas = [
        {"Código": "EAN-555", "tnr_id": 0, "tnr_variationID": 0, "Stock_Disponible": 5, "Item_ID": "555.0000"},
        {"Código": "EAN-SIN", "tnr_id": 0, "tnr_variationID": 0, "Stock_Disponible": 5},
    ]
    with (
        patch("app.api.deps.get_background_db", _misma_base),
        patch("app.api.endpoints.tienda_nube_reconcile.fetch_gbp_report_78", new=AsyncMock(return_value=filas)),
    ):
        r = client.get("/api/tienda-nube-reconcile/reporte", headers=auth_headers)

    assert r.status_code == 200, r.text
    por_ean = {fila["ean"]: fila for fila in r.json()["items"]}
    assert por_ean["EAN-555"]["item_id"] == 555
    assert por_ean["EAN-555"]["precio_web_transferencia"] is not None
    assert por_ean["EAN-SIN"]["item_id"] is None
