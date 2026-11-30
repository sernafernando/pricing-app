"""Migration `20261126_tactical_cobranza_adjuntos` on a real Postgres: the documents of a tactical's collection.

Owner, 2026-11-25 (L46): "Directamente en todos los modos un campo para subir documentos y listo."
"""

from __future__ import annotations

import importlib.util
import os
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from app.models.tactical import TacticalCobranzaAdjunto
from tests.services.sell._schema import throwaway_schema

_VERSIONS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "alembic", "versions"
)
_REVISION = "20261126_tactical_cobranza_adjuntos"
_STUBS = [
    "CREATE TABLE usuarios (id INTEGER PRIMARY KEY)",
    "CREATE TABLE tacticals (id BIGSERIAL PRIMARY KEY, usuario_id INTEGER NOT NULL REFERENCES usuarios (id))",
    "INSERT INTO usuarios VALUES (7), (8)",
    "INSERT INTO tacticals (usuario_id) VALUES (7), (7)",
]


def _module():
    spec = importlib.util.spec_from_file_location(f"{_REVISION}_migration", os.path.join(_VERSIONS, f"{_REVISION}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine: Engine, step: str) -> None:
    module = _module()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture
def engine() -> Iterator[Engine]:
    with throwaway_schema("tactical_cobranza_adjuntos_mig", (), _STUBS) as engine:
        yield engine


def _ids(engine: Engine) -> list[int]:
    with engine.connect() as conn:
        return list(conn.execute(text("SELECT id FROM tacticals ORDER BY id")).scalars())


def _subir(engine: Engine, tactical_id: int, mime: str = "application/pdf", usuario: int = 7) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tactical_cobranza_adjuntos "
                "(tactical_id, nombre_archivo, path_archivo, mime_type, tamano_bytes, subido_por_id) "
                "VALUES (:t, 'nc.pdf', :t || '/abc.pdf', :m, 10, :u)"
            ),
            {"t": tactical_id, "m": mime, "u": usuario},
        )


def _cuantos(engine: Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM tactical_cobranza_adjuntos")).scalar()


def test_revises_the_orchestrator_assigned_head() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (_REVISION, "20261126_combo_componentes_cantidad_negativa")


@pytest.mark.postgres
class TestUpgrade:
    def test_columns_and_indexes_match_the_model(self, engine: Engine) -> None:
        _step(engine, "upgrade")
        with engine.connect() as conn:
            columnas = {
                r[0]: (r[1], r[2])
                for r in conn.execute(
                    text(
                        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = 'tactical_cobranza_adjuntos'"
                    )
                )
            }
            indices = set(
                conn.execute(
                    text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
                         "AND tablename = 'tactical_cobranza_adjuntos'")
                ).scalars()
            )  # fmt: skip
        assert columnas == {
            "id": ("bigint", "NO"),
            "tactical_id": ("bigint", "NO"),
            "nombre_archivo": ("character varying", "NO"),
            "path_archivo": ("character varying", "NO"),
            "mime_type": ("character varying", "NO"),
            "tamano_bytes": ("integer", "NO"),
            "subido_por_id": ("integer", "YES"),
            "created_at": ("timestamp with time zone", "NO"),
        }
        assert set(columnas) == {c.name for c in TacticalCobranzaAdjunto.__table__.columns}
        assert {i.name for i in TacticalCobranzaAdjunto.__table__.indexes} <= indices

    def test_several_per_tactical_and_they_go_with_it(self, engine: Engine) -> None:
        _step(engine, "upgrade")
        a, b = _ids(engine)
        _subir(engine, a)
        _subir(engine, a, mime="image/png")
        _subir(engine, b, mime="image/webp")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM tacticals WHERE id = :t"), {"t": a})
        assert _cuantos(engine) == 1

    def test_only_pdf_and_images(self, engine: Engine) -> None:
        _step(engine, "upgrade")
        a, _ = _ids(engine)
        with pytest.raises(IntegrityError):
            _subir(engine, a, mime="text/html")
        _subir(engine, a, mime="image/jpeg")
        assert _cuantos(engine) == 1

    def test_the_uploader_going_keeps_the_document(self, engine: Engine) -> None:
        _step(engine, "upgrade")
        a, _ = _ids(engine)
        _subir(engine, a, usuario=8)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM usuarios WHERE id = 8"))
            assert conn.execute(text("SELECT subido_por_id FROM tactical_cobranza_adjuntos")).scalar() is None

    def test_a_second_run_changes_nothing(self, engine: Engine) -> None:
        _step(engine, "upgrade")
        a, _ = _ids(engine)
        _subir(engine, a)

        _step(engine, "upgrade")

        assert _cuantos(engine) == 1


@pytest.mark.postgres
class TestDowngrade:
    def test_drops_the_table_while_there_are_no_documents(self, engine: Engine) -> None:
        _step(engine, "upgrade")
        _step(engine, "downgrade")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('tactical_cobranza_adjuntos')")).scalar() is None

    def test_is_refused_while_a_document_exists(self, engine: Engine) -> None:
        _step(engine, "upgrade")
        a, _ = _ids(engine)
        _subir(engine, a)

        with pytest.raises(Exception, match="collection documents exist"):
            _step(engine, "downgrade")
        assert _cuantos(engine) == 1
