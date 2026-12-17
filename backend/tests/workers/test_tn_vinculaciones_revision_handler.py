"""`tienda_nube.vinculaciones_revision` (tn-vinculaciones, the TN push outbox): every night at 03:00 (Argentina, like
the other nightly jobs) every item with a TN link is enqueued with motivo `revision_nocturna`, and nothing else: the
minute drain (`tienda_nube.vinculaciones_push`) does the work. It catches what no hook enqueued. Invented data on the
SQLite `db`; TN is never called."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta

import pytest

from app.models.tn_vinculaciones import TnPushLog, TnPushPendiente, TnVinculoVariante
from app.workers.context import WorkerContext
from app.workers.handlers import tn_vinculaciones_revision
from app.workers.handlers.tn_vinculaciones_revision import handler
from app.workers.registry import REGISTRY


def ctx(*, parar=lambda: False) -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(seconds=60), stop_requested=parar)


@pytest.fixture()
def vinculos(db, monkeypatch: pytest.MonkeyPatch):
    for variant_id, item_id, estado in (
        (101, 10, "ok"),
        (102, 10, "falla_gbp"),
        (201, 20, "duda"),
        (301, None, "sin_vincular"),
        (401, None, "no_vincular"),
    ):
        db.add(
            TnVinculoVariante(tn_variant_id=variant_id, tn_product_id=1, item_id=item_id, origen="gbp", estado=estado)
        )
    db.flush()

    @contextmanager
    def _background_db():
        yield db

    monkeypatch.setattr(tn_vinculaciones_revision, "get_background_db", _background_db)
    return db


def _pendientes(db) -> dict[int, tuple[str, int]]:
    db.expire_all()
    return {fila.item_id: (fila.motivo, fila.intentos) for fila in db.query(TnPushPendiente).all()}


def test_it_runs_nightly_at_three_and_is_schedule_only() -> None:
    assert handler in REGISTRY
    assert handler.name == "tienda_nube.vinculaciones_revision"
    assert handler.run_at_local == time(3, 0)
    assert handler.interval is None
    assert handler.channels == ()


def test_it_enqueues_every_linked_item_and_nothing_else(vinculos) -> None:
    result = handler.run(ctx())

    assert result.success is True and result.detail == {"encolados": 2}
    assert _pendientes(vinculos) == {10: ("revision_nocturna", 0), 20: ("revision_nocturna", 0)}
    assert vinculos.query(TnPushLog).count() == 0


def test_an_item_already_waiting_gets_a_new_token_and_its_retries_reset(vinculos) -> None:
    vinculos.add(
        TnPushPendiente(
            item_id=10,
            token="00000000-0000-4000-8000-000000000000",
            motivo="stock",
            encolado_at=datetime.now(UTC),
            intentos=4,
            proximo_intento_at=datetime.now(UTC) + timedelta(minutes=8),
            ultimo_error="status 429",
        )
    )
    vinculos.flush()

    handler.run(ctx())

    vinculos.expire_all()
    fila = vinculos.get(TnPushPendiente, 10)
    assert fila.token != "00000000-0000-4000-8000-000000000000"
    assert (fila.motivo, fila.intentos, fila.ultimo_error) == ("revision_nocturna", 0, None)


def test_a_stopping_worker_enqueues_nothing(vinculos) -> None:
    result = handler.run(ctx(parar=lambda: True))

    assert result.detail == {"skipped": "stopping"}
    assert _pendientes(vinculos) == {}
