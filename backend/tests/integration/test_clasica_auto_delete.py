"""Automatic Clásica price deletion (odd/tasks/clasica-auto-delete.md, S1-S4).

The rule: N days without stock OR every non-closed ML publication paused for N1 days; global values with per-product
overrides; the action keeps no markup, the average of the last 10 ML operations, or the safety markup; every deletion
(automatic or the manual set-rapido precio=0) keeps a copy that Restaurar puts back.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.models.clasica_auto_delete import (
    ClasicaAutoDeleteOverride,
    ClasicaAutoDeleteSettings,
    ClasicaPriceDeletion,
)
from app.models.ml_publication_link import MlPublicationLink
from app.models.ml_publications import MlChangeLog, MlItem, MlItemEvent
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_venta_metrica import MLVentaMetrica
from app.models.producto import HistorialPrecio, ProductoERP, ProductoPricing, TipoMoneda
from app.models.stock_diario import StockDiario
from app.services import clasica_auto_delete as service
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)

pytestmark = [*globals().get("pytestmark", []), pytest.mark.usefixtures("costo_si_lista")]

TODAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 9, 30, tzinfo=UTC)
OTHER = 9999  # a product with stock every day, so each day counts as photographed


@pytest.fixture(autouse=True)
def _recompute_calls(monkeypatch) -> list[dict]:
    """The shared recompute is tested on its own; here only that the deletion calls it (web price not repriced)."""
    calls: list[dict] = []

    def fake(db, item_ids, motivo, *, usuario_id=None, web=True, **_kwargs):
        calls.append({"item_ids": list(item_ids), "motivo": motivo, "usuario_id": usuario_id, "web": web})

    monkeypatch.setattr(service, "recalcular_tras_cambio_de_precio", fake)
    return calls


@pytest.fixture()
def rule(db) -> ClasicaAutoDeleteSettings:
    settings = ClasicaAutoDeleteSettings(
        id=1, stock_days=3, paused_days=5, action="delete", safety_markup=Decimal("20")
    )
    db.add(settings)
    db.flush()
    return settings


def _product(db, item_id: int, *, price: float | None = 1500.0) -> ProductoPricing:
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
    pricing = ProductoPricing(
        item_id=item_id,
        precio_lista_ml=price,
        precio_3_cuotas=Decimal("1700.00") if price else None,
        precio_6_cuotas=Decimal("1800.00") if price else None,
        precio_9_cuotas=Decimal("1900.00") if price else None,
        precio_12_cuotas=Decimal("2000.00") if price else None,
        precio_web_transferencia=None,
        markup_calculado=0.25 if price else None,
    )
    db.add(pricing)
    db.flush()
    return pricing


def _photos(db, days: int, *, with_stock: dict[int, list[int]] | None = None, skip: tuple[int, ...] = ()) -> None:
    """Stock photos for the last `days` days (offset 0 = today); OTHER always has stock. `with_stock` maps an item to
    the offsets where it had stock; `skip` leaves those days without any photo."""
    with_stock = with_stock or {}
    for offset in range(days):
        if offset in skip:
            continue
        day = TODAY - timedelta(days=offset)
        db.add(StockDiario(fecha=day, item_id=OTHER, stock_erp=5, stock_full=0))
        for item_id, offsets in with_stock.items():
            if offset in offsets:
                db.add(StockDiario(fecha=day, item_id=item_id, stock_erp=0, stock_full=2))
    db.flush()


def _publication(db, item_id: int, mla: str, status: str, *, since: datetime | None, first_seen: datetime) -> None:
    db.add(MlPublicationLink(mla=mla, item_id=item_id))
    db.add(MlItem(item_id=mla, status=status, first_seen_at=first_seen))
    if since is not None:
        log = MlChangeLog(
            resource_type="item", entity_id=mla, item_id=mla, observed_at=since, changed_paths=["status"], changes={}
        )
        db.add(log)
        db.flush()
        event_type = "status_paused" if status == "paused" else "status_activated"
        db.add(
            MlItemEvent(
                event_type=event_type,
                item_id=mla,
                observed_at=since,
                change_log_id=log.id,
                dedupe_key=f"{mla}:{event_type}:{since.isoformat()}".encode(),
            )
        )
    db.flush()


def _deletions(db, item_id: int) -> list[ClasicaPriceDeletion]:
    return db.query(ClasicaPriceDeletion).filter(ClasicaPriceDeletion.item_id == item_id).all()


class TestNoStockCondition:
    def test_n_days_without_stock_deletes_the_clasica_price_and_keeps_a_copy(self, db, rule, _recompute_calls):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)

        result = service.run_auto_delete(db, TODAY, NOW)

        assert result["deleted"] == 1
        db.refresh(pricing)
        assert pricing.precio_lista_ml is None
        assert pricing.precio_3_cuotas is None and pricing.precio_12_cuotas is None
        [deletion] = _deletions(db, 1)
        assert deletion.source == "auto"
        assert deletion.reasons == ["no_stock"]
        assert deletion.precio_lista_ml == 1500.0
        assert deletion.precio_6_cuotas == Decimal("1800.00")
        assert deletion.markup_calculado == 0.25
        assert deletion.kept_markup is None
        assert deletion.deleted_by is None
        [historial] = db.query(HistorialPrecio).filter(HistorialPrecio.producto_pricing_id == pricing.id).all()
        assert (historial.precio_anterior, historial.precio_nuevo) == (1500.0, None)
        assert {"item_ids": [1], "motivo": "clasica", "usuario_id": None, "web": False} in _recompute_calls

    def test_stock_on_one_day_of_the_window_keeps_the_price(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [2]})

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0
        assert _deletions(db, 1) == []

    def test_a_day_without_its_stock_photo_keeps_the_price(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, skip=(1,))

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

    def test_the_product_value_wins_over_the_global_one(self, db, rule):
        rule.stock_days = 10
        pricing = _product(db, 1)
        _product(db, OTHER)
        db.add(ClasicaAutoDeleteOverride(item_id=1, stock_days=2))
        _photos(db, 2)

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml is None

    def test_a_product_without_a_clasica_price_is_not_touched(self, db, rule):
        _product(db, 1, price=None)
        _product(db, OTHER)
        _photos(db, 3)

        assert service.run_auto_delete(db, TODAY, NOW)["deleted"] == 0
        assert _deletions(db, 1) == []


class TestPausedCondition:
    """OR: every publication paused for N1 days deletes the price even with stock."""

    def test_all_publications_paused_n1_days_with_stock_deletes_it(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [0, 1, 2]})
        _publication(db, 1, "MLA1", "paused", since=NOW - timedelta(days=6), first_seen=NOW - timedelta(days=60))
        _publication(db, 1, "MLA2", "paused", since=None, first_seen=NOW - timedelta(days=30))
        _publication(db, 1, "MLA3", "closed", since=NOW - timedelta(days=1), first_seen=NOW - timedelta(days=30))

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml is None
        assert _deletions(db, 1)[0].reasons == ["paused"]

    def test_both_conditions_are_both_reasons(self, db, rule):
        _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        _publication(db, 1, "MLA1", "paused", since=NOW - timedelta(days=6), first_seen=NOW - timedelta(days=60))

        service.run_auto_delete(db, TODAY, NOW)

        assert _deletions(db, 1)[0].reasons == ["no_stock", "paused"]

    def test_one_active_publication_keeps_the_price(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [0]})
        _publication(db, 1, "MLA1", "paused", since=NOW - timedelta(days=9), first_seen=NOW - timedelta(days=60))
        _publication(db, 1, "MLA2", "active", since=NOW - timedelta(days=9), first_seen=NOW - timedelta(days=60))

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

    def test_paused_for_less_than_n1_days_keeps_the_price(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [0]})
        _publication(db, 1, "MLA1", "paused", since=NOW - timedelta(days=4), first_seen=NOW - timedelta(days=60))

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

    def test_only_closed_publications_do_not_count_as_paused(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [0]})
        _publication(db, 1, "MLA1", "closed", since=NOW - timedelta(days=9), first_seen=NOW - timedelta(days=60))

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

    def test_the_product_paused_days_win_over_the_global_ones(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [0]})
        db.add(ClasicaAutoDeleteOverride(item_id=1, paused_days=2))
        _publication(db, 1, "MLA1", "paused", since=NOW - timedelta(days=3), first_seen=NOW - timedelta(days=60))

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml is None


def _sale(db, item_id: int, n: int, markup: str, *, cancelled: bool = False) -> None:
    db.add(
        MLVentaMetrica(
            id_operacion=item_id * 1000 + n,
            item_id=item_id,
            fecha_venta=NOW - timedelta(days=100 - n),
            cantidad=1,
            monto_total=Decimal("1000"),
            markup_porcentaje=Decimal(markup),
            is_cancelled=cancelled,
        )
    )


class TestActions:
    def test_average_markup_keeps_the_average_of_the_last_10_non_cancelled_operations(self, db, rule):
        rule.action = "average_markup"
        _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        _sale(db, 1, 1, "90.00")  # the 11th newest: left out
        for n in range(2, 12):
            _sale(db, 1, n, "10.00" if n % 2 else "20.00")
        _sale(db, 1, 12, "500.00", cancelled=True)
        db.flush()

        service.run_auto_delete(db, TODAY, NOW)

        [deletion] = _deletions(db, 1)
        assert deletion.action == "average_markup"
        assert deletion.kept_markup == Decimal("15.00")
        assert deletion.kept_markup_source == "average"
        assert deletion.average_sales_count == 10

    def test_average_markup_without_operations_keeps_none(self, db, rule):
        rule.action = "average_markup"
        _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)

        service.run_auto_delete(db, TODAY, NOW)

        [deletion] = _deletions(db, 1)
        assert (deletion.kept_markup, deletion.average_sales_count) == (None, 0)

    def test_safety_markup_keeps_the_product_value_over_the_global_one(self, db, rule):
        rule.action = "safety_markup"
        _product(db, 1)
        _product(db, 2)
        _product(db, OTHER)
        db.add(ClasicaAutoDeleteOverride(item_id=2, safety_markup=Decimal("35.5")))
        _photos(db, 3)

        service.run_auto_delete(db, TODAY, NOW)

        assert _deletions(db, 1)[0].kept_markup == Decimal("20.00")
        assert _deletions(db, 2)[0].kept_markup == Decimal("35.50")
        assert _deletions(db, 2)[0].kept_markup_source == "safety"

    def test_the_product_action_wins_over_the_global_one(self, db, rule):
        _product(db, 1)
        _product(db, OTHER)
        db.add(ClasicaAutoDeleteOverride(item_id=1, action="safety_markup"))
        _photos(db, 3)

        service.run_auto_delete(db, TODAY, NOW)

        assert _deletions(db, 1)[0].action == "safety_markup"


class TestRestore:
    def _deleted(self, db) -> tuple[ProductoPricing, ClasicaPriceDeletion]:
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        return pricing, _deletions(db, 1)[0]

    def test_restore_puts_the_prices_back(self, db, rule, admin_user):
        pricing, deletion = self._deleted(db)

        service.restore_deletion(db, deletion, admin_user.id)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0
        assert pricing.precio_9_cuotas == Decimal("1900.00")
        assert deletion.restored_at is not None and deletion.restored_by == admin_user.id

    def test_a_new_clasica_price_blocks_the_restore(self, db, rule, admin_user):
        pricing, deletion = self._deleted(db)
        pricing.precio_lista_ml = 1600.0
        db.flush()

        with pytest.raises(service.RestoreConflict, match="ya tiene precios nuevos"):
            service.restore_deletion(db, deletion, admin_user.id)

    def test_a_restored_deletion_cannot_be_restored_again(self, db, rule, admin_user):
        _pricing, deletion = self._deleted(db)
        service.restore_deletion(db, deletion, admin_user.id)

        with pytest.raises(service.RestoreConflict, match="ya fue restaurado"):
            service.restore_deletion(db, deletion, admin_user.id)


@pytest.fixture()
def _clasica_permission(db, rol_ventas, rol_admin, grant_permiso) -> None:
    grant_permiso(rol_ventas, "productos.editar_precio_clasica")
    grant_permiso(rol_admin, "productos.editar_precio_clasica")
    db.commit()


@pytest.mark.usefixtures("_clasica_permission")
class TestEndpoints:
    def test_set_rapido_zero_on_web_records_a_manual_deletion(self, client, auth_headers, db, active_user):
        _product(db, 1)
        db.commit()

        response = client.post(
            "/api/precios/set-rapido",
            params={"item_id": 1, "precio": 0, "lista_tipo": "web"},
            headers=auth_headers,
        )

        assert response.status_code == 200
        assert response.json()["precios_borrados"] is True
        [deletion] = _deletions(db, 1)
        assert (deletion.source, deletion.action, deletion.reasons) == ("manual", "delete", [])
        assert deletion.deleted_by == active_user.id
        assert deletion.precio_lista_ml == 1500.0

    def test_set_rapido_zero_on_pvp_records_no_clasica_deletion(self, client, auth_headers, db):
        pricing = _product(db, 1)
        pricing.precio_pvp = Decimal("1200.00")
        db.commit()

        response = client.post(
            "/api/precios/set-rapido",
            params={"item_id": 1, "precio": 0, "lista_tipo": "pvp"},
            headers=auth_headers,
        )

        assert response.status_code == 200
        db.refresh(pricing)
        assert pricing.precio_pvp is None
        assert pricing.precio_lista_ml == 1500.0
        assert _deletions(db, 1) == []

    def test_the_global_rule_is_saved_by_admins_only(self, client, auth_headers, admin_auth_headers, db, rule):
        db.commit()
        body = {"stock_days": 15, "paused_days": 7, "action": "safety_markup", "safety_markup": 18.5}

        assert client.put("/api/clasica-auto-delete/settings", json=body, headers=auth_headers).status_code == 403
        response = client.put("/api/clasica-auto-delete/settings", json=body, headers=admin_auth_headers)

        assert response.status_code == 200
        assert {k: response.json()[k] for k in body} == body
        read = client.get("/api/clasica-auto-delete/settings", headers=auth_headers).json()
        assert (read["stock_days"], read["paused_days"], read["action"]) == (15, 7, "safety_markup")

    def test_product_values_override_and_all_null_returns_to_global(self, client, auth_headers, db, rule):
        _product(db, 1)
        db.commit()
        url = "/api/clasica-auto-delete/products/1"

        saved = client.put(
            url,
            json={"stock_days": 10, "paused_days": None, "action": None, "safety_markup": None},
            headers=auth_headers,
        )

        assert saved.status_code == 200
        assert saved.json()["override"]["stock_days"] == 10
        assert saved.json()["effective"] == {
            "stock_days": 10,
            "paused_days": 5,
            "action": "delete",
            "safety_markup": 20.0,
        }
        cleared = client.put(
            url,
            json={"stock_days": None, "paused_days": None, "action": None, "safety_markup": None},
            headers=auth_headers,
        )
        assert cleared.json()["effective"]["stock_days"] == 3
        assert db.get(ClasicaAutoDeleteOverride, 1) is None

    def test_restore_endpoint_answers_409_when_a_new_price_exists(self, client, auth_headers, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        [deletion] = _deletions(db, 1)
        listed = client.get("/api/clasica-auto-delete/deletions", headers=auth_headers).json()
        assert [(d["id"], d["reasons"], d["can_restore"]) for d in listed["items"]] == [
            (deletion.id, ["no_stock"], True)
        ]
        pricing.precio_lista_ml = 1600.0
        db.commit()

        response = client.post(f"/api/clasica-auto-delete/deletions/{deletion.id}/restore", headers=auth_headers)

        assert response.status_code == 409
        assert "ya tiene precios nuevos" in response.json()["error"]["message"]

    def test_restore_endpoint_puts_the_price_back(self, client, auth_headers, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        [deletion] = _deletions(db, 1)

        response = client.post(f"/api/clasica-auto-delete/deletions/{deletion.id}/restore", headers=auth_headers)

        assert response.status_code == 200
        assert response.json()["restored_at"] is not None
        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0


class TestVerifierFindings:
    """Independent verification advisories fixed in this PR (A1-A4)."""

    def test_a_restored_price_is_not_deleted_again_until_the_rule_holds_after_the_restore(self, db, rule, admin_user):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 6)
        service.run_auto_delete(db, TODAY - timedelta(days=3), NOW - timedelta(days=3))
        [deletion] = _deletions(db, 1)
        service.restore_deletion(db, deletion, admin_user.id)
        deletion.restored_at = NOW - timedelta(days=3)
        db.flush()

        # The next morning the product still has no stock: the 3-day count restarted at the restore.
        service.run_auto_delete(db, TODAY - timedelta(days=2), NOW - timedelta(days=2))
        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

        # Three full days without stock after the restore: deleted again.
        service.run_auto_delete(db, TODAY, NOW)
        db.refresh(pricing)
        assert pricing.precio_lista_ml is None
        assert len(_deletions(db, 1)) == 2

    def test_an_active_publication_known_only_to_the_erp_keeps_the_price(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [0]})
        _publication(db, 1, "MLA1", "paused", since=NOW - timedelta(days=9), first_seen=NOW - timedelta(days=60))
        db.add(MlItem(item_id="MLA2", status="active", first_seen_at=NOW - timedelta(days=60)))
        db.add(MercadoLibreItemPublicado(mlp_id=1, item_id=1, mlp_publicationID="MLA2"))
        db.flush()

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

    def test_a_new_cuota_price_blocks_the_restore(self, db, rule, admin_user):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        [deletion] = _deletions(db, 1)
        pricing.precio_6_cuotas = Decimal("2100.00")
        db.flush()

        with pytest.raises(service.RestoreConflict, match="ya tiene precios nuevos"):
            service.restore_deletion(db, deletion, admin_user.id)
        db.refresh(pricing)
        assert pricing.precio_6_cuotas == Decimal("2100.00")

    def test_restore_puts_every_deleted_price_back_exactly(self, db, rule, admin_user):
        pricing = _product(db, 1)
        pricing.precio_web_transferencia = Decimal("1400.00")
        _product(db, OTHER)
        _photos(db, 3)
        before = {c: getattr(pricing, c) for c in service._PRICE_COLUMNS}

        service.run_auto_delete(db, TODAY, NOW)
        db.refresh(pricing)
        assert all(getattr(pricing, c) is None for c in service._PRICE_COLUMNS)
        service.restore_deletion(db, _deletions(db, 1)[0], admin_user.id)

        db.refresh(pricing)
        assert {c: getattr(pricing, c) for c in service._PRICE_COLUMNS} == before

    def test_a_product_action_with_no_safety_value_uses_the_global_safety_markup(self, db, rule):
        _product(db, 1)
        _product(db, OTHER)
        db.add(ClasicaAutoDeleteOverride(item_id=1, action="safety_markup", safety_markup=None))
        _photos(db, 3)

        service.run_auto_delete(db, TODAY, NOW)

        assert _deletions(db, 1)[0].kept_markup == Decimal("20.00")

    def test_the_job_recomputes_once_per_chunk_and_stops_at_the_deadline(self, db, rule, _recompute_calls):
        _product(db, 1)
        _product(db, 2)
        _product(db, OTHER)
        _photos(db, 3)

        stopped = service.run_auto_delete(db, TODAY, NOW, deadline=datetime.now(UTC) - timedelta(seconds=1))
        assert (stopped["deleted"], stopped["stopped_at_deadline"]) == (0, True)
        assert _deletions(db, 1) == []

        result = service.run_auto_delete(db, TODAY, NOW, deadline=datetime.now(UTC) + timedelta(minutes=5))
        assert (result["deleted"], result["stopped_at_deadline"]) == (2, False)
        assert [c["item_ids"] for c in _recompute_calls] == [[1, 2]]
