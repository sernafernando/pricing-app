"""Migration `20270194_ventas_fuera_invoices` on a real Postgres: the permission only for ADMIN, the sales that were
there have no key, and out again."""

from __future__ import annotations

import pytest
from sqlalchemy import exc, text

from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture

TABLAS = ("ventas_pedidos", "ventas_documentos")


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(base, "_REVISION", "20270194_ventas_fuera_invoices")
    with engine.begin() as conn:
        for tabla in TABLAS:
            conn.execute(text(f"CREATE TABLE {tabla} (id serial PRIMARY KEY)"))
            conn.execute(text(f"INSERT INTO {tabla} VALUES (1), (2)"))
    for _ in range(2):  # it can be run again
        base._step(engine, "upgrade")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT codigo, categoria FROM permisos")).all() == [
            ("ventas_fuera.issue_invoices", "ventas_fuera")
        ]
        granted = "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id"
        assert conn.execute(text(granted)).scalars().all() == ["ADMIN"]
        for tabla in TABLAS:
            assert conn.execute(text(f"SELECT * FROM {tabla} ORDER BY id")).all() == [(1, None), (2, None)]
    repeated = text("UPDATE ventas_pedidos SET request_key = '00000000-0000-4000-8000-000000000001'")
    with pytest.raises(exc.IntegrityError), engine.begin() as conn:
        conn.execute(repeated)
    base._step(engine, "downgrade")
    with engine.connect() as conn:
        for tabla in TABLAS:
            assert conn.execute(text(f"SELECT * FROM {tabla} ORDER BY id")).all() == [(1,), (2,)]
        for tabla in ("permisos", "roles_permisos_base"):
            assert conn.execute(text(f"SELECT count(*) FROM {tabla}")).scalar() == 0
