"""The sell out figures of `GET /api/ml-metricas/board`, its sub-rows and its CSV (sell-in-sell-out T11, Costo SI
T3 D1).

D1 (owner L12): "el costo siso no existe, es costo SI y SO va en la venta, como ganancia adicional". The frozen cost
is costo SI, so there is no sell in figure nor cost with sell in: total c/ SO = Total Gauss + sell out, markup c/ SO
= (limpio + SO - costo) / costo. A sell in row the allocator wrote is never read. They are profit figures: present only with `ml_metricas.ver_ganancia` (null without it, and sorting by them is refused like any
margin sort), and never for `tplink.solo` (they are on the Gauss basis). The figures without them never change.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.ml_orders_ops import MlOrderItemOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.offset_grupo import OffsetGrupo
from app.models.offset_grupo_filtro import OffsetGrupoFiltro
from app.models.sell_in import SellInCompra, SellInCompraItem, SellInConsumo
from app.models.sell_out import SellOutCampana, SellOutCampanaGrupo, SellOutCampanaItem, SellOutConsumo
from app.services import pm_scope
from tests.integration.test_ml_metricas_board_router import (  # noqa: F401 -- fixtures
    URL,
    _frozen_clock,
    _grant,
    _producto,
    _pub,
    bg_sessions,
)
from tests.integration.test_ml_metricas_board_tplink_solo_router import _all_keys
from tests.services.ml_daily_metrics.seed import Line, seed_sale

_ORDER_IDS = iter(range(2000096000000001, 2000096000100000))
DIA = date(2026, 9, 20)
# The campaign's and purchase's author: the admin of the request.
_USUARIO = [0]


def _sale(db, product, mla, tg, costo) -> int:
    """One unit sold for 200; the line's `item_row_id` (the sell in / sell out `venta_ref`)."""
    order_id = next(_ORDER_IDS)
    accredited = datetime.combine(DIA, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=15)
    seed_sale(db, order_id, accredited, [Line(product, mla, 1, Decimal("200"))], tg=tg, costo=costo)
    db.flush()
    return db.query(MlOrderItemOps.id).filter(MlOrderItemOps.order_id == order_id).scalar()


def _campana(db, moneda: str, **values) -> int:
    campana = SellOutCampana(
        nombre=f"Campaña {moneda}",
        fecha_desde=DIA,
        fecha_hasta=DIA,
        tipo="por_unidad",
        monto_unit=Decimal("1"),
        moneda=moneda,
        usuario_id=_USUARIO[0],
        **values,
    )
    db.add(campana)
    db.flush()
    return campana.id


def _compra_item(db) -> int:
    compra = SellInCompra(
        fecha_compra=DIA,
        moneda="ARS",
        monto_total=Decimal("10"),
        formula="por_unidad",
        usuario_id=_USUARIO[0],
    )
    db.add(compra)
    db.flush()
    item = SellInCompraItem(
        compra_id=compra.id, item_id=11, cantidad=1, costo_base_unit=Decimal("100"), monto_asignado=Decimal("10")
    )
    db.add(item)
    db.flush()
    return item.id


def _consumos(db, ref: int, sell_in=None, sell_out=()) -> None:
    if sell_in is not None:
        db.add(
            SellInConsumo(
                compra_item_id=_compra_item(db),
                canal="ml",
                venta_ref=ref,
                item_id=11,
                fecha_venta=DIA,
                unidades=1,
                descuento_ars=Decimal(sell_in),
            )
        )
    for campana_id, monto, tc in sell_out:
        db.add(
            SellOutConsumo(
                campana_id=campana_id,
                canal="ml",
                venta_ref=ref,
                item_id=11,
                fecha_venta=DIA,
                unidades=1,
                monto=Decimal(monto),
                tc_venta=None if tc is None else Decimal(tc),
            )
        )


@pytest.fixture()
def sells(db, rol_admin, admin_user):
    """11 (MLA1): tg 30 / c 100, a sell in of $10 (never read, D1) and an ARS sell out of $5.
    12 (MLA2): tg 40 / c 100, a USD sell out without its rate yet (pending)."""
    db.add_all(
        [
            MlTiendaOficial(store_id=57997, nombre="Gauss", clave=None, orden=1, activa=True),
            MlTiendaOficial(store_id=471846, nombre="TP-Link", clave="tplink", orden=2, activa=True),
        ]
    )
    _USUARIO[0] = admin_user.id
    _producto(db, 11, "Router AX55", "TP-Link")
    _producto(db, 12, "Switch", "TP-Link")
    db.flush()
    _pub(db, 1, "MLA1", 11, 471846)
    _pub(db, 2, "MLA2", 12, 471846)
    ars, usd = _campana(db, "ARS"), _campana(db, "USD", tc_modo="fijo", tipo_cambio=Decimal("1000"))
    _consumos(db, _sale(db, 11, "MLA1", "30", "100"), sell_in="10", sell_out=[(ars, "5", None)])
    _consumos(db, _sale(db, 12, "MLA2", "40", "100"), sell_out=[(usd, "1", None)])
    db.commit()


def _get(client, headers, path="", **params):
    resp = client.get(
        URL + path, params={"date_from": "2026-09-01", "date_to": "2026-09-30", **params}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _by_key(body):
    return {row["key"]: row for row in body["rows"]}


class TestWithTheProfitView:
    @pytest.fixture(autouse=True)
    def _ganancia(self, db, rol_admin, sells):
        _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
        db.commit()

    def test_each_row_carries_its_figures_with_sell_out(self, client, admin_auth_headers) -> None:
        rows = _by_key(_get(client, admin_auth_headers))

        assert rows["11"]["total_gauss"] == 30.0
        # Same payload key (Q4), new meaning: cost = the frozen cost, sell out added to the profit.
        assert rows["11"]["sell_in_out"] == {
            "sell_out": 5.0,
            "sell_out_pendientes": 0,
            "sell_out_estimados": 0,
            "costo": 100.0,
            "total_gauss": 35.0,
            "markup_pct": 35.0,
        }
        assert rows["12"]["sell_in_out"]["sell_out_pendientes"] == 1
        assert rows["12"]["sell_in_out"]["total_gauss"] == 40.0

    def test_the_kpi_strip_sums_them(self, client, admin_auth_headers) -> None:
        kpis = _get(client, admin_auth_headers)["kpis"]

        assert "sell_in" not in kpis["sell_in_out"] and "costo_sell_in" not in kpis["sell_in_out"]
        assert kpis["sell_in_out"]["sell_out"] == 5.0
        assert kpis["sell_in_out"]["total_gauss"] == 75.0
        assert kpis["sell_in_out"]["sell_out_pendientes"] == 1

    def test_the_publications_carry_them_too(self, client, admin_auth_headers) -> None:
        body = _get(client, admin_auth_headers, "/products/11/publications")

        figures = body["rows"][0]["sell_in_out"]
        assert (figures["sell_out"], figures["total_gauss"], figures["markup_pct"]) == (5.0, 35.0, 35.0)
        assert "sell_in" not in figures

    def test_the_csv_has_the_columns(self, client, admin_auth_headers) -> None:
        resp = client.get(URL + "/export", headers=admin_auth_headers)
        assert resp.status_code == 200, resp.text
        header, *lines = list(csv.reader(io.StringIO(resp.text.lstrip("﻿")), delimiter=";"))
        row = dict(zip(header, next(line for line in lines if "Router AX55" in line)))

        assert header[header.index("Variación pp") + 1 :][:4] == [
            "Sell out",
            "Sell out pendientes",
            "Total Gauss c/ SO",
            "Markup c/ SO %",
        ]
        assert not {"Sell in", "Costo c/ sell in"} & set(header)
        assert (row["Sell out"], row["Total Gauss c/ SO"], row["Markup c/ SO %"]) == ("5,00", "35,00", "35,00")

    def test_a_sale_with_only_a_sell_in_has_no_sell_figure_on_screen_nor_in_the_csv(
        self, client, admin_auth_headers, db
    ) -> None:
        # Owner: "en las filas que no aplica estaría bueno que directamente esté vacío así no hace ruido".
        _producto(db, 13, "Hub", "TP-Link")
        _consumos(db, _sale(db, 13, "MLA3", "20", "100"), sell_in="10")
        db.commit()

        figures = _by_key(_get(client, admin_auth_headers))["13"]["sell_in_out"]
        assert (figures["sell_out"], figures["total_gauss"], figures["markup_pct"], figures["costo"]) == (
            None,
            None,
            None,
            100.0,
        )
        header, lines = _csv(client, admin_auth_headers)
        row = dict(zip(header, next(line for line in lines if "Hub" in line)))
        assert (row["Sell out"], row["Total Gauss c/ SO"], row["Markup c/ SO %"]) == ("", "", "")

    def test_the_pending_sell_out_count_is_empty_in_the_csv_where_no_sell_out_applies(
        self, client, admin_auth_headers, db
    ) -> None:
        # A sale with neither sell in nor sell out: the screen leaves the sell out (and its pending count) empty.
        _producto(db, 13, "Hub", "TP-Link")
        _sale(db, 13, "MLA3", "20", "100")
        db.commit()

        resp = client.get(URL + "/export", headers=admin_auth_headers)
        header, *lines = list(csv.reader(io.StringIO(resp.text.lstrip("﻿")), delimiter=";"))
        rows = {name: dict(zip(header, next(line for line in lines if name in line))) for name in ("Hub", "Switch")}
        assert (rows["Hub"]["Sell out"], rows["Hub"]["Sell out pendientes"]) == ("", "")
        # Where a sell out applies, its pending count stays a number.
        assert rows["Switch"]["Sell out pendientes"] == "1"


def _monto_total(db, total: str, marca="TP-Link", fecha_hasta: date = DIA, repartos: dict = None, **values) -> int:
    """A `monto_total` campaign (ARS unless `values` say otherwise) over `marca` (one or a tuple of brands), with
    `repartos` `{item_id: fixed share}`; with no share all of it is "Sin asignar" (T26b2)."""
    grupo = OffsetGrupo(nombre="Grupo")
    db.add(grupo)
    db.flush()
    for m in (marca,) if isinstance(marca, str) else marca:
        db.add(OffsetGrupoFiltro(grupo_id=grupo.id, marca=m))
    campana = SellOutCampana(
        nombre="Monto total",
        fecha_desde=DIA - timedelta(days=5),
        fecha_hasta=fecha_hasta,
        tipo="monto_total",
        monto_unit=None,
        monto_total=Decimal(total),
        usuario_id=_USUARIO[0],
        **{"moneda": "ARS", **values},
    )
    db.add(campana)
    db.flush()
    db.add(SellOutCampanaGrupo(campana_id=campana.id, grupo_id=grupo.id))
    for item_id, monto in (repartos or {}).items():
        db.add(SellOutCampanaItem(campana_id=campana.id, item_id=item_id, reparto_monto=Decimal(monto)))
    db.commit()
    return campana.id


REMANENTE_LABEL = "Sell out de montos totales sin producto (Sin asignar y Asignado sin ventas)"


def _csv(client, headers, **params):
    resp = client.get(
        URL + "/export", params={"date_from": "2026-09-01", "date_to": "2026-09-30", **params}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    header, *lines = list(csv.reader(io.StringIO(resp.text.lstrip("\ufeff")), delimiter=";"))
    return header, lines


class TestMontoTotalRemainder:
    """T26b2 (owner: "Está bien que sume al total"): a monto total campaign's amount no sale row carries counts ONCE in
    the KPI sell out (and the totals with it) on its `fecha_hasta`, and in a closing line of the CSV, never in a row.
    """

    @pytest.fixture(autouse=True)
    def _ganancia(self, db, rol_admin, sells):
        _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
        db.commit()

    def test_the_kpi_sell_out_and_total_include_it_once_and_no_row_does(self, client, admin_auth_headers, db) -> None:
        _monto_total(db, "100")

        body = _get(client, admin_auth_headers)

        figures = body["kpis"]["sell_in_out"]
        assert (figures["sell_out"], figures["total_gauss"], figures["sell_out_pendientes"]) == (105.0, 175.0, 1)
        rows = _by_key(body)
        assert (rows["11"]["sell_in_out"]["sell_out"], rows["12"]["sell_in_out"]["sell_out"]) == (5.0, 0.0)

    def test_a_negative_total_lowers_the_kpi(self, client, admin_auth_headers, db) -> None:
        _monto_total(db, "-30")

        assert _get(client, admin_auth_headers)["kpis"]["sell_in_out"]["total_gauss"] == 45.0

    def test_an_end_date_outside_the_period_does_not_count(self, client, admin_auth_headers, db) -> None:
        _monto_total(db, "100", fecha_hasta=date(2026, 10, 1))

        assert _get(client, admin_auth_headers)["kpis"]["sell_in_out"]["sell_out"] == 5.0

    def test_a_product_filter_counts_it_only_when_its_reach_meets_the_filtered_products(
        self, client, admin_auth_headers, db
    ) -> None:
        _producto(db, 13, "Mouse", "Logi")
        _pub(db, 3, "MLA3", 13, 57997)
        _sale(db, 13, "MLA3", "20", "100")
        db.commit()
        _monto_total(db, "100")

        tp = _get(client, admin_auth_headers, marcas="TP-Link")["kpis"]["sell_in_out"]
        logi = _get(client, admin_auth_headers, marcas="Logi")["kpis"]["sell_in_out"]

        assert tp["sell_out"] == 105.0
        assert logi["sell_out"] is None

    def test_the_csv_closes_with_it_and_its_rows_do_not_carry_it(self, client, admin_auth_headers, db) -> None:
        _monto_total(db, "100")

        header, lines = _csv(client, admin_auth_headers)

        router = dict(zip(header, next(line for line in lines if "Router AX55" in line)))
        assert router["Sell out"] == "5,00"
        last = dict(zip(header, lines[-1]))
        assert last["Producto"] == "Sell out de montos totales sin producto (Sin asignar y Asignado sin ventas)"
        assert (last["Sell out"], last["Unidades"], last["Facturado"]) == ("100,00", "", "")

    def test_a_pm_scope_counts_only_its_products_shares_and_the_unassigned_only_with_the_whole_reach(
        self, client, admin_auth_headers, db, monkeypatch
    ) -> None:
        # 100 over TP-Link and Logi: 20 to 12 (TP-Link) and 30 to 13 (Logi), neither with a written row; 50 unassigned.
        _producto(db, 13, "Mouse", "Logi")
        db.commit()
        _monto_total(db, "100", marca=("TP-Link", "Logi"), repartos={12: "20", 13: "30"})

        assert _get(client, admin_auth_headers)["kpis"]["sell_in_out"]["sell_out"] == 105.0
        # A TP-Link PM: its product's 20 only; the 50 nobody was given also belongs to Logi's PM, so it is not theirs.
        monkeypatch.setattr(pm_scope, "get_pares_marca_categoria_usuario", lambda db, user: [("TP-LINK", "CAT")])
        assert _get(client, admin_auth_headers)["kpis"]["sell_in_out"]["sell_out"] == 25.0
        # A PM seeing every product the campaign reaches: all of it.
        both = [("TP-LINK", "CAT"), ("LOGI", "CAT")]
        monkeypatch.setattr(pm_scope, "get_pares_marca_categoria_usuario", lambda db, user: both)
        assert _get(client, admin_auth_headers)["kpis"]["sell_in_out"]["sell_out"] == 105.0

    def test_without_a_monto_total_campaign_the_csv_has_no_closing_line(self, client, admin_auth_headers) -> None:
        header, lines = _csv(client, admin_auth_headers)

        assert len(lines) == 2 and all("sin producto" not in ";".join(line) for line in lines)


def test_only_a_pending_usd_remainder_is_a_zero_sell_out_with_its_pending_count_in_the_kpi_and_the_csv(
    client, admin_auth_headers, db, rol_admin, admin_user
) -> None:
    """The period's only sell out is a USD remainder without its rate yet (`dia_venta`, no BNA): never read as 0."""
    _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
    _USUARIO[0] = admin_user.id
    db.add(MlTiendaOficial(store_id=57997, nombre="Gauss", clave=None, orden=1, activa=True))
    _producto(db, 11, "Router AX55", "TP-Link")
    db.flush()
    _pub(db, 1, "MLA1", 11, 57997)
    _sale(db, 11, "MLA1", "30", "100")
    db.commit()
    _monto_total(db, "10", moneda="USD", tc_modo="dia_venta")

    figures = _get(client, admin_auth_headers)["kpis"]["sell_in_out"]
    assert (figures["sell_out"], figures["sell_out_pendientes"]) == (0.0, 1)
    header, lines = _csv(client, admin_auth_headers)
    last = dict(zip(header, lines[-1]))
    assert (last["Producto"], last["Sell out"], last["Sell out pendientes"]) == (REMANENTE_LABEL, "0,00", "1")


class TestWithoutTheProfitView:
    @pytest.fixture(autouse=True)
    def _ver(self, db, rol_admin, sells):
        _grant(db, rol_admin, "ml_metricas.ver")
        db.commit()

    def test_the_csv_has_no_monto_total_closing_line(self, client, admin_auth_headers, db) -> None:
        _monto_total(db, "100")

        header, lines = _csv(client, admin_auth_headers)

        assert "Sell out" not in header and all(REMANENTE_LABEL not in line for line in lines)

    def test_no_figure_and_no_sort(self, client, admin_auth_headers) -> None:
        body = _get(client, admin_auth_headers)

        assert all(row["sell_in_out"] is None for row in body["rows"])
        assert body["kpis"]["sell_in_out"] is None
        resp = client.get(URL, params={"sort": "markup_sell"}, headers=admin_auth_headers)
        assert resp.status_code == 403


def test_a_tplink_solo_export_has_no_monto_total_closing_line(client, admin_auth_headers, db, rol_admin, sells) -> None:
    _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia", "tplink.solo")
    db.commit()
    _monto_total(db, "100")

    header, lines = _csv(client, admin_auth_headers)

    assert lines and "Sell out" not in header and all(REMANENTE_LABEL not in line for line in lines)


def test_tplink_solo_never_gets_them(client, admin_auth_headers, db, rol_admin, sells) -> None:
    _grant(db, rol_admin, "ml_metricas.ver", "tplink.solo")
    db.commit()

    body = _get(client, admin_auth_headers)

    assert body["rows"] and "sell_in_out" not in _all_keys(body)


@pytest.mark.parametrize(
    ("sort", "expected", "ascending"),
    [
        # 5 vs 0 (the pending sell out is left out); 35 vs 40; 35% vs 40% (the $10 sell in of 11 is never read).
        ("sell_out", ["11", "12"], ["12", "11"]),
        ("total_gauss_sell", ["12", "11"], ["11", "12"]),
        ("markup_sell", ["12", "11"], ["11", "12"]),
    ],
)
def test_sorts_by_the_sell_in_out_columns(
    client, admin_auth_headers, db, rol_admin, sells, sort, expected, ascending
) -> None:
    _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
    db.commit()

    for direction, order in (("desc", expected), ("asc", ascending)):
        body = _get(client, admin_auth_headers, sort=sort, sort_dir=direction)
        assert [row["key"] for row in body["rows"]] == order


def test_there_is_no_sell_in_sort(client, admin_auth_headers, db, rol_admin, sells) -> None:
    _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
    db.commit()

    resp = client.get(URL, params={"sort": "sell_in"}, headers=admin_auth_headers)

    assert resp.status_code == 422, resp.text


def test_the_markup_with_sell_out_sorts_with_costos_tp(client, admin_auth_headers, db, rol_admin, sells) -> None:
    """Owner 2026-12-11 ("con costos TP activado no muestra el markup con S.O."): with "Costos TP" the markup c/ SO
    is over the TP cost on TP operations, so the board sorts by it like without the toggle."""
    _grant(db, rol_admin, "ml_metricas.ver", "ml_metricas.ver_ganancia")
    db.commit()

    resp = client.get(
        URL,
        params={"date_from": "2026-09-01", "date_to": "2026-09-30", "sort": "markup_sell", "costos_tp": "true"},
        headers=admin_auth_headers,
    )

    assert resp.status_code == 200, resp.text
