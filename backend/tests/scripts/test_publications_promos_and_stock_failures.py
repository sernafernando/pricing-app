"""The jobs of PR 3 end in error when something failed inside (they used to log it and end well)."""

from __future__ import annotations

import asyncio
import importlib.util
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.scripts import (
    drain_ml_activity,
    drain_promo_refresh,
    sync_ml_orders_ops,
    sync_ml_publications_full,
    sync_promo_prices,
    sync_publication_links,
    sync_stock_por_deposito,
)
from app.services.ml_orders_ingestion.activity_receiver_service import ActivityDrainResult
from app.services.ml_orders_ingestion.sweep_service import SweepResult
from tests.scripts.test_metrics_serials_and_rma_failures import exit_code


@pytest.fixture
def script(tmp_path):
    path = tmp_path / "job.py"
    path.write_text("")
    return str(path)


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (SweepResult(ran=True, orders_seen=5, orders_upserted=5), 0),
        (SweepResult(ran=False), 0),  # the flag is off
        (SweepResult(ran=False, error="already running"), 1),  # retried later: once a night is all it has
        (SweepResult(ran=True, error="ML did not answer"), 1),
        (SweepResult(ran=True, orders_seen=4, orders_mapping_error=2, orders_write_error=1), 1),
        (SweepResult(ran=True, orders_seen=100, orders_mapping_error=1), 0),
    ],
)
def test_the_orders_sweep(result, code, script, monkeypatch) -> None:
    monkeypatch.setattr(sync_ml_orders_ops, "run_sweep", lambda: result)
    assert exit_code(script, sync_ml_orders_ops.main) == code


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (ActivityDrainResult(ran=True, orders_resolved=3, orders_upserted=2, orders_skipped_stale=1), 0),
        (ActivityDrainResult(ran=True, orders_resolved=1, orders_write_error=1), 0),  # quarantined and retried alone
        (ActivityDrainResult(ran=False), 0),
        (ActivityDrainResult(ran=False, error="already running"), 1),
        (ActivityDrainResult(ran=True, error="the feed failed"), 1),
        (ActivityDrainResult(ran=True, orders_resolved=3, orders_mapping_error=3), 1),
    ],
)
def test_the_activity_drain(result, code, script, monkeypatch) -> None:
    monkeypatch.setattr(drain_ml_activity, "drain_activity", lambda: result)
    assert exit_code(script, drain_ml_activity.main) == code


@pytest.mark.parametrize(
    ("detail", "code"),
    [
        ({"skipped": "PROMOS_WRITE_ENABLED is off"}, 0),
        ({"refreshed": 1, "dropped": 0, "failed": 0, "errors": 0}, 0),
        ({"refreshed": 9, "dropped": 0, "failed": 1, "errors": 0}, 0),  # it stays queued
        ({"refreshed": 0, "dropped": 0, "failed": 2, "errors": 0}, 1),
        ({"refreshed": 3, "dropped": 0, "failed": 0, "errors": 1}, 1),
    ],
)
def test_the_promo_refresh(detail, code, script, monkeypatch) -> None:
    monkeypatch.setattr(drain_promo_refresh.promo_refresh_drain, "drain", lambda deadline: detail)
    assert exit_code(script, drain_promo_refresh.main) == code


@pytest.mark.parametrize(("bad_items", "code"), [([], 0), ([2], 1), ([1, 2], 1)])
def test_a_promo_price_that_does_not_reach_pricing(bad_items, code, script, monkeypatch) -> None:
    monkeypatch.setattr(sync_promo_prices.settings, "PROMOS_WRITE_ENABLED", True)
    monkeypatch.setattr(sync_promo_prices, "get_background_db", lambda: nullcontext(MagicMock()))
    monkeypatch.setattr(sync_promo_prices, "get_watermark", lambda _db: None)
    monkeypatch.setattr(sync_promo_prices, "set_watermark", MagicMock())
    monkeypatch.setattr(sync_promo_prices, "_fetch_newly_active_rows", lambda _mark: [("MLA1", 1), ("MLA2", 2)])
    monkeypatch.setattr(sync_promo_prices, "_map_activation_by_item", lambda _db, _rows: {1: 1, 2: 2})
    monkeypatch.setattr(sync_promo_prices, "_recompute_item_with_retries", lambda item, _time: item not in bad_items)
    assert exit_code(script, sync_promo_prices.main) == code


@pytest.mark.parametrize(
    ("blocked", "fetched", "poison", "code"),
    [
        (None, ["A", "B", "C"], [], 0),
        (None, ["A", "B"], [], 0),  # one left out by the proxy
        (None, [], [], 1),  # the proxy is down
        (None, ["A", "B", "C"], ["A", "B"], 1),
        ("locked", [], [], 1),
    ],
)
def test_the_links_sweep(blocked, fetched, poison, code, script, monkeypatch) -> None:
    def persist(mla, *_args):
        if mla in poison:
            raise RuntimeError(mla)

    links = sync_publication_links
    monkeypatch.setattr(links, "get_background_db", lambda: nullcontext(MagicMock()))
    monkeypatch.setattr(links.advisory_lock, "single_flight", lambda *_a, **_k: nullcontext(blocked))
    monkeypatch.setattr(links, "_due_rows", lambda _db: [SimpleNamespace(mla=m, item_id=1) for m in "ABC"])
    batch = AsyncMock(return_value={mla: {} for mla in fetched})
    monkeypatch.setattr(links.ml_webhook_client, "get_items_full_batch", batch)
    monkeypatch.setattr(links, "_persist_one", persist)
    assert exit_code(script, links.main) == code


def _publications(module, bad: int, monkeypatch) -> None:
    """Four publications, of which ML answers `bad` without a body."""
    monkeypatch.setattr(module._ml_client, "get_access_token", AsyncMock())
    monkeypatch.setattr(module, "call_meli", AsyncMock())
    monkeypatch.setattr(module, "extraer_datos_publicacion", lambda _item: (None, None, None))
    monkeypatch.setattr(module, "crear_snapshot", MagicMock())
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())
    answers = [SimpleNamespace(body=None if n < bad else {"id": f"MLA{n}"}, status_code=500) for n in range(4)]
    monkeypatch.setattr(module, "parse_multiget", lambda _batch: answers)


@pytest.mark.parametrize(("bad", "code"), [(0, 0), (1, 0), (2, 1), (4, 1)])
def test_publications_that_ml_does_not_answer(bad, code, script, monkeypatch) -> None:
    ids = AsyncMock(return_value=["MLA0", "MLA1", "MLA2", "MLA3"])
    full = sync_ml_publications_full
    _publications(full, bad, monkeypatch)
    monkeypatch.setattr(full, "obtener_todos_mla_ids", ids)
    monkeypatch.setattr(full, "precargar_snapshots_hoy", lambda *_a: {})
    assert exit_code(script, lambda: asyncio.run(full.sync_ml_publications_full(MagicMock()))) == code


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ([{"item_id": 1, "Stock": 3}], 0),
        ([{"Column1": "-9"}], 0),  # a depot with nothing
        ([{"error": "Token expirado"}], 1),
        ([{"Column1": "-3"}], 1),
        ({"detail": "x"}, 1),
        (httpx.ConnectError("no answer"), 1),
    ],
)
def test_a_depot_whose_stock_is_not_read(answer, code, script, monkeypatch) -> None:
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = [(1,), (2,)]
    monkeypatch.setattr(sync_stock_por_deposito, "SessionLocal", lambda: db)
    monkeypatch.setattr(sync_stock_por_deposito, "_upsert_batch", MagicMock())
    get = AsyncMock(return_value=MagicMock(json=lambda: answer))
    if isinstance(answer, Exception):
        get.side_effect = answer
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    assert exit_code(script, lambda: asyncio.run(sync_stock_por_deposito.run_sync())) == code


def test_no_transaction_is_open_while_the_erp_answers(monkeypatch) -> None:
    """The ERP takes up to 5 minutes per depot, and Postgres closes a transaction left idle for 2."""
    db, seen = MagicMock(), []
    db.execute.return_value.fetchall.return_value = [(1,), (2,)]

    async def fetch(stor_id):
        seen.append(db.method_calls[-1][0])
        return [{"item_id": 1, "Stock": 3}]

    monkeypatch.setattr(sync_stock_por_deposito, "SessionLocal", lambda: db)
    monkeypatch.setattr(sync_stock_por_deposito, "_fetch_stock_for_depot", fetch)
    asyncio.run(sync_stock_por_deposito.run_sync())
    assert seen == ["commit", "commit"]


@pytest.mark.parametrize(
    ("publications", "answers", "code"),
    [
        (["MLA1", "MLA2"], {"MLA1": 100}, 0),  # one without an answer is normal
        (["MLA1", "MLA2"], {}, 1),  # ml-webhook has nothing for any of them
        (["MLA1", "MLA2"], {"MLA1": "not a price", "MLA2": 100}, 1),
        ([], {}, 0),
    ],
)
def test_the_catalog_status(publications, answers, code, script, monkeypatch) -> None:
    path = Path(__file__).parents[2] / "scripts/sync_catalog_status.py"
    spec = importlib.util.spec_from_file_location("sync_catalog_status", path)
    catalog = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(catalog)

    rows = [SimpleNamespace(mlp_publicationID=mla, mlp_catalog_product_id="P") for mla in publications]
    db, engine = MagicMock(), MagicMock()
    query = db.query.return_value
    query.filter.return_value = query
    query.all.return_value = rows
    engine.connect.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = [
        (mla, price, "winning", None, None) for mla, price in answers.items()
    ]
    monkeypatch.setattr(catalog, "SessionLocal", lambda: db)
    monkeypatch.setattr(catalog, "ml_webhook_db_url", lambda: "postgresql://fake")
    monkeypatch.setattr(catalog, "create_engine", lambda url: engine)
    assert exit_code(script, catalog.sync_catalog_status) == code
