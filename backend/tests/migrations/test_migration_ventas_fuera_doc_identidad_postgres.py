"""`20270125_ventas_fuera_doc_identidad` (incident 11/12 A3): a por fuera document's identity is (origen, tipo, letra,
punto_venta, numero), never its empresa label; `sm_id` (indexed) on operations; manual fixes keyed by `origen`. The
upgrade refuses while the same document is stored twice under two empresa labels; the downgrade restores the old keys.
Runs in a throwaway Postgres schema on bare stand-ins of the two tables as they are before it."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270125_ventas_fuera_doc_identidad"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE ventas_fuera_operaciones (id SERIAL PRIMARY KEY, origen VARCHAR(10) NOT NULL DEFAULT 'pdf',"
    " empresa VARCHAR(200) NOT NULL, tipo VARCHAR(5) NOT NULL, letra VARCHAR(2) NOT NULL, punto_venta INTEGER NOT NULL,"
    " numero INTEGER NOT NULL, CONSTRAINT uq_ventas_fuera_operaciones_doc"
    " UNIQUE (empresa, tipo, letra, punto_venta, numero))",
    "CREATE TABLE ventas_fuera_linea_overrides (id SERIAL PRIMARY KEY, empresa VARCHAR(200) NOT NULL,"
    " tipo VARCHAR(5) NOT NULL, letra VARCHAR(2) NOT NULL, punto_venta INTEGER NOT NULL, numero INTEGER NOT NULL,"
    " renglon INTEGER NOT NULL, CONSTRAINT uq_ventas_fuera_linea_overrides_linea"
    " UNIQUE (empresa, tipo, letra, punto_venta, numero, renglon))",
]


def _op(empresa: str, numero: int = 100, origen: str = "pdf") -> str:
    return (
        "INSERT INTO ventas_fuera_operaciones (origen, empresa, tipo, letra, punto_venta, numero)"
        f" VALUES ('{origen}', '{empresa}', 'Fc', 'A', 3, {numero})"
    )


def _stubs(eng, *filas: str) -> None:
    with eng.begin() as conn:
        for statement in (*_STUBS, *filas):
            conn.execute(text(statement))


def test_chains_right_after_the_whatsapp_folders_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270113_whatsapp_carpetas"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_refuses_while_the_same_document_is_stored_under_two_empresa_labels() -> None:
    """The owner's case: the same invoice under 2 empresas. The upgrade stops with a clear error, nothing changes."""

    def build(eng) -> None:
        _stubs(eng, _op("EMPRESA NORTE SRL"), _op("EMPRESA SUR SA"))
        with pytest.raises(RuntimeError, match="same document twice under different empresa labels"):
            run_migration(eng, "upgrade", _PATH)

    with throwaway_schema(build) as eng, eng.connect() as conn:
        columnas = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_schema = current_schema()"
                    " AND table_name = 'ventas_fuera_operaciones'"
                )
            )
        }
        assert "sm_id" not in columnas


@pytest.mark.postgres
def test_upgrade_keys_by_identity_without_empresa_and_downgrade_restores_the_old_keys() -> None:
    def build(eng) -> None:
        _stubs(
            eng,
            _op("GRUPO GAUSS SRL", 200, origen="gbp"),
            "INSERT INTO ventas_fuera_linea_overrides (empresa, tipo, letra, punto_venta, numero, renglon)"
            " VALUES ('GRUPO GAUSS SRL', 'Fc', 'A', 3, 200, 1), ('GRUPO GAUSS SRL', 'Fc', 'A', 3, 300, 1)",
        )
        run_migration(eng, "upgrade", _PATH)

    with throwaway_schema(build) as eng:
        with eng.begin() as conn:
            # A fix of a document whose GBP operation exists belongs to it; the others stay 'pdf'.
            assert conn.execute(
                text("SELECT numero, origen FROM ventas_fuera_linea_overrides ORDER BY numero")
            ).all() == [(200, "gbp"), (300, "pdf")]
            conn.execute(text(_op("EMPRESA NORTE SRL", 400)))
            conn.execute(text(_op("GRUPO GAUSS SRL", 200, origen="pdf")))  # a PDF control next to the GBP one
            conn.execute(text("UPDATE ventas_fuera_operaciones SET sm_id = 7 WHERE origen = 'gbp'"))
        with pytest.raises(IntegrityError), eng.begin() as conn:
            conn.execute(text(_op("EMPRESA SUR SA", 400)))  # another empresa label never stores it twice
        with eng.connect() as conn:
            indices = {
                r[0] for r in conn.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"))
            }
        assert "ix_ventas_fuera_operaciones_sm_id" in indices

        with pytest.raises(RuntimeError, match="--restaurar first"):
            run_migration(eng, "downgrade", _PATH)
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM ventas_fuera_operaciones WHERE origen = 'pdf' AND numero = 200"))
        run_migration(eng, "downgrade", _PATH)
        with eng.begin() as conn:
            conn.execute(text(_op("EMPRESA SUR SA", 400)))  # the old key allows it again
            columnas = {
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_schema = current_schema()"
                        " AND table_name IN ('ventas_fuera_operaciones',"
                        " 'ventas_fuera_linea_overrides')"
                    )
                )
            }
        assert {"sm_id", "origen"} & columnas == {"origen"}  # operations keep their own `origen`
