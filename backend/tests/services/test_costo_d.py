"""Costo D as a dated admin constant (owner 11/12): the % valid at the document's date, one helper for Python and SQL
(`app.services.costo_d`). Before the first version, or with none, the old hardcoded 6.5%."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import literal, select, text

from app.models.pricing_constants import PricingConstants
from app.services import costo_d


def _version(db, desde: date, porcentaje: str, hasta: date | None = None) -> None:
    db.add(PricingConstants(fecha_desde=desde, fecha_hasta=hasta, costo_d_porcentaje=Decimal(porcentaje)))
    db.flush()


@pytest.fixture()
def dos_periodos(db) -> None:
    # As the admin panel leaves them: a new version closes the open one on its own fecha_desde.
    _version(db, date(2026, 1, 1), "6.5", hasta=date(2026, 11, 1))
    _version(db, date(2026, 11, 1), "8")


CASOS = [
    (date(2025, 12, 31), Decimal("1.065")),  # before the first version: the old 6.5%
    (date(2026, 1, 1), Decimal("1.065")),
    (date(2026, 10, 31), Decimal("1.065")),  # the last day of the first period
    (date(2026, 11, 1), Decimal("1.08")),  # the new version wins on its own fecha_desde
    (date(2027, 3, 1), Decimal("1.08")),  # the open version
]


def test_without_versions_it_is_the_old_6_5_percent(db) -> None:
    assert costo_d.factor(db, date(2026, 10, 5)) == Decimal("1.065")
    # NUMERIC all the way (no float): the default comes back as a Decimal.
    assert db.scalar(select(costo_d.factor_sql(literal(date(2026, 10, 5))))) == Decimal("1.065")


@pytest.mark.parametrize(("fecha", "esperado"), CASOS)
def test_the_value_valid_at_the_date_in_python(db, dos_periodos, fecha: date, esperado: Decimal) -> None:
    assert costo_d.Factores(db).factor(fecha) == esperado
    assert costo_d.factor(db, datetime.combine(fecha, datetime.min.time())) == esperado


@pytest.mark.parametrize(("fecha", "esperado"), CASOS)
def test_the_same_value_in_sql_and_raw_sql(db, dos_periodos, fecha: date, esperado: Decimal) -> None:
    assert Decimal(str(db.scalar(select(costo_d.factor_sql(literal(fecha)))))) == esperado
    raw = db.scalar(text(f"SELECT {costo_d.factor_sql_texto(':f')}"), {"f": fecha.isoformat()})
    assert Decimal(str(raw)) == esperado
