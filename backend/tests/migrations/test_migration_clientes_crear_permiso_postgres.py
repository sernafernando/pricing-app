"""`20270142_clientes_crear_permiso` (cargador-clientes S1): the permission `clientes.crear`, create customers from
Pricing. Owner: "Vendedores y administración" -> seeded for the VENTAS and ADMIN roles (there is no separate
administración role); it can be granted or removed per role or per user like any other. The downgrade removes it with
any later grant. It also creates the new, empty claim table `clientes_altas_en_curso` (S11, S12), dropped by the
downgrade. Runs in a throwaway Postgres schema next to bare stand-ins of the permission and user tables."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270142_clientes_crear_permiso"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY)",
    "CREATE TABLE roles (id SERIAL PRIMARY KEY, codigo VARCHAR(50) UNIQUE)",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre TEXT, descripcion TEXT, "
    "categoria TEXT, orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMPTZ)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios_permisos_override (id SERIAL PRIMARY KEY, usuario_id INTEGER, permiso_id INTEGER, "
    "concedido BOOLEAN NOT NULL, otorgado_por_id INTEGER, motivo TEXT, created_at TIMESTAMPTZ, "
    "CONSTRAINT uq_usuario_permiso UNIQUE (usuario_id, permiso_id))",
    "INSERT INTO roles (codigo) VALUES ('SUPERADMIN'), ('ADMIN'), ('GERENTE'), ('PRICING'), ('VENTAS')",
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.nombre, p.categoria, p.es_critico FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id ORDER BY r.codigo"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_the_customer_mapping_table() -> None:
    """Assigned by the orchestrator (15/12): after 20270141_odoo_clientes."""
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == (REVISION, "20270141_odoo_clientes")


def test_the_chain_keeps_a_single_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    raiz = _PATH.parents[2]
    config = Config(str(raiz / "alembic.ini"))
    config.set_main_option("script_location", str(raiz / "alembic"))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1


def test_the_permission_is_in_the_clientes_category() -> None:
    from app.models.permiso import CategoriaPermiso

    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PERMISO["codigo"] == "clientes.crear"
    assert module.PERMISO["categoria"] == CategoriaPermiso.CLIENTES.value


@pytest.mark.postgres
def test_sellers_and_admins_get_it_and_the_downgrade_removes_every_grant() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "clientes.crear", "Crear clientes", "clientes", False),
                ("VENTAS", "clientes.crear", "Crear clientes", "clientes", False),
            ]
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT 2, p.id, true FROM permisos p WHERE p.codigo = 'clientes.crear'"
                )
            )
        run_migration(eng, "upgrade", _PATH)  # idempotent: ON CONFLICT DO NOTHING
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM permisos")).scalar_one() == 1
            assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar_one() == 2
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table


@pytest.mark.postgres
def test_creates_the_claim_table_and_the_downgrade_drops_it() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            columnas = dict(
                conn.execute(
                    text(
                        "SELECT column_name, data_type FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = 'clientes_altas_en_curso'"
                    )
                ).all()
            )
            assert columnas == {
                "documento": "character varying",
                "estado": "character varying",
                "datos": "json",
                "creado_por_usuario_id": "integer",
                "creado_el": "timestamp with time zone",
                "actualizado_el": "timestamp with time zone",
                "intentos": "integer",
                "proximo_intento_el": "timestamp with time zone",
                "ultimo_error": "character varying",
            }
            conn.execute(text("INSERT INTO clientes_altas_en_curso (documento, datos) VALUES ('12345678', '{}')"))
            fila = conn.execute(text("SELECT estado, intentos FROM clientes_altas_en_curso")).one()
            assert tuple(fila) == ("en_curso", 0)
        # Primary key on the document.
        with pytest.raises(IntegrityError), eng.begin() as conn:
            conn.execute(text("INSERT INTO clientes_altas_en_curso (documento, datos) VALUES ('12345678', '{}')"))
        # Only the two states.
        with pytest.raises(IntegrityError), eng.begin() as conn:
            conn.execute(
                text("INSERT INTO clientes_altas_en_curso (documento, estado, datos) VALUES ('1', 'listo', '{}')")
            )
        run_migration(eng, "upgrade", _PATH)  # idempotent: the table is not created twice
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('clientes_altas_en_curso')")).scalar() is None
