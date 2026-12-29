# ruff: noqa: F811 - the fixtures of other modules are imported by name
"""Units GBP has, Prearmados and customer returns in the scanning of a sale (odoo-roadmap I, sections 4 and 5), on
Postgres. Invented data; GBP is a fake that answers as the gbp-parser does."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from decimal import Decimal
from functools import partial
from pathlib import Path

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.models.combo_componente import ComboComponente
from app.models.rma_control_deposito_item import ControlDepoItem
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.odoo_cliente import OdooCliente
from app.models.configuracion import Configuracion
from app.models.operador import Operador
from app.models.prearmado import Prearmado, PrearmadoSerial
from app.models.rma_caso import RmaCaso
from app.models.rma_caso_item import RmaCasoItem
from app.models.rma_seguimiento_opcion import RmaSeguimientoOpcion
from app.models.sale_unit import SaleUnit
from app.models.serial_unit import SerialUnit
from app.models.tb_item import TBItem
from app.models.tb_item_serials import TbItemSerial
from app.models.tb_storage import TbStorage
from app.models.venta_pedido import VentaPedido
from app.services import gbp_serials, sale_units, serial_loading, serial_units
from app.services.control_deposito_service import ControlDepositoService
from app.services.odoo import on_choice
from sqlalchemy import Engine, inspect, text

from tests.routers._pg_app import engine  # noqa: F401
from tests.routers.test_sale_units_postgres import (  # noqa: F401
    SCREEN,
    URL,
    _read,
    _reasons,
    _sale,
    _says,
    _scan,
    goods,
)
from tests.routers.test_ventas_fuera_facturas_postgres import _emitida, _facturar, _ver, odoo, worker  # noqa: F401
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401
    CABLE,
    CLIENTE,
    MOUSE,
    _guardar,
    _linea,
    client,
    db,
    usuario,
)
from tests.routers.test_ventas_fuera_pedidos_postgres import URL as SALES
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

MIGRATION = Path(__file__).parents[2] / "alembic" / "versions" / "20270213_serials_from_gbp.py"
CASE = 7050
NOTHING = [{"Column1": "-9"}]


class FakeGbp:
    def __init__(self) -> None:
        self.records: dict[int, dict] = {}
        self.orders: dict[int, int] = {}
        self.broken: object = None
        self.no_order: list[dict] = NOTHING
        self.asked: list[dict] = []

    def has(self, is_id: int, serial: str, item_id: int = MOUSE, *, free: object = True, stor: int = 1) -> None:
        self.records[is_id] = {
            "comp_id": 1, "is_id": is_id, "item_id": item_id, "is_serial": serial, "is_available": free, "stor_id": stor
        }  # fmt: skip

    def __call__(self, request: httpx.Request) -> httpx.Response:
        asked = dict(request.url.params)
        self.asked.append(asked)
        if isinstance(self.broken, Exception):
            raise self.broken
        if self.broken is not None:
            return httpx.Response(200, json=self.broken)
        if asked["strScriptLabel"] == "scriptSaleOrderSerials":
            order = self.orders.get(int(asked["isID"]))
            return httpx.Response(200, json=[{"soh_id": order}] if order else self.no_order)
        wanted = range(int(asked["isIDfrom"]), int(asked["isIDto"]) + 1)
        return httpx.Response(200, json=[row for i, row in self.records.items() if i in wanted] or NOTHING)


@pytest.fixture()
def gbp(db, goods, monkeypatch) -> Iterator[FakeGbp]:
    """The mouse needs a serial here; the cable is a combo of two of them and a case without serial."""
    fake = FakeGbp()
    monkeypatch.setattr(gbp_serials.httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(fake)))
    db.query(TBItem).filter_by(item_id=MOUSE).update({"item_expser": True})
    db.add(TBItem(comp_id=1, item_id=CASE, item_code="CASE", item_desc="Gabinete real", item_expser=False, cat_id=1))
    for part, quantity in ((MOUSE, 2), (CASE, 1)):
        db.add(ComboComponente(combo_item_id=CABLE, componente_item_id=part, cantidad=Decimal(quantity)))
    db.add(TbStorage(comp_id=1, stor_id=14, stor_desc="R.M.A."))
    db.commit()
    yield fake


def _copy(db, *records: tuple[int, str, int]) -> None:
    """What our copy says: always free, as it is often wrong."""
    for is_id, serial, item_id in records:
        db.add(TbItemSerial(comp_id=1, is_id=is_id, bra_id=1, item_id=item_id, is_serial=serial, is_available=True))
    db.commit()


def test_a_serial_only_gbp_has_goes_in_when_gbp_says_it_is_free(client, db, gbp) -> None:
    _copy(db, (100, "RAT-1", MOUSE))
    gbp.has(100, "RAT-1")
    gbp.has(105, "RAT-2", free="true")  # newer than our copy
    sale = _sale(client, (MOUSE, 2))
    assert _says(client, sale, " rat-1 ") == ("success", "Sumado: Mouse demo", "Serie RAT-1. Van 1 de 2.")
    assert _says(client, sale, "RAT-2")[0] == "success"
    assert _reasons(db, sale) == [] and sale_units.serials_of(db, sale) == {MOUSE: ["RAT-1", "RAT-2"]}
    assert serial_units.stock(db, [MOUSE]) == {MOUSE: 0}  # it is GBP's stock
    before = len(gbp.asked)
    assert _says(client, sale, "RAT-1")[1] == "Esa serie ya está en esta venta"
    other = _sale(client, (MOUSE, 1))
    assert _says(client, other, "RAT-1")[1] == f"Esa unidad ya está en la venta N° {sale}"
    assert len(gbp.asked) == before  # it is ours to say
    tick = _read(client, sale)["lines"][0]["parts"][0]["serials"][0]["id"]
    assert client.delete(f"{URL}/{sale}/units/{tick}").status_code == 200
    assert serial_units.stock(db, [MOUSE]) == {MOUSE: 0}
    gbp.has(100, "RAT-1", free=False)  # and now GBP sold it: it is asked again
    assert _says(client, other, "RAT-1")[1] == "Esa unidad no está libre en GBP"


def test_what_gbp_does_not_let_go_says_why_and_adds_nothing(client, db, gbp) -> None:
    ids = {"SOLD": 1, "ORDERED": 2, "RMA": 3, "NOWHERE": 4, "OTHER": 5, "GONE": 6}
    _copy(db, *((is_id, serial, MOUSE) for serial, is_id in ids.items()))
    gbp.has(1, "SOLD", free="false")
    gbp.has(2, "ORDERED")
    gbp.orders[2] = 888
    gbp.has(3, "RMA", stor=14)
    gbp.has(4, "NOWHERE")
    gbp.records[4]["stor_id"] = None
    gbp.has(5, "OTHER", CASE)
    sale = _sale(client, (MOUSE, 1))
    tail = "Usá otra caja. No se sumó nada."
    assert {code: _says(client, sale, code) for code in ids} == {
        "SOLD": (
            "error",
            "Esa unidad no está libre en GBP",
            f"En GBP la serie SOLD figura como vendida o reservada. {tail}",
        ),
        "ORDERED": (
            "error",
            "Esa unidad ya está en un pedido de GBP",
            f"En GBP la serie ORDERED está en el pedido 888. {tail}",
        ),
        "RMA": (
            "error",
            "Esa unidad no está en un depósito de venta",
            f"En GBP la serie RMA está en el depósito R.M.A. {tail}",
        ),
        "NOWHERE": (
            "error",
            "Esa unidad no está en un depósito de venta",
            f"En GBP la serie NOWHERE no está en ningún depósito. {tail}",
        ),
        "OTHER": (
            "error",
            "No es de esta venta: es Gabinete real",
            f"Esta venta lleva Mouse demo (C{MOUSE}). Dejá esa caja y buscá la otra. No se sumó nada.",
        ),
        "GONE": (
            "warning",
            "Esa serie no está cargada en ningún producto",
            "GBP tampoco la conoce como serie. Si la caja es Mouse demo, cargala en «Seriar productos» y volvé a "
            "pistolear.",
        ),
    }
    assert _read(client, sale)["done"] == 0 and db.query(SerialUnit).filter_by(item_id=MOUSE).count() == 0


@pytest.mark.parametrize(
    "broken",
    [
        httpx.ReadTimeout("slow"),
        {},
        [],  # "none" is -9; this one nobody knows
        [{"error": "x"}],
        [{"raw": "x"}],
        [{"Column1": "-3"}],
        [{"Column1": None}],
        [
            {"comp_id": 1, "is_id": 100, "item_id": MOUSE, "is_serial": "RAT-1", "stor_id": 1}
        ],  # nothing about being free
    ],
)
def test_without_an_answer_of_gbp_nothing_is_guessed(client, db, gbp, broken) -> None:
    _copy(db, (100, "RAT-1", MOUSE))
    gbp.broken = broken
    sale = _sale(client, (MOUSE, 1))
    assert _says(client, sale, "RAT-1") == (
        "warning",
        "GBP no contestó",
        "No se pudo saber si RAT-1 está libre. No se sumó nada. Probá de nuevo en un minuto.",
    )
    assert _read(client, sale)["done"] == 0


def test_an_empty_answer_about_its_order_is_not_that_it_has_none(client, db, gbp) -> None:
    _copy(db, (100, "RAT-1", MOUSE))
    gbp.has(100, "RAT-1")
    gbp.no_order = []
    sale = _sale(client, (MOUSE, 1))
    assert _says(client, sale, "RAT-1")[:2] == ("warning", "GBP no contestó")
    assert _read(client, sale)["done"] == 0


def test_a_record_of_gbp_that_changed_its_shape_says_which_field(client, db, gbp, caplog) -> None:
    _copy(db, (100, "RAT-1", MOUSE))
    gbp.has(100, "RAT-1", free="maybe")
    assert _says(client, _sale(client, (MOUSE, 1)), "RAT-1")[1] == "GBP no contestó"
    assert "is_available" in caplog.text


def test_a_slow_gbp_is_not_waited_for_without_an_end(client, db, gbp, monkeypatch) -> None:
    _copy(db, (100, "RAT-1", MOUSE))
    gbp.has(100, "RAT-1")
    monkeypatch.setattr(gbp_serials, "_LONGEST", 0)
    assert _says(client, _sale(client, (MOUSE, 1)), "RAT-1")[1] == "GBP no contestó"
    assert gbp.asked == []


def test_gbp_is_not_asked_for_what_it_cannot_have(client, db, gbp) -> None:
    trial = _sale(client, (SCREEN, 1))
    assert _says(client, trial, "NOBODY")[1] == "Esa serie no está cargada en ningún producto"
    assert _says(client, trial, "MON-1")[0] == "success"
    assert gbp.asked == []


def _built(db, usuario, code: str = "PRE-2026-7", serials=("RAT-1", "RAT-2"), **more) -> Prearmado:
    rows = [
        PrearmadoSerial(componente_item_id=MOUSE, componente_item_code="M", serial=s, is_id=100 + n, validado=True)
        for n, s in enumerate(serials)
    ]
    rows.append(PrearmadoSerial(componente_item_id=CASE, componente_item_code="C", requiere_serie=False, validado=True))
    built = Prearmado(
        codigo=code, combo_item_id=CABLE, combo_item_code="PC", created_by_user_id=usuario.id, seriales=rows,
        **{"estado": "armado", **more},
    )  # fmt: skip
    db.add(built)
    db.commit()
    return built


def test_one_scan_of_a_prearmado_brings_all_its_parts(client, db, gbp, usuario) -> None:
    _copy(db, (100, "RAT-1", MOUSE), (101, "RAT-2", MOUSE))
    gbp.has(100, "RAT-1")
    gbp.has(101, "RAT-2")
    _built(db, usuario)
    sale, other, loose = _sale(client, (CABLE, 1)), _sale(client, (CABLE, 1)), _sale(client, (MOUSE, 1))
    # A unit that is inside goes with the whole, never alone.
    assert _says(client, loose, "RAT-1") == (
        "error",
        "Esa unidad está en el prearmado PRE-2026-7",
        "La serie RAT-1 está adentro. Para vender ese equipo pistoleá PRE-2026-7; si lo desarmaron, sacala de ahí "
        "primero. No se sumó nada.",
    )
    assert _says(client, sale, "pre-2026-7") == (
        "success",
        "Sumado: Cable demo",
        "PRE-2026-7: quedaron todas sus partes, con 2 series.",
    )
    after = _read(client, sale)
    assert (after["done"], after["needed"], _reasons(db, sale)) == (3, 3, [])
    assert sale_units.serials_of(db, sale) == {MOUSE: ["RAT-1", "RAT-2"]}
    assert _says(client, sale, "PRE-2026-7")[1] == "PRE-2026-7 ya está en esta venta"
    assert _says(client, other, "PRE-2026-7")[1] == f"PRE-2026-7 ya está en la venta N° {sale}"
    assert _says(client, loose, "PRE-2026-7")[1] == "No es de esta venta: es Cable demo"


def test_a_prearmado_that_cannot_go_whole_adds_nothing(client, db, gbp, usuario) -> None:
    _copy(db, (100, "RAT-1", MOUSE), (101, "RAT-2", MOUSE), (103, "RAT-3", MOUSE))
    for is_id, serial in ((100, "RAT-1"), (101, "RAT-2"), (103, "RAT-3")):
        gbp.has(is_id, serial, free=serial != "RAT-2")
    built = _built(db, usuario)
    sale = _sale(client, (CABLE, 1))

    def title() -> str:
        said = _says(client, sale, built.codigo)
        assert said[0] == "error" and "No se sumó nada." in said[2]
        return said[1]

    assert title() == "PRE-2026-7 no se puede vender"  # one of its serials left in GBP
    assert db.query(SerialUnit).filter_by(item_id=MOUSE).count() == 0  # not even the one that was free
    gbp.has(101, "RAT-2")
    for state, said in (
        ("en_proceso", "El prearmado PRE-2026-7 no está armado"),
        ("consumido", "PRE-2026-7 ya salió"),
        ("anulado", "El prearmado PRE-2026-7 no está armado"),
    ):
        built.estado = state
        db.commit()
        assert title() == said
    built.estado = "armado"
    built.seriales[0].validado = False
    db.commit()
    assert title() == "Al prearmado PRE-2026-7 le falta validar una serie"
    built.seriales[0].validado = True
    missing = built.seriales[1]
    missing.componente_item_id = SCREEN
    db.commit()
    assert title() == "El prearmado PRE-2026-7 no tiene las partes de hoy"
    missing.componente_item_id = MOUSE
    db.commit()
    assert _read(client, sale)["done"] == 0
    assert _says(client, sale, "RAT-3")[0] == "success"  # a loose one takes a place
    assert title() == "PRE-2026-7 no entra entero en esta venta"
    gbp.broken = httpx.ConnectError("down")
    assert _says(client, _sale(client, (CABLE, 1)), "PRE-2026-7")[1] == "GBP no contestó"
    assert _read(client, sale)["done"] == 1


@pytest.fixture()
def rma(db, usuario):
    """RMA receives a serial and the depot scans it back, as Control Depósito does it."""
    operator = Operador(pin="1234", nombre="Operador Demo", activo=True)
    fit = {v: RmaSeguimientoOpcion(categoria="apto_venta", valor=v) for v in ("Nuevo", "Scrap")}
    db.add_all([operator, *fit.values()])
    db.commit()
    service = ControlDepositoService(db)

    def receive(serial: str, state: str | None) -> tuple[RmaCasoItem, str]:
        case = RmaCaso(numero_caso=f"RMA-2026-{db.query(RmaCaso).count() + 1:04d}")
        db.add(case)
        db.flush()
        item = RmaCasoItem(caso_id=case.id, serial_number=serial, apto_venta_id=state and fit[state].id)
        db.add(item)
        db.flush()
        service.crear_entrada(item, case, user_id=usuario.id)
        service.scan(serial, usuario)
        said = service.scan(serial, usuario, operador_id=operator.id)["message"]
        db.commit()
        return item, said

    receive.fit = fit
    return receive


@pytest.fixture()
def invoiced(client, db, odoo, worker) -> dict:
    """MON-1 went out in an invoiced sale of a real product: the trial ones are not invoiced in this test's Odoo."""
    db.get(OdooCliente, CLIENTE).marcar_odoo_creado(40)
    db.add(Configuracion(clave=on_choice.SWITCH, valor=on_choice.ON, tipo="string"))
    db.query(TBItem).filter_by(item_id=MOUSE).update({"item_expser": True})
    db.add_all([SerialUnit(item_id=MOUSE, serial=s) for s in ("RAT-1", "RAT-2")])
    db.commit()
    sale = _guardar(client, lineas=[_linea("100", item_id=MOUSE)])
    assert _says(client, sale["id"], "RAT-1")[0] == "success"
    sale["invoice"] = _emitida(client, sale, worker)
    return sale


def test_a_return_frees_the_unit_when_the_depot_has_it_and_it_is_fit(client, db, gbp, invoiced, rma, usuario) -> None:
    other = _sale(client, (MOUSE, 1))
    assert _says(client, other, "RAT-1") == (
        "error",
        f"Esa unidad ya está en la venta N° {invoiced['id']}",
        "La serie RAT-1 es de Comercio Demo SA. Ya salió con esa venta. Si el cliente la devolvió, primero tiene que "
        "volver por Control Depósito, apta para la venta.",
    )
    _, said = rma("RAT-1", "Scrap")
    assert said.endswith("RAT-1 todavía no se puede vender: falta que RMA la marque apta para la venta")
    assert serial_units.stock(db, [MOUSE]) == {MOUSE: 1}
    _, said = rma("rat-1", "Nuevo")
    assert said.endswith("rat-1 se puede vender de nuevo".replace("rat", "RAT"))
    assert serial_units.stock(db, [MOUSE]) == {MOUSE: 2}
    # The sale still says what went out in it.
    line = _read(client, invoiced["id"])["lines"][0]["parts"][0]
    assert [(t["serial"], t["returned"]) for t in line["serials"]] == [("RAT-1", True)]
    assert sale_units.serials_of(db, invoiced["id"]) == {MOUSE: ["RAT-1"]}
    assert _says(client, other, "RAT-1")[0] == "success"
    # Returned once: its purchase can't take it out any more, not even when it is in no sale.
    tick = _read(client, other)["lines"][0]["parts"][0]["serials"][0]["id"]
    client.delete(f"{URL}/{other}/units/{tick}")
    unit = db.query(SerialUnit).filter_by(serial="RAT-1").one()
    with pytest.raises(serial_units.SerialsRefused, match=f"RAT-1 volvió de la venta N° {invoiced['id']}$"):
        serial_units.take_out(db, unit.id, usuario)


def test_rma_can_say_it_is_fit_after_the_depot_scanned_it(client, db, gbp, invoiced, rma, usuario) -> None:
    usuario._permisos_cache |= {"rma.gestionar"}
    item, _ = rma("RAT-1", None)
    assert serial_units.stock(db, [MOUSE]) == {MOUSE: 1}
    r = client.put(f"/api/rma-seguimiento/{item.caso_id}/items/{item.id}", json={"apto_venta_id": rma.fit["Nuevo"].id})
    assert r.status_code == 200, r.text
    assert serial_units.stock(db, [MOUSE]) == {MOUSE: 2}


def test_rma_changes_its_mind_and_the_unit_is_not_sold(client, db, gbp, invoiced, rma, usuario) -> None:
    usuario._permisos_cache |= {"rma.gestionar"}
    item, _ = rma("RAT-1", "Nuevo")
    url, other = f"/api/rma-seguimiento/{item.caso_id}/items/{item.id}", _sale(client, (MOUSE, 1))
    for answer in (rma.fit["Scrap"].id, None):
        assert client.put(url, json={"apto_venta_id": answer}).status_code == 200
        assert serial_units.stock(db, [MOUSE]) == {MOUSE: 1}
        assert _says(client, other, "RAT-1")[1] == f"Esa unidad ya está en la venta N° {invoiced['id']}"
        assert client.put(url, json={"apto_venta_id": rma.fit["Nuevo"].id}).status_code == 200
        assert serial_units.stock(db, [MOUSE]) == {MOUSE: 2}
    # Once it is in another sale, that one keeps it.
    assert _says(client, other, "RAT-1")[0] == "success"
    assert client.put(url, json={"apto_venta_id": rma.fit["Scrap"].id}).status_code == 200
    assert _read(client, other)["done"] == 1


def test_an_entry_without_the_date_of_its_scan_changes_nothing(client, db, gbp, rma, usuario) -> None:
    usuario._permisos_cache |= {"rma.gestionar"}
    item, _ = rma("MON-1", None)
    db.query(ControlDepoItem).update({"pistoleado_depo_fecha": None})
    db.commit()
    r = client.put(f"/api/rma-seguimiento/{item.caso_id}/items/{item.id}", json={"apto_venta_id": rma.fit["Nuevo"].id})
    assert r.status_code == 200, r.text


def test_an_old_return_or_a_sale_that_did_not_leave_frees_nothing(client, db, gbp, rma) -> None:
    sale = _sale(client, (SCREEN, 1))
    _scan(client, sale, "MON-1")
    _, said = rma("MON-1", "Nuevo")
    assert "vender" not in said and _read(client, sale)["done"] == 1


def test_a_credit_note_frees_nothing_and_annulling_does_only_if_the_boxes_are_here(
    client, db, gbp, invoiced, worker
) -> None:
    sale, invoice = invoiced["id"], invoiced["invoice"]["id"]
    r = client.post(f"{SALES}/{sale}/documentos/{invoice}/acreditar", json={"motivo": "Devolución demo"})
    assert r.status_code == 202 and (worker(), worker()) == ({"issued": 1}, {"pdf": 1})
    assert serial_units.stock(db, [MOUSE]) == {MOUSE: 1}
    label = EtiquetaEnvio(
        shipping_id="DEMO-1", sale_order_id=sale, fecha_envio="2026-12-28", es_manual=True, manual_status="shipped"
    )
    db.add(label)
    db.commit()
    assert client.post(f"{SALES}/{sale}/anular", json={"motivo": "No lo quiere"}).status_code == 200
    assert serial_units.stock(db, [MOUSE]) == {MOUSE: 1}
    assert sale_units.release_not_invoiced(db) == 0  # turning this off does not bring the box either
    assert "Control Depósito" in _says(client, _sale(client, (MOUSE, 1)), "RAT-1")[2]


def _step(eng: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("serials_from_gbp_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with eng.connect() as conn:
        context = MigrationContext.configure(conn)
        with context.begin_transaction(), Operations.context(context):
            getattr(module, step)()


def test_the_migration_adds_both_and_does_not_lose_them(engine: Engine) -> None:
    setup = [
        "CREATE TABLE serial_units (id SERIAL PRIMARY KEY)",
        "CREATE TABLE sale_units (id SERIAL PRIMARY KEY, removed_at TIMESTAMPTZ)",
        "INSERT INTO sale_units DEFAULT VALUES",
    ]

    def column(eng: Engine, table: str, name: str) -> tuple[str, bool]:
        return next((str(c["type"]), c["nullable"]) for c in inspect(eng).get_columns(table) if c["name"] == name)

    def check(eng: Engine) -> list[str]:
        found = inspect(eng).get_check_constraints("sale_units")
        return [c["sqltext"] for c in found if c["name"] == "ck_sale_units_returned"]

    with throwaway_schema("serials_gbp", [], setup) as eng:
        _step(eng, "upgrade")
        for table, name in (("serial_units", "gbp_is_id"), ("sale_units", "returned")):
            assert column(eng, table, name) == column(engine, table, name)
        assert check(eng) == check(engine) and len(check(eng)) == 1
        for table, row in (("serial_units", "(gbp_is_id) VALUES (5)"), ("sale_units", "(returned, removed_at) VALUES (true, now())")):  # fmt: skip
            with eng.begin() as conn:
                conn.execute(text(f"INSERT INTO {table} {row}"))
            with pytest.raises(RuntimeError, match="can't tell them apart"):
                _step(eng, "downgrade")
            with eng.begin() as conn:
                conn.execute(text(f"DELETE FROM {table}"))
        _step(eng, "downgrade")
        assert "returned" not in {c["name"] for c in inspect(eng).get_columns("sale_units")}


def test_a_prearmado_does_not_take_a_unit_that_is_in_a_sale(client, db, gbp, invoiced, monkeypatch) -> None:
    from contextlib import nullcontext

    from app.routers import prearmado

    _copy(db, (100, "RAT-1", MOUSE))
    monkeypatch.setattr(prearmado, "get_background_db", lambda: nullcontext(db))
    said = prearmado._validar_serial_core("rat-1", MOUSE)
    assert (said.valid, said.motivo, said.usado_en_venta_id) == (False, "InPricingSale", invoiced["id"])
    assert db.get(VentaPedido, invoiced["id"]) and db.query(SaleUnit).count() == 1


@pytest.mark.parametrize("value", ["", "2026-12-01 trial"], ids=["off", "only-trial"])
def test_prearmado_and_the_returns_of_a_real_product_do_not_look_at_the_switch(
    db, gbp, rma, monkeypatch, value
) -> None:
    from contextlib import nullcontext

    from app.routers import prearmado

    db.get(Configuracion, serial_loading.SINCE).valor = value
    db.commit()
    _copy(db, (100, "RAT-1", MOUSE))
    monkeypatch.setattr(prearmado, "get_background_db", lambda: nullcontext(db))
    assert prearmado._validar_serial_core("RAT-1", MOUSE).valid is True
    _, said = rma("RAT-1", "Nuevo")
    assert "vender" not in said
    assert db.query(SerialUnit).filter_by(item_id=MOUSE).count() == 0


def test_a_real_box_used_in_a_trial_sale_still_goes_in_a_prearmado(client, db, gbp, monkeypatch) -> None:
    """The boxes at hand to try it are real ones: their number, loaded on a trial product, is another unit."""
    from contextlib import nullcontext

    from app.routers import prearmado

    db.get(Configuracion, serial_loading.SINCE).valor = "2026-12-01 trial"
    db.add(SerialUnit(item_id=SCREEN, serial="RAT-1"))
    db.commit()
    _copy(db, (100, "RAT-1", MOUSE))
    assert _says(client, _sale(client, (SCREEN, 1)), "RAT-1")[0] == "success"
    monkeypatch.setattr(prearmado, "get_background_db", lambda: nullcontext(db))
    said = prearmado._validar_serial_core("RAT-1", MOUSE)
    assert (said.valid, said.motivo) == (True, None)


def test_a_returned_unit_is_not_part_of_the_next_invoice_of_that_sale(client, db, gbp, invoiced, rma, worker) -> None:
    sale, invoice = invoiced["id"], invoiced["invoice"]["id"]
    # All of a test is one transaction, where now() stands still: the first invoice is from before.
    db.execute(text("UPDATE ventas_documentos SET creado_el = now() - interval '1 day'"))
    db.commit()
    rma("RAT-1", "Nuevo")
    assert sale_units.serials_of(db, sale) == {MOUSE: ["RAT-1"]}
    r = client.post(f"{SALES}/{sale}/documentos/{invoice}/acreditar", json={"motivo": "Devolución demo"})
    assert r.status_code == 202 and (worker(), worker()) == ({"issued": 1}, {"pdf": 1})
    assert client.post(f"{SALES}/{sale}/abrir").status_code == 200
    assert _reasons(db, sale) == ["Mouse demo: falta 1 serie de 1"]
    assert _says(client, sale, "RAT-2")[0] == "success"
    assert _facturar(client, client.get(f"{SALES}/{sale}").json()).status_code == 202
    db.execute(
        text(
            "UPDATE ventas_documentos SET creado_el = now() + interval '1 day' WHERE id > :first AND clase = 'factura'"
        ),
        {"first": invoice},
    )
    db.commit()
    came = worker()  # it checks the units again before sending it
    assert came == {"issued": 1}, _ver(client, {"id": sale})["documentos"][-1]["error"]
    seen = _read(client, sale)
    assert (seen["done"], seen["needed"], seen["left_over"]) == (1, 1, [])
    assert sale_units.serials_of(db, sale) == {MOUSE: ["RAT-2"]}
