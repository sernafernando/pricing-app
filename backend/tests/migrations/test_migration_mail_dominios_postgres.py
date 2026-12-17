"""Migration `20270157_mail_dominios` on a real Postgres: one row per domain, and the upgrade fills one per domain
that already has mailboxes, from the servers most of them use, flagging "address = user" only when every one of
them logs in with its address. `mail_buzones` is not touched; the downgrade drops the table."""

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
_REVISION = "20270157_mail_dominios"

_DDL = """
CREATE TABLE usuarios (id serial PRIMARY KEY);
CREATE TABLE mail_buzones (
    id serial PRIMARY KEY, direccion varchar(255) NOT NULL, imap_host varchar(255) NOT NULL,
    imap_puerto integer NOT NULL, smtp_host varchar(255) NOT NULL, smtp_puerto integer NOT NULL,
    usuario varchar(255) NOT NULL
);
INSERT INTO mail_buzones (direccion, imap_host, imap_puerto, smtp_host, smtp_puerto, usuario) VALUES
    ('ventas@example.com', 'imap.example.com', 993, 'smtp.example.com', 465, 'ventas@example.com'),
    ('compras@example.com', 'imap.example.com', 993, 'smtp.example.com', 465, 'COMPRAS@example.com'),
    ('rara@example.com', 'imap.raro.com', 993, 'smtp.raro.com', 587, 'rara@example.com'),
    ('ana@otro.com', 'mail.otro.com', 993, 'mail.otro.com', 587, 'ana');
"""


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
    schema = f"mail_dominios_mig_{uuid.uuid4().hex[:8]}"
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
    assert script.get_revision(_REVISION).down_revision == "20270156_mail_firmas"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_fills_one_domain_per_mailbox_domain_and_downgrade_drops_it(engine) -> None:
    with engine.connect() as conn:
        antes = conn.execute(text("SELECT * FROM mail_buzones ORDER BY id")).all()
    _step(engine, "upgrade")
    with engine.connect() as conn:
        filas = conn.execute(
            text(
                "SELECT dominio, imap_host, imap_puerto, smtp_host, smtp_puerto, usuario_es_direccion"
                " FROM mail_dominios ORDER BY dominio"
            )
        ).all()
        assert [tuple(f) for f in filas] == [
            ("example.com", "imap.example.com", 993, "smtp.example.com", 465, True),  # rara's servers: an exception
            ("otro.com", "mail.otro.com", 993, "mail.otro.com", 587, False),
        ]
        assert conn.execute(text("SELECT * FROM mail_buzones ORDER BY id")).all() == antes
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO mail_dominios (dominio, imap_host, imap_puerto, smtp_host, smtp_puerto)"
                " VALUES ('otro.com', 'x', 993, 'x', 465)"
            )
        )
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('mail_dominios')")).scalar() is None


@pytest.mark.postgres
def test_one_mailbox_with_another_user_leaves_the_flag_off(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE mail_buzones SET usuario = 'ventas' WHERE direccion = 'ventas@example.com'"))
    _step(engine, "upgrade")
    with engine.connect() as conn:
        assert (
            conn.execute(text("SELECT usuario_es_direccion FROM mail_dominios WHERE dominio = 'example.com'")).scalar()
            is False
        )
