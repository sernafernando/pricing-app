"""Costo D (owner, L14: 'Precio Costo' x (1 + Costo D %)): a dated admin constant, `pricing_constants.costo_d_porcentaje`,
the version valid at the DOCUMENT's date (owner 11/12: "ponela en % como el resto y con fecha"). The ONE place that
turns a date into the factor, for Python (`Factores`) and for SQL (`factor_sql`, `factor_sql_texto`). A date before the
first version, or no version at all, takes `PORCENTAJE_DEFAULT` (the value it had when it was hardcoded)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional, Union

from sqlalchemy import Numeric, func, literal, or_, select
from sqlalchemy.orm import Session

from app.models.pricing_constants import PricingConstants

PORCENTAJE_DEFAULT = Decimal("6.5")
FACTOR_DEFAULT = 1 + PORCENTAJE_DEFAULT / 100


def porcentaje_a_factor(porcentaje: Union[Decimal, float, None]) -> Decimal:
    """1 + `porcentaje` / 100; no % (no version) is the default. A float goes through its text (6.1, not
    6.0999...), so the % an admin form sends compares equal to the NUMERIC(5, 2) stored."""
    return FACTOR_DEFAULT if porcentaje is None else 1 + Decimal(str(porcentaje)) / 100


class Factores:
    """The versions read once; `factor(fecha)` picks the one valid that day as the pricing constants do (the latest
    `fecha_desde` on or before it, `fecha_hasta` open or on or after it)."""

    def __init__(self, db: Session) -> None:
        self._versiones = db.execute(
            select(
                PricingConstants.fecha_desde, PricingConstants.fecha_hasta, PricingConstants.costo_d_porcentaje
            ).order_by(PricingConstants.fecha_desde.desc())
        ).all()

    def factor(self, fecha: Optional[Union[date, datetime]]) -> Decimal:
        if fecha is None:
            return self.factor(date.today())
        dia = fecha.date() if isinstance(fecha, datetime) else fecha
        for desde, hasta, porcentaje in self._versiones:
            if desde <= dia and (hasta is None or hasta >= dia):
                return porcentaje_a_factor(porcentaje)
        return FACTOR_DEFAULT


def factor(db: Session, fecha: Optional[Union[date, datetime]]) -> Decimal:
    """The factor of one date (one query); many dates: `Factores`."""
    return Factores(db).factor(fecha)


def factor_sql(fecha: Any) -> Any:
    """SQL: the factor valid at `fecha` (a column or expression), a correlated subquery on the small constants table."""
    dia = func.date(fecha)  # Postgres and SQLite alike (SQLite's CAST AS DATE is a number)
    version = (
        select(1 + PricingConstants.costo_d_porcentaje / literal(Decimal("100"), Numeric))
        .where(
            PricingConstants.fecha_desde <= dia,
            or_(PricingConstants.fecha_hasta.is_(None), PricingConstants.fecha_hasta >= dia),
        )
        .order_by(PricingConstants.fecha_desde.desc())
        .limit(1)
        .correlate_except(PricingConstants)
        .scalar_subquery()
    )
    return func.coalesce(version, literal(FACTOR_DEFAULT))


def factor_sql_texto(fecha_sql: str) -> str:
    """The same in raw SQL, for the queries written as text; `fecha_sql`: a date or timestamp expression."""
    dia = f"DATE({fecha_sql})"
    return (
        "COALESCE((SELECT 1 + pc_cd.costo_d_porcentaje / 100.0 FROM pricing_constants pc_cd"
        f" WHERE pc_cd.fecha_desde <= {dia} AND (pc_cd.fecha_hasta IS NULL OR pc_cd.fecha_hasta >= {dia})"
        f" ORDER BY pc_cd.fecha_desde DESC LIMIT 1), {FACTOR_DEFAULT})"
    )
