"""`20261211_clientes_contacto_vendedor` on Postgres (vpf-vendedores-multi PR3): the contact table keeps one active
row per customer, kind and normalized value (a removed one does not count), only known kinds and sources; the
vendedor table one row per customer; both permissions go to ADMIN; the downgrade removes it all. Invented data."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.postgres

_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "20261211_clientes_contacto_vendedor.py"
_STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY)",
    "CREATE TABLE roles (id INTEGER PRIMARY KEY, codigo VARCHAR(50))",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre TEXT, descripcion TEXT, "
    "categoria TEXT, orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMP)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios_permisos_override (usuario_id INTEGER, permiso_id INTEGER)",
    "INSERT INTO usuarios VALUES (7)",
    "INSERT INTO roles VALUES (1, 'ADMIN'), (2, 'VENTAS')",
]
_INSERT = (
    "INSERT INTO clientes_contactos (cust_id, tipo, valor, valor_normalizado, fuente, creado_por, borrado_at) "
    "VALUES (:c, :t, :v, :n, :f, 7, :b)"
)


def _step(engine, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("migration_clientes_contacto", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine():
    from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"cli_contacto_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            for statement in _STUBS:
                conn.execute(text(statement))
        _step(eng, "upgrade")
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _insert(engine, **values) -> None:
    row = {"c": 100, "t": "telefono", "v": "11 2345-6789", "n": "1123456789", "f": "manual", "b": None, **values}
    with engine.begin() as conn:
        conn.execute(text(_INSERT), row)


def _rejects(engine, **values) -> None:
    with pytest.raises(IntegrityError):
        _insert(engine, **values)


def test_one_active_value_per_customer_and_kind(engine):
    _insert(engine)
    _rejects(engine, v="(011) 2345-6789")
    # Another customer, another kind, or a removed row do not collide.
    _insert(engine, c=101)
    _insert(engine, t="email", v="1123456789", n="1123456789")
    with engine.begin() as conn:
        conn.execute(text("UPDATE clientes_contactos SET borrado_at = now() WHERE cust_id = 100 AND tipo = 'telefono'"))
    _insert(engine)


def test_only_known_kinds_and_sources(engine):
    _rejects(engine, t="fax")
    _rejects(engine, f="gbp")
    _insert(engine, f="whatsapp")


def test_one_vendedor_per_customer(engine):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO cliente_vendedor (cust_id, sm_id, asignado_por) VALUES (100, 5, 7)"))
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO cliente_vendedor (cust_id, sm_id, asignado_por) VALUES (100, 6, 7)"))


def test_permissions_go_to_admin_and_the_downgrade_removes_everything(engine):
    with engine.connect() as conn:
        granted = conn.execute(
            text(
                "SELECT r.codigo, p.codigo, p.categoria FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id "
                "JOIN permisos p ON p.id = rp.permiso_id ORDER BY p.codigo"
            )
        ).all()
    assert [tuple(g) for g in granted] == [
        ("ADMIN", "clientes.asignar_vendedor", "clientes"),
        ("ADMIN", "clientes.editar_contacto", "clientes"),
    ]
    _step(engine, "downgrade")
    with engine.connect() as conn:
        tables = {
            r[0] for r in conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"))
        }
        permisos = conn.execute(text("SELECT count(*) FROM permisos")).scalar()
    assert not {"clientes_contactos", "cliente_vendedor"} & tables
    assert permisos == 0
