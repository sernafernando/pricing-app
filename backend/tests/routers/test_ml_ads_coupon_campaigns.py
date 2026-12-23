"""ml-coupon-campaigns S1/S8: `GET /api/ml-ads/cupones/campanias` (the per-campaign cross-check, read with the router's
`ml_metricas.ver_ganancia`) and `POST /api/ml-ads/cupones/asignaciones` (a manual pick, with the aportes permission
`ml_metricas.gestionar_aportes_ads`; one row per pick: who and when). Invented data (seeded as in the report tests)."""

from __future__ import annotations

import pytest

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_coupon_campaign import MlCouponAssignment
from app.models.ml_orders_ops import MlOrderItemOps
from tests.routers.test_ml_publications_links import grant
from tests.services.test_ml_coupon_campaigns_report import seed

BASE = "/api/ml-ads/cupones"
GANANCIA = "ml_metricas.ver_ganancia"
ML_ADS = "ml_ads.ver"  # the ML Ads module permission, checked before ver_ganancia
GESTIONAR = "ml_metricas.gestionar_aportes_ads"
CUPONES = "ml_ads.ver_cupones"  # the coupons screen's own permission (owner 21/12: "tp-link no carga nada")
RANGE = {"desde": "2026-12-01", "hasta": "2026-12-31"}


@pytest.fixture()
def manager(db, rol_admin, admin_auth_headers):
    seed(db)
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR, CUPONES)
    return admin_auth_headers


@pytest.fixture()
def viewer(db, rol_ventas, auth_headers):
    seed(db)
    grant(db, rol_ventas, ML_ADS, GANANCIA, CUPONES)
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
    # The seller: what a coupon aporte of this campaign sends as `advertiser_id`.
    assert new_foll["seller_id"] == 111
    assert (new_foll["our_orders"], new_foll["our_amount"]) == (2, 30000.0)
    assert (new_foll["diff_orders"], new_foll["diff_amount"]) == (-1, 0.0)
    assert body["synced_at"].startswith("2026-12-11T15:00:00")
    assert (new_foll["refunded_orders"], new_foll["refunded_amount"], new_foll["range_cuts_campaign"]) == (
        0,
        0.0,
        False,
    )
    assert body["devueltas_orders"] == 0
    assert [(p["order_id"], p["how"], p["campaign_id"], p["candidates"]) for p in body["pending"]] == [
        (3, "ml_used", 1996224, [1996224, 1996251]),
        (4, "none", None, []),
    ]
    assert (body["por_regla_orders"], body["sin_asignar_orders"]) == (1, 1)


def test_a_line_the_rule_decided_takes_another_candidate_and_the_pick_is_kept(client, manager, db) -> None:
    res = _pick(client, manager, 3, 1996251)

    assert res.status_code == 201
    assert res.json() == {"how": "manual", "campaign_id": 1996251}
    assert _picks(db) == [(3, 1996251)]
    pending = client.get(f"{BASE}/campanias", headers=manager, params=RANGE).json()["pending"]
    assert [p["order_id"] for p in pending] == [4]


def test_a_line_the_rule_decided_refuses_a_campaign_that_does_not_match(client, manager, db) -> None:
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
    grant(db, rol_admin, ML_ADS, GANANCIA, CUPONES, "tplink.solo")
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
    grant(db, rol_admin, ML_ADS, GANANCIA, CUPONES)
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
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR, CUPONES)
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
    grant(db, rol_admin, ML_ADS, GANANCIA, CUPONES, "tplink.solo")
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
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR, CUPONES, "tplink.solo")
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
    grant(db, rol_admin, ML_ADS, GANANCIA, CUPONES, "tplink.solo")
    db.commit()

    body = client.get(BASE, headers=admin_auth_headers, params=RANGE).json()

    assert (body["amount_seller"], body["ventas"], body["unidades"]) == (15000.0, 1, 1)


def test_everyone_else_gets_every_stores_coupon_lines(client, db, rol_admin, admin_auth_headers) -> None:
    from tests.services.test_ml_coupon_campaigns_ml_mirror import GAUSS_STORE, sale, stores

    stores(db)
    sale(db, 1, [("MLA1", 1, "100000")], "15000", line=("15000", "15000"))
    sale(db, 2, [("MLA9", 2, "160000")], "8000", line=("8000", "8000"), store=GAUSS_STORE)
    grant(db, rol_admin, ML_ADS, GANANCIA, CUPONES)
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
    grant(db, rol_admin, ML_ADS, GANANCIA, GESTIONAR, CUPONES, "tplink.solo")
    db.commit()

    no_store = {"order_id": 2, "detail_index": -1, "item_index": 0, "campaign_id": 7001}
    assert client.post(f"{BASE}/asignaciones", headers=admin_auth_headers, json=no_store).status_code == 422
    tp = {**no_store, "campaign_id": 1996291}
    assert client.post(f"{BASE}/asignaciones", headers=admin_auth_headers, json=tp).status_code == 201


# ── The coupons screen's own permission (owner 21/12: "tp-link no carga nada") ─────────────


def _tp_and_gauss(db) -> None:
    from tests.services.test_ml_coupon_campaigns_ml_mirror import GAUSS_STORE, campaign, sale, stores

    stores(db)
    campaign(db, 1996251, "15", "1", "30000")
    campaign(db, 9001, "5", "20000", "8000", tienda="Gauss")
    sale(db, 1, [("MLA1", 1, "100000")], "15000", line=("15000", "15000"))
    sale(db, 2, [("MLA9", 1, "160000")], "8000", line=("8000", "8000"), store=GAUSS_STORE)


def test_a_tp_link_user_with_only_the_coupons_permission_sees_its_stores_coupons(
    client, db, rol_admin, admin_auth_headers
) -> None:
    # The TP-Link role has neither ml_ads.ver nor ver_ganancia: the coupons permission alone opens both reads.
    _tp_and_gauss(db)
    grant(db, rol_admin, CUPONES, "tplink.solo")
    db.commit()

    lines = client.get(BASE, headers=admin_auth_headers, params=RANGE)
    campaigns = client.get(f"{BASE}/campanias", headers=admin_auth_headers, params=RANGE)

    assert (lines.status_code, campaigns.status_code) == (200, 200)
    assert (lines.json()["amount_seller"], lines.json()["ventas"]) == (15000.0, 1)
    [row] = campaigns.json()["campaigns"]
    assert (row["campaign_id"], row["our_orders"], row["our_amount"]) == (1996251, 1, 15000.0)


def test_a_tp_link_user_gets_no_aportes_nor_net(client, db, rol_admin, admin_auth_headers) -> None:
    # No costs or margins of ours: what the brands' aportes cover and the net they leave stay out of its answer.
    _tp_and_gauss(db)
    grant(db, rol_admin, CUPONES, "tplink.solo")
    db.commit()

    [row] = client.get(f"{BASE}/campanias", headers=admin_auth_headers, params=RANGE).json()["campaigns"]

    assert (row["aportes"], row["net_amount"]) == (None, None)


def test_everyone_else_keeps_aportes_and_net(client, db, rol_admin, admin_auth_headers) -> None:
    _tp_and_gauss(db)
    grant(db, rol_admin, ML_ADS, GANANCIA, CUPONES)
    db.commit()

    rows = client.get(f"{BASE}/campanias", headers=admin_auth_headers, params=RANGE).json()["campaigns"]

    assert all(isinstance(r["aportes"], float) and isinstance(r["net_amount"], float) for r in rows)


def test_without_the_coupons_permission_the_coupon_reads_are_403(client, db, rol_admin, admin_auth_headers) -> None:
    _tp_and_gauss(db)
    grant(db, rol_admin, ML_ADS, GANANCIA)
    db.commit()

    for path in (BASE, f"{BASE}/campanias"):
        res = client.get(path, headers=admin_auth_headers, params=RANGE)
        assert res.status_code == 403
        assert CUPONES in res.json()["error"]["message"]


@pytest.mark.parametrize(
    "extra",
    [(), (ML_ADS,), (GANANCIA,)],
    ids=["coupons-only", "with-ml-ads", "with-ver-ganancia"],
)
def test_the_coupons_permission_without_the_store_lock_needs_all_of_ml_ads(
    client, db, rol_admin, admin_auth_headers, extra
) -> None:
    # Fail closed: tplink.solo is granted per user, not with the TP-Link role. A user with the coupons permission but
    # neither the TP-Link lock nor ML Ads with ver_ganancia would read every store's coupons, aportes and net: 403.
    _tp_and_gauss(db)
    grant(db, rol_admin, CUPONES, *extra)
    db.commit()

    for path in (BASE, f"{BASE}/campanias"):
        res = client.get(path, headers=admin_auth_headers, params=RANGE)
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"


@pytest.mark.parametrize(
    ("method", "path", "params"),
    [
        ("get", "/api/ml-ads/display", {"date_from": "2026-12-01", "date_to": "2026-12-31"}),
        ("get", "/api/ml-ads/campaigns", {"date_from": "2026-12-01", "date_to": "2026-12-31"}),
        ("get", "/api/ml-ads/by-mla", {"date_from": "2026-12-01", "date_to": "2026-12-31"}),
    ],
)
def test_the_coupons_permission_opens_nothing_else_of_ml_ads(
    client, db, rol_admin, admin_auth_headers, method, path, params
) -> None:
    grant(db, rol_admin, CUPONES, "tplink.solo")
    db.commit()

    assert getattr(client, method)(path, headers=admin_auth_headers, params=params).status_code == 403


def test_the_coupons_permission_cannot_pick_a_campaign(client, db, rol_admin, admin_auth_headers) -> None:
    _tp_and_gauss(db)
    grant(db, rol_admin, CUPONES)
    db.commit()

    assert _pick(client, admin_auth_headers, 1, 1996251).status_code == 403


# ── Detail of "Cupón pagado por ML" (owner 22/12: "cómo hacemos para identificarlo llegado el caso?") ─────────────

DETALLE = f"{BASE}/pagados-ml"


def _paid_by_ml(db) -> None:
    """ML-funded coupon sales: 1 and 3 of TP-Link, 2 of Gauss, 4 with a publication we do not know, 5 with items of both
    stores; 6 is a coupon of ours."""
    from tests.services.test_ml_coupon_campaigns_ml_mirror import GAUSS_STORE, sale, stores

    stores(db)
    ml = ("0", "5000")
    sale(db, 1, [("MLA1", 2, "100000")], None, line=ml)
    sale(db, 2, [("MLA9", 1, "160000")], None, line=ml, store=GAUSS_STORE)
    sale(db, 3, [("MLA1", 1, "100000")], None, line=ml)
    sale(db, 4, [("MLA404", 1, "70000")], None, line=ml)
    sale(db, 5, [("MLA1", 1, "10000"), ("MLA9", 1, "20000")], None, line=ml)
    sale(db, 6, [("MLA1", 1, "100000")], "15000", line=("15000", "15000"))
    db.flush()
    db.query(MercadoLibreItemPublicado).filter_by(mlp_publicationID="MLA404").delete()
    db.query(MlOrderItemOps).filter_by(item_id="MLA9").update({"title": "Router de prueba"})


def test_the_ml_paid_detail_lists_each_stores_sales_and_equals_its_row(
    client, db, rol_admin, admin_auth_headers
) -> None:
    _paid_by_ml(db)
    grant(db, rol_admin, ML_ADS, GANANCIA, CUPONES)
    db.commit()

    def detail(**params) -> dict:
        res = client.get(DETALLE, headers=admin_auth_headers, params={**RANGE, **params})
        assert res.status_code == 200
        return res.json()

    everything = detail()
    assert (everything["total"], [s["order_id"] for s in everything["sales"]]) == (5, [5, 4, 3, 2, 1])
    # The sales with no store come last; the counts and the gross are those of each store's row of the table.
    assert everything["stores"] == [
        {"tienda": "Gauss", "orders": 1, "gross": 160000.0},
        {"tienda": "TP-Link", "orders": 2, "gross": 300000.0},
        {"tienda": None, "orders": 2, "gross": 100000.0},
    ]
    sections = client.get(f"{BASE}/campanias", headers=admin_auth_headers, params=RANGE).json()["sections"]
    rows = {s["tienda"]: r for s in sections for r in s["rows"] if r["kind"] == "pagado_ml"}
    assert {s["tienda"]: (s["orders"], s["gross"]) for s in everything["stores"]} == {
        tienda: (r["orders"], r["gross"]) for tienda, r in rows.items()
    }

    [gauss] = detail(tienda="Gauss")["sales"]
    assert (gauss["order_id"], gauss["tienda"], gauss["gross"], gauss["units"]) == (2, "Gauss", 160000.0, 1)
    assert gauss["sold_at"].startswith("2026-12-06T15:00:00")
    assert gauss["items"] == [{"item_id": "MLA9", "title": "Router de prueba"}]
    unknown = detail(sin_tienda=True)
    assert (unknown["total"], [s["order_id"] for s in unknown["sales"]]) == (2, [5, 4])
    assert [i["item_id"] for i in unknown["sales"][0]["items"]] == ["MLA1", "MLA9"]
    # The stores are always every store's, so a filter never hides the others.
    assert unknown["stores"] == everything["stores"]


def test_the_ml_paid_detail_is_paginated(client, db, rol_admin, admin_auth_headers) -> None:
    _paid_by_ml(db)
    grant(db, rol_admin, ML_ADS, GANANCIA, CUPONES)
    db.commit()

    def page(number: int) -> dict:
        params = {**RANGE, "page": number, "page_size": 2}
        return client.get(DETALLE, headers=admin_auth_headers, params=params).json()

    assert [[s["order_id"] for s in page(n)["sales"]] for n in (1, 2, 3, 4)] == [[5, 4], [3, 2], [1], []]
    assert (page(3)["total"], page(3)["page"], page(3)["page_size"]) == (5, 3, 2)


def test_a_tp_link_only_user_gets_only_its_stores_ml_paid_sales(client, db, rol_admin, admin_auth_headers) -> None:
    _paid_by_ml(db)
    grant(db, rol_admin, CUPONES, "tplink.solo")
    db.commit()

    for asked in ({}, {"tienda": "Gauss"}, {"sin_tienda": True}):
        body = client.get(DETALLE, headers=admin_auth_headers, params={**RANGE, **asked}).json()
        assert [s["order_id"] for s in body["sales"]] == [3, 1]
        assert body["stores"] == [{"tienda": "TP-Link", "orders": 2, "gross": 300000.0}]


def test_the_ml_paid_detail_has_the_permissions_and_limits_of_the_campaigns_table(
    client, db, rol_admin, admin_auth_headers
) -> None:
    _paid_by_ml(db)
    db.commit()
    assert client.get(DETALLE, headers=admin_auth_headers, params=RANGE).status_code == 403
    grant(db, rol_admin, CUPONES)  # no store lock: every store needs all of ML Ads
    db.commit()
    assert client.get(DETALLE, headers=admin_auth_headers, params=RANGE).status_code == 403
    grant(db, rol_admin, ML_ADS, GANANCIA)
    db.commit()
    for wrong in (
        {"desde": "2026-12-31", "hasta": "2026-12-01"},
        {"desde": "2025-01-01", "hasta": "2026-12-31"},
        {**RANGE, "page_size": 101},
        {**RANGE, "page": 0},
    ):
        assert client.get(DETALLE, headers=admin_auth_headers, params=wrong).status_code == 422
