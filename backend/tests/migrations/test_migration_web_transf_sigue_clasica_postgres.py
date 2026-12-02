"""Migration `20261201_web_transf_sigue_clasica` on a real Postgres (odd/tasks/web-transf-congruente.md).

Owner "claro"/"siguen": every existing product follows Clásica, so the switch is NOT NULL DEFAULT true and existing
rows read true; the change log and the recompute state are new tables shaped as their models declare. The migration
writes no price."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text

from app.models.producto import ProductoPricing
from app.models.web_transferencia import WebTransferenciaCambio, WebTransferenciaEstado
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_VERSIONS = os.path.join(_BACKEND, "alembic", "versions")
_REVISION = "20261201_web_transf_sigue_clasica"


def _module():
    spec = importlib.util.spec_from_file_location(f"{_REVISION}_migration", os.path.join(_VERSIONS, f"{_REVISION}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    module = _module()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    """A throwaway schema (first on `search_path`) with a `productos_pricing` that predates the switch."""
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"wtsc_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE productos_pricing (id SERIAL PRIMARY KEY, item_id INTEGER, "
                    "precio_web_transferencia NUMERIC(15, 2))"
                )
            )
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _columnas(engine: Engine, tabla: str) -> list:
    with engine.connect() as conn:
        return [
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = :t AND table_schema = current_schema() ORDER BY ordinal_position"
                ),
                {"t": tabla},
            )
        ]


def test_revises_the_main_head_and_is_the_only_head() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (_REVISION, "20261201_costo_si_dirty_bom_desde")
    script = ScriptDirectory.from_config(Config(os.path.join(_BACKEND, "alembic.ini")))
    # Not `get_heads() == [this]`: later revisions (20261202_sell_in_factura_items) chain on top.
    assert len(script.get_heads()) == 1


@pytest.mark.postgres
def test_existing_products_follow_and_no_price_is_written(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO productos_pricing (item_id, precio_web_transferencia) VALUES (1, 1000), (2, NULL)")
        )

    _step(engine, "upgrade")
    _step(engine, "upgrade")  # idempotent

    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT item_id, precio_web_transferencia, web_transf_sigue_clasica FROM productos_pricing ORDER BY 1")
        ).all() == [(1, 1000, True), (2, None, True)]
        nullable = conn.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns WHERE table_schema = current_schema() "
                "AND table_name = 'productos_pricing' AND column_name = 'web_transf_sigue_clasica'"
            )
        ).scalar()
    assert nullable == "NO"
    assert "web_transf_sigue_clasica" in ProductoPricing.__table__.columns


@pytest.mark.postgres
def test_new_tables_match_their_models_and_downgrade_removes_everything(engine: Engine) -> None:
    _step(engine, "upgrade")
    for modelo in (WebTransferenciaCambio, WebTransferenciaEstado):
        assert sorted(_columnas(engine, modelo.__tablename__)) == sorted(c.name for c in modelo.__table__.columns)

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO web_transferencia_cambios (item_id, lote_id, motivo, precio_nuevo, porcentaje_markup_web, "
                "redondeo, costo_ars) VALUES (1, 'l', 'tipo_cambio', 10, 12, 10, 5)"
            )
        )

    _step(engine, "downgrade")
    assert _columnas(engine, "web_transferencia_cambios") == []
    assert _columnas(engine, "web_transferencia_estado") == []
    assert _columnas(engine, "productos_pricing") == ["id", "item_id", "precio_web_transferencia"]
