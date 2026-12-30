"""Coupon campaigns in `GET /api/ml-metricas/board` and its CSV (ml-coupon-campaigns S4, S5b).

Owner (corrected 2026-12-11): "hoy ya los restamos los cupones en cada operación, el problema es los cupones que nos
pagan y esos hay que sumarlos". Total Gauss already has the seller-funded coupon taken off; "Total Gauss c/ SO y cupones" =
Total Gauss + the coupon campaigns' aportes (income: they ADD), its markup from it. Profit figures: present
only with `ml_metricas.ver_ganancia`; `tplink.solo` has its own, over Total TP; "Costos TP" composes (a TP operation's profit is its
TP one, the aporte added to it).

Real data end to end: a seller coupon campaign of 10 %, a sale whose seller-funded coupon it takes and a live 50 %
coupon contribution -> an aporte of 10 on that sale.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.ml_ads import MlAdsCampaignContribution
from app.models.ml_coupon_campaign import MlCouponCampaign
from app.models.ml_order_discounts import MlOrderDiscountLine
from app.models.ml_orders_ops import MlOrderItemOps
from app.models.ml_order_metrics import MlOrderMetrics
from app.models.ml_payments import MlPaymentCharge
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.permiso import Permiso, RolPermisoBase
from app.services.ml_ventas_desglose.iva import CONCEPTO_CUPON_VENDEDOR, descomponer_neto
from tests.integration.test_ml_metricas_board_router import (  # noqa: F401 -- fixtures
    URL,
    _frozen_clock,
    _grant,
    _producto,
    _pub,
    bg_sessions,
)
from app.services.ml_daily_metrics import visibilidad
from tests.integration import test_ml_metricas_board_sell_in_out_router as sell_seed
from tests.integration.test_ml_metricas_board_tplink_solo_router import _all_keys
from tests.services.ml_daily_metrics.seed import Line, seed_sale

_ORDER_IDS = iter(range(2000097000000001, 2000097000100000))
DIA = date(2026, 9, 20)
CAMPAIGN = 1996251
PERIOD = {"date_from": "2026-09-01", "date_to": "2026-09-30"}


def _sale(db, product, mla, tg, costo, *, coupon=None, costo_tp=None, total_tp=None, dia=DIA) -> int:
    """One unit sold for 200, approved on `dia`; `coupon`: its seller-funded coupon, the payment's `coupon_fee` charge
    (what ML bills the seller) and its coupon line."""
    order_id = next(_ORDER_IDS)
    accredited = datetime.combine(dia, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=15)
    seed_sale(db, order_id, accredited, [Line(product, mla, 1, Decimal("200"))], tg=tg, costo=costo)
    if costo_tp is not None:
        metrics = db.get(MlOrderMetrics, order_id)
        metrics.costo_tp, metrics.total_tp, metrics.tp_incompleto = Decimal(costo_tp), Decimal(total_tp), False
    if coupon is not None:
        db.add(
            MlOrderDiscountLine(
                order_id=order_id,
                detail_index=0,
                item_index=0,
                type="coupon",
                item_id=mla,
                quantity=1,
                amount_seller=Decimal(coupon),
                amount_total=Decimal(coupon),
            )
        )
        db.add(
            MlPaymentCharge(
                payment_id=order_id * 10 + 1, name="coupon_fee", type="coupon", amount=Decimal(coupon), refunded=0
            )
        )
    db.flush()
    return order_id


@pytest.fixture()
def cupones(db, rol_admin, admin_user):
    """11 (MLA1, TP store 471846): tg 30 / c 100, Total TP 70 / costo TP 50, a seller coupon of 20 (10 % of 200)
    that campaign 1996251 takes; a 50 % coupon contribution -> aporte 10.
    12 (MLA2, Gauss store): tg 35 / c 100, no coupon."""
    db.add_all(
        [
            MlTiendaOficial(store_id=57997, nombre="Gauss", clave=None, orden=1, activa=True),
            MlTiendaOficial(store_id=471846, nombre="TP-Link", clave="tplink", orden=2, activa=True),
        ]
    )
    _producto(db, 11, "Router AX55", "TP-Link")
    _producto(db, 12, "Switch", "TP-Link")
    db.flush()
    _pub(db, 1, "MLA1", 11, 471846)
    _pub(db, 2, "MLA2", 12, 57997)
    db.add(
        MlCouponCampaign(
            campaign_id=CAMPAIGN,
            ml_id=f"C-MLA{CAMPAIGN}",
            seller_id=999,
            name="TO NEW FOLL",
            status="started",
            percentage=Decimal("10"),
            max_discount=Decimal("30000"),
            start_date=datetime(2026, 9, 1, 3, 0, tzinfo=timezone.utc),
            finish_date=datetime(2026, 10, 1, 2, 59, 59, tzinfo=timezone.utc),
            synced_at=datetime(2026, 9, 30, tzinfo=timezone.utc),
        )
    )
    db.add(
        MlAdsCampaignContribution(
            channel="coupon",
            advertiser_id=999,
            campaign_id=CAMPAIGN,
            kind="percentage",
            value=Decimal("50"),
            date_from=date(2026, 9, 1),
            date_to=date(2026, 9, 30),
            brand="TP-Link",
            created_by_id=admin_user.id,
            updated_by_id=admin_user.id,
        )
    )
    _sale(db, 11, "MLA1", "30", "100", coupon="20", costo_tp="50", total_tp="70")
    _sale(db, 12, "MLA2", "35", "100")
    db.commit()


def _get(client, headers, path="", **params):
    resp = client.get(URL + path, params={**PERIOD, **params}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _by_key(body):
    return {row["key"]: row for row in body["rows"]}


def _csv(client, headers, **params):
    resp = client.get(URL + "/export", params={**PERIOD, **params}, headers=headers)
    assert resp.status_code == 200, resp.text
    header, *lines = list(csv.reader(io.StringIO(resp.text.lstrip("﻿")), delimiter=";"))
    return header, lines


class TestWithTheProfitView:
    @pytest.fixture(autouse=True)
    def _ganancia(self, db, rol_admin, cupones):
        _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
        db.commit()

    def test_the_aporte_adds_to_total_gauss_and_markup(self, client, admin_auth_headers) -> None:
        rows = _by_key(_get(client, admin_auth_headers))

        # S4: income. Total Gauss (already net of the seller coupon) never changes; the aporte is added to it.
        assert rows["11"]["total_gauss"] == 30.0
        assert rows["11"]["cupones"] == {"cupon_aportes": 10.0, "total_gauss": 40.0, "markup_pct": 40.0}

    def test_a_sale_without_coupon_shows_its_total_gauss(self, client, admin_auth_headers) -> None:
        rows = _by_key(_get(client, admin_auth_headers))

        assert rows["12"]["cupones"] == {"cupon_aportes": 0.0, "total_gauss": 35.0, "markup_pct": 35.0}

    def test_the_kpi_strip_sums_them(self, client, admin_auth_headers) -> None:
        kpis = _get(client, admin_auth_headers)["kpis"]

        assert kpis["cupones"] == {
            "cupon_aportes": 10.0,
            "total_gauss": 75.0,
            "markup_pct": 37.5,
            "cupon_costo": 20.0,
            "a_cargo_nuestro": 10.0,
            # Nothing sold in the comparison period.
            "total_gauss_delta_pct": None,
            "markup_delta_pp": None,
        }

    def test_the_change_compares_the_same_figure(self, client, admin_auth_headers, db) -> None:
        _sale(db, 12, "MLA2", "60", "100", dia=DIA - timedelta(days=30))
        db.commit()

        kpis = _get(client, admin_auth_headers)["kpis"]
        # 75 against 60 and 37.5 % against 60 %; without coupons it is 65 against 60.
        assert (kpis["cupones"]["total_gauss_delta_pct"], kpis["cupones"]["markup_delta_pp"]) == (25.0, -22.5)
        assert kpis["total_gauss"]["delta_pct"] == 8.3

    def test_total_tp_adds_the_aportes_of_its_own_sales(self, client, admin_auth_headers, db) -> None:
        # The same coupon on a sale of the Gauss store: its aporte is not Total TP's.
        _sale(db, 12, "MLA2", "35", "100", coupon="20")
        db.commit()

        kpis = _get(client, admin_auth_headers, costos_tp="true")["kpis"]
        assert kpis["cupones"]["cupon_aportes"] == 20.0
        assert (kpis["total_tp"]["value"], kpis["total_tp"]["con_cupones"]) == (70.0, 80.0)

    @pytest.mark.parametrize(
        ("aporte_pct", "aportes", "a_cargo"),
        [(None, 0.0, 20.0), ("50", 10.0, 10.0), ("100", 20.0, None)],
        ids=["nobody pays", "a part is paid", "all is paid"],
    )
    def test_what_the_coupons_leave_on_us_never_changes_the_total(
        self, client, admin_auth_headers, db, aporte_pct, aportes, a_cargo
    ) -> None:
        """Owner 30/12: "si es negativo no aporta...", "claro, tiene que ser así y el total con cupones representar
        eso": the coupon is already off Total Gauss once, so what is left on us is told, never taken off again."""
        contribution = db.query(MlAdsCampaignContribution).one()
        if aporte_pct is None:
            db.delete(contribution)
        else:
            contribution.value = Decimal(aporte_pct)
        db.commit()

        kpis = _get(client, admin_auth_headers)["kpis"]
        card = kpis["cupones"]

        assert (card["cupon_aportes"], card["cupon_costo"], card["a_cargo_nuestro"]) == (aportes, 20.0, a_cargo)
        # The two sales made 65 with the coupon of 20 taken off: 85 without it.
        assert kpis["total_gauss"]["value"] == 65.0
        without_coupons = 85.0
        assert without_coupons - card["cupon_costo"] + card["cupon_aportes"] == card["total_gauss"]
        assert without_coupons - (a_cargo or 0) == card["total_gauss"]

    def test_with_no_coupon_in_the_filtered_sales_nothing_is_on_us(self, client, admin_auth_headers) -> None:
        card = _get(client, admin_auth_headers, q="Switch")["kpis"]["cupones"]

        assert (card["cupon_aportes"], card["cupon_costo"], card["a_cargo_nuestro"]) == (0.0, 0.0, None)

    def test_a_coupon_ml_paid_is_no_cost_of_ours(self, client, admin_auth_headers, db) -> None:
        # ML's part never bills a `coupon_fee`: its other coupon charges are on the payment and are not ours.
        payment = db.query(MlPaymentCharge.payment_id).filter(MlPaymentCharge.name == "coupon_fee").scalar()
        db.add(MlPaymentCharge(payment_id=payment, name="coupon_rebate", type="coupon", amount=7, refunded=0))
        db.commit()

        assert _get(client, admin_auth_headers)["kpis"]["cupones"]["cupon_costo"] == 20.0

    @pytest.mark.parametrize(("refunded", "costo", "a_cargo"), [("4", 16.0, 6.0), ("15", 5.0, None)])
    def test_the_cost_is_the_coupon_total_gauss_takes_off(
        self, client, admin_auth_headers, db, refunded, costo, a_cargo
    ) -> None:
        """Same base as the net of the sale (no IVA, less what ML gave back). Contributions above it leave nothing
        on us: never a line with the sign turned around."""
        charge = db.query(MlPaymentCharge).filter(MlPaymentCharge.name == "coupon_fee").one()
        charge.refunded = Decimal(refunded)
        db.commit()
        order_id = charge.payment_id // 10

        card = _get(client, admin_auth_headers)["kpis"]["cupones"]

        parts = [
            c for c in descomponer_neto(db, [order_id])[order_id].componentes if c.concepto == CONCEPTO_CUPON_VENDEDOR
        ]
        assert -sum(c.base for c in parts) == Decimal(str(card["cupon_costo"])) == Decimal(str(costo))
        assert card["a_cargo_nuestro"] == a_cargo

    def test_the_publications_and_the_group_nodes_carry_them(self, client, admin_auth_headers) -> None:
        subs = _get(client, admin_auth_headers, "/products/11/publications")
        assert subs["rows"][0]["cupones"]["total_gauss"] == 40.0

        nodes = _by_key(_get(client, admin_auth_headers, group_by="group", dimension="marca"))
        assert nodes["TP-LINK"]["cupones"]["total_gauss"] == 75.0

    def test_costos_tp_composes(self, client, admin_auth_headers) -> None:
        rows = _by_key(_get(client, admin_auth_headers, costos_tp="true"))

        # 11 is a TP operation: its profit is Total TP 70 over costo TP 50, plus the aporte of 10.
        assert rows["11"]["total_gauss"] == 70.0
        assert rows["11"]["cupones"] == {"cupon_aportes": 10.0, "total_gauss": 80.0, "markup_pct": 160.0}
        assert rows["12"]["cupones"]["total_gauss"] == 35.0

    def test_the_total_starts_from_the_one_with_sell_out_in_both_cost_modes(
        self, client, admin_auth_headers, db, admin_user
    ) -> None:
        """Owner 30/12: "el total con sell out - cupones en cupones": 11 also has a sell out of 5."""
        sell_seed._USUARIO[0] = admin_user.id
        ref = db.query(MlOrderItemOps.id).filter(MlOrderItemOps.item_id == "MLA1").scalar()
        sell_seed._consumos(db, ref, sell_out=[(sell_seed._campana(db, "ARS"), "5", None)])
        db.commit()

        for params, row, kpis in (
            # Our costs: 30 + 5 + 10 over 100; both sales, 80 over 200.
            ({}, (45.0, 45.0), (80.0, 40.0)),
            # "Costos TP": 11 is a TP sale, 70 + 5 + 10 over its TP cost of 50; both, 120 over 150.
            ({"costos_tp": "true"}, (85.0, 170.0), (120.0, 80.0)),
        ):
            body = _get(client, admin_auth_headers, **params)
            for shown, expected in ((_by_key(body)["11"], row), (body["kpis"], kpis)):
                card = shown["cupones"]
                assert (card["total_gauss"], card["markup_pct"]) == expected
                assert card["total_gauss"] == shown["sell_in_out"]["total_gauss"] + card["cupon_aportes"]

    @pytest.mark.parametrize(
        ("sort", "params"),
        [("total_gauss_cupones", {}), ("markup_cupones", {}), ("markup_cupones", {"costos_tp": "true"})],
    )
    def test_sorts_by_the_coupon_columns(self, client, admin_auth_headers, sort, params) -> None:
        # Total Gauss alone puts 12 first (35 vs 30); with the aporte 11 goes first (40 vs 35, 40 % vs 35 %).
        assert [r["key"] for r in _get(client, admin_auth_headers, sort="total_gauss")["rows"]] == ["12", "11"]
        for direction, order in (("desc", ["11", "12"]), ("asc", ["12", "11"])):
            body = _get(client, admin_auth_headers, sort=sort, sort_dir=direction, **params)
            assert [row["key"] for row in body["rows"]] == order

    def test_the_csv_has_the_columns(self, client, admin_auth_headers) -> None:
        header, lines = _csv(client, admin_auth_headers)
        row = dict(zip(header, next(line for line in lines if "Router AX55" in line)))

        assert header[header.index("Markup c/ SO %") + 1 :][:2] == [
            "Total Gauss c/ SO y cupones",
            "Markup c/ SO y cupones %",
        ]
        assert (row["Total Gauss"], row["Total Gauss c/ SO y cupones"], row["Markup c/ SO y cupones %"]) == (
            "30,00",
            "40,00",
            "40,00",
        )


def test_the_changes_go_with_the_figure_they_are_of() -> None:
    kpis = {"cupones": {"total_gauss_delta_pct": 1.5, "markup_delta_pp": 2.5}}
    for permiso, left in (
        (visibilidad.PERMISO_GANANCIA, {"total_gauss_delta_pct": None, "markup_delta_pp": 2.5}),
        (visibilidad.PERMISO_MARKUP, {"total_gauss_delta_pct": 1.5, "markup_delta_pp": None}),
    ):
        assert visibilidad.ocultar(kpis, visibilidad.claves([permiso])) == {"cupones": left}


class TestWithoutTheProfitView:
    @pytest.fixture(autouse=True)
    def _ver(self, db, rol_admin, cupones):
        _grant(db, rol_admin, "ml_metricas.ver")
        db.commit()

    def test_no_figure_no_column_and_no_sort(self, client, admin_auth_headers) -> None:
        body = _get(client, admin_auth_headers)

        assert all(row["cupones"] is None for row in body["rows"])
        assert body["kpis"]["cupones"] is None
        header, _ = _csv(client, admin_auth_headers)
        assert "Total Gauss c/ SO y cupones" not in header
        for sort in ("total_gauss_cupones", "markup_cupones"):
            assert client.get(URL, params={"sort": sort}, headers=admin_auth_headers).status_code == 403


class TestTplinkSolo:
    """Owner 30/12 on the TP-Link user's view: "s.o no aplica está correcto pero cupones sí". Its coupon figures are over
    Total TP, need the coupons' permission, and never carry nor let work out a Gauss figure or the sell out."""

    @pytest.fixture(autouse=True)
    def _solo(self, db, rol_admin, admin_user, cupones):
        # 11 (the TP store): Total Gauss 30, Total TP 70 over 50, aporte 10; and a sell out it must never see.
        sell_seed._USUARIO[0] = admin_user.id
        ref = db.query(MlOrderItemOps.id).filter(MlOrderItemOps.item_id == "MLA1").scalar()
        sell_seed._consumos(db, ref, sell_out=[(sell_seed._campana(db, "ARS"), "5.77", None)])
        _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia", "tplink.solo")
        db.commit()

    @pytest.fixture()
    def con_permiso(self, db, rol_admin):
        _grant(db, rol_admin, "ml_ads.ver_cupones")
        db.commit()

    def test_the_strip_carries_its_own_coupon_figures(self, client, admin_auth_headers, con_permiso) -> None:
        kpis = _get(client, admin_auth_headers)["kpis"]

        # 70 + 10, over its cost of 50. No sell out in any of them.
        assert kpis["total_tp"] == {"value": 70.0, "incompletos": 0, "con_cupones": 80.0}
        assert kpis["cupones_tp"] == {
            "cupon_aportes": 10.0,
            "a_cargo_nuestro": 10.0,
            "markup_pct": 160.0,
            "markup_delta_pp": None,
        }

    def test_the_change_of_the_markup_compares_the_one_with_coupons(
        self, client, admin_auth_headers, db, con_permiso
    ) -> None:
        _sale(db, 11, "MLA1", "20", "100", costo_tp="50", total_tp="60", dia=DIA - timedelta(days=30))
        db.commit()

        kpis = _get(client, admin_auth_headers)["kpis"]
        assert kpis["cupones_tp"]["markup_delta_pp"] == 40.0  # 160 % against 120 %
        assert kpis["markup"]["delta_pp"] == 20.0  # 140 % against 120 %

    def test_says_the_same_as_total_tp_of_the_normal_view(
        self, client, admin_auth_headers, db, rol_admin, con_permiso
    ) -> None:
        solo = _get(client, admin_auth_headers)["kpis"]["total_tp"]
        permiso = db.query(Permiso).filter(Permiso.codigo == "tplink.solo").one()
        db.query(RolPermisoBase).filter_by(rol_id=rol_admin.id, permiso_id=permiso.id).delete()
        db.commit()

        assert _get(client, admin_auth_headers, costos_tp="true")["kpis"]["total_tp"] == solo

    def test_without_the_coupons_permission_nothing_changes(self, client, admin_auth_headers) -> None:
        kpis = _get(client, admin_auth_headers)["kpis"]

        assert kpis["total_tp"] == {"value": 70.0, "incompletos": 0}
        assert "cupones_tp" not in kpis

    def test_without_the_profit_view_there_are_none(
        self, client, admin_auth_headers, db, rol_admin, con_permiso
    ) -> None:
        permiso = db.query(Permiso).filter(Permiso.codigo == "ml_metricas.ver_ganancia").one()
        db.query(RolPermisoBase).filter_by(rol_id=rol_admin.id, permiso_id=permiso.id).delete()
        db.commit()

        body = _get(client, admin_auth_headers)
        assert body["rows"] and not {"cupones_tp", "con_cupones", "cupon_aportes"} & _all_keys(body)

    def test_no_gauss_nor_sell_out_figure_leaks(self, client, admin_auth_headers, con_permiso) -> None:
        for params in ({}, {"group_by": "publication"}, {"group_by": "group", "dimension": "tienda"}):
            body = _get(client, admin_auth_headers, **params)
            assert body["rows"]
            denied = {
                "cupones",
                "total_gauss",
                "sell_in_out",
                "sell_out",
                "costo_si",
                "total_gauss_delta_pct",
                "cupon_costo",
            }
            assert not denied & _all_keys(body)
            # Total Gauss, with the aporte, with the sell out, with both, the sell out alone, and the other store's sale.
            numbers = _numbers(body["kpis"]) | {n for row in body["rows"] for n in _numbers(row)}
            assert not {30.0, 40.0, 35.77, 45.77, 5.77, 75.77, 85.77, 35.0, 65.0} & numbers

    def test_the_rows_and_the_file_carry_none_and_no_coupon_sort(self, client, admin_auth_headers, con_permiso) -> None:
        body = _get(client, admin_auth_headers)
        assert body["rows"] and not {"cupones", "cupones_tp"} & {key for row in body["rows"] for key in _all_keys(row)}
        header, _ = _csv(client, admin_auth_headers)
        assert not [name for name in header if "cupones" in name or "SO" in name]
        for sort in ("total_gauss_cupones", "markup_cupones"):
            assert client.get(URL, params={"sort": sort}, headers=admin_auth_headers).status_code == 422


def _numbers(value) -> set:
    if isinstance(value, dict):
        return {n for item in value.values() for n in _numbers(item)}
    if isinstance(value, list):
        return {n for item in value for n in _numbers(item)}
    return {float(value)} if isinstance(value, (int, float)) and not isinstance(value, bool) else set()


def _real_sale(db, product, mla, *, coupon_fee: str) -> int:
    """A sale whose Total Gauss comes from the real order-metrics path (`recompute_order_metrics`): one unit at 200,
    ML's 30 fee and, when given, the seller-funded `coupon_fee` charge, as ML sends them (charge names and types as in
    `tests/fixtures/ml_charges/coupon_fee_capture_20261014.json`)."""
    from app.models.ml_payments import MlPaymentOps
    from app.services.order_metrics.store import recompute_order_metrics

    order_id = _sale(db, product, mla, "0", "100", coupon=coupon_fee if Decimal(coupon_fee) > 0 else None)
    payment = db.query(MlPaymentOps).filter(MlPaymentOps.order_id == order_id).one()
    fee, coupon = Decimal("30"), Decimal(coupon_fee)
    payment.transaction_amount = payment.total_paid_amount = Decimal("200")
    payment.net_received_amount = Decimal("200") - fee - coupon
    # `_sale` already added the `coupon_fee` charge.
    for name, kind, amount in [("meli_percentage_fee", "fee", fee)]:
        db.add(
            MlPaymentCharge(payment_id=payment.payment_id, name=name, type=kind, amount=amount, refunded=Decimal("0"))
        )
    db.flush()
    recompute_order_metrics(db, [order_id])
    db.flush()
    return order_id


class TestThroughTheRealOrderMetricsPath:
    """verify-2645: with a real `coupon_fee` of 20, Total Gauss is already net of it (subtracted once) and Ganancia
    con cupones is that Total Gauss (no sell out here) plus the coupon aporte."""

    @pytest.fixture(autouse=True)
    def _sales(self, db, rol_admin, cupones):
        _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
        _producto(db, 13, "Router con cupón", "TP-Link")
        _producto(db, 14, "Router sin cupón", "TP-Link")
        db.flush()
        _pub(db, 3, "MLA3", 13, 57997)
        _pub(db, 4, "MLA4", 14, 57997)
        _real_sale(db, 13, "MLA3", coupon_fee="20")
        _real_sale(db, 14, "MLA4", coupon_fee="0")
        db.commit()

    def test_the_coupon_is_subtracted_once_and_the_aporte_added(self, client, admin_auth_headers) -> None:
        rows = _by_key(_get(client, admin_auth_headers))
        with_coupon, without = rows["13"], rows["14"]

        assert with_coupon["total_gauss"] is not None and without["total_gauss"] is not None
        assert with_coupon["total_gauss"] == pytest.approx(without["total_gauss"] - 20)
        cupones = with_coupon["cupones"]
        assert cupones["cupon_aportes"] == pytest.approx(10.0)  # half of its 20 coupon (the 50 % contribution)
        assert cupones["total_gauss"] == pytest.approx(with_coupon["total_gauss"] + cupones["cupon_aportes"])
        assert without["cupones"]["total_gauss"] == pytest.approx(without["total_gauss"])
