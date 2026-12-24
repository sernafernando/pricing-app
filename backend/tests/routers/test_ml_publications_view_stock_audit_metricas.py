"""auditoria-kpis-metricas: the products the Métricas KPIs of the Auditoría de stock keep are the ones its table lists
(`stock_audit.stocked_products`, `filtered_products`), under the same publication filters. Real Postgres, the invented
world of `test_ml_publications_view_stock_audit_sin_stock` plus product 180: no ERP stock, Full 2 on its active MLA80
and none on its paused MLA81."""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.services.ml_publications.view import stock_audit
from app.services.ml_publications.view.filters import PublicationFilter
from tests.costo_si_lista import costo_si_lista  # noqa: F401
from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view import seed_rows
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import (  # noqa: F401 (fixtures)
    PERMISO,
    audit,
    no_split,
    product,
    publication,
    started,
)
from tests.routers.test_ml_publications_view_stock_audit_sin_stock import fill_with_a_stockless_product
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.view import seed

pytestmark = [pytest.mark.usefixtures("costo_si_lista", "no_split"), pytest.mark.postgres]


def _fill(conn) -> None:
    fill_with_a_stockless_product(conn)
    product(conn, 180, 40, "USD", 0, 60)
    publication(conn, "MLA80", 180, "UP80")
    publication(conn, "MLA81", 180, "UP81", status="paused")
    seed.add_stock(conn, "UP80", full=2, own=0)


@pytest.fixture()
def auditor(client, pg, db, rol_admin, admin_auth_headers, started):
    seed_rows(pg, _fill)
    grant(db, rol_admin, PERMISO)
    return admin_auth_headers


@pytest.fixture()
def session(pg, auditor):
    with Session(pg) as session:
        yield session


def listed(client, headers, **params) -> set[int]:
    """Every product the table lists: its rows and their variants."""
    rows = audit(client, headers, **params)["rows"]
    return {r["product_item_id"] for r in rows} | {v["product_item_id"] for r in rows for v in r["variantes"]}


FILTERS = {
    "none": (PublicationFilter(), {}),
    "active": (PublicationFilter(status=("active",)), {"estado": "active"}),
    "paused": (PublicationFilter(status=("paused",)), {"estado": "paused"}),
    "premium": (PublicationFilter(listing=("premium",)), {"tipo": "premium"}),
    "con": (PublicationFilter(mla_scope=frozenset({"MLA12"})), {"promo_aplicada": "con"}),
    "sin": (PublicationFilter(mla_exclude=frozenset({"MLA12"})), {"promo_aplicada": "sin"}),
}


@pytest.mark.parametrize("name", FILTERS)
def test_ocultar_sin_stock_keeps_the_same_products_as_the_table(client, auditor, session, name) -> None:
    f, params = FILTERS[name]
    every = listed(client, auditor, **params)
    kept = listed(client, auditor, **params, ocultar_sin_stock="true")

    assert every & stock_audit.stocked_products(session, f) == kept


def test_the_full_units_are_the_ones_of_the_filtered_publications(session) -> None:
    # 180 has stock at Full only, through its active publication
    assert 180 in stock_audit.stocked_products(session, PublicationFilter(status=("active",)))
    assert 180 not in stock_audit.stocked_products(session, PublicationFilter(status=("paused",)))


def test_what_the_table_does_not_list_has_an_answer_too(session) -> None:
    stocked = stock_audit.stocked_products(session, PublicationFilter())
    # 103 is a variant of 100 with no publication: its stock is its base's. Kit 120 has units of its own at Full.
    assert {100, 101, 103, 110, 111, 120, 140, 180} == stocked
    # PC 130 can be built: only Métricas' own option counts it
    assert stock_audit.stocked_products(session, PublicationFilter(), buildable=True) == stocked | {130}


@pytest.mark.parametrize("name", ["active", "paused", "premium", "con", "sin"])
def test_the_products_of_a_publication_filter_are_the_ones_the_table_lists(client, auditor, session, name) -> None:
    f, params = FILTERS[name]
    # kit 120 is linked but has no row in the audit
    assert stock_audit.filtered_products(session, f) - {120} == listed(client, auditor, **params)
