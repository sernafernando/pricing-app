"""Migration `20270136_mail_envios` on a real Postgres: drafts go with their user, the record keeps a deleted user's
send, a deleted mail leaves the reference empty, and the downgrade drops both tables."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, exc, text

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20270136_mail_envios"

_DDL = """
CREATE TABLE usuarios (id serial PRIMARY KEY);
CREATE TABLE mail_buzones (id serial PRIMARY KEY);
CREATE TABLE mail_mensajes (id bigserial PRIMARY KEY);
INSERT INTO usuarios (id) VALUES (1);
INSERT INTO mail_buzones (id) VALUES (1);
INSERT INTO mail_mensajes (id) VALUES (1);
CREATE TABLE crm_clasificaciones (
    id serial PRIMARY KEY, usuario_id int, fecha date NOT NULL, origen varchar(10) NOT NULL,
    anura_llamada_id bigint, whatsapp_chat_id bigint, tipo varchar(20) NOT NULL,
    CONSTRAINT ck_crm_clasificaciones_origen CHECK (
        (origen = 'llamada' AND anura_llamada_id IS NOT NULL AND whatsapp_chat_id IS NULL) OR
        (origen = 'whatsapp' AND whatsapp_chat_id IS NOT NULL AND anura_llamada_id IS NULL)),
    CONSTRAINT ck_crm_clasificaciones_cierre_whatsapp CHECK (
        tipo NOT IN ('no_correspondia', 'contactado_mail') OR origen = 'whatsapp')
);
"""

_MAIL_LISTO = (
    "INSERT INTO crm_clasificaciones (usuario_id, fecha, origen, mail_mensaje_id, tipo) "
    "VALUES (1, '2026-12-14', 'mail', 1, '{tipo}')"
)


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
    schema = f"mail_env_mig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql(_DDL)
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_one_parent_and_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(_REVISION).down_revision == "20270135_mail_mensajes"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO mail_borradores (usuario_id, buzon_id, en_respuesta_a, para, cc) VALUES (1, 1, 1, '[]', '[]')"
            )
        )
        conn.execute(
            text("INSERT INTO mail_envios (usuario_id, buzon_id, para, cc, resultado) VALUES (1, 1, '[]', '[]', 'ok')")
        )
        conn.execute(text(_MAIL_LISTO.format(tipo="no_correspondia")))
    for tipo in ("contactado_mail", "cotizacion"):  # a mail item only closes "Listo"
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(_MAIL_LISTO.format(tipo=tipo)))
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:  # one close per mail item and day
        conn.execute(text(_MAIL_LISTO.format(tipo="no_correspondia")))
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM mail_mensajes"))
        assert conn.execute(text("SELECT count(*) FROM crm_clasificaciones")).scalar() == 0  # cascades
        assert conn.execute(text("SELECT en_respuesta_a FROM mail_borradores")).scalar() is None
        conn.execute(text("DELETE FROM usuarios"))
        assert conn.execute(text("SELECT count(*) FROM mail_borradores")).scalar() == 0
        assert conn.execute(text("SELECT usuario_id FROM mail_envios")).scalar() is None
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('mail_envios')")).scalar() is None
        columnas = conn.execute(
            text("SELECT column_name FROM information_schema.columns WHERE table_name = 'crm_clasificaciones'")
        ).scalars()
        assert "mail_mensaje_id" not in set(columnas)
