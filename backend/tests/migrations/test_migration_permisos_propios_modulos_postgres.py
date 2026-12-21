"""Migration `20270163_permisos_propios_modulos` (owner 21/12, TP-Link role): seeds the own permission of seven
modules and grants each one to everyone who sees the module today, except the TP-Link role, so nobody else loses a
module on deploy. Upgrade, re-run and downgrade on a real Postgres with the ORM's own permission tables."""

from __future__ import annotations

import importlib.util
import os
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, text

from app.models.permiso import Permiso, RolPermisoBase, UsuarioPermisoOverride
from app.models.rol import Rol
from tests.services.sell._schema import throwaway_schema

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", "20270163_permisos_propios_modulos.py")
_SPEC = importlib.util.spec_from_file_location("permisos_propios_modulos_migration", _PATH)
_MIGRATION = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MIGRATION)

TPLINK = _MIGRATION.TPLINK_ROLES[0]
PARA_TODOS = [
    "pendientes.ver",
    "calendario.ver",
    "cumpleanos.ver",
    "novedades.ver",
    "ayuda.ver",
    "notificaciones.ver",
]
GANANCIA = "ml_metricas.ver_ganancia"

# usuarios: 7 VENTAS with ver_ganancia granted per user, 8 TP-Link with ver_ganancia granted per user, 9 DEPOSITO.
_STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY, rol_id INTEGER)",
    "INSERT INTO usuarios VALUES (7, 2), (8, 3), (9, 4)",
]
_ROLES_CON = text("""
    SELECT r.codigo FROM roles_permisos_base rp
    JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id
    WHERE p.codigo = :codigo ORDER BY r.codigo
""")
_USUARIOS_CON = text("""
    SELECT o.usuario_id FROM usuarios_permisos_override o JOIN permisos p ON p.id = o.permiso_id
    WHERE p.codigo = :codigo AND o.concedido ORDER BY o.usuario_id
""")


def _step(engine: Engine, step: str) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(_MIGRATION, step)()


def _seed(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(f"""
                INSERT INTO roles (id, codigo, nombre, es_sistema, orden, activo) VALUES
                (1, 'ADMIN', 'Admin', true, 1, true), (2, 'VENTAS', 'Ventas', true, 2, true),
                (3, '{TPLINK}', 'TP-Link', false, 3, true), (4, 'DEPOSITO', 'Depósito', false, 4, true)
            """)
        )
        conn.execute(
            text(f"""
                INSERT INTO permisos (id, codigo, nombre, descripcion, categoria, orden, es_critico)
                VALUES (100, '{GANANCIA}', 'Ver ganancia', '', 'ventas_ml', 1, false)
            """)
        )
        # ADMIN and the TP-Link role have ver_ganancia by role; VENTAS and DEPOSITO do not.
        conn.execute(text("INSERT INTO roles_permisos_base (rol_id, permiso_id) VALUES (1, 100), (3, 100)"))
        conn.execute(
            text("""
                INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido)
                VALUES (7, 100, true), (8, 100, true)
            """)
        )


@pytest.fixture
def engine() -> Iterator[Engine]:
    tables = [Rol.__table__, Permiso.__table__, RolPermisoBase.__table__, UsuarioPermisoOverride.__table__]
    with throwaway_schema("permisos_propios_modulos", tables, _STUBS, after=_seed) as engine:
        yield engine


def _roles(engine: Engine, codigo: str) -> list[str]:
    with engine.connect() as conn:
        return conn.execute(_ROLES_CON, {"codigo": codigo}).scalars().all()


def _usuarios(engine: Engine, codigo: str) -> list[int]:
    with engine.connect() as conn:
        return conn.execute(_USUARIOS_CON, {"codigo": codigo}).scalars().all()


@pytest.mark.parametrize("codigo", PARA_TODOS)
def test_a_module_everyone_saw_goes_to_every_role_but_tplink(engine: Engine, codigo: str) -> None:
    _step(engine, "upgrade")

    assert _roles(engine, codigo) == ["ADMIN", "DEPOSITO", "VENTAS"]
    assert _usuarios(engine, codigo) == []


def test_ml_ads_goes_to_whoever_had_ver_ganancia_but_the_tplink_role_and_its_users(engine: Engine) -> None:
    _step(engine, "upgrade")

    assert _roles(engine, "ml_ads.ver") == ["ADMIN"]
    assert _usuarios(engine, "ml_ads.ver") == [7]


def test_the_seven_permissions_exist_once_with_their_category(engine: Engine) -> None:
    _step(engine, "upgrade")
    _step(engine, "upgrade")

    with engine.connect() as conn:
        filas = dict(
            conn.execute(
                text("SELECT codigo, categoria FROM permisos WHERE codigo <> :g ORDER BY codigo"), {"g": GANANCIA}
            ).all()
        )
        grants = conn.execute(text("SELECT COUNT(*) FROM roles_permisos_base")).scalar_one()

    assert set(filas) == {*PARA_TODOS, "ml_ads.ver"}
    assert all(filas.values())
    assert grants == 2 + 6 * 3 + 1  # the seed's two + six modules x three roles + ML Ads to ADMIN


def test_downgrade_drops_the_permissions_and_every_grant_and_keeps_ver_ganancia(engine: Engine) -> None:
    _step(engine, "upgrade")
    _step(engine, "downgrade")

    with engine.connect() as conn:
        permisos = conn.execute(text("SELECT codigo FROM permisos")).scalars().all()
        grants = conn.execute(text("SELECT COUNT(*) FROM roles_permisos_base")).scalar_one()
        overrides = conn.execute(text("SELECT COUNT(*) FROM usuarios_permisos_override")).scalar_one()

    assert permisos == [GANANCIA]
    assert grants == 2
    assert overrides == 2
