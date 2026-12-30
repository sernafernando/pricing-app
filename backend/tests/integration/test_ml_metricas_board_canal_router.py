"""vpf-metricas-canal (T2): the `canal` / `costo` / `empresas` / `vendedores` params of the Métricas ML board, the
parts that need no fuera data: their validation (S1, S4, S10), the permissions (S7), and that `canal=ml` -- or no
`canal` at all -- answers byte for byte what the board answered before the param existed (S6).

The fuera SQL itself is exercised on real Postgres (`tests/services/ml_daily_metrics/test_board_canal_postgres.py`).
SQLite here, on the same seeded ML board as `test_ml_metricas_board_router` (clock frozen at 2026-09-30)."""

from __future__ import annotations

import hashlib
import json

import pytest

from tests.integration.test_ml_metricas_board_router import (  # noqa: F401 -- fixtures
    URL,
    _frozen_clock,
    _grant,
    bg_sessions,
    board_data,
)

FUERA = "ventas_fuera.ver_metricas_pdf"

# Every endpoint of the board, on the seeded ML data: (path, params).
ENDPOINTS = {
    "board": (URL, {"solo_con_ventas": "true", "sort": "markup"}),
    "board_group": (URL, {"group_by": "group", "dimension": "marca"}),
    "group_nodes": (f"{URL}/group-nodes", {"path": json.dumps(["Epson"]), "dimension": "marca"}),
    "envios": (f"{URL}/envios", {}),
    "export": (f"{URL}/export", {}),
    "publications": (f"{URL}/products/11/publications", {}),
}

# sha256 of each response body, recorded on the code BEFORE `canal` existed (origin/main 80c6dc9b5). A change to
# what the ML board answers fails here, naming the endpoint. `board`, `board_group` and `publications` re-recorded
# when `sell_in_out` gained `sell_in_estimados` (tactical sell in USD S10): removing that one key from those bodies
# gives the previous digests byte for byte. `board`, `board_group`, `publications` and `export` re-recorded when Costo SI
# T3 D1 dropped the sell in figures (`sell_in`, `sell_in_estimados`, `costo_sell_in`; the CSV's "Sell in" / "Costo c/
# sell in" columns, the c/ sell in/out headers renamed c/ SO): the bodies differ from the previous ones only by those.
# `board`, `board_group` and `publications` re-recorded when each row gained `costo_si` (the product's current unit
# costo SI, columnas-redimensionables L75): removing that one key from every row gives the previous digests byte for byte.
# `board`, `board_group`, `publications` and `export` re-recorded when the rows and the KPIs gained `cupones` and the
# CSV "Ganancia con cupones" / "Markup con cupones %" (ml-coupon-campaigns S5b): removing that key and those two
# columns gives the previous digests byte for byte (checked once, on the code of this change).
# `export` re-recorded when those two columns became "Total Gauss c/ SO y cupones" / "Markup c/ SO y cupones %" (they add
# the sell out): with the two old names back in the header the body gives the previous digest (checked once).
# `board` and `board_group` re-recorded when the KPIs' `cupones` gained `cupon_costo` and `a_cargo_nuestro`: removing those
# two keys gives the previous digests byte for byte (checked once); no row changed.
# `board` and `board_group` re-recorded when the KPIs' `cupones` gained `total_gauss_delta_pct` and `markup_delta_pp`:
# removing those two keys gives the previous digests byte for byte (checked once); no row changed.
BEFORE = {
    "board": "ee58c50eae71ca1e46955e6de86fed30950ca4e64aa40b6d2b26e37eeaeb8b87",
    "board_group": "3ba0fe44fe0d379fe73ebeb10824ef585b91f3788f0cdf1dd27cd2f2ee45685e",
    "group_nodes": "cb5d47e33dd725b7e6ce2a1fdb8b36f73ddbdb0683a900a92bed8603ca567c25",
    "envios": "07fa64de8c9f2a887da307a3a76750d838c85def276035384b301ec41d59cd79",
    "export": "4c864c641fec0926eb9780e96a9d7f450115a67a217652b9aa5ac9ef7757d267",
    "publications": "51951d5022c32db9b53521d703bf084557b9284990288cd0a33af5acfa230645",
}


def _body(client, headers, name: str, **extra: str) -> bytes:
    path, params = ENDPOINTS[name]
    resp = client.get(path, params={**params, **extra}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.content


class TestCanalMlIsTheBoardAsBefore:
    """S6: "Include a test proving canal=ml responses are byte-identical to before." (default = canal absent)."""

    @pytest.mark.usefixtures("board_data")
    @pytest.mark.parametrize("name", sorted(ENDPOINTS))
    def test_canal_ml_and_no_canal_answer_the_bytes_of_before(self, client, admin_auth_headers, name):
        before = _body(client, admin_auth_headers, name)
        explicit = _body(client, admin_auth_headers, name, canal="ml")
        # `costo` is a fuera choice: on the ML board it changes nothing either.
        with_costo = _body(client, admin_auth_headers, name, canal="ml", costo="costo")

        digest = hashlib.sha256(before).hexdigest()
        assert digest == BEFORE[name], f"{name}: {digest}"
        assert explicit == before
        assert with_costo == before

    @pytest.mark.usefixtures("board_data")
    @pytest.mark.parametrize("con_iva", ["true", "false"])
    def test_the_con_iva_switch_of_por_fuera_leaves_the_ml_export_as_it_was(self, client, admin_auth_headers, con_iva):
        """metricas-fuera-iva: the Por fuera CSV follows the screen's "Con IVA" switch; the ML file ignores it."""
        assert _body(client, admin_auth_headers, "export", con_iva=con_iva) == _body(
            client, admin_auth_headers, "export"
        )


class TestParams:
    """S1, S4: canal=ml|fuera|todo (default ml), costo=costo_d|costo (default costo_d); 422 on anything else."""

    @pytest.mark.usefixtures("board_data")
    @pytest.mark.parametrize("params", [{"canal": "web"}, {"canal": "FUERA"}, {"costo": "costo_pp"}])
    def test_an_unknown_canal_or_costo_is_422(self, client, admin_auth_headers, params):
        resp = client.get(URL, params=params, headers=admin_auth_headers)

        assert resp.status_code == 422
        assert list(params.values())[0] in resp.text

    @pytest.mark.usefixtures("board_data")
    def test_fuera_by_publication_is_422(self, client, admin_auth_headers, rol_admin, db):
        """S10: "fuera + group_by=publication -> 422"."""
        _grant(db, rol_admin, FUERA)
        db.commit()

        resp = client.get(URL, params={"canal": "fuera", "group_by": "publication"}, headers=admin_auth_headers)

        assert resp.status_code == 422
        assert "publication" in resp.text


class TestPermissions:
    """S7, as vpf-metricas-canal-fe S5 changed it: canal=fuera requires ventas_fuera.ver_metricas_pdf, canal=todo also
    ml_metricas.ver (403 otherwise); tplink.solo users get 403 on fuera/todo."""

    @pytest.mark.usefixtures("board_data")
    @pytest.mark.parametrize("canal", ["fuera", "todo"])
    @pytest.mark.parametrize("name", sorted(ENDPOINTS))
    def test_without_the_fuera_permission_is_403(self, client, admin_auth_headers, canal, name):
        path, params = ENDPOINTS[name]

        resp = client.get(path, params={**params, "canal": canal}, headers=admin_auth_headers)

        assert resp.status_code == 403
        assert FUERA in resp.text

    # vpf-metricas-canal-fe S5 (L23): "fuera needs ver_metricas_pdf only, ml needs ml_metricas.ver, todo needs both"
    # -- canal=fuera with the PDF permission alone is 200 (`test_board_canal_split_postgres`).
    @pytest.mark.parametrize("canal", ["todo"])
    def test_the_fuera_permission_without_ml_metricas_ver_is_403(
        self, client, admin_auth_headers, rol_admin, db, canal
    ):
        _grant(db, rol_admin, FUERA)
        db.commit()

        resp = client.get(URL, params={"canal": canal}, headers=admin_auth_headers)

        assert resp.status_code == 403
        assert "ml_metricas.ver" in resp.text

    @pytest.mark.usefixtures("board_data")
    @pytest.mark.parametrize("canal", ["fuera", "todo"])
    def test_tplink_solo_is_403(self, client, admin_auth_headers, rol_admin, db, canal):
        _grant(db, rol_admin, FUERA, "tplink.solo")
        db.commit()

        resp = client.get(URL, params={"canal": canal}, headers=admin_auth_headers)

        assert resp.status_code == 403
        assert "Tu acceso no incluye las ventas por fuera" in resp.text  # no TP wording (owner 21/12)

    @pytest.mark.usefixtures("board_data")
    def test_canal_ml_needs_no_fuera_permission(self, client, admin_auth_headers):
        assert client.get(URL, params={"canal": "ml"}, headers=admin_auth_headers).status_code == 200


def _dependencias(dependant) -> set:
    vistas = set()
    for sub in dependant.dependencies:
        vistas.add(sub.call)
        vistas |= _dependencias(sub)
    return vistas


def test_every_route_gated_by_canal_also_validates_canal() -> None:
    """`require_ver` picks the permission from the raw `canal` query (fuera needs only ventas_fuera.ver_metricas_pdf),
    so a route that used it without `board_filter` (which validates `canal` and applies it to the rows) would let a
    PDF-only user read ML data by sending canal=fuera."""
    from fastapi.routing import APIRoute

    from app.routers.ml_metricas import board_filter, require_ver, router

    rutas = [r for r in router.routes if isinstance(r, APIRoute)]
    con_gate = [r.path for r in rutas if require_ver in _dependencias(r.dependant)]
    # board, export, envios, group-nodes, publications, vendedores, clientes and a customer's compras
    # (vpf-vendedores-multi), and a customer's calls (anura-etapa1).
    assert len(con_gate) == 12, (
        con_gate
    )  # + the recording of a customer call (anura stage 2), + the find (buscar-en-tabla), + the brand ranking
    assert [r.path for r in rutas if r.path in con_gate and board_filter not in _dependencias(r.dependant)] == []
