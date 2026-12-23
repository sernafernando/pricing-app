"""Saving a price of a product with no VAT (owner 23/12: "must not answer 500: a clear message, nothing half-saved").

Every net price divides by the VAT, so without it there is no markup, no cuota and no commission to compute. The save
endpoints answered 500 (TypeError). They now refuse with one text the screens show, before anything is written.
Isolated SQLite test DB with the costo SI 'lista' stand-in; invented data."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from app.models.auditoria_precio import AuditoriaPrecio
from app.models.comision_versionada import ComisionBase, ComisionVersion
from app.models.producto import HistorialPrecio, ProductoERP, ProductoPricing
from app.models.producto_precio_origen import ProductoPrecioOrigen
from app.services.pricing_calculator import SIN_IVA_ERROR
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)

pytestmark = pytest.mark.usefixtures("costo_si_lista")

SIN_IVA, NUEVO, CON_IVA = 7301, 7302, 7303
CLASICA = 200_000.0


@pytest.fixture()
def cliente(client, db, admin_auth_headers, rol_admin, grant_permiso):
    for codigo in (
        "productos.editar_precio_clasica",
        "productos.editar_precio_cuotas",
        "productos.aplicar_markup_masivo",
        "productos.calcular_pvp_masivo",
        "productos.ver",
    ):
        grant_permiso(rol_admin, codigo)
    version = ComisionVersion(nombre="t", fecha_desde=date(2020, 1, 1), activo=True)
    db.add(version)
    db.flush()
    db.add(ComisionBase(version_id=version.id, grupo_id=1, comision_base=15.0))
    for item_id in (SIN_IVA, NUEVO, CON_IVA):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"V{item_id}",
                descripcion="Mouse",
                marca="MarcaV",
                subcategoria_id=1,
                costo=100_000.0,
                moneda_costo="ARS",
                iva=21.0,
                envio=0.0,
                activo=True,
            )
        )
    db.flush()
    for item_id in (SIN_IVA, CON_IVA):
        db.add(
            ProductoPricing(
                item_id=item_id,
                precio_lista_ml=CLASICA,
                precio_6_cuotas=230_000,
                precio_pvp=250_000,
                markup_calculado=9,
            )
        )
    # The model defaults a missing VAT to 21: only an update leaves it empty, as the ERP sync does.
    db.query(ProductoERP).filter(ProductoERP.item_id.in_([SIN_IVA, NUEVO])).update({"iva": None})
    db.commit()
    client.headers.update(admin_auth_headers)
    return client


def _todo(db) -> list[Any]:
    """Every row a price save writes."""
    db.expire_all()
    return [
        [
            tuple(getattr(fila, c.name) for c in modelo.__table__.columns)
            for fila in db.query(modelo).order_by(modelo.id).all()
        ]
        for modelo in (ProductoPricing, HistorialPrecio, AuditoriaPrecio, ProductoPrecioOrigen)
    ]


def _mensaje(response) -> str:
    return response.json()["error"]["message"]


def _rapido(item_id: int, **extra: Any) -> tuple[str, dict]:
    return "/api/precios/set-rapido", {"params": {"item_id": item_id, "precio": 210_000, **extra}}


def _cuota(item_id: int, tipo: str) -> tuple[str, dict]:
    return "/api/precios/set-cuota", {"params": {"item_id": item_id, "tipo_cuota": tipo, "precio": 210_000}}


GUARDADOS = [
    pytest.param(*_rapido(SIN_IVA), id="rapido"),
    pytest.param(*_rapido(NUEVO), id="rapido-primera"),
    pytest.param(*_rapido(SIN_IVA, recalcular_cuotas="false"), id="rapido-sin-cuotas"),
    pytest.param(*_rapido(SIN_IVA, lista_tipo="pvp"), id="rapido-pvp"),
    pytest.param("/api/precios/set", {"json": {"item_id": SIN_IVA, "precio_lista_ml": 210_000}}, id="modal"),
    pytest.param("/api/precios/set", {"json": {"item_id": NUEVO, "precio_lista_ml": 210_000}}, id="modal-primera"),
    pytest.param(*_cuota(SIN_IVA, "clasica"), id="cuota-clasica"),
    pytest.param(*_cuota(SIN_IVA, "6"), id="cuota-6"),
    pytest.param("/api/precios/recalcular-cuotas", {"params": {"item_id": SIN_IVA}}, id="recalcular-cuotas"),
]


@pytest.mark.parametrize(("path", "kwargs"), GUARDADOS)
def test_a_save_without_vat_is_refused_with_a_clear_text_and_writes_nothing(cliente, db, path, kwargs):
    before = _todo(db)
    response = cliente.post(path, **kwargs)
    assert response.status_code == 400, response.text
    assert _mensaje(response) == SIN_IVA_ERROR and "IVA" in SIN_IVA_ERROR
    assert _todo(db) == before


def test_the_bulk_markup_refuses_only_the_product_without_vat(cliente, db):
    body = {"markup_objetivo": 20, "item_ids": [SIN_IVA, CON_IVA]}
    response = cliente.post("/api/precios/aplicar-markup-masivo", json=body)
    assert response.status_code == 200, response.text
    sin, con = response.json()["resultados"]
    assert (sin["ok"], sin["error"], con["ok"]) == (False, SIN_IVA_ERROR, True)
    db.expire_all()
    fila = db.query(ProductoPricing).filter_by(item_id=SIN_IVA).one()
    assert float(fila.precio_lista_ml) == CLASICA and float(fila.precio_6_cuotas) == 230_000


@pytest.mark.parametrize(
    ("metodo", "path", "kwargs"),
    [
        ("GET", "/api/precios/calcular-markup", {"params": {"item_id": SIN_IVA, "precio": 210_000}}),
        ("GET", "/api/precios/variantes-envio", {"params": {"item_id": SIN_IVA, "precio": 210_000}}),
        (
            "POST",
            "/api/precios/calcular-por-markup",
            {"json": {"item_id": SIN_IVA, "pricelist_id": 4, "markup_objetivo": 20}},
        ),
        (
            "POST",
            "/api/precios/calcular-por-precio",
            {"json": {"item_id": SIN_IVA, "pricelist_id": 4, "precio_manual": 210_000}},
        ),
        ("POST", "/api/precios/calcular-completo", {"json": {"item_id": SIN_IVA, "markup_objetivo": 20}}),
    ],
)
def test_the_previews_the_screens_ask_before_saving_say_the_same(cliente, metodo, path, kwargs):
    response = cliente.request(metodo, path, **kwargs)
    assert response.status_code == 400, response.text
    assert _mensaje(response) == SIN_IVA_ERROR


def test_a_price_of_a_product_without_vat_can_still_be_cleared(cliente, db):
    response = cliente.post("/api/precios/set-rapido", params={"item_id": SIN_IVA, "precio": 0})
    assert response.status_code == 200, response.text
    db.expire_all()
    assert db.query(ProductoPricing).filter_by(item_id=SIN_IVA).one().precio_lista_ml is None


def test_a_product_with_vat_saves_as_before(cliente, db):
    path, kwargs = _rapido(CON_IVA)
    response = cliente.post(path, **kwargs)
    assert response.status_code == 200, response.text
    db.expire_all()
    assert float(db.query(ProductoPricing).filter_by(item_id=CON_IVA).one().precio_lista_ml) == 210_000


def test_without_vat_nor_cost_the_save_is_refused_too(cliente, db):
    """The formula divides by the VAT before it looks at the cost: this was a 500 as well, never a saved price."""
    db.query(ProductoERP).filter_by(item_id=SIN_IVA).update({"costo": None})
    db.commit()
    before = _todo(db)
    path, kwargs = _rapido(SIN_IVA)
    response = cliente.post(path, **kwargs)
    assert (response.status_code, _mensaje(response)) == (400, SIN_IVA_ERROR)
    assert _todo(db) == before


def test_the_bulk_pvp_skips_the_product_without_vat_and_prices_the_others(cliente, db):
    body = {"markup_pvp_clasica": 20, "adicional_cuotas": 4, "item_ids": [SIN_IVA, NUEVO, CON_IVA]}
    response = cliente.post("/api/productos/calcular-pvp-masivo", json=body)
    assert response.status_code == 200, response.text
    db.expire_all()
    pvp = {fila.item_id: float(fila.precio_pvp) for fila in db.query(ProductoPricing).all()}
    assert set(pvp) == {SIN_IVA, CON_IVA}  # no empty row for the product that had none
    assert pvp[SIN_IVA] == 250_000 and pvp[CON_IVA] != 250_000


@pytest.mark.parametrize("lista_tipo", ["web", "pvp"])
def test_the_bulk_cuotas_leave_the_product_without_vat_as_it_was_and_count_it(cliente, db, caplog, lista_tipo):
    body = {"lista_tipo": lista_tipo, "item_ids": [SIN_IVA, CON_IVA]}
    response = cliente.post("/api/productos/recalcular-cuotas-masivo", json=body)
    assert response.status_code == 200, response.text
    assert (response.json()["procesados"], response.json()["errores"]) == (1, 1)
    assert f"item {SIN_IVA} skipped: sin_iva" in caplog.text
    db.expire_all()
    fila = db.query(ProductoPricing).filter_by(item_id=SIN_IVA).one()
    assert float(fila.precio_6_cuotas) == 230_000 and fila.precio_pvp_6_cuotas is None
