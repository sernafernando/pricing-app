"""`20270223_claims_in_total_gauss`: up and down on Postgres, and its frozen copy (claims-in-total-gauss)."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, text

from app.services.order_metrics import triggers_devoluciones as vivo
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_REVISION = "20270223_claims_in_total_gauss"
_FILE = next(p for p in Path(__file__).resolve().parents if (p / "alembic" / "versions").is_dir())
_FILE = _FILE / "alembic" / "versions" / f"{_REVISION}.py"
COLUMNAS = {"devuelta"}


def _migracion():
    spec = importlib.util.spec_from_file_location("mig_claims", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(_migracion(), step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"claims_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE ml_order_metrics (order_id bigint PRIMARY KEY);"
                "INSERT INTO ml_order_metrics VALUES (1);"
                "CREATE TABLE ml_orders_ops (order_id bigint PRIMARY KEY, shipping_id bigint, status text,"
                " covered_by_marketplace boolean);"
                "CREATE TABLE ml_shipments_ops (shipment_id bigint PRIMARY KEY, logistic_type text, status text);"
                "CREATE TABLE ml_billing_charges (detail_id text PRIMARY KEY, detail_sub_type text, amount numeric);"
                "CREATE TABLE ml_billing_charge_orders (id serial PRIMARY KEY, detail_id text, order_id bigint);"
            )
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _estado(engine: Engine) -> tuple[set, set, set]:
    with engine.connect() as conn:
        columnas = conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'ml_order_metrics'"
            )
        ).scalars()
        triggers = conn.execute(
            text(
                "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                "WHERE NOT t.tgisinternal AND c.relnamespace = current_schema()::regnamespace"
            )
        ).scalars()
        funciones = conn.execute(
            text("SELECT proname FROM pg_proc WHERE pronamespace = current_schema()::regnamespace")
        ).scalars()
        return set(columnas), set(triggers), set(funciones)


def test_the_frozen_copy_is_the_live_definition_and_it_is_in_the_chain() -> None:
    migracion = _migracion()
    assert migracion._CREATE_STATEMENTS == vivo._CREATE_STATEMENTS
    assert migracion._DROP_STATEMENTS == vivo._DROP_STATEMENTS
    script = _script_directory()
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_up_and_down(engine) -> None:
    antes = _estado(engine)

    _step(engine, "upgrade")

    columnas, triggers, _ = _estado(engine)
    assert columnas - antes[0] == COLUMNAS
    assert triggers == {
        "trg_order_metrics_claim_order",
        "trg_order_metrics_claim_shipment",
        "trg_order_metrics_return_charge",
        "trg_order_metrics_return_charge_order",
    }
    with engine.connect() as conn:
        assert conn.execute(text("SELECT devuelta FROM ml_order_metrics")).scalar_one() is False
        # Each trigger runs a function of THIS migration: one borrowed from an older one would block its downgrade.
        usadas = conn.execute(
            text(
                "SELECT DISTINCT p.proname FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
                "JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE NOT t.tgisinternal AND n.nspname = current_schema()"
            )
        ).scalars()
        assert set(usadas) == {
            "order_metrics_enqueue_claim_order",
            "order_metrics_enqueue_claim_shipment",
            "order_metrics_enqueue_return_charge",
            "order_metrics_enqueue_return_charge_order",
        }

    _step(engine, "downgrade")
    assert _estado(engine) == antes
