"""`20270149_tn_vinculaciones` (tn-vinculaciones S8): the per-variant TN links table, the per-field baseline, the push
log, and the permissions `tn.vinculaciones.ver` (ADMIN, like the TN reconcile tab's `admin.ver_tn_reconciliacion`)
and `tn.vinculaciones.corregir` (ADMIN, like `admin.gestionar_tn_publicacion`). The downgrade drops all of it, with
any later grant. Runs in a throwaway Postgres schema next to bare stand-ins of the permission and user tables."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270149_tn_vinculaciones"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_TABLAS = ("tn_vinculos_variante", "tn_sync_campos", "tn_push_log")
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
    "INSERT INTO usuarios DEFAULT VALUES",
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.nombre, p.categoria FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id ORDER BY r.codigo, p.codigo"
)


def _module():
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def _columnas(conn, tabla: str) -> dict[str, str]:
    return dict(
        conn.execute(
            text(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t"
            ),
            {"t": tabla},
        ).all()
    )


def test_chains_after_main_head() -> None:
    """down_revision is main's head when the PR is opened (S8); the parent adjusts it then."""
    module = _module()
    assert (module.revision, module.down_revision) == (REVISION, "20270147_gbp_ws_vendedores")


def test_the_chain_keeps_a_single_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    raiz = _PATH.parents[2]
    config = Config(str(raiz / "alembic.ini"))
    config.set_main_option("script_location", str(raiz / "alembic"))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1


def test_the_permissions_are_in_the_ventas_tn_category() -> None:
    from app.models.permiso import CategoriaPermiso

    assert {p["categoria"] for p in _module().PERMISOS} == {CategoriaPermiso.VENTAS_TN.value}


@pytest.mark.postgres
def test_creates_the_three_tables() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert _columnas(conn, "tn_vinculos_variante") == {
                "tn_variant_id": "bigint",
                "tn_product_id": "bigint",
                "item_id": "integer",
                "origen": "character varying",
                "estado": "character varying",
                "motivo_estado": "character varying",
                "gbp_item_id": "integer",
                "gbp_relation_id": "bigint",
                "gbp_last_price": "numeric",
                "gbp_last_promo": "numeric",
                "gbp_last_stock": "numeric",
                "gbp_last_update": "timestamp without time zone",
                "gbp_disabled": "boolean",
                "gbp_leido_el": "timestamp with time zone",
                "en_piloto": "boolean",
                "motivo": "text",
                "updated_by": "integer",
                "updated_at": "timestamp with time zone",
            }
            assert set(_columnas(conn, "tn_sync_campos")) == {
                "tn_variant_id",
                "campo",
                "valor_tn",
                "valor_nuestro_base",
                "base_el",
                "empujado_el",
                "empujado_valor",
            }
            assert set(_columnas(conn, "tn_push_log")) == {
                "id",
                "tn_variant_id",
                "campo",
                "valor_tn",
                "valor_nuevo",
                "modo",
                "ok",
                "status_code",
                "detalle",
                "usuario_id",
                "creado_el",
            }
            conn.execute(
                text(
                    "INSERT INTO tn_vinculos_variante (tn_variant_id, tn_product_id, origen, estado, updated_by) "
                    "VALUES (1586768712, 385471153, 'gbp', 'sin_vincular', 1)"
                )
            )
            fila = conn.execute(
                text("SELECT gbp_disabled, en_piloto, updated_at IS NOT NULL FROM tn_vinculos_variante")
            ).one()
            assert tuple(fila) == (False, False, True)
            conn.execute(text("INSERT INTO tn_sync_campos (tn_variant_id, campo) VALUES (1586768712, 'precio')"))
            conn.execute(
                text("INSERT INTO tn_push_log (tn_variant_id, campo, modo) VALUES (1586768712, 'precio', 'sombra')")
            )
            conn.execute(text("DELETE FROM usuarios"))
            assert conn.execute(text("SELECT updated_by FROM tn_vinculos_variante")).scalar() is None
        with pytest.raises(IntegrityError), eng.begin() as conn:
            conn.execute(text("INSERT INTO tn_sync_campos (tn_variant_id, campo) VALUES (1586768712, 'precio')"))


@pytest.mark.postgres
def test_admins_get_both_permissions_and_the_downgrade_removes_everything() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "tn.vinculaciones.corregir", "Corregir vinculaciones TN", "ventas_tn"),
                ("ADMIN", "tn.vinculaciones.ver", "Ver vinculaciones TN", "ventas_tn"),
            ]
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT 2, p.id, true FROM permisos p WHERE p.codigo = 'tn.vinculaciones.ver'"
                )
            )
        run_migration(eng, "upgrade", _PATH)  # idempotent
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM permisos")).scalar_one() == 2
            assert conn.execute(text("SELECT count(*) FROM roles_permisos_base")).scalar_one() == 2
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
            for tabla in _TABLAS:
                assert conn.execute(text(f"SELECT to_regclass('{tabla}')")).scalar() is None, tabla
