"""
POST /api/promociones/catalogo-competencia/side-panel (owner L54/L55): the catalog sellers list the side panel read
from ML's `/p/{cpid}/s` page, sent by the Pricing tab, stored as `ml_catalog_competition` snapshots with
`source='side_panel'` -- one per publication of ours in that catalog -- so opening the list enriches the BASE data.

The endpoint never calls ML; `promos.escribir` gates it (the list decides C2 / Auto-aplicación), and the body is
bounded and validated (422, nothing stored); a list far from ML's base winner is rejected (409, base kept).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException, status
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.deps import get_current_user
from app.core.database import get_db
from app.main import app
from app.models.ml_catalog_competition import MLCatalogCompetition
from app.models.ml_publications import MlItem
from app.models.usuario import Usuario

URL = "/api/promociones/catalogo-competencia/side-panel"
CPID = "MLA61813247"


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


@pytest.fixture()
def catalog(db) -> None:
    """Two catalog publications of ours in CPID, plus ones that must not get a snapshot."""
    for item_id, cpid, catalog_listing, item_status in (
        ("MLA1000000001", CPID, True, "active"),
        ("MLA1000000002", CPID, True, "active"),
        ("MLA1000000003", CPID, False, "active"),  # the same product, not a catalog listing
        ("MLA1000000004", CPID, True, "closed"),  # no longer selling
        ("MLA1000000005", "MLA99999999", True, "active"),  # another catalog
    ):
        db.add(MlItem(item_id=item_id, catalog_product_id=cpid, catalog_listing=catalog_listing, status=item_status))
    db.commit()


def _competitor(item_id: str, price: float, **fields) -> dict:
    return {
        "item_id": item_id,
        "seller_nickname": f"VENDEDOR_{item_id[-3:]}",
        "price": price,
        "currency_id": "ARS",
        "listing_type_id": "gold_special",
        "installments": 0,
        "shipping_free": True,
        **fields,
    }


BODY = {
    "catalog_product_id": CPID,
    "competitors": [
        _competitor("MLA2000000001", 95000),
        _competitor("MLA1000000001", 100000),
        _competitor("MLA2000000002", 98000, listing_type_id="gold_pro", installments=6),
        _competitor("MLA1000000002", 101000, shipping_free=False),
        _competitor("MLA2000000003", 120000, is_full=True),
    ],
}


def _rows(db) -> list[MLCatalogCompetition]:
    db.expire_all()
    return list(db.execute(select(MLCatalogCompetition).order_by(MLCatalogCompetition.mla)).scalars())


def _count(db) -> int:
    db.expire_all()
    return db.execute(select(func.count()).select_from(MLCatalogCompetition)).scalar_one()


def _post(client, body, allowed=True):
    with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(allowed)):
        return client.post(URL, json=body)


class TestAccess:
    def test_needs_promos_escribir_and_stores_nothing(self, client, db, catalog) -> None:
        # The list decides C2 / Auto-aplicación (real prices), so storing it is a write.
        fake = _FakePermisosService(allowed=False)
        with patch("app.routers.ml_promotions.PermisosService", return_value=fake):
            response = client.post(URL, json=BODY)
        assert response.status_code == 403
        assert fake.calls == ["promos.escribir"]
        assert _count(db) == 0

    def test_needs_a_session(self, client, db, catalog) -> None:
        app.dependency_overrides[get_current_user] = _unauthenticated
        assert client.post(URL, json=BODY).status_code == 401
        assert _count(db) == 0


class TestSave:
    def test_one_side_panel_snapshot_per_catalog_publication_of_ours(self, client, db, catalog) -> None:
        ml = MagicMock()
        with patch("app.services.ml_catalog_competition_service.ml_webhook_client", ml):
            response = _post(client, BODY)

        assert response.status_code == 200, response.text
        assert response.json() == {
            "catalog_product_id": CPID,
            "mlas": ["MLA1000000001", "MLA1000000002"],
            "competitor_count": 5,
            "c2_eligible": False,  # no ML base row to check it against: stored for display only
        }
        rows = _rows(db)
        assert [row.mla for row in rows] == ["MLA1000000001", "MLA1000000002"]
        for row in rows:
            assert row.source == "side_panel"
            assert row.fetch_status == "ok"
            assert row.catalog_product_id == CPID
            assert row.our_item_id == row.mla
            assert row.competitor_count == 5
            assert [c["item_id"] for c in row.competitors] == [c["item_id"] for c in BODY["competitors"]]
        first = rows[0]
        assert float(first.our_price) == 100000
        assert first.our_bucket_key == "gold_special|0"
        cheaper = first.competitors[0]
        assert cheaper["seller_nickname"] == "VENDEDOR_001"
        assert cheaper["same_bucket"] is True
        assert cheaper["is_cheaper_than_us"] is True
        assert first.competitors[2]["same_bucket"] is False
        assert first.competitors[4]["is_full"] is True
        # The page's list is the data: ML is never asked.
        ml.assert_not_called()
        assert not ml.method_calls

    def test_the_panel_then_reads_the_side_panel_list(self, client, db, catalog) -> None:
        assert _post(client, BODY).status_code == 200
        with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(True)):
            body = client.get("/api/promociones/catalogo-competencia/MLA1000000001").json()
        assert body["fetch_status"] == "ok"
        assert body["source"] == "side_panel"
        assert body["competitor_count"] == 5
        assert [c["item_id"] for c in body["undercutting"]] == ["MLA2000000001"]

    def test_a_catalog_we_do_not_sell_in_stores_nothing(self, client, db, catalog) -> None:
        response = _post(client, {**BODY, "catalog_product_id": "MLA12345678"})
        assert response.status_code == 200
        assert response.json() == {
            "catalog_product_id": "MLA12345678",
            "mlas": [],
            "competitor_count": 5,
            "c2_eligible": False,
        }
        assert _count(db) == 0


class TestValidation:
    @pytest.mark.parametrize(
        "body",
        [
            {**BODY, "catalog_product_id": "MLA61813247/s"},
            {**BODY, "catalog_product_id": "61813247"},
            {**BODY, "competitors": []},
            {**BODY, "competitors": [_competitor(f"MLA3{n:09d}", 1000) for n in range(201)]},
            {**BODY, "competitors": [_competitor("ML-1", 1000)]},
            {**BODY, "competitors": [_competitor("MLA2000000001", -1)]},
            {**BODY, "competitors": [_competitor("MLA2000000001", "barato")]},
            {**BODY, "competitors": [_competitor("MLA2000000001", 1000, currency_id="EUR")]},
            {**BODY, "competitors": [_competitor("MLA2000000001", 1000, seller_nickname="x" * 121)]},
            {**BODY, "competitors": [_competitor("MLA2000000001", 1000, installments=999)]},
            {**BODY, "competitors": [_competitor("MLA2000000001", 1000, cookie="sid=1")]},
            {**BODY, "token": "x"},
        ],
        ids=[
            "cpid-with-path",
            "cpid-without-site",
            "no-competitors",
            "over-200-competitors",
            "bad-item-id",
            "negative-price",
            "text-price",
            "unknown-currency",
            "long-nickname",
            "absurd-installments",
            "unknown-competitor-field",
            "unknown-body-field",
        ],
    )
    def test_an_invalid_body_is_422_and_stores_nothing(self, client, db, catalog, body) -> None:
        response = _post(client, body)
        assert response.status_code == 422, response.text
        assert _count(db) == 0


class TestC2Freshness:
    """Which snapshot C2 and Auto-aplicación decide on (handoffs/catalogo-competencia-c-mapeo.md, rules 1-3): a full
    side-panel list that is ok, newer than the latest base row and younger than 24h wins; otherwise the latest base
    row when fresh; otherwise C2 is inert. A list that cannot place us (our row missing or with no known bucket) gives
    no ranking, so it does not displace the base data."""

    @staticmethod
    def _snapshot(db, source: str, minutes_ago: float, fetch_status: str = "ok") -> MLCatalogCompetition:
        from datetime import UTC, datetime, timedelta

        # A base row carries ML's winner, the reference a side-panel list is checked against.
        winner = [{"item_id": "MLA2000000009", "price": 96000, "price_ars": 96000, "is_winner": True}]
        row = MLCatalogCompetition(
            mla="MLA1000000001",
            fecha_consulta=datetime.now(UTC) - timedelta(minutes=minutes_ago),
            catalog_product_id=CPID,
            fetch_status=fetch_status,
            source=source,
            competitors=winner if source == "price_to_win" else [],
            competitor_count=1 if source == "price_to_win" else 0,
        )
        db.add(row)
        db.commit()
        return row

    @staticmethod
    def _age_capture(db, minutes_ago: float) -> None:
        from datetime import UTC, datetime, timedelta

        for row in db.query(MLCatalogCompetition).filter(MLCatalogCompetition.source == "side_panel"):
            row.fecha_consulta = datetime.now(UTC) - timedelta(minutes=minutes_ago)
        db.commit()

    @staticmethod
    def _c2(db, prefetched: bool):
        from app.services.ml_catalog_competition_service import (
            obtener_snapshot_c2,
            prefetch_catalog_snapshots,
            snapshot_is_fresh,
        )

        db.expire_all()
        db.info.clear()
        if prefetched:
            prefetch_catalog_snapshots(db, ["MLA1000000001"])
        snapshot, left_catalog = obtener_snapshot_c2(db, "MLA1000000001")
        return snapshot, left_catalog, snapshot_is_fresh(snapshot)

    @pytest.mark.parametrize("prefetched", [False, True], ids=["one-by-one", "prefetched"])
    def test_a_list_newer_than_the_base_and_under_24h_wins(self, client, db, catalog, prefetched) -> None:
        from app.services.ml_catalog_competition_service import min_rival_price_ars

        self._snapshot(db, "price_to_win", minutes_ago=60)
        assert _post(client, BODY).status_code == 200

        snapshot, left_catalog, fresh = self._c2(db, prefetched)

        assert left_catalog is False
        assert snapshot.source == "side_panel" and fresh is True
        # The full ranking: the cheapest rival in our tier (Clásica, no installments).
        assert min_rival_price_ars(snapshot, our_item_id="MLA1000000001") == 95000

    @pytest.mark.parametrize("prefetched", [False, True], ids=["one-by-one", "prefetched"])
    def test_a_list_older_than_the_base_is_ignored(self, client, db, catalog, prefetched) -> None:
        assert _post(client, BODY).status_code == 200
        self._age_capture(db, minutes_ago=120)
        base = self._snapshot(db, "price_to_win", minutes_ago=60)

        snapshot, left_catalog, fresh = self._c2(db, prefetched)

        assert left_catalog is False
        assert snapshot.id == base.id and fresh is True

    @pytest.mark.parametrize("prefetched", [False, True], ids=["one-by-one", "prefetched"])
    def test_a_list_24h_old_is_ignored_and_c2_stays_inert(self, client, db, catalog, prefetched) -> None:
        self._snapshot(db, "price_to_win", minutes_ago=25 * 60)
        assert _post(client, BODY).status_code == 200
        self._age_capture(db, minutes_ago=24 * 60 + 1)

        snapshot, left_catalog, fresh = self._c2(db, prefetched)

        # Rule 3: neither the list nor the (older) base is fresh -> C2 inert and a refresh gets enqueued.
        assert left_catalog is False and fresh is False

    @pytest.mark.parametrize("prefetched", [False, True], ids=["one-by-one", "prefetched"])
    def test_a_list_that_cannot_place_us_leaves_the_base(self, client, db, catalog, prefetched) -> None:
        base = self._snapshot(db, "price_to_win", minutes_ago=60)
        competitors = [{k: v for k, v in c.items() if k != "listing_type_id"} for c in BODY["competitors"]]
        assert _post(client, {**BODY, "competitors": competitors}).status_code == 200

        snapshot, _left_catalog, fresh = self._c2(db, prefetched)

        assert snapshot.id == base.id and fresh is True

    @pytest.mark.parametrize("prefetched", [False, True], ids=["one-by-one", "prefetched"])
    def test_a_list_without_us_leaves_the_base(self, client, db, catalog, prefetched) -> None:
        base = self._snapshot(db, "price_to_win", minutes_ago=60)
        competitors = [c for c in BODY["competitors"] if c["item_id"] != "MLA1000000001"]
        assert _post(client, {**BODY, "competitors": competitors}).status_code == 200

        snapshot, _left_catalog, _fresh = self._c2(db, prefetched)

        assert snapshot.id == base.id

    def test_a_listing_ml_says_left_the_catalog_stays_out_after_a_capture(self, client, db, catalog) -> None:
        self._snapshot(db, "items_api", minutes_ago=60, fetch_status="not_catalog")
        assert _post(client, BODY).status_code == 200

        snapshot, left_catalog, _fresh = self._c2(db, prefetched=False)

        assert (snapshot, left_catalog) == (None, True)

    def test_the_panel_shows_the_capture(self, client, db, catalog) -> None:
        self._snapshot(db, "price_to_win", minutes_ago=60)
        assert _post(client, BODY).status_code == 200
        with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(True)):
            body = client.get("/api/promociones/catalogo-competencia/MLA1000000001").json()
        assert body["source"] == "side_panel"


class TestSellerId:
    @pytest.mark.parametrize("seller_id", [123456789, "123456789"], ids=["number", "text"])
    def test_a_seller_id_as_ml_gives_it_or_as_text(self, client, db, catalog, seller_id) -> None:
        competitors = [_competitor("MLA1000000001", 100000, seller_id=seller_id)]
        response = _post(client, {**BODY, "competitors": competitors})
        assert response.status_code == 200, response.text
        assert _rows(db)[0].our_seller_id == "123456789"


def test_a_seller_without_shipping_data_is_stored_as_unknown(client, db, catalog) -> None:
    seller = _competitor("MLA2000000001", 95000)
    del seller["shipping_free"]
    assert _post(client, {**BODY, "competitors": [seller]}).status_code == 200
    assert _rows(db)[0].competitors[0]["shipping_free"] is None  # no data, not "no free shipping"


def _base(db, winner_price: float, mla: str = "MLA1000000001", minutes_ago: int = 60) -> MLCatalogCompetition:
    """ML's base row (price_to_win) for one of our listings in CPID, whose winner sells at `winner_price`."""
    from datetime import UTC, datetime, timedelta

    row = MLCatalogCompetition(
        mla=mla,
        fecha_consulta=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        catalog_product_id=CPID,
        fetch_status="ok",
        source="price_to_win",
        competitors=[
            {
                "item_id": "MLA2000000009",
                "seller_id": "1",
                "price": winner_price,
                "price_ars": winner_price,
                "currency_id": "ARS",
                "is_winner": True,
            }
        ],
        competitor_count=1,
    )
    db.add(row)
    db.commit()
    return row


class TestMoneyGuards:
    """vpfdiseno review: a list that decides real prices is rejected whole, and nothing is stored, when it cannot be
    the catalog's sellers list."""

    @pytest.mark.parametrize(
        "competitors",
        [
            BODY["competitors"] + [_competitor(CPID, 90000)],
            # probe: a fake MLA99999999 at 90k -- the id of another catalog of ours, not a listing.
            BODY["competitors"] + [_competitor("MLA99999999", 90000)],
            # probe: collapsed sellers -- several rows under one item id.
            BODY["competitors"] + [_competitor("MLA2000000001", 97000)],
            BODY["competitors"] + [_competitor("MLA2000000004", 0)],
        ],
        ids=["catalog-id-as-item", "other-catalog-id-as-item", "duplicate-item-id", "zero-price"],
    )
    def test_an_impossible_list_is_422_and_stores_nothing(self, client, db, catalog, competitors) -> None:
        response = _post(client, {**BODY, "competitors": competitors})
        assert response.status_code == 422, response.text
        assert _count(db) == 0

    @pytest.mark.parametrize("winner_price", [190001, 47000], ids=["base-far-above", "base-far-below"])
    def test_a_list_far_from_the_base_winner_is_rejected_and_the_base_kept(
        self, client, db, catalog, caplog, winner_price
    ) -> None:
        base = _base(db, winner_price)  # the list's cheapest is 95000: more than 50% away

        with caplog.at_level("WARNING"):
            response = _post(client, BODY)

        assert response.status_code == 409, response.text
        assert [row.id for row in _rows(db)] == [base.id]
        assert "side-panel list rejected" in caplog.text and CPID in caplog.text

    # The list's cheapest (95000) exactly 50% under the winner, and just under 50% over it: still within.
    @pytest.mark.parametrize("winner_price", [95000, 190000, 63334], ids=["equal", "exactly-50pct", "just-under-50pct"])
    def test_a_list_close_to_the_base_winner_is_stored(self, client, db, catalog, winner_price) -> None:
        _base(db, winner_price)
        assert _post(client, BODY).status_code == 200
        assert len([row for row in _rows(db) if row.source == "side_panel"]) == 2

    def test_the_latest_base_of_any_of_our_listings_is_the_reference(self, client, db, catalog) -> None:
        _base(db, 95000, mla="MLA1000000001", minutes_ago=600)
        _base(db, 400000, mla="MLA1000000002", minutes_ago=30)
        assert _post(client, BODY).status_code == 409


def test_a_list_with_no_ars_price_cannot_be_checked_against_the_base_and_is_rejected(client, db, catalog) -> None:
    base = _base(db, 95000)
    competitors = [{**c, "currency_id": "USD", "price": 100} for c in BODY["competitors"]]
    assert _post(client, {**BODY, "competitors": competitors}).status_code == 409
    assert [row.id for row in _rows(db)] == [base.id]


def test_a_negative_seller_id_is_422(client, db, catalog) -> None:
    competitors = [_competitor("MLA2000000001", 95000, seller_id=-1)]
    assert _post(client, {**BODY, "competitors": competitors}).status_code == 422
    assert _count(db) == 0


def _c2_snapshot(db, mla: str = "MLA1000000001"):
    from app.services.ml_catalog_competition_service import obtener_snapshot_c2

    db.expire_all()
    db.info.clear()
    return obtener_snapshot_c2(db, mla)[0]


class TestEligibility:
    """vpfdiseno residuals: a side-panel list decides C2 / Auto-aplicación only after it was checked against ML's base
    winner, and the newest attempt of a catalog being rejected puts the base back in charge."""

    @pytest.mark.parametrize("winner", ["no-base-row", "base-without-winner-price"])
    def test_a_list_with_nothing_to_check_against_is_stored_for_display_only(self, client, db, catalog, winner) -> None:
        if winner == "base-without-winner-price":
            base = _base(db, 95000)
            base.competitors = [{"item_id": "MLA2000000009", "price": 95000, "is_winner": True}]
            db.commit()

        response = _post(client, BODY)

        assert response.status_code == 200 and response.json()["c2_eligible"] is False
        captures = [row for row in _rows(db) if row.source == "side_panel"]
        assert len(captures) == 2 and all(row.c2_eligible is False for row in captures)
        snapshot = _c2_snapshot(db)
        assert snapshot is None or snapshot.source == "price_to_win"
        with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(True)):
            assert client.get("/api/promociones/catalogo-competencia/MLA1000000001").json()["source"] == "side_panel"

    def test_a_checked_list_is_eligible_and_wins(self, client, db, catalog) -> None:
        _base(db, 96000)
        response = _post(client, BODY)
        assert response.json()["c2_eligible"] is True
        assert _c2_snapshot(db).source == "side_panel"

    def test_a_rejected_attempt_puts_the_base_back_for_older_lists(self, client, db, catalog, caplog) -> None:
        base = _base(db, 96000)
        assert _post(client, BODY).json()["c2_eligible"] is True
        far = [{**c, "price": c["price"] * 3} for c in BODY["competitors"]]

        with caplog.at_level("WARNING"):
            response = _post(client, {**BODY, "competitors": far})

        assert response.status_code == 409
        assert all(row.c2_eligible is False for row in _rows(db) if row.source == "side_panel")
        for mla in ("MLA1000000001", "MLA1000000002"):
            assert _c2_snapshot(db, mla) is None or _c2_snapshot(db, mla).id == base.id
        assert _c2_snapshot(db).id == base.id

    def test_a_later_checked_list_is_eligible_again(self, client, db, catalog) -> None:
        _base(db, 96000)
        assert _post(client, BODY).status_code == 200
        assert (
            _post(
                client, {**BODY, "competitors": [{**c, "price": c["price"] * 3} for c in BODY["competitors"]]}
            ).status_code
            == 409
        )

        assert _post(client, BODY).json()["c2_eligible"] is True

        assert _c2_snapshot(db).source == "side_panel"

    def test_a_rejection_in_another_catalog_does_not_touch_this_one(self, client, db, catalog) -> None:
        _base(db, 96000)
        assert _post(client, BODY).status_code == 200
        db.add(MlItem(item_id="MLA1000000009", catalog_product_id="MLA77777777", catalog_listing=True, status="active"))
        db.commit()
        _base(db, 96000, mla="MLA1000000009")
        other = {"catalog_product_id": "MLA77777777", "competitors": [_competitor("MLA1000000009", 900000)]}
        assert _post(client, other).status_code == 409

        assert _c2_snapshot(db).source == "side_panel"


def _side_panel_row(db, mla: str, *, cpid: str | None = CPID, eligible: bool = True) -> MLCatalogCompetition:
    """An earlier side-panel list of `mla` that was eligible for C2."""
    from datetime import UTC, datetime, timedelta

    row = MLCatalogCompetition(
        mla=mla,
        fecha_consulta=datetime.now(UTC) - timedelta(minutes=10),
        catalog_product_id=cpid,
        fetch_status="ok",
        source="side_panel",
        competitors=[],
        competitor_count=0,
        c2_eligible=eligible,
    )
    db.add(row)
    db.commit()
    return row


def _eligibility(db) -> dict:
    db.expire_all()
    return {row.id: row.c2_eligible for row in db.query(MLCatalogCompetition).filter_by(source="side_panel")}


FAR = {**BODY, "competitors": [{**c, "price": c["price"] * 3} for c in BODY["competitors"]]}


class TestRejectionsReachTheWholeCatalog:
    """vpfdiseno r3 notes (a) and (c): any rejection of a catalog's newest list -- 409 or 422 -- makes every earlier
    side-panel list of that catalog ineligible, for all of its listings (paused or closed included)."""

    def test_a_409_marks_paused_and_closed_listings_too(self, client, db, catalog) -> None:
        db.add(MlItem(item_id="MLA1000000006", catalog_product_id=CPID, catalog_listing=True, status="paused"))
        db.commit()
        _base(db, 96000)
        paused = _side_panel_row(db, "MLA1000000006")
        closed_without_cpid = _side_panel_row(db, "MLA1000000004", cpid=None)

        assert _post(client, FAR).status_code == 409

        assert _eligibility(db)[paused.id] is False
        assert _eligibility(db)[closed_without_cpid.id] is False

    @pytest.mark.parametrize(
        "competitors",
        [
            BODY["competitors"] + [_competitor("MLA2000000001", 97000)],  # schema: a listing twice
            BODY["competitors"] + [_competitor("MLA2000000004", 0)],  # schema: price <= 0
            BODY["competitors"] + [_competitor("MLA99999999", 90000)],  # service: another catalog's id
        ],
        ids=["duplicate", "zero-price", "catalog-id-as-seller"],
    )
    def test_a_422_marks_earlier_lists_of_the_catalog(self, client, db, catalog, competitors) -> None:
        db.add(MlItem(item_id="MLA1000000006", catalog_product_id=CPID, catalog_listing=True, status="paused"))
        db.commit()
        earlier = [_side_panel_row(db, "MLA1000000001"), _side_panel_row(db, "MLA1000000006")]

        assert _post(client, {**BODY, "competitors": competitors}).status_code == 422

        assert [_eligibility(db)[row.id] for row in earlier] == [False, False]
        _base(db, 96000)
        assert _c2_snapshot(db).source == "price_to_win"

    @pytest.mark.parametrize(
        "body",
        [
            {**BODY, "catalog_product_id": "MLA61813247/s"},  # not a catalog id: no catalog to mark
            {**BODY, "catalog_product_id": "MLA99999999", "competitors": [_competitor("MLA2000000001", 0)]},
        ],
        ids=["bad-catalog-id", "another-catalog"],
    )
    def test_a_422_leaves_other_catalogs_alone(self, client, db, catalog, body) -> None:
        mine = _side_panel_row(db, "MLA1000000001")
        assert _post(client, body).status_code == 422
        assert _eligibility(db)[mine.id] is True

    def test_without_promos_escribir_nothing_is_marked(self, client, db, catalog) -> None:
        mine = _side_panel_row(db, "MLA1000000001")
        bad = {**BODY, "competitors": BODY["competitors"] + [_competitor("MLA2000000001", 97000)]}
        assert _post(client, bad, allowed=False).status_code == 403
        assert _eligibility(db)[mine.id] is True


class TestPanelSeesEligibility:
    """vpfdiseno r3 note (b): the read endpoint says whether the side-panel list shown may decide C2."""

    @pytest.mark.parametrize("eligible", [True, False])
    def test_a_side_panel_snapshot_carries_c2_eligible(self, client, db, catalog, eligible) -> None:
        _side_panel_row(db, "MLA1000000001", eligible=eligible)
        with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(True)):
            body = client.get("/api/promociones/catalogo-competencia/MLA1000000001").json()
        assert body["source"] == "side_panel" and body["c2_eligible"] is eligible

    def test_a_side_panel_row_never_marked_reads_as_not_eligible(self, client, db, catalog) -> None:
        row = _side_panel_row(db, "MLA1000000001")
        row.c2_eligible = None
        db.commit()
        with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(True)):
            body = client.get("/api/promociones/catalogo-competencia/MLA1000000001").json()
        assert body["c2_eligible"] is False

    def test_an_ml_snapshot_has_no_c2_eligible(self, client, db, catalog) -> None:
        _base(db, 96000)
        with patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(True)):
            body = client.get("/api/promociones/catalogo-competencia/MLA1000000001").json()
        assert body["source"] == "price_to_win" and body["c2_eligible"] is None
