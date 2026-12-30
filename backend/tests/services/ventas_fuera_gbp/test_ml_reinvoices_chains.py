"""Which invoices end credited with nothing that replaces them (`ml_reinvoices.credited_for_good`)."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services.ventas_fuera_gbp.ml_reinvoices import MAX_DAYS, credited_for_good


def _documents(kinds: str, days: dict[int, int]) -> list[SimpleNamespace]:
    """One per letter, numbered from 1: I an invoice, M one that repeats a Mercado Libre sale, N a note. `days` moves
    some of them from the first day."""
    return [
        SimpleNamespace(
            ct_transaction=n,
            tipo="Nc" if kind == "N" else "Fc",
            fecha=date(2026, 10, 1) + timedelta(days=days.get(n, 0)),
            ml_reinvoice={"orders": ["1"]} if kind == "M" else None,
        )
        for n, kind in enumerate(kinds, start=1)
    ]


@pytest.mark.parametrize(
    "kinds,days,credited",
    [
        ("M", {}, set()),
        ("MN", {}, {1}),
        ("MNI", {}, set()),
        ("MNIN", {}, {1}),
        ("MNINI", {}, set()),
        ("MIN", {}, set()),  # the note is of the last one
        ("MMN", {}, {2}),
        ("MMNN", {}, {1, 2}),
        ("MMNNI", {}, {2}),  # one invoice replaces only one of them
        ("MMNNII", {}, set()),
        ("MNM", {}, {1}),  # the repetition of another sale replaces nothing
        ("MNI", {3: MAX_DAYS.days}, set()),
        ("MNI", {3: MAX_DAYS.days + 1}, {1}),  # another purchase
        ("NM", {}, set()),  # a note of something else, before
        ("MNN", {}, {1}),
    ],
)
def test_each_document_is_used_once(kinds: str, days: dict[int, int], credited: set[int]) -> None:
    documents = _documents(kinds, days)
    # An ordinary invoice may also end credited; only the repetitions matter here.
    repetitions = {d.ct_transaction for d in documents if d.ml_reinvoice}
    assert credited_for_good(reversed(documents)) & repetitions == credited
