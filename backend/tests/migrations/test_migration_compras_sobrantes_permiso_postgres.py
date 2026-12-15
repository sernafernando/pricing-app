"""Migration `20270140_compras_sobrantes_permiso` (Compras, owner 15/12): creates `pedido_compra_sobrantes`, seeds
`administracion.actualizar_oc_controlada` for ADMIN only, and its downgrade refuses while sobrantes exist (dropping
the table would lose which received units are excess). Real Postgres with the ORM's own permission tables."""

from __future__ import annotations

import importlib.util
import os
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from app.models.permiso import Permiso, RolPermisoBase, UsuarioPermisoOverride
from app.models.rol import Rol
from tests.services.sell._schema import throwaway_schema

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", "20270140_compras_sobrantes_permiso.py")
_CODIGO = "administracion.actualizar_oc_controlada"
_STUBS = ["CREATE TABLE usuarios (id INTEGER PRIMARY KEY)", "INSERT INTO usuarios VALUES (7)"]
_GRANTED_ROLES = text("""
    SELECT r.codigo FROM roles_permisos_base rp
    JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id
    WHERE p.codigo = :codigo ORDER BY r.codigo
""")


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("compras_sobrantes_permiso_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


def _seed_roles(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("""
                INSERT INTO roles (id, codigo, nombre, es_sistema, orden, activo)
                VALUES (1, 'SUPERADMIN', 'Superadmin', true, 0, true), (2, 'ADMIN', 'Admin', true, 1, true),
                       (3, 'DEPOSITO', 'Depósito', true, 2, true)
            """)
        )


@pytest.fixture
def engine() -> Iterator[Engine]:
    tables = [Rol.__table__, Permiso.__table__, RolPermisoBase.__table__, UsuarioPermisoOverride.__table__]
    with throwaway_schema("compras_sobrantes_permiso", tables, _STUBS, after=_seed_roles) as engine:
        yield engine


def _sobrante(engine: Engine, cantidad: str = "3") -> None:
    with engine.begin() as conn:
        conn.execute(
            text("""
                INSERT INTO pedido_compra_sobrantes (oc_comp_id, oc_bra_id, oc_poh_id, pod_id, cantidad, usuario_id)
                VALUES (1, 45, 500, 1, :c, 7)
            """),
            {"c": cantidad},
        )


def test_upgrade_creates_the_table_and_grants_the_permission_to_admin_only(engine: Engine) -> None:
    _step(engine, "upgrade")

    with engine.connect() as conn:
        assert "pedido_compra_sobrantes" in inspect(conn).get_table_names()
        assert conn.execute(text("SELECT es_critico FROM permisos WHERE codigo = :c"), {"c": _CODIGO}).scalar_one()
        assert conn.execute(_GRANTED_ROLES, {"codigo": _CODIGO}).scalars().all() == ["ADMIN"]


def test_the_table_takes_one_positive_sobrante_per_oc_line(engine: Engine) -> None:
    _step(engine, "upgrade")
    _sobrante(engine)

    with pytest.raises(Exception, match="uq_pcs_linea"):
        _sobrante(engine, "1")
    with pytest.raises(Exception, match="ck_pcs_cantidad_positiva"):
        with engine.begin() as conn:
            conn.execute(
                text("""
                    INSERT INTO pedido_compra_sobrantes (oc_comp_id, oc_bra_id, oc_poh_id, pod_id, cantidad)
                    VALUES (1, 45, 500, 2, 0)
                """)
            )


def test_downgrade_refuses_while_sobrantes_exist_and_changes_nothing(engine: Engine) -> None:
    _step(engine, "upgrade")
    _sobrante(engine)

    with pytest.raises(RuntimeError, match="pedido_compra_sobrantes has 1 row"):
        _step(engine, "downgrade")

    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM pedido_compra_sobrantes")).scalar_one() == 1
        assert conn.execute(_GRANTED_ROLES, {"codigo": _CODIGO}).scalars().all() == ["ADMIN"]


def test_downgrade_with_no_sobrantes_removes_table_grants_overrides_and_permission(engine: Engine) -> None:
    _step(engine, "upgrade")
    with engine.begin() as conn:
        conn.execute(
            text("""
                INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido)
                SELECT 7, id, true FROM permisos WHERE codigo = :c
            """),
            {"c": _CODIGO},
        )

    _step(engine, "downgrade")

    with engine.connect() as conn:
        assert "pedido_compra_sobrantes" not in inspect(conn).get_table_names()
        counts = [
            conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override")
        ]
    assert counts == [0, 0, 0]
