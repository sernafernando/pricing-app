"""`20270160_commission_groups_sequence`: the id sequence of `grupos_comision` moves past the ids loaded explicitly, and
never goes back (prod already ran a setval). Runs in a throwaway Postgres schema."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270160_commission_groups_sequence"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"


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
    assert scripts.get_revision(REVISION).down_revision == "20270159_ml_shipments_notified_at"


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE grupos_comision (id SERIAL PRIMARY KEY, nombre VARCHAR(100))"))
        conn.execute(
            text("INSERT INTO grupos_comision (id, nombre) SELECT i, 'Grupo ' || i FROM generate_series(1, 13) i")
        )


@pytest.mark.postgres
def test_the_next_group_gets_max_plus_one() -> None:
    with throwaway_schema(_build) as eng:
        run_migration(eng, "upgrade", _PATH)
        with eng.begin() as conn:
            assert conn.execute(text("INSERT INTO grupos_comision (nombre) VALUES ('G14') RETURNING id")).scalar() == 14


@pytest.mark.postgres
def test_a_sequence_already_ahead_is_not_moved_back() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text("SELECT setval('grupos_comision_id_seq', 40)"))
        run_migration(eng, "upgrade", _PATH)
        with eng.begin() as conn:
            assert conn.execute(text("INSERT INTO grupos_comision (nombre) VALUES ('G') RETURNING id")).scalar() > 40
