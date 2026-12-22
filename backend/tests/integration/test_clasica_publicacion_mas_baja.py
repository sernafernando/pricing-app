"""Clásica price = lowest active Clásica publication (odd/tasks/clasica-precio-mas-bajo.md, S1, S2, S4, S5).

Owner (22/12): "Hay que ir poniendo el precio de publicación más baja, si se desactiva la más baja ir a la siguiente, y
así hasta que no haya ninguna". A publication's price is what the buyer pays now (`ml_item_sale_prices.amount`); only
publications ML reports as `active` count, so a stale promo row or a deleted listing still linked by the ERP report
(owner: "MLA2517958828 es una notebook hp que tiene la publicación eliminada") never sets the price. The MLA -> product
link is ours (`ml_item_product_links`, owner: "nosotros tenemos nuestro propio sistema de vinculación"), never
`publicaciones_ml.item_id` from GBP; Clásica = listing type `gold_special`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.config import settings
from app.models.ml_publications import MlChangeLog, MlItem, MlItemEvent, MlItemProductLink, MlItemSalePrice
from app.models.producto import HistorialPrecio, ProductoERP, ProductoPricing, TipoMoneda
from app.models.producto_precio_origen import ProductoPrecioOrigen, upsert_origen_manual
from app.models.promo_price_recompute_queue import PromoPriceRecomputeQueue
from app.models.publicacion_ml import PublicacionML
from app.services import clasica_publicacion_mas_baja as service
from app.services.promo_price_propagation import recompute_item
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)

pytestmark = [*globals().get("pytestmark", []), pytest.mark.usefixtures("costo_si_lista")]

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
CLASICA = "gold_special"
CUOTAS = "gold_pro"
ITEM = 22


@pytest.fixture(autouse=True)
def _writes_on(monkeypatch):
    monkeypatch.setattr(settings, "PROMOS_WRITE_ENABLED", True)


@pytest.fixture(autouse=True)
def _recompute_calls(monkeypatch) -> list[list[int]]:
    """The shared markup recompute is tested on its own; here only that a written price calls it."""
    calls: list[list[int]] = []

    def fake(db, item_ids, motivo, **_kwargs):
        calls.append(list(item_ids))

    monkeypatch.setattr("app.services.web_transferencia.recalcular_tras_cambio_de_precio", fake)
    return calls


@pytest.fixture(autouse=True)
def mirror_reads(monkeypatch) -> list[str]:
    """The Clásica price never reads the promotions mirror; the cuotas columns keep reading it (no promo here)."""
    reads: list[str] = []

    def fake(mla, **_kwargs):
        reads.append(mla)
        return []

    monkeypatch.setattr("app.services.promo_price_propagation.fetch_item_promotions", fake)
    return reads


def _product(db, item_id: int = ITEM, *, price: float | None = 55000.0) -> ProductoPricing:
    db.add(
        ProductoERP(
            item_id=item_id,
            codigo=f"COD{item_id}",
            descripcion=f"Producto {item_id}",
            subcategoria_id=1,
            costo=1000.0,
            moneda_costo=TipoMoneda.ARS,
            iva=21.0,
        )
    )
    pricing = ProductoPricing(item_id=item_id, precio_lista_ml=price)
    db.add(pricing)
    db.flush()
    return pricing


def _event(db, mla: str, event_type: str, at: datetime, *, price_kind: str | None = None) -> None:
    log = MlChangeLog(resource_type="item", entity_id=mla, item_id=mla, observed_at=at, changed_paths=["x"], changes={})
    db.add(log)
    db.flush()
    db.add(
        MlItemEvent(
            event_type=event_type,
            item_id=mla,
            price_kind=price_kind,
            observed_at=at,
            change_log_id=log.id,
            dedupe_key=f"{mla}:{event_type}:{at.isoformat()}".encode(),
        )
    )
    db.flush()


def _publication(
    db,
    mla: str,
    amount: float | None,
    *,
    item_id: int = ITEM,
    status: str = "active",
    sub_status: list[str] | None = None,
    listing_type: str = CLASICA,
    changed_at: datetime | None = None,
    gone: bool = False,
    promotion_id: str | None = None,
    erp_item_id: int | None = None,
    linked: bool = True,
) -> None:
    """A publication linked to the product by our link system, with its ML status and the price the buyer pays now.
    The ERP report's own map (`publicaciones_ml`) points at `erp_item_id` (default: the same product)."""
    db.add(PublicacionML(mla=mla, item_id=erp_item_id or item_id, pricelist_id=4 if listing_type == CLASICA else 17))
    db.add(
        MlItemProductLink(
            item_id=mla,
            variation_id=0,
            source="sku_auto",
            match_status="linked" if linked else "conflict",
            producto_item_id=item_id,
            linked_at=NOW - timedelta(days=200),
        )
    )
    db.add(
        MlItem(
            item_id=mla,
            listing_type_id=listing_type,
            status=status,
            sub_status=sub_status,
            first_seen_at=NOW - timedelta(days=200),
            gone_at=NOW - timedelta(days=1) if gone else None,
        )
    )
    if amount is not None:
        db.add(
            MlItemSalePrice(
                item_id=mla,
                amount=Decimal(str(amount)),
                promotion_id=promotion_id,
                first_seen_at=NOW - timedelta(days=200),
            )
        )
    db.flush()
    if changed_at is not None:
        _event(db, mla, "price_changed", changed_at, price_kind="sale")


def _origin(db, item_id: int = ITEM) -> ProductoPrecioOrigen | None:
    return (
        db.query(ProductoPrecioOrigen)
        .filter(ProductoPrecioOrigen.item_id == item_id, ProductoPrecioOrigen.column_key == "precio_lista_ml")
        .one_or_none()
    )


def _historial(db, pricing: ProductoPricing) -> list[HistorialPrecio]:
    return db.query(HistorialPrecio).filter(HistorialPrecio.producto_pricing_id == pricing.id).all()


# --- S1: lowest active wins, then the next, then none ---


def test_lowest_active_publication_sets_the_clasica_price(db, _recompute_calls, mirror_reads):
    pricing = _product(db)
    _publication(db, "MLA1", 47000)
    _publication(db, "MLA2", 45105, promotion_id="P-MLA1")
    _publication(db, "MLA3", 52000)
    _publication(db, "MLA9", 30000, listing_type=CUOTAS)  # a cuotas publication: not Clásica

    result = recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 45105.0
    assert [c.status for c in result.columns if c.column_key == "precio_lista_ml"] == ["written"]
    origin = _origin(db)
    assert (origin.origen, origin.mla, origin.promo_id) == ("promo", "MLA2", "P-MLA1")
    assert _recompute_calls == [[ITEM]]
    assert mirror_reads == ["MLA9"]  # only the cuotas publication


def test_without_a_promotion_the_origin_is_the_publication(db):
    pricing = _product(db)
    _publication(db, "MLA1", 47000)

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 47000.0
    origin = _origin(db)
    assert (origin.origen, origin.mla, origin.promo_id) == ("publicacion", "MLA1", None)


@pytest.mark.parametrize("status", ["paused", "closed", "inactive", "under_review"])
def test_lowest_deactivated_falls_to_the_next_lowest_active(db, status):
    pricing = _product(db)
    _publication(db, "MLA1", 40000, status=status)
    _publication(db, "MLA2", 47000)
    _publication(db, "MLA3", 52000)

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 47000.0
    assert _origin(db).mla == "MLA2"


def test_no_active_publication_writes_nothing(db, _recompute_calls):
    pricing = _product(db, price=55000.0)
    _publication(db, "MLA1", 40000, status="paused")
    _publication(db, "MLA2", 47000, status="closed")

    result = recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0
    assert [c.status for c in result.columns] == ["skipped_no_active_publication"]
    assert _origin(db) is None
    assert _historial(db, pricing) == []
    assert _recompute_calls == []


def test_a_publication_without_a_sale_price_does_not_count(db):
    pricing = _product(db)
    _publication(db, "MLA1", None)
    _publication(db, "MLA2", 0)
    _publication(db, "MLA3", 47000)

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 47000.0


# --- S2: stale and deleted publications never count ---


def test_stale_started_promo_on_a_deleted_listing_is_ignored(db):
    """MLA2021948308 (prod 21/12): ML says inactive [forbidden, deleted] while the promo mirror still had a started
    SMART row; the store has no sale price row update since. Its lower price must not win."""
    pricing = _product(db)
    _publication(db, "MLA2021948308", 45105, status="inactive", sub_status=["forbidden", "deleted"])
    _publication(db, "MLA2", 55000)

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0


def test_deleted_listing_linked_to_the_item_never_counts(db):
    """Owner 22/12: "MLA2517958828 es una notebook hp que tiene la publicación eliminada"; the ERP report still
    links it to item 22. Gone from ML, closed or never existed: never counts."""
    pricing = _product(db)
    _publication(db, "MLA2517958828", 1000, gone=True)
    _publication(db, "MLA5", 900, status="closed", sub_status=["deleted"])
    _publication(db, "MLA2", 55000)
    _publication(db, "MLA6", 800)
    db.query(MlItem).filter(MlItem.item_id == "MLA6").update({"never_existed": True})
    db.flush()

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0


def test_publication_unknown_to_the_store_does_not_count(db):
    pricing = _product(db)
    db.add(PublicacionML(mla="MLA404", item_id=ITEM, pricelist_id=4))
    db.flush()
    _publication(db, "MLA2", 55000)

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0


def test_the_link_is_ours_not_the_erp_report(db):
    """GBP's report links the HP notebook MLA to item 22; our link system says it is another product: for item 22 it
    does not exist, and it prices the product we link it to."""
    pricing = _product(db)
    notebook = _product(db, 900, price=None)
    _publication(db, "MLA2517958828", 1000, item_id=900, erp_item_id=ITEM)
    _publication(db, "MLA2", 55000)

    recompute_item(db, ITEM, now=NOW)
    recompute_item(db, 900, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0
    assert float(notebook.precio_lista_ml) == 1000.0


def test_a_link_that_is_not_confirmed_does_not_count(db):
    pricing = _product(db)
    _publication(db, "MLA1", 1000, linked=False)
    _publication(db, "MLA2", 55000)

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0


def test_a_product_only_our_links_know_still_gets_its_clasica(db):
    """No `publicaciones_ml` row for the product at all (the ERP map lists the MLA under another product)."""
    pricing = _product(db)
    _product(db, 23, price=None)
    _publication(db, "MLA2", 47000, erp_item_id=23)

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 47000.0


def test_daily_pass_marks_deleted_publications_inactive(db):
    _product(db)
    _publication(db, "MLA2517958828", 1000, gone=True)
    _publication(db, "MLA5", 900, status="closed")
    _publication(db, "MLA7", 900, status="inactive", sub_status=["deleted"])
    _publication(db, "MLA8", 900, status="inactive", sub_status=["forbidden"])
    _publication(db, "MLA2", 55000)
    _publication(db, "MLA3", 56000, status="paused")
    db.add(PublicacionML(mla="MLA404", item_id=ITEM, pricelist_id=4))
    db.flush()

    result = service.sync_clasica(db, now=NOW)

    activo = {p.mla: p.activo for p in db.query(PublicacionML)}
    assert activo == {
        "MLA2517958828": False,
        "MLA5": False,
        "MLA7": False,
        "MLA8": False,
        "MLA2": True,
        "MLA3": True,
        "MLA404": True,  # no store row yet: unknown, left as is
    }
    assert result["publications_deactivated"] == 4


def test_daily_pass_reactivates_a_publication_the_store_sees_active_again(db):
    _product(db)
    _publication(db, "MLA2", 55000)
    db.query(PublicacionML).filter(PublicacionML.mla == "MLA2").update({"activo": False})
    db.flush()

    service.sync_clasica(db, now=NOW)

    assert db.query(PublicacionML).filter(PublicacionML.mla == "MLA2").one().activo is True


def test_daily_pass_sets_every_product_clasica_price(db, _recompute_calls):
    first = _product(db, 1, price=100.0)
    second = _product(db, 2, price=200.0)
    untouched = _product(db, 3, price=300.0)
    _publication(db, "MLA10", 110, item_id=1)
    _publication(db, "MLA11", 90, item_id=1)
    _publication(db, "MLA20", 200, item_id=2)  # already right
    _publication(db, "MLA30", 250, item_id=3, status="paused")

    result = service.sync_clasica(db, now=NOW)

    assert (float(first.precio_lista_ml), float(second.precio_lista_ml), float(untouched.precio_lista_ml)) == (
        90.0,
        200.0,
        300.0,
    )
    assert result["written"] == 1
    assert _recompute_calls == [[1]]
    assert len(_historial(db, first)) == 1
    assert _historial(db, second) == []


# --- S1 (A3): a manual edit wins until the lowest publication changes after it ---


def test_manual_edit_after_the_winner_changed_is_kept(db):
    pricing = _product(db, price=55000.0)
    _publication(db, "MLA2", 45105, changed_at=NOW - timedelta(days=30))
    upsert_origen_manual(db, ITEM, ["precio_lista_ml"], fecha=NOW - timedelta(days=7))
    db.flush()

    result = recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0
    assert [c.status for c in result.columns] == ["skipped_frozen_manual"]


def test_unrelated_activity_on_other_publications_does_not_override_a_manual_edit(db):
    """The prod revert pattern (item 22): candidate/price activity on another MLA must not re-impose the winner."""
    pricing = _product(db, price=55000.0)
    _publication(db, "MLA2", 45105, changed_at=NOW - timedelta(days=30))
    _publication(db, "MLA3", 60000, changed_at=NOW - timedelta(hours=1))
    upsert_origen_manual(db, ITEM, ["precio_lista_ml"], fecha=NOW - timedelta(days=7))
    db.flush()

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0


def test_winner_price_change_after_the_manual_edit_wins(db):
    pricing = _product(db, price=55000.0)
    upsert_origen_manual(db, ITEM, ["precio_lista_ml"], fecha=NOW - timedelta(days=7))
    _publication(db, "MLA2", 45105, changed_at=NOW - timedelta(days=1))
    db.flush()

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 45105.0


def test_winner_activated_after_the_manual_edit_wins(db):
    pricing = _product(db, price=55000.0)
    upsert_origen_manual(db, ITEM, ["precio_lista_ml"], fecha=NOW - timedelta(days=7))
    _publication(db, "MLA2", 45105)
    _event(db, "MLA2", "status_activated", NOW - timedelta(days=1))

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 45105.0


# --- S4: historial ---


def test_every_automatic_write_leaves_historial(db):
    pricing = _product(db, price=55000.0)
    _publication(db, "MLA2", 45105)

    recompute_item(db, ITEM, now=NOW)
    recompute_item(db, ITEM, now=NOW)  # unchanged: no second row

    rows = _historial(db, pricing)
    assert len(rows) == 1
    row = rows[0]
    assert (row.precio_anterior, row.precio_nuevo, row.usuario_id) == (55000.0, 45105.0, None)
    assert row.motivo == "Precio Clásica = publicación más baja (MLA2)"


# --- S2: status and sale-price events queue the product's recompute ---


def test_status_and_sale_price_events_queue_the_product(db):
    _product(db)
    _product(db, 23)
    _publication(db, "MLA2", 45105)
    _publication(db, "MLA3", 45105, item_id=23)
    _publication(db, "MLA4", 45105, item_id=23)

    queued = service.enqueue_from_events(
        db,
        [
            ("status_paused", "MLA2", None),
            ("price_changed", "MLA3", "sale"),
            ("price_changed", "MLA4", "promotion"),  # the promo mirror has its own queueing
            ("stock_depleted", "MLA4", None),  # not a price or status change
        ],
    )

    assert queued == 2

    assert sorted(r.item_id for r in db.query(PromoPriceRecomputeQueue)) == [ITEM, 23]


# --- Review #2823 B1: a Clásica deleted by hand (set-cuota precio=0) stays deleted ---


def _delete_clasica_by_hand(client, auth_headers, db, rol_ventas, grant_permiso) -> None:
    from tests.integration.test_pricing_manual_origen import _PatchedPricingDeps

    grant_permiso(rol_ventas, "productos.editar_precio_clasica")
    db.commit()
    with _PatchedPricingDeps():
        response = client.post(
            "/api/precios/set-cuota",
            params={"item_id": ITEM, "tipo_cuota": "clasica", "precio": 0, "lista_tipo": "web"},
            headers=auth_headers,
        )
    assert response.status_code == 200, response.text


def test_a_clasica_deleted_by_hand_is_not_written_back(client, auth_headers, db, rol_ventas, grant_permiso):
    pricing = _product(db)
    _publication(db, "MLA2", 45105, changed_at=datetime.now(UTC) - timedelta(days=30))
    db.commit()

    _delete_clasica_by_hand(client, auth_headers, db, rol_ventas, grant_permiso)
    service.sync_clasica(db, now=datetime.now(UTC))

    db.refresh(pricing)
    assert pricing.precio_lista_ml is None
    assert _origin(db).origen == "manual"


def test_a_clasica_deleted_by_hand_is_written_when_the_winner_changes_later(
    client, auth_headers, db, rol_ventas, grant_permiso
):
    pricing = _product(db)
    _publication(db, "MLA2", 45105, changed_at=datetime.now(UTC) - timedelta(days=30))
    db.commit()
    _delete_clasica_by_hand(client, auth_headers, db, rol_ventas, grant_permiso)

    _event(db, "MLA2", "price_changed", datetime.now(UTC) + timedelta(minutes=1), price_kind="sale")
    service.sync_clasica(db, now=datetime.now(UTC))

    db.refresh(pricing)
    assert float(pricing.precio_lista_ml) == 45105.0


# --- Review #2823 N2: an "active" publication ML marks deleted/forbidden does not count either ---


def test_an_active_status_with_a_deleted_sub_status_does_not_count(db):
    pricing = _product(db)
    _publication(db, "MLA1", 1000, sub_status=["deleted"])
    _publication(db, "MLA3", 1100, sub_status=["forbidden"])
    _publication(db, "MLA2", 55000)

    recompute_item(db, ITEM, now=NOW)

    assert float(pricing.precio_lista_ml) == 55000.0


# --- Review #2823 N3: the Clásica write is dated now, not at the promo activation the queue passes ---


def test_the_clasica_write_is_dated_now_not_at_the_promo_activation(db):
    pricing = _product(db)
    _publication(db, "MLA2", 45105)
    before = datetime.now(UTC)

    recompute_item(db, ITEM, now=NOW - timedelta(days=60))

    origin = _origin(db)
    for value in (pricing.fecha_modificacion, origin.fecha):
        value = value if value.tzinfo else value.replace(tzinfo=UTC)
        assert value >= before - timedelta(seconds=1)
