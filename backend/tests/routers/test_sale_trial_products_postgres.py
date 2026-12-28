"""The trial products in the entry of ventas por fuera (odoo-roadmap J, part 3): who may choose them, their own price and
cost, never beside a real one, and how they go to Odoo and to a label. Invented data."""

from __future__ import annotations

from contextlib import nullcontext

import pytest
from app.core.config import settings
from app.models.odoo_producto import OdooProducto
from app.models.producto import ProductoERP
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.models.usuario import Usuario
from app.models.venta_pedido import PRODUCCION, VentaPedido
from app.scripts import odoo_trial_products
from app.services import trial_products, ventas_fuera_motivos
from app.services.ventas_fuera_pdf.ventas import ENVIOS
from app.services.ventas_fuera_pedidos import LIMITE
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.routers._pg_app import engine  # noqa: F401
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401
    CABLE,
    PERMISO,
    URL,
    VER_MARKUP,
    _calcular,
    _guardar,
    _linea,
    _mensaje,
    _pedido,
    client,
    db,
    usuario,
)

pytestmark = pytest.mark.postgres

SCREEN, MOUSE, RETIRED = FIRST_TRIAL_ITEM, FIRST_TRIAL_ITEM + 1, FIRST_TRIAL_ITEM + 2
MIXED = "no van en la misma venta"
NOT_ALLOWED = "no tenés permiso"


@pytest.fixture(autouse=True)
def products(db: Session, usuario: Usuario) -> None:  # noqa: F811
    for item_id, code, name, vat, units in (
        (SCREEN, "PRUEBA-SERIE", "Monitor de prueba", "21", 10),
        (MOUSE, "PRUEBA-SINSERIE", "Mouse de prueba", "10.5", 50),
        (RETIRED, "PRUEBA-VIEJO", "Monitor viejo de prueba", "21", 1),
    ):
        db.add(
            TrialProduct(
                item_id=item_id,
                code=code,
                name=name,
                ean=f"29{item_id:011d}",
                vat=vat,
                cost=100000,
                price=130000,
                units=units,
                needs_serial=item_id == SCREEN,
                active=item_id != RETIRED,
            )
        )
    db.flush()
    usuario._permisos_cache = {PERMISO, trial_products.PERMISSION}


def _search(client: TestClient, query: str) -> list[dict]:  # noqa: F811
    r = client.get(f"{URL}/productos", params={"q": query})
    assert r.status_code == 200, r.text
    return r.json()


def test_they_are_found_with_their_own_price_and_marked(client, usuario) -> None:  # noqa: F811
    (screen,) = _search(client, "prueba-serie")
    assert screen == {
        "item_id": SCREEN,
        "codigo": "PRUEBA-SERIE",
        "descripcion": "Monitor de prueba",
        "marca": None,
        "iva": "21.00",
        "precio_gremio": "130000.00",
        "precio_sugerido": None,
        "precio_gremio_con_iva": "157300.00",
        "precio_sugerido_con_iva": None,
        "markup_gremio": None,
        "markup_sugerido": None,
        "motivo": None,
        "trial": True,
    }
    assert [p["item_id"] for p in _search(client, f"29{MOUSE:011d}")] == [MOUSE]  # its EAN
    assert [(p["item_id"], p["trial"]) for p in _search(client, "cable")] == [(CABLE, False)]
    usuario._permisos_cache |= {VER_MARKUP}
    assert _search(client, "prueba-serie")[0]["markup_gremio"] == "30.00"


def test_a_full_page_of_real_ones_does_not_hide_them(client, db) -> None:  # noqa: F811
    for n in range(LIMITE + 5):
        db.add(
            ProductoERP(item_id=8000 + n, codigo=f"M{n}", descripcion=f"Monitor demo {n:02d}", iva=21.0, activo=True)
        )
    db.flush()
    found = _search(client, "monitor")
    assert [p["item_id"] for p in found if p["trial"]] == [SCREEN]
    assert (len(found), found[0]["codigo"], found[-1]["codigo"]) == (LIMITE, "M0", "PRUEBA-SERIE")


def test_without_the_permission_they_are_not_offered_nor_accepted(client, db, usuario) -> None:  # noqa: F811
    saved = _guardar(client, lineas=[_linea("130000", item_id=SCREEN)])
    usuario._permisos_cache = {PERMISO}
    assert _search(client, "prueba") == []
    new = client.post(URL, json=_pedido(lineas=[_linea("130000", item_id=SCREEN)], total="157300.00"))
    assert new.status_code == 422 and NOT_ALLOWED in _mensaje(new)
    prices = client.post(f"{URL}/calcular", json={"lineas": [_linea("1", item_id=SCREEN)]})
    assert prices.status_code == 422 and NOT_ALLOWED in _mensaje(prices)
    # A sale somebody else entered is still read, and says why its product cannot be kept.
    assert client.get(f"{URL}/{saved['id']}").json()["lineas"][0]["codigo"] == "PRUEBA-SERIE"
    (chosen,) = client.get(f"{URL}/productos/elegidos", params={"item_id": SCREEN}).json()
    assert chosen["trial"] and NOT_ALLOWED in chosen["motivo"]
    db.query(OdooProducto).filter(OdooProducto.pricing_item_id == MOUSE).delete()
    assert client.post(f"{URL}/odoo", json={"item_ids": [MOUSE]}).status_code == 202
    assert db.get(OdooProducto, MOUSE) is None


def test_a_sale_of_them_keeps_their_price_cost_and_code(client, db) -> None:  # noqa: F811
    saved = _guardar(client, lineas=[_linea("130000", item_id=SCREEN, cantidad=2), _linea("50", item_id=MOUSE)])
    assert [ln["codigo"] for ln in saved["lineas"]] == ["PRUEBA-SERIE", "PRUEBA-SINSERIE"]
    assert saved["neto"] == "260050.00"
    line = db.get(VentaPedido, saved["id"]).lineas[0]
    assert (line.descripcion, line.iva, line.unit_cost, line.unit_cost_rate) == ("Monitor de prueba", 21, 100000, None)
    # It is not one of GBP's: its number is not kept as if it were.
    assert db.get(OdooProducto, SCREEN).gbp_item_id is None


def test_they_are_never_beside_a_real_one_but_for_the_shipping(client, db) -> None:  # noqa: F811
    lines = [_linea("130000", item_id=SCREEN), _linea("100", item_id=CABLE)]
    for path, body in ((f"{URL}/calcular", {"lineas": lines}), (URL, _pedido(lineas=lines, total="157421.00"))):
        r = client.post(path, json=body)
        assert r.status_code == 422 and MIXED in _mensaje(r)
    # The other one, 460, only comes in with its shipment: `test_sale_shipping_charge_postgres`.
    db.add(ProductoERP(item_id=ENVIOS[1], codigo="ENVIO", descripcion="Envío demo", iva=21.0, activo=True))
    db.flush()
    with_shipping = [_linea("130000", item_id=SCREEN), _linea("8000", item_id=ENVIOS[1])]
    assert _guardar(client, lineas=with_shipping)["neto"] == "138000.00"


def test_one_that_was_retired_cannot_be_chosen(client) -> None:  # noqa: F811
    assert _search(client, "viejo") == []
    r = client.post(f"{URL}/calcular", json={"lineas": [_linea("1", item_id=RETIRED)]})
    assert r.status_code == 422 and "dado de baja" in _mensaje(r)


def test_what_stops_their_invoice_is_told_before_asking_for_it(client, db, monkeypatch) -> None:  # noqa: F811
    saved = _guardar(client, lineas=[_linea("130000", item_id=SCREEN)])
    db.get(OdooProducto, SCREEN).odoo_product_id = db.get(OdooProducto, SCREEN).odoo_template_id = 77
    db.flush()
    sale = db.get(VentaPedido, saved["id"])

    def about_it() -> list[str]:
        return [m.texto for m in ventas_fuera_motivos.motivos(db, sale, None) if m.item_id == SCREEN]

    assert about_it() == []
    monkeypatch.setattr(settings, "ODOO_ARCA_AMBIENTE", PRODUCCION)
    assert about_it() == ["Monitor de prueba: Es un producto de prueba: no se puede facturar de verdad"]


def test_the_label_of_its_shipment_has_their_codes(client, db) -> None:  # noqa: F811
    from app.api.endpoints.etiquetas_enrichment import sale_skus

    saved = _guardar(client, lineas=[_linea("1", item_id=SCREEN, cantidad=2), _linea("1", item_id=MOUSE)])
    assert sale_skus(db, saved["id"]) == (3, "PRUEBA-SERIE - PRUEBA-SINSERIE")


def test_the_script_turns_their_pass_to_odoo_on_and_off(db, monkeypatch, capsys) -> None:  # noqa: F811
    monkeypatch.setattr(odoo_trial_products, "get_background_db", lambda: nullcontext(db))
    for arguments, on in (([], False), (["--encender"], True), ([], True), (["--apagar"], False)):
        assert odoo_trial_products.main(arguments) == 0
        assert ("ENCENDIDO" if on else "APAGADO") in capsys.readouterr().out
        assert trial_products.goes_to_odoo(db) is on
