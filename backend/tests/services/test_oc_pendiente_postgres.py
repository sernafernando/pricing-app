"""D3d: the units of each product still pending on open purchase orders (Daniela: "así saber si es algo que va a
ingresar"): ordered minus confirmed on the lines GBP has not processed, as Compras reads one line."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.purchase_order_header import PurchaseOrderHeader
from app.services.oc_pendiente import oc_pendiente_por_item
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("d3d_oc", [PurchaseOrderHeader.__table__, PurchaseOrderDetail.__table__]) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE tb_purchase_order_header, tb_purchase_order_detail"))


def hace(dias: float) -> datetime:
    return datetime.now() - timedelta(days=dias)


class TestOcPendiente:
    def _oc(self, db: Session, poh_id: int, item_id: int, pedido: str, confirmado: str | None, procesada: bool):
        db.add(PurchaseOrderHeader(comp_id=1, bra_id=1, poh_id=poh_id, poh_cd=hace(20)))
        db.add(
            PurchaseOrderDetail(
                comp_id=1,
                bra_id=1,
                poh_id=poh_id,
                pod_id=poh_id * 10,
                item_id=item_id,
                pod_qty=Decimal(pedido),
                pod_confirmedqty=None if confirmado is None else Decimal(confirmado),
                pod_isprocessed=procesada,
            )
        )

    def test_the_units_pending_on_open_purchase_orders_per_product(self, db: Session) -> None:
        self._oc(db, 1, 11, "10", None, False)
        self._oc(db, 2, 11, "5", "2", False)
        self._oc(db, 3, 12, "8", None, True)  # processed in GBP: nothing pending
        self._oc(db, 4, 13, "4", "4", False)  # all confirmed: nothing pending
        db.commit()

        assert oc_pendiente_por_item(db, [11, 12, 13, 14]) == {11: Decimal("13")}

    def test_no_products_asks_nothing(self, db: Session) -> None:
        assert oc_pendiente_por_item(db, []) == {}
