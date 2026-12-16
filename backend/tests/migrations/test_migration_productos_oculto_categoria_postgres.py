"""`productos_erp.oculto_por_categoria` (#2738): a new NOT NULL flag that starts false on every existing row, with a
partial index on the true rows;
the downgrade drops it and keeps the rows. Runs in a throwaway Postgres schema next to a bare `productos_erp`."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270151_productos_oculto_categoria"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE productos_erp (item_id INTEGER PRIMARY KEY, activo BOOLEAN)"))
        conn.execute(text("INSERT INTO productos_erp (item_id, activo) VALUES (3443, true), (7, false)"))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_gbp_ws_vendedores_and_is_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270147_gbp_ws_vendedores"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_adds_the_flag_false_on_every_row_indexed_and_the_downgrade_drops_it() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            filas = conn.execute(text("SELECT item_id, activo, oculto_por_categoria FROM productos_erp ORDER BY 1"))
            assert [tuple(r) for r in filas] == [(7, False, False), (3443, True, False)]
            indices = dict(
                conn.execute(
                    text(
                        "SELECT indexname, indexdef FROM pg_indexes "
                        "WHERE tablename = 'productos_erp' AND schemaname = current_schema()"
                    )
                ).all()
            )
            assert "WHERE oculto_por_categoria" in indices["ix_productos_erp_oculto_por_categoria"]  # partial

        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            columnas = conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'productos_erp' AND table_schema = current_schema()"
                )
            )
            assert {r[0] for r in columnas} == {"item_id", "activo"}
            assert conn.execute(text("SELECT count(*) FROM productos_erp")).scalar() == 2
