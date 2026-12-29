# ruff: noqa: F811 - the fixtures of other modules are imported by name
"""Ticking the units of a sale before its invoice (odoo-roadmap I, captures 7 to 11), on Postgres. Invented data."""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from contextlib import nullcontext
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.models.combo_componente import ComboComponente
from app.models.configuracion import Configuracion
from app.models.document_message import DocumentMessage
from app.models.odoo_cliente import OdooCliente
from app.models.producto import ProductoERP
from app.models.sale_unit import SaleUnit
from app.models.serial_unit import SerialUnit
from app.models.tb_item import TBItem
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct, TrialProductPart
from app.models.usuario import Usuario
from app.models.venta_pedido import FACTURA, VentaDocumento, VentaDocumentoLinea, VentaPedido
from app.scripts import serials_switch
from app.services import sale_units, serial_loading, serial_units, trial_products
from app.services.odoo import on_choice
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.routers._pg_app import engine  # noqa: F401
from tests.routers.test_ventas_fuera_facturas_postgres import (  # noqa: F401
    FACTURAR,
    _emitida,
    _facturar,
    _ver,
    odoo,
    worker,
)
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401
    BETO,
    CABLE,
    CLIENTE,
    MOUSE,
    PERMISO,
    _con_total,
    _guardar,
    _linea,
    _pedido,
    client,
    db,
    usuario,
)
from tests.routers.test_ventas_fuera_pedidos_postgres import URL as SALES
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

URL = "/api/sale-units"
SCREEN, SMALL, CASE, MEMORY, PC, SUPPORT = (FIRST_TRIAL_ITEM + n for n in range(6))
MIGRATION = Path(__file__).parents[2] / "alembic" / "versions" / "20270212_sale_units.py"


@pytest.fixture(autouse=True)
def goods(db: Session, usuario: Usuario) -> None:
    """Turned on. A PC is a case (no serial) and two memories; the cable and the mouse are real ones without serial."""
    for item_id, code, name, needs, units in (
        (SCREEN, "MON", "Monitor demo", True, 10),
        (SMALL, "MOU", "Mouse demo negro", False, 50),
        (CASE, "CASE", "Gabinete demo", False, 10),
        (MEMORY, "MEM", "Memoria demo", True, 10),
        (PC, "PC", "PC demo", False, None),
        (SUPPORT, "SUP", "Servicio demo", False, None),
    ):
        db.add(
            TrialProduct(
                item_id=item_id,
                code=code,
                name=name,
                ean=_ean(item_id),
                vat=21,
                cost=1,
                price=2,
                units=units,
                needs_serial=needs,
            )  # fmt: skip
        )
    db.flush()
    db.add_all(
        [
            TrialProductPart(item_id=PC, part_item_id=CASE, quantity=1),
            TrialProductPart(item_id=PC, part_item_id=MEMORY, quantity=2),
            *(SerialUnit(item_id=SCREEN, serial=f"MON-{n}") for n in range(1, 5)),
            *(SerialUnit(item_id=MEMORY, serial=f"MEM-{n}") for n in range(1, 5)),
            Configuracion(clave=serial_loading.SINCE, valor="2026-12-01"),
        ]
    )
    for item_id in (CABLE, MOUSE):
        db.add(TBItem(comp_id=1, item_id=item_id, item_code=f"C{item_id}", item_desc="x", item_expser=False, cat_id=1))
    db.add(ComboComponente(combo_item_id=1, componente_item_id=2, cantidad=Decimal(1)))
    usuario._permisos_cache = {PERMISO, FACTURAR, trial_products.PERMISSION}
    db.commit()


def _ean(item_id: int) -> str:
    return f"29{item_id:011d}"


def _sale(client: TestClient, *lines: tuple[int, int]) -> int:
    return _guardar(client, lineas=[_linea("100", item_id=item_id, cantidad=n) for item_id, n in lines])["id"]


def _scan(client: TestClient, sale: int, code: str, **more) -> dict:
    r = client.post(f"{URL}/{sale}", json={"code": code, **more})
    assert r.status_code == 200, r.text
    return r.json()


def _says(client: TestClient, sale: int, code: str) -> tuple[str, str, str]:
    answer = _scan(client, sale, code)["answer"]
    return answer["tone"], answer["title"], answer["text"]


def _read(client: TestClient, sale: int) -> dict:
    r = client.get(f"{URL}/{sale}")
    assert r.status_code == 200, r.text
    return r.json()


def _refused(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["message"]


def _reasons(db: Session, sale: int) -> list[str]:
    return sale_units.reasons(db, db.get(VentaPedido, sale))


def test_a_sale_is_ticked_unit_by_unit_and_opened_into_parts(client, db) -> None:
    sale = _sale(client, (SCREEN, 2), (SMALL, 3), (PC, 1), (SUPPORT, 1))
    before = _read(client, sale)
    assert (before["needed"], before["done"], before["missing"]) == (8, 0, "2 monitor, 3 mouse, 1 gabinete y 2 memoria")
    assert [line["kind"] for line in before["lines"]] == ["serial", "ean", "parts", "none"]
    assert _reasons(db, sale) == [
        "Monitor demo: faltan 2 series de 2",
        "Mouse demo negro: faltan pistolear 3 de 3",
        "PC demo: faltan 1 gabinete y 2 memoria",
    ]
    assert _says(client, sale, " mon-1 ") == ("success", "Sumado: Monitor demo", "Serie MON-1. Van 1 de 2.")
    assert _reasons(db, sale)[0] == "Monitor demo: falta 1 serie de 2"
    answer = _scan(client, sale, _ean(SMALL))["answer"]
    assert (answer["title"], answer["text"], answer["item_id"], answer["left"]) == (
        "Es el correcto: Mouse demo negro",
        "Van 1 de 3. Seguí pistoleando, o contá las que quedan:",
        SMALL,
        2,
    )
    r = client.post(f"{URL}/{sale}/count", json={"item_id": SMALL, "quantity": 2})
    assert r.json()["answer"]["text"] == "Van 3 de 3. Está completo."
    for code in ("MON-2", _ean(CASE), "MEM-1", "MEM-2"):
        after = _scan(client, sale, code)["sale"]
    assert (after["done"], after["needed"], after["missing"], after["left_over"]) == (8, 8, "", [])
    assert [[t["serial"] for t in part["serials"]] for part in after["lines"][2]["parts"]] == [[], ["MEM-1", "MEM-2"]]
    assert _reasons(db, sale) == []
    assert sale_units.serials_of(db, sale) == {SCREEN: ["MON-1", "MON-2"], MEMORY: ["MEM-1", "MEM-2"]}
    assert serial_units.stock(db, [SCREEN, MEMORY]) == {SCREEN: 2, MEMORY: 2}


def test_each_wrong_reading_says_what_it_is_and_adds_nothing(client, db) -> None:
    db.add(TrialProduct(item_id=SUPPORT + 1, code="MOW", name="Mouse demo blanco", ean="W1", vat=21, cost=1, price=2))
    db.commit()
    other = _sale(client, (SCREEN, 1))
    _scan(client, other, "MON-4")
    db.add(SaleUnit(item_id=SCREEN, serial_unit_id=db.query(SerialUnit).filter_by(serial="MON-3").one().id))
    db.commit()
    sale = _sale(client, (SCREEN, 1), (SMALL, 1))
    nothing = "Dejá esa caja y buscá la otra. No se sumó nada."
    unknown = "Si la caja es Monitor demo, cargala en «Seriar productos» y volvé a pistolear."
    expected = {
        "MEM-1": ("error", "No es de esta venta: es Memoria demo", nothing),
        _ean(CASE): ("error", "No es de esta venta: es Gabinete demo", nothing),
        "W1": (
            "error",
            "Es otra variante: Mouse demo blanco",
            "Esta venta lleva Mouse demo negro (MOU). Si la caja es la correcta, el EAN está mal cargado: "
            "avisale a quien corrige productos.",
        ),
        "MON-4": (
            "error",
            f"Esa unidad ya está en la venta N° {other}",
            "La serie MON-4 es de Comercio Demo SA. Usá otra caja o sacala de allá primero.",
        ),
        "MON-3": ("error", "Esa unidad ya se vendió", "La serie MON-3 ya salió. Usá otra caja. No se sumó nada."),
        "NOBODY": ("warning", "Esa serie no está cargada en ningún producto", unknown),
        _ean(SCREEN): (
            "warning",
            "Es el producto correcto, falta la serie",
            "Monitor demo lleva serie: pistoleá el otro código de la caja.",
        ),
    }
    assert {code: _says(client, sale, code) for code in expected} == expected
    assert _says(client, sale, "7790000000017")[1] == "Ese código no es de ningún producto"
    assert _read(client, sale)["done"] == 0
    _scan(client, sale, "MON-1")
    assert _says(client, sale, "MON-1") == (
        "warning",
        "Esa serie ya está en esta venta",
        "MON-1 ya cuenta en Monitor demo. Van 1 de 1.",
    )
    assert _says(client, sale, "MON-2") == (
        "error",
        "Ya está el único: Monitor demo",
        "Esta caja sobra. No se sumó nada.",
    )


def test_the_box_of_a_pc_is_not_its_parts(client) -> None:
    sale = _sale(client, (PC, 1))
    assert _says(client, sale, _ean(PC))[1] == "Es el producto correcto: PC demo"
    assert _read(client, sale)["done"] == 0


def test_an_ean_of_two_products_counts_for_the_one_of_the_sale_or_asks(client, db) -> None:
    db.query(ProductoERP).filter(ProductoERP.item_id.in_([CABLE, MOUSE])).update({"codigo": "SAME"})
    db.commit()
    one = _sale(client, (MOUSE, 1))
    assert _says(client, one, "same")[1] == "Es el correcto: Mouse demo"
    both = _sale(client, (MOUSE, 1), (CABLE, 1))
    asked = _scan(client, both, "SAME")
    assert [c["item_id"] for c in asked["answer"]["choices"]] == [CABLE, MOUSE] and asked["sale"]["done"] == 0
    assert _scan(client, both, "SAME", item_id=CABLE)["answer"]["title"] == "Es el correcto: Cable demo"


def test_without_ean_it_is_counted_by_hand_and_written_down(client, db) -> None:
    sale = _sale(client, (SMALL, 5), (SCREEN, 1))
    count = f"{URL}/{sale}/count"
    assert _refused(client.post(count, json={"item_id": SMALL, "quantity": 2}))[0] == 409  # nobody scanned one
    too_many = client.post(count, json={"item_id": SMALL, "quantity": 6, "by_hand": True})
    assert _refused(too_many) == (409, "De Mouse demo negro faltan 5. No se sumó nada.")
    assert "se pistolea una por una" in _refused(client.post(count, json={"item_id": SCREEN, "quantity": 1}))[1]
    assert client.post(count, json={"item_id": SMALL, "quantity": 4, "by_hand": True}).json()["sale"]["done"] == 4
    assert client.delete(f"{URL}/{sale}/products/{SMALL}").json()["sale"]["done"] == 0
    assert client.delete(f"{URL}/{sale}/products/{SMALL}").status_code == 409
    said = [m.body for m in db.query(DocumentMessage).filter_by(document_id=sale).order_by(DocumentMessage.id)]
    assert said[-2:] == [
        "Contó 4 de Mouse demo negro a mano, porque la caja no tiene EAN",
        "Volvió a cero 4 de Mouse demo negro",
    ]


def test_a_serial_taken_out_can_go_in_another_sale(client, db) -> None:
    one, other = _sale(client, (SCREEN, 1)), _sale(client, (SCREEN, 1))
    tick = _scan(client, one, "MON-1")["sale"]["lines"][0]["parts"][0]["serials"][0]["id"]
    assert client.delete(f"{URL}/{other}/units/{tick}").status_code == 409  # it is not of that one
    assert client.delete(f"{URL}/{one}/units/{tick}").json()["sale"]["done"] == 0
    assert serial_units.stock(db, [SCREEN]) == {SCREEN: 4}
    assert _says(client, other, "MON-1")[0] == "success"


def test_what_the_sale_does_not_have_any_more_is_left_over_until_somebody_takes_it_out(client, db) -> None:
    sale = _sale(client, (SCREEN, 2), (SMALL, 1))
    for code in ("MON-1", "MON-2", _ean(SMALL)):
        _scan(client, sale, code)
    body = _pedido(lineas=[_linea("100", item_id=SCREEN)])
    version = client.get(f"{SALES}/{sale}").json()["actualizado_el"]
    r = client.put(f"{SALES}/{sale}", json=_con_total(client, body) | {"actualizado_el": version})
    assert r.status_code == 200, r.text
    after = _read(client, sale)
    assert (after["done"], after["needed"]) == (1, 1)
    extra = [(e["name"], [t["serial"] for t in e["serials"]], e["counted"]) for e in after["left_over"]]
    assert extra == [("Monitor demo", ["MON-2"], 0), ("Mouse demo negro", [], 1)]
    assert _reasons(db, sale) == [
        "Monitor demo: sobra 1 de lo pistoleado",
        "Mouse demo negro: sobra 1 de lo pistoleado",
    ]
    client.delete(f"{URL}/{sale}/units/{after['left_over'][0]['serials'][0]['id']}")
    client.delete(f"{URL}/{sale}/products/{SMALL}")
    assert _reasons(db, sale) == []


def test_the_same_product_in_two_lines_fills_one_and_then_the_other(client) -> None:
    sale = _sale(client, (SCREEN, 1), (SCREEN, 2))
    for code in ("MON-1", "MON-2"):
        after = _scan(client, sale, code)
    assert [len(line["parts"][0]["serials"]) for line in after["sale"]["lines"]] == [1, 1]
    assert after["answer"]["text"] == "Serie MON-2. Van 2 de 3."


def test_the_invoice_waits_for_every_unit_and_then_locks_them(client, db, odoo, worker) -> None:
    db.get(OdooCliente, CLIENTE).marcar_odoo_creado(40)
    db.add(Configuracion(clave=on_choice.SWITCH, valor=on_choice.ON, tipo="string"))
    db.commit()
    sale = _guardar(client, lineas=[_linea("100", item_id=CABLE)])
    seen = _ver(client, sale)
    assert (seen["puede_facturar"], [m["texto"] for m in seen["motivos"]]) == (
        False,
        ["Cable demo: falta pistolear 1 de 1"],
    )
    assert _facturar(client, sale).status_code == 422
    _scan(client, sale["id"], f"c{CABLE}")
    assert _ver(client, sale)["puede_facturar"] is True
    _emitida(client, sale, worker)
    assert _read(client, sale["id"])["can_change"] is False
    for r in (
        client.post(f"{URL}/{sale['id']}", json={"code": "MON-1"}),
        client.delete(f"{URL}/{sale['id']}/products/{CABLE}"),
    ):
        assert _refused(r) == (409, "Esta venta está facturada o facturándose: sus unidades no se cambian")
    assert client.get(URL).json()["sales"] == []


def test_annulling_the_sale_gives_its_units_back(client, db) -> None:
    sale = _sale(client, (SCREEN, 1))
    _scan(client, sale, "MON-1")
    assert client.post(f"{SALES}/{sale}/anular", json={"motivo": "No lo quiere"}).status_code == 200
    assert serial_units.stock(db, [SCREEN]) == {SCREEN: 4}
    assert _refused(client.post(f"{URL}/{sale}", json={"code": "MON-1"})) == (409, "Esta venta está anulada")
    assert _says(client, _sale(client, (SCREEN, 1)), "MON-1")[0] == "success"


def test_off_nothing_is_scanned_and_nothing_stops_an_invoice(client, db) -> None:
    sale = _sale(client, (SCREEN, 1))
    db.query(Configuracion).filter_by(clave=serial_loading.SINCE).delete()
    db.commit()
    assert _read(client, sale)["enabled"] is False
    assert client.get(URL).json() == {"enabled": False, "sales": []}
    assert client.post(f"{URL}/{sale}", json={"code": "MON-1"}).status_code == 404
    assert _reasons(db, sale) == []


@pytest.mark.parametrize("value", ["", "2026-12-01 trial"], ids=["off", "only-trial"])
def test_a_sale_of_real_products_is_the_same_off_and_only_for_the_trial_ones(client, db, value) -> None:
    sale = _sale(client, (CABLE, 1), (MOUSE, 2))
    db.get(Configuracion, serial_loading.SINCE).valor = value
    db.commit()
    shown = _read(client, sale)
    assert (shown["enabled"], shown["lines"], shown["needed"]) == (False, [], 0)
    assert client.get(URL).json()["sales"] == []
    off = (404, "Pistolear las unidades de una venta todavía no está encendido")
    assert _refused(client.post(f"{URL}/{sale}", json={"code": f"C{CABLE}"})) == off
    assert _refused(client.post(f"{URL}/{sale}/count", json={"item_id": CABLE, "quantity": 1, "by_hand": True})) == off
    assert _reasons(db, sale) == []


def test_only_for_the_trial_ones_their_sales_are_ticked(client, db) -> None:
    db.get(Configuracion, serial_loading.SINCE).valor = "2026-12-01 trial"
    db.commit()
    _sale(client, (CABLE, 1))  # a real one
    sale = _sale(client, (SCREEN, 1), (PC, 1))
    assert [one["id"] for one in client.get(URL).json()["sales"]] == [sale]
    assert _reasons(db, sale) == ["Monitor demo: falta 1 serie de 1", "PC demo: faltan 1 gabinete y 2 memoria"]
    for code in ("MON-1", _ean(CASE), "MEM-1", "MEM-2"):
        assert _says(client, sale, code)[0] == "success"
    assert (_reasons(db, sale), _read(client, sale)["enabled"]) == ([], True)


def test_turning_it_off_frees_what_was_ticked_on_sales_without_invoice(client, db, monkeypatch, capsys) -> None:
    draft, invoiced = _sale(client, (SCREEN, 1), (SMALL, 1)), _sale(client, (SCREEN, 1))
    for sale, code in ((draft, "MON-1"), (draft, _ean(SMALL)), (invoiced, "MON-2")):
        _scan(client, sale, code)
    line = VentaDocumentoLinea(renglon=1, item_id=SCREEN, descripcion="Monitor demo", cantidad=1, precio_neto=1, iva=21)
    db.add(
        VentaDocumento(
            pedido_id=invoiced,
            clase=FACTURA,
            lineas=[line],
            receptor_cust_id=CLIENTE,
            receptor_documento_tipo="CUIT",
            receptor_documento="30000000007",
            receptor_condicion_iva="Responsable Inscripto",
            moneda="ARS",
            cotizacion=1,
        )  # fmt: skip
    )
    db.commit()
    monkeypatch.setattr(serials_switch, "get_background_db", lambda: nullcontext(db))
    serials_switch.main(["--apagar"])
    assert "ahora libres: 1." in capsys.readouterr().out
    assert sale_units.serials_of(db, draft) == {}
    assert sale_units.serials_of(db, invoiced) == {SCREEN: ["MON-2"]}


def test_without_the_list_of_parts_nothing_is_guessed(client, db) -> None:
    sale = _sale(client, (CABLE, 1))
    db.query(ComboComponente).delete()
    db.commit()
    assert (_read(client, sale)["problem"], _reasons(db, sale)) == (sale_units.NO_PARTS, [sale_units.NO_PARTS])
    assert client.post(f"{URL}/{sale}", json={"code": f"C{CABLE}"}).status_code == 503


def test_the_depot_scans_and_a_seller_sees_only_their_sales(client, db, usuario) -> None:
    sale = _sale(client, (SCREEN, 2))
    (waiting,) = client.get(URL).json()["sales"]
    assert waiting == {"id": sale, "customer": "Comercio Demo SA", "needed": 2, "done": 0, "missing": "2 monitor"}
    _scan(client, sale, "MON-1")
    usuario._permisos_cache = {serial_loading.PERMISSION}  # the depot: neither the sale nor its prices
    assert _scan(client, sale, "MON-2")["sale"]["done"] == 2
    assert client.get(f"{SALES}/{sale}/envios").status_code == 200
    assert client.get(f"{SALES}/{sale}").status_code == 403
    usuario._permisos_cache, usuario.sm_id = {PERMISO}, BETO
    db.commit()
    assert client.get(f"{URL}/{sale}").status_code == 403
    assert client.post(f"{URL}/{sale}", json={"code": "MON-3"}).status_code == 403
    assert client.get(URL).json()["sales"] == []
    usuario._permisos_cache = {"deposito.recibir_mercaderia"}
    for r in (client.get(URL), client.get(f"{URL}/{sale}"), client.post(f"{URL}/{sale}", json={"code": "x"})):
        assert r.status_code == 403


def test_another_sellers_customer_is_not_told(client, db, usuario) -> None:
    other = _sale(client, (SCREEN, 1))
    _scan(client, other, "MON-1")
    mine = _guardar(client, sm_id=BETO, lineas=[_linea("100", item_id=SCREEN)])["id"]
    usuario.sm_id = BETO
    db.commit()
    assert _says(client, mine, "MON-1")[2] == "Usá otra caja o sacala de allá primero."


def _step(eng: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("sale_units_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with eng.connect() as conn:
        context = MigrationContext.configure(conn)
        with context.begin_transaction(), Operations.context(context):
            getattr(module, step)()


def _shape(eng: Engine) -> dict:
    found = inspect(eng)
    return {
        "columns": {c["name"]: (str(c["type"]), c["nullable"]) for c in found.get_columns("sale_units")},
        "indexes": {i["name"]: (i["column_names"], i["unique"]) for i in found.get_indexes("sale_units")},
        "checks": {c["name"]: c["sqltext"] for c in found.get_check_constraints("sale_units")},
        "keys": {(k["constrained_columns"][0], k["referred_table"]) for k in found.get_foreign_keys("sale_units")},
    }


def test_the_migration_moves_the_sold_trial_serial_and_back(engine: Engine) -> None:
    setup = [
        "CREATE TABLE usuarios (id INT PRIMARY KEY)",
        "CREATE TABLE ventas_pedidos (id INT PRIMARY KEY)",
        "CREATE TABLE serial_units (id SERIAL PRIMARY KEY, item_id INT, serial TEXT, usuario_id INT, created_at TIMESTAMPTZ, removed_at TIMESTAMPTZ)",
        "CREATE TABLE product_serials (id SERIAL PRIMARY KEY, item_id INT, serial TEXT, sold BOOL, created_at TIMESTAMPTZ)",
        "INSERT INTO product_serials (item_id, serial, sold, created_at) VALUES (900000001, 'SOLD', true, '2026-12-28')",
        "INSERT INTO serial_units (item_id, serial, created_at) VALUES (900000001, 'FREE', '2026-12-28')",
        "INSERT INTO ventas_pedidos VALUES (7)",
    ]
    with throwaway_schema("sale_units", [], setup) as eng:
        _step(eng, "upgrade")
        now = _shape(engine)
        del now["columns"]["returned"], now["checks"]["ck_sale_units_returned"]  # 20270213 adds them
        assert _shape(eng) == now
        assert not inspect(eng).has_table("product_serials")
        ticks = "SELECT u.serial, s.sale_id, s.item_id FROM sale_units s JOIN serial_units u ON u.id = s.serial_unit_id ORDER BY 1"
        with eng.begin() as conn:
            assert conn.execute(text(ticks)).all() == [("SOLD", None, 900000001)]
            conn.execute(text("INSERT INTO sale_units (sale_id, item_id, serial_unit_id) VALUES (7, 900000001, 1)"))
        with pytest.raises(IntegrityError), eng.begin() as conn:  # one unit, one live sale
            conn.execute(text("INSERT INTO sale_units (sale_id, item_id, serial_unit_id) VALUES (7, 900000001, 1)"))
        with pytest.raises(RuntimeError, match="would put them in stock again"):
            _step(eng, "downgrade")
        with eng.begin() as conn:
            conn.execute(text("UPDATE sale_units SET removed_at = now() WHERE sale_id = 7"))
        _step(eng, "downgrade")
        with eng.connect() as conn:
            sold = "SELECT serial, sold FROM product_serials ORDER BY 1"
            assert conn.execute(text(sold)).all() == [("SOLD", True)]
            assert conn.execute(text("SELECT serial FROM serial_units")).scalars().all() == ["FREE"]
