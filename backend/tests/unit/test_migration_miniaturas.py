"""abm-variantes-e-imagenes: the tables of the notebook images match their models, on the single alembic line."""

# ruff: noqa: F811 -- the fixture is imported and used by name

from __future__ import annotations

from sqlalchemy import inspect

from app.models.miniatura import MiniaturaFoto, MiniaturaLogo
from tests.unit.test_migration_ml_publicaciones_pausar_perm import _run, _script, pg_schema  # noqa: F401

_REVISION = "20270203_miniaturas"


def test_the_revision_is_on_the_single_line() -> None:
    heads = _script().get_heads()
    assert len(heads) == 1, f"alembic forked: {heads}"
    assert any(rev.revision == _REVISION for rev in _script().walk_revisions("base", heads[0]))


def test_the_tables_are_the_models(pg_schema) -> None:
    module = _script().get_revision(_REVISION).module
    _run(pg_schema, module, "upgrade")
    for model in (MiniaturaFoto, MiniaturaLogo):
        columnas = {c["name"]: c["nullable"] for c in inspect(pg_schema).get_columns(model.__tablename__)}
        assert columnas == {c.name: c.nullable for c in model.__table__.columns}
    _run(pg_schema, module, "downgrade")
    assert not {"miniaturas_fotos", "miniaturas_logos"} & set(inspect(pg_schema).get_table_names())
