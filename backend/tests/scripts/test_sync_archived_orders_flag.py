"""`sync_archived_orders.archive_missing_orders` flags the orders GBP no longer returns and never deletes them
(handoffs/pedidos-doblados-tarea.md L3, L5 b).

The daily job deleted the header and every line of a local order GBP's 180-day `scriptSaleOrderHeader` answer did not
hold. Now it sets `soh_borrado_en_gbp_at`, clears it when the order comes back (the job itself or the 5-minute header
sync), and does nothing at all when GBP's answer is empty. Every case goes through the public functions with a fake
GBP answer. Invented data.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.scripts import sync_archived_orders as archive
from app.scripts import sync_sale_orders_all as sync

COMP, BRA = 1, 7
KEPT, GONE, OLD = 880001, 880002, 880003
FLAG = datetime(2026, 11, 30, 6, 15)


class _Response:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self) -> None:
        pass

    def json(self):
        return self._data


def _sync_client(answer):
    """`httpx.Client` stand-in for the job's blocking read."""

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, params=None):
            return _Response(answer)

    return _Client


def header(soh_id: int) -> dict:
    """A GBP `scriptSaleOrderHeader` record (only the key the job reads)."""
    return {"comp_id": COMP, "bra_id": BRA, "soh_id": soh_id}


@pytest.fixture()
def orders(db):
    """Two recent orders (one GBP keeps, one it drops) and one older than the window, each with two lines."""
    now = datetime.now()
    for soh_id, created in (
        (KEPT, now - timedelta(days=2)),
        (GONE, now - timedelta(days=3)),
        (OLD, now - timedelta(days=400)),
    ):
        db.add(SaleOrderHeader(comp_id=COMP, bra_id=BRA, soh_id=soh_id, soh_cd=created, soh_total=100))
        for sod_id in (1, 2):
            db.add(SaleOrderDetail(comp_id=COMP, bra_id=BRA, soh_id=soh_id, sod_id=soh_id * 10 + sod_id, sod_qty=1))
    db.commit()
    return db


def run_job(db, monkeypatch, answer, dry_run=False):
    monkeypatch.setattr(archive.httpx, "Client", _sync_client(answer))
    return archive.archive_missing_orders(dry_run=dry_run, days=180, db=db)


def state(db) -> dict[int, tuple[bool, int]]:
    """Per order: (flagged, lines kept)."""
    db.expire_all()
    out = {}
    for h in db.query(SaleOrderHeader).filter(SaleOrderHeader.bra_id == BRA).all():
        n = db.query(SaleOrderDetail).filter(SaleOrderDetail.bra_id == BRA, SaleOrderDetail.soh_id == h.soh_id).count()
        out[h.soh_id] = (h.soh_borrado_en_gbp_at is not None, n)
    return out


def test_an_empty_gbp_answer_flags_nothing(orders, monkeypatch):
    result = run_job(orders, monkeypatch, [])

    assert result["archivados"] == 0 and result["error"] == "Sin datos del ERP"
    assert state(orders) == {KEPT: (False, 2), GONE: (False, 2), OLD: (False, 2)}


@pytest.mark.parametrize("answer", [{"error": "timeout"}, [{"error": "No se encontró el tag result"}]])
def test_a_gbp_error_stops_the_run_and_flags_nothing(orders, monkeypatch, answer):
    with pytest.raises(ValueError, match="ERP"):
        run_job(orders, monkeypatch, answer)

    assert state(orders) == {KEPT: (False, 2), GONE: (False, 2), OLD: (False, 2)}


def test_an_order_gbp_no_longer_returns_is_flagged_not_deleted(orders, monkeypatch):
    result = run_job(orders, monkeypatch, [header(KEPT)])

    assert result == {"archivados": 1, "desmarcados": 0}
    # The order and its two lines are still there, only flagged; the older order is outside the window.
    assert state(orders) == {KEPT: (False, 2), GONE: (True, 2), OLD: (False, 2)}


def test_a_second_run_keeps_the_first_flag_time(orders, monkeypatch):
    run_job(orders, monkeypatch, [header(KEPT)])
    first = orders.query(SaleOrderHeader).filter_by(bra_id=BRA, soh_id=GONE).one().soh_borrado_en_gbp_at

    assert run_job(orders, monkeypatch, [header(KEPT)]) == {"archivados": 0, "desmarcados": 0}
    orders.expire_all()
    assert orders.query(SaleOrderHeader).filter_by(bra_id=BRA, soh_id=GONE).one().soh_borrado_en_gbp_at == first


def test_a_flagged_order_gbp_returns_again_is_unflagged(orders, monkeypatch):
    orders.query(SaleOrderHeader).filter_by(bra_id=BRA, soh_id=GONE).update({"soh_borrado_en_gbp_at": FLAG})
    orders.commit()

    result = run_job(orders, monkeypatch, [header(KEPT), header(GONE)])

    assert result == {"archivados": 0, "desmarcados": 1}
    assert state(orders) == {KEPT: (False, 2), GONE: (False, 2), OLD: (False, 2)}


def test_dry_run_reports_and_writes_nothing(orders, monkeypatch):
    result = run_job(orders, monkeypatch, [header(KEPT)], dry_run=True)

    assert result == {"archivados": 1, "desmarcados": 0, "dry_run": True}
    assert state(orders) == {KEPT: (False, 2), GONE: (False, 2), OLD: (False, 2)}


def test_the_header_sync_unflags_an_order_gbp_returns(orders, monkeypatch):
    orders.query(SaleOrderHeader).filter_by(bra_id=BRA, soh_id=GONE).update({"soh_borrado_en_gbp_at": FLAG})
    orders.commit()

    class _AsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None):
            return _Response([{**header(GONE), "soh_cd": "2026-11-29T10:00:00", "soh_total": 100}])

    monkeypatch.setattr(sync.httpx, "AsyncClient", _AsyncClient)
    asyncio.run(sync.sync_sale_order_header(orders, days=7))

    assert state(orders)[GONE] == (False, 2)
