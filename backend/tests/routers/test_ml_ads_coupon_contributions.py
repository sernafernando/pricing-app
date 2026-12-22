"""ml-coupon-campaigns S3/S8: the Ads aportes accept `channel = "coupon"`.

A coupon aporte names a stored seller coupon campaign (`campaign_id`, the number of its `C-MLA…` id) and its seller as
`advertiser_id`. Its spend is the SELLER-funded coupon cost attributed to that campaign (the one attribution rule), per
Buenos Aires sale day: an ML-funded line or a line still waiting for a pick never counts. Same permission, audit, soft
delete and overlap rule as Product Ads. Invented data (the report tests' seed: NEW FOLL gets 2 x 15000 on 2026-12-06).
"""

# ruff: noqa: F811 -- the imported fixtures are re-named by the tests that use them
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.ml_ads import MlAdsCampaignContribution, MlAdsItemDay
from app.models.ml_coupon_campaign import MlCouponCampaign
from app.models.producto import ProductoERP
from tests.routers.test_ml_ads_contributions_write import (  # noqa: F401 -- fixtures
    ADV,
    CAMP,
    _contribution,
    campaigns,
)
from tests.routers.test_ml_publications_links import grant
from tests.services.test_ml_coupon_campaigns_report import sale, seed

BASE = "/api/ml-ads"
ML_ADS = "ml_ads.ver"
GANANCIA = "ml_metricas.ver_ganancia"
GESTIONAR = "ml_metricas.gestionar_aportes_ads"
CUPONES = "ml_ads.ver_cupones"  # the coupon reads' own permission (their 403 without it)
SELLER, NEW_FOLL, RECOMPRA = 111, 1996251, 1996224


def _coupon(**overrides) -> dict:
    body = {
        "channel": "coupon",
        "advertiser_id": SELLER,
        "campaign_id": NEW_FOLL,
        "kind": "percentage",
        "value": "10",
        "date_from": "2026-12-01",
        "date_to": "2026-12-31",
        "brand": "TP-Link",
        "note": "co-op cupones",
    }
    body.update(overrides)
    return body


@pytest.fixture()
def coupons(db):
    seed(db)
    db.add(ProductoERP(item_id=9001, codigo="COD9001", descripcion="TP-Link", marca="TP-Link"))
    db.flush()


@pytest.fixture()
def manager(db, rol_admin, admin_auth_headers, coupons):
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR, CUPONES)
    return admin_auth_headers


@pytest.fixture()
def viewer(db, rol_ventas, auth_headers, coupons):
    grant(db, rol_ventas, ML_ADS, GANANCIA, CUPONES)
    return auth_headers


def _create(client, headers, **overrides):
    return client.post(f"{BASE}/contributions", headers=headers, json=_coupon(**overrides))


def _rows(db) -> list[MlAdsCampaignContribution]:
    db.expire_all()
    return db.query(MlAdsCampaignContribution).order_by(MlAdsCampaignContribution.id).all()


def _audit(db) -> list[tuple]:
    db.expire_all()
    rows = (
        db.query(Auditoria)
        .filter(
            Auditoria.tipo_accion.in_(
                (TipoAccion.ML_ADS_APORTE_CREADO, TipoAccion.ML_ADS_APORTE_EDITADO, TipoAccion.ML_ADS_APORTE_BORRADO)
            )
        )
        .order_by(Auditoria.id)
    )
    return [(a.tipo_accion, (a.valores_nuevos or a.valores_anteriores)["channel"]) for a in rows]


def _preview(client, headers, **overrides):
    return client.get(f"{BASE}/contributions/preview", headers=headers, params=_coupon(**overrides))


class TestWrite:
    def test_a_coupon_aporte_is_created_edited_and_soft_deleted_with_its_audit(self, client, db, manager) -> None:
        created = _create(client, manager)
        assert created.status_code == 201
        body = created.json()
        assert (body["channel"], body["advertiser_id"], body["campaign_id"]) == ("coupon", SELLER, NEW_FOLL)

        edited = client.put(f"{BASE}/contributions/{body['id']}", headers=manager, json=_coupon(value="20"))
        assert edited.status_code == 200 and edited.json()["value"] == 20.0

        assert client.delete(f"{BASE}/contributions/{body['id']}", headers=manager).status_code == 204
        [row] = _rows(db)
        assert (row.channel, row.value, row.deleted_at is not None) == ("coupon", Decimal("20.00"), True)
        assert _audit(db) == [
            (TipoAccion.ML_ADS_APORTE_CREADO, "coupon"),
            (TipoAccion.ML_ADS_APORTE_EDITADO, "coupon"),
            (TipoAccion.ML_ADS_APORTE_BORRADO, "coupon"),
        ]

    def test_an_unknown_coupon_campaign_is_422(self, client, db, manager) -> None:
        res = _create(client, manager, campaign_id=999)
        assert res.status_code == 422
        assert res.json()["error"]["field"] == "campaign_id"
        assert _rows(db) == []

    def test_an_advertiser_other_than_the_campaigns_seller_is_422(self, client, db, manager) -> None:
        res = _create(client, manager, advertiser_id=222)
        assert res.status_code == 422
        assert res.json()["error"]["field"] == "advertiser_id"
        assert _rows(db) == []

    def test_a_coupon_aporte_names_its_campaign(self, client, db, manager) -> None:
        assert _create(client, manager, campaign_id=None).status_code == 422
        assert _rows(db) == []

    def test_ranges_of_one_campaign_never_overlap(self, client, db, manager) -> None:
        assert _create(client, manager).status_code == 201
        clash = _create(client, manager, date_from="2026-12-31", date_to="2027-01-15")
        assert clash.status_code == 422
        assert clash.json()["error"]["field"] == "date_from"
        assert _create(client, manager, campaign_id=RECOMPRA).status_code == 201
        assert [r.campaign_id for r in _rows(db)] == [NEW_FOLL, RECOMPRA]

    def test_a_viewer_cannot_load_one(self, client, db, viewer) -> None:
        res = _create(client, viewer)
        assert res.status_code == 403
        assert GESTIONAR in res.json()["error"]["message"]
        assert _rows(db) == []


class TestFigures:
    def test_a_percentage_covers_p_percent_of_the_attributed_seller_funded_cost(self, client, manager) -> None:
        # NEW FOLL: orders 1 and 2 (15000 each). Order 5 (ML-funded, also 15 %) never counts, and order 3 (both caps)
        # goes to the oldest campaign, Recompra.
        got = _preview(client, manager).json()
        assert (got["spend"], got["counted"], got["net"]) == (30000.0, 3000.0, 27000.0)
        assert got["data_through"] == "2026-12-06"

    def test_data_through_reads_only_the_life_of_the_seller_campaigns(self, client, manager, monkeypatch) -> None:
        """GGA on A2: the coupon `data_through` must not read the whole payments history."""
        from app.services.ml_ads import contributions

        spans: list = []
        original = contributions.attributed_daily

        def spy(db_, ids, start_day, end_day):
            spans.append((start_day, end_day))
            return original(db_, ids, start_day, end_day)

        monkeypatch.setattr(contributions, "attributed_daily", spy)
        got = _preview(client, manager).json()
        assert got["data_through"] == "2026-12-06"
        assert spans and all(start is not None for start, _ in spans)

    def test_a_refund_difference_amount_is_capped_at_the_attributed_cost(self, client, manager) -> None:
        got = _preview(client, manager, kind="fixed_amount", settlement="refund_difference", value="50000").json()
        assert (got["spend"], got["counted"], got["net"]) == (30000.0, 30000.0, 0.0)

    def test_a_range_without_attributed_sales_spends_nothing(self, client, manager) -> None:
        got = _preview(client, manager, date_from="2026-12-07", date_to="2026-12-31").json()
        assert (got["spend"], got["counted"]) == (0.0, 0.0)

    def test_the_aportes_view_names_the_campaign_and_says_what_it_covers(self, client, manager) -> None:
        assert _create(client, manager).status_code == 201
        got = client.get(
            f"{BASE}/contributions", headers=manager, params={"date_from": "2026-12-01", "date_to": "2026-12-31"}
        ).json()
        [row] = got["contributions"]
        assert (row["channel"], row["campaign_name"], row["covered"]) == ("coupon", "TO NEW FOLL", 3000.0)

    def test_the_coupon_campaigns_list_nets_the_cost_with_its_aportes(self, client, manager) -> None:
        assert _create(client, manager).status_code == 201
        body = client.get(
            f"{BASE}/cupones/campanias", headers=manager, params={"desde": "2026-12-01", "hasta": "2026-12-31"}
        ).json()
        new_foll = next(c for c in body["campaigns"] if c["campaign_id"] == NEW_FOLL)
        recompra = next(c for c in body["campaigns"] if c["campaign_id"] == RECOMPRA)
        assert (new_foll["our_amount"], new_foll["aportes"], new_foll["net_amount"]) == (30000.0, 3000.0, 27000.0)
        assert (recompra["aportes"], recompra["net_amount"]) == (0.0, 30000.0)

    def test_a_coupon_aporte_covers_the_line_the_oldest_campaign_rule_gave_it(self, client, manager) -> None:
        """Owner 21/12: order 3 (both caps) goes to the oldest campaign, Recompra, so Recompra's aporte covers it."""
        got = _preview(client, manager, campaign_id=RECOMPRA).json()
        assert (got["spend"], got["counted"], got["net"]) == (30000.0, 3000.0, 27000.0)

    def test_a_seeded_finished_campaign_takes_an_aporte_like_a_live_one(self, client, db, manager) -> None:
        """Owner 21/12: the October/November campaigns seeded by hand (negative id, `SEED-…`) receive aportes too."""
        db.add(
            MlCouponCampaign(
                campaign_id=-7,
                ml_id="SEED-7",
                seller_id=SELLER,
                name="Octubre 20 %",
                status="finished",
                percentage=Decimal("20"),
                max_discount=Decimal("50000"),
                start_date=datetime(2026, 10, 1, 3, 0, tzinfo=timezone.utc),
                finish_date=datetime(2026, 11, 1, 2, 59, 59, tzinfo=timezone.utc),
                synced_at=datetime(2026, 11, 1, 3, 0, tzinfo=timezone.utc),
            )
        )
        sale(db, 70, "100000", "20000", approved_at=datetime(2026, 10, 10, 15, 0, tzinfo=timezone.utc))
        db.commit()
        october = {"campaign_id": -7, "date_from": "2026-10-01", "date_to": "2026-10-31"}

        got = _preview(client, manager, **october).json()
        assert (got["spend"], got["counted"]) == (20000.0, 2000.0)
        assert _create(client, manager, **october).status_code == 201
        assert [r.campaign_id for r in _rows(db)] == [-7]


class TestProductAdsUnchanged:
    def test_a_product_ads_aporte_is_still_created_and_previewed_on_its_item_rows(
        self, client, db, manager, campaigns
    ) -> None:
        db.add(
            MlAdsItemDay(
                advertiser_id=ADV,
                ad_group_id=CAMP,
                item_id="MLA1",
                day=date(2026, 10, 5),
                campaign_id=CAMP,
                cost=Decimal("1000"),
                raw={},
            )
        )
        db.flush()
        got = client.get(f"{BASE}/contributions/preview", headers=manager, params=_contribution()).json()
        assert (got["spend"], got["counted"]) == (1000.0, 300.0)
        created = client.post(f"{BASE}/contributions", headers=manager, json=_contribution())
        assert created.status_code == 201
        assert (created.json()["channel"], created.json()["campaign_id"]) == ("product_ads", CAMP)
