"""The sales period a screen asks of the Board (`date_from` / `date_to`), validated once for every endpoint that takes
it: the Métricas board (`/ml-metricas/board`) and the Auditoría de stock and Publicaciones ML reads that show the same
sales. Same parsing, defaults, limits and 422 messages everywhere."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException

from app.services.ml_daily_metrics import board
from app.services.ml_daily_metrics.kpi_strip import MAX_BOARD_DATE, MAX_PERIOD_DAYS, MIN_BOARD_DATE

DEFAULT_PERIOD_DAYS = 30


def parse_day(value: Optional[str], field: str) -> Optional[date]:
    """An ISO day (YYYY-MM-DD); None for an absent or empty value, a 422 for anything else."""
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"{field} inválida (YYYY-MM-DD): {value!r}") from e


def _out_of_range() -> HTTPException:
    return HTTPException(
        status_code=422,
        detail=f"Fechas fuera de rango: entre {MIN_BOARD_DATE.isoformat()} y {MAX_BOARD_DATE.isoformat()}",
    )


def resolve_period(date_from: Optional[str], date_to: Optional[str]) -> tuple[date, date]:
    """The (date_from, date_to) the Board reads: `date_to` defaults to today (the Board's business day) and `date_from`
    to `DEFAULT_PERIOD_DAYS` - 1 days before it. 422 on a malformed day, an inverted or out-of-range period or one
    longer than `MAX_PERIOD_DAYS`."""
    hasta = parse_day(date_to, "date_to") or board.today_business()
    if not MIN_BOARD_DATE <= hasta <= MAX_BOARD_DATE:
        raise _out_of_range()
    desde = parse_day(date_from, "date_from") or hasta - timedelta(days=DEFAULT_PERIOD_DAYS - 1)
    if desde > hasta:
        raise HTTPException(status_code=422, detail="date_from es posterior a date_to")
    if desde < MIN_BOARD_DATE or hasta > MAX_BOARD_DATE:
        raise _out_of_range()
    if (hasta - desde).days + 1 > MAX_PERIOD_DAYS:
        raise HTTPException(status_code=422, detail=f"El período no puede superar {MAX_PERIOD_DAYS} días")
    return desde, hasta
