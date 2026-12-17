"""A throwaway Postgres schema with the tables the TN links import reads and writes (tn-vinculaciones T1), and
`get_background_db()` pointed at it. Used by the import and the worker handler tests."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import sessionmaker

from app.models.producto import ProductoERP
from app.models.producto_propio import ProductoPropio
from app.models.rol import Rol
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnPushLog, TnPushPendiente, TnSyncCampo, TnVinculoVariante
from app.models.usuario import Usuario
from tests.conftest import (
    POSTGRES_TEST_URL,
    _patch_pg_types_for_sqlite,
    _postgres_reachable,
    _restore_pristine_pg_types,
)

TABLES = [
    Rol.__table__,  # usuarios.rol_id -> roles; tn_vinculos_variante.updated_by -> usuarios
    Usuario.__table__,
    ProductoERP.__table__,
    ProductoPropio.__table__,
    TiendaNubeProducto.__table__,
    TnVinculoVariante.__table__,
    TnSyncCampo.__table__,
    TnPushLog.__table__,
    TnPushPendiente.__table__,
]


@pytest.fixture()
def vinc_pg(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(TABLES)
    schema = f"tn_vinculos_{uuid.uuid4().hex[:8]}"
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


def item(conn, item_id: int, codigo: str, *, ean: str | None = None) -> None:
    """An ERP item, with an own EAN when given (it wins over the ERP code)."""
    conn.execute(
        text("INSERT INTO productos_erp (item_id, codigo, descripcion) VALUES (:i, :c, :d)"),
        {"i": item_id, "c": codigo, "d": f"Item {item_id}"},
    )
    if ean is not None:
        conn.execute(text("INSERT INTO productos_propios (item_id, ean) VALUES (:i, :e)"), {"i": item_id, "e": ean})


def variante(conn, product_id: int, variant_id: int, sku: str, *, item_id: int | None = None, activo=True) -> None:
    """A row of our TN mirror; `item_id` is the product's SKU link."""
    conn.execute(
        text(
            "INSERT INTO tienda_nube_productos (product_id, variant_id, variant_sku, item_id, activo) "
            "VALUES (:p, :v, :s, :i, :a)"
        ),
        {"p": product_id, "v": variant_id, "s": sku, "i": item_id, "a": activo},
    )
