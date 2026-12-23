"""Tienda prices take the Costo D % where they took varios (owner 21/12: "todos los precios de tienda no tienen que usar
el varios tienen que usar la constante de costo D"; "es solo cambiar el valor del 7,2% al 7% mantener las fórmulas").

Every Tienda formula stays as it was; only its input changes: Gremio and Sugerido are cost x (1 + Costo D %) x
(1 + markup %), Web Transf. keeps the IIBB on the price without VAT at the Costo D %. ML prices keep varios.

Method: the constants in force hold varios 7.2 and Costo D 7.0 (prod values, 21/12), so a price built with varios is
off by 1.072 / 1.07. The catalogue and its costo SI reader come from `test_productos_tienda_costo_si`: product B is ARS,
list cost 50000 and no costo SI. Invented data."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from app.models.pricing_constants import PricingConstants
from app.models.producto import ProductoPricing
from app.services import web_transferencia as wt
from app.services.pricing_calculator import (
    calcular_comision_ml_total,
    limpio_web_transferencia,
    obtener_constantes_pricing,
)
from tests.integration.test_markup_sugerido_endpoint import ENDPOINT, con_permiso_markups  # noqa: F401
from tests.integration.test_productos_tienda_costo_si import (  # noqa: F401 (fixtures)
    B,
    GREMIO_MANUAL,
    MARKUP_CLASICA,
    MARKUP_GREMIO,
    MARKUP_SUGERIDO,
    _excel,
    _listar,
    calculado,
    catalogo,
    lector,
)

pytestmark = pytest.mark.usefixtures("ve_tienda")

VARIOS, COSTO_D = 7.2, 7.0
COSTO_B = 50_000.0


@pytest.fixture()
def constantes(db) -> None:
    """The version in force on 21/12: varios 7.20, Costo D 7.00 (TN commission at its 1% default)."""
    db.add(PricingConstants(fecha_desde=date(2026, 9, 2), varios_porcentaje=VARIOS, costo_d_porcentaje=COSTO_D))
    db.flush()


def test_the_constants_expose_costo_d_next_to_varios(db, constantes):
    k = obtener_constantes_pricing(db)

    assert k["costo_d"] == COSTO_D
    assert k["varios"] == VARIOS  # ML keeps it


@pytest.mark.usefixtures("constantes", "calculado")
def test_listing_gremio_and_sugerido_are_over_costo_d(client, auth_headers):
    fila = _listar(client, auth_headers)[B]

    gremio = COSTO_B * (1 + COSTO_D / 100) * (1 + MARKUP_GREMIO / 100)
    sugerido = COSTO_B * (1 + COSTO_D / 100) * (1 + (MARKUP_CLASICA + MARKUP_SUGERIDO) / 100)
    assert fila["precio_gremio_sin_iva"] == pytest.approx(gremio)
    assert fila["precio_gremio_con_iva"] == pytest.approx(gremio * 1.21)
    assert fila["precio_sugerido_sin_iva"] == pytest.approx(sugerido)
    assert fila["precio_sugerido_con_iva"] == pytest.approx(sugerido * 1.21)


@pytest.mark.usefixtures("constantes", "catalogo")
def test_a_manual_gremio_price_markup_is_over_costo_d(client, auth_headers):
    fila = _listar(client, auth_headers)[B]

    assert (fila["precio_gremio_sin_iva"], fila["precio_gremio_con_iva"]) == GREMIO_MANUAL
    esperado = (GREMIO_MANUAL[0] / (1 + COSTO_D / 100) / COSTO_B - 1) * 100
    assert fila["markup_gremio"] == pytest.approx(esperado, abs=0.01)


@pytest.mark.parametrize(
    "path, col_precio, markup",
    [
        ("exportar-lista-gremio", 7, MARKUP_GREMIO),
        ("exportar-lista-sugerido", 10, MARKUP_CLASICA + MARKUP_SUGERIDO),
    ],
    ids=["gremio", "sugerido"],
)
@pytest.mark.usefixtures("constantes", "calculado")
def test_the_exports_are_over_costo_d(client, auth_headers, grant_permiso, rol_ventas, path, col_precio, markup):
    grant_permiso(rol_ventas, f"tienda.exportar_lista_{path.removeprefix('exportar-lista-')}")

    sin_iva = COSTO_B * (1 + COSTO_D / 100) * (1 + markup / 100)
    assert _excel(client, auth_headers, path, col_precio)[B] == pytest.approx(
        (round(sin_iva, 2), round(sin_iva * 1.21, 2)), abs=0.01
    )


@pytest.mark.usefixtures("constantes", "calculado", "con_permiso_markups")
def test_the_sugerido_patch_prices_over_costo_d(client, auth_headers):
    response = client.patch(ENDPOINT.format(item_id=B), json={"markup_sugerido": 5.0}, headers=auth_headers)

    assert response.status_code == 200, response.text
    sin_iva = COSTO_B * (1 + COSTO_D / 100) * (1 + (MARKUP_CLASICA + 5.0) / 100)
    assert response.json()["precio_sugerido_sin_iva"] == pytest.approx(sin_iva)
    assert response.json()["precio_sugerido_con_iva"] == pytest.approx(sin_iva * 1.21)


# 66000 nets 50067 at 7.0 and 49958 at 7.2 over a 50000 cost: the live Web Transf. markup changes sign with the input.
PRECIO_WEB = 66_000.0


def _con_precio_web(db) -> None:
    db.query(ProductoPricing).filter(ProductoPricing.item_id == B).update({"precio_web_transferencia": PRECIO_WEB})
    db.commit()


@pytest.mark.usefixtures("constantes", "calculado")
def test_the_live_web_transf_markup_is_iibb_at_costo_d(client, auth_headers, db):
    _con_precio_web(db)

    fila = _listar(client, auth_headers)[B]

    limpio = PRECIO_WEB / 1.21 - PRECIO_WEB * 0.01 - PRECIO_WEB / 1.21 * COSTO_D / 100
    assert fila["markup_web_real"] == pytest.approx((limpio - COSTO_B) / COSTO_B * 100, abs=0.01)
    assert fila["markup_web_real"] > 0


@pytest.mark.usefixtures("constantes", "calculado")
def test_the_live_web_transf_markup_filter_is_at_costo_d(client, auth_headers, db):
    _con_precio_web(db)

    response = client.get(
        "/api/productos/tienda?page=1&page_size=20&markup_web_transf_positivo=true", headers=auth_headers
    )

    assert response.status_code == 200, response.text
    assert B in {p["item_id"] for p in response.json()["productos"]}


def test_the_stored_web_transf_price_solves_with_iibb_at_costo_d():
    constantes = {"comision_tienda_nube": 1.0, "varios": VARIOS, "costo_d": COSTO_D}

    precio = wt._precio_web(
        None,
        SimpleNamespace(item_id=B, precio_lista_ml=None),
        SimpleNamespace(iva=21.0, envio=0.0),
        20.0,
        SimpleNamespace(costo_ars=COSTO_B),
        0.0,
        constantes,
        wt.AjustesWeb(redondeo=10, piso=None),
        None,
    )

    # The price whose net at the Costo D IIBB is the 20% target (rounding to $10 aside); at varios it would be ~0.2% less.
    limpio = limpio_web_transferencia(precio.precio, 21.0, 1.0, COSTO_D)
    assert (limpio - COSTO_B) / COSTO_B * 100 == pytest.approx(20.0, abs=0.05)
    limpio_varios = limpio_web_transferencia(precio.precio, 21.0, 1.0, VARIOS)
    assert (limpio_varios - COSTO_B) / COSTO_B * 100 < 19.8


def test_the_web_transf_signature_follows_costo_d(db, monkeypatch):
    monkeypatch.setattr(wt, "obtener_tipo_cambio_actual", lambda db, moneda="USD": 1000.0)
    monkeypatch.setattr(wt, "leer_ajustes", lambda db: wt.AjustesWeb())
    k = {"comision_tienda_nube": 1.0, "varios": VARIOS, "costo_d": COSTO_D}
    monkeypatch.setattr(wt, "obtener_constantes_pricing", lambda db: k)
    antes = wt.firma_global(db)

    k = {**k, "costo_d": 6.5}

    assert wt.firma_global(db) != antes  # a Costo D change recomputes every stored Web Transf. price


def test_ml_commission_keeps_varios():
    constantes = {
        "monto_tier1": 15000.0,
        "monto_tier2": 24000.0,
        "monto_tier3": 33000.0,
        "tier1": 1095.0,
        "tier2": 2190.0,
        "tier3": 2628.0,
        "varios": VARIOS,
        "costo_d": COSTO_D,
    }

    comisiones = calcular_comision_ml_total(121_000.0, 15.0, 21.0, constantes=constantes)

    assert comisiones["comision_varios"] == pytest.approx(100_000.0 * VARIOS / 100)
