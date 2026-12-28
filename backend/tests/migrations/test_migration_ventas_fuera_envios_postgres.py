"""Migration `20270198_ventas_fuera_envios` on a real Postgres: the table is the model's, a deleted label takes its tie,
and a clean downgrade."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, Engine, Integer, MetaData, Table, text
from sqlalchemy.exc import IntegrityError

from app.models.venta_fuera_envio import VentaFueraEnvio
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_FILE = Path(__file__).parents[2] / "alembic" / "versions" / "20270198_ventas_fuera_envios.py"
_TABLE = "ventas_fuera_envios"
_PADRES = ("etiquetas_envio", "usuarios")


def _step(engine: Engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(module, step)()


def test_upgrade_and_downgrade() -> None:
    padres = [f"CREATE TABLE {p} (id int PRIMARY KEY)" for p in _PADRES]
    with throwaway_schema("mig_vf_envios", [], padres) as engine:
        with engine.begin() as conn:
            conn.execute(text(f"DROP TABLE {_TABLE}"))  # the empty stand-in every world gets
        _step(engine, "upgrade")
        metadata = MetaData()
        for padre in _PADRES:
            Table(padre, metadata, Column("id", Integer, primary_key=True))
        VentaFueraEnvio.__table__.to_metadata(metadata)
        with engine.connect() as conn:
            opts = {
                "compare_type": True,
                "include_object": lambda _, name, kind, *__: kind != "table" or name == _TABLE,
            }
            assert compare_metadata(MigrationContext.configure(conn, opts=opts), metadata) == []
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO etiquetas_envio VALUES (1)"))
            conn.execute(text(f"INSERT INTO {_TABLE} (ct_transaction, etiqueta_id, estado) VALUES (5, 1, 'seguro')"))
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(f"UPDATE {_TABLE} SET estado = 'otro'"))
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM etiquetas_envio"))
            assert conn.execute(text(f"SELECT count(*) FROM {_TABLE}")).scalar() == 0
        _step(engine, "downgrade")
        with engine.connect() as conn:
            assert conn.execute(text(f"SELECT to_regclass('{_TABLE}')")).scalar() is None
