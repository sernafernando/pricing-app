"""Migration `20270138_anura_internos` on a real Postgres: a person may hold several Anura internos (owner 14/12).

The single `rrhh_empleados.anura_cuenta_id` becomes the table `rrhh_empleado_internos` (one interno belongs to at most
one person), every existing mapping copied; `anura_cuentas` keeps Anura's accounts for their labels. The downgrade
keeps one interno per person (the lowest id): lossy for people with two or more.

Chained after `20270137_odoo_proyectos_permiso` and on the single head line (checked through alembic's
`ScriptDirectory`); the up/down tests run this revision through alembic's `MigrationContext`/`Operations` against a
throwaway schema built as the parent leaves the tables it touches (as
`test_migration_anura_cuenta_atendio_postgres.py`)."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20270138_anura_internos"
_PAIRS = "SELECT empleado_id, anura_cuenta_id FROM rrhh_empleado_internos ORDER BY empleado_id, anura_cuenta_id"


def _module():
    path = os.path.join(_BACKEND, "alembic", "versions", f"{_REVISION}.py")
    spec = importlib.util.spec_from_file_location(f"{_REVISION}_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    module = _module()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"anura_internos_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _seed(engine: Engine) -> None:
    """`rrhh_empleados` as 20270109 leaves it and `anura_sync_estado` (only what this migration touches): three people
    with an interno, two without."""
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE anura_sync_estado (id INTEGER PRIMARY KEY)"))
        conn.execute(
            text("CREATE TABLE rrhh_empleados (id SERIAL PRIMARY KEY, legajo VARCHAR(20), anura_cuenta_id BIGINT)")
        )
        conn.execute(text("CREATE UNIQUE INDEX ix_rrhh_empleados_anura_cuenta_id ON rrhh_empleados (anura_cuenta_id)"))
        conn.execute(
            text(
                "INSERT INTO rrhh_empleados (id, legajo, anura_cuenta_id) VALUES "
                "(1, '1', 9400), (2, '2', NULL), (3, '3', 9101), (4, '4', NULL), (5, '5', 9502)"
            )
        )


def test_chains_after_the_odoo_proyectos_permiso_and_is_on_the_single_head_line() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (_REVISION, "20270137_odoo_proyectos_permiso")
    script = ScriptDirectory(os.path.join(_BACKEND, "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1
    assert _REVISION in {r.revision for r in script.walk_revisions("base", heads[0])}


@pytest.mark.postgres
def test_upgrade_copies_every_mapping_and_drops_the_single_column(engine: Engine) -> None:
    _seed(engine)
    with engine.connect() as conn:
        antes = conn.execute(text("SELECT count(*) FROM rrhh_empleados WHERE anura_cuenta_id IS NOT NULL")).scalar()

    _step(engine, "upgrade")

    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM rrhh_empleado_internos")).scalar() == antes == 3
        assert [tuple(r) for r in conn.execute(text(_PAIRS))] == [(1, 9400), (3, 9101), (5, 9502)]
        assert conn.execute(text("SELECT count(*) FROM anura_cuentas")).scalar() == 0
    insp = inspect(engine)
    assert "anura_cuenta_id" not in {c["name"] for c in insp.get_columns("rrhh_empleados")}
    assert "cuentas_leidas_at" in {c["name"] for c in insp.get_columns("anura_sync_estado")}
    assert {c["name"] for c in insp.get_columns("anura_cuentas")} == {
        "id",
        "nombre",
        "extension",
        "tipo",
        "actualizado_at",
    }

    # Now a person holds several internos; one interno still belongs to one person only.
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO rrhh_empleado_internos (empleado_id, anura_cuenta_id) VALUES (1, 9102)"))
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO rrhh_empleado_internos (empleado_id, anura_cuenta_id) VALUES (2, 9400)"))
    # A legajo deleted takes its internos with it.
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM rrhh_empleados WHERE id = 5"))
        assert conn.execute(text("SELECT count(*) FROM rrhh_empleado_internos WHERE empleado_id = 5")).scalar() == 0


@pytest.mark.postgres
def test_downgrade_keeps_the_lowest_interno_of_each_person(engine: Engine) -> None:
    _seed(engine)
    _step(engine, "upgrade")
    with engine.begin() as conn:  # person 1 now holds a second, lower interno; the higher one is lost on downgrade
        conn.execute(text("INSERT INTO rrhh_empleado_internos (empleado_id, anura_cuenta_id) VALUES (1, 9001)"))
        conn.execute(text("INSERT INTO anura_cuentas (id, nombre) VALUES (9400, 'Recepcion')"))

    _step(engine, "downgrade")

    with engine.connect() as conn:
        filas = conn.execute(text("SELECT id, anura_cuenta_id FROM rrhh_empleados ORDER BY id"))
        assert [tuple(r) for r in filas] == [(1, 9001), (2, None), (3, 9101), (4, None), (5, 9502)]
    insp = inspect(engine)
    assert not {"rrhh_empleado_internos", "anura_cuentas"} & set(insp.get_table_names())
    assert "cuentas_leidas_at" not in {c["name"] for c in insp.get_columns("anura_sync_estado")}
    (indice,) = [i for i in insp.get_indexes("rrhh_empleados") if i["name"] == "ix_rrhh_empleados_anura_cuenta_id"]
    assert indice["unique"] and indice["column_names"] == ["anura_cuenta_id"]
