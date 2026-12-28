"""Asking for reports on a real Postgres: users asking the same dates at the same moment share one report, and
together they cannot pass the day's limit."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.mercadopago import MpInforme, MpTransferencia
from app.services.mercadopago import informes
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

_USUARIOS = ["CREATE TABLE usuarios (id int PRIMARY KEY)", "INSERT INTO usuarios SELECT generate_series(1, 6)"]


def _a_la_vez(engine, fechas: list[tuple[date, date]]) -> list[bool]:
    def pedir(n: int) -> bool:
        with Session(engine) as db:
            try:
                informes.pedir(db, *fechas[n], usuario_id=n + 1)
            except informes.SinCupo:
                return False
            return True

    with ThreadPoolExecutor(len(fechas)) as hilos:
        return list(hilos.map(pedir, range(len(fechas))))


def test_requests_at_the_same_moment(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MP_REPORTS_PER_DAY", 3)
    with throwaway_schema("mp_pedir", [MpInforme.__table__, MpTransferencia.__table__], _USUARIOS) as engine:
        assert _a_la_vez(engine, [(date(2026, 1, 1), date(2026, 1, 5))] * 6) == [True] * 6
        with Session(engine) as db:
            assert db.query(MpInforme).count() == 1
        distintas = [(date(2026, 2, d), date(2026, 2, d)) for d in (1, 5, 10, 15, 20, 25)]
        assert sum(_a_la_vez(engine, distintas)) == 2
        with Session(engine) as db:
            assert db.query(MpInforme).count() == 3
