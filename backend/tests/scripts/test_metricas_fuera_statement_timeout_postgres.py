"""The 30-day metrics of ventas por fuera read a month at once: the 60 s limit of a page cancelled 2 of its runs
(22/11 and 29/11), so the script has its own limit, only inside its transactions.
"""

from __future__ import annotations

from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.scripts import agregar_metricas_fuera_ml as cron
from tests.scripts import test_metricas_fuera_tn_costo_si_postgres as base
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_statement_timeout", base.TABLAS, base.STUBS) as engine:
        yield engine


def test_a_read_over_the_limit_of_a_page_ends_and_the_connection_keeps_its_limit(engine: Engine, monkeypatch) -> None:
    def slow(value):
        def read(db: Session, *_args):
            db.execute(text("SELECT pg_sleep(0.5)"))
            return value

        return read

    monkeypatch.setattr(cron, "obtener_lineas_fuera_ml", slow([]))  # the read
    monkeypatch.setattr(cron, "verificar_documentos", slow([]))  # the guard, after the rows are committed
    monkeypatch.setattr(cron, "process_and_insert", lambda db, _rows: db.commit() or (0, 0, 0))
    with sessionmaker(bind=engine, autoflush=False)() as db:
        db.execute(text("SET statement_timeout = '200ms'"))
        db.commit()

        cron.agregar(db, "2026-10-01", "2026-10-31")

        assert db.execute(text("SHOW statement_timeout")).scalar() == "200ms"
