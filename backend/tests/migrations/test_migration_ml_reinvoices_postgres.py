"""`20270232_ml_reinvoices`: two columns on the por fuera operations. Nothing stops adding by deploying it, and the
downgrade leaves the operations as they were. In a throwaway Postgres schema."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

pytestmark = pytest.mark.postgres

_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "20270232_ml_reinvoices.py"


def test_every_operation_still_adds_and_the_downgrade_keeps_them() -> None:
    def build(eng) -> None:
        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE ventas_fuera_operaciones (id SERIAL PRIMARY KEY)"))
            conn.execute(text("INSERT INTO ventas_fuera_operaciones DEFAULT VALUES"))
        run_migration(eng, "upgrade", _PATH)

    with throwaway_schema(build) as eng:
        with eng.begin() as conn:
            conn.execute(text("INSERT INTO ventas_fuera_operaciones DEFAULT VALUES"))
            rows = conn.execute(
                text("SELECT id, ml_reinvoice, counted_in_ml FROM ventas_fuera_operaciones ORDER BY id")
            )
            assert rows.all() == [(1, None, False), (2, None, False)]
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT * FROM ventas_fuera_operaciones ORDER BY id")).all() == [(1,), (2,)]
