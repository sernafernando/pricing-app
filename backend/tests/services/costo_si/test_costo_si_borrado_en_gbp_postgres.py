"""Costo SI pending units skip orders flagged as gone from GBP (`soh_borrado_en_gbp_at`), exactly as if
`sync_archived_orders` had deleted the header and its lines: the open order's lines stop counting, and a flagged open
header no longer hides the order's history snapshot from the history branch. Invented data."""

from __future__ import annotations

from datetime import datetime
from typing import Iterator

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.services.costo_si import fuentes
from tests.services.costo_si import _world as w

pytestmark = pytest.mark.postgres

P = 5201
T = datetime(2026, 10, 10)
FLAG = datetime(2026, 11, 30, 3, 0)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("costo_si_borrado") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)


def _open_order(engine: Engine, soh_id: int, qty: int, flagged: bool) -> None:
    w.run(
        engine,
        "INSERT INTO tb_sale_order_header (comp_id, bra_id, soh_id, soh_cd, soh_statusof, cust_id,"
        " soh_borrado_en_gbp_at) VALUES (1, 1, :s, :c, NULL, 10, :flag)",
        s=soh_id,
        c=datetime(2026, 10, 9),
        flag=FLAG if flagged else None,
    )
    w.run(
        engine,
        "INSERT INTO tb_sale_order_detail (comp_id, bra_id, soh_id, sod_id, item_id, sod_qty, stor_id) VALUES "
        "(1, 1, :s, 1, :i, :q, 1)",
        s=soh_id,
        i=P,
        q=qty,
    )


def _principal(engine: Engine) -> int:
    with sessionmaker(bind=engine)() as db:
        return fuentes.principal_disponible(db, P, T)


def test_principal_skips_an_open_order_flagged_as_gone_from_gbp(engine: Engine) -> None:
    """A present open order (5) is pending stock; a flagged one (9) is not, as when its header was deleted."""
    w.producto(engine, P)
    w.movimiento(engine, P, datetime(2026, 10, 1), 0, previo=100)
    _open_order(engine, 61, 5, flagged=False)
    _open_order(engine, 62, 9, flagged=True)

    assert _principal(engine) == 100 - 5


def test_a_flagged_open_header_does_not_hide_the_orders_history(engine: Engine) -> None:
    """The order's history (created before t, closed after it, 3 units, never invoiced) counts when the open header is
    gone; a flagged open header (6 units) counts as gone too, so the history's 3 count and the header's 6 do not."""
    w.producto(engine, P)
    w.movimiento(engine, P, datetime(2026, 10, 1), 0, previo=100)
    _open_order(engine, 63, 6, flagged=True)
    w.run(
        engine,
        "INSERT INTO tb_sale_order_header_history (comp_id, bra_id, soh_id, sohh_id, soh_cd, sohh_cd, cust_id) VALUES "
        "(1, 1, 63, 1, :c, :c, 10), (1, 1, 63, 2, :c, :closed, 10)",
        c=datetime(2026, 10, 8),
        closed=datetime(2026, 10, 11),
    )
    w.run(
        engine,
        "INSERT INTO tb_sale_order_detail_history (comp_id, bra_id, soh_id, sohh_id, sod_id, item_id, sod_qty, stor_id)"
        " VALUES (1, 1, 63, 1, 1, :i, 3, 1), (1, 1, 63, 2, 1, :i, 3, 1)",
        i=P,
    )

    assert _principal(engine) == 100 - 3
