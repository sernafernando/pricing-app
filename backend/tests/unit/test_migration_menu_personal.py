"""Personal sidebar menu (ODD menu-personal S4): one migration on the single alembic line creates
`usuario_menu_preferencias` (one row per user, removed with the user) and the downgrade drops it. The upgrade and
downgrade run for real on a throwaway Postgres schema."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.unit.test_migration_ml_publicaciones_pausar_perm import _run, _script, pg_schema  # noqa: F401

_REVISION = "20270105_menu_personal"
TABLE = "usuario_menu_preferencias"


def test_the_revision_is_on_the_single_line() -> None:
    script = _script()
    assert script.get_revision(_REVISION).down_revision == "20270104_ventas_fuera_todos_vendedores"
    heads = script.get_heads()
    assert len(heads) == 1, f"alembic forked: {heads}"
    assert any(rev.revision == _REVISION for rev in script.walk_revisions("base", heads[0]))


def test_upgrade_creates_one_row_per_user_and_downgrade_drops_it(pg_schema) -> None:  # noqa: F811
    eng = pg_schema
    module = _script().get_revision(_REVISION).module
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE usuarios (id serial PRIMARY KEY)"))
        conn.execute(text("INSERT INTO usuarios DEFAULT VALUES"))

    _run(eng, module, "upgrade")

    with eng.begin() as conn:
        conn.execute(text(f"INSERT INTO {TABLE} (usuario_id) VALUES (1)"))
        row = conn.execute(text(f"SELECT ocultos, inicio, updated_at IS NOT NULL FROM {TABLE}")).one()
        assert tuple(row) == ([], None, True)
    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(text(f"INSERT INTO {TABLE} (usuario_id) VALUES (1)"))
    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(text(f"INSERT INTO {TABLE} (usuario_id) VALUES (99)"))
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM usuarios WHERE id = 1"))
        assert conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one() == 0

    _run(eng, module, "downgrade")
    with eng.connect() as conn:
        assert conn.execute(text("SELECT to_regclass(:t)"), {"t": TABLE}).scalar_one() is None
