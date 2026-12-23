"""The Tienda Nube filter and the banlist select the same products in the Tienda list, its stats, "Calcular Web
Transf." (`calcular-web-masivo`) and the exports Tienda's ExportModal calls (`exportar-vista-actual`,
`exportar-clasica`, `exportar-web-transferencia`).

Bugs (#2438 review):
- the list filters Tienda Nube on `tienda_nube_productos` (promotional price), calc and export on
  `productos_pricing.descuento_tiendanube`, which nothing fills. In prod "Tienda Nube: Sin descuento" showed 288
  products while a bulk calc rewrote 4604. All of them now use `app.services.tienda_nube_filtro`.
- the list hides banlisted products (`productos_banlist`), calc and export did not: a bulk calc rewrote prices the
  user cannot see (prod: 4597 listed, 4604 recalculated). All of them now use `app.services.producto_banlist_filtro`.
  An explicit set (`item_ids`, Publicaciones ML) is still exactly that set.

Invented catalog (`descuento_tiendanube` empty everywhere, as in prod):
- 1: two active TN variants, both with a promotional price -> con_descuento (one row, not two).
- 2: active TN row, promotional price NULL -> sin_descuento.
- 3: active TN row, promotional price 0 -> sin_descuento.
- 4: no TN row, stock 5 -> no_publicado.
- 5: no TN row, stock 0 -> none.
- 6: only an inactive TN row (with a promotional price), stock 5 -> no_publicado.
- 7: like 2 (sin_descuento) but banlisted -> never listed, never recalculated, never exported.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Optional

import pytest

from app.api.endpoints.productos_pricing import calcular_web_masivo
from app.models.producto import ProductoERP, ProductoPricing
from app.models.producto_banlist import ProductoBanlist
from app.models.tienda_nube_producto import TiendaNubeProducto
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


@pytest.fixture(autouse=True)
def _pantallas_de_productos(rol_ventas, rol_admin, grant_permiso):
    """Audit, price calculators and stats ask for the permission of a screen that calls them (#2742 sweep):
    Productos, /ultimos-cambios, /test-stats-dinamicos. The test roles get them; cost visibility is unchanged."""
    for rol in (rol_ventas, rol_admin):
        for codigo in ("productos.ver", "productos.ver_tienda", "productos.ver_auditoria", "admin.sincronizar"):
            grant_permiso(rol, codigo)


pytestmark = pytest.mark.usefixtures("costo_si_lista")

BANEADO = 7
STOCK = {1: 5, 2: 5, 3: 5, 4: 5, 5: 0, 6: 5, BANEADO: 5}
# (item_id, variant_id, promotional_price, activo)
TN_ROWS = (
    (1, 11, 900.0, True),
    (1, 12, 800.0, True),
    (2, 21, None, True),
    (3, 31, 0.0, True),
    (6, 61, 700.0, False),
    (BANEADO, 71, None, True),
)
# None = no Tienda Nube filter: the whole catalog the list shows.
ESPERADO = {
    None: {1, 2, 3, 4, 5, 6},
    "con_descuento": {1},
    "sin_descuento": {2, 3},
    "no_publicado": {4, 6},
}
FLAGS = list(ESPERADO)
N_MASIVO = 9.0


@pytest.fixture()
def catalogo(db):
    _guard_incompatible_raw_sql(db)
    for item_id, stock in STOCK.items():
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"TNF{item_id}",
                descripcion=f"Producto {item_id}",
                marca="MARCA",
                activo=True,
                stock=stock,
                costo=100.0,
                moneda_costo="ARS",
                iva=21.0,
                envio=0.0,
            )
        )
    db.flush()
    for item_id in STOCK:
        db.add(
            ProductoPricing(
                item_id=item_id,
                precio_lista_ml=1000.0,
                participa_web_transferencia=True,
                precio_web_transferencia=1200.0,
                porcentaje_markup_web=2.0,  # the run sets N_MASIVO: a product left at 2 was not touched
                descuento_tiendanube=None,
            )
        )
    for item_id, variant_id, promo, activo in TN_ROWS:
        db.add(
            TiendaNubeProducto(
                product_id=item_id * 100,
                variant_id=variant_id,
                item_id=item_id,
                price=1000.0,
                promotional_price=promo,
                activo=activo,
            )
        )
    db.add(ProductoBanlist(item_id=BANEADO, activo=True))
    db.add(ProductoBanlist(item_id=5, activo=False))  # an inactive ban hides nothing
    db.add(TipoCambio(fecha=date.today(), moneda="USD", compra=1000.0, venta=1000.0))
    user = _seed_user(db)
    db.commit()
    return user


def _listados(client, auth_headers, flag: Optional[str]) -> list[int]:
    params = {"page": 1, "page_size": 50, **({f"tn_{flag}": "true"} if flag else {})}
    response = client.get("/api/productos/tienda", params=params, headers=auth_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    ids = [p["item_id"] for p in body["productos"]]
    assert body["total"] == len(ids)
    return ids


def _tocados(db) -> set[int]:
    db.expire_all()
    return {p.item_id for p in db.query(ProductoPricing).filter(ProductoPricing.porcentaje_markup_web == N_MASIVO)}


def _calcular(db, user, filtros, item_ids=None):
    request = SimpleNamespace(
        filtros=filtros, item_ids=item_ids, porcentaje_con_precio=N_MASIVO, porcentaje_sin_precio=N_MASIVO
    )
    return calcular_web_masivo(request=request, db=db, current_user=user)


@pytest.mark.parametrize("flag", FLAGS)
def test_the_list_shows_each_product_once(client, auth_headers, catalogo, flag):
    ids = _listados(client, auth_headers, flag)

    assert sorted(ids) == sorted(ESPERADO[flag])


@pytest.mark.parametrize("flag", FLAGS)
def test_the_stats_count_what_the_list_shows(client, auth_headers, catalogo, flag):
    params = {f"tn_{flag}": "true"} if flag else {}
    response = client.get("/api/stats-dinamicos", params=params, headers=auth_headers)
    assert response.status_code == 200, response.text

    assert response.json()["total_productos"] == len(ESPERADO[flag])


@pytest.mark.parametrize("flag", FLAGS)
def test_calcular_web_masivo_recalculates_only_what_the_list_shows(client, auth_headers, db, catalogo, flag):
    listados = set(_listados(client, auth_headers, flag))

    result = _calcular(db, catalogo, {f"tiendanube_{flag}": True} if flag else {})

    assert _tocados(db) == listados == ESPERADO[flag]
    assert result["procesados"] == len(ESPERADO[flag])


def test_an_explicit_set_is_still_exactly_that_set_even_banlisted(db, catalogo):
    result = _calcular(db, catalogo, None, item_ids=[BANEADO, 2])

    assert _tocados(db) == {BANEADO, 2}
    assert result["procesados"] == 2


_EXPORTS = [
    pytest.param(_call_vista_actual, id="exportar-vista-actual"),
    pytest.param(_call_clasica, id="exportar-clasica"),
    pytest.param(_call_web_transferencia, id="exportar-web-transferencia"),
]


@pytest.mark.parametrize("caller", _EXPORTS)
@pytest.mark.parametrize("flag", FLAGS)
def test_the_export_holds_the_rows_the_list_shows(client, auth_headers, db, catalogo, caller, flag):
    listados = {f"TNF{i}" for i in _listados(client, auth_headers, flag)}

    response = caller(db, **({f"tiendanube_{flag}": True} if flag else {}))

    assert _codigos_in_workbook(_response_bytes(response), 1) == listados == {f"TNF{i}" for i in ESPERADO[flag]}


@pytest.mark.parametrize("caller", _EXPORTS)
def test_an_export_of_an_explicit_set_is_still_exactly_that_set(db, catalogo, caller):
    response = caller(db, body=SimpleNamespace(item_ids=[BANEADO, 2]))

    assert _codigos_in_workbook(_response_bytes(response), 1) == {f"TNF{BANEADO}", "TNF2"}
