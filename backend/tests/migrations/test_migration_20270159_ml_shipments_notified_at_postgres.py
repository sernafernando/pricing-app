"""`20270159_ml_shipments_notified_at`: a nullable `ml_shipments_ops.notified_at` (timestamptz); existing rows read NULL.
The downgrade drops it and keeps the rows. Runs in a throwaway Postgres schema next to a bare stand-in of the table."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.migrations.test_migration_20270155_tn_push_pendiente_postgres import _columnas
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270159_ml_shipments_notified_at"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE ml_shipments_ops (shipment_id BIGINT PRIMARY KEY, substatus VARCHAR(50))"))
        conn.execute(text("INSERT INTO ml_shipments_ops VALUES (48860602733, 'ready_to_print')"))
    run_migration(eng, "upgrade", _PATH)


def test_the_chain_keeps_a_single_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    raiz = _PATH.parents[2]
    config = Config(str(raiz / "alembic.ini"))
    config.set_main_option("script_location", str(raiz / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    # Not `get_heads() == [this]`: a later revision must not break this test.
    [head] = scripts.get_heads()
    assert REVISION in {r.revision for r in scripts.walk_revisions(base="base", head=head)}
    assert scripts.get_revision(REVISION).down_revision == "20270158_clientes_vendedor_pricing"


@pytest.mark.postgres
def test_adds_a_nullable_notified_at_and_the_downgrade_drops_it() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            assert _columnas(conn, "ml_shipments_ops")["notified_at"] == ("timestamp with time zone", "YES")
            assert conn.execute(text("SELECT notified_at FROM ml_shipments_ops")).scalar() is None
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert "notified_at" not in _columnas(conn, "ml_shipments_ops")
            assert conn.execute(text("SELECT shipment_id FROM ml_shipments_ops")).scalar() == 48860602733
