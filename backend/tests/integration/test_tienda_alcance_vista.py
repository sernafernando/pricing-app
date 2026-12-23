"""From Tienda (`vista=tienda`), "Calcular Web Transf." and the exports work over exactly the products the Tienda list
shows, for every list filter: they use the list's own builder (`app.services.tienda_filtros`).

Bugs (#2438 verify, prod): "Sin stock" rewrote the whole catalog (4597, list 3538); search was not normalized
("tplink": list 430, calc 80; "tp-link": 430 vs 24); the export ignored "Sin Web Transf.". Calc must equal the list;
an export holds the listed products it can price (Clásica needs a Clásica price, Web Transf. a web price).

Invented catalog:
- 10: "Router Archer C6", brand "TP-LINK", no stock.
- 11: "Switch TL-SG105", brand "TP LINK", stock, no Clásica price.
- 12: "Router Mercusys", stock, not in Web Transf.
- 13: "Mouse", no stock, not in Web Transf.
- 14: "Cable", code "TPL-INK9", stock.
- 15: "Router TP-Link", stock, banlisted: never listed, recalculated or exported.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from app.api.endpoints.productos_pricing import calcular_web_masivo
from app.models.producto import ProductoERP, ProductoPricing
from app.models.producto_banlist import ProductoBanlist
from app.models.tipo_cambio import TipoCambio
from tests.integration.test_productos_export_filter_gaps import (
    _call_clasica,
    _call_vista_actual,
    _call_web_transferencia,
    _codigos_in_workbook,
    _response_bytes,
)
from tests.integration.test_productos_masivo_cross_db_filters import _seed_user
from tests.integration.test_productos_tienda_orden import _guard_incompatible_raw_sql

import app.models.item_cost_list_history  # noqa: F401
import app.models.commercial_transaction  # noqa: F401
import app.models.tb_supplier  # noqa: F401
import app.models.precio_gremio_override  # noqa: F401
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)

pytestmark = pytest.mark.usefixtures("ve_tienda", "costo_si_lista")

# item_id: (codigo, descripcion, marca, stock, precio_lista_ml, participa_web_transferencia)
CATALOGO = {
    10: ("TNV10", "Router Archer C6", "TP-LINK", 0, 1000.0, True),
    11: ("TNV11", "Switch TL-SG105", "TP LINK", 5, None, True),
    12: ("TNV12", "Router Mercusys", "MERCUSYS", 5, 1000.0, False),
    13: ("TNV13", "Mouse", "LOGITECH", 0, 1000.0, False),
    14: ("TPL-INK9", "Cable", "GENERICO", 5, 1000.0, True),
    15: ("TNV15", "Router TP-Link", "TP-LINK", 5, 1000.0, True),
}
BANEADO = 15
CODIGO = {item_id: fila[0] for item_id, fila in CATALOGO.items()}
N_MASIVO = 9.0

# (id, the list's / exports' query parameters, the calc body's filtros, the listed products)
CASOS = [
    ("sin filtro", {}, {}, {10, 11, 12, 13, 14}),
    ("con stock", {"con_stock": True}, {"con_stock": True}, {11, 12, 14}),
    ("sin stock", {"con_stock": False}, {"con_stock": False}, {10, 13}),
    ("sin precio", {"con_precio": False}, {"con_precio": False}, {11}),
    ("con web transf", {"con_web_transf": True}, {"con_web_transf": True}, {10, 11, 14}),
    ("sin web transf", {"con_web_transf": False}, {"con_web_transf": False}, {12, 13}),
    ("search tplink", {"search": "tplink"}, {"search": "tplink"}, {10, 11, 14}),
    ("search tp-link", {"search": "tp-link"}, {"search": "tp-link"}, {10, 11, 14}),
    ("search router", {"search": "router"}, {"search": "router"}, {10, 12}),
    (
        "tplink con stock",
        {"search": "TP Link", "con_stock": True},
        {"search": "TP Link", "con_stock": True},
        {11, 14},
    ),
    (
        "tn no publicado sin web transf",
        {"tiendanube_no_publicado": True, "con_web_transf": False},
        {"tiendanube_no_publicado": True, "con_web_transf": False},
        {12},
    ),
]
IDS = [c[0] for c in CASOS]


@pytest.fixture()
def catalogo(db):
    _guard_incompatible_raw_sql(db)
    for item_id, (codigo, descripcion, marca, stock, _, _) in CATALOGO.items():
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=codigo,
                descripcion=descripcion,
                marca=marca,
                activo=True,
                stock=stock,
                costo=100.0,
                moneda_costo="ARS",
                iva=21.0,
                envio=0.0,
            )
        )
    db.flush()
    for item_id, (_, _, _, _, precio, web) in CATALOGO.items():
        db.add(
            ProductoPricing(
                item_id=item_id,
                precio_lista_ml=precio,
                participa_web_transferencia=web,
                precio_web_transferencia=1200.0 if web else None,
                porcentaje_markup_web=2.0,  # the run sets N_MASIVO: a product left at 2 was not touched
            )
        )
    db.add(ProductoBanlist(item_id=BANEADO, activo=True))
    db.add(TipoCambio(fecha=date.today(), moneda="USD", compra=1000.0, venta=1000.0))
    user = _seed_user(db)
    db.commit()
    return user


def _lista_params(params: dict) -> dict:
    """The list's names: `tn_*` for the modals' `tiendanube_*`."""
    return {
        k.replace("tiendanube_", "tn_"): ("true" if v is True else "false" if v is False else v)
        for k, v in params.items()
    }


def _listados(client, auth_headers, params: dict) -> set[int]:
    response = client.get(
        "/api/productos/tienda", params={"page": 1, "page_size": 50, **_lista_params(params)}, headers=auth_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == len(body["productos"])
    return {p["item_id"] for p in body["productos"]}


def _tocados(db) -> set[int]:
    db.expire_all()
    return {p.item_id for p in db.query(ProductoPricing).filter(ProductoPricing.porcentaje_markup_web == N_MASIVO)}


@pytest.mark.parametrize("nombre,params,filtros,esperado", CASOS, ids=IDS)
def test_the_list_shows_the_expected_products(client, auth_headers, catalogo, nombre, params, filtros, esperado):
    assert _listados(client, auth_headers, params) == esperado


@pytest.mark.parametrize("nombre,params,filtros,esperado", CASOS, ids=IDS)
def test_calcular_web_masivo_from_tienda_recalculates_exactly_the_list(
    client, auth_headers, db, catalogo, nombre, params, filtros, esperado
):
    listados = _listados(client, auth_headers, params)
    request = SimpleNamespace(
        filtros={**filtros, "vista": "tienda"},
        item_ids=None,
        porcentaje_con_precio=N_MASIVO,
        porcentaje_sin_precio=N_MASIVO,
    )

    result = calcular_web_masivo(request=request, db=db, current_user=catalogo)

    assert _tocados(db) == listados == esperado
    assert result["procesados"] == len(esperado)


def _exportables(caller) -> set[int]:
    """What each export can write at all: Clásica needs a Clásica price, Web Transf. a web price."""
    if caller is _call_clasica:
        return {i for i, fila in CATALOGO.items() if fila[4] is not None}
    if caller is _call_web_transferencia:
        return {i for i, fila in CATALOGO.items() if fila[5]}
    return set(CATALOGO)


_EXPORTS = [
    pytest.param(_call_vista_actual, id="exportar-vista-actual"),
    pytest.param(_call_clasica, id="exportar-clasica"),
    pytest.param(_call_web_transferencia, id="exportar-web-transferencia"),
]


@pytest.mark.parametrize("caller", _EXPORTS)
@pytest.mark.parametrize("nombre,params,filtros,esperado", CASOS, ids=IDS)
def test_the_export_from_tienda_holds_the_listed_products_it_can_price(
    client, auth_headers, db, catalogo, caller, nombre, params, filtros, esperado
):
    listados = _listados(client, auth_headers, params)

    response = caller(db, vista="tienda", **params)

    exportados = _codigos_in_workbook(_response_bytes(response), 1)
    assert exportados == {CODIGO[i] for i in listados & _exportables(caller)}
    assert listados == esperado


def test_without_vista_calc_keeps_the_productos_filters(db, catalogo):
    """The Productos page sends no `vista`: its own filters, as before (its search is not normalized)."""
    request = SimpleNamespace(
        filtros={"search": "tplink"}, item_ids=None, porcentaje_con_precio=N_MASIVO, porcentaje_sin_precio=N_MASIVO
    )

    result = calcular_web_masivo(request=request, db=db, current_user=catalogo)

    assert result["procesados"] == 0
    assert _tocados(db) == set()
