"""abm-variantes: `producto_specs.hereda` is false in the rows that existed and true in the new ones, on the single
alembic line. Run for real on a throwaway Postgres schema."""

# ruff: noqa: F811 -- the fixture is imported and used by name

from __future__ import annotations

from sqlalchemy import inspect, text

from tests.unit.test_migration_ml_publicaciones_pausar_perm import _run, _script, pg_schema  # noqa: F401

_REVISION = "20270202_specs_hereda"


def test_the_revision_is_on_the_single_line() -> None:
    heads = _script().get_heads()
    assert len(heads) == 1, f"alembic forked: {heads}"
    assert any(rev.revision == _REVISION for rev in _script().walk_revisions("base", heads[0]))


def test_existing_rows_wait_for_approval_and_new_ones_follow_their_base(pg_schema) -> None:
    module = _script().get_revision(_REVISION).module
    with pg_schema.begin() as conn:
        conn.execute(text("CREATE TABLE producto_specs (item_id integer PRIMARY KEY)"))
        conn.execute(text("INSERT INTO producto_specs (item_id) VALUES (1)"))

    _run(pg_schema, module, "upgrade")

    with pg_schema.begin() as conn:
        conn.execute(text("INSERT INTO producto_specs (item_id) VALUES (2)"))
        rows = conn.execute(text("SELECT item_id, hereda FROM producto_specs ORDER BY item_id")).all()
    assert [tuple(r) for r in rows] == [(1, False), (2, True)]

    _run(pg_schema, module, "downgrade")
    assert [c["name"] for c in inspect(pg_schema).get_columns("producto_specs")] == ["item_id"]
