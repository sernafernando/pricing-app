"""A throwaway Postgres schema with the Tienda Nube order tables (tn-ventas-directo PR 1) and the catalog tables the
product mapping reads, with `get_background_db()` pointed at it; plus a builder of TN Orders API payloads. Every id,
SKU, name and amount is INVENTED."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import sessionmaker

from app.models.cliente_dato_tn import ClienteDatoTn
from app.models.producto import ProductoERP
from app.models.tb_customer import TBCustomer
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_order import TnOrder, TnOrderEvent, TnOrderFulfillment, TnOrderItem
from tests.conftest import (
    POSTGRES_TEST_URL,
    _patch_pg_types_for_sqlite,
    _postgres_reachable,
    _restore_pristine_pg_types,
)

TABLES = [
    ProductoERP.__table__,
    TiendaNubeProducto.__table__,
    TnOrder.__table__,
    TnOrderItem.__table__,
    TnOrderFulfillment.__table__,
    TnOrderEvent.__table__,
    TBCustomer.__table__,
    ClienteDatoTn.__table__,
]


@pytest.fixture()
def tn_orders_pg(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(TABLES)
    schema = f"tn_ord_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            for table in TABLES:
                table.create(bind=conn)
        monkeypatch.setattr("app.core.database.SessionLocal", sessionmaker(bind=engine, autoflush=False))
        yield engine
    finally:
        _patch_pg_types_for_sqlite()
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def erp(conn, item_id: int, codigo: str) -> None:
    conn.execute(text("INSERT INTO productos_erp (item_id, codigo) VALUES (:i, :c)"), {"i": item_id, "c": codigo})


def cliente(conn, cust_id: int, **fields: str | None) -> None:
    """A `tb_customer` row (the GBP customer mirror); `fields` are its columns (cust_taxnumber, cust_email, ...)."""
    columns = {"comp_id": 1, "cust_id": cust_id, "cust_name": f"Cliente {cust_id}", **fields}
    names = ", ".join(columns)
    values = ", ".join(f":{k}" for k in columns)
    conn.execute(text(f"INSERT INTO tb_customer ({names}) VALUES ({values})"), columns)


def tn_variant(conn, product_id: int, variant_id: int, item_id: int | None, sku: str = "X") -> None:
    conn.execute(
        text(
            "INSERT INTO tienda_nube_productos (product_id, variant_id, variant_sku, item_id, activo) "
            "VALUES (:p, :v, :s, :i, true)"
        ),
        {"p": product_id, "v": variant_id, "s": sku, "i": item_id},
    )


_ORDER: dict[str, Any] = {
    "id": 900001,
    "number": 501,
    "status": "open",
    "payment_status": "pending",
    "shipping_status": "unpacked",
    "created_at": "2026-11-29T14:03:44+0000",
    "updated_at": "2026-11-29T14:03:45+0000",
    "paid_at": None,
    "cancelled_at": None,
    "cancel_reason": None,
    "currency": "ARS",
    "subtotal": "1000.00",
    "discount": "0.00",
    "discount_coupon": "50.00",
    "discount_gateway": "0.00",
    "promotional_discount": {"total_discount_amount": "10.00", "promotions_applied": []},
    "coupon": [{"id": 1, "code": "INVENTADO10"}],
    "shipping_cost_customer": "200.00",
    "shipping_cost_owner": "250.00",
    "total": "1140.00",
    "total_paid": "0.00",
    "gateway": "mercado-pago",
    "gateway_name": "Mercado Pago",
    "gateway_id": "77001",
    "payment_details": {"method": "credit_card", "credit_card_company": "visa", "installments": 3},
    "payment_count": 1,
    "shipping_option": "Envío inventado",
    "storefront": "web",
    "customer": {"id": 3001},
    "contact_name": "Cliente Inventado",
    "contact_email": "cliente@example.invalid",
    "note": "nota",
    "products": [
        {
            "id": 11,
            "product_id": 100,
            "variant_id": 1000,
            "sku": "7790001",
            "name": "A",
            "price": "500.00",
            "quantity": 1,
            "promotions": {"percentage_off": 0},
        },
        {
            "id": 12,
            "product_id": 200,
            "variant_id": 2000,
            "sku": "07790002",
            "name": "B",
            "price": "250.00",
            "quantity": 2,
        },
    ],
    "fulfillments": [
        {
            "id": "FUL1",
            "number": "1",
            "status": "UNPACKED",
            "assigned_location": {"name": "Depósito"},
            "shipping": {"type": "ship"},
            "tracking_info": {"code": None},
        },
    ],
}


def tn_order(**overrides: Any) -> dict[str, Any]:
    """One entry of `GET /v1/{store}/orders` with the keys the ingestion reads."""
    order = copy.deepcopy(_ORDER)
    order.update(overrides)
    return order
