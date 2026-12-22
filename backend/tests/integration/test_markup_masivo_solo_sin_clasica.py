"""`solo_sin_clasica` on POST /precios/aplicar-markup-masivo (MCP first Clásica load, GO (2)): the server itself
refuses to overwrite a product that already has a Clásica price, so no race between the MCP plan's live check and
the write can replace one. Without the flag the endpoint keeps overwriting, as the app's bulk action does.

The heavy pricing inputs (commissions, shipping, markup formula, the shared recompute) are fixed doubles: only the
guard and the written price/history are under test. Invented data: product 2101/2102, ARS cost 1000."""

from unittest.mock import patch

import pytest

from app.models.permiso import Permiso, RolPermisoBase
from app.models.producto import HistorialPrecio, ProductoERP, ProductoPricing, TipoMoneda
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)

pytestmark = [pytest.mark.usefixtures("costo_si_lista")]

URL = "/api/precios/aplicar-markup-masivo"


@pytest.fixture(autouse=True)
def _grant(db, rol_ventas):
    permiso = Permiso(
        codigo="productos.aplicar_markup_masivo", nombre="x", descripcion="", categoria="productos", orden=999
    )
    db.add(permiso)
    db.flush()
    db.add(RolPermisoBase(rol_id=rol_ventas.id, permiso_id=permiso.id))
    db.commit()


@pytest.fixture()
def fixed_pricing():
    patches = [
        patch("app.api.endpoints.pricing.calcular_precio_producto", return_value={"precio": 1500.0}),
        patch("app.api.endpoints.pricing.limpio_y_markup", return_value=(1200.0, 30.0)),
        patch("app.api.endpoints.pricing.resolver_costo_envio", return_value=0.0),
        patch("app.api.endpoints.pricing.recalcular_tras_cambio_de_precio"),
    ]
    for p in patches:
        p.start()
    yield
    for p in patches:
        p.stop()


def _producto(db, item_id: int, clasica: float | None) -> None:
    db.add(
        ProductoERP(
            item_id=item_id,
            codigo=f"COD{item_id}",
            descripcion="Producto",
            subcategoria_id=1,
            costo=1000.0,
            moneda_costo=TipoMoneda.ARS,
            iva=21.0,
        )
    )
    db.flush()
    db.add(ProductoPricing(item_id=item_id, precio_lista_ml=clasica))
    db.commit()


def _post(client, headers, item_id: int, **extra):
    body = {"markup_objetivo": 30, "pricelist_id": 4, "recalcular_cuotas": False, "item_ids": [item_id], **extra}
    response = client.post(URL, json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["resultados"][0]


def _clasica(db, item_id: int):
    db.expire_all()
    return db.query(ProductoPricing).filter_by(item_id=item_id).one().precio_lista_ml


def _historial(db, item_id: int) -> int:
    pricing = db.query(ProductoPricing).filter_by(item_id=item_id).one()
    return db.query(HistorialPrecio).filter_by(producto_pricing_id=pricing.id).count()


def test_solo_sin_clasica_refuses_an_existing_clasica(client, auth_headers, db, fixed_pricing):
    _producto(db, 2101, clasica=1300.0)
    result = _post(client, auth_headers, 2101, solo_sin_clasica=True)
    assert result["ok"] is False and "ya tiene precio Clásica" in result["error"]
    assert float(_clasica(db, 2101)) == 1300.0
    assert _historial(db, 2101) == 0


def test_solo_sin_clasica_loads_the_first_clasica_with_history(client, auth_headers, db, fixed_pricing):
    _producto(db, 2102, clasica=None)
    result = _post(client, auth_headers, 2102, solo_sin_clasica=True)
    assert result["ok"] is True and result["precio_nuevo"] == 1500.0
    assert float(_clasica(db, 2102)) == 1500.0
    assert _historial(db, 2102) == 1


def test_without_the_flag_the_bulk_action_still_overwrites(client, auth_headers, db, fixed_pricing):
    _producto(db, 2101, clasica=1300.0)
    result = _post(client, auth_headers, 2101)
    assert result["ok"] is True
    assert float(_clasica(db, 2101)) == 1500.0
