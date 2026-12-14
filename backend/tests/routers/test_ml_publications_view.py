"""P5.T5: `GET /api/ml-publications/view/items` (permission, contract, timeouts, constant statements, honest state).

Authentication, permission and the user table live in the SQLite test database; the store tables live in a
throwaway Postgres schema, reached through the router's own `get_view_db` seam. The report behind the
honest-state block is the real `status.build_status` over that schema.
"""

from __future__ import annotations

import logging

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.main import app
from app.models.comision_config import SubcategoriaGrupo
from app.models.marca_pm import MarcaPM
from app.routers import ml_publications_view
from app.services.ml_publications import settings_store
from app.services.ml_publications.ml_http import MlHttpClient
from app.services.ml_publications.view import listing, status_block
from tests.routers.test_ml_publications_links import grant
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.services.ml_publications.test_status import WORKER_STATE_DDL
from tests.services.ml_publications.view import seed
from tests.services.ml_publications.view.test_listing_postgres import STORES_DDL

pytestmark = pytest.mark.postgres

URL = "/api/ml-publications/view/items"
VER = "ml_ops.ver"
GANANCIA = "ml_metricas.ver_ganancia"


@pytest.fixture()
def pg(client, request, monkeypatch):
    """The store behind the router. `client` goes first so the shared column types are restored to Postgres'
    after the SQLite engine patched them."""
    from app.models.producto import ProductoERP

    engine = request.getfixturevalue("mlpub_pg")
    ProductoERP.__table__.create(bind=engine)
    SubcategoriaGrupo.__table__.create(bind=engine)  # the names of the subcategory nodes of the tree
    with engine.begin() as conn:
        conn.execute(text(WORKER_STATE_DDL))
        conn.execute(text(STORES_DDL))
        conn.execute(text(seed.PRICING_DDL))  # the markup reads the Productos list prices of the linked product
    monkeypatch.setattr(settings, "ML_PUB_KILL_SWITCH", False)
    monkeypatch.setattr(MlHttpClient, "get", lambda *args, **kwargs: pytest.fail("the view endpoints must not call ML"))
    status_block.REPORT.reset()
    ml_publications_view.STARTED_PROMOTIONS.reset()
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    sessions: list[Session] = []

    def _view_db():
        session = factory()
        sessions.append(session)
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[ml_publications_view.get_view_db] = _view_db
    yield engine
    app.dependency_overrides.pop(ml_publications_view.get_view_db, None)
    status_block.REPORT.reset()
    ml_publications_view.STARTED_PROMOTIONS.reset()  # a set kept for a minute must not reach the next test


@pytest.fixture()
def reader(db, rol_admin, admin_auth_headers):
    grant(db, rol_admin, VER)
    return admin_auth_headers


def seed_rows(engine, fill) -> None:
    with engine.begin() as conn:
        fill(conn)


def get(client, headers, **params):
    return client.get(URL, headers=headers, params=params)


class TestPermission:
    def test_the_permission_code_is_the_catalog_one(self) -> None:
        assert ml_publications_view.PERMISO_VER == VER

    def test_authentication_is_required(self, client, pg) -> None:
        assert client.get(URL).status_code in (401, 403)

    def test_a_user_without_ml_ops_ver_gets_403(self, client, pg, auth_headers) -> None:
        response = get(client, auth_headers)
        assert response.status_code == 403
        assert VER in response.json()["error"]["message"]

    def test_productos_ver_alone_reads_the_screen_as_productos(self, client, pg, db, rol_ventas, auth_headers) -> None:
        # S12f1 (owner 2026-10-28): the screen takes Productos' permission, so PRICING / VENTAS keep their access.
        grant(db, rol_ventas, "productos.ver")
        assert get(client, auth_headers).status_code == 200

    def test_ml_ops_ver_alone_still_reads_the_screen(self, client, pg, db, rol_ventas, auth_headers) -> None:
        grant(db, rol_ventas, VER)
        assert get(client, auth_headers).status_code == 200

    @pytest.mark.parametrize(
        "path",
        sorted(route.path.replace("{item_id}", "MLA1") for route in ml_publications_view.router.routes),
    )
    def test_every_read_of_the_screen_answers_productos_ver_as_ml_ops_ver(
        self, client, pg, db, rol_ventas, auth_headers, rol_admin, admin_auth_headers, path
    ) -> None:
        # What each read asks on top of the screen (the KPI strip Métricas, the status ids pausing) is granted to both
        # callers; one holds productos.ver, the other ml_ops.ver. Each read answers them alike, whatever it answers on
        # this schema (some fail on tables it lacks, after the permission), and never 401/403.
        extras = (
            "ml_metricas.ver",
            "ml_publicaciones.pausar",
            "alertas.ver_mejores_ofertas_pms",
            "promos.escribir",  # hay-mejores exclusion + criterios resolve (read-shaped)
            "ml_publicaciones.ver_auditoria_stock",  # the Auditoría de stock view
        )
        grant(db, rol_ventas, "productos.ver", *extras)
        grant(db, rol_admin, VER, *extras)
        productos = client.get(f"/api{path}", headers=auth_headers)
        ml_ops = client.get(f"/api{path}", headers=admin_auth_headers)
        assert productos.status_code not in (401, 403), productos.text
        assert productos.status_code == ml_ops.status_code, (productos.text, ml_ops.text)
        if productos.status_code == 404:  # an unknown publication, never an unknown route
            assert productos.json().get("detail") != "Not Found"

    def test_the_view_router_only_reads(self) -> None:
        # Read-by-POST exceptions (body carries checked MLAs; write nothing): pause/activate resolve,
        # hay-mejores exclusion resolve, and hay-mejores criterios resolve. Every other route is GET only.
        read_by_post = {
            "/ml-publications/view/status-item-ids/checked",
            "/ml-publications/view/hay-mejores-exclusion-item-ids/checked",
            "/ml-publications/view/hay-mejores-criterios-item-ids/checked",
        }
        verbs = {route.path: getattr(route, "methods", set()) for route in ml_publications_view.router.routes}
        for path in read_by_post:
            assert verbs.pop(path) == {"POST"}
        assert {m for methods in verbs.values() for m in methods} == {"GET"}

    def test_a_pm_whose_scope_excludes_a_product_still_sees_its_publications(
        self, client, pg, db, active_user, rol_ventas, auth_headers
    ) -> None:
        grant(db, rol_ventas, VER)
        db.add(MarcaPM(marca="OTRA", categoria="OTRA", usuario_id=active_user.id))
        db.flush()

        def fill(conn) -> None:
            seed.add_product(conn, 70, "A1", "Router", marca="TP-Link", categoria="Redes")
            seed.add_item(conn, "MLA1", title="Router")
            seed.add_link(conn, "MLA1", 70)

        seed_rows(pg, fill)
        response = get(client, auth_headers)
        assert response.status_code == 200
        assert [i["item_id"] for i in response.json()["items"]] == ["MLA1"]


class TestContract:
    def fill(self, conn) -> None:
        seed.add_product(conn, 70, "7790001", "Router AC1200", marca="TP-Link", categoria="Redes")
        conn.execute(text("INSERT INTO ml_tiendas_oficiales (store_id, nombre) VALUES (2645, 'TP-Link')"))
        seed.add_item(
            conn,
            "MLA1",
            title="Router",
            status="active",
            official_store_id=2645,
            price=1000,
            available_quantity=4,
            user_product_id="MLAU1",
            last_trigger_received_at=seed.NOW,
        )
        seed.add_link(conn, "MLA1", 70)
        seed.add_stock(conn, "MLAU1", full=3, own=1)
        seed.add_item(conn, "MLA2", title="Sin vincular", status="paused")

    def test_the_response_shape(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        body = get(client, reader).json()
        assert set(body) == {"items", "total", "limit", "offset", "can_see_margin", "events_enabled", "data_state"}
        assert (body["total"], body["limit"], body["offset"]) == (2, 50, 0)
        assert body["can_see_margin"] is False and body["events_enabled"] is False
        first, second = body["items"]
        assert first["item_id"] == "MLA1" and second["item_id"] == "MLA2"  # activity desc, no activity last
        assert first["price"] == {
            "amount": 1000.0,
            "source": "item_price",
            "regular_amount": None,
            "promotion_type": None,
            "campaign": None,
            "pricelist_id": None,
            "lista_nombre": None,
        }
        assert first["stock"]["full"] == 3 and first["stock"]["own"] == 1 and first["stock"]["available"] == 4
        # Stock total (ERP + Full) reaches the client: the table's Total column and the panel read it.
        assert first["stock_total"] == (first["erp_stock"]["quantity"] or 0) + 3
        assert first["link"] == {
            "state": "auto",
            "producto_item_id": 70,
            "codigo": "7790001",
            "descripcion": "Router AC1200",
            "marca": "TP-Link",
        }
        assert first["store_label"] == "TP-Link" and first["gone"] is False
        assert second["link"]["state"] == "no_evaluado" and second["stock"]["full"] is None
        assert second["stock_total"] is None  # neither ERP nor Full known
        assert "markup" not in first and "facets" not in body

    def test_filters_sort_and_paging_reach_the_query(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        body = get(client, reader, q="router", estado="active", orden="titulo", limit=1, offset=0).json()
        assert [i["item_id"] for i in body["items"]] == ["MLA1"]
        assert (body["total"], body["limit"]) == (1, 1)
        assert get(client, reader, estado="paused", limit=10).json()["total"] == 1

    def test_the_margin_permission_is_checked_on_the_auth_session_not_the_store_one(
        self, client, pg, db, reader, monkeypatch
    ) -> None:
        seen: list[Session] = []
        real = ml_publications_view.PermisosService

        def spy(session):
            seen.append(session)
            return real(session)

        monkeypatch.setattr(ml_publications_view, "PermisosService", spy)
        assert get(client, reader).status_code == 200
        # The application database session (`get_db`), never the store-tables seam: for the margin and for the
        # Auditoría-only scope check of `/items`.
        assert seen and all(session is db for session in seen)

    def test_the_margin_permission_is_reported_not_applied(self, client, pg, db, rol_admin, reader) -> None:
        assert get(client, reader).json()["can_see_margin"] is False
        grant(db, rol_admin, GANANCIA)
        assert get(client, reader).json()["can_see_margin"] is True

    def test_facets_are_computed_only_on_request_and_carry_the_total(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        assert "facets" not in get(client, reader).json()
        facets = get(client, reader, facets="true", estado="paused").json()["facets"]
        assert facets["status"] == {"active": 1, "paused": 1}
        assert facets["total"] == 1  # the filtered list total, as the screen's counter

    def test_the_facets_carry_the_product_options_next_to_the_counts(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        # A brand is offered while it has stock (marcas-sin-stock).
        seed_rows(pg, lambda conn: conn.execute(text("UPDATE productos_erp SET stock = 2 WHERE item_id = 70")))
        facets = get(client, reader, facets="true", estado="active").json()["facets"]
        assert facets["product"] == {"marcas": ["TP-Link"], "subcategorias": []}
        assert {"status", "stores", "marcas", "listing", "link", "stock", "total"} <= set(facets)
        assert facets["marcas"] == {"TP-LINK": 1}  # the brand counts as before

    def test_the_facets_count_the_publications_with_and_without_a_started_promotion(
        self, client, pg, reader, monkeypatch
    ) -> None:
        seed_rows(pg, self.fill)
        monkeypatch.setattr(ml_publications_view, "fetch_mlas_with_started", lambda mla_ids=None: {"MLA1", "MLA7"})
        facets = get(client, reader, facets="true").json()["facets"]
        assert facets["promo"] == {"con_promo": 1, "sin_promo": 1}

    def test_with_the_promo_filter_on_the_promo_facet_still_counts_both_halves(
        self, client, pg, reader, monkeypatch
    ) -> None:
        seed_rows(pg, self.fill)
        monkeypatch.setattr(ml_publications_view, "fetch_mlas_with_started", lambda mla_ids=None: {"MLA1"})
        response = get(client, reader, facets="true", con_promo_aplicada="true")
        assert response.status_code == 200, response.text
        body = response.json()
        assert [row["item_id"] for row in body["items"]] == ["MLA1"]
        assert body["facets"]["promo"] == {"con_promo": 1, "sin_promo": 1}

    def test_the_started_promotions_are_read_once_for_a_while_not_on_every_facets_request(
        self, client, pg, reader, monkeypatch
    ) -> None:
        seed_rows(pg, self.fill)
        reads = []

        def started(mla_ids=None):
            if mla_ids is None:  # the whole account (the facets); the rows' badge reads its page's MLAs each time
                reads.append(1)
            return {"MLA1"}

        monkeypatch.setattr(ml_publications_view, "fetch_mlas_with_started", started)
        get(client, reader, facets="true")
        get(client, reader, facets="true", estado="active")
        assert len(reads) == 1

    def test_with_pxq_and_a_promo_filter_the_promo_facet_keeps_the_pxq_restriction(
        self, client, pg, reader, monkeypatch
    ) -> None:
        seed_rows(pg, self.fill)
        monkeypatch.setattr(ml_publications_view, "fetch_mlas_with_started", lambda mla_ids=None: {"MLA1"})
        monkeypatch.setattr(ml_publications_view, "fetch_mlas_with_pxq_tiers", lambda mla_ids=None: {"MLA2"})
        body = get(client, reader, facets="true", con_pxq="true", con_promo_aplicada="true").json()
        assert body["items"] == []  # MLA1 has the promotion, only MLA2 has PxQ tiers
        # without its own filter: of the PxQ publications (MLA2), none with promo and one without
        assert body["facets"]["promo"] == {"con_promo": 0, "sin_promo": 1}

    def test_the_kept_promotions_are_read_again_after_a_minute(self, client, pg, reader, monkeypatch) -> None:
        seed_rows(pg, self.fill)
        now = [1000.0]
        monkeypatch.setattr(ml_publications_view.time, "monotonic", lambda: now[0])
        started = [{"MLA1"}]
        monkeypatch.setattr(ml_publications_view, "fetch_mlas_with_started", lambda mla_ids=None: started[0])
        assert get(client, reader, facets="true").json()["facets"]["promo"]["con_promo"] == 1
        started[0] = {"MLA1", "MLA2"}
        now[0] += 59
        assert get(client, reader, facets="true", estado="active").json()["facets"]["promo"]["con_promo"] == 1
        now[0] += 2
        assert get(client, reader, facets="true").json()["facets"]["promo"]["con_promo"] == 2

    def test_promotions_that_cannot_be_read_leave_out_the_promo_facet_not_the_list(
        self, client, pg, reader, monkeypatch
    ) -> None:
        seed_rows(pg, self.fill)

        def unavailable(mla_ids=None):
            raise RuntimeError("ML_WEBHOOK_DB_URL no configurada")

        monkeypatch.setattr(ml_publications_view, "fetch_mlas_with_started", unavailable)
        response = get(client, reader, facets="true")
        assert response.status_code == 200
        assert "promo" not in response.json()["facets"] and response.json()["facets"]["status"]

    def test_the_timing_is_reported_in_a_header_and_in_the_log(self, client, pg, reader, caplog) -> None:
        seed_rows(pg, self.fill)
        with caplog.at_level(logging.INFO, logger="pubml.view"):
            response = get(client, reader)
        timing = response.headers["server-timing"]
        assert all(stage in timing for stage in ("list;dur=", "status;dur="))
        (line,) = [r.getMessage() for r in caplog.records if r.name == "pubml.view"]
        assert line.startswith("pubml.view endpoint=items total_ms=") and "rows=2" in line and "total=2" in line


class TestFacetTotals:
    """Each chip group's "Todos" counts what there is: the rows without that group's own selection (the other
    filters still apply), so choosing a chip never shrinks its own "Todos" or its siblings."""

    def fill(self, conn) -> None:
        seed.add_product(conn, 70, "A1", "Router")
        seed.add_item(
            conn, "MLA1", status="active", listing_type_id="gold_special", official_store_id=1, available_quantity=5
        )
        seed.add_link(conn, "MLA1", 70)
        seed.add_item(conn, "MLA2", status="paused", listing_type_id="gold_pro", available_quantity=0)
        seed.add_item(
            conn, "MLA3", status="active", listing_type_id="gold_pro", official_store_id=1, available_quantity=0
        )

    @pytest.mark.parametrize(
        ("param", "value", "axis"),
        [
            ("estado", "paused", "status"),
            ("tipo", "clasica", "listing"),
            ("vinculo", "no_evaluado", "link"),
            ("stock", "sin_stock", "stock"),
            ("tiendas", "1", "stores"),
        ],
    )
    def test_a_group_total_ignores_its_own_selection(self, client, pg, reader, param, value, axis) -> None:
        seed_rows(pg, self.fill)
        unfiltered = get(client, reader, facets="true").json()["facets"]
        body = get(client, reader, facets="true", **{param: value}).json()
        assert body["total"] < 3  # the list itself is filtered
        assert body["facets"]["totals"][axis] == 3 == unfiltered["totals"][axis]
        assert body["facets"][axis] == unfiltered[axis]  # the siblings stay put too

    def test_choosing_eliminadas_keeps_todos_on_the_live_publications(self, client, pg, reader) -> None:
        def fill(conn) -> None:
            self.fill(conn)
            seed.add_item(conn, "MLA4", status="closed", gone_at=seed.hours_ago(1))

        seed_rows(pg, fill)
        body = get(client, reader, facets="true", estado="gone").json()
        assert body["total"] == 1  # the list shows the deleted one
        assert body["facets"]["totals"]["status"] == 3  # "Todos": the live publications, as with nothing chosen
        assert body["facets"]["status"]["gone"] == 1
        assert get(client, reader, facets="true").json()["facets"]["totals"]["status"] == 3

    def test_a_group_total_still_obeys_the_other_groups(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        totals = get(client, reader, facets="true", estado="active", stock="sin_stock").json()["facets"]["totals"]
        assert totals["status"] == 2  # MLA2, MLA3 have no stock
        assert totals["stock"] == 2  # MLA1, MLA3 are active
        assert totals["listing"] == totals["link"] == totals["stores"] == 1  # MLA3 alone


class TestSkuDivergence:
    def test_the_divergence_filter_lists_the_row_with_the_product_its_sku_names(self, client, pg, reader) -> None:
        def fill(conn) -> None:
            seed.add_product(conn, 70, "MAP-70", "Router del mapa")
            seed.add_product(conn, 71, "SKU-71", "Switch del SKU")
            seed.add_item(conn, "MLA1", seller_sku="SKU-71")
            seed.add_item(conn, "MLA2", seller_sku="MAP-70")
            seed.add_link(conn, "MLA1", 70, suggestion_status="linked", suggested_producto_item_id=71)
            seed.add_link(conn, "MLA2", 70, suggestion_status="linked", suggested_producto_item_id=70)

        seed_rows(pg, fill)
        response = get(client, reader, vinculo="sku_divergente", facets="true")
        assert response.status_code == 200
        body = response.json()
        (item,) = body["items"]
        assert item["item_id"] == "MLA1" and item["link"]["codigo"] == "MAP-70"
        assert item["sku_divergence"] == {
            "kind": "otro_producto",
            "producto_item_id": 71,
            "codigo": "SKU-71",
            "descripcion": "Switch del SKU",
        }
        assert body["facets"]["link"]["sku_divergente"] == 1


class TestInvalidParams:
    @pytest.mark.parametrize(
        "params, field",
        [
            ({"estado": "active,bogus"}, "estado"),
            ({"tiendas": "x"}, "tiendas"),
            ({"orden": "bogus"}, "orden"),
            ({"dir": "up"}, "dir"),
            ({"q": "x" * 101}, "q"),
            ({"evento_desde": "7d"}, "evento_desde"),
        ],
    )
    def test_a_value_outside_the_vocabulary_is_422_naming_the_param(self, client, pg, reader, params, field) -> None:
        response = get(client, reader, **params)
        assert response.status_code == 422
        assert response.json()["error"]["field"] == field

    @pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 10001}, {"offset": -1}, {"limit": "x"}])
    def test_the_page_size_is_bounded_by_the_framework(self, client, pg, reader, params) -> None:
        assert get(client, reader, **params).status_code == 422

    def test_the_whole_list_fits_one_page_as_productos_todos(self, client, pg, reader) -> None:
        response = get(client, reader, limit=9999)
        assert response.status_code == 200 and response.json()["limit"] == 9999

    def test_the_event_filter_with_the_events_flag_off_is_422(self, client, pg, reader) -> None:
        response = get(client, reader, evento="price_changed")
        assert response.status_code == 422 and response.json()["error"]["field"] == "evento"


class TestEvents:
    def fill(self, conn) -> None:
        for n in range(1, 4):
            seed.add_item(conn, f"MLA{n}", last_trigger_received_at=seed.hours_ago(n))
        seed.add_event(conn, "MLA1", "price_changed", seed.hours_ago(5))
        seed.add_event(conn, "MLA1", "status_paused", seed.hours_ago(1))
        seed.add_event(conn, "MLA2", "stock_depleted", seed.hours_ago(2))

    def test_the_last_event_is_absent_while_the_flag_is_off(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        body = get(client, reader).json()
        assert body["events_enabled"] is False
        assert all("last_event" not in item for item in body["items"])

    def test_the_last_event_is_the_newest_per_item_while_the_flag_is_on(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        settings_store.set_setting("events.enabled", True, "test")
        body = get(client, reader).json()
        assert body["events_enabled"] is True
        by_id = {item["item_id"]: item["last_event"] for item in body["items"]}
        assert by_id["MLA1"]["event_type"] == "status_paused"
        assert by_id["MLA2"]["event_type"] == "stock_depleted"
        assert by_id["MLA3"] is None  # no event: null, not missing
        assert get(client, reader, evento="stock_depleted").json()["total"] == 1


class TestStatementCount:
    def fill(self, conn) -> None:
        for n in range(120):
            seed.add_item(conn, f"MLA{n:04d}", last_trigger_received_at=seed.hours_ago(n), official_store_id=n % 3)
            seed.add_event(conn, f"MLA{n:04d}", "price_changed", seed.hours_ago(n))
        for variation in range(3):
            seed.add_variation(conn, "MLA0001", variation + 1)

    def statements(self, client, pg, reader, **params) -> list[str]:
        recorded: list[str] = []

        def record(conn, cursor, statement, *rest) -> None:
            recorded.append(statement)

        event.listen(pg, "before_cursor_execute", record)
        try:
            assert get(client, reader, **params).status_code == 200
        finally:
            event.remove(pg, "before_cursor_execute", record)
        return recorded

    def test_the_count_does_not_depend_on_the_page_size(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        settings_store.set_setting("events.enabled", True, "test")
        get(client, reader)  # warm: the status block is built once and then served from its cache
        small = self.statements(client, pg, reader, limit=10)
        large = self.statements(client, pg, reader, limit=100)
        assert len(small) == len(large) and len(small) <= 9
        assert sum("ml_item_events" in s for s in large) == 1  # the last events of the page: one statement

    def test_the_event_statement_exists_only_while_the_flag_is_on(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        get(client, reader)
        off = self.statements(client, pg, reader, limit=100)
        assert sum("ml_item_events" in s for s in off) == 0

    def test_facets_add_a_fixed_number_of_statements(self, client, pg, reader) -> None:
        seed_rows(pg, self.fill)
        get(client, reader)
        without = self.statements(client, pg, reader, limit=10)
        with_facets = self.statements(client, pg, reader, limit=10, facets="true")
        # one per axis, plus ONE for the product filter's Marca / Subcategoría lists (`listing.product_options`)
        # and ONE for the brand visibility rule those lists apply (`app.services.marcas_visibles`)
        assert len(with_facets) - len(without) == len(listing.FACET_AXES) + 2


class TestProductManagerFilter:
    def test_the_pm_pairs_are_read_once_even_with_facets(self, client, pg, reader) -> None:
        with pg.begin() as conn:
            conn.execute(
                text("CREATE TABLE marcas_pm (id serial PRIMARY KEY, marca text, categoria text, usuario_id integer)")
            )
            conn.execute(text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES ('tp-link', 'redes', 7)"))
            seed.add_product(conn, 70, "A1", "Router", marca="TP-Link", categoria="Redes")
            seed.add_item(conn, "MLA1")
            seed.add_link(conn, "MLA1", 70)
            seed.add_item(conn, "MLA2")
        get(client, reader)  # warm: the status block is built once
        recorded: list[str] = []

        def record(conn, cursor, statement, *rest) -> None:
            recorded.append(statement)

        event.listen(pg, "before_cursor_execute", record)
        try:
            body = get(client, reader, pms="7", facets="true").json()
        finally:
            event.remove(pg, "before_cursor_execute", record)
        assert [i["item_id"] for i in body["items"]] == ["MLA1"] and body["facets"]["link"] == {"auto": 1}
        assert sum("marcas_pm" in s for s in recorded) == 1


class TestSlowQuery:
    def test_a_statement_timeout_is_a_controlled_503_and_the_connection_goes_back(
        self, client, pg, reader, monkeypatch
    ) -> None:
        seed_rows(pg, lambda conn: seed.add_item(conn, "MLA1"))
        real = listing.build_base_select

        def slow(f, *columns, **kwargs):
            from sqlalchemy import func

            return real(f, *columns, func.pg_sleep(1), **kwargs)

        monkeypatch.setattr(listing, "STATEMENT_TIMEOUT", "50ms")
        monkeypatch.setattr(listing, "build_base_select", slow)
        response = get(client, reader)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "consulta_lenta"
        assert pg.pool.checkedout() == 0
        monkeypatch.setattr(listing, "STATEMENT_TIMEOUT", "8s")
        monkeypatch.setattr(listing, "build_base_select", real)  # the next request is served normally
        status_block.REPORT.reset()
        assert get(client, reader).status_code == 200

    def test_an_error_that_is_not_a_timeout_is_not_swallowed(self, client, pg, reader, monkeypatch) -> None:
        def boom(*args, **kwargs):
            raise RuntimeError("not a timeout")

        monkeypatch.setattr(listing, "list_items", boom)
        assert get(client, reader).status_code == 500


class TestHonestState:
    def test_events_and_prices_disabled_are_named_in_the_response(self, client, pg, reader) -> None:
        seed_rows(pg, lambda conn: seed.add_item(conn, "MLA1"))
        state = get(client, reader).json()["data_state"]
        assert state["available"] is True and state["degraded"] is True
        flags = {d["flag"] for d in state["degradations"] if d["code"] == "flag_disabled"}
        resources = {d["resource"] for d in state["degradations"] if d["code"] == "resource_not_collected"}
        assert "events" in flags
        assert resources == {"sale_price", "stock", "replenishment"}

    def test_every_flag_on_and_fresh_data_is_no_degradation(self, client, pg, reader) -> None:
        for flag in ("refresh", "intake", "events", "links"):
            settings_store.set_setting(f"{flag}.enabled", True, "test")
        settings_store.set_setting("bundle_resources", ["core", "sale_price", "stock", "replenishment"], "test")
        seed_rows(pg, lambda conn: seed.add_item(conn, "MLA1", last_checked_at=seed.NOW))
        with pg.begin() as conn:
            conn.execute(text("UPDATE ml_items SET last_checked_at = now()"))
        state = get(client, reader).json()["data_state"]
        assert state["degradations"] == [] and state["degraded"] is False
        assert state["store_empty"] is False

    def test_an_empty_store_answers_an_empty_page_and_says_so(self, client, pg, reader) -> None:
        body = get(client, reader).json()
        assert body["items"] == [] and body["total"] == 0
        assert body["data_state"]["store_empty"] is True

    def test_a_report_that_cannot_be_built_does_not_fail_the_list(self, client, pg, reader, monkeypatch) -> None:
        seed_rows(pg, lambda conn: seed.add_item(conn, "MLA1"))
        monkeypatch.setattr(
            status_block.status, "build_list_status", lambda db: (_ for _ in ()).throw(RuntimeError("x"))
        )
        body = get(client, reader).json()
        assert [i["item_id"] for i in body["items"]] == ["MLA1"]
        assert body["data_state"]["available"] is False and body["data_state"]["reason"] == "status_unavailable"
