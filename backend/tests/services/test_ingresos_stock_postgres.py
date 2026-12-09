"""D3d (owner 09/12: "Daniela necesita ver ambas cosas, las cosas nuevas que entran y las que reingresan en stock
cuando estaban en 0"): which products had a stock arrival in the last N days, from the ERP movements of depot 1
(`tb_item_transactions`, the depot of `productos_erp.stock`), and how many units of each product are still pending
on open purchase orders.

Movement shapes follow production rows: `it_storeprevious` is the depot's stock before the movement; the stock after
it is the next movement's `it_storeprevious` (the last one: today's `productos_erp.stock`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from itertools import count
from typing import Iterator

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.item_transaction import ItemTransaction
from app.models.producto import ProductoERP
from app.models.tb_item import TBItem
from app.services.ingresos_stock import NUEVOS, REINGRESOS, dias_validos, items_con_ingreso
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

TABLAS = [
    ProductoERP.__table__,
    TBItem.__table__,
    ItemTransaction.__table__,
]
AHORA = datetime.now()
NUMERO = count(1)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("d3d_ingresos", TABLAS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE productos_erp, tb_item, tb_item_transactions"))


def _producto(db: Session, item_id: int, stock: int, creado: datetime = datetime(2025, 6, 1)) -> None:
    db.add(ProductoERP(item_id=item_id, codigo=f"C{item_id}", descripcion=f"Producto {item_id}", stock=stock))
    db.add(TBItem(comp_id=1, item_id=item_id, item_code=f"C{item_id}", item_desc=f"Producto {item_id}", item_cd=creado))


def _mov(db: Session, item_id: int, cuando: datetime, antes: int, *, deposito: int = 1, anulado: bool = False) -> None:
    db.add(
        ItemTransaction(
            it_transaction=next(NUMERO),
            item_id=item_id,
            stor_id=deposito,
            it_storeprevious=antes,
            it_qty=Decimal("1"),
            it_cd=cuando,
            it_cancelled=anulado,
        )
    )


def _con_ingreso(db: Session, tipo: str, dias: int = 7) -> set[int]:
    db.commit()
    return set(db.execute(select(items_con_ingreso(tipo, dias).c.item_id)).scalars())


def hace(dias: float) -> datetime:
    return AHORA - timedelta(days=dias)


class TestNuevosIngresos:
    def test_the_first_stock_ever_in_the_window_is_a_new_arrival(self, db: Session) -> None:
        _producto(db, 1, stock=10)
        _mov(db, 1, hace(3), antes=0)  # received 10: the last movement, so the stock after it is today's

        assert _con_ingreso(db, NUEVOS) == {1}
        assert _con_ingreso(db, REINGRESOS) == set()

    def test_a_product_with_movements_before_the_window_is_not_new(self, db: Session) -> None:
        _producto(db, 2, stock=5)
        _mov(db, 2, hace(40), antes=0)
        _mov(db, 2, hace(30), antes=4)
        _mov(db, 2, hace(3), antes=0)

        assert _con_ingreso(db, NUEVOS) == set()

    def test_a_product_created_before_the_movements_history_is_never_new(self, db: Session) -> None:
        # The movements start on 2025-01-02: an older product may have had stock before them.
        _producto(db, 3, stock=8, creado=datetime(2024, 11, 5))
        _mov(db, 3, hace(2), antes=0)

        assert _con_ingreso(db, NUEVOS) == set()
        assert _con_ingreso(db, REINGRESOS) == {3}

    def test_a_product_in_two_companies_reads_its_first_company_s_creation(self, db: Session) -> None:
        # tb_item's key is (comp_id, item_id): the same item in two companies is two rows, read as Categorías reads
        # them, the first company's.
        _producto(db, 4, stock=6)
        db.add(TBItem(comp_id=2, item_id=4, item_code="C4", item_desc="Producto 4", item_cd=datetime(2024, 1, 1)))
        _mov(db, 4, hace(2), antes=0)

        assert _con_ingreso(db, NUEVOS) == {4}
        assert _con_ingreso(db, REINGRESOS) == set()

    def test_an_arrival_before_the_period_is_not_listed(self, db: Session) -> None:
        _producto(db, 4, stock=6)
        _mov(db, 4, hace(10), antes=0)

        assert _con_ingreso(db, NUEVOS, dias=7) == set()
        assert _con_ingreso(db, NUEVOS, dias=15) == {4}


class TestReingresos:
    def test_a_product_back_from_zero_in_the_window_is_a_restock(self, db: Session) -> None:
        _producto(db, 5, stock=3)
        _mov(db, 5, hace(60), antes=0)
        _mov(db, 5, hace(20), antes=2)  # sold the last 2
        _mov(db, 5, hace(4), antes=0)  # received: stock after = 3 (today)

        assert _con_ingreso(db, REINGRESOS) == {5}
        assert _con_ingreso(db, NUEVOS) == set()

    def test_a_movement_that_keeps_the_stock_at_zero_or_below_is_not_an_arrival(self, db: Session) -> None:
        _producto(db, 6, stock=0)
        _mov(db, 6, hace(60), antes=0)
        _mov(db, 6, hace(4), antes=-1)  # stock after = next previous = 0
        _mov(db, 6, hace(2), antes=0)

        assert _con_ingreso(db, REINGRESOS) == set()

    def test_a_product_that_still_had_stock_is_not_a_restock(self, db: Session) -> None:
        _producto(db, 7, stock=9)
        _mov(db, 7, hace(60), antes=0)
        _mov(db, 7, hace(3), antes=4)

        assert _con_ingreso(db, REINGRESOS) == set()

    def test_the_stock_after_a_movement_is_the_next_movement_s_previous_stock(self, db: Session) -> None:
        # Came back on day 5 (0 -> 2) and sold out on day 2 (2 -> 0): it came back in the period, so it is listed.
        _producto(db, 8, stock=0)
        _mov(db, 8, hace(60), antes=0)
        _mov(db, 8, hace(30), antes=1)
        _mov(db, 8, hace(5), antes=0)
        _mov(db, 8, hace(2), antes=2)

        assert _con_ingreso(db, REINGRESOS) == {8}

    def test_other_depots_and_cancelled_movements_do_not_count(self, db: Session) -> None:
        _producto(db, 9, stock=0)
        _mov(db, 9, hace(60), antes=0)
        _mov(db, 9, hace(3), antes=0, deposito=7)
        _producto(db, 10, stock=4)
        _mov(db, 10, hace(60), antes=0)
        _mov(db, 10, hace(30), antes=1)
        _mov(db, 10, hace(3), antes=0, anulado=True)

        assert _con_ingreso(db, REINGRESOS) == set()


@pytest.mark.parametrize(("dias", "esperado"), [(None, 7), ("30", 30), (0, 1), (900, 365), ("abc", 7), ("", 7)])
def test_the_period_is_clamped_and_anything_unreadable_is_the_default(dias, esperado) -> None:
    assert dias_validos(dias) == esperado
