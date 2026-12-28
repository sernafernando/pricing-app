"""Migration `20270201_mp_transferencias` on a real Postgres: the tables are the models', only SUPERADMIN and ADMIN get
the permission, a stretch is never made twice at once, and a clean downgrade."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, Engine, Integer, MetaData, Table, text
from sqlalchemy.exc import IntegrityError

from app.models.mercadopago import MpInforme, MpTransferencia
from tests.conftest import _restore_pristine_pg_types
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_VERSIONS = Path(__file__).parents[2] / "alembic" / "versions"
_FILE = _VERSIONS / "20270201_mercadopago_transferencias.py"
_TASK = _VERSIONS / "20270208_mp_report_task.py"
_TABLAS = ("mp_informes", "mp_transferencias")
_PADRES = [
    "CREATE TABLE usuarios (id int PRIMARY KEY)",
    "CREATE TABLE roles (id int PRIMARY KEY, codigo text)",
    "CREATE TABLE permisos (id serial PRIMARY KEY, codigo text UNIQUE, nombre text, descripcion text, categoria text,"
    " orden int, es_critico boolean, created_at timestamptz)",
    "CREATE TABLE roles_permisos_base (rol_id int, permiso_id int, UNIQUE (rol_id, permiso_id))",
    "CREATE TABLE usuarios_permisos_override (usuario_id int, permiso_id int)",
    "INSERT INTO roles VALUES (1, 'SUPERADMIN'), (2, 'ADMIN'), (3, 'VENTAS')",
]


def _step(engine: Engine, step: str, file: Path = _FILE) -> None:
    spec = importlib.util.spec_from_file_location("mig", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(module, step)()


def test_upgrade_and_downgrade() -> None:
    with throwaway_schema("mig_mp", [], _PADRES) as engine:
        _step(engine, "upgrade")
        _step(engine, "upgrade", _TASK)
        metadata = MetaData()
        Table("usuarios", metadata, Column("id", Integer, primary_key=True))
        # Other tests leave the models with SQLite's types.
        _restore_pristine_pg_types([MpInforme.__table__, MpTransferencia.__table__])
        for modelo in (MpInforme, MpTransferencia):
            modelo.__table__.to_metadata(metadata)
        with engine.connect() as conn:
            opts = {
                "compare_type": True,
                "include_object": lambda _, name, kind, *__: kind != "table" or name in _TABLAS,
            }
            assert compare_metadata(MigrationContext.configure(conn, opts=opts), metadata) == []
            roles = text("SELECT r.codigo FROM roles_permisos_base b JOIN roles r ON r.id = b.rol_id ORDER BY 1")
            assert conn.execute(roles).scalars().all() == ["ADMIN", "SUPERADMIN"]
        alta = text(
            "INSERT INTO mp_informes (desde, hasta, corte_at, estado) VALUES ('2026-11-01', '2026-11-03', now(), :e)"
        )
        with engine.begin() as conn:
            for estado in ("listo", "fallo", "pendiente"):
                conn.execute(alta, {"e": estado})
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(alta, {"e": "generando"})  # one of those dates is already on its way
            conn.execute(alta, {"e": "pendiente"})
        _step(engine, "downgrade", _TASK)
        _step(engine, "downgrade")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('mp_informes')")).scalar() is None
            assert conn.execute(text("SELECT count(*) FROM permisos")).scalar() == 0
