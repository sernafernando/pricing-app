"""`20270112_whatsapp_derivaciones` (W4, plan §3): the seller's personal WhatsApp on his legajo is unique among the
active legajos (`activo` and not `baja`), so a hand-off never lands on someone else's phone. A legajo on leave keeps
its number; one given `baja` or deactivated frees it. The downgrade drops the index with the column. Runs in a
throwaway Postgres schema next to bare stand-ins of the tables it references."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270112_whatsapp_derivaciones"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY)",
    "CREATE TABLE rrhh_empleados (id SERIAL PRIMARY KEY, estado VARCHAR(20) NOT NULL DEFAULT 'activo', "
    "activo BOOLEAN NOT NULL DEFAULT true)",
    "CREATE TABLE whatsapp_chats (id BIGSERIAL PRIMARY KEY)",
    "CREATE TABLE whatsapp_phones (id SERIAL PRIMARY KEY)",
    "CREATE TABLE whatsapp_envios (id BIGSERIAL PRIMARY KEY)",
]
NUMERO = "5491100000031"  # invented
_INDEX = "SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema() AND tablename = 'rrhh_empleados'"


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def _legajo(conn, numero, estado="activo", activo=True) -> None:
    conn.execute(
        text("INSERT INTO rrhh_empleados (estado, activo, whatsapp) VALUES (:e, :a, :n)"),
        {"e": estado, "a": activo, "n": numero},
    )


@pytest.mark.postgres
def test_a_whatsapp_number_is_unique_among_active_legajos_only_and_dropped_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            _legajo(conn, NUMERO)
            _legajo(conn, NUMERO, estado="baja")  # a former employee's number does not block it
            _legajo(conn, NUMERO, activo=False)  # nor a deactivated legajo's
            _legajo(conn, None)
            _legajo(conn, None)  # any number of legajos without one
        for estado in ("activo", "licencia"):  # a legajo on leave keeps its number
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    _legajo(conn, NUMERO, estado=estado)
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text(_INDEX)).scalar_one() == 1  # only the primary key is left
