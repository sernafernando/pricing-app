"""Migration `20270144_preparacion_impresiones` on a real Postgres: the print log, the per-shipment claims with their
estado / claimed_at, the partial unique index that refuses a second non-reprint claim, and a clean downgrade."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20270144_preparacion_impresiones"


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", os.path.join(_VERSIONS, f"{_REVISION}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"prep_imp_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE usuarios (id serial PRIMARY KEY); INSERT INTO usuarios (id) VALUES (1);")
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_one_parent_and_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(_REVISION).down_revision == "20270143_mail_leido"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


def _impresion(conn, reimpresion: bool = False) -> str:
    return conn.execute(
        text(
            "INSERT INTO preparacion_impresiones (id, usuario_id, modo, reimpresion, tipo, filtros, shipment_ids) "
            "VALUES (gen_random_uuid(), 1, 'seleccion', :r, 'flex', '{}'::jsonb, '[\"101\"]'::jsonb) RETURNING id"
        ),
        {"r": reimpresion},
    ).scalar()


@pytest.mark.postgres
def test_upgrade_creates_the_log_and_the_claims_with_the_partial_unique_index(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        impresion = _impresion(conn)
        fila = conn.execute(
            text("SELECT reimpresion, impresos, created_at IS NOT NULL FROM preparacion_impresiones WHERE id = :i"),
            {"i": impresion},
        ).one()
        assert tuple(fila) == (False, [], True)
        conn.execute(
            text(
                "INSERT INTO preparacion_impresion_envios (impresion_id, shipment_id, reimpresion) "
                "VALUES (:i, '101', false)"
            ),
            {"i": impresion},
        )
        estado, reclamado = conn.execute(
            text("SELECT estado, claimed_at IS NOT NULL FROM preparacion_impresion_envios")
        ).one()
        assert (estado, reclamado) == ("pendiente", True)
        # Reprints are not restricted by the index.
        otra = _impresion(conn, reimpresion=True)
        for _ in range(2):
            conn.execute(
                text(
                    "INSERT INTO preparacion_impresion_envios (impresion_id, shipment_id, reimpresion, estado) "
                    "VALUES (:i, '101', true, 'impreso')"
                ),
                {"i": otra},
            )
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO preparacion_impresion_envios (impresion_id, shipment_id, reimpresion) "
                    "VALUES (:i, '101', false)"
                ),
                {"i": impresion},
            )
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO preparacion_impresion_envios (impresion_id, shipment_id, reimpresion, estado) "
                    "VALUES (:i, '102', false, 'otro')"
                ),
                {"i": impresion},
            )
    # The audit log never disappears with a user: deleting one who printed is refused.
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM usuarios WHERE id = 1"))
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM usuarios")).scalar() == 1
        # Deleting the print deletes its claims.
        conn.execute(text("DELETE FROM preparacion_impresiones"))
        assert conn.execute(text("SELECT count(*) FROM preparacion_impresion_envios")).scalar() == 0

    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('preparacion_impresiones')")).scalar() is None
        assert conn.execute(text("SELECT to_regclass('preparacion_impresion_envios')")).scalar() is None
