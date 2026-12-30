"""`tp_cost_resolver.costos_hoy`: the unit TP cost a sale of today would get, for showing it (Métricas' "Costo TP unit.").
It has no rule of its own: the current list 8, its history, then the GBP list for what the TP store publishes."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import count

import pytest

from app.models.combo_componente import ComboComponente
from app.models.item_cost_list import ItemCostList
from app.models.item_cost_list_history import ItemCostListHistory
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.tipo_cambio import TipoCambio
from app.services.combos.componentes import CombosNoSincronizados
from app.services.ml_orders_ingestion import tp_cost_resolver as resolver

ARS, USD = 1, 2
GAUSS_STORE, TP_STORE = 57997, 471846
OLD = datetime(2026, 9, 1)
_ids = count(1)


@pytest.fixture(autouse=True)
def _base(db):
    db.add(ComboComponente(combo_item_id=99_000, componente_item_id=99_001, cantidad=1))
    db.add(MlTiendaOficial(store_id=GAUSS_STORE, nombre="Gauss", clave=None, orden=1, activa=True))
    db.add(MlTiendaOficial(store_id=TP_STORE, nombre="TP-Link", clave="tplink", orden=2, activa=True))
    db.add(TipoCambio(fecha=date.today() - timedelta(days=1), moneda="USD", compra=1490, venta=1500))
    db.flush()


def _current(db, item_id, price, curr_id=USD, comp_id=1) -> None:
    db.add(
        ItemCostList(comp_id=comp_id, coslis_id=8, item_id=item_id, coslis_price=price, curr_id=curr_id, coslis_cd=OLD)
    )
    db.flush()


def _history(db, item_id, price, coslis_id, curr_id=USD, when=OLD) -> None:
    db.add(
        ItemCostListHistory(
            iclh_id=next(_ids),
            comp_id=1,
            coslis_id=coslis_id,
            item_id=item_id,
            iclh_price=price,
            curr_id=curr_id,
            iclh_cd=when,
        )
    )
    db.flush()


def _published(db, item_id, store_id) -> None:
    n = next(_ids)
    db.add(
        MercadoLibreItemPublicado(
            mlp_id=n, mlp_publicationID=f"MLA{n}", mlp_official_store_id=store_id, item_id=item_id
        )
    )
    db.flush()


def _of(db, item_id):
    return resolver.costos_hoy(db, [item_id]).get(item_id)


def test_the_current_tp_list_in_its_own_currency(db) -> None:
    _current(db, 500, "12.5")
    _current(db, 501, "9000", curr_id=ARS)
    _history(db, 500, "10", coslis_id=8)

    usd, ars = _of(db, 500), _of(db, 501)
    assert (usd.costo, usd.moneda, usd.tipo_cambio, usd.costo_ars) == (Decimal("12.5"), "USD", 1500, 18750)
    assert (ars.costo, ars.moneda, ars.tipo_cambio, ars.costo_ars) == (9000, "ARS", None, 9000)
    assert not usd.es_lista_gbp and not ars.es_lista_gbp


def test_a_combo_adds_its_components(db) -> None:
    db.add(ComboComponente(combo_item_id=600, componente_item_id=601, cantidad=2))
    db.add(ComboComponente(combo_item_id=600, componente_item_id=602, cantidad=1))
    _current(db, 601, "10")
    _current(db, 602, "5000", curr_id=ARS)

    assert (_of(db, 600).costo, _of(db, 600).moneda) == (Decimal("35000"), "ARS")


def test_off_the_current_list_takes_its_last_price(db) -> None:
    _history(db, 500, "10", coslis_id=8)
    _history(db, 500, "11", coslis_id=8, when=OLD + timedelta(days=9))

    assert (_of(db, 500).costo, _of(db, 500).es_lista_gbp) == (Decimal("11"), False)


def test_never_on_the_tp_list_takes_the_gbp_list_only_when_the_tp_store_publishes_it(db) -> None:
    for item_id, store_id in ((500, TP_STORE), (501, GAUSS_STORE)):
        _history(db, item_id, "20", coslis_id=1)
        _published(db, item_id, store_id)

    costos = resolver.costos_hoy(db, [500, 501, 502])
    assert set(costos) == {500}
    assert (costos[500].costo, costos[500].costo_ars, costos[500].es_lista_gbp) == (Decimal("20"), 30000, True)


def test_companies_that_disagree_have_no_cost(db) -> None:
    _current(db, 500, "10", comp_id=1)
    _current(db, 500, "11", comp_id=2)

    assert _of(db, 500) is None

    # As for a sale, the price the history has stands in.
    _history(db, 500, "9", coslis_id=8)
    assert _of(db, 500).costo == Decimal("9")


def test_combos_not_synced_is_not_no_cost(db) -> None:
    db.query(ComboComponente).delete()

    with pytest.raises(CombosNoSincronizados):
        resolver.costos_hoy(db, [500])


def test_a_combo_off_the_current_list_takes_its_components_history(db) -> None:
    db.add(ComboComponente(combo_item_id=600, componente_item_id=601, cantidad=2))
    _history(db, 601, "10", coslis_id=8)
    _current(db, 700, "3")

    costos = resolver.costos_hoy(db, [600, 700])
    assert (costos[600].costo_ars, costos[700].costo_ars) == (30000, 4500)


def test_the_statements_do_not_grow_with_the_items(db, query_counter) -> None:
    counts = []
    for ids in ([700, 701], range(700, 760)):
        for item_id in ids:
            if not counts or item_id > 701:
                _history(db, item_id, "20", coslis_id=1)
                _published(db, item_id, TP_STORE)
        with query_counter() as counter:
            assert len(resolver.costos_hoy(db, ids)) == len(ids)
        counts.append(len(counter.statements))

    assert counts[0] == counts[1] <= 12, counts
