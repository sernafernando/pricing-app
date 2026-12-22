"""Migration `20270167_ml_ads_ver_cupones` (owner 21/12, "tp-link no carga nada"): the coupons screen of ML Ads gets its
own permission, granted to the TP-Link role and to everyone who sees it today (ML Ads plus `ml_metricas.ver_ganancia`,
by role or per user), so nobody loses it on deploy. Upgrade, re-run and downgrade on a real Postgres."""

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
_PATH = os.path.join(_BACKEND_ROOT, "alembic", "versions", "20270167_ml_ads_ver_cupones.py")
_SPEC = importlib.util.spec_from_file_location("ml_ads_ver_cupones_migration", _PATH)
_MIGRATION = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MIGRATION)

CUPONES = "ml_ads.ver_cupones"
TPLINK = _MIGRATION.TPLINK_ROLES[0]

# Roles: ADMIN has ML Ads + ver_ganancia (sees coupons), VENTAS only ver_ganancia, DEPOSITO only ML Ads, the TP-Link
# role neither. Users: 7 VENTAS + ML Ads per user (sees coupons), 9 DEPOSITO + ver_ganancia per user (sees coupons),
# 6 VENTAS without ML Ads, 5 ADMIN denied ML Ads per user (does not see them), 8 TP-Link denied ML Ads per user.
# The permission service also unions additional roles (never SUPERADMIN) and, with no rol_id, the legacy enum role:
# 10 DEPOSITO + additional VENTAS (sees coupons, no single role has both), 11 legacy (rol_id NULL, enum VENTAS) + ML Ads
# per user (sees coupons), 12 DEPOSITO + additional ADMIN (sees coupons through ADMIN's grant), 13 VENTAS + additional
# ADMIN denied ML Ads per user (does not see them), 14 VENTAS + additional SUPERADMIN (ignored: does not see them).
_STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY, rol_id INTEGER, rol VARCHAR(30))",
    "INSERT INTO usuarios VALUES (5, 1, NULL), (6, 2, NULL), (7, 2, NULL), (8, 3, NULL), (9, 4, NULL), (10, 4, NULL),"
    " (11, NULL, 'VENTAS'), (12, 4, NULL), (13, 2, NULL), (14, 2, NULL)",
    "CREATE TABLE usuarios_roles_adicionales (id SERIAL PRIMARY KEY, usuario_id INTEGER, rol_id INTEGER)",
    "INSERT INTO usuarios_roles_adicionales (usuario_id, rol_id) VALUES (10, 2), (12, 1), (13, 1), (14, 5)",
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
                (3, '{TPLINK}', 'TP-Link', false, 3, true), (4, 'DEPOSITO', 'Depósito', false, 4, true),
                (5, 'SUPERADMIN', 'Superadmin', true, 5, true)
            """)
        )
        conn.execute(
            text("""
                INSERT INTO permisos (id, codigo, nombre, descripcion, categoria, orden, es_critico)
                VALUES (100, 'ml_metricas.ver_ganancia', 'Ver ganancia', '', 'ventas_ml', 1, false),
                (101, 'ml_ads.ver', 'Ver ML Ads', '', 'ventas_ml', 66, false)
            """)
        )
        conn.execute(
            text("INSERT INTO roles_permisos_base (rol_id, permiso_id) VALUES (1, 100), (1, 101), (2, 100), (4, 101)")
        )
        conn.execute(
            text("""
                INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido)
                VALUES (7, 101, true), (9, 100, true), (5, 101, false), (8, 101, false), (11, 101, true), (13, 101, false)
            """)
        )


@pytest.fixture
def engine() -> Iterator[Engine]:
    tables = [Rol.__table__, Permiso.__table__, RolPermisoBase.__table__, UsuarioPermisoOverride.__table__]
    with throwaway_schema("ml_ads_ver_cupones", tables, _STUBS, after=_seed) as engine:
        yield engine


def _roles(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return conn.execute(_ROLES_CON, {"codigo": CUPONES}).scalars().all()


def _usuarios(engine: Engine) -> list[int]:
    with engine.connect() as conn:
        return conn.execute(_USUARIOS_CON, {"codigo": CUPONES}).scalars().all()


def test_the_tplink_role_and_every_role_that_sees_the_coupons_today_get_it(engine: Engine) -> None:
    _step(engine, "upgrade")

    assert _roles(engine) == ["ADMIN", TPLINK]


def test_users_who_see_the_coupons_today_through_a_per_user_grant_get_it_per_user(engine: Engine) -> None:
    # 7 and 9 reach ML Ads + ver_ganancia mixing role and per-user grants; 5 and 6 do not see the coupons today.
    _step(engine, "upgrade")

    assert _usuarios(engine)[:2] == [7, 9]


def test_additional_roles_and_the_legacy_enum_role_count_like_the_permission_service(engine: Engine) -> None:
    # 10 has ML Ads from its role and ver_ganancia from an additional one; 11 has no rol_id (enum VENTAS) and ML Ads per
    # user. 12 is covered by its additional ADMIN role's grant; 14's additional SUPERADMIN role adds nothing.
    _step(engine, "upgrade")

    assert _usuarios(engine) == [7, 9, 10, 11]


def test_a_user_denied_ml_ads_in_a_role_that_gets_it_is_denied_the_coupons_per_user(engine: Engine) -> None:
    # 5 sits in ADMIN (which gets it) but is denied ML Ads: still no coupons. The TP-Link user 8 keeps them.
    _step(engine, "upgrade")

    with engine.connect() as conn:
        denegados = (
            conn.execute(
                text("""
                SELECT o.usuario_id FROM usuarios_permisos_override o JOIN permisos p ON p.id = o.permiso_id
                WHERE p.codigo = :codigo AND NOT o.concedido ORDER BY o.usuario_id
            """),
                {"codigo": CUPONES},
            )
            .scalars()
            .all()
        )
    assert denegados == [5, 13]  # 13: its additional ADMIN role gets it, but it is denied ML Ads per user


def test_it_exists_once_and_rerunning_adds_nothing(engine: Engine) -> None:
    _step(engine, "upgrade")
    _step(engine, "upgrade")

    with engine.connect() as conn:
        filas = conn.execute(text("SELECT categoria FROM permisos WHERE codigo = :c"), {"c": CUPONES}).all()
        grants = conn.execute(text("SELECT COUNT(*) FROM roles_permisos_base")).scalar_one()
        overrides = conn.execute(text("SELECT COUNT(*) FROM usuarios_permisos_override")).scalar_one()

    assert filas == [("ventas_ml",)]
    assert (grants, overrides) == (4 + 2, 6 + 4 + 2)


def test_downgrade_drops_the_permission_and_its_grants_only(engine: Engine) -> None:
    _step(engine, "upgrade")
    _step(engine, "downgrade")

    with engine.connect() as conn:
        permisos = conn.execute(text("SELECT codigo FROM permisos ORDER BY codigo")).scalars().all()
        grants = conn.execute(text("SELECT COUNT(*) FROM roles_permisos_base")).scalar_one()
        overrides = conn.execute(text("SELECT COUNT(*) FROM usuarios_permisos_override")).scalar_one()

    assert permisos == ["ml_ads.ver", "ml_metricas.ver_ganancia"]
    assert (grants, overrides) == (4, 6)
