"""`20270130_crm_oportunidades` (CRM D4 PR 4): the stages (seeded with a suggestion), the opportunities and their
history, the database rules on them, plus `crm.oportunidades` (VENTAS, ADMIN) and `crm.configurar_etapas` (ADMIN). The
downgrade removes all of it, grants added later included. Runs in a throwaway Postgres schema next to bare stand-ins
of the tables it touches."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270130_crm_oportunidades"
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
    "INSERT INTO usuarios (username) VALUES ('vendedor')",
    "CREATE TABLE whatsapp_chats (id BIGSERIAL PRIMARY KEY)",  # BigInteger, like the real table
    "INSERT INTO whatsapp_chats (id) VALUES (3000000000)",  # past INTEGER
]
_GRANTED = (
    "SELECT r.codigo, p.codigo, p.categoria FROM roles_permisos_base rp "
    "JOIN roles r ON r.id = rp.rol_id JOIN permisos p ON p.id = rp.permiso_id ORDER BY p.codigo, r.codigo"
)
_OPORTUNIDAD = (
    "INSERT INTO crm_oportunidades (usuario_id, cust_id, empresa, segmento, monto_estimado, probabilidad, etapa_id) "
    "VALUES (1, {cust}, {empresa}, '{segmento}', {monto}, {prob}, (SELECT id FROM crm_etapas WHERE nombre = 'Cotizado'))"
)
_TABLES = (
    "SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name LIKE 'crm_%'"
)


def _oportunidad(**cambios) -> str:
    valores = {"cust": "NULL", "empresa": "'Estudio'", "segmento": "CF", "monto": 100, "prob": 25, **cambios}
    return _OPORTUNIDAD.format(**valores)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_preparacion_tamanos_bulto_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    # Assigned by the orchestrator: ... 0128 Odoo calendario visto -> 0129 preparación tamaños bulto -> 0130 this.
    assert script.get_revision(REVISION).down_revision == "20270129_preparacion_tamanos_bulto"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_seeded_stages_valid_values_only_the_permissions_and_all_removed_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            etapas = conn.execute(text("SELECT nombre, probabilidad, resultado, activa FROM crm_etapas ORDER BY orden"))
            assert [tuple(r) for r in etapas] == [
                ("Cotizado", 25, "abierta", True),
                ("Negociación", 50, "abierta", True),
                ("Ganado", 100, "ganada", True),
                ("Perdido", 0, "perdida", True),
            ]
            assert [tuple(r) for r in conn.execute(text(_GRANTED))] == [
                ("ADMIN", "crm.configurar_etapas", "crm"),
                ("ADMIN", "crm.oportunidades", "crm"),
                ("VENTAS", "crm.oportunidades", "crm"),
            ]
            conn.execute(text(_oportunidad()))
            conn.execute(
                text(
                    "INSERT INTO crm_oportunidad_historial (oportunidad_id, etapa_id, probabilidad, monto_estimado) "
                    "SELECT id, etapa_id, probabilidad, monto_estimado FROM crm_oportunidades"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido) "
                    "SELECT u.id, p.id, true FROM usuarios u, permisos p"
                )
            )
        for invalido in (
            "INSERT INTO crm_etapas (nombre, probabilidad, resultado) VALUES ('COTIZADO', 10, 'abierta')",
            "INSERT INTO crm_etapas (nombre, probabilidad, resultado) VALUES ('Demo', 101, 'abierta')",
            "INSERT INTO crm_etapas (nombre, probabilidad, resultado) VALUES ('Demo', 10, 'pausada')",
            _oportunidad(empresa="NULL"),  # neither customer nor company
            _oportunidad(segmento="PYME"),
            _oportunidad(monto=-1),
            _oportunidad(prob=101),
            "DELETE FROM crm_etapas WHERE nombre = 'Cotizado'",  # in use: stages are deactivated, never deleted
        ):
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    conn.execute(text(invalido))
        with eng.begin() as conn:  # a removed origin chat leaves the opportunity, without its link
            conn.execute(text("UPDATE crm_oportunidades SET whatsapp_chat_id = 3000000000"))
            conn.execute(text("DELETE FROM whatsapp_chats"))
            assert conn.execute(text("SELECT whatsapp_chat_id FROM crm_oportunidades")).scalar_one() is None
        with eng.begin() as conn:  # the history goes with its opportunity
            conn.execute(text("DELETE FROM crm_oportunidades"))
            assert conn.execute(text("SELECT count(*) FROM crm_oportunidad_historial")).scalar_one() == 0
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
            assert conn.execute(text(_TABLES)).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM usuarios")).scalar_one() == 1
