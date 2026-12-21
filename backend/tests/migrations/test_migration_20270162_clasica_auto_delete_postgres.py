"""`20270162_clasica_auto_delete`: three new tables (global rule seeded with the proposed defaults, per-product values,
deletion log) and the nullable origin column on productos_pricing; no existing row changes. The downgrade drops them. Runs in a throwaway Postgres schema next to bare
stand-ins of the referenced tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270162_clasica_auto_delete"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_TABLES = ("clasica_auto_delete_settings", "clasica_auto_delete_overrides", "clasica_price_deletions")


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE productos_erp (item_id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO productos_erp VALUES (1)"))
        conn.execute(text("CREATE TABLE productos_pricing (id INTEGER PRIMARY KEY, item_id INTEGER)"))
        conn.execute(text("INSERT INTO productos_pricing VALUES (10, 1)"))
    run_migration(eng, "upgrade", _PATH)


def _tables(conn) -> set[str]:
    rows = conn.execute(
        text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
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
    assert scripts.get_revision(REVISION).down_revision == "20270161_ml_publicar_abm"


@pytest.mark.postgres
def test_creates_the_tables_with_the_default_rule_and_the_downgrade_drops_them() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            assert set(_TABLES) <= _tables(conn)
            row = conn.execute(
                text("SELECT id, stock_days, paused_days, action, safety_markup FROM clasica_auto_delete_settings")
            ).one()
            assert tuple(row) == (1, 30, 30, "delete", 20)
            assert conn.execute(text("SELECT item_id FROM productos_erp")).scalar() == 1
            # The existing price row reads NULL: a normal price, no origin badge.
            assert conn.execute(text("SELECT clasica_origin_deletion_id FROM productos_pricing")).one() == (None,)
        with eng.begin() as conn, pytest.raises(Exception, match="ck_clasica_auto_delete_settings_singleton"):
            conn.execute(
                text(
                    "INSERT INTO clasica_auto_delete_settings (id, stock_days, paused_days, action, safety_markup) "
                    "VALUES (2, 1, 1, 'delete', 0)"
                )
            )
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert not set(_TABLES) & _tables(conn)
            assert conn.execute(text("SELECT item_id FROM productos_erp")).scalar() == 1
            columns = conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'productos_pricing'"
                )
            ).scalars()
            assert set(columns) == {"id", "item_id"}
