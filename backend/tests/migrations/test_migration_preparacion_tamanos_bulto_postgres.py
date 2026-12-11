"""Migration `20270129_preparacion_tamanos_bulto` on a real Postgres: seeded cutoffs and switch, and the new tab
permission granted to exactly whoever holds `envios_flex.ver` (role grants and user overrides, denials included)."""

from __future__ import annotations

import importlib.util
import os
import uuid
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, create_engine, text

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.ml_ads.test_account_level_migration import _script_directory

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20270129_preparacion_tamanos_bulto"

_DDL = """
CREATE TABLE usuarios (id serial PRIMARY KEY);
CREATE TABLE roles (id serial PRIMARY KEY, codigo varchar(50) UNIQUE);
CREATE TABLE permisos (
    id serial PRIMARY KEY, codigo varchar(100) UNIQUE NOT NULL, nombre varchar(200), descripcion text,
    categoria varchar(50), orden int, es_critico boolean, created_at timestamptz
);
CREATE TABLE roles_permisos_base (
    id serial PRIMARY KEY, rol_id int REFERENCES roles(id), permiso_id int REFERENCES permisos(id) ON DELETE CASCADE,
    UNIQUE (rol_id, permiso_id)
);
CREATE TABLE usuarios_permisos_override (
    id serial PRIMARY KEY, usuario_id int REFERENCES usuarios(id), permiso_id int REFERENCES permisos(id) ON DELETE CASCADE,
    concedido boolean NOT NULL, otorgado_por_id int, motivo text, created_at timestamptz DEFAULT now()
);
INSERT INTO usuarios (id) VALUES (1), (2), (3);
INSERT INTO roles (id, codigo) VALUES (1, 'ADMIN'), (2, 'DEPOSITO'), (3, 'VENTAS');
INSERT INTO permisos (codigo) VALUES ('envios_flex.ver'), ('otro.permiso');
INSERT INTO roles_permisos_base (rol_id, permiso_id) VALUES (1, 1), (2, 1), (3, 2);
INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) VALUES (1, 1, true), (2, 1, false), (3, 2, true);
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
    schema = f"prep_tam_mig_{uuid.uuid4().hex[:8]}"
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


@pytest.mark.skipif(
    not os.path.exists(os.path.join(_VERSIONS, "20270128_odoo_calendario_visto.py")),
    reason="provisional: the parent (#2635) has not merged into this branch yet",
)
def test_one_parent_and_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(_REVISION).down_revision == "20270128_odoo_calendario_visto"
    [head] = script.get_heads()
    assert _REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_seeds_config_and_copies_envios_flex_ver(engine) -> None:
    _step(engine, "upgrade")
    with engine.connect() as conn:
        config = conn.execute(
            text(
                "SELECT chico_max_volumen_cm3, chico_max_peso_kg, mediano_max_volumen_cm3, mediano_max_peso_kg, "
                "grande_lado_cm, auto_cargar FROM preparacion_etiquetas_config WHERE id = 1"
            )
        ).one()
        roles = (
            conn.execute(
                text(
                    "SELECT r.codigo FROM roles_permisos_base x JOIN roles r ON r.id = x.rol_id "
                    "JOIN permisos p ON p.id = x.permiso_id WHERE p.codigo = 'preparacion.etiquetas_ml' ORDER BY 1"
                )
            )
            .scalars()
            .all()
        )
        overrides = conn.execute(
            text(
                "SELECT o.usuario_id, o.concedido FROM usuarios_permisos_override o JOIN permisos p "
                "ON p.id = o.permiso_id WHERE p.codigo = 'preparacion.etiquetas_ml' ORDER BY 1"
            )
        ).all()
    assert tuple(float(v) for v in config[:5]) == (4000, 1, 20000, 5, 60) and config[5] is True
    assert roles == ["ADMIN", "DEPOSITO"]
    assert [tuple(o) for o in overrides] == [(1, True), (2, False)]

    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('preparacion_etiquetas_config')")).scalar() is None
        assert (
            conn.execute(text("SELECT count(*) FROM permisos WHERE codigo = 'preparacion.etiquetas_ml'")).scalar() == 0
        )
