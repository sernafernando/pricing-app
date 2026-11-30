"""Base catalog data while ML blocks the competitor list (price_to_win v2 + buy-box winner).

The full list (`/products/{cpid}/items`) stays the first choice: these tests pin both modes and
the switch between them, so the old path comes back by itself when ML answers it again.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.models.ml_publications import MlItemCompetition
from app.services import ml_catalog_competition_service as svc
from app.services.ml_catalog_competition_service import (
    SOURCE_ITEMS_API,
    SOURCE_PRICE_TO_WIN,
    c2_desde_base,
    refrescar_competencia_catalogo,
)

SVC = "app.services.ml_catalog_competition_service"
BLOCK = {"status": "error", "detail": "HTTP 403 PA_UNAUTHORIZED_RESULT_FROM_POLICIES"}
PTW = {
    "item_id": "MLA1",
    "status": "competing",
    "price_to_win": 1363327,
    "current_price": 2738514,
    "currency_id": "ARS",
    "catalog_product_id": "MLA65558836",
    "reason": [],
    "winner": {"item_id": "MLA2866677164", "price": 1128109.03, "currency_id": "ARS"},
}
PRODUCT = {
    "id": "MLA65558836",
    "buy_box_winner": {"item_id": "MLA2866677164", "seller_id": 777, "price": 1128109.03, "currency_id": "ARS"},
}


def _run(coro):
    return asyncio.run(coro)


def _client(items=BLOCK, ptw=PTW, product=PRODUCT) -> MagicMock:
    client = MagicMock()
    client.get_catalog_competition = AsyncMock(return_value=items)
    client.get_price_to_win = AsyncMock(return_value=ptw)
    client.get_catalog_product = AsyncMock(return_value=product)
    return client


def _refresh(client: MagicMock, *, allows: bool = True, stored=None, mlas=("MLA1",), tc_usd=None):
    db = MagicMock()
    with (
        patch(f"{SVC}.ml_webhook_client", client),
        patch(f"{SVC}.ml_block") as breaker,
        patch(f"{SVC}._schedule_background_reputation_enrich"),
        patch(f"{SVC}._resolve_pricing_context", return_value=None),
        patch(f"{SVC}.obtener_tipo_cambio_actual", return_value=tc_usd),
        patch(f"{SVC}._stored_price_to_win", return_value=stored),
    ):
        breaker.allows_call.return_value = allows
        breaker.is_block_detail.side_effect = lambda d: "PA_UNAUTHORIZED" in (d or "")
        rows = _run(refrescar_competencia_catalogo(db, list(mlas)))
    return rows, breaker


class TestBaseModeWhenBlocked:
    def test_a_blocked_list_falls_back_to_base_data_with_the_buy_box_winner(self) -> None:
        client = _client()
        rows, breaker = _refresh(client)

        row = rows[0]
        assert row.fetch_status == "ok"
        assert row.source == SOURCE_PRICE_TO_WIN
        assert row.ptw_status == "competing"
        assert row.price_to_win == 1363327
        assert row.price_to_win_ars == 1363327
        assert row.catalog_product_id == "MLA65558836"
        assert row.our_price == 2738514
        winner = {k: v for k, v in row.competitors[0].items() if k not in ("reputation_level", "power_seller_status")}
        assert [winner] == [
            {
                "item_id": "MLA2866677164",
                "seller_id": "777",
                "price": 1128109.03,
                "currency_id": "ARS",
                "price_ars": 1128109.03,
                "is_winner": True,
            }
        ]
        assert row.competitor_count == 1
        client.get_price_to_win.assert_awaited_once_with("MLA1")
        client.get_catalog_product.assert_awaited_once_with("MLA65558836")
        breaker.record_blocked.assert_called_once()

    def test_an_open_breaker_skips_the_list_call_entirely(self) -> None:
        client = _client()
        rows, _ = _refresh(client, allows=False)

        client.get_catalog_competition.assert_not_awaited()
        assert rows[0].source == SOURCE_PRICE_TO_WIN

    def test_after_the_first_block_the_rest_of_the_batch_skips_the_list(self) -> None:
        client = _client()
        rows, _ = _refresh(client, mlas=("MLA1", "MLA2"))

        assert client.get_catalog_competition.await_count == 1
        assert [r.source for r in rows] == [SOURCE_PRICE_TO_WIN, SOURCE_PRICE_TO_WIN]

    def test_a_fresh_stored_price_to_win_saves_the_call(self) -> None:
        client = _client()
        rows, _ = _refresh(client, allows=False, stored=PTW)

        client.get_price_to_win.assert_not_awaited()
        assert rows[0].ptw_status == "competing"

    def test_not_listed_is_a_good_answer_with_no_winner(self) -> None:
        """Real data: `not_listed` (item_not_opted_in) comes from paused/closed catalog listings
        and some active ones; it means "not competing now", not "not a catalog listing"."""
        ptw = {**PTW, "status": "not_listed", "catalog_product_id": None, "winner": None, "price_to_win": None}
        client = _client(ptw=ptw)
        rows, _ = _refresh(client, allows=False)

        assert rows[0].fetch_status == "ok"
        assert rows[0].ptw_status == "not_listed"
        assert rows[0].competitors == []
        assert rows[0].price_to_win_ars is None
        client.get_catalog_product.assert_not_awaited()

    def test_competing_without_catalog_product_is_an_error(self) -> None:
        rows, _ = _refresh(_client(ptw={**PTW, "catalog_product_id": None}), allows=False)
        assert rows[0].fetch_status == "error"

    def test_no_price_to_win_is_an_error_row(self) -> None:
        client = _client(ptw=None)
        rows, _ = _refresh(client, allows=False)

        assert rows[0].fetch_status == "error"
        assert rows[0].source == SOURCE_PRICE_TO_WIN
        assert rows[0].competitors == []

    def test_without_the_product_the_winner_has_no_seller(self) -> None:
        client = _client(product=None)
        rows, _ = _refresh(client, allows=False)

        assert rows[0].competitors[0]["item_id"] == "MLA2866677164"
        assert rows[0].competitors[0]["seller_id"] is None


class TestUsdPriceToWin:
    def test_a_usd_price_to_win_is_converted_at_the_usd_rate(self) -> None:
        ptw = {
            **PTW,
            "currency_id": "USD",
            "price_to_win": 100,
            "winner": {**PTW["winner"], "currency_id": "USD", "price": 90},
        }
        product = {**PRODUCT, "buy_box_winner": {**PRODUCT["buy_box_winner"], "currency_id": "USD", "price": 90}}
        rows, _ = _refresh(_client(ptw=ptw, product=product), allows=False, tc_usd=1500.0)

        assert float(rows[0].price_to_win) == 100
        assert float(rows[0].price_to_win_ars) == 150000.0
        assert rows[0].competitors[0]["price_ars"] == 135000.0

    def test_a_usd_price_to_win_without_a_rate_has_no_ars_value(self) -> None:
        """Never compared as if it were pesos: no rate, no threshold (C2 inert)."""
        ptw = {**PTW, "currency_id": "USD", "price_to_win": 100}
        rows, _ = _refresh(_client(ptw=ptw), allows=False, tc_usd=None)
        assert rows[0].price_to_win_ars is None


class TestSameMlaTwice:
    def test_two_base_rows_for_one_mla_get_distinct_instants(self) -> None:
        rows, _ = _refresh(_client(), allows=False, mlas=("MLA1", "MLA1"))
        assert rows[0].fecha_consulta != rows[1].fecha_consulta


class TestCallCount:
    def test_list_then_base_costs_three_calls(self) -> None:
        rows, _ = _refresh(_client())
        assert rows[0].ml_calls == 3

    def test_base_with_a_stored_price_to_win_costs_one_call(self) -> None:
        rows, _ = _refresh(_client(), allows=False, stored=PTW)
        assert rows[0].ml_calls == 1

    def test_full_list_costs_one_call(self) -> None:
        rows, _ = _refresh(_client(items={"status": "ok", "payload": {"competitors": []}}))
        assert rows[0].ml_calls == 1


class TestSwitchBack:
    def test_when_ml_answers_the_list_again_it_is_used_and_no_base_call_is_made(self) -> None:
        client = _client(items={"status": "ok", "payload": {"competitors": []}})
        rows, breaker = _refresh(client)

        assert rows[0].source == SOURCE_ITEMS_API
        client.get_price_to_win.assert_not_awaited()
        client.get_catalog_product.assert_not_awaited()
        breaker.record_reachable.assert_called_once()

    def test_a_due_probe_calls_the_list_again(self) -> None:
        client = _client(items={"status": "ok", "payload": {"competitors": []}})
        _refresh(client, allows=True)
        client.get_catalog_competition.assert_awaited_once_with("MLA1")


class TestStoredPriceToWin:
    NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)

    def _db(self, row) -> MagicMock:
        db = MagicMock()
        db.get.return_value = row
        return db

    def _row(self, age: timedelta, status: int = 200) -> MlItemCompetition:
        return MlItemCompetition(item_id="MLA1", raw=PTW, http_status=status, fetched_at=self.NOW - age)

    def test_fresh_row_is_reused(self) -> None:
        assert svc._stored_price_to_win(self._db(self._row(timedelta(minutes=29))), "MLA1", self.NOW) == PTW

    def test_a_23h_old_row_is_not_reused(self) -> None:
        """Reusing it would make a snapshot that C2 trusts for 24h more (~47h-old data)."""
        assert svc._stored_price_to_win(self._db(self._row(timedelta(hours=23))), "MLA1", self.NOW) is None

    def test_failed_fetch_is_not(self) -> None:
        assert svc._stored_price_to_win(self._db(self._row(timedelta(hours=1), 500)), "MLA1", self.NOW) is None

    def test_a_body_without_status_is_not(self) -> None:
        row = MlItemCompetition(item_id="MLA1", raw={"message": "x"}, http_status=200, fetched_at=self.NOW)
        assert svc._stored_price_to_win(self._db(row), "MLA1", self.NOW) is None

    def test_base_rows_ask_no_seller_reputation(self) -> None:
        base = SimpleNamespace(fetch_status="ok", source=SOURCE_PRICE_TO_WIN, competitors=[{"seller_id": "777"}])
        full = SimpleNamespace(fetch_status="ok", source=SOURCE_ITEMS_API, competitors=[{"seller_id": "5"}])
        assert svc._collect_unique_seller_ids([base, full]) == ["5"]

    def test_missing_row_is_not(self) -> None:
        assert svc._stored_price_to_win(self._db(None), "MLA1", self.NOW) is None


def _base(status="competing", ptw_ars=1000.0, winner_seller="777", winner_item="MLA9"):
    return SimpleNamespace(
        source=SOURCE_PRICE_TO_WIN,
        ptw_status=status,
        price_to_win_ars=Decimal(str(ptw_ars)) if ptw_ars is not None else None,
        competitors=[{"item_id": winner_item, "seller_id": winner_seller, "is_winner": True}],
    )


class TestC2FromBase:
    def test_competing_gives_the_price_to_win(self) -> None:
        c2 = c2_desde_base(_base(), sellers_excluidos=[])
        assert c2.umbral == 1000.0
        assert c2.ya_ganamos is False

    def test_winning_and_sharing_first_place_already_win(self) -> None:
        assert c2_desde_base(_base("winning"), sellers_excluidos=[]).ya_ganamos is True
        assert c2_desde_base(_base("sharing_first_place"), sellers_excluidos=[]).ya_ganamos is True

    def test_an_excluded_winner_seller_makes_c2_inert(self) -> None:
        c2 = c2_desde_base(_base(), sellers_excluidos=["777"])
        assert c2.umbral is None

    def test_an_excluded_winner_item_makes_c2_inert(self) -> None:
        assert c2_desde_base(_base(), sellers_excluidos=["MLA9"]).umbral is None

    def test_an_unknown_winner_seller_with_exclusions_is_inert(self) -> None:
        """Without the winner's seller the exclusion cannot be checked: fail closed."""
        assert c2_desde_base(_base(winner_seller=None), sellers_excluidos=["555"]).umbral is None

    def test_an_unknown_winner_seller_without_exclusions_still_counts(self) -> None:
        assert c2_desde_base(_base(winner_seller=None), sellers_excluidos=[]).umbral == 1000.0

    def test_no_winner_entry_with_exclusions_is_inert(self) -> None:
        """Competing with no winner at all (price_to_win and buy_box both silent): fail closed."""
        row = _base()
        row.competitors = []
        assert c2_desde_base(row, sellers_excluidos=["555"]).umbral is None

    def test_no_winner_entry_without_exclusions_still_counts(self) -> None:
        row = _base()
        row.competitors = []
        assert c2_desde_base(row, sellers_excluidos=[]).umbral == 1000.0

    def test_no_price_to_win_is_inert(self) -> None:
        assert c2_desde_base(_base(ptw_ars=None), sellers_excluidos=[]).umbral is None
