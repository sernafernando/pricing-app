"""Migration `20261212_anura_llamadas` on a real Postgres (anura-etapa1 S1): the calls table and the sync state, as the
models declare them, and the rotated refresh token row, chained after #2458 (ventas_editar_costo_permiso)."""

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

from app.models.anura import AnuraCredencial, AnuraLlamada, AnuraSyncEstado
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_REVISION = "20261212_anura_llamadas"
# Columns a later migration adds (20270133_anura_cuenta_atendio): the model has them, this migration does not.
POSTERIORES = {
    "anura_llamadas": {"cuenta_atendio_id", "atendio_leido_at"},
    "anura_sync_estado": {"cuentas_leidas_at"},  # 20270138
    "anura_credencial": {"sesion_desde"},  # 20270182
}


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
    schema = f"anura_mig_{uuid.uuid4().hex[:8]}"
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


def test_chains_after_the_fuera_cost_permission() -> None:
    module = _module()
    assert module.revision == _REVISION
    assert module.down_revision == "20261221_ventas_editar_costo_permiso"
    assert "Merge order: #2458 (ventas_editar_costo_permiso) -> this one." in module.__doc__


def test_its_parent_exists_in_the_tree_and_it_is_on_the_single_head_line() -> None:
    # gbs on #2457: a renamed or missing parent must fail here, not at deploy. Alembic builds the whole revision map,
    # so a down_revision no file declares raises; and a stale parent would leave two heads. A later migration
    # (20261213_whatsapp_vinculos) chains on this one, so it is an ancestor of the single head, not the head itself.
    script = ScriptDirectory(os.path.join(_BACKEND, "alembic"))
    parent = script.get_revision(_module().down_revision)
    assert parent is not None and parent.revision == _module().down_revision
    heads = script.get_heads()
    assert len(heads) == 1
    assert _REVISION in {r.revision for r in script.walk_revisions("base", heads[0])}


@pytest.mark.postgres
def test_upgrade_matches_the_models_and_downgrade_drops_them(engine: Engine) -> None:
    _step(engine, "upgrade")
    insp = inspect(engine)
    for model in (AnuraLlamada, AnuraSyncEstado, AnuraCredencial):
        table = model.__table__
        later = POSTERIORES.get(table.name, set())
        assert {c["name"] for c in insp.get_columns(table.name)} == {c.name for c in table.columns} - later
    assert {u["column_names"][0] for u in insp.get_unique_constraints("anura_llamadas")} == {"anura_id"}
    assert {i["name"] for i in insp.get_indexes("anura_llamadas")} >= {
        "ix_anura_llamadas_fecha",
        "ix_anura_llamadas_numero_externo",
    }
    with pytest.raises(Exception), engine.begin() as conn:  # one state row only
        conn.execute(text("INSERT INTO anura_sync_estado (id) VALUES (2)"))
    with pytest.raises(Exception), engine.begin() as conn:  # one credential row only
        conn.execute(text("INSERT INTO anura_credencial (id, refresh_token, origen_env) VALUES (2, 'x', 'y')"))

    _step(engine, "downgrade")
    assert not {"anura_llamadas", "anura_sync_estado", "anura_credencial"} & set(inspect(engine).get_table_names())
