"""The list 8 cost of a sale in the TP-Link dashboard (its stored rows and its operations detail): the last history
row at the sale, or the current price when GBP corrected it later without leaving a row. Invented data."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.endpoints import ventas_ml
from app.scripts._tplink_metricas_core import build_aggregation_sql
from tests.services.metricas_ml_legacy import _world as w

pytestmark = pytest.mark.postgres

ITEM, TIENDA = 6201, 777
CARGA, CORRECCION = datetime(2026, 11, 30, 13, 57), datetime(2026, 11, 30, 13, 59)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("lista8_precio_actual") as engine:
        yield engine


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine)() as session:
        yield session
    w.clean(engine)


def _mundo(engine: Engine, historia: str, actual: str, actual_cd: Optional[datetime], curr_id: int = 2) -> None:
    w.producto(engine, ITEM)
    w.tipo_cambio(engine, date(2026, 9, 1), 1000)
    w.costo_lista(engine, ITEM, CARGA, historia, coslis_id=8)
    w.run(
        engine,
        "UPDATE tb_item_cost_list SET coslis_price = :p, coslis_cd = :cd, curr_id = :c WHERE item_id = :i",
        p=Decimal(actual),
        cd=actual_cd,
        c=curr_id,
        i=ITEM,
    )


def _costos(engine: Engine, db: Session, cuando: datetime) -> tuple:
    """(stored row's cost, its currency, operations detail's cost) of one sale at `cuando`."""
    mlo_id = w.venta_ml(engine, ITEM, cuando)
    w.run(engine, "UPDATE tb_mercadolibre_orders_detail SET mlp_id = :o WHERE mlo_id = :o", o=mlo_id)
    w.run(
        engine,
        "INSERT INTO tb_mercadolibre_items_publicados (comp_id, mlp_id, mlp_official_store_id) VALUES (1, :o, :t)",
        o=mlo_id,
        t=TIENDA,
    )
    parametros = {
        "from_ts": datetime(2026, 11, 1),
        "to_ts": datetime(2027, 1, 1),
        "coslis_id": 8,
        "store_ids": [TIENDA],
    }
    [fila] = db.execute(build_aggregation_sql(), parametros).all()
    [detalle] = ventas_ml.fetch_operaciones_con_metricas(db, from_date="2026-11-01", to_date="2026-12-31", coslis_id=8)
    return Decimal(str(fila.costo_sin_iva)), fila.moneda_costo, Decimal(str(detalle["costo_sin_iva"]))


def test_a_price_corrected_without_a_history_row_is_the_cost_of_later_sales(engine: Engine, db: Session) -> None:
    _mundo(engine, "589", "58.9", CORRECCION)
    assert _costos(engine, db, datetime(2026, 12, 27, 10)) == (58900, "USD", 58900)


def test_the_currency_follows_the_corrected_price(engine: Engine, db: Session) -> None:
    _mundo(engine, "589", "60000", CORRECCION, curr_id=1)
    assert _costos(engine, db, datetime(2026, 12, 27, 10)) == (60000, "ARS", 60000)


@pytest.mark.parametrize("actual_cd", [datetime(2026, 12, 28, 9), datetime(2026, 9, 1), None])
def test_a_current_price_after_the_sale_or_older_than_the_history_changes_nothing(
    engine: Engine, db: Session, actual_cd: Optional[datetime]
) -> None:
    _mundo(engine, "60", "70", actual_cd)
    assert _costos(engine, db, datetime(2026, 12, 27, 10)) == (60000, "USD", 60000)


def test_a_later_change_does_not_reach_an_earlier_sale(engine: Engine, db: Session) -> None:
    """GBP keeps the current row's date when its price changes: the change's own
    history row, though after the sale, says that price is not the one of that date."""
    _mundo(engine, "60", "64", CORRECCION)
    w.run(
        engine,
        "INSERT INTO tb_item_cost_list_history (iclh_id, coslis_id, item_id, iclh_price, curr_id, iclh_cd)"
        " VALUES (999999, 8, :i, 64, 2, :cd)",
        i=ITEM,
        cd=datetime(2027, 1, 10, 9),
    )
    assert _costos(engine, db, datetime(2026, 12, 27, 10)) == (60000, "USD", 60000)
