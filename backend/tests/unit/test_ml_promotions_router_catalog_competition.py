"""
Unit tests for the catalog-competition endpoints on the ml_promotions
router (promos-catalog-prices-and-official-store, slice C2).

  GET  /api/promociones/catalogo-competencia/{mla_id}            -> CatalogCompetitionSnapshot
  POST /api/promociones/catalogo-competencia/{mla_id}/refresh    -> CatalogCompetitionSnapshot

Spec coverage:
  C2.1 — refresh is scoped to exactly one MLA, calls the shared writer
         with a single-element list.
  C2.3 — fetch_status='not_catalog' -> panel-visible "no aplica" state,
         not hidden, not an error.
  C2.4/C2.5 — never-fetched -> 200 with fetch_status='never', NEVER 404,
         and the read endpoint makes no fetch (no auto-fetch on open).
  C2.6 — only same-bucket AND strictly-cheaper competitors are returned
         in `undercutting`.
  same_bucket — all same-bucket competitors (any price), cheapest-first;
         undercutting remains the cheaper-only list.
  Permissions: promos.ver gates both the read and the catalog refresh
  (refresh is a snapshot pull, not a promo write).
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException, status
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.core.database import get_db
from app.main import app
from app.models.ml_catalog_competition import MLCatalogCompetition
from app.models.usuario import Usuario


def _fake_user() -> Usuario:
    user = Usuario()
    user.id = 1
    user.username = "tester"
    return user


class _FakePermisosService:
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed
        self.calls: list[str] = []

    def tiene_permiso(self, usuario, codigo: str) -> bool:
        self.calls.append(codigo)
        return self.allowed


def _unauthenticated() -> Usuario:
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No autenticado")


@pytest.fixture()
def client(db) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = _fake_user
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


class TestReadEndpoint:
    def test_never_fetched_returns_200_never_not_404(self, client: TestClient, db) -> None:
        fake_service = _FakePermisosService(allowed=True)
        with patch("app.routers.ml_promotions.PermisosService", return_value=fake_service):
            response = client.get("/api/promociones/catalogo-competencia/MLA999999")

        assert response.status_code == 200
        body = response.json()
        assert body["fetch_status"] == "never"
        assert body["undercutting"] == []
        assert "promos.ver" in fake_service.calls

    def test_ok_snapshot_returns_only_cheaper_same_bucket_competitors(self, client: TestClient, db) -> None:
        row = MLCatalogCompetition(
            mla="MLA111",
            fecha_consulta=datetime.now(UTC),
            fetch_status="ok",
            our_item_id="MLA111",
            our_price=1000.0,
            our_currency_id="ARS",
            our_bucket_key="gold_special|0",
            competitors=[
                {
                    "item_id": "CHEAPER",
                    "price": 900.0,
                    "currency_id": "ARS",
                    "price_ars": 900.0,
                    "same_bucket": True,
                    "is_cheaper_than_us": True,
                    "markup": 30.0,
                },
                {
                    "item_id": "PRICIER",
                    "price": 1100.0,
                    "currency_id": "ARS",
                    "price_ars": 1100.0,
                    "same_bucket": True,
                    "is_cheaper_than_us": False,
                    "markup": None,
                },
                {
                    "item_id": "OTHER_BUCKET",
                    "price": 500.0,
                    "currency_id": "ARS",
                    "price_ars": 500.0,
                    "same_bucket": False,
                    "is_cheaper_than_us": True,
                    "markup": None,
                },
            ],
            competitor_count=3,
        )
        db.add(row)
        db.commit()

        fake_service = _FakePermisosService(allowed=True)
        with patch("app.routers.ml_promotions.PermisosService", return_value=fake_service):
            response = client.get("/api/promociones/catalogo-competencia/MLA111")

        assert response.status_code == 200
        body = response.json()
        assert body["fetch_status"] == "ok"
        assert body["competitor_count"] == 3
        assert [c["item_id"] for c in body["undercutting"]] == ["CHEAPER"]
        assert [c["item_id"] for c in body["same_bucket"]] == ["CHEAPER", "PRICIER"]

    def test_not_catalog_returns_visible_state_not_hidden(self, client: TestClient, db) -> None:
        row = MLCatalogCompetition(
            mla="MLA222",
            fecha_consulta=datetime.now(UTC),
            fetch_status="not_catalog",
            competitors=[],
            competitor_count=0,
        )
        db.add(row)
        db.commit()

        fake_service = _FakePermisosService(allowed=True)
        with patch("app.routers.ml_promotions.PermisosService", return_value=fake_service):
            response = client.get("/api/promociones/catalogo-competencia/MLA222")

        assert response.status_code == 200
        assert response.json()["fetch_status"] == "not_catalog"

    def test_error_row_returns_error_state_with_detail(self, client: TestClient, db) -> None:
        row = MLCatalogCompetition(
            mla="MLA333",
            fecha_consulta=datetime.now(UTC),
            fetch_status="error",
            competitors=[],
            competitor_count=0,
            error_detail="HTTP 500",
        )
        db.add(row)
        db.commit()

        fake_service = _FakePermisosService(allowed=True)
        with patch("app.routers.ml_promotions.PermisosService", return_value=fake_service):
            response = client.get("/api/promociones/catalogo-competencia/MLA333")

        assert response.status_code == 200
        body = response.json()
        assert body["fetch_status"] == "error"
        assert body["error_detail"] == "HTTP 500"

    def test_missing_permission_returns_403(self, client: TestClient, db) -> None:
        fake_service = _FakePermisosService(allowed=False)
        with patch("app.routers.ml_promotions.PermisosService", return_value=fake_service):
            response = client.get("/api/promociones/catalogo-competencia/MLA999999")

        assert response.status_code == 403
        assert "promos.ver" in fake_service.calls

    def test_unauthenticated_returns_401(self, client: TestClient) -> None:
        app.dependency_overrides[get_current_user] = _unauthenticated
        response = client.get("/api/promociones/catalogo-competencia/MLA999999")
        assert response.status_code == 401


class TestRefreshEndpoint:
    def test_refresh_calls_shared_writer_with_single_mla(self, client: TestClient, db) -> None:
        fake_service = _FakePermisosService(allowed=True)
        fresh_row = MLCatalogCompetition(
            mla="MLA444",
            fecha_consulta=datetime.now(UTC),
            fetch_status="ok",
            our_item_id="MLA444",
            our_price=1000.0,
            competitors=[],
            competitor_count=0,
        )
        writer = AsyncMock(return_value=[fresh_row])
        with (
            patch("app.routers.ml_promotions.PermisosService", return_value=fake_service),
            patch("app.routers.ml_promotions.refrescar_competencia_catalogo", writer),
        ):
            response = client.post("/api/promociones/catalogo-competencia/MLA444/refresh")

        assert response.status_code == 200
        assert response.json()["fetch_status"] == "ok"
        writer.assert_awaited_once()
        called_db, called_mlas = writer.await_args.args
        assert called_mlas == ["MLA444"]
        assert "promos.ver" in fake_service.calls

    def test_missing_permission_returns_403_no_writer_call(self, client: TestClient, db) -> None:
        fake_service = _FakePermisosService(allowed=False)
        writer = AsyncMock()
        with (
            patch("app.routers.ml_promotions.PermisosService", return_value=fake_service),
            patch("app.routers.ml_promotions.refrescar_competencia_catalogo", writer),
        ):
            response = client.post("/api/promociones/catalogo-competencia/MLA444/refresh")

        assert response.status_code == 403
        writer.assert_not_awaited()

    def test_refresh_requires_promos_ver_not_escribir(self, client: TestClient, db) -> None:
        """Owner decision: catalog refresh is a snapshot pull gated on
        promos.ver (same as GET), not promos.escribir."""

        class _SoloEscribir:
            def tiene_permiso(self, usuario, codigo: str) -> bool:
                return codigo == "promos.escribir"

        writer = AsyncMock()
        with (
            patch("app.routers.ml_promotions.PermisosService", return_value=_SoloEscribir()),
            patch("app.routers.ml_promotions.refrescar_competencia_catalogo", writer),
        ):
            response = client.post("/api/promociones/catalogo-competencia/MLA444/refresh")

        assert response.status_code == 403
        writer.assert_not_awaited()

    def test_unauthenticated_returns_401(self, client: TestClient) -> None:
        app.dependency_overrides[get_current_user] = _unauthenticated
        response = client.post("/api/promociones/catalogo-competencia/MLA444/refresh")
        assert response.status_code == 401


class TestMlBlock:
    """ML blocks the competitor list (403 PolicyAgent): show the last good snapshot and since when."""

    SINCE = "2026-11-23T17:22:42+00:00"

    def _open(self, db) -> None:
        from app.services.ml_publications.settings_store import set_setting

        set_setting(
            "catalog_competition_refresh.ml_block",
            {"since": self.SINCE, "next_probe_at": "2026-11-30T15:00:00+00:00"},
            "test",
            session=db,
        )
        db.commit()

    def _rows(self, db, mla: str, *, with_ok: bool = True) -> None:
        if with_ok:
            db.add(
                MLCatalogCompetition(
                    mla=mla,
                    fecha_consulta=datetime(2026, 11, 22, 21, 0, tzinfo=UTC),
                    fetch_status="ok",
                    our_item_id=mla,
                    our_price=1000.0,
                    competitors=[],
                    competitor_count=3,
                )
            )
        db.add(
            MLCatalogCompetition(
                mla=mla,
                fecha_consulta=datetime(2026, 11, 30, 11, 59, tzinfo=UTC),
                fetch_status="error",
                competitors=[],
                competitor_count=0,
                error_detail="HTTP 403",
            )
        )
        db.commit()

    def _get(self, client: TestClient, mla: str) -> dict:
        with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(allowed=True)):
            response = client.get(f"/api/promociones/catalogo-competencia/{mla}")
        assert response.status_code == 200
        return response.json()

    def test_open_block_serves_the_last_ok_snapshot_with_the_block_date(self, client: TestClient, db) -> None:
        self._open(db)
        self._rows(db, "MLA700")

        body = self._get(client, "MLA700")

        assert body["fetch_status"] == "ok"
        assert body["competitor_count"] == 3
        assert body["fecha_consulta"].startswith("2026-11-22")
        assert body["ml_blocked_since"].startswith("2026-11-23T17:22:42")

    def test_open_block_without_any_ok_snapshot_keeps_the_error_with_the_block_date(
        self, client: TestClient, db
    ) -> None:
        self._open(db)
        self._rows(db, "MLA701", with_ok=False)

        body = self._get(client, "MLA701")

        assert body["fetch_status"] == "error"
        assert body["ml_blocked_since"].startswith("2026-11-23T17:22:42")

    def test_closed_breaker_also_serves_the_last_ok_snapshot_without_a_block_date(self, client: TestClient, db) -> None:
        """Same snapshot as C2 reads (the newest ok one), so the panel and the hay_mejores flag agree."""
        self._rows(db, "MLA702")

        body = self._get(client, "MLA702")

        assert body["fetch_status"] == "ok"
        assert body["fecha_consulta"].startswith("2026-11-22")
        assert body["ml_blocked_since"] is None

    def test_refresh_while_blocked_answers_with_the_last_ok_snapshot(self, client: TestClient, db) -> None:
        self._open(db)
        self._rows(db, "MLA703")
        blocked_row = MLCatalogCompetition(
            mla="MLA703",
            fecha_consulta=datetime(2026, 11, 30, 12, 5, tzinfo=UTC),
            fetch_status="error",
            competitors=[],
            competitor_count=0,
            error_detail="HTTP 403 PA_UNAUTHORIZED_RESULT_FROM_POLICIES",
        )
        with (
            patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(allowed=True)),
            patch("app.routers.ml_promotions.refrescar_competencia_catalogo", AsyncMock(return_value=[blocked_row])),
        ):
            response = client.post("/api/promociones/catalogo-competencia/MLA703/refresh")

        body = response.json()
        assert body["fetch_status"] == "ok"
        assert body["fecha_consulta"].startswith("2026-11-22")
        assert body["ml_blocked_since"].startswith("2026-11-23T17:22:42")


class TestBaseData:
    """Snapshot built from price_to_win + buy-box winner (no ranking): the panel gets the winner
    and the price to win, and no competitor list."""

    def _get(self, client: TestClient, mla: str) -> dict:
        with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(allowed=True)):
            response = client.get(f"/api/promociones/catalogo-competencia/{mla}")
        assert response.status_code == 200
        return response.json()

    def test_base_row_returns_winner_and_price_to_win(self, client: TestClient, db) -> None:
        db.add(
            MLCatalogCompetition(
                mla="MLA1",
                fecha_consulta=datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
                fetch_status="ok",
                source="price_to_win",
                our_item_id="MLA1",
                our_price=2738514,
                our_currency_id="ARS",
                ptw_status="competing",
                price_to_win=1363327,
                price_to_win_ars=1363327,
                competitors=[
                    {
                        "item_id": "MLA2866677164",
                        "seller_id": "777",
                        "price": 1128109.03,
                        "currency_id": "ARS",
                        "price_ars": 1128109.03,
                        "is_winner": True,
                    }
                ],
                competitor_count=1,
            )
        )
        db.commit()

        body = self._get(client, "MLA1")

        assert body["source"] == "price_to_win"
        assert body["ptw_status"] == "competing"
        assert body["price_to_win_ars"] == 1363327
        assert body["winner"]["item_id"] == "MLA2866677164"
        assert body["winner"]["seller_id"] == "777"
        assert body["same_bucket"] == []
        assert body["undercutting"] == []

    def test_full_list_row_has_no_winner_block(self, client: TestClient, db) -> None:
        db.add(
            MLCatalogCompetition(
                mla="MLA2",
                fecha_consulta=datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
                fetch_status="ok",
                our_item_id="MLA2",
                our_price=1000.0,
                competitors=[],
                competitor_count=0,
            )
        )
        db.commit()

        body = self._get(client, "MLA2")

        assert body["source"] == "items_api"
        assert body["winner"] is None
        assert body["ptw_status"] is None
