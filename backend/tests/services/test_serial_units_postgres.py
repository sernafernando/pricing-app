"""The rule "units in stock = serials, always" (`app.services.serial_units`), on Postgres as production has it.

Invented data. The real tables come from the models; `test_migration` checks that 20270207 builds the same one.
"""

from __future__ import annotations

import importlib.util
import threading
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterator

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.combo_componente import ComboComponente
from app.models.configuracion import Configuracion
from app.models.empresa import Empresa
from app.models.operador import Operador
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.producto import ProductoERP
from app.models.proveedor import Proveedor
from app.models.sale_unit import SaleUnit
from app.models.serial_unit import SerialUnit
from app.models.stock_por_deposito import StockPorDeposito
from app.models.supplier_order import COUNT, SupplierOrder, SupplierOrderLine, SupplierOrderReceipt, TrialSupplier
from app.models.tb_item import TBItem
from app.models.tb_item_serials import TbItemSerial
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.models.usuario import Usuario
from app.models.venta_pedido import FACTURA, VentaDocumento, VentaDocumentoLinea, VentaPedido, VentaPedidoLinea
from app.scripts import serials_check
from app.services import recepcion_service, sale_units, serial_loading, serial_units
from app.services.combos.componentes import CombosNoSincronizados
from app.services.serial_units import Difference, PurchaseLine, SerialsRefused, load, stock, take_out
from app.services.wipe_compras_service import wipe_compras
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

MONITOR, MOUSE, COMBO, UNMARKED, SERVICE, NOTEBOOK = 501, 502, 503, 504, 505, 506
MIGRATION = Path(__file__).parents[2] / "alembic" / "versions" / "20270207_serial_units.py"
OF_NEW_ORDERS = MIGRATION.with_name("20270218_serials_of_supplier_orders.py")


@pytest.fixture()
def world(db: Session) -> Session:
    _fill(db)
    db.flush()
    return db


def _fill(db: Session) -> None:
    db.add_all(
        [
            Usuario(id=1, username="depo", nombre="Depósito"),
            Operador(id=1, pin="1234", nombre="Pat"),
            Empresa(id=1, nombre="Demo"),
            Proveedor(id=1, nombre="Demo"),
            ComboComponente(combo_item_id=COMBO, componente_item_id=MONITOR, cantidad=Decimal(1)),
        ]
    )
    for item_id, code, serial, category in (
        (MONITOR, "MON-1", True, 1),
        (MOUSE, "MOU-1", False, 1),
        (COMBO, "COM-1", True, 1),
        (UNMARKED, "UNM-1", None, 1),
        (SERVICE, "SER-1", True, 67),
        (NOTEBOOK, "NOT-1", True, 1),
    ):
        db.add(TBItem(comp_id=1, item_id=item_id, item_code=code, item_desc=code, item_expser=serial, cat_id=category))
    db.flush()


def _purchase(db: Session, number: int = 1, estado: str = "controlado") -> int:
    order = PedidoCompra(
        numero=f"P-{number}",
        empresa_id=1,
        proveedor_id=1,
        moneda="ARS",
        monto=Decimal(100),
        estado=estado,
        creado_por_id=1,
        oc_comp_id=1,
        oc_bra_id=1,
        oc_poh_id=number,
    )
    db.add(order)
    db.flush()
    return order.id


def _arrive(db: Session, pedido_id: int, units: int, item_id: int = MONITOR, pod_id: int = 7) -> PurchaseLine:
    db.add(
        PedidoCompraIngreso(
            pedido_id=pedido_id,
            oc_comp_id=1,
            oc_bra_id=1,
            oc_poh_id=1,
            pod_id=pod_id,
            item_id=item_id,
            cantidad_recibida=units,
            usuario_id=1,
        )
    )
    db.flush()
    return PurchaseLine(pedido_id, 1, 1, 1, pod_id, item_id)


def _new_order(db: Session, units: int) -> PurchaseLine:
    """An order made in Pricing, with those units of a trial product counted."""
    item_id = FIRST_TRIAL_ITEM
    db.add_all(
        [
            TrialSupplier(id=item_id, name="Proveedor de Prueba"),
            TrialProduct(item_id=item_id, code="T", name="T", ean="2900000000018", vat=21, cost=1, price=2, needs_serial=True),
        ]
    )  # fmt: skip
    db.flush()
    line = SupplierOrderLine(
        item_id=item_id, code="T", name="T", vat_rate=21, warehouse_id=1, quantity=units, unit_cost=1, net=units
    )
    order = SupplierOrder(
        number="N-1", company_id=1, supplier_id=item_id, status="en_cuenta_corriente", currency="ARS", net=1, vat=0,
        total=1, created_by_id=1, reception="recibido", lines=[line],
    )  # fmt: skip
    db.add(order)
    db.flush()
    db.add(SupplierOrderReceipt(line_id=line.id, step=COUNT, quantity=units, user_id=1))
    db.flush()
    return PurchaseLine(None, None, None, None, None, item_id, order.id, line.id)


def _user(db: Session) -> Usuario:
    return db.get(Usuario, 1)


def _state(db: Session, line: PurchaseLine) -> tuple[int, int, int]:
    (units,) = [u for u in serial_units.of_purchase(db, line.pedido_id) if u.line == line]
    return units.arrived, units.serials, units.pending


def test_the_stock_is_the_count_of_serials(world: Session) -> None:
    line = _arrive(world, _purchase(world), 6)
    assert stock(world, [MONITOR, MOUSE]) == {MONITOR: 0, MOUSE: 0}  # arrived, not in stock yet
    assert _state(world, line) == (6, 0, 6)

    loaded = load(world, line, [" sn-1 ", "SN-2"], _user(world), operador_id=1)

    assert [(u.serial, u.item_id, u.operador_id, u.usuario_id) for u in loaded.units] == [
        ("sn-1", MONITOR, 1, 1),
        ("SN-2", MONITOR, 1, 1),
    ]
    assert loaded.rejected == []
    assert stock(world, [MONITOR]) == {MONITOR: 2}
    assert _state(world, line) == (6, 2, 4)


def test_the_units_of_a_line_add_up_over_its_deliveries(world: Session) -> None:
    pedido_id = _purchase(world)
    _arrive(world, pedido_id, 2)
    line = _arrive(world, pedido_id, 3)
    other = _arrive(world, pedido_id, 1, NOTEBOOK, pod_id=8)
    load(world, line, ["A", "B", "C"], _user(world))
    assert (_state(world, line), _state(world, other)) == ((5, 3, 2), (1, 0, 1))


def test_more_serials_than_units_load_none(world: Session) -> None:
    line = _arrive(world, _purchase(world), 6)
    load(world, line, ["A"], _user(world))
    with pytest.raises(SerialsRefused, match="^Sobran 5: llegaron 6 y ya tienen serie 1$"):
        load(world, line, [f"B{n}" for n in range(10)], _user(world))
    with pytest.raises(SerialsRefused, match="^Sobra 1:"):
        load(world, line, [f"B{n}" for n in range(6)], _user(world))
    assert stock(world, [MONITOR]) == {MONITOR: 1}


def test_a_repeated_serial_says_who_has_it_and_does_not_count_as_left_over(world: Session) -> None:
    user = _user(world)
    first = _arrive(world, _purchase(world), 1, NOTEBOOK)
    unit = load(world, first, ["ab-1"], user, operador_id=1).units[0]
    unit.created_at = datetime.fromisoformat("2026-12-28T15:05:00+00:00")
    world.flush()
    line = _arrive(world, _purchase(world, 2), 1)

    loaded = load(world, line, ["AB-1", "New", "new", "", "x" * 101], user)

    assert [u.serial for u in loaded.units] == ["New"]
    assert {(r.serial[:5], r.reason) for r in loaded.rejected} == {
        ("AB-1", "Es de NOT-1: la cargó Pat el 28/12/2026 12:05"),
        ("new", "Está repetida en esta carga"),
        ("", "Está vacía"),
        ("xxxxx", "Tiene más de 100 caracteres"),
    }
    assert stock(world, [MONITOR, NOTEBOOK]) == {MONITOR: 1, NOTEBOOK: 1}


def test_invisible_characters_never_make_a_second_unit(world: Session) -> None:
    line = _arrive(world, _purchase(world), 9)
    user = _user(world)
    load(world, line, ["ABC123"], user)

    same = load(world, line, ["\ufeffABC123", "\u00a0ABC123\x1d", "ABC123\r\n"], user)
    assert (same.units, [r.code for r in same.rejected]) == ([], ["repeated", "repeated", "taken"])

    inside = ["ABC\u200b123", "ABC\u00a0123", "ABC\x1d123", "ABC\x00123", "\u200bABC123", "ABC\u034f123"]
    refused = load(world, line, inside, user)
    assert refused.units == []
    assert {(r.code, r.reason) for r in refused.rejected} == {
        ("invisible", "Tiene un carácter que no se ve. Leela de nuevo o escribila")
    }
    assert [u.serial for u in load(world, line, ["\ufeffAB 12-Ñ/3"], user).units] == ["AB 12-Ñ/3"]


def test_a_serial_gbp_has_in_another_product_or_sold_goes_in_and_says_so(world: Session) -> None:
    """On this product and in stock there it says nothing: it is what happens while GBP is serialised too."""
    rows = [
        (MONITOR, "same", True),
        (NOTEBOOK, "other", True),
        (999, "unknown", None),
        (MONITOR, "sold", False),
        (MONITOR, "back", False),
        (MONITOR, "back", True),
        (MONITOR, "both", None),
        (NOTEBOOK, "both", True),
    ]
    for number, (item_id, serial, free) in enumerate(rows):
        world.add(TbItemSerial(comp_id=1, bra_id=1, is_id=number, item_id=item_id, is_serial=serial, is_available=free))
    world.flush()
    serials = ["SAME", "other", "unknown", "sold", "back", "both", "NEW"]
    loaded = load(world, _arrive(world, _purchase(world), 7), serials, _user(world))
    assert [u.serial for u in loaded.units] == serials
    assert loaded.in_gbp == {
        "other": "En GBP esta serie es de otro producto: NOT-1",
        "unknown": "En GBP esta serie es de otro producto: 999",
        "sold": "En GBP esta serie ya salió",
    }


def test_the_wipe_of_compras_takes_its_serials_and_leaves_the_loose_ones(world: Session) -> None:
    user = _user(world)
    load(world, _arrive(world, _purchase(world), 2), ["A", "B"], user)
    loose = SerialUnit(item_id=NOTEBOOK, serial="LOOSE", usuario_id=1)
    world.add_all([loose, SerialUnit(item_id=NOTEBOOK, serial="LOOSE-SOLD", usuario_id=1)])
    world.flush()
    sale_id = _sale(world)
    for unit in world.query(SerialUnit).filter(SerialUnit.serial.in_(["A", "LOOSE-SOLD"])):
        world.add(SaleUnit(sale_id=sale_id, item_id=unit.item_id, serial_unit_id=unit.id))
    world.flush()
    assert wipe_compras(world, incluir_caja_banco=False)["serial_units"] == 2
    assert world.query(SaleUnit.item_id).all() == [(NOTEBOOK,)]
    assert stock(world, [MONITOR, NOTEBOOK]) == {MONITOR: 0, NOTEBOOK: 1}
    assert load(world, _arrive(world, _purchase(world, 2), 1), ["A"], user).units  # the number is free again


def test_a_unit_that_nobody_loaded_says_since_when_it_is(world: Session) -> None:
    """The trial products' ones came with a migration."""
    world.add(
        SerialUnit(item_id=NOTEBOOK, serial="T-1", created_at=datetime.fromisoformat("2026-12-28T15:05:00+00:00"))
    )
    world.flush()
    loaded = load(world, _arrive(world, _purchase(world), 1), ["t-1"], _user(world))
    assert [r.reason for r in loaded.rejected] == ["Es de NOT-1: está desde el 28/12/2026 12:05"]


def test_taking_one_out_goes_back_to_pending_and_stays_in_the_history(world: Session) -> None:
    user = _user(world)
    line = _arrive(world, _purchase(world), 1)
    unit = load(world, line, ["A"], user).units[0]

    take_out(world, unit.id, user, operador_id=1)

    assert (stock(world, [MONITOR]), _state(world, line)) == ({MONITOR: 0}, (1, 0, 1))
    assert (unit.removed_by_id, unit.removed_operador_id, unit.removed_at is not None) == (1, 1, True)
    with pytest.raises(SerialsRefused, match="ya no está cargada"):
        take_out(world, unit.id, user)
    assert load(world, line, ["A"], user).units[0].id != unit.id
    assert world.query(SerialUnit).count() == 2


@pytest.mark.parametrize(
    ("item_id", "needs"),
    [(MONITOR, True), (UNMARKED, True), (999, True), (MOUSE, False), (COMBO, False), (SERVICE, False)],
)
def test_which_products_need_one(world: Session, item_id: int, needs: bool) -> None:
    line = _arrive(world, _purchase(world), 1, item_id)
    assert serial_units.needs_serial(world, item_id) is needs
    if needs:
        assert len(load(world, line, ["A"], _user(world)).units) == 1
    else:
        with pytest.raises(SerialsRefused, match="no lleva serie"):
            load(world, line, ["A"], _user(world))


def test_without_the_combos_nothing_is_guessed(world: Session) -> None:
    world.query(ComboComponente).delete()
    with pytest.raises(CombosNoSincronizados):
        serial_units.needs_serial(world, MONITOR)


def test_a_line_not_counted_yet_takes_none(world: Session) -> None:
    line = PurchaseLine(_purchase(world), 1, 1, 1, 7, MONITOR)
    with pytest.raises(SerialsRefused, match="todavía no se contó"):
        load(world, line, ["A"], _user(world))


def test_undoing_the_control_waits_for_the_serials_to_be_taken_out(world: Session) -> None:
    user = _user(world)
    line = _arrive(world, _purchase(world), 1)
    unit = load(world, line, ["A"], user).units[0]
    order = world.get(PedidoCompra, line.pedido_id)

    with pytest.raises(HTTPException) as refused:
        recepcion_service.revertir_control(world, order, user)
    assert (refused.value.status_code, order.estado) == (409, "controlado")
    assert "1 serie cargada" in refused.value.detail
    assert _state(world, line) == (1, 1, 0)

    take_out(world, unit.id, user)
    assert recepcion_service.revertir_control(world, order, user).estado_nuevo == "recibido"


def test_the_check_lists_only_what_differs(world: Session) -> None:
    line = _arrive(world, _purchase(world), 2)
    load(world, line, ["A", "B"], _user(world))
    assert serial_units.lines_over(world) == []
    world.query(PedidoCompraIngreso).update({"cantidad_recibida": 1})
    assert [(u.line, u.arrived, u.serials) for u in serial_units.lines_over(world)] == [(line, 1, 2)]
    # Nothing arrived any more, and then not even the purchase.
    world.query(PedidoCompraIngreso).delete()
    assert [(u.line, u.arrived, u.serials) for u in serial_units.lines_over(world)] == [(line, 0, 2)]
    world.query(PedidoCompra).delete()
    assert [(u.line, u.arrived, u.serials) for u in serial_units.lines_over(world)] == [
        (line._replace(pedido_id=None), 0, 2)
    ]


def test_a_loose_unit_is_not_an_error_of_the_check(world: Session) -> None:
    """The trial products' units: they came in no purchase, so there is nothing to compare them with."""
    world.add(SerialUnit(item_id=MONITOR, serial="LOOSE", usuario_id=1))
    world.flush()
    assert serial_units.lines_over(world) == []


def test_a_line_that_changed_product_keeps_each_ones_units(world: Session) -> None:
    pedido_id = _purchase(world)
    first, second = _arrive(world, pedido_id, 1), _arrive(world, pedido_id, 2, NOTEBOOK)
    load(world, second, ["A", "B"], _user(world))
    assert (_state(world, first), _state(world, second)) == ((1, 0, 1), (2, 2, 0))
    assert stock(world, [MONITOR, NOTEBOOK]) == {MONITOR: 0, NOTEBOOK: 2}


def _gbp(db: Session) -> None:
    """Depot 1: MONITOR 3 units and 2 serials, NOTEBOOK equal, MOUSE needs none, UNMARKED without stock control.
    Depot 2: MONITOR has a serial and no units."""
    for item_id in (MONITOR, MOUSE, UNMARKED, NOTEBOOK):
        db.add(ProductoERP(item_id=item_id, codigo=str(item_id), descripcion="Demo", activo=True))
    for item_id, units in ((MONITOR, 3), (NOTEBOOK, 1), (MOUSE, 9), (UNMARKED, 99999999)):
        db.add(StockPorDeposito(item_id=item_id, stor_id=1, stock=units))
    for number, (item_id, stor_id, free) in enumerate(
        ((MONITOR, 1, True), (MONITOR, 1, True), (MONITOR, 1, False), (NOTEBOOK, 1, True), (MONITOR, 2, True))
    ):
        db.add(
            TbItemSerial(
                comp_id=1,
                bra_id=1,
                is_id=number,
                item_id=item_id,
                stor_id=stor_id,
                is_serial=f"G{number}",
                is_available=free,
            )  # fmt: skip
        )
    db.flush()


def test_the_differences_of_gbp_by_depot(world: Session) -> None:
    _gbp(world)
    assert serial_units.gbp_differences(world) == [Difference(1, MONITOR, 3, 2), Difference(2, MONITOR, 0, 1)]


@pytest.fixture()
def committed(engine: Engine) -> Iterator[sessionmaker]:  # noqa: F811 - the fixture above
    """Sessions that commit, as two people do; emptied at the end."""
    maker = sessionmaker(bind=engine, autoflush=False)
    tables = (
        "serial_units, pedido_compra_ingresos, pedidos_compra, combo_componentes, tb_item, operadores, proveedores, "
        "empresas, configuracion, ventas_pedidos, productos_erp, stock_por_deposito, tb_item_serials, usuarios, "
        "trial_products, trial_suppliers"
    )
    try:
        with maker() as db:
            _fill(db)
            db.commit()
        yield maker
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {tables} CASCADE"))


def test_two_people_never_load_more_than_what_arrived(committed: sessionmaker) -> None:
    with committed() as db:
        line = _arrive(db, _purchase(db), 1)
        db.commit()
    results = _both(committed, (line, "A"), (line, "B"))
    assert sorted(results) == ["1 in, 0 out", "Sobra 1: llegaron 1 y ya tienen serie 1"]


def test_two_people_never_load_more_than_what_arrived_in_a_new_order(committed: sessionmaker) -> None:
    with committed() as db:
        line = _new_order(db, 1)
        db.commit()
    results = _both(committed, (line, "A"), (line, "B"))
    assert sorted(results) == ["1 in, 0 out", "Sobra 1: llegaron 1 y ya tienen serie 1"]


def test_the_wipe_of_compras_leaves_the_serials_of_new_orders(world: Session) -> None:
    new, todays = _new_order(world, 1), _arrive(world, _purchase(world), 1)
    load(world, new, ["NEW"], _user(world))
    load(world, todays, ["TODAY"], _user(world))
    wipe_compras(world, incluir_caja_banco=False)
    assert [u.serial for u in world.query(SerialUnit)] == ["NEW"]
    assert serial_units.lines_over(world) == []
    world.query(SupplierOrderReceipt).delete()  # what the rules never do
    assert [(u.line, u.arrived, u.serials) for u in serial_units.lines_over(world)] == [(new, 0, 1)]


def test_the_same_serial_on_two_purchases_at_once_goes_in_one(committed: sessionmaker) -> None:
    with committed() as db:
        lines = [_arrive(db, _purchase(db, n), 1) for n in (1, 2)]
        db.commit()
    assert sorted(_both(committed, (lines[0], "A"), (lines[1], "a"))) == ["0 in, 1 out", "1 in, 0 out"]
    with committed() as db:
        assert stock(db, [MONITOR]) == {MONITOR: 1}


def _both(maker: sessionmaker, first: tuple[PurchaseLine, str], second: tuple[PurchaseLine, str]) -> list[str]:
    """The second one starts while the first has not committed, so it has to wait for it."""
    results: list[str] = []

    def run(db: Session, line: PurchaseLine, serial: str) -> None:
        try:
            loaded = load(db, line, [serial], _user(db))
            results.append(f"{len(loaded.units)} in, {len(loaded.rejected)} out")
        except SerialsRefused as exc:
            results.append(str(exc))

    def other() -> None:
        with maker() as db:
            run(db, *second)
            db.commit()

    with maker() as db:
        run(db, *first)
        thread = threading.Thread(target=other)
        thread.start()
        thread.join(timeout=1)
        assert thread.is_alive(), "the second one did not wait"
        db.commit()
    thread.join(timeout=20)
    assert not thread.is_alive()
    return results


def _sale(db: Session) -> int:
    line = VentaPedidoLinea(renglon=1, item_id=MONITOR, descripcion="Monitor", cantidad=1, precio_neto=1, iva=21)
    sale = VentaPedido(canal="fuera", estado="borrador", lineas=[line])
    db.add(sale)
    db.flush()
    return sale.id


def test_turning_it_off_waits_for_the_invoice_being_asked(committed: sessionmaker) -> None:
    """The units of a sale that is invoiced at that moment stay with it."""
    with committed() as db:
        db.add(Configuracion(clave=serial_loading.SINCE, valor="2026-12-01"))
        load(db, _arrive(db, _purchase(db), 1), ["A"], _user(db))
        sale_id = _sale(db)
        sale_units.scan(db, sale_id, "A", _user(db))
        db.commit()
    freed: list[int] = []

    def turn_off() -> None:
        with committed() as db:
            freed.append(sale_units.release_not_invoiced(db))
            db.commit()

    with committed() as db:
        db.get(VentaPedido, sale_id, with_for_update=True)
        line = VentaDocumentoLinea(renglon=1, item_id=MONITOR, descripcion="Monitor", cantidad=1, precio_neto=1, iva=21)
        receiver = {"receptor_cust_id": 1, "receptor_documento_tipo": "CUIT", "receptor_documento": "30000000007"}
        db.add(
            VentaDocumento(
                pedido_id=sale_id,
                clase=FACTURA,
                **receiver,
                receptor_condicion_iva="Responsable Inscripto",
                moneda="ARS",
                cotizacion=1,
                lineas=[line],
            )
        )
        db.flush()
        thread = threading.Thread(target=turn_off)
        thread.start()
        thread.join(timeout=1)
        assert thread.is_alive(), "it did not wait"
        db.commit()
    thread.join(timeout=20)
    assert freed == [0]


def _while_it_is_scanned(maker: sessionmaker, sale_id: int, other: Callable[[Session], str]) -> str:
    """What the other person gets, who starts before the scan of A in that sale is saved, and has to wait for it."""
    results: list[str] = []

    def run() -> None:
        with maker() as db:
            try:
                results.append(other(db))
                db.commit()
            except SerialsRefused as exc:
                results.append(str(exc))

    with maker() as db:
        assert sale_units.scan(db, sale_id, "A", _user(db)).tone == "success"
        thread = threading.Thread(target=run)
        thread.start()
        thread.join(timeout=1)
        assert thread.is_alive(), "the other one did not wait"
        db.commit()
    thread.join(timeout=20)
    assert not thread.is_alive()
    return results[0]


def test_two_people_never_sell_the_same_unit_nor_take_out_one_being_sold(committed: sessionmaker) -> None:
    with committed() as db:
        db.add(Configuracion(clave=serial_loading.SINCE, valor="2026-12-01"))
        load(db, _arrive(db, _purchase(db), 1), ["A"], _user(db))
        one, other = _sale(db), _sale(db)
        db.commit()
    title = _while_it_is_scanned(committed, one, lambda db: sale_units.scan(db, other, "a", _user(db)).title)
    assert title == f"Esa unidad ya está en la venta N° {one}"
    with committed() as db:
        sale_units.release(db, one, 1)
        db.commit()
        unit = db.query(SerialUnit).one()
    refused = _while_it_is_scanned(committed, other, lambda db: str(take_out(db, unit.id, _user(db))))
    assert refused.startswith(f"No se puede sacar: A está en la venta N° {other}")
    with committed() as db:
        assert stock(db, [MONITOR]) == {MONITOR: 0}


def test_turning_it_off_while_the_first_unit_is_scanned_leaves_it_free(committed: sessionmaker) -> None:
    with committed() as db:
        db.add(Configuracion(clave=serial_loading.SINCE, valor="2026-12-01"))
        load(db, _arrive(db, _purchase(db), 1), ["A"], _user(db))
        sale = _sale(db)
        db.commit()

    def turn_off(db: Session) -> str:
        serial_loading.turn_off(db)
        return f"{sale_units.release_not_invoiced(db)} freed"

    assert _while_it_is_scanned(committed, sale, turn_off) == "1 freed"
    with committed() as db:
        assert stock(db, [MONITOR]) == {MONITOR: 1}


def test_loading_a_unit_that_was_sold_as_gbps_makes_it_pricings(committed: sessionmaker) -> None:
    with committed() as db:
        user, line, sale = _user(db), _arrive(db, _purchase(db), 2), _sale(db)
        for serial in ("A", "B"):
            unit = serial_units.from_gbp(db, serial, MONITOR, 77, user)
            assert unit is not None
        db.add(SaleUnit(sale_id=sale, item_id=MONITOR, serial_unit_id=unit.id))
        db.flush()
        assert stock(db, [MONITOR]) == {MONITOR: 0}  # GBP's stock, not ours
        loaded = load(db, line, ["a", "b"], user)
        assert ([u.serial for u in loaded.units], loaded.rejected) == (["A", "B"], [])
        assert stock(db, [MONITOR]) == {MONITOR: 1}
        assert serial_units.from_gbp(db, "A", MONITOR, 77, user) is None  # Pricing decides on it now
        assert [u.serials for u in serial_units.of_purchase(db, line.pedido_id)] == [2]


def test_the_script_only_fails_for_pricing(
    committed: sessionmaker, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr(serials_check, "SessionLocal", committed)
    with committed() as db:
        _gbp(db)
        load(db, _arrive(db, _purchase(db), 2), ["A", "B"], _user(db))
        db.commit()
    assert serials_check.main([]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Pricing, renglones con más series que unidades: 0",
        "GBP (nuestra copia), productos con diferencia por depósito:",
        "  depósito 1: 0 con series de más, 1 con series de menos",
        "  depósito 2: 1 con series de más, 0 con series de menos",
    ]
    with committed() as db:
        db.query(PedidoCompraIngreso).update({"cantidad_recibida": 1})
        db.commit()
    assert serials_check.main(["--detalle"]) == 1
    out = capsys.readouterr().out
    assert f"producto {MONITOR}: llegaron 1, series 2" in out
    assert f"producto {MONITOR}: unidades 3, series 2" in out

    # GBP's list is a help: when it can't be read, Pricing's answer stays and its exit code too.
    def _slow(db: Session) -> list[Difference]:
        db.execute(text("SELECT 1 / 0"))
        return []

    monkeypatch.setattr(serial_units, "gbp_differences", _slow)
    assert serials_check.main([]) == 1
    with committed() as db:
        db.query(PedidoCompraIngreso).update({"cantidad_recibida": 2})
        db.commit()
    capsys.readouterr()
    assert serials_check.main([]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Pricing, renglones con más series que unidades: 0",
        "GBP: no se pudo leer (DivisionByZero)",
    ]

    # Nor when the connection is lost right before.
    steps = iter([serials_check._read_only, _slow])
    monkeypatch.setattr(serials_check, "_read_only", lambda db: next(steps)(db))
    assert serials_check.main([]) == 0
    assert "GBP: no se pudo leer" in capsys.readouterr().out


def _migrate(eng: Engine, step: str, migration: Path = MIGRATION) -> None:
    spec = importlib.util.spec_from_file_location("serial_units_migration", migration)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with eng.connect() as conn:
        context = MigrationContext.configure(conn)
        with context.begin_transaction(), Operations.context(context):
            getattr(module, step)()


def _shape(eng: Engine) -> dict:
    table = inspect(eng)
    name = "serial_units"
    return {
        "columns": {c["name"]: (str(c["type"]), c["nullable"]) for c in table.get_columns(name)},
        "indexes": {i["name"]: (i["unique"], i.get("expressions") or i["column_names"], i["dialect_options"].get("postgresql_where")) for i in table.get_indexes(name)},
        "checks": {c["name"]: c["sqltext"] for c in table.get_check_constraints(name)},
        "keys": {
            (*k["constrained_columns"], k["referred_table"], k["options"].get("ondelete"))
            for k in table.get_foreign_keys(name)
        },
    }  # fmt: skip


def test_migration(engine: Engine) -> None:  # noqa: F811 - the fixture above
    parents = [
        "CREATE TABLE usuarios (id INTEGER PRIMARY KEY)",
        "CREATE TABLE operadores (id INTEGER PRIMARY KEY)",
        "CREATE TABLE pedidos_compra (id BIGINT PRIMARY KEY)",
        "CREATE TABLE supplier_orders (id BIGINT PRIMARY KEY)",
        "CREATE TABLE supplier_order_lines (id BIGINT PRIMARY KEY)",
        "INSERT INTO usuarios VALUES (1)",
        "INSERT INTO pedidos_compra VALUES (1)",
    ]
    insert = "INSERT INTO serial_units (item_id, serial, usuario_id, pedido_id) VALUES (1, 'a', 1, 1)"
    with throwaway_schema("serial_units", [], parents) as eng:
        _migrate(eng, "upgrade")
        _migrate(eng, "upgrade", OF_NEW_ORDERS)
        built = _shape(eng)
        built["columns"]["usuario_id"] = ("INTEGER", True)  # 20270208 lets it be empty
        built["columns"]["gbp_is_id"] = ("BIGINT", True)  # 20270213 adds it
        assert built == _shape(engine)
        with eng.begin() as conn:
            conn.execute(text(insert))
        for wrong in (insert.replace("'a'", "'A'"), insert.replace("'a'", "' b'")):
            with pytest.raises(IntegrityError), eng.begin() as conn:
                conn.execute(text(wrong))
        with eng.begin() as conn:  # deleting a purchase keeps the history
            conn.execute(text("DELETE FROM pedidos_compra"))
            assert conn.execute(text("SELECT serial, pedido_id FROM serial_units")).all() == [("a", None)]
        _migrate(eng, "downgrade", OF_NEW_ORDERS)
        _migrate(eng, "downgrade")
        assert not inspect(eng).has_table("serial_units")
