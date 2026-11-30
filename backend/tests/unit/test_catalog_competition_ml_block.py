"""Breaker for ML's policy block on the catalog competitor list (`/products/{id}/items` -> 403)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest

from app.models.ml_catalog_competition import MLCatalogCompetition
from app.services import catalog_competition_ml_block as ml_block
from app.services.ml_publications.settings_store import get_setting, set_setting
from app.services.ml_webhook_client import upstream_code

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
PROXY_BODY = (
    "<div class='alert alert-danger m-4'>❌ No se pudieron obtener competidores: "
    '{"blocked_by":"PolicyAgent","code":"PA_UNAUTHORIZED_RESULT_FROM_POLICIES",'
    '"message":"At least one policy returned UNAUTHORIZED.","status":403}</div>'
)


def _error_row(mla: str, when: datetime, detail: str) -> MLCatalogCompetition:
    return MLCatalogCompetition(
        mla=mla, fecha_consulta=when, fetch_status="error", competitors=[], competitor_count=0, error_detail=detail
    )


@pytest.fixture()
def closed(db):
    set_setting(ml_block.STATE_KEY, {}, "test", session=db)
    set_setting(ml_block.RETRY_KEY, 3, "test", session=db)
    db.commit()
    return db


class TestUpstreamCode:
    def test_reads_ml_code_inside_the_proxy_html(self) -> None:
        assert upstream_code(PROXY_BODY) == ml_block.BLOCK_CODE

    def test_none_when_the_body_has_no_code(self) -> None:
        assert upstream_code("not found") is None
        assert upstream_code(None) is None


class TestOpen:
    def test_first_block_opens_since_the_oldest_stored_403_and_logs_once(self, closed, caplog) -> None:
        db = closed
        first = datetime(2026, 11, 23, 17, 22, tzinfo=UTC)
        db.add(_error_row("MLA1", first, "HTTP 403"))
        db.add(_error_row("MLA2", first + timedelta(days=2), "HTTP 403"))
        db.add(_error_row("MLA3", first - timedelta(days=1), "HTTP 500"))
        db.commit()

        with caplog.at_level(logging.WARNING, logger=ml_block.logger.name):
            ml_block.record_blocked(db, NOW)
            ml_block.record_blocked(db, NOW + timedelta(minutes=1))
        db.commit()

        block = ml_block.current(db)
        assert block is not None
        assert block.since == first
        assert block.next_probe_at == NOW + timedelta(minutes=1) + timedelta(hours=3)
        opened = [r for r in caplog.records if "breaker OPEN" in r.getMessage()]
        assert len(opened) == 1

    def test_no_stored_403_opens_since_now(self, closed) -> None:
        ml_block.record_blocked(closed, NOW)
        closed.commit()
        assert ml_block.current(closed).since == NOW

    def test_403_older_than_the_lookback_is_ignored(self, closed) -> None:
        closed.add(_error_row("MLA1", NOW - timedelta(days=60), "HTTP 403"))
        closed.commit()
        ml_block.record_blocked(closed, NOW)
        closed.commit()
        assert ml_block.current(closed).since == NOW


class TestAllowsCall:
    def test_closed_allows(self, closed) -> None:
        assert ml_block.allows_call(NOW, closed) is True

    def test_open_blocks_until_the_probe_is_due(self, closed) -> None:
        ml_block.record_blocked(closed, NOW)
        closed.commit()
        assert ml_block.allows_call(NOW + timedelta(hours=2, minutes=59), closed) is False
        assert ml_block.allows_call(NOW + timedelta(hours=3), closed) is True


class TestClose:
    def test_reachable_closes_and_logs_once(self, closed, caplog) -> None:
        ml_block.record_blocked(closed, NOW)
        closed.commit()
        with caplog.at_level(logging.WARNING, logger=ml_block.logger.name):
            ml_block.record_reachable(closed)
            ml_block.record_reachable(closed)
        closed.commit()

        assert ml_block.current(closed) is None
        assert get_setting(ml_block.STATE_KEY, session=closed).value == {}
        closed_logs = [r for r in caplog.records if "breaker CLOSED" in r.getMessage()]
        assert len(closed_logs) == 1

    def test_reachable_while_closed_writes_nothing(self, closed, caplog) -> None:
        with caplog.at_level(logging.WARNING, logger=ml_block.logger.name):
            ml_block.record_reachable(closed)
        assert caplog.records == []


class TestWriteFailure:
    def test_a_failed_breaker_write_leaves_the_callers_transaction_usable(self, closed, monkeypatch) -> None:
        """Two processes opening the breaker at once can collide on the settings row: the failed write is
        contained in its own savepoint, so the snapshot rows of the same transaction still commit."""
        db = closed

        def colliding_write(key, value, updated_by, session=None):
            session.add(MLCatalogCompetition(mla=None, fetch_status="error", competitors=[], competitor_count=0))
            session.flush()

        monkeypatch.setattr(ml_block.settings_store, "set_setting", colliding_write)

        ml_block.record_blocked(db, NOW)
        db.add(_error_row("MLA9", NOW, "HTTP 403 PA_UNAUTHORIZED_RESULT_FROM_POLICIES"))
        db.commit()

        assert db.query(MLCatalogCompetition).filter(MLCatalogCompetition.mla == "MLA9").count() == 1
