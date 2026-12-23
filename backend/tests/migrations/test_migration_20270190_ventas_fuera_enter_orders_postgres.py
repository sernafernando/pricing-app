"""Migration `20270190_ventas_fuera_enter_orders` on a real Postgres: the permission only for ADMIN, the lines that were
there keep their price, and out again."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(base, "_REVISION", "20270190_ventas_fuera_enter_orders")
    with engine.begin() as conn:
        for tabla in ("ventas_pedido_lineas", "ventas_documento_lineas"):
            conn.execute(text(f"CREATE TABLE {tabla} (id serial PRIMARY KEY, precio_neto numeric(18, 6) NOT NULL)"))
            conn.execute(text(f"INSERT INTO {tabla} (precio_neto) VALUES (82.644628)"))
    for _ in range(2):  # it can be run again
        base._step(engine, "upgrade")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT codigo, categoria FROM permisos")).all() == [
            ("ventas_fuera.enter_orders", "ventas_fuera")
        ]
        granted = "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id"
        assert conn.execute(text(granted)).scalars().all() == ["ADMIN"]
        assert conn.execute(text("SELECT * FROM ventas_pedido_lineas")).all() == [
            (1, Decimal("82.644628"), None, None, False, None, None)
        ]
        for tabla in ("ventas_pedido_lineas", "ventas_documento_lineas"):
            conn.execute(text(f"UPDATE {tabla} SET precio_neto = 82.6446280992"))
    base._step(engine, "downgrade")
    with engine.connect() as conn:
        for tabla in ("ventas_pedido_lineas", "ventas_documento_lineas"):
            assert conn.execute(text(f"SELECT * FROM {tabla}")).all() == [(1, Decimal("82.644628"))]
        for tabla in ("permisos", "roles_permisos_base"):
            assert conn.execute(text(f"SELECT count(*) FROM {tabla}")).scalar() == 0
