"""`20270168_clasica_unchanged_days`: the global N (existing row reads 30) and the nullable per-product value; the
downgrade drops both. Runs in a throwaway Postgres schema next to bare stand-ins of the two tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270168_clasica_unchanged_days"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE clasica_auto_delete_settings (id INTEGER PRIMARY KEY, stock_days INTEGER)"))
        conn.execute(text("INSERT INTO clasica_auto_delete_settings VALUES (1, 30)"))
        conn.execute(text("CREATE TABLE clasica_auto_delete_overrides (item_id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO clasica_auto_delete_overrides VALUES (7)"))
    run_migration(eng, "upgrade", _PATH)


def _columns(conn, table: str) -> set[str]:
    rows = conn.execute(
        text(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = :t"
        ),
        {"t": table},
    ).all()
    return {r[0] for r in rows}


def test_the_chain_keeps_a_single_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    raiz = _PATH.parents[2]
    config = Config(str(raiz / "alembic.ini"))
    config.set_main_option("script_location", str(raiz / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    [head] = scripts.get_heads()
    assert REVISION in {r.revision for r in scripts.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_adds_n_with_the_default_and_the_downgrade_drops_it() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            assert conn.execute(text("SELECT unchanged_days FROM clasica_auto_delete_settings")).scalar() == 30
            assert conn.execute(text("SELECT unchanged_days FROM clasica_auto_delete_overrides")).one() == (None,)
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert "unchanged_days" not in _columns(conn, "clasica_auto_delete_settings")
            assert "unchanged_days" not in _columns(conn, "clasica_auto_delete_overrides")
            assert conn.execute(text("SELECT stock_days FROM clasica_auto_delete_settings")).scalar() == 30
