"""WAHA webhook (owner L5, whatsapp-vendedores-tarea.md): `whatsapp_envios` gets indexes on `waha_id` and
`mensaje_id`, the columns every stored own message is matched by (`reconcile._vincular_envios`); the downgrade drops
exactly those. Runs in a throwaway Postgres schema next to a bare stand-in of the table."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270109_whatsapp_envios_indices"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_INDICES = "SELECT indexname FROM pg_indexes WHERE tablename = 'whatsapp_envios' AND schemaname = current_schema()"


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(
            text("CREATE TABLE whatsapp_envios (id BIGSERIAL PRIMARY KEY, waha_id VARCHAR(255), mensaje_id BIGINT)")
        )
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_whatsapp_envios_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270108_whatsapp_envios"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_indexes_waha_id_and_mensaje_id_and_the_downgrade_drops_them() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            assert {r for (r,) in conn.execute(text(_INDICES))} == {
                "whatsapp_envios_pkey",
                "ix_whatsapp_envios_waha_id",
                "ix_whatsapp_envios_mensaje_id",
            }
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert {r for (r,) in conn.execute(text(_INDICES))} == {"whatsapp_envios_pkey"}
