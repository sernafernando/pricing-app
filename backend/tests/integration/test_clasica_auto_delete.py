"""Automatic Clásica price deletion (odd/tasks/clasica-auto-delete.md, S1-S4).

The rule: N days without stock OR every non-closed ML publication paused for N1 days; global values with per-product
overrides; the action only deletes, or sets the price again at the average markup of the last 10 ML operations or at the
safety markup, with an origin badge (S7); every deletion (automatic or the manual set-rapido precio=0) keeps a copy
that Restaurar puts back once the product is OK again (owner, 21/12).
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
from app.models.ml_publications import MlChangeLog, MlItem, MlItemEvent, MlItemProductLink, MlItemSalePrice
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_venta_metrica import MLVentaMetrica
from app.models.producto import HistorialPrecio, ProductoERP, ProductoPricing, TipoMoneda
from app.models.producto_precio_origen import ProductoPrecioOrigen
from app.models.stock_diario import StockDiario
from app.models.usuario import Usuario
from app.services import clasica_auto_delete as service
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)
from tests.integration.test_pricing_manual_origen import _PatchedPricingDeps
from tests.integration.test_productos_ppp import _guard_incompatible_raw_sql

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


def _status_event(db, mla: str, event_type: str, at: datetime) -> None:
    log = MlChangeLog(
        resource_type="item", entity_id=mla, item_id=mla, observed_at=at, changed_paths=["status"], changes={}
    )
    db.add(log)
    db.flush()
    db.add(
        MlItemEvent(
            event_type=event_type,
            item_id=mla,
            observed_at=at,
            change_log_id=log.id,
            dedupe_key=f"{mla}:{event_type}:{at.isoformat()}".encode(),
        )
    )
    db.flush()


def _publication(db, item_id: int, mla: str, status: str, *, since: datetime | None, first_seen: datetime) -> None:
    db.add(MlPublicationLink(mla=mla, item_id=item_id))
    db.add(MlItem(item_id=mla, status=status, first_seen_at=first_seen))
    if since is not None:
        _status_event(db, mla, "status_paused" if status == "paused" else "status_activated", since)
    db.flush()


def _back_ok(db, item_id: int) -> None:
    """The product has stock again (Restaurar is only allowed once it meets neither condition)."""
    db.get(ProductoERP, item_id).stock = 4
    db.flush()


class _Seen(list):
    """The markups `prices_at_markup` got, plus the shipping cost of each call in `envios`."""

    def __init__(self) -> None:
        super().__init__()
        self.envios: list[float] = []


@pytest.fixture()
def reprice(monkeypatch) -> list[float]:
    """The Clásica price at a markup is `clasica_reprice` (tested below); here 1000 * (1 + markup%)."""
    seen = _Seen()
    envios_seen = seen.envios
    monkeypatch.setattr(service, "resolver_costos_envio_batch", lambda db, ids: {i: 321.0 for i in ids if i == 1})

    def fake(db, producto, pricing, markup_pct, costo_ars, costo_envio, contexto):
        seen.append(markup_pct)
        envios_seen.append(costo_envio)
        price = round(1000 * (1 + markup_pct / 100))
        return {"precio_lista_ml": float(price), "precio_3_cuotas": float(price + 100)}

    monkeypatch.setattr(service, "prices_at_markup", fake)
    return seen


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


def _saved(db, item_id: int, at: datetime, *, origen: str = "manual") -> None:
    """The Clásica column's current origin row, as every price writer leaves it."""
    db.add(ProductoPrecioOrigen(item_id=item_id, column_key="precio_lista_ml", origen=origen, fecha=at))
    db.flush()


def _historial(
    db,
    pricing: ProductoPricing,
    at: datetime,
    price: float | None,
    *,
    motivo: str,
    by_person: bool = True,
    anterior: float = 1200.0,
) -> None:
    db.add(
        HistorialPrecio(
            producto_pricing_id=pricing.id,
            precio_anterior=anterior,
            precio_nuevo=price,
            usuario_id=db.query(Usuario.id).limit(1).scalar() if by_person else None,
            motivo=motivo,
            timestamp=at,
        )
    )
    db.flush()


@pytest.mark.usefixtures("admin_user")
class TestSavedAfterThePause:
    """Owner 23/12: "si el precio se puso después de pausado debería persistir"."""

    def _paused_product(self, db, *, since: datetime | None, first_seen: datetime | None = None) -> ProductoPricing:
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [0, 1, 2]})
        _publication(db, 1, "MLA1", "paused", since=since, first_seen=first_seen or NOW - timedelta(days=60))
        return pricing

    def _runs(self, db, pricing: ProductoPricing) -> dict:
        result = service.run_auto_delete(db, TODAY, NOW)
        db.refresh(pricing)
        return result

    def test_a_price_saved_before_the_pause_is_deleted(self, db, rule):
        pricing = self._paused_product(db, since=NOW - timedelta(days=9))
        _saved(db, 1, NOW - timedelta(days=10))

        assert self._runs(db, pricing)["kept_saved_after_pause"] == 0
        assert pricing.precio_lista_ml is None
        assert _deletions(db, 1)[0].reasons == ["paused"]

    def test_a_price_saved_after_the_pause_persists(self, db, rule):
        pricing = self._paused_product(db, since=NOW - timedelta(days=9))
        _saved(db, 1, NOW - timedelta(days=8))

        result = self._runs(db, pricing)

        assert pricing.precio_lista_ml == 1500.0
        assert (result["paused"], result["kept_saved_after_pause"], result["deleted"]) == (0, 1, 0)

    @pytest.mark.parametrize(("minutes", "kept"), [(-1, False), (0, False), (1, True)])
    def test_the_same_day_compares_the_exact_time(self, db, rule, minutes, kept):
        since = NOW - timedelta(days=9)
        pricing = self._paused_product(db, since=since)
        _saved(db, 1, since + timedelta(minutes=minutes))

        self._runs(db, pricing)

        assert (pricing.precio_lista_ml is not None) is kept

    @pytest.mark.parametrize(("saved_days_ago", "kept"), [(12, False), (7, True)])
    def test_with_several_publications_the_last_one_paused_counts(self, db, rule, saved_days_ago, kept):
        pricing = self._paused_product(db, since=NOW - timedelta(days=20))
        _publication(db, 1, "MLA2", "paused", since=NOW - timedelta(days=9), first_seen=NOW - timedelta(days=60))
        _saved(db, 1, NOW - timedelta(days=saved_days_ago))

        self._runs(db, pricing)

        assert (pricing.precio_lista_ml is not None) is kept

    def test_reactivated_and_paused_again_counts_from_the_new_pause(self, db, rule):
        pricing = self._paused_product(db, since=NOW - timedelta(days=30))
        _saved(db, 1, NOW - timedelta(days=25))
        for event, days in (("status_activated", 20), ("status_paused", 10)):
            _status_event(db, "MLA1", event, NOW - timedelta(days=days))

        self._runs(db, pricing)

        assert pricing.precio_lista_ml is None

    @pytest.mark.parametrize(("saved_days_ago", "kept"), [(31, False), (29, True)])
    def test_without_a_status_event_the_pause_counts_from_when_it_was_first_seen(self, db, rule, saved_days_ago, kept):
        pricing = self._paused_product(db, since=None, first_seen=NOW - timedelta(days=30))
        _saved(db, 1, NOW - timedelta(days=saved_days_ago))

        self._runs(db, pricing)

        assert (pricing.precio_lista_ml is not None) is kept

    def test_a_price_nobody_saved_is_deleted(self, db, rule):
        """Written by the lowest-publication rule, not by a person."""
        pricing = self._paused_product(db, since=NOW - timedelta(days=9))
        _saved(db, 1, NOW - timedelta(days=8), origen="publicacion")

        self._runs(db, pricing)

        assert pricing.precio_lista_ml is None

    @pytest.mark.parametrize(("saved_days_ago", "kept"), [(10, False), (8, True)])
    def test_an_automatic_write_later_does_not_undo_the_persons_save(self, db, rule, saved_days_ago, kept):
        """Item 4920: saved by a person after the pause, then replaced by a promo that left no historial row."""
        pricing = self._paused_product(db, since=NOW - timedelta(days=9))
        _historial(db, pricing, NOW - timedelta(days=saved_days_ago), 1700.0, motivo="Seteo por markup")
        _saved(db, 1, NOW - timedelta(days=7), origen="promo")

        self._runs(db, pricing)

        assert (pricing.precio_lista_ml is not None) is kept

    def test_an_automatic_write_alone_does_not_count(self, db, rule):
        pricing = self._paused_product(db, since=NOW - timedelta(days=9))
        _historial(db, pricing, NOW - timedelta(days=8), 1500.0, motivo="Precio Clásica = publicación", by_person=False)
        _saved(db, 1, NOW - timedelta(days=8), origen="publicacion")

        self._runs(db, pricing)

        assert pricing.precio_lista_ml is None

    def test_a_quick_edit_counts_only_when_its_price_was_the_clasica(self, db, rule):
        """A quick edit of PVP leaves the same historial row as one of Clásica, with the PVP price."""
        clasica, pvp, replaced = (_product(db, item_id) for item_id in (1, 2, 3))
        at = NOW - timedelta(days=8)
        for pricing, price in ((clasica, 1500.0), (pvp, 2500.0), (replaced, 1700.0)):
            _historial(db, pricing, at, price, motivo="Edición rápida")
        _historial(
            db, replaced, NOW - timedelta(days=7), 1500.0, motivo="Precio Clásica", by_person=False, anterior=1700.0
        )

        assert service.clasica_saved_at(db, [1, 2, 3]) == {1: at, 3: at}

    def test_a_deletion_after_the_save_cancels_it(self, db, rule):
        pricing = _product(db, 1)
        _historial(db, pricing, NOW - timedelta(days=8), 1500.0, motivo="Seteo por markup")
        _historial(db, pricing, NOW - timedelta(days=7), None, motivo="Edición rápida")

        assert service.clasica_saved_at(db, [1]) == {}

    def test_the_newest_of_the_origin_and_the_historial_counts(self, db, rule):
        first, second = _product(db, 1), _product(db, 2)
        for pricing, days in ((first, 8), (second, 6)):
            _historial(db, pricing, NOW - timedelta(days=days), 1500.0, motivo="Acción masiva markup ML Clásica")
            _saved(db, pricing.item_id, NOW - timedelta(days=7))

        assert service.clasica_saved_at(db, [1, 2]) == {1: NOW - timedelta(days=7), 2: NOW - timedelta(days=6)}

    def test_the_other_rules_still_delete_it(self, db, rule):
        rule.unchanged_days = 90
        pricing = self._paused_product(db, since=NOW - timedelta(days=200))
        _saved(db, 1, NOW - timedelta(days=100))
        _variation(db, pricing, NOW - timedelta(days=100))

        assert self._runs(db, pricing)["kept_saved_after_pause"] == 0

        assert pricing.precio_lista_ml is None
        assert _deletions(db, 1)[0].reasons == ["unchanged"]

    def test_a_deletion_by_stock_does_not_name_the_pause(self, db, rule):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        _publication(db, 1, "MLA1", "paused", since=NOW - timedelta(days=9), first_seen=NOW - timedelta(days=60))
        _saved(db, 1, NOW - timedelta(days=8))

        assert self._runs(db, pricing)["kept_saved_after_pause"] == 0

        assert pricing.precio_lista_ml is None
        assert _deletions(db, 1)[0].reasons == ["no_stock"]

    def test_restaurar_counts_as_saving_the_price(self, db, rule, admin_user):
        """Deleted before the pause and restored after it: the restored price persists."""
        pricing = _product(db, 1)
        _product(db, OTHER)
        deletion = service.delete_clasica_prices(db, pricing, source="manual", user_id=admin_user.id, motivo="x")
        _back_ok(db, 1)
        service.restore_deletion(db, deletion, admin_user.id, NOW)
        restored_at = datetime.now(UTC)
        _publication(
            db, 1, "MLA1", "paused", since=deletion.deleted_at, first_seen=deletion.deleted_at - timedelta(days=60)
        )

        later = restored_at + timedelta(days=10)
        since = service.all_paused_since(db, service.effective_rules(db, [1]), later)
        assert 1 in since
        assert service.items_paused_unrenewed(db, since) == set()

    def test_restaurar_stays_disabled_while_all_are_paused(self, db, rule, admin_user):
        """Owner 21/12: the deletion's own mark is not a price saved after the pause."""
        self._paused_product(db, since=NOW - timedelta(days=9))
        service.run_auto_delete(db, TODAY, NOW)
        _back_ok(db, 1)

        assert "pausadas" in service.restore_triggers(db, [1], NOW)[1]

    def test_a_price_typed_on_the_screen_after_the_pause_persists(
        self, client, auth_headers, db, rule, _clasica_permission
    ):
        self._paused_product(db, since=NOW - timedelta(days=9))
        db.commit()

        with _PatchedPricingDeps():
            response = client.post(
                "/api/precios/set-rapido",
                params={"item_id": 1, "precio": 1600, "lista_tipo": "web"},
                headers=auth_headers,
            )

        assert response.status_code == 200, response.text
        since = service.all_paused_since(db, service.effective_rules(db, [1]), datetime.now(UTC))
        assert 1 in since
        assert service.items_paused_unrenewed(db, since) == set()


def _sale(db, item_id: int, n: int, markup: str, *, cancelled: bool = False, tipo_lista: str = "gold_special") -> None:
    db.add(
        MLVentaMetrica(
            id_operacion=item_id * 1000 + n,
            item_id=item_id,
            fecha_venta=NOW - timedelta(days=100 - n),
            cantidad=1,
            monto_total=Decimal("1000"),
            markup_porcentaje=Decimal(markup),
            is_cancelled=cancelled,
            tipo_lista=tipo_lista,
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

    def test_average_markup_uses_only_clasica_operations(self, db, rule):
        """Owner 21/12: "debería ser sobre el de clásica" -> Premium (gold_pro) sales are left out."""
        rule.action = "average_markup"
        _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        _sale(db, 1, 1, "10.00")
        _sale(db, 1, 2, "30.00")
        for n in range(3, 15):
            _sale(db, 1, n, "90.00", tipo_lista="gold_pro")  # newer, but Premium
        db.flush()

        service.run_auto_delete(db, TODAY, NOW)

        [deletion] = _deletions(db, 1)
        assert (deletion.kept_markup, deletion.kept_markup_source, deletion.average_sales_count) == (
            Decimal("20.00"),
            "average",
            2,
        )

    def test_average_markup_without_clasica_operations_falls_back_to_the_safety_markup(self, db, rule):
        rule.action = "average_markup"
        _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        _sale(db, 1, 1, "55.00", tipo_lista="gold_pro")
        db.flush()

        service.run_auto_delete(db, TODAY, NOW)

        [deletion] = _deletions(db, 1)
        assert deletion.action == "average_markup"
        assert (deletion.kept_markup, deletion.kept_markup_source, deletion.average_sales_count) == (
            Decimal("20.00"),
            "safety",
            0,
        )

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
        _back_ok(db, 1)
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

    def test_a_negative_safety_markup_is_refused_with_a_clear_422(
        self, client, admin_auth_headers, auth_headers, db, rule
    ):
        _product(db, 1)
        db.commit()
        body = {"stock_days": 30, "paused_days": 30, "action": "safety_markup", "safety_markup": -5}

        global_response = client.put("/api/clasica-auto-delete/settings", json=body, headers=admin_auth_headers)
        product_response = client.put(
            "/api/clasica-auto-delete/products/1", json={"safety_markup": -0.5}, headers=auth_headers
        )

        for response in (global_response, product_response):
            assert response.status_code == 422
            assert "El markup de seguridad no puede ser negativo." in response.text
        db.refresh(rule)
        assert rule.safety_markup == Decimal("20")
        assert db.get(ClasicaAutoDeleteOverride, 1) is None

    def test_a_zero_safety_markup_is_accepted(self, client, admin_auth_headers, db, rule):
        body = {"stock_days": 30, "paused_days": 30, "action": "safety_markup", "safety_markup": 0}

        response = client.put("/api/clasica-auto-delete/settings", json=body, headers=admin_auth_headers)

        assert response.status_code == 200, response.text
        assert response.json()["safety_markup"] == 0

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
            "unchanged_days": 90,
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
        _back_ok(db, 1)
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
        _back_ok(db, 1)

        response = client.post(f"/api/clasica-auto-delete/deletions/{deletion.id}/restore", headers=auth_headers)

        assert response.status_code == 200
        assert response.json()["restored_at"] is not None
        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0


class TestVerifierFindings:
    """Independent verification advisories fixed in this PR (A1-A4)."""

    def test_counters_are_continuous_days_with_no_restore_exclusion(self, db, rule, admin_user):
        """Owner 21/12: no counter reset after Restaurar; the N days are the last N photographed days, as always."""
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 6, with_stock={1: [0]})
        service.run_auto_delete(db, TODAY - timedelta(days=3), NOW - timedelta(days=3))
        [deletion] = _deletions(db, 1)
        _back_ok(db, 1)
        service.restore_deletion(db, deletion, admin_user.id, NOW - timedelta(days=1))
        deletion.restored_at = NOW - timedelta(days=1)
        db.get(ProductoERP, 1).stock = 0
        db.flush()

        # Today it had stock again (photo offset 0): no deletion.
        service.run_auto_delete(db, TODAY, NOW)
        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

        # Without any restore exclusion: the next run over 3 days without stock deletes it right away.
        service.run_auto_delete(db, TODAY - timedelta(days=1), NOW - timedelta(days=1))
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
        _back_ok(db, 1)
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
        _back_ok(db, 1)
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


@pytest.mark.usefixtures("_clasica_permission")
class TestOwnerRestoreRule:
    """Owner 21/12: "si lo restauran es porque volvió a estar ok" -> Restaurar only when NEITHER condition holds."""

    def test_without_stock_restore_is_disabled_with_the_reason(self, db, rule, admin_user):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        [deletion] = _deletions(db, 1)

        with pytest.raises(service.RestoreConflict, match="Sin stock"):
            service.restore_deletion(db, deletion, admin_user.id, NOW)
        db.refresh(pricing)
        assert pricing.precio_lista_ml is None and deletion.restored_at is None

    def test_full_stock_in_todays_photo_counts_as_stock(self, db, rule, admin_user):
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 4, with_stock={1: [0]})
        service.run_auto_delete(db, TODAY - timedelta(days=1), NOW - timedelta(days=1))
        [deletion] = _deletions(db, 1)

        service.restore_deletion(db, deletion, admin_user.id, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

    def test_an_old_full_photo_is_not_stock_now(self, db, rule, admin_user):
        _product(db, 1)
        _product(db, OTHER)
        _photos(db, 5, with_stock={1: [4]})  # Full stock 4 days ago only; today's photo has none
        service.run_auto_delete(db, TODAY, NOW)
        [deletion] = _deletions(db, 1)

        with pytest.raises(service.RestoreConflict, match="Sin stock"):
            service.restore_deletion(db, deletion, admin_user.id, NOW)

    def test_all_publications_paused_n1_days_disables_restore_even_with_stock(self, db, rule, admin_user):
        _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3, with_stock={1: [0, 1, 2]})
        _publication(db, 1, "MLA1", "paused", since=NOW - timedelta(days=9), first_seen=NOW - timedelta(days=60))
        service.run_auto_delete(db, TODAY, NOW)
        [deletion] = _deletions(db, 1)
        _back_ok(db, 1)

        with pytest.raises(service.RestoreConflict, match="pausadas"):
            service.restore_deletion(db, deletion, admin_user.id, NOW)

    def test_the_list_shows_why_restore_is_disabled(self, client, auth_headers, db, rule):
        _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        db.commit()

        [item] = client.get("/api/clasica-auto-delete/deletions", headers=auth_headers).json()["items"]

        assert item["can_restore"] is False
        assert item["restore_blocked_reason"].startswith("Sin stock")


@pytest.fixture()
def _listing_permission(db, rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "productos.ver")
    grant_permiso(rol_ventas, "productos.ver_info_pricing")
    db.commit()


@pytest.mark.usefixtures("_clasica_permission", "_listing_permission")
class TestKeptMarkupSetsThePrice:
    """Owner addition 21/12 (S3/S7): the kept markup sets the Clásica price, with an origin badge."""

    def test_safety_markup_sets_the_price_and_records_its_origin(self, db, rule, reprice, _recompute_calls):
        rule.action = "safety_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)

        result = service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        [deletion] = _deletions(db, 1)
        assert reprice == [20.0]
        assert (pricing.precio_lista_ml, pricing.precio_3_cuotas) == (1200.0, Decimal("1300.00"))
        assert pricing.precio_6_cuotas is None  # a cuota the markup could not price stays empty
        assert (deletion.precio_lista_ml, deletion.new_price) == (1500.0, 1200.0)
        assert pricing.clasica_origin_deletion_id == deletion.id
        assert (result["deleted"], result["repriced"]) == (1, 1)
        assert _recompute_calls == [
            {"item_ids": [1], "motivo": _recompute_calls[0]["motivo"], "usuario_id": None, "web": True}
        ]
        motivos = [
            h.motivo for h in db.query(HistorialPrecio).filter(HistorialPrecio.producto_pricing_id == pricing.id)
        ]
        assert motivos[-1] == "Precio Clásica por markup de seguridad (borrado automático)"

        origin = service.clasica_origins(db, [pricing])[1]
        assert (origin["kind"], origin["markup"], origin["price"], origin["reasons"]) == (
            "safety",
            20.0,
            1200.0,
            ["no_stock"],
        )

    def test_the_shipping_cost_comes_from_the_chunk_batch_with_the_erp_fallback(self, db, rule, reprice):
        rule.action = "safety_markup"
        _product(db, 1)
        _product(db, 2)
        db.get(ProductoERP, 2).envio = 55.0
        _product(db, OTHER)
        _photos(db, 3)

        service.run_auto_delete(db, TODAY, NOW)

        assert reprice.envios == [321.0, 55.0]  # item 1: real ML cost from the batch; item 2: ERP envio

    def test_restore_re_queues_tn_when_it_removes_a_web_price_the_rule_set(
        self, db, rule, reprice, admin_user, monkeypatch
    ):
        queued: list[list[int]] = []
        monkeypatch.setattr(service, "encolar_tn", lambda db, ids, motivo: queued.append(list(ids)))
        rule.action = "safety_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        pricing.precio_web_transferencia = Decimal("1150.00")  # what the web=True recompute left
        _back_ok(db, 1)

        service.restore_deletion(db, _deletions(db, 1)[0], admin_user.id, NOW)

        db.refresh(pricing)
        assert pricing.precio_web_transferencia is None
        assert queued == [[1]]

    def test_average_markup_sets_the_price_with_the_average(self, db, rule, reprice):
        rule.action = "average_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        _sale(db, 1, 1, "10.00")
        _sale(db, 1, 2, "30.00")
        db.flush()

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert reprice == [20.0]
        assert pricing.precio_lista_ml == 1200.0
        assert service.clasica_origins(db, [pricing])[1]["kind"] == "average"

    def test_average_without_clasica_operations_sets_the_price_at_the_safety_markup(self, db, rule, reprice):
        rule.action = "average_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert reprice == [20.0]
        assert pricing.precio_lista_ml == 1200.0
        origin = service.clasica_origins(db, [pricing])[1]
        assert (origin["kind"], origin["average_fallback"]) == ("safety", True)

    def test_a_price_set_by_the_rule_is_not_deleted_again_the_next_day(self, db, rule, reprice):
        rule.action = "safety_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert len(_deletions(db, 1)) == 1
        assert pricing.precio_lista_ml == 1200.0

    def test_any_later_price_write_drops_the_badge(self, db, rule, reprice):
        rule.action = "safety_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)

        pricing.precio_lista_ml = 1250.0  # a write by any path that does not clear the column
        db.flush()

        assert service.clasica_origins(db, [pricing]) == {}

    def test_a_manual_set_rapido_price_clears_the_origin(self, client, auth_headers, db, rule, reprice):
        rule.action = "safety_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        db.commit()
        _guard_incompatible_raw_sql(db)
        listed = client.get("/api/productos?page=1&page_size=10", headers=auth_headers).json()
        row = next(p for p in listed["productos"] if p["item_id"] == 1)
        assert (row["clasica_origin"]["kind"], row["clasica_origin"]["markup"]) == ("safety", 20.0)
        assert next(p for p in listed["productos"] if p["item_id"] == OTHER)["clasica_origin"] is None
        detalle = client.get("/api/productos/1/detalle", headers=auth_headers)
        assert detalle.status_code == 200, detalle.text
        assert detalle.json()["pricing"]["clasica_origin"]["kind"] == "safety"

        with _PatchedPricingDeps():
            response = client.post(
                "/api/precios/set-rapido",
                params={"item_id": 1, "precio": 1300, "lista_tipo": "web"},
                headers=auth_headers,
            )

        assert response.status_code == 200, response.text
        db.refresh(pricing)
        assert pricing.clasica_origin_deletion_id is None

    def test_a_pvp_edit_keeps_the_clasica_origin(self, client, auth_headers, db, rule, reprice):
        rule.action = "safety_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        db.commit()
        origin = pricing.clasica_origin_deletion_id

        with _PatchedPricingDeps():
            response = client.post(
                "/api/precios/set-rapido",
                params={"item_id": 1, "precio": 1300, "lista_tipo": "pvp"},
                headers=auth_headers,
            )

        assert response.status_code == 200, response.text
        db.refresh(pricing)
        assert origin is not None and pricing.clasica_origin_deletion_id == origin
        assert pricing.precio_lista_ml == 1200.0
        assert service.clasica_origins(db, [pricing])[1]["kind"] == "safety"

    def test_restore_may_replace_the_rules_own_price(self, db, rule, reprice, admin_user):
        rule.action = "safety_markup"
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        service.run_auto_delete(db, TODAY, NOW)
        _back_ok(db, 1)

        service.restore_deletion(db, _deletions(db, 1)[0], admin_user.id, NOW)

        db.refresh(pricing)
        assert (pricing.precio_lista_ml, pricing.clasica_origin_deletion_id) == (1500.0, None)


def _variation(db, pricing: ProductoPricing, at: datetime, *, anterior: float = 1400.0, nuevo: float = 1500.0) -> None:
    db.add(
        HistorialPrecio(
            producto_pricing_id=pricing.id, precio_anterior=anterior, precio_nuevo=nuevo, usuario_id=None, timestamp=at
        )
    )
    db.flush()


def _clasica_ad(
    db,
    item_id: int,
    mla: str,
    amount: float,
    *,
    status: str = "active",
    listing_type: str = "gold_special",
    match_status: str = "linked",
    promotion_id: str | None = None,
    moves: list[tuple[float | None, float | None, datetime]] | None = None,
    price_kind: str = "sale",
) -> None:
    """An ad linked to the product with the price the buyer pays now, and its (old, new, seen at) price events."""
    seen = NOW - timedelta(days=200)
    db.add(
        MlItemProductLink(
            item_id=mla,
            variation_id=0,
            source="sku_auto",
            match_status=match_status,
            producto_item_id=item_id,
            linked_at=seen,
        )
    )
    db.add(MlItem(item_id=mla, listing_type_id=listing_type, status=status, first_seen_at=seen))
    db.add(MlItemSalePrice(item_id=mla, amount=Decimal(str(amount)), promotion_id=promotion_id, first_seen_at=seen))
    for old, new, at in moves or []:
        log = MlChangeLog(
            resource_type="sale_price", entity_id=mla, item_id=mla, observed_at=at, changed_paths=["x"], changes={}
        )
        db.add(log)
        db.flush()
        db.add(
            MlItemEvent(
                event_type="price_changed",
                item_id=mla,
                price_kind=price_kind,
                old_value=old,
                new_value=new,
                observed_at=at,
                change_log_id=log.id,
                dedupe_key=f"{mla}:{price_kind}:{at.isoformat()}".encode(),
            )
        )
    db.flush()


class TestUnchangedCondition:
    """Owner 22/12: "sumarle a ese menú que se borre el precio si este no varía en n días" (odd/tasks/
    clasica-precio-mas-bajo.md, S3). The last variation is the newest of the product's latest historial row with a
    different price (without one, when the price was loaded) and the last move of the price the buyer pays in the ad
    our Clásica comes from, by a promo or by hand (owner 28/12)."""

    @pytest.fixture()
    def unchanged_rule(self, db, rule) -> ClasicaAutoDeleteSettings:
        rule.stock_days = 365
        rule.paused_days = 365
        rule.unchanged_days = 10
        db.flush()
        return rule

    def test_a_price_unchanged_for_n_days_is_deleted(self, db, unchanged_rule):
        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=11))

        result = service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml is None
        assert result["unchanged"] == 1
        [deletion] = _deletions(db, 1)
        assert (deletion.source, deletion.reasons) == ("auto", ["unchanged"])
        historial = db.query(HistorialPrecio).filter(HistorialPrecio.producto_pricing_id == pricing.id).all()
        assert sorted((h.precio_nuevo is None, h.motivo) for h in historial)[-1] == (True, "Borrado automático Clásica")

    def test_a_price_that_varied_within_n_days_is_kept(self, db, unchanged_rule):
        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=20))
        _variation(db, pricing, NOW - timedelta(days=3), anterior=1500.0, nuevo=1450.0)

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

    def test_a_historial_row_with_the_same_price_is_not_a_variation(self, db, unchanged_rule):
        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=30))
        _variation(db, pricing, NOW - timedelta(days=1), anterior=1500.0, nuevo=1500.0)

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml is None

    def test_without_a_variation_it_counts_from_when_the_price_was_loaded(self, db, unchanged_rule):
        """Owner 22/12: "que cuenten desde que se cargó el precio". No variation in the historial (none at all, or only
        rows with the same price): the date is the pricing row's last write (`fecha_modificacion`), never earlier
        than the load, so a price is never deleted before N days since it was loaded."""
        old = _product(db, 1)
        old.fecha_modificacion = NOW - timedelta(days=11)
        same_price_only = _product(db, 2)
        same_price_only.fecha_modificacion = NOW - timedelta(days=40)
        _variation(db, same_price_only, NOW - timedelta(days=40), anterior=1500.0, nuevo=1500.0)
        recent = _product(db, 3)
        recent.fecha_modificacion = NOW - timedelta(days=5)
        db.flush()

        result = service.run_auto_delete(db, TODAY, NOW)

        for pricing in (old, same_price_only, recent):
            db.refresh(pricing)
        assert (old.precio_lista_ml, same_price_only.precio_lista_ml, recent.precio_lista_ml) == (None, None, 1500.0)
        assert result["unchanged"] == 2

    def test_a_price_moved_by_a_promo_within_n_days_is_kept(self, db, unchanged_rule):
        """Owner 28/12: "tiene promo activa por lo que el cambio de precio se tuvo que hacer en un plazo no superior a un
        mes". The promo moved the ad, and our Clásica with it, but left no historial row (before #2823)."""
        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=58), nuevo=1300.0)
        _clasica_ad(db, 1, "MLA1", 1500.0, moves=[(1800.0, 1500.0, NOW - timedelta(days=2))])

        result = service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert (pricing.precio_lista_ml, result["unchanged"], result["deleted"]) == (1500.0, 0, 0)

    def test_the_n_days_count_from_the_ads_last_move(self, db, unchanged_rule):
        """Limits included: moved N days ago is old enough, one minute less is not. A promo that ends by itself moves
        the price too, and a loaded price with no historial row follows the same rule."""
        limit = NOW - timedelta(days=10)
        at_limit = _product(db, 1)
        inside = _product(db, 2)
        for pricing in (at_limit, inside):
            pricing.fecha_modificacion = NOW - timedelta(days=60)
        _clasica_ad(db, 1, "MLA1", 1500.0, moves=[(1300.0, 1500.0, limit)])
        _clasica_ad(db, 2, "MLA2", 1500.0, moves=[(1300.0, 1500.0, limit + timedelta(minutes=1))])

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(at_limit)
        db.refresh(inside)
        assert (at_limit.precio_lista_ml, inside.precio_lista_ml) == (None, 1500.0)

    def test_an_old_ad_move_does_not_shorten_a_newer_historial_date(self, db, unchanged_rule):
        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=3))
        _clasica_ad(db, 1, "MLA1", 1500.0, moves=[(1300.0, 1500.0, NOW - timedelta(days=40))])

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml == 1500.0

    def test_being_in_a_promo_without_a_price_move_does_not_renew(self, db, unchanged_rule):
        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=58))
        _clasica_ad(db, 1, "MLA1", 1500.0, promotion_id="P-1", moves=[(1800.0, 1500.0, NOW - timedelta(days=50))])
        _status_event(db, "MLA1", "promotion_activated", NOW - timedelta(days=2))

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml is None
        assert _deletions(db, 1)[0].reasons == ["unchanged"]

    def test_a_price_that_disappears_and_comes_back_the_same_did_not_move(self, db, unchanged_rule):
        """The price can go missing for a while (a paused ad): back at the same amount it did not move, back at another
        one it did."""
        same = _product(db, 1)
        other = _product(db, 2)
        for pricing in (same, other):
            _variation(db, pricing, NOW - timedelta(days=58))
        gone, back = NOW - timedelta(days=5), NOW - timedelta(days=2)
        _clasica_ad(db, 1, "MLA1", 1500.0, moves=[(1500.0, None, gone), (None, 1500.0, back)])
        _clasica_ad(db, 2, "MLA2", 1500.0, moves=[(1700.0, None, gone), (None, 1500.0, back)])

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(same)
        db.refresh(other)
        assert (same.precio_lista_ml, other.precio_lista_ml) == (None, 1500.0)

    @pytest.mark.parametrize(
        "ad",
        [
            {"mla": "MLA2", "amount": 1600.0},  # active, but dearer: our price does not come from it
            {"mla": "MLA2", "amount": 1400.0, "status": "paused"},
            {"mla": "MLA2", "amount": 1400.0, "listing_type": "gold_pro"},
            {"mla": "MLA2", "amount": 1400.0, "match_status": "conflict"},
        ],
    )
    def test_a_move_of_another_ad_does_not_count(self, db, unchanged_rule, ad):
        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=58))
        _clasica_ad(db, 1, "MLA1", 1500.0)
        _clasica_ad(db, 1, moves=[(1900.0, ad["amount"], NOW - timedelta(days=2))], **ad)

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml is None

    @pytest.mark.parametrize("price_kind", ["standard", "promotion"])
    def test_only_the_price_the_buyer_pays_counts(self, db, unchanged_rule, price_kind):
        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=58))
        _clasica_ad(db, 1, "MLA1", 1500.0, moves=[(1900.0, 1950.0, NOW - timedelta(days=2))], price_kind=price_kind)

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(pricing)
        assert pricing.precio_lista_ml is None

    def test_the_other_conditions_ignore_the_ads_move(self, db, unchanged_rule):
        """A moved price does not save a product without stock."""
        unchanged_rule.stock_days = 3
        pricing = _product(db, 1)
        _product(db, OTHER)
        _photos(db, 3)
        _variation(db, pricing, NOW - timedelta(days=58))
        _clasica_ad(db, 1, "MLA1", 1500.0, moves=[(1800.0, 1500.0, NOW - timedelta(days=2))])

        service.run_auto_delete(db, TODAY, NOW)

        assert _deletions(db, 1)[0].reasons == ["no_stock"]

    def test_the_global_rule_starts_on_with_90_days(self, db):
        """Owner 22/12: "que arranque prendida" and "arrancalo con 90 días": the default rule row has N2 = 90."""
        assert service.get_settings(db).unchanged_days == 90

    def test_the_product_value_wins_and_zero_turns_the_condition_off(self, db, unchanged_rule):
        longer = _product(db, 1)
        off = _product(db, 2)
        for pricing in (longer, off):
            _variation(db, pricing, NOW - timedelta(days=15))
        db.add(ClasicaAutoDeleteOverride(item_id=1, unchanged_days=20))
        db.add(ClasicaAutoDeleteOverride(item_id=2, unchanged_days=0))
        db.flush()

        service.run_auto_delete(db, TODAY, NOW)

        db.refresh(longer)
        db.refresh(off)
        assert (longer.precio_lista_ml, off.precio_lista_ml) == (1500.0, 1500.0)

    def test_a_deletion_marks_the_clasica_origin_manual(self, db, unchanged_rule):
        """So the lowest-publication rule does not put the deleted price straight back (S5)."""
        from app.models.producto_precio_origen import ProductoPrecioOrigen

        pricing = _product(db, 1)
        _variation(db, pricing, NOW - timedelta(days=11))

        service.run_auto_delete(db, TODAY, NOW)

        origin = (
            db.query(ProductoPrecioOrigen)
            .filter(ProductoPrecioOrigen.item_id == 1, ProductoPrecioOrigen.column_key == "precio_lista_ml")
            .one()
        )
        assert origin.origen == "manual"

    @pytest.mark.usefixtures("_clasica_permission")
    def test_the_settings_api_reads_and_saves_n(self, client, auth_headers, admin_auth_headers, db, rule):
        _product(db, 1)
        db.commit()
        body = {"stock_days": 15, "paused_days": 7, "unchanged_days": 45, "action": "delete", "safety_markup": 20}

        saved = client.put("/api/clasica-auto-delete/settings", json=body, headers=admin_auth_headers)
        product = client.put(
            "/api/clasica-auto-delete/products/1", json={"unchanged_days": 60}, headers=auth_headers
        ).json()

        assert saved.status_code == 200, saved.text
        read = client.get("/api/clasica-auto-delete/settings", headers=auth_headers)
        assert read.json()["unchanged_days"] == 45
        assert (product["override"]["unchanged_days"], product["effective"]["unchanged_days"]) == (60, 60)
        assert (
            client.put(
                "/api/clasica-auto-delete/settings", json={**body, "unchanged_days": -1}, headers=admin_auth_headers
            ).status_code
            == 422
        )
