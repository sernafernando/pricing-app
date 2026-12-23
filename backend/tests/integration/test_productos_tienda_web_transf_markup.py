"""The Web Transf. markup on the Tienda listing (`GET /api/productos/tienda`) is live, from the same inputs as its
"c/ SO" line: the stored price, `limpio_web_transferencia` at today's constants and costo SI in pesos at today's rate.

Audit (handoffs/tienda-sell-out-auditoria.md, Web Transf.): the stored `markup_web_real` does not follow a rate or
costo SI change, so the Bangho A80 showed "13,52 %" over "c/ SO 10,98 %" (less with sell out, impossible). Stored
prices and markups are never written by the listing.

Hand-computed with the default constants (VAT 21%, Tienda Nube commission 1%, varios 6.5%): web price 150000 with VAT
-> 150000 / 1.21 = 123966.94, less 1500 (1% of the price with VAT) and 8057.85 (6.5% of 123966.94) = 114409.09.
- list cost USD 100 at 1000 -> 100000: (114409.09 - 100000) / 100000 = 14.41%.
- the same at 1100 -> 110000: (114409.09 - 110000) / 110000 = 4.01%.
- with a sell out of 5000 per unit at 1000: (114409.09 + 5000 - 100000) / 100000 = 19.41%. Invented data.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.models.producto import ProductoERP, ProductoPricing
from app.models.tipo_cambio import TipoCambio
from app.schemas.sell_in_out_producto import SellOutProducto
from app.services.productos_sell_in_out import SellInOutBatch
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

USD_ITEM = 9811
PRECIO_WEB = 150_000.0
MARKUP_GUARDADO = 99.99  # stale on purpose: the listing must never show it


# Sort / filter / stat card: stored vs live disagree in sign and order on purpose. Same web price 150000 (net
# 114409.09); live = (114409.09 - cost) / cost:
# - NEGATIVO: USD 120 -> 120000, live -4.66%, stored +50.
# - NEGATIVO_2: USD 130 -> 130000, live -11.99%, stored +5.
# - POSITIVO: ARS 50000, live +128.82%, stored -10.
NEGATIVO, NEGATIVO_2, POSITIVO = 9812, 9814, 9813
CATALOGO = (
    (USD_ITEM, 100.0, "USD", MARKUP_GUARDADO),
    (NEGATIVO, 120.0, "USD", 50.0),
    (NEGATIVO_2, 130.0, "USD", 5.0),
    (POSITIVO, 50_000.0, "ARS", -10.0),
)


@pytest.fixture()
def catalogo(db):
    _guard_incompatible_raw_sql(db)
    for item_id, costo, moneda, guardado in CATALOGO:
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"TWTM-{item_id}",
                descripcion="Producto",
                marca="MARCA",
                costo=costo,
                moneda_costo=moneda,
                iva=21.0,
                activo=True,
                envio=0.0,
            )
        )
    db.flush()
    for item_id, _, _, guardado in CATALOGO:
        db.add(
            ProductoPricing(
                item_id=item_id,
                participa_web_transferencia=True,
                precio_web_transferencia=PRECIO_WEB,
                markup_web_real=guardado,
            )
        )
    db.add(TipoCambio(fecha=date.today(), moneda="USD", compra=1000.0, venta=1000.0))
    db.commit()


def _listar(client, auth_headers, **params) -> list:
    response = client.get("/api/productos/tienda", params={"page": 1, "page_size": 10, **params}, headers=auth_headers)
    assert response.status_code == 200, response.text
    return response.json()["productos"]


def _producto(client, auth_headers) -> dict:
    response = client.get("/api/productos/tienda?page=1&page_size=10", headers=auth_headers)
    assert response.status_code == 200, response.text
    return {p["item_id"]: p for p in response.json()["productos"]}[USD_ITEM]


def test_the_web_transf_markup_is_live_not_the_stored_one(client, auth_headers, catalogo):
    assert _producto(client, auth_headers)["markup_web_real"] == pytest.approx(14.41, abs=0.005)


def test_the_web_transf_markup_follows_a_rate_change(client, auth_headers, db, catalogo):
    assert _producto(client, auth_headers)["markup_web_real"] == pytest.approx(14.41, abs=0.005)

    tc = db.query(TipoCambio).filter(TipoCambio.moneda == "USD").one()
    tc.compra = tc.venta = 1100.0
    db.commit()

    assert _producto(client, auth_headers)["markup_web_real"] == pytest.approx(4.01, abs=0.005)


def test_the_listing_never_writes_the_stored_web_price_or_markup(client, auth_headers, db, catalogo):
    _producto(client, auth_headers)

    db.expire_all()
    pricing = db.query(ProductoPricing).filter(ProductoPricing.item_id == USD_ITEM).one()
    assert (float(pricing.precio_web_transferencia), float(pricing.markup_web_real)) == (PRECIO_WEB, MARKUP_GUARDADO)


def test_with_sell_out_the_c_so_line_is_never_below_the_markup(client, auth_headers, monkeypatch, catalogo):
    def _sell_out(self, item_id, campanas, iva, base):
        return SellOutProducto(monto_unit=5000.0, campana_ids=[1])

    monkeypatch.setattr(SellInOutBatch, "_sell_out", _sell_out)

    producto = _producto(client, auth_headers)
    markup = producto["markup_web_real"]
    con_so = producto["sell_in_out"]["markups_sell_in_out"]["web_transf"]

    assert markup == pytest.approx(14.41, abs=0.005)
    assert con_so == pytest.approx(19.41, abs=0.005)
    assert con_so >= markup
    # The same net and cost: the gap is exactly the sell out over the cost (5000 / 100000).
    assert con_so - markup == pytest.approx(5.0, abs=0.011)


def test_sorting_by_web_transf_follows_the_live_markup_on_screen(client, auth_headers, catalogo):
    asc = _listar(client, auth_headers, orden_campos="web_transf", orden_direcciones="asc")
    desc = _listar(client, auth_headers, orden_campos="web_transf", orden_direcciones="desc")

    assert [p["item_id"] for p in asc] == [NEGATIVO_2, NEGATIVO, USD_ITEM, POSITIVO]
    assert [p["item_id"] for p in desc] == [POSITIVO, USD_ITEM, NEGATIVO, NEGATIVO_2]
    markups = [p["markup_web_real"] for p in asc]
    assert markups == sorted(markups)


def test_sorting_by_web_transf_and_a_derived_price_together_shares_one_costo_si_join(client, auth_headers, catalogo):
    productos = _listar(client, auth_headers, orden_campos="precio_gremio,web_transf", orden_direcciones="asc,asc")

    assert sorted(p["item_id"] for p in productos) == sorted(i for i, *_ in CATALOGO)


def test_the_web_transf_markup_filter_reads_the_live_markup(client, auth_headers, catalogo):
    negativos = _listar(client, auth_headers, markup_web_transf_positivo="false")
    positivos = _listar(client, auth_headers, markup_web_transf_positivo="true")

    assert sorted(p["item_id"] for p in negativos) == [NEGATIVO, NEGATIVO_2]
    assert all(p["markup_web_real"] < 0 for p in negativos)
    assert sorted(p["item_id"] for p in positivos) == [USD_ITEM, POSITIVO]


def _stats(client, auth_headers, **params) -> dict:
    response = client.get("/api/stats-dinamicos", params=params, headers=auth_headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_tiendas_stat_card_counts_the_live_negative_web_markups(client, auth_headers, catalogo):
    assert _stats(client, auth_headers, markup_web_vivo="true")["markup_negativo_web"] == 2
    assert (
        _stats(client, auth_headers, markup_web_vivo="true", markup_web_transf_positivo="false")["total_productos"] == 2
    )


def test_without_the_flag_the_stats_keep_reading_the_stored_markup(client, auth_headers, catalogo):
    # Productos (no flag) is unchanged: it shows the stored markup, so its card counts the stored one.
    assert _stats(client, auth_headers)["markup_negativo_web"] == 1
    assert _stats(client, auth_headers, markup_web_transf_positivo="false")["total_productos"] == 1
