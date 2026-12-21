"""
Unit tests for ml_promotions_service — cross-DB reads (ml_promotions,
ml_item_promotions) from the mlwebhook database.

TDD: all tests written BEFORE the implementation.

Spec coverage:
  REQ-1 — fetch_promotions() returns list of dicts from ml_promotions
  REQ-2 — fetch_item_promotions(mla_id, active_only=False) returns list of
          dicts from ml_item_promotions, status normalized to
          candidate|started|finished; active_only=True adds a
          status IN ('candidate', 'started') filter for the display path
  REQ-3 — fetch_promotion_items(promotion_id, promotion_type) returns items
          of a specific promotion from ml_item_promotions
  REQ-4 — empty result sets return [] (not None), no exception raised
  REQ-5 — DB unreachable (ML_WEBHOOK_DB_URL unset) raises RuntimeError,
          the caller (router) is responsible for mapping it to HTTP 503

Design note: get_mlwebhook_engine is ALWAYS mocked in these tests because
the mlwebhook DB is NOT reachable from the test environment.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest


def _make_promotion_row(
    promotion_id: str = "SELLER_CAMPAIGN",
    promotion_type: str = "SELLER_CAMPAIGN",
    sub_type: str = None,
    status: str = "started",
    name: str = "Campaña Vendedor",
    start_date: datetime = None,
    finish_date: datetime = None,
    deadline_date: datetime = None,
    payload: dict = None,
    updated_at: datetime = None,
):
    return (
        promotion_id,
        promotion_type,
        sub_type,
        status,
        name,
        start_date,
        finish_date,
        deadline_date,
        payload or {},
        updated_at,
    )


def _make_item_promotion_row(
    mla: str = "MLA123456789",
    promotion_id: str = "DEAL-1",
    promotion_type: str = "DEAL",
    sub_type: str = None,
    status: str = "candidate",
    original_price: float = 1000.0,
    price: float = 900.0,
    min_discounted_price: float = 850.0,
    max_discounted_price: float = 950.0,
    suggested_discounted_price: float = 900.0,
    payload: dict = None,
    updated_at: datetime = None,
    catalog_name: str = None,
    catalog_start_date: datetime = None,
    catalog_finish_date: datetime = None,
):
    # Trailing catalog_name/catalog_start_date/catalog_finish_date mirror the
    # ml_promotions LEFT JOIN columns (row[12]/row[13]/row[14]) that
    # fetch_item_promotions selects; fetch_promotion_items ignores them.
    return (
        mla,
        promotion_id,
        promotion_type,
        sub_type,
        status,
        original_price,
        price,
        min_discounted_price,
        max_discounted_price,
        suggested_discounted_price,
        payload or {},
        updated_at,
        catalog_name,
        catalog_start_date,
        catalog_finish_date,
    )


class TestValidateItemStatus:
    """REQ-1: `pending` is a known, non-warning item status."""

    def test_pending_is_known_status_no_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        from app.services.ml_promotions_service import _KNOWN_ITEM_STATUSES, _validate_item_status

        assert "pending" in _KNOWN_ITEM_STATUSES

        with caplog.at_level("WARNING"):
            result = _validate_item_status("pending")

        assert result == "pending"
        assert not any("Unexpected" in record.message for record in caplog.records)


class TestFetchPromotions:
    """REQ-1, REQ-4: fetch_promotions() reads ml_promotions."""

    def test_returns_list_of_dicts(self) -> None:
        from app.services.ml_promotions_service import fetch_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_promotion_row(promotion_id="SELLER_CAMPAIGN", status="started"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promotions()

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["promotion_id"] == "SELLER_CAMPAIGN"
        assert result[0]["status"] == "started"

    def test_empty_result_returns_empty_list(self) -> None:
        from app.services.ml_promotions_service import fetch_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promotions()

        assert result == []

    def test_db_unavailable_raises_runtime_error(self) -> None:
        """REQ-5: caller (router) maps RuntimeError to HTTP 503."""
        from app.services.ml_promotions_service import fetch_promotions

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_promotions()


class TestFetchItemPromotions:
    """REQ-2, REQ-4: fetch_item_promotions(mla_id) reads ml_item_promotions."""

    def test_returns_list_with_status_mapped(self) -> None:
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(mla="MLA123456789", status="candidate"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789")

        assert len(result) == 1
        assert result[0]["mla"] == "MLA123456789"
        assert result[0]["status"] == "candidate"

    def test_status_normalized_to_known_values(self) -> None:
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(status="started"),
            _make_item_promotion_row(status="finished"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789")

        statuses = {row["status"] for row in result}
        assert statuses <= {"candidate", "started", "finished"}

    def test_empty_result_returns_empty_list(self) -> None:
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA000000000")

        assert result == []

    def test_db_unavailable_raises_runtime_error(self) -> None:
        from app.services.ml_promotions_service import fetch_item_promotions

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_item_promotions("MLA123456789")

    def test_active_only_true_adds_status_filter(self) -> None:
        """active_only=True must filter to candidate|started in the SQL.

        ml_item_promotions is backfilled and upsert-only (no stale cleanup),
        so a finished promo can linger with its last status until a webhook
        marks it 'finished'. The display endpoint relies on this filter to
        avoid showing terminated promotions.
        """
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_item_promotions("MLA123456789", active_only=True)

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "AND ip.status IN ('candidate', 'started', 'pending')" in executed_query

    def test_active_only_false_omits_status_filter(self) -> None:
        """active_only=False (default) must NOT filter by status.

        Regression guard: the reconciliation path needs the raw read
        (including finished promos) to detect stale rows.
        """
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_item_promotions("MLA123456789")

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "status IN" not in executed_query

    def test_name_prefers_catalog_over_empty_payload(self) -> None:
        """The authoritative promo name is ml_promotions.name (catalog),
        joined in. SELLER_CAMPAIGN/DEAL have payload.name == "" — only the
        catalog carries the real name (e.g. "PREMIUM JULIO"), so the catalog
        must win instead of falling back to the cryptic promotion_type."""
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(
                promotion_type="SELLER_CAMPAIGN",
                payload={"id": "SC-1", "name": "", "type": "SELLER_CAMPAIGN"},
                catalog_name="PREMIUM JULIO",
            ),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789")

        assert result[0]["name"] == "PREMIUM JULIO"

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "ml_promotions" in executed_query
        assert "LEFT JOIN" in executed_query

    def test_name_falls_back_to_payload_when_no_catalog(self) -> None:
        """When the catalog has no name (SMART fills payload.name instead),
        payload.name is used."""
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(
                promotion_type="SMART",
                payload={"id": "SM-1", "name": "SMART JULIO"},
                catalog_name=None,
            ),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789")

        assert result[0]["name"] == "SMART JULIO"

    def test_name_none_when_neither_catalog_nor_payload_name(self) -> None:
        """PRICE_DISCOUNT has no catalog name and payload.name == "" -> name
        stays None so the FE can fall back to promotion_type. Empty-string
        catalog name is treated as absent too."""
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(payload={"id": "PRICE_DISCOUNT", "name": ""}, catalog_name=""),
            _make_item_promotion_row(payload={"id": "DEAL-1"}, catalog_name=None),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789")

        assert result[0]["name"] is None
        assert result[1]["name"] is None

    def test_active_only_true_status_filter_includes_pending(self) -> None:
        """REQ-2: display query must also return `pending` rows."""
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(status="pending"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789", active_only=True)

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "'pending'" in executed_query
        assert result[0]["status"] == "pending"

    def test_catalog_start_finish_date_win_over_empty_payload_serialized_iso(self) -> None:
        """ADD-2: catalog start_date/finish_date (timestamptz -> datetime)
        win over an empty payload and must be serialized to ISO strings."""
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(
                promotion_type="SMART",
                payload={"id": "SM-1"},
                catalog_start_date=datetime(2026, 7, 1, 0, 0, 0),
                catalog_finish_date=datetime(2026, 7, 31, 23, 59, 59),
            ),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789")

        assert result[0]["start_date"] == "2026-07-01T00:00:00"
        assert result[0]["finish_date"] == "2026-07-31T23:59:59"

    def test_catalog_and_payload_dates_both_empty_is_none(self) -> None:
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(promotion_type="LIGHTNING", payload={"id": "L-1"}),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789")

        assert result[0]["start_date"] is None
        assert result[0]["finish_date"] is None

    def test_includes_start_and_finish_date_from_payload(self) -> None:
        """start_date/finish_date come from payload (same defensive pattern
        as name): present when the payload carries them, None otherwise."""
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(
                payload={
                    "id": "DEAL-1",
                    "start_date": "2026-07-01T00:00:00",
                    "finish_date": "2026-07-31T23:59:59",
                }
            ),
            _make_item_promotion_row(payload={"id": "PRICE_DISCOUNT"}),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_item_promotions("MLA123456789")

        assert result[0]["start_date"] == "2026-07-01T00:00:00"
        assert result[0]["finish_date"] == "2026-07-31T23:59:59"
        assert result[1]["start_date"] is None
        assert result[1]["finish_date"] is None


class TestFetchItemPromotionsExpiredFilter:
    """active_only=True hides promos whose effective finish date is in the past.

    The mirror table is upsert-only and the bridge can leave rows alive after
    ML stopped returning them, so status alone is not enough. Effective finish
    = catalog p.finish_date, else payload finish_date; no date at all = shown.
    """

    PAST = datetime(2020, 1, 1, tzinfo=UTC)
    FUTURE = datetime(2099, 1, 1, tzinfo=UTC)

    def _fetch(self, rows, active_only=True):
        from app.services.ml_promotions_service import fetch_item_promotions

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = rows
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            return fetch_item_promotions("MLA123456789", active_only=active_only)

    def test_expired_catalog_finish_is_hidden(self) -> None:
        rows = [_make_item_promotion_row(promotion_id="OLD", catalog_finish_date=self.PAST)]
        assert self._fetch(rows) == []

    def test_expired_payload_finish_without_catalog_is_hidden(self) -> None:
        rows = [_make_item_promotion_row(promotion_id="OLD", payload={"finish_date": "2020-09-30T23:59:59Z"})]
        assert self._fetch(rows) == []

    def test_future_finish_is_shown(self) -> None:
        rows = [_make_item_promotion_row(promotion_id="NEW", catalog_finish_date=self.FUTURE)]
        assert [r["promotion_id"] for r in self._fetch(rows)] == ["NEW"]

    def test_no_finish_date_is_shown(self) -> None:
        rows = [_make_item_promotion_row(promotion_id="SMART-1", promotion_type="SMART")]
        assert [r["promotion_id"] for r in self._fetch(rows)] == ["SMART-1"]

    def test_catalog_future_overrides_payload_past(self) -> None:
        rows = [
            _make_item_promotion_row(
                promotion_id="CAT-WINS",
                catalog_finish_date=self.FUTURE,
                payload={"finish_date": "2020-09-30T23:59:59Z"},
            )
        ]
        assert [r["promotion_id"] for r in self._fetch(rows)] == ["CAT-WINS"]

    def test_catalog_past_overrides_payload_future(self) -> None:
        rows = [
            _make_item_promotion_row(
                promotion_id="CAT-PAST",
                catalog_finish_date=self.PAST,
                payload={"finish_date": "2099-01-01T00:00:00Z"},
            )
        ]
        assert self._fetch(rows) == []

    @pytest.mark.parametrize("bad", ["not-a-date", "2026-13-45", "", 12345])
    def test_malformed_payload_date_does_not_crash_and_is_shown(self, bad) -> None:
        rows = [_make_item_promotion_row(promotion_id="BAD", payload={"finish_date": bad})]
        assert [r["promotion_id"] for r in self._fetch(rows)] == ["BAD"]

    def test_naive_past_payload_date_is_hidden(self) -> None:
        rows = [_make_item_promotion_row(promotion_id="OLD", payload={"finish_date": "2020-09-30T23:59:59"})]
        assert self._fetch(rows) == []

    def test_date_only_today_is_still_shown(self) -> None:
        today = datetime.now(UTC).date().isoformat()
        rows = [_make_item_promotion_row(promotion_id="TODAY", payload={"finish_date": today})]
        assert [r["promotion_id"] for r in self._fetch(rows)] == ["TODAY"]

    def test_active_only_false_returns_expired_rows(self) -> None:
        rows = [_make_item_promotion_row(promotion_id="OLD", catalog_finish_date=self.PAST)]
        assert [r["promotion_id"] for r in self._fetch(rows, active_only=False)] == ["OLD"]


class TestFetchPromoSummaryByMla:
    """fetch_promo_summary_by_mla(mla_ids) — batched cross-DB summary read.

    One GROUP BY query per call (no N+1). Per-mla dict:
    {"active_count": int, "has_applied": bool, "applied_name": Optional[str]}.
    """

    def test_multiple_mlas_batched_in_one_query_call(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 3, True, "Oferta Relámpago"),
            ("MLA222", 1, False, None),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_summary_by_mla(["MLA111", "MLA222"])

        assert mock_conn.execute.call_count == 1
        assert result["MLA111"] == {
            "active_count": 3,
            "has_applied": True,
            "applied_name": "Oferta Relámpago",
        }
        assert result["MLA222"] == {
            "active_count": 1,
            "has_applied": False,
            "applied_name": None,
        }

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "ml_promotions" in executed_query
        assert "LEFT JOIN" in executed_query
        assert "payload->>'name'" in executed_query
        assert "p.name" in executed_query

    def test_applied_name_ordered_by_price_asc_nulls_first(self) -> None:
        """A single item can be `started` in several promos at once; ML
        only applies the lowest-price one (null price counts as active,
        never discarded), so `applied_name` must reflect THAT one, not the
        most recently updated row."""
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_promo_summary_by_mla(["MLA111"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "ORDER BY ip.price ASC NULLS FIRST" in executed_query

    def test_active_count_counts_candidate_and_started(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 4, True, "Nombre"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_summary_by_mla(["MLA111"])

        assert result["MLA111"]["active_count"] == 4

    def test_has_applied_true_when_started_row_exists(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 2, True, "Nombre"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_summary_by_mla(["MLA111"])

        assert result["MLA111"]["has_applied"] is True

    def test_has_applied_false_when_no_started_row(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 2, False, None),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_summary_by_mla(["MLA111"])

        assert result["MLA111"]["has_applied"] is False
        assert result["MLA111"]["applied_name"] is None

    def test_applied_name_uses_payload_name(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 1, True, "Campaña Vendedor"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_summary_by_mla(["MLA111"])

        assert result["MLA111"]["applied_name"] == "Campaña Vendedor"

    def test_applied_name_falls_back_to_promotion_type_when_name_null(self) -> None:
        """PRICE_DISCOUNT sends payload.name == "" -> COALESCE(NULLIF(...))
        falls back to promotion_type in the SQL; here we just assert the
        dict passes through whatever the row provides (fallback happens
        in SQL)."""
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 1, True, "PRICE_DISCOUNT"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_summary_by_mla(["MLA111"])

        assert result["MLA111"]["applied_name"] == "PRICE_DISCOUNT"

    def test_status_clause_includes_pending(self) -> None:
        """REQ-2: summary SQL must include `pending` in its status IN clause."""
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_promo_summary_by_mla(["MLA111"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "'pending'" in executed_query
        # REGRESSION: has_applied / applied_name FILTER stay started-only.
        assert "ip.status = 'started'" in executed_query

    def test_empty_mla_ids_returns_empty_dict_no_engine_call(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            result = fetch_promo_summary_by_mla([])

        assert result == {}
        mock_engine_fn.assert_not_called()

    def test_db_unavailable_raises_runtime_error(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_promo_summary_by_mla(["MLA111"])


class TestFetchPromoNodeSummaryByMla:
    """fetch_promo_node_summary_by_mla(mla_ids) — richer batched summary read
    used by the recursive tree endpoint's collapsed-node badges (restores the
    old flat panel's per-MLA promo indicator, catalog-tree-node-summary PR).

    Sibling to fetch_promo_summary_by_mla (never modifies its shape/callers):
    same single GROUP BY query, split started/candidate counts plus the
    applied (started, lowest-price) promo's price.
    """

    def test_multiple_mlas_batched_in_one_query_call(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_node_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 1, 2, True, "Oferta Relámpago", 850.0),
            ("MLA222", 0, 1, False, None, None),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_node_summary_by_mla(["MLA111", "MLA222"])

        assert mock_conn.execute.call_count == 1
        assert result["MLA111"] == {
            "started_count": 1,
            "candidate_count": 2,
            "has_applied": True,
            "applied_name": "Oferta Relámpago",
            "applied_price": 850.0,
        }
        assert result["MLA222"] == {
            "started_count": 0,
            "candidate_count": 1,
            "has_applied": False,
            "applied_name": None,
            "applied_price": None,
        }

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "ml_promotions" in executed_query
        assert "LEFT JOIN" in executed_query
        assert "payload->>'name'" in executed_query
        assert "p.name" in executed_query

    def test_started_and_candidate_counts_split_correctly(self) -> None:
        """REQ (task 1): counts must be split, not merged like the legacy
        active_count."""
        from app.services.ml_promotions_service import fetch_promo_node_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 2, 3, True, "Nombre", 900.0),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_node_summary_by_mla(["MLA111"])

        assert result["MLA111"]["started_count"] == 2
        assert result["MLA111"]["candidate_count"] == 3

    def test_applied_name_and_price_from_lowest_price_started_promo(self) -> None:
        """applied_name/applied_price must reflect the SAME lowest-price
        `started` promo the SQL ORDER BY resolves (ML applies only one)."""
        from app.services.ml_promotions_service import fetch_promo_node_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 2, 0, True, "Campaña Vendedor", 799.99),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_node_summary_by_mla(["MLA111"])

        assert result["MLA111"]["applied_name"] == "Campaña Vendedor"
        assert result["MLA111"]["applied_price"] == 799.99

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "ORDER BY ip.price ASC NULLS FIRST" in executed_query

    def test_mla_with_no_promos_is_absent_from_result(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_node_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_node_summary_by_mla(["MLA_NO_PROMOS"])

        assert result == {}

    def test_empty_mla_ids_returns_empty_dict_no_engine_call(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_node_summary_by_mla

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            result = fetch_promo_node_summary_by_mla([])

        assert result == {}
        mock_engine_fn.assert_not_called()

    def test_status_clause_includes_pending_but_counts_stay_started_candidate_only(self) -> None:
        """Same universe (candidate|started|pending) as fetch_promo_summary_by_mla
        so a pending row is visible to the aggregate, but started_count/
        candidate_count only ever count their own exact status (never pending)."""
        from app.services.ml_promotions_service import fetch_promo_node_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_promo_node_summary_by_mla(["MLA111"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "'pending'" in executed_query
        assert "ip.status = 'started'" in executed_query
        assert "ip.status = 'candidate'" in executed_query

    def test_db_unavailable_raises_runtime_error(self) -> None:
        from app.services.ml_promotions_service import fetch_promo_node_summary_by_mla

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_promo_node_summary_by_mla(["MLA111"])

    def test_existing_fetch_promo_summary_by_mla_shape_unchanged(self) -> None:
        """Additive-only guard: the legacy lite-endpoint function must keep
        returning its original 3-key shape, untouched by this change."""
        from app.services.ml_promotions_service import fetch_promo_summary_by_mla

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            ("MLA111", 3, True, "Oferta Relámpago"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promo_summary_by_mla(["MLA111"])

        assert set(result["MLA111"].keys()) == {"active_count", "has_applied", "applied_name"}


class TestFetchPromotionItems:
    """REQ-3, REQ-4: fetch_promotion_items(promotion_id, promotion_type) reads
    ml_item_promotions filtered by a specific promotion."""

    def test_returns_items_of_promotion(self) -> None:
        from app.services.ml_promotions_service import fetch_promotion_items

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(mla="MLA111", promotion_id="DEAL-1", promotion_type="DEAL"),
            _make_item_promotion_row(mla="MLA222", promotion_id="DEAL-1", promotion_type="DEAL"),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promotion_items("DEAL-1", "DEAL")

        assert len(result) == 2
        assert {row["mla"] for row in result} == {"MLA111", "MLA222"}

    def test_empty_result_returns_empty_list(self) -> None:
        from app.services.ml_promotions_service import fetch_promotion_items

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_promotion_items("DEAL-1", "DEAL")

        assert result == []

    def test_db_unavailable_raises_runtime_error(self) -> None:
        from app.services.ml_promotions_service import fetch_promotion_items

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_promotion_items("DEAL-1", "DEAL")


class TestFetchMlasWithActivePromoType:
    """fetch_mlas_with_active_promo_type(promo_types, applied_only=False) —
    cross-DB lookup used by the Productos LIST promo-type filter (feature
    productos-list-promo-filter). ONE query per call, DISTINCT mla, filtered
    by promotion_type = ANY(:types) and a status set depending on mode.
    """

    def test_empty_promo_types_returns_empty_set_without_engine_call(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            result = fetch_mlas_with_active_promo_type([])

        assert result == set()
        mock_engine_fn.assert_not_called()

    def test_empty_rows_returns_empty_set(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_with_active_promo_type(["SMART"])

        assert result == set()

    def test_rows_return_set_of_mla(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [("MLA111",), ("MLA222",)]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_with_active_promo_type(["SMART"])

        assert result == {"MLA111", "MLA222"}

    def test_applied_only_false_uses_candidate_started_status(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_active_promo_type(["SMART"], applied_only=False)

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "IN ('candidate', 'started', 'pending')" in executed_query
        assert "= 'started'" not in executed_query

    def test_applied_only_true_uses_started_only_status(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_active_promo_type(["SMART"], applied_only=True)

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "status = 'started'" in executed_query
        assert "IN ('candidate'" not in executed_query

    def test_applied_only_false_includes_pending(self) -> None:
        """B2 (USER DECISION): pending counts as 'available', consistent
        with the panel — modo disponible must include it."""
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_active_promo_type(["SMART"], applied_only=False)

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "'pending'" in executed_query

    def test_binds_types_param_via_any(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_active_promo_type(["SMART", "DEAL"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "ANY(:types)" in executed_query
        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params == {"types": ["SMART", "DEAL"]}

    def test_engine_failure_propagates(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_mlas_with_active_promo_type(["SMART"])


def _promo(promotion_id: str, status: str, price: float = None, promotion_type: str = "SELLER_CAMPAIGN") -> dict:
    return {
        "mla": "MLA123456789",
        "promotion_id": promotion_id,
        "promotion_type": promotion_type,
        "status": status,
        "price": price,
    }


class TestDerivarApplicationStatus:
    """A single item can be legitimately `started` in MULTIPLE promos: ML
    applies only the lowest-price one and leaves the rest programmed.
    ML's API never distinguishes these (both show `started`), so
    `derivar_application_status` derives it from `price`."""

    def test_single_min_price_is_active_others_programmed(self) -> None:
        from app.services.ml_promotions_service import derivar_application_status

        promos = [
            _promo("A-1", "started", price=900.0, promotion_type="SMART"),
            _promo("B-1", "started", price=850.0, promotion_type="DEAL"),
            _promo("C-1", "started", price=950.0, promotion_type="SELLER_CAMPAIGN"),
        ]

        result = derivar_application_status(promos)

        by_id = {p["promotion_id"]: p["application_status"] for p in result}
        assert by_id["B-1"] == "active"
        assert by_id["A-1"] == "programmed"
        assert by_id["C-1"] == "programmed"

    def test_tie_on_min_price_marks_all_tied_active(self) -> None:
        from app.services.ml_promotions_service import derivar_application_status

        promos = [
            _promo("A-1", "started", price=850.0),
            _promo("B-1", "started", price=850.0),
            _promo("C-1", "started", price=900.0),
        ]

        result = derivar_application_status(promos)

        by_id = {p["promotion_id"]: p["application_status"] for p in result}
        assert by_id["A-1"] == "active"
        assert by_id["B-1"] == "active"
        assert by_id["C-1"] == "programmed"

    def test_null_price_is_active(self) -> None:
        """A null price is always active; when it's the ONLY other started
        promo, the non-null one is also the min of non-null prices, so it
        is active too."""
        from app.services.ml_promotions_service import derivar_application_status

        promos = [
            _promo("A-1", "started", price=None),
            _promo("B-1", "started", price=900.0),
        ]

        result = derivar_application_status(promos)

        by_id = {p["promotion_id"]: p["application_status"] for p in result}
        assert by_id["A-1"] == "active"
        assert by_id["B-1"] == "active"

    def test_null_price_active_while_higher_non_null_is_programmed(self) -> None:
        """A null-price started promo is active; a non-null started promo
        above the min of non-null prices is programmed."""
        from app.services.ml_promotions_service import derivar_application_status

        promos = [
            _promo("A-1", "started", price=None),
            _promo("B-1", "started", price=850.0),
            _promo("C-1", "started", price=900.0),
        ]

        result = derivar_application_status(promos)

        by_id = {p["promotion_id"]: p["application_status"] for p in result}
        assert by_id["A-1"] == "active"
        assert by_id["B-1"] == "active"
        assert by_id["C-1"] == "programmed"

    def test_all_null_prices_are_all_active(self) -> None:
        from app.services.ml_promotions_service import derivar_application_status

        promos = [
            _promo("A-1", "started", price=None),
            _promo("B-1", "started", price=None),
        ]

        result = derivar_application_status(promos)

        assert all(p["application_status"] == "active" for p in result)

    def test_candidate_has_none_application_status(self) -> None:
        from app.services.ml_promotions_service import derivar_application_status

        promos = [_promo("A-1", "candidate", price=0.0)]

        result = derivar_application_status(promos)

        assert result[0]["application_status"] is None

    def test_no_started_promos_leaves_candidates_untouched(self) -> None:
        from app.services.ml_promotions_service import derivar_application_status

        promos = [_promo("A-1", "candidate", price=0.0), _promo("B-1", "candidate", price=0.0)]

        result = derivar_application_status(promos)

        assert all(p["application_status"] is None for p in result)

    def test_mutates_and_returns_same_list(self) -> None:
        from app.services.ml_promotions_service import derivar_application_status

        promos = [_promo("A-1", "started", price=900.0)]

        result = derivar_application_status(promos)

        assert result is promos

    def test_pending_status_gets_distinct_pending_application_status(self) -> None:
        """REQ-3: pending must NOT be None, active, or programmed."""
        from app.services.ml_promotions_service import derivar_application_status

        promos = [_promo("A-1", "pending", price=None)]

        result = derivar_application_status(promos)

        assert result[0]["application_status"] == "pending"

    def test_pending_status_distinct_when_no_started_promos_present(self) -> None:
        from app.services.ml_promotions_service import derivar_application_status

        promos = [_promo("A-1", "pending", price=None), _promo("B-1", "candidate", price=0.0)]

        result = derivar_application_status(promos)

        by_id = {p["promotion_id"]: p["application_status"] for p in result}
        assert by_id["A-1"] == "pending"
        assert by_id["B-1"] is None

    def test_mixed_pending_and_started_produces_both_distinct_badges(self) -> None:
        from app.services.ml_promotions_service import derivar_application_status

        promos = [
            _promo("A-1", "pending", price=None),
            _promo("B-1", "started", price=900.0),
        ]

        result = derivar_application_status(promos)

        by_id = {p["promotion_id"]: p["application_status"] for p in result}
        assert by_id["A-1"] == "pending"
        assert by_id["B-1"] == "active"


class TestKnownPromotionTypes:
    """KNOWN_PROMOTION_TYPES — vocabulary used by the Productos `promo:` search
    operator to disambiguate a type literal from a promo-name substring
    (feature productos-search-mla-promo-operators, ADR-2)."""

    def test_uppercase_membership(self) -> None:
        from app.services.ml_promotions_service import KNOWN_PROMOTION_TYPES

        assert "SMART".upper() in KNOWN_PROMOTION_TYPES
        assert "smart".upper() in KNOWN_PROMOTION_TYPES
        assert {
            "SELLER_CAMPAIGN",
            "DEAL",
            "SMART",
            "PRE_NEGOTIATED",
            "PRICE_MATCHING",
            "DOD",
            "LIGHTNING",
            "PRICE_DISCOUNT",
        } == set(KNOWN_PROMOTION_TYPES)


class TestFetchMlasByPromoName:
    """fetch_mlas_by_promo_name(name_substr) — resolves the `promo:` search
    operator when VALUE does not match a known promotion_type (name branch,
    ADR-2/ADR-4)."""

    def test_falsy_input_returns_empty_set_without_engine_call(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_by_promo_name

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            result = fetch_mlas_by_promo_name("")

        assert result == set()
        mock_engine_fn.assert_not_called()

    def test_whitespace_only_input_returns_empty_set_without_engine_call(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_by_promo_name

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            result = fetch_mlas_by_promo_name("   ")

        assert result == set()
        mock_engine_fn.assert_not_called()

    def test_empty_rows_returns_empty_set(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_by_promo_name

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_by_promo_name("FORZA")

        assert result == set()

    def test_rows_return_set_of_mla(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_by_promo_name

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [("MLA111",), ("MLA222",)]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_by_promo_name("FORZA")

        assert result == {"MLA111", "MLA222"}

    def test_uses_ilike_substring_pattern_and_active_statuses(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_by_promo_name

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_by_promo_name("FORZA")

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "ILIKE" in executed_query
        assert "IN ('candidate', 'started', 'pending')" in executed_query
        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params == {"pattern": "%FORZA%"}

    def test_engine_failure_propagates(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_by_promo_name

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_mlas_by_promo_name("FORZA")

    def test_percent_wildcard_is_escaped_as_literal(self) -> None:
        """I4: `promo:%` must NOT match every promo name — % is escaped."""
        from app.services.ml_promotions_service import fetch_mlas_by_promo_name

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_by_promo_name("%")

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "ESCAPE '\\'" in executed_query
        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params == {"pattern": "%\\%%"}

    def test_underscore_and_backslash_are_escaped(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_by_promo_name

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_by_promo_name("a_b\\c")

        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params == {"pattern": "%a\\_b\\\\c%"}


class TestFetchMlasWithStarted:
    """fetch_mlas_with_started() — dedicated, type-agnostic helper for the
    `con_promo_aplicada` boolean filter (ADR-3: NOT a wrapper over
    fetch_mlas_with_active_promo_type)."""

    def test_empty_rows_returns_empty_set(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_started

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_with_started()

        assert result == set()

    def test_rows_return_set_of_mla(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_started

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [("MLA111",), ("MLA222",)]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_with_started()

        assert result == {"MLA111", "MLA222"}

    def test_engine_failure_propagates(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_started

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_mlas_with_started()


class TestFetchMlasWithCandidateNotStarted:
    """fetch_mlas_with_candidate_only() — resolves `con_promo_sin_aplicar`:
    at least one candidate promo AND zero started promos, per MLA (compound
    aggregation, mirrors fetch_promo_summary_by_mla's bool_or GROUP BY)."""

    def test_empty_rows_returns_empty_set(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_with_candidate_only()

        assert result == set()

    def test_rows_return_set_of_mla(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [("MLA111",), ("MLA222",)]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_with_candidate_only()

        assert result == {"MLA111", "MLA222"}

    def test_query_uses_group_by_having_bool_or(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_candidate_only()

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "GROUP BY" in executed_query
        assert "HAVING" in executed_query
        # Pin the EXACT compound clause. The mlwebhook DB is not reachable in
        # tests (bool_or is Postgres-only, can't run against sqlite), so the
        # truth-table below is asserted at the SQL-text level: an AND->OR flip
        # or a dropped NOT (which would wrongly include started MLAs) breaks
        # this. `con_promo_sin_aplicar` drives PM decisions — it must exclude
        # any MLA that has a started promo, even when it also has candidates.
        normalized = " ".join(executed_query.split())
        assert (
            "bool_or(ip.status = 'candidate') AND NOT bool_or(ip.status = 'started') "
            "AND NOT bool_or(ip.status = 'pending')" in normalized
        )
        assert "'pending'" in executed_query

    def test_engine_failure_propagates(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_mlas_with_candidate_only()


class TestFetchMlasWithCandidateNotStartedTruthTable:
    """B2 truth table (SQL-level, mlwebhook not reachable in tests): a
    pending promo must EXCLUDE the MLA just like a started one."""

    def _run(self, mock_conn, rows) -> "set[str]":
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        mock_conn.execute.return_value.fetchall.return_value = rows
        return fetch_mlas_with_candidate_only()

    def test_candidate_only_is_included(self) -> None:
        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            # A row is only returned by Postgres when the HAVING clause
            # matches; here we simulate that outcome for candidate-only.
            result = self._run(mock_conn, [("MLA_CANDIDATE_ONLY",)])

        assert result == {"MLA_CANDIDATE_ONLY"}

    def test_has_started_is_excluded_via_having_clause_text(self) -> None:
        """Exercised at the SQL-text level (pinned in the other test);
        documents the truth-table row: candidate+started -> excluded."""
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_candidate_only()

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "NOT bool_or(ip.status = 'started')" in executed_query

    def test_has_pending_is_excluded_via_having_clause_text(self) -> None:
        """Truth-table row: candidate+pending -> excluded (B2)."""
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_candidate_only()

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "NOT bool_or(ip.status = 'pending')" in executed_query


class TestFetchMlasWithCandidateOnlyForTypes:
    """fetch_mlas_with_candidate_only_for_types(promo_types) — type-scoped
    variant of fetch_mlas_with_candidate_only, for the
    `promo_tipos=[T]&promo_estado=sin_aplicar` cell (D1)."""

    def test_empty_promo_types_returns_empty_set_without_query(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only_for_types

        mock_engine = MagicMock()
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_with_candidate_only_for_types([])

        assert result == set()
        mock_engine.connect.assert_not_called()

    def test_rows_return_set_of_mla(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only_for_types

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [("MLA111",), ("MLA222",)]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_mlas_with_candidate_only_for_types(["SMART"])

        assert result == {"MLA111", "MLA222"}

    def test_query_scopes_by_promotion_type_and_uses_having(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only_for_types

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = []

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_candidate_only_for_types(["SMART"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        normalized = " ".join(executed_query.split())
        assert "promotion_type = ANY(:types)" in normalized
        assert (
            "bool_or(ip.status = 'candidate') AND NOT bool_or(ip.status = 'started') "
            "AND NOT bool_or(ip.status = 'pending')" in normalized
        )
        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params["types"] == ["SMART"]

    def test_engine_failure_propagates(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only_for_types

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as mock_engine_fn:
            mock_engine_fn.side_effect = RuntimeError("ML_WEBHOOK_DB_URL no configurada")

            with pytest.raises(RuntimeError):
                fetch_mlas_with_candidate_only_for_types(["SMART"])


class TestBoundedMlaIdsParam:
    """T3 — optional `mla_ids` param on the four resolvers reused by the lite
    endpoint (user-approved correction): unbounded (None/absent) preserves the
    existing SQL shape (list-level fold, full universe); bounded (a list)
    adds `AND mla = ANY(:mla_ids)` so the lite endpoint's per-product query
    doesn't fetch the whole account's universe on every panel expand."""

    def _mock_engine_returning(self, rows):
        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = rows
        return mock_engine, mock_conn

    def test_active_promo_type_unbounded_has_no_mla_clause(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        mock_engine, mock_conn = self._mock_engine_returning([])
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_active_promo_type(["SMART"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "mla = ANY(:mla_ids)" not in executed_query

    def test_active_promo_type_bounded_adds_mla_clause_and_binds_param(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_active_promo_type

        mock_engine, mock_conn = self._mock_engine_returning([])
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_active_promo_type(["SMART"], mla_ids=["MLA1", "MLA2"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "mla = ANY(:mla_ids)" in executed_query
        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params["mla_ids"] == ["MLA1", "MLA2"]

    def test_started_unbounded_has_no_mla_clause(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_started

        mock_engine, mock_conn = self._mock_engine_returning([])
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_started()

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "mla = ANY(:mla_ids)" not in executed_query

    def test_started_bounded_adds_mla_clause_and_binds_param(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_started

        mock_engine, mock_conn = self._mock_engine_returning([])
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_started(mla_ids=["MLA1"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "mla = ANY(:mla_ids)" in executed_query
        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params["mla_ids"] == ["MLA1"]

    def test_candidate_only_unbounded_has_no_mla_clause(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        mock_engine, mock_conn = self._mock_engine_returning([])
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_candidate_only()

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "mla = ANY(:mla_ids)" not in executed_query

    def test_candidate_only_bounded_adds_mla_clause_and_binds_param(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only

        mock_engine, mock_conn = self._mock_engine_returning([])
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_candidate_only(mla_ids=["MLA1"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "mla = ANY(:mla_ids)" in executed_query
        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params["mla_ids"] == ["MLA1"]

    def test_candidate_only_for_types_unbounded_has_no_mla_clause(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only_for_types

        mock_engine, mock_conn = self._mock_engine_returning([])
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_candidate_only_for_types(["SMART"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "mla = ANY(:mla_ids)" not in executed_query

    def test_candidate_only_for_types_bounded_adds_mla_clause_and_binds_param(self) -> None:
        from app.services.ml_promotions_service import fetch_mlas_with_candidate_only_for_types

        mock_engine, mock_conn = self._mock_engine_returning([])
        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            fetch_mlas_with_candidate_only_for_types(["SMART"], mla_ids=["MLA1"])

        executed_query = str(mock_conn.execute.call_args[0][0])
        assert "mla = ANY(:mla_ids)" in executed_query
        bound_params = mock_conn.execute.call_args[0][1]
        assert bound_params["mla_ids"] == ["MLA1"]


class TestFetchDisplayPromotionsForMlas:
    """Tienda's Precio Clásica: the panel's display read (`fetch_item_promotions(active_only=True)`) for many MLAs
    in ONE query, grouped by MLA, with the same catalog name and expiry rules."""

    def test_one_query_grouped_by_mla_with_the_panels_rules(self) -> None:
        from app.services.ml_promotions_service import fetch_display_promotions_for_mlas

        mock_engine = MagicMock()
        mock_conn = MagicMock()
        mock_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_conn.execute.return_value.fetchall.return_value = [
            _make_item_promotion_row(mla="MLA1", promotion_id="P1", status="started", catalog_name="Hot Sale"),
            _make_item_promotion_row(mla="MLA2", promotion_id="P2", status="candidate"),
            _make_item_promotion_row(
                mla="MLA2",
                promotion_id="P-VENCIDA",
                status="started",
                catalog_finish_date=datetime(2020, 1, 1, tzinfo=UTC),
            ),
        ]

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine", return_value=mock_engine):
            result = fetch_display_promotions_for_mlas(["MLA2", "MLA1", "MLA1", ""])

        assert mock_conn.execute.call_count == 1
        sql, params = mock_conn.execute.call_args.args
        assert "ANY(:mlas)" in str(sql)
        assert "'candidate', 'started', 'pending'" in str(sql)
        assert params == {"mlas": ["MLA1", "MLA2"]}
        assert [p["promotion_id"] for p in result["MLA1"]] == ["P1"]
        assert result["MLA1"][0]["name"] == "Hot Sale"
        assert [p["promotion_id"] for p in result["MLA2"]] == ["P2"]

    def test_no_mlas_reads_nothing(self) -> None:
        from app.services.ml_promotions_service import fetch_display_promotions_for_mlas

        with patch("app.services.ml_promotions_service.get_mlwebhook_engine") as engine:
            assert fetch_display_promotions_for_mlas([]) == {}
        engine.assert_not_called()
