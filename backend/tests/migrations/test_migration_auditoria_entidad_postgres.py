"""`auditoria.entidad_tipo` / `entidad_id`: the entity a non-product audit row is about. DDL only (existing rows keep
their id in `item_id` until the backfill script moves it); the downgrade puts a moved id back in `item_id` before
dropping the columns, so nothing is lost. Runs in a throwaway Postgres schema next to a bare `auditoria`."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270105_auditoria_entidad"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(
            text("CREATE TABLE auditoria (id SERIAL PRIMARY KEY, item_id INTEGER, tipo_accion VARCHAR(50) NOT NULL)")
        )
        conn.execute(
            text(
                "INSERT INTO auditoria (item_id, tipo_accion) VALUES "
                "(12, 'WHATSAPP_INTERNO_AGREGADO'), (12, 'MODIFICAR_PRECIO_CLASICA')"
            )
        )
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_ventas_fuera_todos_vendedores_and_is_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270104_ventas_fuera_todos_vendedores"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_adds_the_columns_keeps_rows_and_the_downgrade_puts_moved_ids_back() -> None:
    filas = "SELECT item_id, tipo_accion FROM auditoria ORDER BY id"
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [
                tuple(r) for r in conn.execute(text("SELECT item_id, entidad_tipo, entidad_id FROM auditoria"))
            ] == [
                (12, None, None),
                (12, None, None),
            ]
            # what the backfill does to the WhatsApp row
            conn.execute(
                text(
                    "UPDATE auditoria SET entidad_tipo = 'whatsapp_interno', entidad_id = item_id, item_id = NULL "
                    "WHERE tipo_accion = 'WHATSAPP_INTERNO_AGREGADO'"
                )
            )

        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert [tuple(r) for r in conn.execute(text(filas))] == [
                (12, "WHATSAPP_INTERNO_AGREGADO"),
                (12, "MODIFICAR_PRECIO_CLASICA"),
            ]
            columnas = (
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'auditoria'"
            )
            assert {r[0] for r in conn.execute(text(columnas))} == {"id", "item_id", "tipo_accion"}
