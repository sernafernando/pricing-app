"""ml-coupon-campaigns S1/S8: `GET /api/ml-ads/cupones/campanias` (the per-campaign cross-check, read with the router's
`ml_metricas.ver_ganancia`) and `POST /api/ml-ads/cupones/asignaciones` (a manual pick, with the aportes permission
`ml_metricas.gestionar_aportes_ads`; one row per pick: who and when). Invented data (seeded as in the report tests)."""

from __future__ import annotations

import pytest

from app.models.ml_coupon_campaign import MlCouponAssignment
from tests.routers.test_ml_publications_links import grant
from tests.services.test_ml_coupon_campaigns_report import seed

BASE = "/api/ml-ads/cupones"
ML_ADS = "ml_ads.ver"
GANANCIA = "ml_metricas.ver_ganancia"
ML_ADS = "ml_ads.ver"  # the ML Ads module permission, checked before ver_ganancia
GESTIONAR = "ml_metricas.gestionar_aportes_ads"
RANGE = {"desde": "2026-12-01", "hasta": "2026-12-31"}


@pytest.fixture()
def manager(db, rol_admin, admin_auth_headers):
    seed(db)
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR)
    return admin_auth_headers


@pytest.fixture()
def viewer(db, rol_ventas, auth_headers):
    seed(db)
    grant(db, rol_ventas, ML_ADS, GANANCIA)
    return auth_headers


def _pick(client, headers, order_id: int, campaign_id):
    body = {"order_id": order_id, "detail_index": 0, "item_index": 0, "campaign_id": campaign_id}
    return client.post(f"{BASE}/asignaciones", headers=headers, json=body)


def _picks(db) -> list[tuple]:
    db.expire_all()
    return [(a.order_id, a.campaign_id) for a in db.query(MlCouponAssignment).order_by(MlCouponAssignment.id)]


def test_lists_each_campaign_against_our_sales_and_the_lines_to_pick(client, viewer) -> None:
    res = client.get(f"{BASE}/campanias", headers=viewer, params=RANGE)

    assert res.status_code == 200
    body = res.json()
    new_foll = next(c for c in body["campaigns"] if c["campaign_id"] == 1996251)
    assert (new_foll["ml_used_coupons"], new_foll["ml_consumed"]) == (3, 30000.0)
    assert (new_foll["our_orders"], new_foll["our_amount"]) == (2, 30000.0)
    assert (new_foll["diff_orders"], new_foll["diff_amount"]) == (-1, 0.0)
    assert body["synced_at"].startswith("2026-12-11T15:00:00")
    assert (new_foll["refunded_orders"], new_foll["refunded_amount"], new_foll["range_cuts_campaign"]) == (
        0,
        0.0,
        False,
    )
    assert body["devueltas_orders"] == 0
    assert [(p["order_id"], p["how"], p["candidates"]) for p in body["pending"]] == [
        (3, "ambiguous", [1996224, 1996251]),
        (4, "none", []),
    ]


def test_an_ambiguous_line_takes_one_of_its_candidates_and_the_pick_is_kept(client, manager, db) -> None:
    res = _pick(client, manager, 3, 1996224)

    assert res.status_code == 201
    assert res.json() == {"how": "manual", "campaign_id": 1996224}
    assert _picks(db) == [(3, 1996224)]
    pending = client.get(f"{BASE}/campanias", headers=manager, params=RANGE).json()["pending"]
    assert [p["order_id"] for p in pending] == [4]


def test_an_ambiguous_line_refuses_a_campaign_that_does_not_match(client, manager, db) -> None:
    res = _pick(client, manager, 3, 999)

    assert res.status_code == 422
    assert _picks(db) == []


def test_a_line_with_no_campaign_takes_any_stored_campaign_and_can_go_back(client, manager, db) -> None:
    assert _pick(client, manager, 4, 1996224).status_code == 201
    assert _pick(client, manager, 4, None).json() == {"how": "none", "campaign_id": None}
    assert _picks(db) == [(4, 1996224), (4, None)]
    assert _pick(client, manager, 4, 999).status_code == 422


def test_an_ml_funded_or_unknown_line_cannot_be_picked(client, manager, db) -> None:
    assert _pick(client, manager, 5, 1996251).status_code == 404
    assert _pick(client, manager, 77, 1996251).status_code == 404
    assert _picks(db) == []


def test_picking_needs_the_aportes_permission(client, viewer, db) -> None:
    assert _pick(client, viewer, 3, 1996224).status_code == 403
    assert _picks(db) == []


def test_a_tp_link_only_user_sees_only_tp_link_campaigns(client, db, rol_admin, admin_auth_headers) -> None:
    from tests.services.test_ml_coupon_campaigns_ml_mirror import GAUSS_STORE, campaign, sale, stores

    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    campaign(db, 9001, "5", "20000", "8000", tienda="Gauss")
    sale(db, 1, [("MLA1", 1, "100000")], "15000")
    sale(db, 2, [("MLA9", 1, "160000")], "8000", store=GAUSS_STORE)
    grant(db, rol_admin, ML_ADS, GANANCIA, "tplink.solo")
    db.commit()

    body = client.get(f"{BASE}/campanias", headers=admin_auth_headers, params=RANGE).json()

    assert [(c["campaign_id"], c["tienda"], c["our_orders"]) for c in body["campaigns"]] == [(1996251, "TP-Link", 1)]
    row = body["campaigns"][0]
    assert (row["gross"], row["units"], row["our_amount"], row["roi"]) == (100000.0, 1, 15000.0, 6.67)


def test_everyone_else_sees_every_stores_campaigns(client, db, rol_admin, admin_auth_headers) -> None:
    from tests.services.test_ml_coupon_campaigns_ml_mirror import campaign, stores

    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    campaign(db, 9001, "5", "20000", "8000", tienda="Gauss")
    grant(db, rol_admin, ML_ADS, GANANCIA)
    db.commit()

    body = client.get(f"{BASE}/campanias", headers=admin_auth_headers, params=RANGE).json()

    assert sorted(c["tienda"] for c in body["campaigns"]) == ["Gauss", "TP-Link"]


def test_a_line_built_from_the_coupon_fee_alone_can_be_picked(client, db, rol_admin, admin_auth_headers) -> None:
    """An order whose discounts ML never gave has lines with `detail_index` -1; when they wait for a pick, the pick is
    accepted like any other line's."""
    from tests.services.test_ml_coupon_campaigns_ml_mirror import campaign, sale, stores

    stores(db)
    campaign(db, 1996291, "12", "45000", "24000")
    campaign(db, 1996242, "12", "164889", "24000")
    sale(db, 2, [("MLA2", 1, "200000")], "24000")  # no line: both campaigns match
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR)
    db.commit()

    pending = client.get(f"{BASE}/campanias", headers=admin_auth_headers, params=RANGE).json()["pending"]
    assert [(p["order_id"], p["detail_index"], p["item_index"]) for p in pending] == [(2, -1, 0)]
    body = {"order_id": 2, "detail_index": -1, "item_index": 0, "campaign_id": 1996291}
    res = client.post(f"{BASE}/asignaciones", headers=admin_auth_headers, json=body)
    assert (res.status_code, res.json()) == (201, {"how": "manual", "campaign_id": 1996291})


def test_a_tp_link_only_user_is_refused_when_the_store_has_no_name(
    client, db, rol_admin, admin_auth_headers, monkeypatch
) -> None:
    from app.services.ml_coupon_campaigns import report
    from tests.services.test_ml_coupon_campaigns_ml_mirror import campaign, stores

    stores(db)
    campaign(db, 9001, "5", "20000", "8000", tienda="Gauss")
    grant(db, rol_admin, ML_ADS, GANANCIA, "tplink.solo")
    db.commit()
    monkeypatch.setattr(report, "store_names", lambda _db: {})

    assert client.get(f"{BASE}/campanias", headers=admin_auth_headers, params=RANGE).status_code == 503


def test_a_tp_link_only_user_cannot_pick_another_stores_line(client, db, rol_admin, admin_auth_headers) -> None:
    from tests.services.test_ml_coupon_campaigns_ml_mirror import GAUSS_STORE, campaign, sale, stores

    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    campaign(db, 9001, "5", "20000", "8000", tienda="Gauss")
    sale(db, 2, [("MLA9", 1, "100000")], "7000", store=GAUSS_STORE)  # Gauss, no campaign matches
    sale(db, 3, [("MLA1", 1, "100000")], "7000")  # TP-Link, no campaign matches
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR, "tplink.solo")
    db.commit()

    gauss = {"order_id": 2, "detail_index": -1, "item_index": 0, "campaign_id": 1996251}
    assert client.post(f"{BASE}/asignaciones", headers=admin_auth_headers, json=gauss).status_code == 404
    other_store = {"order_id": 3, "detail_index": -1, "item_index": 0, "campaign_id": 9001}
    assert client.post(f"{BASE}/asignaciones", headers=admin_auth_headers, json=other_store).status_code == 422
    assert _picks(db) == []


def test_a_tp_link_only_user_gets_only_tp_link_coupon_lines(client, db, rol_admin, admin_auth_headers) -> None:
    """`GET /cupones` (the Cupones tab's table) for a TP-Link-only user: only lines of TP-Link's stores."""
    from tests.services.test_ml_coupon_campaigns_ml_mirror import GAUSS_STORE, sale, stores

    stores(db)
    sale(db, 1, [("MLA1", 1, "100000")], "15000", line=("15000", "15000"))
    sale(db, 2, [("MLA9", 2, "160000")], "8000", line=("8000", "8000"), store=GAUSS_STORE)
    grant(db, rol_admin, ML_ADS, GANANCIA, "tplink.solo")
    db.commit()

    body = client.get(BASE, headers=admin_auth_headers, params=RANGE).json()

    assert (body["amount_seller"], body["ventas"], body["unidades"]) == (15000.0, 1, 1)


def test_everyone_else_gets_every_stores_coupon_lines(client, db, rol_admin, admin_auth_headers) -> None:
    from tests.services.test_ml_coupon_campaigns_ml_mirror import GAUSS_STORE, sale, stores

    stores(db)
    sale(db, 1, [("MLA1", 1, "100000")], "15000", line=("15000", "15000"))
    sale(db, 2, [("MLA9", 2, "160000")], "8000", line=("8000", "8000"), store=GAUSS_STORE)
    grant(db, rol_admin, ML_ADS, GANANCIA)
    db.commit()

    body = client.get(BASE, headers=admin_auth_headers, params=RANGE).json()

    assert (body["amount_seller"], body["ventas"], body["unidades"]) == (23000.0, 2, 3)


def test_a_tp_link_only_pick_never_takes_a_campaign_with_no_store(client, db, rol_admin, admin_auth_headers) -> None:
    """A campaign with no known store matches any order, so it can be a candidate of a TP-Link line; a TP-Link-only
    user may still only pick TP-Link's campaigns."""
    from tests.services.test_ml_coupon_campaigns_ml_mirror import campaign, sale, stores

    stores(db)
    campaign(db, 1996291, "12", "45000", "24000")
    campaign(db, 7001, "12", "45000", "24000", tienda=None)
    sale(db, 2, [("MLA2", 1, "200000")], "24000")  # both campaigns match
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR, "tplink.solo")
    db.commit()

    no_store = {"order_id": 2, "detail_index": -1, "item_index": 0, "campaign_id": 7001}
    assert client.post(f"{BASE}/asignaciones", headers=admin_auth_headers, json=no_store).status_code == 422
    tp = {**no_store, "campaign_id": 1996291}
    assert client.post(f"{BASE}/asignaciones", headers=admin_auth_headers, json=tp).status_code == 201
