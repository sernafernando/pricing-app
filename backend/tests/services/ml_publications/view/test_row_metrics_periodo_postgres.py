"""The audit's sales over a period are the Métricas board's (auditoria-stock-kpis S6, S8), on the real Board.

`row_metrics.metrics_by_mla(..., periodo=(desde, hasta))` must equal the board's publication rows for the same period
(every figure, the 7D / 30D windows ending on `hasta`, the series anchored at it); without a period it equals the
board's last 30 days. Invented data (the `sold` world of test_row_metrics_postgres.py).
"""

# ruff: noqa: F811 -- `sold` and `board_pg` are fixtures, imported and used by name

from datetime import date, timedelta

import pytest

from app.services.ml_daily_metrics import board
from app.services.ml_publications.view import row_metrics
from tests.services.ml_daily_metrics.conftest import board_pg, board_pg_engine  # noqa: F401
from tests.services.ml_publications.view.test_row_metrics_postgres import (  # noqa: F401
    FIGURES,
    TODAY,
    _clock,
    sold,
)

pytestmark = pytest.mark.postgres

MLAS = ["MLA1", "MLA2", "MLA3", "MLA4"]
PERIODS = [
    (date(2026, 9, 20), date(2026, 9, 30)),
    (date(2026, 9, 1), date(2026, 9, 28)),
    (date(2026, 9, 27), date(2026, 9, 27)),
    (date(2026, 8, 1), date(2026, 9, 15)),
    (date(2026, 9, 28), date(2026, 9, 30)),
    (date(2026, 9, 11), date(2026, 9, 11)),
]
# Read "as of today" apart by the audit, whatever the period.
NOW_FIGURES = {"last_sale_at", "ageing_days"}


def board_rows(db, period):
    f = board.BoardFilter(date_from=period[0], date_to=period[1], group_by="publication")
    with board.Board(db, f, scope_pairs=None) as b:
        return {row.mla: row for row in b.page(None) if row.mla in MLAS}


@pytest.mark.parametrize("period", PERIODS)
def test_metrics_over_a_period_are_the_board_rows(sold, period):
    got = row_metrics.metrics_by_mla(sold, MLAS, periodo=period)
    expected = board_rows(sold, period)
    assert expected
    for mla, row in expected.items():
        for name in FIGURES:
            if name in NOW_FIGURES:
                continue
            assert getattr(got[mla], name) == getattr(row, name), (period, mla, name)


def test_without_a_period_the_metrics_are_the_last_30_days(sold):
    got = row_metrics.metrics_by_mla(sold, MLAS)
    expected = board_rows(sold, (TODAY - timedelta(days=29), TODAY))
    assert expected
    for mla, row in expected.items():
        for name in FIGURES:
            assert getattr(got[mla], name) == getattr(row, name), (mla, name)
