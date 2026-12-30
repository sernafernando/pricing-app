"""Migration `20270223_claims_read_mark` on a real Postgres: the columns are the model's and no other value moves."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, inspect, text

from app.models.rma_claim_ml import RmaClaimML
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_FILE = Path(__file__).parents[2] / "alembic" / "versions" / "20270223_claims_read_mark.py"
_NEW = {"read_at", "resource_type"}


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(module, step)()


def _columns(engine: Engine) -> dict[str, str]:
    return {column["name"]: str(column["type"]) for column in inspect(engine).get_columns("rma_claims_ml")}


def test_upgrade_and_downgrade() -> None:
    with throwaway_schema("mig_claims", [RmaClaimML.__table__]) as engine:
        model = _columns(engine)
        _step(engine, "downgrade")
        assert set(model) - set(_columns(engine)) == _NEW
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO rma_claims_ml (claim_id, raw_claim, updated_at) VALUES "
                    """(1, '{"resource": "shipment"}', '2026-01-01'), (2, NULL, '2026-01-01'), (3, 'null', '2026-01-01')"""
                )
            )
        _step(engine, "upgrade")
        assert _columns(engine) == model
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT claim_id, resource_type, read_at, updated_at < '2026-01-03' FROM rma_claims_ml ORDER BY 1")
            ).all()
        assert [tuple(row) for row in rows] == [
            (1, "shipment", None, True),
            (2, None, None, True),
            (3, None, None, True),
        ]
