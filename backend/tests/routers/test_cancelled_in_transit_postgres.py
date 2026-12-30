# ruff: noqa: F811 - the fixtures are imported by name
"""«Canceladas en viaje»: which parcels are out, what a scan says and does, and what people mark. Invented data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event, insert, select

from app.models.cancelled_parcel_mark import CancelledParcelMark
from app.models.combo_componente import ComboComponente
from app.models.commercial_transaction import CommercialTransaction
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_envio_logistica_historial import EtiquetaEnvioLogisticaHistorial
from app.models.logistica import Logistica
from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps, MlShipmentOps
from app.models.operador import Operador
from app.models.sale_order_header import SaleOrderHeader
from app.models.tb_item import TBItem
from app.models.tb_item_serials import TbItemSerial
from app.models.tb_item_transaction_serials import TbItemTransactionSerial
from app.models.tb_sale_order_serial import TbSaleOrderSerial
from app.models.venta_pedido import ANULADO, VentaPedido
from app.services.cancelled_in_transit import board, contents, marks, parcels
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_ventas_fuera_pedidos_postgres import (  # noqa: F401 - fixtures
    CABLE,
    MOUSE,
    PERMISO,
    _guardar,
    client,
    db,
    usuario,
)

pytestmark = pytest.mark.postgres

URL = "/api/cancelled-in-transit"
SEE, WRITE = "seguimiento_envios.ver", "seguimiento_envios.marcar_retornado"
LEFT = "2026-12-28T15:00:00.000-03:00"
CANCELLED = "2026-12-29T10:00:00.000-03:00"
NOW = datetime(2026, 12, 30, 15, tzinfo=UTC)
A, B, C = 48000000011, 48000000022, 48000000033


@pytest.fixture()
def world(client, db, usuario):
    usuario._permisos_cache = {SEE, WRITE}
    fast, other = Logistica(nombre="Rápida Demo", activa=True), Logistica(nombre="Otra Demo", activa=True)
    operator = Operador(pin="1234", nombre="Depósito Demo", activo=True)
    db.add_all([fast, other, operator])
    db.flush()
    return SimpleNamespace(client=client, db=db, user=usuario, fast=fast, other=other, operator=operator, serial=0)


def _parcel(w, sid=A, *, items=((CABLE, 1),), orders=("cancelled",), status="cancelled", **more) -> None:
    """A Flex parcel of ML. `scanned`, `shipped`, `visited`: how it left; `label=False`: it is not in Envíos."""
    history = {"date_shipped": more.get("shipped"), "date_first_visit": more.get("visited")}
    w.db.add(
        MlShipmentOps(
            shipment_id=sid,
            status=status,
            logistic_type=more.get("type", "self_service"),
            raw_shipment={"status_history": history},
        )
    )
    for n, state in enumerate(orders):
        order_id = sid * 10 + n
        raw = {"cancel_detail": {"date": more.get("cancelled", CANCELLED)}} if state == "cancelled" else {}
        w.db.add(
            MlOrdersOps(
                order_id=order_id,
                shipping_id=sid,
                pack_id=more.get("pack"),
                status=state,
                seller_id=1,
                ml_last_updated=NOW,
                raw_order=raw,
            )
        )
        for item_id, quantity in items if n == 0 else ():
            mla = f"MLA{item_id}"
            w.db.add(
                MlOrderItemOps(order_id=order_id, item_id=mla, title="Título demo", quantity=quantity, unit_price=1)
            )
            w.db.add(
                MlOrderItemCosto(
                    order_id=order_id,
                    item_id=mla,
                    producto_item_id=item_id,
                    costo_origen=1,
                    moneda="ARS",
                    costo_unitario_ars=1,
                    iva_pct=21,
                    precio_unitario=1,
                    fuente="demo",
                )
            )
    if more.get("label", True):
        scanned = more.get("scanned", datetime.fromisoformat(LEFT))
        w.db.add(
            EtiquetaEnvio(
                shipping_id=str(sid),
                fecha_envio=date(2026, 12, 28),
                logistica_id=w.fast.id,
                pistoleado_at=scanned,
                pistoleado_operador_id=w.operator.id if scanned else None,
            )
        )
    w.db.flush()


def _serial(w, sid, serial, item_id=CABLE, *, by="order", sale=True) -> None:
    """In GBP's copy; with `sale`, in the order or the invoice of that parcel."""
    w.serial += 1
    n = w.serial
    w.db.add(TbItemSerial(comp_id=1, is_id=n, bra_id=1, item_id=item_id, is_serial=serial))
    if sale:
        mlo = sid % 1000
        if w.db.get(MercadoLibreOrderHeader, mlo) is None:
            w.db.add(MercadoLibreOrderHeader(comp_id=1, mlo_id=mlo, mlorder_id=str(sid * 10)))
            w.db.add(SaleOrderHeader(comp_id=1, bra_id=1, soh_id=mlo, mlo_id=mlo))
            w.db.add(CommercialTransaction(comp_id=1, bra_id=1, ct_transaction=mlo, mlo_id=mlo))
        if by == "order":
            w.db.add(TbSaleOrderSerial(comp_id=1, bra_id=1, sose_id=n, soh_id=mlo, is_id=n))
        else:
            w.db.add(TbItemTransactionSerial(comp_id=1, bra_id=1, its_id=n, ct_transaction=mlo, is_id=n))
    w.db.flush()


def _scan(w, code, current=None) -> dict:
    r = w.client.post(f"{URL}/scan", json={"code": str(code), "current": str(current) if current else None})
    assert r.status_code == 200, r.text
    return r.json()


def _post(w, path, expected=200, **data) -> dict:
    r = w.client.post(f"{URL}{path}", json=data)
    assert r.status_code == expected, r.text
    return r.json()


def _list(w, view="waiting", **filters) -> dict:
    r = w.client.get(URL, params={"view": view, **filters})
    assert r.status_code == 200, r.text
    return r.json()


def _ids(w, view="waiting", **filters) -> list[int]:
    return sorted(int(p["shipping_id"]) for p in _list(w, view, **filters)["parcels"])


def _label(w, sid=A) -> EtiquetaEnvio:
    query = select(EtiquetaEnvio).where(EtiquetaEnvio.shipping_id == str(sid))
    return w.db.scalar(query.execution_options(populate_existing=True))


def _marks(w) -> list[tuple]:
    rows = w.db.scalars(
        select(CancelledParcelMark).order_by(CancelledParcelMark.id).execution_options(populate_existing=True)
    )
    return [(m.shipping_id and int(m.shipping_id), m.kind, m.undone_at is None) for m in rows]


# --- Which ones are out --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("how", "expected"),
    [
        ({}, "scan"),
        ({"shipped": LEFT}, "shipped"),
        ({"shipped": LEFT, "visited": LEFT}, "visited"),
        ({"shipped": LEFT, "label": False}, "shipped"),
        ({"status": "not_delivered"}, "scan"),
        ({"orders": ("cancelled", "cancelled")}, "scan"),
        # Not out, or it has to be delivered, or it was.
        ({"scanned": None}, None),
        ({"label": False}, None),
        ({"orders": ("cancelled", "paid"), "status": "shipped"}, None),
        ({"orders": ("paid",), "status": "shipped"}, None),
        ({"status": "delivered"}, None),
        ({"type": "cross_docking"}, None),
    ],
)
def test_which_ones_are_out(world, how, expected) -> None:
    _parcel(world, **how)
    found = parcels.find(world.db)
    assert [p.exit for p in found] == ([expected] if expected else [])
    assert _ids(world) == ([A] if expected else [])


@pytest.mark.parametrize(
    ("left", "cancelled", "old"),
    [
        ("2026-12-27T20:00:00.000-03:00", "2026-12-27T21:00:00.000-03:00", True),
        # Owner: one that left before and was cancelled this week does get in.
        ("2026-12-20T10:00:00.000-03:00", "2026-12-28T00:00:00.000-03:00", False),
        ("2026-12-28T09:00:00.000-03:00", "2026-12-20T00:00:00.000-03:00", False),
    ],
)
def test_since_when_it_is_expected(world, left, cancelled, old) -> None:
    _parcel(world, scanned=datetime.fromisoformat(left), cancelled=cancelled)
    [parcel] = parcels.find(world.db)
    assert (parcel.since, parcel.is_old) == (max(map(datetime.fromisoformat, (left, cancelled))), old)
    assert (_ids(world), _ids(world, "old")) == (([], [A]) if old else ([A], []))
    assert _list(world)["counts"]["waiting"] == (0 if old else 1)


def test_one_without_a_date_we_can_read_does_not_take_the_list_down(world) -> None:
    _parcel(world, label=False, shipped="?", cancelled="?")
    _parcel(world, B)
    assert (_ids(world), _ids(world, "old")) == ([B], [A])


def test_an_old_one_is_only_information(world) -> None:
    long_ago = datetime(2026, 10, 1, tzinfo=UTC)
    _parcel(world, scanned=long_ago, cancelled=long_ago.isoformat())
    [shown] = _list(world, "old")["parcels"]
    assert (shown["old"], shown["suggest_lost"]) == (True, False)
    counts = _list(world, "old")["counts"]
    assert [counts[k] for k in ("waiting", "late", "suggest_lost", "lost")] == [0, 0, 0, 0]
    assert "28/12" in _post(world, "/lost", 409, shipping_ids=[str(A)])["error"]["message"]
    # Scanning it works all the same.
    answer = _scan(world, A)
    assert (answer["kind"], answer["title"]) == ("back", f"Volvió el envío {A}, uno de los viejos")
    assert (_ids(world, "old"), _ids(world, "back")) == ([], [A])


def test_the_messenger_is_the_one_who_took_it(world) -> None:
    _parcel(world)
    _parcel(world, B)
    scanned = datetime.fromisoformat(LEFT)
    for sid, when, old, new in (
        (A, scanned - timedelta(hours=1), None, world.fast.id),
        (A, scanned + timedelta(hours=5), world.fast.id, world.other.id),
        (B, scanned - timedelta(hours=1), world.other.id, world.fast.id),
    ):
        world.db.add(
            EtiquetaEnvioLogisticaHistorial(
                shipping_id=str(sid), logistica_anterior_id=old, logistica_nueva_id=new, cambiado_en=when
            )
        )
    _label(world).logistica_id = world.other.id
    world.db.flush()
    shown = {int(p["shipping_id"]): p for p in _list(world)["parcels"]}
    assert (shown[A]["carrier"]["name"], shown[A]["now_with"]["name"]) == ("Rápida Demo", "Otra Demo")
    assert (shown[B]["carrier"]["name"], shown[B]["now_with"]) == ("Rápida Demo", None)
    assert shown[A]["scanned_by"] == "Depósito Demo"
    assert _ids(world, carrier_id=world.fast.id) == [A, B]
    assert _ids(world, carrier_id=world.other.id) == []


def test_the_filters(world) -> None:
    _parcel(world)
    _parcel(world, B, shipped=LEFT, label=False, items=((MOUSE, 1),))
    _serial(world, A, "SERIE-DEMO-1")
    assert _ids(world) == [A, B]
    assert (_ids(world, unsure=True), _ids(world, unsure=False)) == ([A], [B])
    assert _ids(world, carrier_id=0) == [B]
    assert [_ids(world, search=s) for s in ("mouse", "serie-demo-1", str(A), f"C{CABLE} cable", "nada")] == [
        [B],
        [A],
        [A],
        [A],
        [],
    ]


def test_late_and_the_suggestion_to_give_it_up(world) -> None:
    _parcel(world)
    since = datetime.fromisoformat(CANCELLED)
    for days, late, suggest in ((6, 0, 0), (7, 1, 0), (29, 1, 0), (30, 1, 1)):
        out = board.read(world.db, "waiting", board.Filters(), since + timedelta(days=days))
        assert (out.counts.late, out.counts.suggest_lost) == (late, suggest)
        assert (out.parcels[0].days, out.parcels[0].suggest_lost) == (days, bool(suggest))
        # It only suggests.
        assert out.counts.lost == 0


# --- What it carries -----------------------------------------------------------------------------------------------


def test_the_serials_of_the_invoice_win_over_those_of_the_order(world) -> None:
    _parcel(world)
    _serial(world, A, "DE-PEDIDO")
    found = parcels.find(world.db)
    assert contents.read(world.db, found)[str(A)].products[0].serials == ["DE-PEDIDO"]
    _serial(world, A, "DE-FACTURA", by="invoice")
    assert contents.read(world.db, found)[str(A)].products[0].serials == ["DE-FACTURA"]


def test_the_parts_of_a_combo_are_one_box(world) -> None:
    _parcel(world)
    world.db.add(TBItem(comp_id=1, item_id=9001, item_code="PARTE", item_desc="Disco demo"))
    _serial(world, A, "PARTE-1", item_id=9001)
    _serial(world, A, "PARTE-2", item_id=9001)
    inside = contents.read(world.db, parcels.find(world.db))[str(A)]
    assert [(p.name, p.is_part, p.serials) for p in inside.products] == [
        ("Cable demo", False, []),
        ("Disco demo", True, ["PARTE-1", "PARTE-2"]),
    ]
    assert _scan(world, "PARTE-2")["kind"] == "back"


def test_a_combo_sold_with_something_else_is_two_things_to_read(world) -> None:
    """Two serials of the same combo are one of them. Another parcel sells that part on its own: its name stays."""
    world.db.add(TBItem(comp_id=1, item_id=9001, item_code="PARTE", item_desc="Disco demo"))
    world.db.execute(insert(ComboComponente.__table__).values(combo_item_id=MOUSE, componente_item_id=9001, cantidad=2))
    _parcel(world, items=((CABLE, 1), (MOUSE, 1)))
    _parcel(world, B, items=((9001, 1),))
    _serial(world, A, "PARTE-1", item_id=9001)
    _serial(world, A, "PARTE-2", item_id=9001)
    shown = next(p for p in _list(world)["parcels"] if p["shipping_id"] == str(A))
    assert (shown["units"], shown["products"][-1]["name"]) == (2, "Disco demo")
    assert _scan(world, "PARTE-1")["title"] == "Van 1 de 2: Disco demo"
    assert _scan(world, "PARTE-2")["title"] == "De Disco demo ya están todas"
    assert _ids(world) == [A, B]
    assert _post(world, f"/{A}/return", method="ean", code_read=f"C{CABLE}")["kind"] == "back"


# --- Scanning ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", [str(A), f'{{"id":"{A}","sender_id":1}}', f'{{"shipping_id":{A}}}'])
def test_the_label_records_at_once(world, code) -> None:
    _parcel(world)
    answer = _scan(world, code)
    assert (answer["kind"], answer["title"]) == ("back", f"Volvió el envío {A}")
    assert answer["parcel"]["carrier"]["name"] == "Rápida Demo"
    assert answer["parcel"]["back"]["method"] == ("typed" if code == str(A) else "label")
    label = _label(world)
    assert (label.retornado, label.retornado_usuario_id) == (True, world.user.id)
    assert (_ids(world), _ids(world, "back")) == ([], [A])
    assert _list(world)["counts"]["back_today"] == 1
    again = _scan(world, code)
    assert (again["kind"], again["title"]) == ("already", "Ese envío ya había vuelto")
    assert "Operador Demo" in again["text"]
    assert _marks(world) == [(A, "returned", True)]


def test_a_piece_of_a_torn_label_asks(world) -> None:
    _parcel(world)
    answer = _scan(world, "0011")
    assert (answer["kind"], answer["method"], len(answer["choices"])) == ("choose", "typed", 1)
    assert _marks(world) == []


def test_the_serial_records_at_once(world) -> None:
    _parcel(world)
    _parcel(world, B)
    _serial(world, B, "SN-DEMO-9")
    answer = _scan(world, "sn-demo-9")
    assert (answer["kind"], answer["parcel"]["shipping_id"]) == ("back", str(B))
    assert (answer["parcel"]["back"]["method"], answer["parcel"]["back"]["serial_read"]) == ("serial", True)
    assert _ids(world) == [A]
    assert _scan(world, "SN-DEMO-9")["kind"] == "already"


@pytest.mark.parametrize("how_many", [1, 2])
def test_an_ean_always_asks_which_sale(world, how_many) -> None:
    for sid in (A, B)[:how_many]:
        _parcel(world, sid)
    answer = _scan(world, f"C{CABLE}")
    assert (answer["kind"], answer["method"], len(answer["choices"])) == ("choose", "ean", how_many)
    assert all(c["carrier"]["name"] == "Rápida Demo" for c in answer["choices"])
    assert _marks(world) == []
    done = _post(world, f"/{A}/return", method="ean", code_read=f"C{CABLE}", chosen_among=how_many)
    assert (done["kind"], done["parcel"]["back"]["method"]) == ("back", "ean")
    assert done["parcel"]["back"]["chosen_among"] == how_many


def test_several_units_are_read_one_by_one(world) -> None:
    _parcel(world, items=((CABLE, 2),))
    _serial(world, A, "U-1")
    _serial(world, A, "U-2")
    first = _scan(world, "U-1")
    assert (first["kind"], first["title"]) == ("progress", "Van 1 de 2: Cable demo")
    twice = _scan(world, "U-1")
    assert (twice["kind"], twice["title"]) == ("progress", "Esa serie ya la leíste")
    assert (_ids(world), _label(world).retornado) == ([A], None)
    assert _scan(world, "U-2")["kind"] == "back"
    assert _ids(world, "back") == [A]


def test_what_is_told_with_a_chosen_sale_is_kept(world) -> None:
    _parcel(world, items=((CABLE, 2),))
    first = _post(world, f"/{A}/return", method="ean", code_read=f"C{CABLE}", chosen_among=2, note="Caja abierta")
    assert first["kind"] == "progress"
    back = _post(world, f"/{A}/return", method="ean", code_read=f"C{CABLE}", note="Sin cinta")["parcel"]["back"]
    assert (back["note"], back["chosen_among"]) == ("Caja abierta. Sin cinta", 2)


def test_somebody_says_that_the_rest_did_not_come(world) -> None:
    _parcel(world, items=((CABLE, 2),))
    _serial(world, A, "U-1")
    _scan(world, "U-1")
    done = _post(world, f"/{A}/return", condition="incomplete", note="Falta uno")
    assert (done["tone"], done["parcel"]["back"]["condition"]) == ("warning", "incomplete")
    assert done["parcel"]["units_read"] == 1


def test_the_serial_after_the_label_confirms_the_unit(world) -> None:
    _parcel(world)
    _serial(world, A, "SN-1")
    assert "pistoleá la serie" in _scan(world, A)["text"]
    answer = _scan(world, "SN-1", current=A)
    assert (answer["title"], answer["parcel"]["back"]["serial_read"]) == ("Serie correcta", True)
    assert _marks(world) == [(A, "returned", True), (A, "unit", True)]


@pytest.mark.parametrize("after_the_label", [False, True])
def test_another_unit_of_the_same_product_needs_a_person(world, after_the_label) -> None:
    _parcel(world)
    _serial(world, A, "LA-QUE-SALIO")
    _serial(world, A, "OTRA", sale=False)
    answer = _scan(world, "OTRA")
    assert (answer["kind"], answer["tone"]) == ("other_serial", "error")
    assert "LA-QUE-SALIO" in answer["text"] and "OTRA" in answer["text"]
    assert _marks(world) == []
    if after_the_label:
        _scan(world, A)
        assert _scan(world, "OTRA", current=A)["kind"] == "other_serial"
    done = _post(world, f"/{A}/return", method="serial", code_read="OTRA", serial="OTRA", condition="other_serial")
    assert (done["tone"], done["parcel"]["back"]["other_serial"]) == ("warning", "OTRA")


def test_the_serial_of_the_next_box_is_not_another_unit_of_the_last_one(world) -> None:
    _parcel(world)
    _parcel(world, B)
    _serial(world, A, "DE-A")
    _serial(world, B, "DE-B")
    _scan(world, A)
    answer = _scan(world, "DE-B", current=A)
    assert (answer["kind"], answer["parcel"]["shipping_id"]) == ("back", str(B))
    assert _ids(world, "back") == [A, B]


def test_the_serial_of_one_that_came_back_is_not_another_unit_of_the_last_one(world) -> None:
    for sid, serial in ((A, "DE-A"), (B, "DE-B")):
        _parcel(world, sid)
        _serial(world, sid, serial)
    _scan(world, "DE-B")
    _scan(world, A)
    answer = _scan(world, "DE-B", current=A)
    assert (answer["kind"], answer["parcel"]["shipping_id"]) == ("already", str(B))


def test_an_ean_after_a_label_may_be_of_the_next_box(world) -> None:
    """It says of which parcel it took it, and the screen offers to read it as another box: the same code, alone."""
    _parcel(world)
    _parcel(world, B)
    _scan(world, A)
    for title in ("Es el producto correcto", "De Cable demo ya están todas"):
        answer = _scan(world, f"C{CABLE}", current=A)
        assert (answer["kind"], answer["title"], answer["maybe_another_box"]) == ("back", title, True)
        assert "Si es otra caja" in answer["text"] and str(A) in answer["text"]
    again = _scan(world, f"C{CABLE}")
    assert (again["kind"], [c["shipping_id"] for c in again["choices"]]) == ("choose", [str(B)])


def _units_read(w, sid=A) -> int:
    return next(p["units_read"] for p in _list(w, "back")["parcels"] if p["shipping_id"] == str(sid))


def _another_box(w, answer) -> dict:
    """What the button "Es otra caja" sends."""
    r = w.client.post(f"{URL}/scan", json={"code": f"C{CABLE}", "of_another_box": answer["unit_id"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_another_box_takes_off_only_the_unit_that_reading_wrote(world) -> None:
    _parcel(world, items=((CABLE, 2),))
    _parcel(world, B)
    _scan(world, A)
    _scan(world, f"C{CABLE}", current=A)
    of_b = _scan(world, f"C{CABLE}", current=A)
    assert _units_read(world) == 2
    assert [c["shipping_id"] for c in _another_box(world, of_b)["choices"]] == [str(B)]
    assert _units_read(world) == 1
    # Pressed twice, nothing more goes.
    _another_box(world, of_b)
    assert _units_read(world) == 1
    # With all of them read, this reading wrote nothing: there is nothing to take off.
    assert _scan(world, f"C{CABLE}", current=A)["unit_id"] is not None
    full = _scan(world, f"C{CABLE}", current=A)
    assert (full["title"], full["unit_id"]) == ("De Cable demo ya están todas", None)
    _another_box(world, full)
    assert _units_read(world) == 2


def test_another_box_takes_off_nothing_but_a_unit_of_that_code(world) -> None:
    _parcel(world)
    _parcel(world, B, items=((MOUSE, 1),))
    _scan(world, A)
    _scan(world, B)
    of_mouse = _scan(world, f"C{MOUSE}", current=B)
    back = world.db.scalar(select(CancelledParcelMark.id).where(CancelledParcelMark.shipping_id == str(A)))
    before = _marks(world)
    for wrong in (back, of_mouse["unit_id"], 999_999):
        _another_box(world, {"unit_id": wrong})
    assert _marks(world) == before


@pytest.mark.parametrize("code", ["²" * 9, "٤" * 9])
def test_digits_that_are_not_ours_are_no_number(world, code) -> None:
    assert _scan(world, code)["kind"] == "unknown"
    _post(world, f"/{code}/return", 409)


def test_a_code_with_a_nul_is_refused(world) -> None:
    _post(world, "/scan", 422, code="AB\x00CD")
    _post(world, f"/{A}/return", 422, serial="AB\x00CD")
    _post(world, "/A%00B/return", 422)


def test_one_that_is_not_cancelled(world) -> None:
    _parcel(world, orders=("paid",), status="shipped")
    answer = _scan(world, A)
    assert (answer["kind"], answer["title"], answer["can_mark"]) == (
        "not_cancelled",
        "Ese envío no está cancelado",
        True,
    )
    assert "En camino" in answer["text"]
    assert _label(world).retornado is None
    assert _post(world, f"/{A}/return", method="typed")["title"] == f"Retornado: {A}"
    assert _label(world).retornado is True
    assert _scan(world, A)["kind"] == "already"


def test_what_nobody_knows_is_not_lost(world) -> None:
    _parcel(world)
    assert _scan(world, "NADIE-LO-CONOCE")["kind"] == "unknown"
    known = _scan(world, f"C{MOUSE}")
    assert (known["kind"], known["title"]) == ("unknown", "Ese producto no está en ningún envío cancelado")
    _post(world, "/loose", 422)
    _post(world, "/loose", code="NADIE-LO-CONOCE", note="Caja sin etiqueta")
    [loose] = _list(world, "loose")["loose"]
    assert (loose["code_read"], loose["note"], loose["by"]) == ("NADIE-LO-CONOCE", "Caja sin etiqueta", "Operador Demo")
    _post(world, f"/loose/{loose['id']}/assign", shipping_id=str(A))
    assert (_ids(world, "back"), _list(world, "loose")["total"]) == ([A], 0)
    _post(world, f"/loose/{loose['id']}/assign", 409, shipping_id=str(A))
    # Taking the return off leaves it again of nobody knows which one.
    _post(world, f"/{A}/undo", kind="returned")
    assert (_ids(world), _list(world, "loose")["total"]) == ([A], 1)
    _post(world, f"/loose/{loose['id']}/undo")
    assert _list(world, "loose")["total"] == 0


# --- What people mark ----------------------------------------------------------------------------------------------


def test_looking_for_something_without_a_parcel(world) -> None:
    world.db.add(TBItem(comp_id=1, item_id=MOUSE, item_code=f"C{MOUSE}", item_desc="Mouse demo"))
    _post(world, "/loose", code="NADIE-LO-CONOCE", note="Caja negra")
    _post(world, "/loose", code=f"C{MOUSE}")

    def found(search: str) -> tuple:
        shown = _list(world, "loose", search=search)
        assert shown["counts"]["loose"] == 2
        return shown["total"], [x["code_read"] for x in shown["loose"]]

    assert found("caja NADIE") == (1, ["NADIE-LO-CONOCE"])
    assert found("mouse") == (1, [f"C{MOUSE}"])
    assert found("otra cosa") == (0, [])
    for name in ("carrier_id", "unsure", "invoiced", "covered", "to_settle", "late", "suggest_lost", "today"):
        r = world.client.get(URL, params={"view": "loose", name: 1})
        assert (r.status_code, name) == (422, name)


def test_taking_a_return_off(world) -> None:
    _parcel(world)
    _serial(world, A, "SN-1")
    _scan(world, "SN-1")
    assert _post(world, f"/{A}/undo", kind="returned") == {"changed": 1}
    label = _label(world)
    assert (label.retornado, label.retornado_at, label.retornado_usuario_id) == (None, None, None)
    # Nothing is deleted, and its units are read again.
    assert _marks(world) == [(A, "unit", False), (A, "returned", False)]
    assert _scan(world, "SN-1")["kind"] == "back"


def test_how_it_came_is_told_afterwards(world) -> None:
    _parcel(world)
    _scan(world, A)
    assert _post(world, f"/{A}/return", condition="broken", note="Golpeada")["tone"] == "warning"
    [shown] = _list(world, "back")["parcels"]
    assert (shown["back"]["condition"], shown["back"]["note"], shown["back"]["method"]) == (
        "broken",
        "Golpeada",
        "typed",
    )
    assert _marks(world) == [(A, "returned", False), (A, "returned", True)]


def test_lost_invoiced_and_covered(world) -> None:
    for sid in (A, B, C):
        _parcel(world, sid)
    _post(world, "/charge", 409, shipping_ids=[str(A)], kind="invoiced")
    assert _post(world, "/lost", shipping_ids=[str(A), str(B)], note="No responden") == {"changed": 2}
    assert _post(world, "/lost", shipping_ids=[str(A)]) == {"changed": 0}
    out = _list(world, "lost")
    assert (_ids(world), out["counts"]["lost"]) == ([C], 2)
    assert (out["to_invoice"][0]["carrier"]["name"], out["to_invoice"][0]["parcels"]) == ("Rápida Demo", 2)
    assert _post(world, "/charge", shipping_ids=[str(A)], kind="invoiced") == {"changed": 1}
    out = _list(world, "lost")
    assert (out["to_invoice"][0]["parcels"], out["to_cover"][0]["parcels"]) == (1, 1)
    # Covered without an invoice is allowed.
    _post(world, "/charge", shipping_ids=[str(A), str(B)], kind="covered")
    out = _list(world, "lost")
    assert (out["to_invoice"], out["to_cover"]) == ([], [])
    assert _ids(world, "lost", invoiced=False) == [B]
    assert _ids(world, "lost", covered=True) == [A, B]
    assert "quitale esa marca" in _post(world, f"/{A}/undo", 409, kind="lost")["error"]["message"]
    assert _post(world, "/charge", shipping_ids=[str(A), str(B)], kind="covered", on=False) == {"changed": 2}
    assert _post(world, f"/{B}/undo", kind="lost") == {"changed": 1}
    assert _ids(world) == [B, C]


def test_a_lost_one_turns_up(world) -> None:
    _parcel(world)
    _post(world, "/lost", shipping_ids=[str(A)])
    for kind in ("invoiced", "covered"):
        _post(world, "/charge", shipping_ids=[str(A)], kind=kind)
    answer = _scan(world, A)
    assert (answer["kind"], answer["title"]) == ("back", "Apareció: estaba como extraviado")
    assert "facturado a la mensajería" in answer["settle"] and "cubierto por ellos" in answer["settle"]
    [shown] = _list(world, "back", to_settle=True)["parcels"]
    assert shown["back"]["was_lost"]["by"] == "Operador Demo"
    # The marks stay until somebody settles it with them.
    assert bool(shown["invoiced"] and shown["covered"])
    assert (_ids(world, "lost"), _list(world)["counts"]["to_settle"]) == ([], 1)
    for kind in ("invoiced", "covered"):
        _post(world, "/charge", shipping_ids=[str(A)], kind=kind, on=False)
    assert (_ids(world, "back", to_settle=True), _ids(world, "back")) == ([], [A])
    # By mistake: it is lost again.
    _post(world, f"/{A}/undo", kind="returned")
    assert _ids(world, "lost") == [A]


@pytest.mark.parametrize("came_back", [False, True])
def test_one_already_charged_that_ml_delivers_stays_until_it_is_settled(world, came_back) -> None:
    """Never hide money already claimed."""
    _parcel(world)
    _parcel(world, B)
    _post(world, "/lost", shipping_ids=[str(A), str(B)])
    _post(world, "/charge", shipping_ids=[str(A)], kind="invoiced")
    if came_back:
        _scan(world, A)
    world.db.get(MlShipmentOps, A).status = "delivered"
    world.db.flush()
    view = "back" if came_back else "lost"
    shown = _list(world, view)
    assert (shown["parcels"][0]["shipping_id"], shown["parcels"][0]["delivered"]) == (str(A), "ml")
    # There is nothing more to claim for it, and it cannot come back.
    assert (shown["to_cover"], A in _ids(world, "open")) == ([], False)
    if not came_back:
        assert _ids(world, "lost") == [A, B]
        assert _scan(world, A)["title"] == "Ese envío se entregó"
        error = _post(world, "/charge", 409, shipping_ids=[str(A)], kind="covered")["error"]
        assert "figura como entregado" in error["message"]
    _post(world, "/charge", shipping_ids=[str(A)], kind="invoiced", on=False)
    assert A not in _ids(world, view)


def test_a_lost_one_nobody_charged_that_ml_delivers_is_in_no_list(world) -> None:
    _parcel(world)
    _post(world, "/lost", shipping_ids=[str(A)])
    world.db.get(MlShipmentOps, A).status = "delivered"
    world.db.flush()
    assert [_ids(world, view) for view in ("waiting", "lost", "back", "open")] == [[], [], [], []]


@pytest.mark.parametrize("many", [False, True])
def test_the_button_retornado_of_seguimiento_says_the_same(world, many) -> None:
    _parcel(world)

    def press(on: bool) -> None:
        base = "/api/etiquetas-envio"
        if many:
            data = {"shipping_ids": [str(A)], "retornado": on}
            r = world.client.put(f"{base}/retornado-masivo", json=data)
        else:
            r = world.client.put(f"{base}/{A}/retornado", params={"retornado": on})
        assert r.status_code == 200, r.text

    press(True)
    assert _ids(world, "back") == [A]
    assert _marks(world) == [(A, "returned", True)]
    press(True)
    assert _marks(world) == [(A, "returned", True)]
    press(False)
    assert (_ids(world), _marks(world)) == ([A], [(A, "returned", False)])


@pytest.mark.parametrize("many", [False, True])
def test_the_button_retornado_waits_its_turn_before_touching_the_label(world, many) -> None:
    """This screen takes the parcel's turn and then its label: the other way round they would block each other."""
    _parcel(world)
    ran: list[str] = []
    connection = world.db.connection()
    event.listen(connection, "before_cursor_execute", lambda _c, _cur, sql, *_: ran.append(sql))
    base = "/api/etiquetas-envio"
    if many:
        r = world.client.put(f"{base}/retornado-masivo", json={"shipping_ids": [str(A)], "retornado": True})
    else:
        r = world.client.put(f"{base}/{A}/retornado")
    assert r.status_code == 200, r.text
    turn = next(i for i, sql in enumerate(ran) if "pg_advisory_xact_lock" in sql)
    label = next(i for i, sql in enumerate(ran) if "etiquetas_envio" in sql)
    assert turn < label


# --- Ventas por fuera ----------------------------------------------------------------------------------------------


@pytest.fixture()
def sale(world):
    world.user._permisos_cache = {PERMISO, SEE, WRITE}
    number = _guardar(world.client)["id"]
    world.db.add(
        EtiquetaEnvio(
            shipping_id="MAN_DEMO_1",
            fecha_envio=date(2026, 12, 28),
            es_manual=True,
            manual_status="ready_to_ship",
            sale_order_id=number,
            logistica_id=world.fast.id,
        )
    )
    world.db.flush()
    return number


@pytest.mark.parametrize(
    ("annulled", "status", "scanned", "expected"),
    [
        (True, "ready_to_ship", True, "scan"),
        (True, "shipped", False, "sent"),
        (True, "ready_to_ship", False, None),
        (True, "delivered", True, None),
        (False, "shipped", True, None),
    ],
)
def test_the_shipment_of_an_annulled_sale(world, sale, annulled, status, scanned, expected) -> None:
    label = _label(world, "MAN_DEMO_1")
    label.manual_status = status
    label.pistoleado_at = NOW if scanned else None
    if annulled:
        world.db.get(VentaPedido, sale).estado = ANULADO
    world.db.flush()
    shown = _list(world)["parcels"]
    assert [(p["shipping_id"], p["exit"]) for p in shown] == ([("MAN_DEMO_1", expected)] if expected else [])
    if expected:
        assert shown[0]["sale"] == f"por fuera N° {sale}"
        assert [(p["name"], p["quantity"]) for p in shown[0]["products"]] == [("Cable demo", 3), ("Mouse demo", 1)]
        assert _scan(world, "man_demo_1")["kind"] == "back"
        assert _list(world, "back")["parcels"][0]["shipping_id"] == "MAN_DEMO_1"


# --- Who can -------------------------------------------------------------------------------------------------------


def test_a_charged_shipment_of_an_annulled_sale_marked_as_delivered_stays(world, sale) -> None:
    label = _label(world, "MAN_DEMO_1")
    label.manual_status = "shipped"
    world.db.get(VentaPedido, sale).estado = ANULADO
    world.db.flush()
    _post(world, "/lost", shipping_ids=["MAN_DEMO_1"])
    _post(world, "/charge", shipping_ids=["MAN_DEMO_1"], kind="invoiced")
    label.manual_status = "delivered"
    world.db.flush()
    [shown] = _list(world, "lost")["parcels"]
    assert (shown["shipping_id"], shown["delivered"]) == ("MAN_DEMO_1", "shipments")


def test_the_permissions(world) -> None:
    _parcel(world)
    world.user._permisos_cache = {SEE}
    assert _ids(world) == [A]
    for path, data in (
        ("/scan", {"code": str(A)}),
        ("/lost", {"shipping_ids": [str(A)]}),
        ("/charge", {"shipping_ids": [str(A)], "kind": "covered"}),
        ("/loose", {"code": "X"}),
        ("/loose/1/assign", {"shipping_id": str(A)}),
        ("/loose/1/undo", {}),
        (f"/{A}/return", {}),
        (f"/{A}/undo", {"kind": "returned"}),
    ):
        _post(world, path, 403, **data)
    world.user._permisos_cache = {WRITE}
    assert world.client.get(URL).status_code == 403
    _post(world, "/scan", 403, code=str(A))
    assert _marks(world) == []


def test_the_same_one_marked_twice_at_once_is_said(world, monkeypatch) -> None:
    """The database is what forbids it; the turn over each parcel only makes it rare."""
    _parcel(world)
    world.db.add(CancelledParcelMark(shipping_id=str(A), kind="lost", user_id=world.user.id))
    world.db.flush()
    monkeypatch.setattr(marks, "live", lambda *_: {})
    error = _post(world, "/lost", 409, shipping_ids=[str(A)])["error"]
    assert error["message"] == "Otra persona lo marcó recién. Actualizá la lista."
