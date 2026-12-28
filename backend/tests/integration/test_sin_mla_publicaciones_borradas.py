"""Productos, Tienda and Items sin MLA list a product whose publications were all deleted, with the mark of
Publicaciones ML (owner, 2026-12-28); what Productos and Tienda listed before stays, unless something is published. The ERP mirror keeps the row of a deleted publication, active there or not, so
none of the three had it, and Productos' card did not say what its list showed. Invented catalog."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.models.item_sin_mla_banlist import ItemSinMLABanlist
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_publications import MlItem
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tipo_cambio import TipoCambio
from app.services import sin_mla
from tests.costo_si_lista import costo_si_lista  # noqa: F401 (the costo SI reader's SQLite stand-in)
from tests.integration.test_productos_tienda_orden import _guard_incompatible_raw_sql
from tests.ml_links import link_publication

pytestmark = pytest.mark.usefixtures("costo_si_lista")

NEVER, NEVER_EMPTY, LOST, LOST_EMPTY, ONE_PAUSED, LIVE, NOT_TO_PUBLISH, LOST_UNKNOWN = range(501, 509)
# not in the mirror, all deleted and no stock: listed before, so it stays; the paused one of ours the mirror has not;
# in the mirror and with no link of ours, live; hidden from sale by its category
LOST_LISTED, PAUSED_OURS, NOT_LINKED, HIDDEN = range(509, 513)
# with no link of ours and its mirror publication deleted; ended and never stored by us; all of ours deleted and a new one
# only the mirror has yet
NOT_LINKED_LOST, ENDED_LONG_AGO, REPUBLISHED = range(513, 516)
# only in the mirror and never stored by us: paused, with no status; and one ML says never existed
PAUSED_THERE, NO_STATUS, GHOST = range(516, 519)
# the same, ended; and paused by force until a date to come (`ENDED_LONG_AGO` is paused too, and its end date is past)
ENDED, PAUSED_BY_FORCE = 519, 520
WITHOUT = {NEVER, NEVER_EMPTY, LOST, LOST_LISTED, NOT_LINKED_LOST, ENDED_LONG_AGO, GHOST, ENDED}
WITH = {
    LOST_EMPTY,
    ONE_PAUSED,
    LIVE,
    LOST_UNKNOWN,
    PAUSED_OURS,
    NOT_LINKED,
    REPUBLISHED,
    PAUSED_THERE,
    NO_STATUS,
    PAUSED_BY_FORCE,
}
MARKED = {LOST, LOST_LISTED, NOT_LINKED_LOST}  # only what ML's data says was deleted
CLASICA, ACTIVE, PAUSED, FINISHED, FORCED = 4, 2, 3, 5, 6
END_DATES = {ENDED_LONG_AGO: datetime(2023, 11, 30), PAUSED_BY_FORCE: datetime(2100, 1, 1)}


@pytest.fixture()
def lector(rol_ventas, grant_permiso, auth_headers):
    for codigo in ("productos.ver", "productos.ver_tienda", "admin.sincronizar", "admin.ver_items_sin_mla"):
        grant_permiso(rol_ventas, codigo)
    return auth_headers


@pytest.fixture()
def catalogo(db, admin_user):
    _guard_incompatible_raw_sql(db)
    old = datetime.now(UTC) - timedelta(days=30)
    for item_id in range(NEVER, PAUSED_BY_FORCE + 1):
        stock = {NEVER_EMPTY: 0, LOST_EMPTY: 0, LOST_UNKNOWN: None, LOST_LISTED: 0}.get(item_id, 5)
        fecha = datetime.now(UTC) if item_id == LOST else old
        db.add(
            ProductoERP(
                item_id=item_id, codigo=f"COD{item_id}", descripcion=f"Producto {item_id}", marca="MARCA", stock=stock,
                activo=True, costo=100.0, moneda_costo="ARS", iva=21.0, envio=0.0, fecha_sync=fecha,
                oculto_por_categoria=item_id == HIDDEN,
            )
        )  # fmt: skip
        db.add(ProductoPricing(item_id=item_id, precio_lista_ml=1000.0))
    # the mirror still has the rows of the deleted ones, one of them as active
    mirror = ((LOST, ACTIVE), (LOST, FINISHED), (LOST_EMPTY, FINISHED), (ONE_PAUSED, FINISHED), (LIVE, ACTIVE))
    mirror += ((LOST_UNKNOWN, FINISHED), (NOT_LINKED, FINISHED), (NOT_LINKED_LOST, ACTIVE), (ENDED_LONG_AGO, PAUSED))
    mirror += ((REPUBLISHED, FINISHED), (PAUSED_THERE, PAUSED), (NO_STATUS, None), (GHOST, ACTIVE))
    mirror += ((ENDED, FINISHED), (PAUSED_BY_FORCE, FORCED))
    for mlp_id, (item_id, status) in enumerate(mirror, start=1):
        db.add(
            MercadoLibreItemPublicado(
                mlp_id=mlp_id,
                item_id=item_id,
                optval_statusId=status,
                prli_id=CLASICA,
                mlp_publicationID=f"MLA{item_id}",
                mlp_endDate=END_DATES.get(item_id),
            )
        )
    db.add(
        MercadoLibreItemPublicado(
            mlp_id=99, item_id=REPUBLISHED, optval_statusId=ACTIVE, prli_id=CLASICA, mlp_publicationID="MLANEW"
        )
    )
    db.add(MlItem(item_id=f"MLA{NOT_LINKED}", status="paused"))
    db.add(MlItem(item_id=f"MLA{GHOST}", never_existed=True))
    db.add(MlItem(item_id=f"MLA{NOT_LINKED_LOST}", status="closed", sub_status=["deleted"]))
    for item_id in (LOST, LOST_EMPTY, LOST_UNKNOWN, ONE_PAUSED, LOST_LISTED, REPUBLISHED):
        link_publication(db, f"MLA{item_id}", item_id, status="closed", sub_status=["deleted"])
    link_publication(db, f"MLA{ONE_PAUSED}0", ONE_PAUSED, status="paused")
    link_publication(db, f"MLA{PAUSED_OURS}", PAUSED_OURS, status="paused")
    link_publication(db, f"MLA{LIVE}", LIVE)
    db.add(ItemSinMLABanlist(item_id=NOT_TO_PUBLISH, usuario_id=admin_user.id))
    db.add(TipoCambio(fecha=date.today(), moneda="USD", compra=1000.0, venta=1000.0))
    db.commit()


def get(client, headers, url, **params):
    response = client.get(url, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("url", ["/api/productos", "/api/productos/tienda"])
class TestTheLists:
    def test_sin_mla_has_it_marked(self, client, lector, catalogo, url) -> None:
        rows = {p["item_id"]: p for p in get(client, lector, url, con_mla="false")["productos"]}
        assert rows.keys() == WITHOUT
        assert {item_id for item_id, row in rows.items() if row["all_deleted"]} == MARKED

    def test_con_mla_is_the_rest(self, client, lector, catalogo, url) -> None:
        rows = get(client, lector, url, con_mla="true")["productos"]
        assert {p["item_id"] for p in rows} == WITH  # the ban list's product is in neither, as before
        assert not any(p["all_deleted"] for p in rows)

    def test_without_the_filter_it_is_marked_too(self, client, lector, catalogo, url) -> None:
        rows = get(client, lector, url)["productos"]
        assert len(rows) == 19 and {p["item_id"] for p in rows if p["all_deleted"]} == MARKED


@pytest.mark.parametrize("stats", ["/api/stats", "/api/stats-dinamicos"])
def test_each_figure_of_the_card_is_what_its_click_lists(client, lector, catalogo, stats) -> None:
    clicks = {
        "sin_mla_no_banlist": {},
        "sin_mla_con_stock": {"con_stock": "true"},
        "sin_mla_sin_stock": {"con_stock": "false"},
        "sin_mla_nuevos": {"nuevos_ultimos_7_dias": "true"},
    }
    got = get(client, lector, stats)
    listed = {
        card: get(client, lector, "/api/productos", con_mla="false", **extra)["total"] for card, extra in clicks.items()
    }
    assert {card: got[card] for card in clicks} == listed
    assert listed == {
        "sin_mla_no_banlist": 8, "sin_mla_con_stock": 6, "sin_mla_sin_stock": 2, "sin_mla_nuevos": 1,
    }  # fmt: skip
    for con_mla, expected in (("false", WITHOUT), ("true", WITH)):
        assert get(client, lector, stats, con_mla=con_mla)["total_productos"] == len(expected)


class TestItemsSinMla:
    def test_every_list_is_missing_and_it_is_marked(self, client, lector, catalogo) -> None:
        rows = {r["item_id"]: r for r in get(client, lector, "/api/items-sin-mla/items-sin-mla")}
        assert len(rows[LOST]["listas_sin_mla"]) == 5 and rows[LOST]["listas_con_mla"] == []
        assert rows[LOST]["listas_detalle_con"] == []
        assert {item_id for item_id, row in rows.items() if row["all_deleted"]} == MARKED
        for item_id in (NOT_LINKED_LOST, ENDED_LONG_AGO):
            assert len(rows[item_id]["listas_sin_mla"]) == 5 and rows[item_id]["listas_con_mla"] == []
        assert rows[REPUBLISHED]["listas_con_mla"] == rows[LIVE]["listas_con_mla"] == ["Clásica"]

    @pytest.mark.parametrize("item_id", [LOST, LOST_EMPTY])  # nor once its stock is sold
    def test_an_assignment_of_it_is_not_closed_by_the_mirror_s_old_rows(
        self, client, lector, catalogo, db, admin_user, item_id
    ) -> None:
        db.execute(  # raw: SQLite takes no UUID object
            text(
                "INSERT INTO asignaciones (tracking_id, tipo, referencia_id, subtipo, usuario_id, asignado_por_id,"
                " estado, origen, fecha_asignacion) VALUES (:t, 'item_sin_mla', :p, 'Clásica', :u, :u,"
                " 'pendiente', 'manual', '2026-12-01 00:00:00.000000')"
            ),
            {"t": uuid4().hex, "p": item_id, "u": admin_user.id},
        )
        db.commit()
        response = client.post("/api/asignaciones/verificar-estado", headers=lector)
        assert response.status_code == 200, response.text
        assert {r["item_id"]: r["resuelta"] for r in response.json()} == {item_id: False}


def test_the_mark_is_asked_only_of_the_page(db, catalogo) -> None:
    assert sin_mla.all_deleted_ids(db) == MARKED
    assert sin_mla.all_deleted_ids(db, [LOST, LIVE]) == {LOST}
    assert sin_mla.all_deleted_ids(db, [LIVE]) == sin_mla.all_deleted_ids(db, []) == set()
