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

# The Pricing side the read joins: the pedido each OC is linked to (only OCs linked to a pedido that is not cancelled
# count) and what Pricing received on each OC line (control ingresos, Depósito partial receipts). Stand-ins with the
# columns the read uses (the real tables reference usuarios, empresas, proveedores). Pedido 1 is `aprobado`.
PRICING_OC = (
    "CREATE TABLE pedidos_compra (id SERIAL PRIMARY KEY, estado VARCHAR(32) NOT NULL)",
    "INSERT INTO pedidos_compra (id, estado) VALUES (1, 'aprobado')",
    "CREATE TABLE pedido_compra_ocs (id SERIAL PRIMARY KEY, pedido_id INTEGER NOT NULL, oc_comp_id INTEGER NOT NULL, "
    "oc_bra_id INTEGER NOT NULL, oc_poh_id BIGINT NOT NULL)",
    "CREATE TABLE pedido_compra_ingresos (id SERIAL PRIMARY KEY, oc_comp_id INTEGER, oc_bra_id INTEGER, "
    "oc_poh_id BIGINT, pod_id BIGINT, cantidad_recibida NUMERIC(18, 6) NOT NULL)",
    "CREATE TABLE pedido_compra_arribo_progreso (id SERIAL PRIMARY KEY, oc_comp_id INTEGER, oc_bra_id INTEGER, "
    "oc_poh_id BIGINT, pod_id BIGINT NOT NULL, cantidad NUMERIC(18, 6) NOT NULL)",
)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema(
        "d3d_oc", [PurchaseOrderHeader.__table__, PurchaseOrderDetail.__table__], PRICING_OC
    ) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE tb_purchase_order_header, tb_purchase_order_detail, pedido_compra_ocs, "
                "pedido_compra_ingresos, pedido_compra_arribo_progreso"
            )
        )


def hace(dias: float) -> datetime:
    return datetime.now() - timedelta(days=dias)


class TestOcPendiente:
    def _oc(self, db: Session, poh_id: int, item_id: int, pedido: str, confirmado: str | None, procesada: bool):
        db.add(PurchaseOrderHeader(comp_id=1, bra_id=1, poh_id=poh_id, poh_cd=hace(20)))
        db.execute(
            text("INSERT INTO pedido_compra_ocs (pedido_id, oc_comp_id, oc_bra_id, oc_poh_id) VALUES (1, 1, 1, :poh)"),
            {"poh": poh_id},
        )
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

    def test_what_pricing_received_on_a_line_is_not_pending(self, db: Session) -> None:
        self._oc(db, 1, 11, "10", None, False)
        self._oc(db, 2, 11, "5", None, False)
        self._oc(db, 3, 12, "6", None, False)
        db.commit()
        db.execute(
            text(
                "INSERT INTO pedido_compra_ingresos (oc_comp_id, oc_bra_id, oc_poh_id, pod_id, cantidad_recibida) "
                "VALUES (1, 1, 1, 10, 3), (1, 1, 2, 20, 9), (1, 1, 3, 30, 6)"
            )
        )
        db.execute(
            text(
                "INSERT INTO pedido_compra_arribo_progreso (oc_comp_id, oc_bra_id, oc_poh_id, pod_id, cantidad) "
                "VALUES (1, 1, 1, 10, 4)"
            )
        )
        db.commit()

        # line 1: 10 - max(3, 4); line 2 over-received counts 0; item 12 fully received
        assert oc_pendiente_por_item(db, [11, 12]) == {11: Decimal("6")}

    def test_no_products_asks_nothing(self, db: Session) -> None:
        assert oc_pendiente_por_item(db, []) == {}
