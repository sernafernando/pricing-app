"""`20270205_sale_shipping_item` on a real Postgres: the tables and columns as the models say, the lines that are there
stay as they are, what goes away with a shipment, and a clean downgrade."""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Column, Engine, ForeignKey, Index, Integer, MetaData, Table, create_engine, text
from sqlalchemy.exc import IntegrityError

from app.models.shipping_price import SaleShippingCharge, ShippingPrice
from app.models.venta_pedido import VentaDocumentoLinea, VentaPedidoLinea
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_FILE = Path(__file__).parents[2] / "alembic" / "versions" / "20270205_sale_shipping_item.py"
_OLD = ("usuarios", "etiquetas_envio", "ventas_pedido_lineas", "ventas_documento_lineas")


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip("PostgreSQL not reachable")
    schema = f"ship_item_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            for table in _OLD:
                conn.execute(text(f"CREATE TABLE {table} (id int PRIMARY KEY)"))
                conn.execute(text(f"INSERT INTO {table} VALUES (1)"))
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _models() -> MetaData:
    """The new tables whole, and the old ones with only their key and what is added."""
    metadata = MetaData()
    for name in _OLD[:2]:
        Table(name, metadata, Column("id", Integer, primary_key=True))
    for model in (ShippingPrice, SaleShippingCharge):
        model.__table__.to_metadata(metadata)
    for model, added in ((VentaPedidoLinea, ("waived_price", "shipment_id")), (VentaDocumentoLinea, ("waived_price",))):
        own = model.__table__
        columns = [
            Column(
                c, own.c[c].type, *[ForeignKey(f.target_fullname, ondelete=f.ondelete) for f in own.c[c].foreign_keys]
            )
            for c in added
        ]
        table = Table(own.name, metadata, Column("id", Integer, primary_key=True), *columns)
        for index in own.indexes:
            if {c.name for c in index.columns} <= set(added):
                Index(index.name, *[table.c[c.name] for c in index.columns])
    return metadata


def test_upgrade_and_downgrade(engine: Engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        assert compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), _models()) == []
        assert conn.execute(text("SELECT shipment_id, waived_price FROM ventas_pedido_lineas")).one() == (None, None)
        conn.execute(
            text("INSERT INTO shipping_prices (zone, size, price, valid_from) VALUES ('Cordón 1', 'chico', 1, now())")
        )
        conn.execute(text("INSERT INTO sale_shipping_charges (shipment_id, price) VALUES (1, 8500)"))
        conn.execute(text("UPDATE ventas_pedido_lineas SET shipment_id = 1"))
        conn.execute(text("DELETE FROM etiquetas_envio"))
        assert conn.execute(text("SELECT count(*) FROM sale_shipping_charges")).scalar() == 0
        assert conn.execute(text("SELECT id, shipment_id FROM ventas_pedido_lineas")).one() == (1, None)
        conn.execute(text("INSERT INTO etiquetas_envio VALUES (2)"))
    for wrong in (
        "INSERT INTO shipping_prices (zone, size, price, valid_from) VALUES ('Cordon 1', 'chico', 1, now())",
        "INSERT INTO shipping_prices (zone, size, price, valid_from) VALUES ('CABA', 'enorme', 1, now())",
        "INSERT INTO shipping_prices (zone, size, price, valid_from) VALUES ('CABA', 'chico', 0, now())",
        "INSERT INTO sale_shipping_charges (shipment_id) VALUES (2)",
    ):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(wrong))
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('shipping_prices')")).scalar() is None
        assert conn.execute(text("SELECT to_regclass('sale_shipping_charges')")).scalar() is None
        assert conn.execute(text("SELECT * FROM ventas_pedido_lineas")).all() == [(1,)]
        assert conn.execute(text("SELECT * FROM ventas_documento_lineas")).all() == [(1,)]
