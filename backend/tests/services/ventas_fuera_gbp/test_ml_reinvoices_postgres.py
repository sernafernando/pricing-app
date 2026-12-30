"""A Mercado Libre sale invoiced, credited and invoiced again counts once (`ventas_fuera_gbp.ml_reinvoices`): owner
30/12, "si la venta de ml tiene nota de credito no debería contar o no debería contar la refacturación por fuera".
Invented data, in the shape of the real case: two customer numbers of one buyer, a note without lines, orders at -1."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.models.mercadolibre_user_data import MercadoLibreUserData
from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_payments import MlPaymentOps
from app.models.sell_dirty import SellDirty
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.scripts.link_ml_reinvoices import run as link_past
from app.services.ml_daily_metrics.sales import _is_a_sale
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.ventas_fuera_gbp import ml_reinvoices
from app.services.ventas_fuera_gbp import operaciones as vivo
from app.services.ventas_fuera_gbp.vigencia import cuenta_en_metricas, cuenta_en_metricas_sql, vigente
from tests.scripts.test_metricas_fuera_tn_costo_si_postgres import MOUSE, STUBS, _run
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_gbp.test_operaciones_vivo_postgres import (
    CLIENTE,
    DESDE,
    DF_ML,
    DF_NC_A,
    TABLAS_VIVO,
    _cargar,
    _doc,
    _op,
    sesion,
)

pytestmark = pytest.mark.postgres

ELSEWHERE, STRANGER = 600, 700  # the customer number of the first invoice; somebody else
CUIT, OTHER_CUIT = "20123456786", "27999999990"
ORDER = 2_000_000_000_000_555
SOLD, CREDITED = datetime(2026, 10, 6, 10), datetime(2026, 10, 17, 10)
EXTRA = [MercadoLibreUserData.__table__, MlOrdersOps.__table__, MlPaymentOps.__table__, SellDirty.__table__]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_ml_again", [*TABLAS_VIVO, *EXTRA], STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    yield from sesion(engine)
    _run(engine, "TRUNCATE tb_mercadolibre_users_data, ml_orders_ops, ml_payments_ops, sell_dirty CASCADE")


@pytest.fixture
def case(engine: Engine, db: Session):
    """Sold and invoiced in Mercado Libre to one customer number, credited there, and invoiced again to another one of
    the same buyer. Returns the `ct_transaction` of the three."""
    _run(engine, "UPDATE tb_customer SET cust_taxnumber = :c WHERE cust_id = :id", c=CUIT, id=CLIENTE)
    for cust, number in ((ELSEWHERE, OTHER_CUIT), (STRANGER, "20111111112")):
        _run(
            engine,
            "INSERT INTO tb_customer (comp_id, cust_id, cust_name, cust_taxnumber) VALUES (1, :id, 'X', :c)",
            id=cust,
            c=number,
        )
    _sale(engine, ORDER, mlo_id=555)
    # As in GBP: the seller of the Mercado Libre invoices is not of por fuera.
    _run(engine, "INSERT INTO vendedores_excluidos (sm_id) VALUES (99)")

    def build(
        *,
        old_customer: int = ELSEWHERE,
        new_customer: int = CLIENTE,
        days: int = 0,
        price: str = "1000",
        note: bool = True,
        order: int = -1,
    ) -> tuple[int, Optional[int], int]:
        old, _ = _doc(engine, [{"item": MOUSE, "precio": "1000"}], df=DF_ML, sm=99, dia=SOLD)
        _set(engine, old, cust_id=old_customer, mlo_id=555, ct_soh_id=-1)
        credit = None
        if note:
            credit, _ = _doc(engine, [], df=DF_NC_A, sd=3, sm=99, total="1210", dia=CREDITED)
            _set(engine, credit, cust_id=old_customer, ct_soh_id=-1)
        new, _ = _doc(engine, [{"item": MOUSE, "precio": price}], dia=CREDITED + timedelta(days=days))
        _set(engine, new, cust_id=new_customer, ct_soh_id=order, mlo_id=-1)
        return old, credit, new

    return build


def _set(engine: Engine, ct: int, **values: object) -> None:
    _run(
        engine,
        f"UPDATE tb_commercial_transactions SET {', '.join(f'{k} = :{k}' for k in values)} WHERE ct_transaction = :ct",
        ct=ct,
        **values,
    )


def _sale(engine: Engine, order: int, *, mlo_id: int, status: str = "paid", payment: str = "approved") -> None:
    _run(
        engine,
        "INSERT INTO tb_mercadolibre_orders_header (comp_id, mlo_id, mluser_id, mlorder_id) VALUES (1, :m, :m, :o)",
        m=mlo_id,
        o=str(order),
    )
    _run(
        engine,
        "INSERT INTO tb_mercadolibre_users_data (mluser_id, billing_doc_number) VALUES (:m, :d)",
        m=mlo_id,
        d=CUIT,
    )
    with Session(engine) as s:
        s.add(MlOrdersOps(order_id=order, seller_id=1, ml_last_updated=datetime.now(UTC), status=status))
        s.add(MlPaymentOps(payment_id=order, order_id=order, status=payment, date_approved=datetime.now(UTC)))
        s.commit()


def _state(db: Session, ct: int) -> tuple[bool, Optional[str], Optional[list]]:
    op = _op(db, ct)
    link = op.ml_reinvoice
    return op.counted_in_ml, link and link["doubt"], link and link["orders"]


def _adds(db: Session, ct: int) -> bool:
    """In both spellings of the rule, which every reader uses; the operation is always in force."""
    op = VentaFueraOperacion
    orm = db.scalar(select(cuenta_en_metricas(op.origen, op.fecha)).where(op.ct_transaction == ct))
    raw = db.scalar(
        text(f"SELECT {cuenta_en_metricas_sql('o')} FROM ventas_fuera_operaciones o WHERE o.ct_transaction = :ct"),
        {"ct": ct},
    )
    assert orm == raw
    assert db.scalar(select(vigente(op.origen, op.fecha)).where(op.ct_transaction == ct))
    return orm


def test_the_real_case_counts_once_in_mercado_libre(db: Session, case) -> None:
    old, _, new = case()
    _cargar(db)
    assert _state(db, new) == (True, None, [str(ORDER)])
    assert not _adds(db, new)
    assert _op(db, old) is None or _op(db, old).ml_reinvoice is None


def test_the_same_customer_number_is_the_same_sale(db: Session, case) -> None:
    _, _, new = case(old_customer=CLIENTE)
    _cargar(db)
    assert _state(db, new)[:2] == (True, None)


@pytest.mark.parametrize("status,payment", [("cancelled", "refunded"), ("paid", "refunded"), ("paid", "charged_back")])
def test_when_the_sale_no_longer_counts_the_new_invoice_does(engine, db: Session, case, status, payment) -> None:
    """Never both out: also when it happens after the invoice left the loaded dates, and back again."""
    _, _, new = case()
    _cargar(db)
    assert not _adds(db, new)
    far = date(2026, 12, 1)
    _run(engine, "UPDATE ml_orders_ops SET status = :s", s=status)
    _run(engine, "UPDATE ml_payments_ops SET status = :p", p=payment)
    ml_reinvoices.sync(db, far, far)
    db.commit()
    assert _adds(db, new)
    assert _state(db, new) == (False, None, [str(ORDER)])
    _run(engine, "UPDATE ml_orders_ops SET status = 'paid'")
    _run(engine, "UPDATE ml_payments_ops SET status = 'approved'")
    ml_reinvoices.sync(db, far, far)
    assert not _adds(db, new)


def test_a_cancelled_sale_that_mercado_libre_covered_still_counts_there(engine, db: Session, case) -> None:
    _, _, new = case()
    _run(engine, "UPDATE ml_orders_ops SET status = 'cancelled', covered_by_marketplace = true")
    _run(engine, "UPDATE ml_payments_ops SET status = 'refunded'")
    _cargar(db)
    assert not _adds(db, new)


def test_a_sale_that_metricas_does_not_have_leaves_the_new_invoice_adding(engine, db: Session, case) -> None:
    _, _, new = case()
    _run(engine, "DELETE FROM ml_orders_ops")
    _cargar(db)
    assert _adds(db, new)


def test_a_cart_counts_there_while_any_of_its_orders_does(engine, db: Session, case) -> None:
    """Whichever order is left, the cart adds in Mercado Libre; with both cancelled the new invoice does."""
    old, _, new = case()
    other = ORDER + 1
    _sale(engine, other, mlo_id=556)
    _run(engine, "UPDATE tb_item_transactions SET it_note2 = :n WHERE ct_transaction = :ct", n=f"Orden#{other}", ct=old)

    def cancel(*orders: int) -> None:
        for order in (ORDER, other):
            status, payment = ("cancelled", "refunded") if order in orders else ("paid", "approved")
            _run(engine, "UPDATE ml_orders_ops SET status = :s WHERE order_id = :o", s=status, o=order)
            _run(engine, "UPDATE ml_payments_ops SET status = :p WHERE order_id = :o", p=payment, o=order)
        _cargar(db)

    cancel(other)
    assert _state(db, new) == (True, None, [str(ORDER), str(other)])
    assert not _adds(db, new)
    cancel(ORDER)
    assert not _adds(db, new)
    cancel(ORDER, other)
    assert _state(db, new)[0] is False and _adds(db, new)
    cancel()
    assert not _adds(db, new)


@pytest.mark.parametrize(
    "shape,doubt",
    [
        ({"new_customer": STRANGER}, "other_customer"),  # the next document, same total
        ({"price": "1400"}, "other_total"),
        ({"order": 77}, "own_order"),
        ({"days": 8}, "late"),
        ({"days": 7}, None),
    ],
)
def test_a_doubtful_one_keeps_adding_and_says_why(db: Session, case, shape, doubt) -> None:
    _, _, new = case(**shape)
    _cargar(db)
    assert _state(db, new) == (doubt is None, doubt, [str(ORDER)])
    assert _adds(db, new) == (doubt is not None)


@pytest.mark.parametrize("shape", [{"note": False}, {"days": 31}, {"new_customer": STRANGER, "price": "1400"}])
def test_a_second_purchase_is_no_case(db: Session, case, shape) -> None:
    _, _, new = case(**shape)
    until = date(2026, 11, 30)
    vivo.aplicar(db, vivo.planificar(db, DESDE, until), DESDE, until)
    db.commit()
    assert _state(db, new) == (False, None, None)
    assert _adds(db, new)


def test_a_stranger_with_the_same_total_later_is_no_case(engine: Engine, db: Session, case) -> None:
    case()
    for _ in range(3):
        _doc(engine, [{"item": MOUSE, "precio": "5"}], dia=CREDITED)
    far, _ = _doc(engine, [{"item": MOUSE, "precio": "1000"}], dia=CREDITED)
    _set(engine, far, cust_id=STRANGER)
    _cargar(db)
    assert _state(db, far) == (False, None, None)


def test_two_candidates_are_doubtful_also_when_por_fuera_leaves_one_out(engine: Engine, db: Session, case) -> None:
    _, _, new = case()
    twin, _ = _doc(engine, [{"item": MOUSE, "precio": "1000"}], sm=99, dia=CREDITED + timedelta(days=1))
    _set(engine, twin, sm_id=99)
    _cargar(db)
    assert _op(db, twin) is None
    assert _state(db, new)[:2] == (False, "several_candidates")


def test_a_note_that_may_credit_a_sale_of_por_fuera_is_doubtful(engine: Engine, db: Session, case) -> None:
    """The customer also bought the same outside Mercado Libre: the note may be of that one."""
    _doc(engine, [{"item": MOUSE, "precio": "1000"}], dia=SOLD)
    _, _, new = case(old_customer=CLIENTE)
    _cargar(db)
    assert _state(db, new)[:2] == (False, "several_candidates")


def test_a_note_por_fuera_has_already_lowers_it(engine: Engine, db: Session, case) -> None:
    old, _, new = case(note=False)
    credit, _ = _doc(engine, [{"item": MOUSE, "precio": "1000"}], df=DF_NC_A, sd=3, dia=CREDITED)
    _set(engine, credit, cust_id=ELSEWHERE)
    again, _ = _doc(engine, [{"item": MOUSE, "precio": "1000"}], dia=CREDITED)
    _cargar(db)
    assert _op(db, credit) is not None
    assert _state(db, again) == (False, None, None)


def test_a_case_that_is_no_longer_one_is_forgotten(engine: Engine, db: Session, case) -> None:
    _, credit, new = case()
    _cargar(db)
    assert not _adds(db, new)
    _run(
        engine, "UPDATE tb_commercial_transactions SET borrado_en_gbp_at = now() WHERE ct_transaction = :ct", ct=credit
    )
    _cargar(db)
    assert _state(db, new) == (False, None, None)
    assert _adds(db, new)


def test_the_past_ones_are_shown_first_and_stored_only_when_asked(engine: Engine, db: Session, case) -> None:
    _, _, new = case()
    _cargar(db)
    op_id = _op(db, new).id
    _run(engine, "UPDATE ventas_fuera_operaciones SET ml_reinvoice = NULL, counted_in_ml = false")
    db.rollback()
    line = f"operation {op_id}  2026-10-17  1210.00  sure: does not add"
    assert link_past(db, DESDE, date(2026, 10, 31), apply=False) == [line]
    assert _state(db, new) == (False, None, None)
    assert link_past(db, DESDE, date(2026, 10, 31), apply=True) == [line]
    assert _state(db, new)[:2] == (True, None)
    # Applied again it changes nothing, and says so.
    assert link_past(db, DESDE, date(2026, 10, 31), apply=False) == [f"{line}  (as it was)"]
    # Another range still shows what it would change there.
    _run(engine, "UPDATE ml_orders_ops SET status = 'cancelled'")
    db.rollback()
    [other] = link_past(db, date(2026, 12, 1), date(2026, 12, 2), apply=False)
    assert other.endswith("sure, but its sale does not count: adds")


def _figures(db: Session) -> tuple[int, int]:
    """What por fuera adds and subtracts: invoices and notes that count."""
    op = VentaFueraOperacion
    kinds = db.scalars(select(op.tipo).where(cuenta_en_metricas(op.origen, op.fecha))).all()
    return kinds.count("Fc"), kinds.count("Nc")


def test_credited_again_in_por_fuera_the_two_sides_still_add_one_sale(engine: Engine, db: Session, case) -> None:
    """The new invoice and its note cancel out there; invoiced a third time, the chain is still one sale."""
    _, _, new = case()
    _cargar(db)
    assert _figures(db) == (0, 0)
    note, _ = _doc(engine, [{"item": MOUSE, "precio": "1000"}], df=DF_NC_A, sd=3, dia=CREDITED)
    _cargar(db)
    assert _op(db, note) is not None
    assert _figures(db) == (1, 1)
    _doc(engine, [{"item": MOUSE, "precio": "1000"}], dia=CREDITED)
    _cargar(db)
    assert _figures(db) == (1, 1)
    assert not _adds(db, new)


def test_a_purchase_long_after_the_note_replaces_nothing(engine: Engine, db: Session, case) -> None:
    _, _, new = case()
    _doc(engine, [{"item": MOUSE, "precio": "1000"}], df=DF_NC_A, sd=3, dia=CREDITED)
    _doc(engine, [{"item": MOUSE, "precio": "1000"}], dia=CREDITED + timedelta(days=31))
    until = date(2026, 11, 30)
    vivo.aplicar(db, vivo.planificar(db, DESDE, until), DESDE, until)
    db.commit()
    assert _state(db, new) == (False, None, [str(ORDER)])
    assert _figures(db) == (2, 1)  # the later purchase; the first one and its note cancel out


@pytest.mark.parametrize(
    "later,figures",
    [
        ("IN", (1, 1)),  # another purchase, and the note is of that one
        ("NIN", (2, 2)),  # credited, invoiced again and credited: nothing replaces it any more
        ("INN", (2, 2)),  # both credited
        ("INNI", (2, 2)),  # both credited, and only one of them invoiced again
    ],
)
def test_each_note_closes_one_invoice(engine: Engine, db: Session, case, later, figures) -> None:
    """Invoices (I) and notes (N) of por fuera after the new one, of the same customer and total, a month
    later: near the first note they would be candidates of it, so doubtful."""
    case()
    for kind in later:
        line = [{"item": MOUSE, "precio": "1000"}]
        _doc(engine, line, dia=CREDITED + timedelta(days=31), **({"df": DF_NC_A, "sd": 3} if kind == "N" else {}))
        # Loaded one by one, as they are issued.
        until = date(2026, 11, 30)
        vivo.aplicar(db, vivo.planificar(db, DESDE, until), DESDE, until)
        db.commit()
    assert _figures(db) == figures


def test_two_sales_found_in_one_load_do_not_replace_each_other(engine: Engine, db: Session, case) -> None:
    """The first new invoice is credited in por fuera; the second one is of another Mercado Libre sale, so it does not
    replace it. Both are found in the same run, by a session without autoflush, as the application's."""
    _, _, first = case()
    line = [{"item": MOUSE, "precio": "1000"}]
    _doc(engine, line, df=DF_NC_A, sd=3, dia=CREDITED + timedelta(days=5))
    _sale(engine, ORDER + 1, mlo_id=556)
    old, _ = _doc(engine, line, df=DF_ML, sm=99, dia=SOLD + timedelta(days=30))
    _set(engine, old, cust_id=STRANGER, mlo_id=556, ct_soh_id=-1)
    credit, _ = _doc(engine, [], df=DF_NC_A, sd=3, sm=99, total="1210", dia=CREDITED + timedelta(days=31))
    _set(engine, credit, cust_id=STRANGER, ct_soh_id=-1)
    second, _ = _doc(engine, line, dia=CREDITED + timedelta(days=31))
    until = date(2026, 11, 30)
    db.autoflush = False
    vivo.aplicar(db, vivo.planificar(db, DESDE, until), DESDE, until)
    db.commit()
    assert _state(db, second)[:2] == (True, None)
    assert _adds(db, first)  # with its note, they cancel out
    assert _figures(db) == (1, 1)


def test_a_failure_marking_them_never_stops_the_load(engine: Engine, db: Session, case, monkeypatch) -> None:
    _, _, new = case()

    def broken(session: Session, *_: object) -> None:
        session.execute(text("SELECT * FROM a_table_nobody_has"))

    monkeypatch.setattr(ml_reinvoices, "find", broken)
    _cargar(db)
    assert _adds(db, new)


@pytest.mark.parametrize("covered", [None, False, True])
@pytest.mark.parametrize("payment", ["approved", "in_mediation", "refunded", "charged_back", "rejected"])
@pytest.mark.parametrize("status", [None, "paid", "partially_refunded", "cancelled"])
def test_it_never_relies_on_a_sale_metricas_leaves_out(engine: Engine, db: Session, status, payment, covered) -> None:
    """Against Métricas' own rule: what it does not count may never keep the new invoice out."""
    _sale(engine, ORDER, mlo_id=555, status=status, payment=payment)
    _run(engine, "UPDATE ml_orders_ops SET covered_by_marketplace = :c", c=covered)
    counts_there = db.scalar(select(MlOrdersOps.order_id).where(_is_a_sale())) is not None
    dated = payment in RELEVANT_PAYMENT_STATUSES
    counted = bool(ml_reinvoices.orders_that_count(db, [str(ORDER)]))
    assert not counted or (counts_there and dated)
    given_back = payment == "refunded" and not covered
    assert counted == (counts_there and dated and not given_back)


def test_only_a_change_queues_its_sell_in_and_sell_out(engine: Engine, db: Session, case) -> None:
    _, _, new = case()
    _cargar(db)
    lines = [ln.id for ln in _op(db, new).lineas]
    queued = select(SellDirty.venta_ref).where(SellDirty.canal == "fuera")
    assert list(db.scalars(queued)) == lines
    _run(engine, "DELETE FROM sell_dirty")
    db.rollback()
    _cargar(db)
    assert list(db.scalars(queued)) == []
    _run(engine, "UPDATE ml_orders_ops SET status = 'cancelled'")
    _cargar(db)
    assert list(db.scalars(queued)) == lines
