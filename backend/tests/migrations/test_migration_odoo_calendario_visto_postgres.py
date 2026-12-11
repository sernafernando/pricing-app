"""`20270128_odoo_calendario_visto`: a nullable `odoo_credenciales.calendario_visto_el` (when the person last opened
the calendar icon's panel). Existing rows keep NULL; the downgrade drops the column. Runs in a throwaway Postgres
schema next to a bare stand-in of the table."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270128_odoo_calendario_visto"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_COLUMNAS = (
    "SELECT column_name, is_nullable FROM information_schema.columns "
    "WHERE table_schema = current_schema() AND table_name = 'odoo_credenciales'"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE odoo_credenciales (usuario_id INTEGER PRIMARY KEY, odoo_user_id INTEGER)"))
        conn.execute(text("INSERT INTO odoo_credenciales VALUES (1, 41)"))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_the_ml_coupon_campaigns_revision() -> None:
    """Assigned by the orchestrator: after 20270127_ml_coupon_campaigns (main head)."""
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == (REVISION, "20270127_ml_coupon_campaigns")


@pytest.mark.postgres
def test_adds_a_nullable_column_and_the_downgrade_drops_it() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert dict(conn.execute(text(_COLUMNAS)).all())["calendario_visto_el"] == "YES"
            assert conn.execute(text("SELECT calendario_visto_el FROM odoo_credenciales")).scalar() is None
        run_migration(eng, "downgrade", _PATH)
        with eng.begin() as conn:
            assert "calendario_visto_el" not in dict(conn.execute(text(_COLUMNAS)).all())
