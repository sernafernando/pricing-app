"""GBP list fallback of the TP cost (owner 21/12).

"los que no tienen costo tp hay que tomar el costo de lista de GBP, sin aplicar
SI ni PPP nada" + "tiene que usar el tipo de cambio de la venta": a TP-store
sale whose item was never on list 8 takes the item's GBP list cost (list 1,
`tb_item_cost_list_history.iclh_price`) in effect at the sale date, as stored,
and a USD one is converted with the rate frozen for THAT sale
(`ml_order_item_costos.tipo_cambio`). Stamped `lista_gbp`; list 8 always wins,
also when it shows up later. Scope: TP-store sales only.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

import pytest

from app.models.combo_componente import ComboComponente
from app.models.item_cost_list_history import ItemCostListHistory
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.tipo_cambio import TipoCambio
from app.scripts import backfill_tp_cost as script
from app.services.ml_orders_ingestion import tp_cost_resolver as resolver

ARS, USD = 1, 2
GAUSS_STORE, TP_STORE = 57997, 471846
_ids = iter(range(1, 10_000))


@pytest.fixture(autouse=True)
def _session_local(db, monkeypatch):
    class _NoCloseSession:
        def __init__(self, real):
            self._real = real

        def __getattr__(self, name):
            return getattr(self._real, name)

        def close(self):
            pass

    monkeypatch.setattr(script, "SessionLocal", lambda: _NoCloseSession(db))


@pytest.fixture(autouse=True)
def _base(db):
    db.add(ComboComponente(combo_item_id=99_000, componente_item_id=99_001, cantidad=1))
    db.add(MlTiendaOficial(store_id=GAUSS_STORE, nombre="Gauss", clave=None, orden=1, activa=True))
    db.add(MlTiendaOficial(store_id=TP_STORE, nombre="TP-Link", clave="tplink", orden=2, activa=True))
    db.flush()


def _venta(
    db,
    order_id: int,
    producto_item_id: int = 500,
    when: date = date(2026, 10, 15),
    store: Optional[int] = TP_STORE,
    moneda: str = "USD",
    tipo_cambio: Optional[str] = "1500",
    mla: Optional[str] = None,
    order_row: bool = True,
    **tp,
) -> str:
    mla = mla or f"MLA{order_id}{producto_item_id}"
    moment = datetime.combine(when, datetime.min.time(), tzinfo=timezone.utc)
    if order_row:
        db.add(MlOrdersOps(order_id=order_id, seller_id=1, date_created=moment, ml_last_updated=moment))
    if store is not None:
        db.add(MercadoLibreItemPublicado(mlp_id=next(_ids), mlp_publicationID=mla, mlp_official_store_id=store))
    db.add(
        MlOrderItemCosto(
            order_id=order_id,
            item_id=mla,
            # The NORMAL cost (costo SI here): never what the fallback takes.
            costo_origen=Decimal("7"),
            moneda=moneda,
            tipo_cambio=Decimal(tipo_cambio) if tipo_cambio is not None else None,
            costo_unitario_ars=Decimal("10500"),
            iva_pct=Decimal("21"),
            precio_unitario=Decimal("50000"),
            fuente="costo_si_pub",
            producto_item_id=producto_item_id,
            **tp,
        )
    )
    db.flush()
    return mla


def _hist(db, item_id: int, price, when: date, curr_id: int = USD, coslis_id: int = 1) -> None:
    db.add(
        ItemCostListHistory(
            iclh_id=next(_ids),
            comp_id=1,
            coslis_id=coslis_id,
            item_id=item_id,
            iclh_price=price,
            curr_id=curr_id,
            iclh_cd=datetime.combine(when, datetime.min.time()),
        )
    )
    db.flush()


def _rows(db, order_id: int):
    db.expire_all()
    return db.query(MlOrderItemCosto).filter_by(order_id=order_id).order_by(MlOrderItemCosto.id).all()


def _row(db, order_id: int) -> MlOrderItemCosto:
    (row,) = _rows(db, order_id)
    return row


def _assert_tp_null(row: MlOrderItemCosto) -> None:
    assert (row.costo_tp_unitario_ars, row.costo_tp_origen, row.costo_tp_fuente, row.costo_tp_at) == (
        None,
        None,
        None,
        None,
    )


class TestNoList8TakesTheGbpListCost:
    def test_the_list_cost_at_the_sale_raw_at_the_sales_own_rate(self, db):
        _venta(db, 1, tipo_cambio="1500")
        _hist(db, 500, "9.25", date(2026, 9, 1))
        _hist(db, 500, "11", date(2026, 11, 1))  # after the sale: never used
        db.add(TipoCambio(fecha=date(2026, 10, 15), moneda="USD", compra=1990, venta=2000))  # not the sale's
        db.commit()

        result = script.run_backfill(limit=None, dry_run=False)

        row = _row(db, 1)
        assert row.costo_tp_origen == Decimal("9.25")
        assert row.costo_tp_moneda == "USD"
        assert row.costo_tp_tipo_cambio == Decimal("1500")
        assert row.costo_tp_unitario_ars == Decimal("13875")
        assert row.costo_tp_fuente == resolver.FUENTE_TP_LISTA_GBP == "lista_gbp"
        assert row.costo_tp_at is not None
        assert (result.resolved, result.written) == (1, 1)
        assert result.written_by_fuente[resolver.FUENTE_TP_LISTA_GBP] == 1

    def test_the_wait_for_list_8s_first_price_never_holds_the_gbp_list(self, db, monkeypatch):
        """Nobody retries this fallback: a list-1 price loaded today is taken on entry."""
        monkeypatch.setattr(resolver, "ahora_local", lambda: datetime(2026, 10, 15, 12))
        _venta(db, 1)
        _hist(db, 500, "9.25", date(2026, 10, 15))
        db.commit()

        resolver.completar_lista_gbp(db, 1)

        assert _row(db, 1).costo_tp_fuente == resolver.FUENTE_TP_LISTA_GBP

    def test_two_sales_on_different_dates_use_their_own_rates(self, db):
        _venta(db, 1, when=date(2026, 9, 20), tipo_cambio="1400")
        _venta(db, 2, when=date(2026, 10, 20), tipo_cambio="1600")
        _hist(db, 500, "10", date(2026, 9, 1))
        db.commit()

        script.run_backfill(limit=None, dry_run=False)

        uno, dos = _row(db, 1), _row(db, 2)
        assert (uno.costo_tp_tipo_cambio, uno.costo_tp_unitario_ars) == (Decimal("1400"), Decimal("14000"))
        assert (dos.costo_tp_tipo_cambio, dos.costo_tp_unitario_ars) == (Decimal("1600"), Decimal("16000"))

    def test_an_ars_list_cost_is_taken_as_is_with_no_rate(self, db):
        _venta(db, 1)
        _hist(db, 500, "12345", date(2026, 9, 1), curr_id=ARS)
        db.commit()

        script.run_backfill(limit=None, dry_run=False)

        row = _row(db, 1)
        assert (row.costo_tp_origen, row.costo_tp_moneda, row.costo_tp_tipo_cambio, row.costo_tp_unitario_ars) == (
            Decimal("12345"),
            "ARS",
            None,
            Decimal("12345"),
        )

    def test_an_ars_costed_row_takes_the_rate_its_order_froze(self, db):
        """The row's own rate is NULL (its normal cost was ARS): the sale's rate
        is the one the order's other rows froze."""
        _venta(db, 1, producto_item_id=500, moneda="ARS", tipo_cambio=None)
        _venta(db, 1, producto_item_id=600, tipo_cambio="1550", order_row=False)
        _hist(db, 500, "10", date(2026, 9, 1))
        _hist(db, 600, "20", date(2026, 9, 1))
        db.commit()

        script.run_backfill(limit=None, dry_run=False)

        primero, segundo = _rows(db, 1)
        assert (primero.costo_tp_tipo_cambio, primero.costo_tp_unitario_ars) == (Decimal("1550"), Decimal("15500"))
        assert (segundo.costo_tp_tipo_cambio, segundo.costo_tp_unitario_ars) == (Decimal("1550"), Decimal("31000"))


class TestNeverGuessed:
    def test_a_usd_list_cost_on_a_sale_with_no_rate_stays_null_and_is_reported(self, db):
        _venta(db, 1, moneda="ARS", tipo_cambio=None)
        _hist(db, 500, "10", date(2026, 9, 1))
        db.add(TipoCambio(fecha=date(2026, 10, 15), moneda="USD", compra=1990, venta=2000))
        db.commit()

        result = script.run_backfill(limit=None, dry_run=False)

        _assert_tp_null(_row(db, 1))
        assert result.skipped[resolver.SKIP_SIN_TC_VENTA] == 1

    def test_neither_list_8_nor_list_1_stays_sin_costo(self, db):
        _venta(db, 1)
        db.commit()

        result = script.run_backfill(limit=None, dry_run=False)

        _assert_tp_null(_row(db, 1))
        assert result.skipped[resolver.SKIP_SIN_LISTA_GBP] == 1

    def test_a_non_tp_store_sale_never_takes_the_fallback(self, db):
        _venta(db, 1, store=GAUSS_STORE)
        _venta(db, 2, store=None)
        _hist(db, 500, "10", date(2026, 9, 1))
        db.commit()

        result = script.run_backfill(limit=None, dry_run=False)

        _assert_tp_null(_row(db, 1))
        _assert_tp_null(_row(db, 2))
        assert result.skipped[resolver.SKIP_FUERA_CATALOGO] == 2

    def test_dry_run_counts_and_writes_nothing(self, db):
        _venta(db, 1)
        _hist(db, 500, "10", date(2026, 9, 1))
        db.commit()

        result = script.run_backfill(limit=None, dry_run=True)

        _assert_tp_null(_row(db, 1))
        assert result.resolved_by_fuente[resolver.FUENTE_TP_LISTA_GBP] == 1
        assert result.written == 0


class TestList8Wins:
    def test_a_list8_price_beats_the_list_cost(self, db):
        _venta(db, 1)
        _hist(db, 500, "10", date(2026, 9, 1))
        _hist(db, 500, "8", date(2026, 9, 1), coslis_id=8)
        db.add(TipoCambio(fecha=date(2026, 9, 1), moneda="USD", compra=1190, venta=1200))
        db.commit()

        script.run_backfill(limit=None, dry_run=False)

        row = _row(db, 1)
        assert (row.costo_tp_origen, row.costo_tp_fuente) == (Decimal("8"), resolver.FUENTE_TP_HISTORIA)

    def test_list8_loaded_later_replaces_the_fallback(self, db):
        _venta(db, 1)
        _hist(db, 500, "10", date(2026, 9, 1))
        db.commit()
        script.run_backfill(limit=None, dry_run=False)
        assert _row(db, 1).costo_tp_fuente == resolver.FUENTE_TP_LISTA_GBP

        _hist(db, 500, "8", date(2026, 9, 1), coslis_id=8)
        db.add(TipoCambio(fecha=date(2026, 9, 1), moneda="USD", compra=1190, venta=1200))
        db.commit()
        result = script.run_backfill(limit=None, dry_run=False)

        row = _row(db, 1)
        assert (row.costo_tp_origen, row.costo_tp_tipo_cambio, row.costo_tp_fuente) == (
            Decimal("8"),
            Decimal("1200"),
            resolver.FUENTE_TP_HISTORIA,
        )
        assert result.written == 1

    def test_a_rerun_never_rewrites_a_fallback_with_itself(self, db):
        _venta(db, 1)
        _hist(db, 500, "10", date(2026, 9, 1))
        db.commit()
        script.run_backfill(limit=None, dry_run=False)
        at = _row(db, 1).costo_tp_at

        result = script.run_backfill(limit=None, dry_run=False)

        assert result.written == 0
        assert _row(db, 1).costo_tp_at == at

    def test_a_list8_cost_already_set_is_never_rewritten(self, db):
        _venta(
            db,
            1,
            costo_tp_origen=Decimal("5"),
            costo_tp_moneda="ARS",
            costo_tp_unitario_ars=Decimal("5"),
            costo_tp_fuente=resolver.FUENTE_TP_HISTORIA,
            costo_tp_at=datetime(2026, 10, 16, tzinfo=timezone.utc),
        )
        _hist(db, 500, "10", date(2026, 9, 1))
        db.commit()

        result = script.run_backfill(limit=None, dry_run=False)

        assert (_row(db, 1).costo_tp_unitario_ars, result.examined) == (Decimal("5"), 0)


class TestIngestion:
    def test_completar_writes_only_the_fallback_for_its_order(self, db):
        _venta(db, 1)
        _hist(db, 500, "10", date(2026, 9, 1))
        _venta(db, 2, producto_item_id=700)
        _hist(db, 700, "10", date(2026, 9, 1))
        db.commit()

        result = resolver.completar_lista_gbp(db, 1)
        db.commit()

        assert _row(db, 1).costo_tp_fuente == resolver.FUENTE_TP_LISTA_GBP
        _assert_tp_null(_row(db, 2))
        assert result.written == 1

    def test_completar_leaves_a_list8_resolvable_row_to_the_worker(self, db):
        _venta(db, 1, when=date(2026, 10, 15))
        _hist(db, 500, "10", date(2026, 9, 1))
        _hist(db, 500, "8", date(2026, 9, 1), coslis_id=8)
        db.commit()

        resolver.completar_lista_gbp(db, 1)
        db.commit()

        _assert_tp_null(_row(db, 1))

    def test_a_failing_fallback_never_breaks_the_ingestion(self, db, monkeypatch):
        """Its own savepoint: the error is logged, the row stays NULL, the
        caller's transaction goes on."""
        _venta(db, 1)
        _hist(db, 500, "10", date(2026, 9, 1))
        db.commit()

        def _boom(*_args, **_kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(resolver, "leer_datos", _boom)

        result = resolver.completar_lista_gbp(db, 1)
        db.commit()

        assert result.written == 0
        _assert_tp_null(_row(db, 1))
