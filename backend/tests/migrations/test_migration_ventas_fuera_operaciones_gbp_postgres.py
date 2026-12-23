"""Migration `20261222_ventas_fuera_operaciones_gbp` (odd/tasks/metricas-fuera-gbp-en-vivo.md T1): every existing
operation stays a PDF one ('pdf'), a GBP operation needs no upload (`carga_id` nullable) and its GBP keys are unique,
the backfill's backups get their table (`ventas_fuera_gbp_respaldos`), and the downgrade restores the previous schema.

Runs the migration on a throwaway schema with bare stand-ins of the two tables. The chain test needs
`20261213_whatsapp_vinculos` (PR #2459) in the tree. Invented data.
"""

from __future__ import annotations

import importlib.util
import os
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261222_ventas_fuera_operaciones_gbp"
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", f"{_REVISION}.py")
_STUBS = [
    "CREATE TABLE ventas_fuera_operaciones (id SERIAL PRIMARY KEY, carga_id INTEGER NOT NULL, numero INTEGER)",
    "CREATE TABLE ventas_fuera_operacion_lineas (id SERIAL PRIMARY KEY, operacion_id INTEGER NOT NULL)",
    "INSERT INTO ventas_fuera_operaciones (carga_id, numero) VALUES (1, 10), (1, 11)",
    "INSERT INTO ventas_fuera_operacion_lineas (operacion_id) VALUES (1), (2)",
]


def _module():
    spec = importlib.util.spec_from_file_location("vf_operaciones_gbp_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(_module(), step)()


def _columns(engine: Engine, table: str) -> dict[str, tuple[str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t"
            ),
            {"t": table},
        )
        return {name: (kind, nullable) for name, kind, nullable in rows}


def _scripts() -> ScriptDirectory:
    config = Config(os.path.join(_BACKEND_ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(_BACKEND_ROOT, "alembic"))
    return ScriptDirectory.from_config(config)


@pytest.fixture()
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_ops_gbp_mig", [], _STUBS) as eng:
        yield eng


def test_the_revision_chains_on_whatsapp_vinculos_under_a_single_head() -> None:
    scripts = _scripts()
    assert scripts.get_revision(_REVISION).down_revision == "20261213_whatsapp_vinculos"
    # Not `get_heads() == [this]`: later revisions (#2461) chain on top.
    (head,) = scripts.get_heads()
    assert _REVISION in {r.revision for r in scripts.iterate_revisions(head, "base")}


def test_upgrade_keeps_every_operation_a_pdf_one_and_makes_gbp_keys_unique(engine: Engine) -> None:
    _step(engine, "upgrade")

    ops = _columns(engine, "ventas_fuera_operaciones")
    assert ops["origen"] == ("character varying", "NO")
    assert (ops["ct_transaction"], ops["carga_id"]) == (("bigint", "YES"), ("integer", "YES"))
    assert _columns(engine, "ventas_fuera_operacion_lineas")["it_transaction"] == ("bigint", "YES")
    respaldos = _columns(engine, "ventas_fuera_gbp_respaldos")
    assert (respaldos["datos"], respaldos["aplicado_at"][1], respaldos["restaurado_at"][1]) == (
        ("jsonb", "NO"),
        "YES",
        "YES",
    )
    with engine.begin() as conn:
        assert conn.execute(text("SELECT origen FROM ventas_fuera_operaciones ORDER BY id")).scalars().all() == [
            "pdf",
            "pdf",
        ]
        conn.execute(text("INSERT INTO ventas_fuera_operaciones (origen, ct_transaction) VALUES ('gbp', 5)"))
    for sql in (
        "INSERT INTO ventas_fuera_operaciones (origen, ct_transaction) VALUES ('gbp', 5)",
        "UPDATE ventas_fuera_operacion_lineas SET it_transaction = 9",
    ):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(sql))


def test_downgrade_restores_the_previous_schema_without_the_gbp_operations(engine: Engine) -> None:
    antes = (_columns(engine, "ventas_fuera_operaciones"), _columns(engine, "ventas_fuera_operacion_lineas"))
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO ventas_fuera_operaciones (origen, ct_transaction) VALUES ('gbp', 5)"))

    _step(engine, "downgrade")

    assert (_columns(engine, "ventas_fuera_operaciones"), _columns(engine, "ventas_fuera_operacion_lineas")) == antes
    assert _columns(engine, "ventas_fuera_gbp_respaldos") == {}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT numero FROM ventas_fuera_operaciones ORDER BY id")).scalars().all() == [10, 11]
