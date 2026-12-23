"""The Rotación figures of a list of products (metricas-rotacion L1, owner: "fijate si podemos agregar las columnas de
rotación que hicimos para la vista de auditoría de stock y ponerselas a métricas ml"): the Auditoría de stock's own
figures for each product asked, whatever screen asks. Invented data only (the Rotación probes' world)."""

# ruff: noqa: F811 -- the imported fixtures are used by name
from __future__ import annotations

import pytest

from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view import seed_rows
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import PERMISO, audit, no_split, started  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit_rotation_probes import by_item, mine, world  # noqa: F401
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)

pytestmark = pytest.mark.usefixtures("costo_si_lista")

URL = "/api/ml-publications/view/rotacion"
ROTACION = (
    "dias_cobertura",
    "cobertura_infinita",
    "rotacion",
    "stock_promedio",
    "stock_promedio_dias",
    "stock_actual",
    "vendidas_30d",
)


def rotacion(client, headers, ids: str) -> dict[int, dict]:
    response = client.get(URL, headers=headers, params={"item_ids": ids})
    assert response.status_code == 200, response.text
    return {r["item_id"]: r for r in response.json()["rows"]}


def figures(ventas: dict) -> dict:
    return {k: ventas[k] for k in ROTACION}


@pytest.mark.postgres
class TestSameFiguresAsTheAudit:
    def test_each_product_asked_gets_the_audits_figures(self, client, mine) -> None:
        rows = by_item(audit(client, mine))
        got = rotacion(client, mine, "160,111,110")
        assert figures(got[160]) == figures(rows[160]["ventas"])
        assert figures(got[111]) == figures(rows[111]["ventas"])
        assert figures(got[110]) == figures(rows[111]["variantes"][0]["ventas"])  # the pack, a variant of 111
        assert (got[160]["dias_cobertura"], got[160]["rotacion"], got[160]["stock_promedio"]) == (30.0, 1.0, 16.0)

    def test_a_pack_asked_alone_gets_its_own_figures(self, client, mine) -> None:
        rows = by_item(audit(client, mine))
        assert figures(rotacion(client, mine, "110")[110]) == figures(rows[111]["variantes"][0]["ventas"])

    def test_a_product_the_audit_does_not_know_is_left_out(self, client, mine) -> None:
        assert set(rotacion(client, mine, "160,999999")) == {160}


@pytest.mark.postgres
class TestPermission:
    def test_metricas_alone_is_enough(self, client, pg, db, rol_admin, admin_auth_headers, started) -> None:
        seed_rows(pg, world)
        grant(db, rol_admin, "ml_metricas.ver")
        assert 160 in rotacion(client, admin_auth_headers, "160")

    def test_without_metricas_it_is_refused(self, client, pg, db, rol_admin, admin_auth_headers, started) -> None:
        seed_rows(pg, world)
        grant(db, rol_admin, PERMISO)  # the Auditoría alone does not show its Rotación figures either
        assert client.get(URL, headers=admin_auth_headers, params={"item_ids": "160"}).status_code == 403


@pytest.mark.postgres
class TestItemIds:
    @pytest.mark.parametrize(
        "ids", ["", "a,b", "160,-1", "0", "²", "2147483648", "1" * 5000, ",".join(str(i) for i in range(1, 502))]
    )
    def test_a_bad_or_too_long_list_is_a_422(self, client, mine, ids) -> None:
        assert client.get(URL, headers=mine, params={"item_ids": ids}).status_code == 422

    def test_a_repeated_id_answers_once(self, client, mine) -> None:
        response = client.get(URL, headers=mine, params={"item_ids": "160,160"})
        assert [r["item_id"] for r in response.json()["rows"]] == [160]

    def test_the_most_ids_of_the_largest_size_are_accepted(self, client, mine) -> None:
        # 500 ids of 10 digits (the product id's range): the length cap must never refuse a valid list.
        ids = ",".join(str(2_000_000_000 + i) for i in range(500))
        response = client.get(URL, headers=mine, params={"item_ids": f"160,{ids[: ids.rindex(',')]}"})
        assert response.status_code == 200, response.text
        assert [r["item_id"] for r in response.json()["rows"]] == [160]
