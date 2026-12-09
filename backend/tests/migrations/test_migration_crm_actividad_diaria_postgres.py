"""`20270111_crm_actividad_diaria` (CRM D4 PR 2a): the daily activity table, one row per seller and day, with its
segment and non-negative counters enforced by the database, plus `crm.cargar_actividad` (VENTAS, ADMIN) and
`crm.ver_equipo` (ADMIN). The downgrade removes all of it, grants added later included. Runs in a throwaway Postgres
schema next to bare stand-ins of the tables it touches."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270111_crm_actividad_diaria"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE roles (id SERIAL PRIMARY KEY, codigo VARCHAR(50) UNIQUE)",
    "CREATE TABLE permisos (id SERIAL PRIMARY KEY, codigo VARCHAR(100) UNIQUE, nombre TEXT, descripcion TEXT, "
    "categoria TEXT, orden INTEGER, es_critico BOOLEAN, created_at TIMESTAMPTZ)",
    "CREATE TABLE roles_permisos_base (rol_id INTEGER, permiso_id INTEGER, PRIMARY KEY (rol_id, permiso_id))",
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY, username VARCHAR(100) UNIQUE)",
    "CREATE TABLE usuarios_permisos_override (id SERIAL PRIMARY KEY, usuario_id INTEGER, permiso_id INTEGER, "
    "concedido BOOLEAN NOT NULL, otorgado_por_id INTEGER, motivo TEXT, created_at TIMESTAMPTZ, "
    "CONSTRAINT uq_usuario_permiso UNIQUE (usuario_id, permiso_id))",
    "INSERT INTO roles (codigo) VALUES ('ADMIN'), ('GERENTE'), ('PRICING'), ('VENTAS')",
    "INSERT INTO usuarios (username) VALUES ('dmendoza')",
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.categoria, p.es_critico FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id ORDER BY p.codigo, r.codigo"
)
_DIA = "INSERT INTO crm_actividad_diaria (usuario_id, fecha, segmento{extra}) VALUES (1, '2026-12-09', 'CORPO'{valor})"
_TABLE = (
    "SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() "
    "AND table_name = 'crm_actividad_diaria'"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_odoo_usuarios_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    # Assigned by the orchestrator: 0108 W1 -> 0109 legajo -> 0110 Odoo P1 -> 0111 this -> 0112 W4.
    assert script.get_revision(REVISION).down_revision == "20270110_odoo_usuarios"
    [head] = script.get_heads()  # a later migration may sit on top; a stale parent would leave two heads
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_one_row_per_seller_and_day_valid_values_only_the_permissions_and_all_removed_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "crm.cargar_actividad", "crm", False),
                ("VENTAS", "crm.cargar_actividad", "crm", False),
                ("ADMIN", "crm.ver_equipo", "crm", False),
            ]
            conn.execute(text(_DIA.format(extra="", valor="")))
            # Counters default to 0 and the timestamps are filled by the database.
            fila = conn.execute(
                text("SELECT cotizaciones, incidentes, creado_at IS NOT NULL FROM crm_actividad_diaria")
            ).one()
            assert tuple(fila) == (0, 0, True)
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT u.id, p.id, true FROM usuarios u, permisos p"
                )
            )
        for invalido in (
            _DIA.format(extra="", valor=""),  # the same seller and day twice
            _DIA.format(extra=", cotizaciones", valor=", -1").replace("2026-12-09", "2026-12-10"),
            _DIA.replace("'CORPO'", "'MAYORISTA'").format(extra="", valor="").replace("2026-12-09", "2026-12-11"),
        ):
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    conn.execute(text(invalido))
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
            assert conn.execute(text(_TABLE)).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM usuarios")).scalar_one() == 1
