"""The shipping-cost range of a product's Clásica publications, behind the "Verificar costo de envío" badge.

Owner (21/12): "si el problema es de envío que clásica tenga un badge de que hay que verificar costo de envío".
The Clásica markup prices shipping with the product's cost (its PM choice, else the MAX of its active MLAs); when the
product's active Clásica MLAs have different costs, the listings carry their range and the cost the markup uses.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from app.services.envio_real_service import RangoEnvioClasica, resolver_costos_envio_batch

CLASICA = 4
PREMIUM = 17
FETCH = "app.services.envio_real_service._fetch_list_cost_by_mla"


def resolver_costos_envio_con_rango(db, item_ids, *, pubs_by_item):
    """The batch resolver asked for the Clásica range too, as the listings ask it."""
    rangos: dict = {}
    envios = resolver_costos_envio_batch(db, item_ids, pubs_by_item=pubs_by_item, rangos_clasica=rangos)
    return envios, rangos


def _pub(mla: str, pricelist_id: int = CLASICA, activo: bool = True) -> SimpleNamespace:
    return SimpleNamespace(mla=mla, pricelist_id=pricelist_id, activo=activo)


def test_clasica_mlas_with_different_costs_carry_their_range_and_the_cost_the_markup_uses(db) -> None:
    """TL-WA850RE: four Clásica MLAs at 6790 / 7290 / 7790 / 8290; the markup uses the MAX (8290)."""
    pubs = {1: [_pub("MLA1"), _pub("MLA2"), _pub("MLA3"), _pub("MLA4")]}
    costs = {"MLA1": 6790.0, "MLA2": 7290.0, "MLA3": 7790.0, "MLA4": 8290.0}

    with patch(FETCH, return_value=costs) as fetch:
        envios, rangos = resolver_costos_envio_con_rango(db, [1], pubs_by_item=pubs)

    assert envios == {1: 8290.0}
    assert rangos == {1: RangoEnvioClasica(minimo=6790.0, maximo=8290.0, usado=8290.0)}
    assert fetch.call_count == 1  # one cross-DB read for the whole batch, range included


def test_equal_costs_carry_no_range(db) -> None:
    pubs = {1: [_pub("MLA1"), _pub("MLA2")]}

    with patch(FETCH, return_value={"MLA1": 7290.0, "MLA2": 7290.0}):
        envios, rangos = resolver_costos_envio_con_rango(db, [1], pubs_by_item=pubs)

    assert envios == {1: 7290.0}
    assert rangos == {}


def test_a_single_clasica_mla_carries_no_range(db) -> None:
    pubs = {1: [_pub("MLA1")]}

    with patch(FETCH, return_value={"MLA1": 6790.0}):
        envios, rangos = resolver_costos_envio_con_rango(db, [1], pubs_by_item=pubs)

    assert envios == {1: 6790.0}
    assert rangos == {}


def test_only_active_clasica_mlas_count_for_the_range(db) -> None:
    """A Premium MLA or an inactive Clásica one with another cost does not make the Clásica MLAs differ."""
    pubs = {1: [_pub("MLA1"), _pub("MLA2", pricelist_id=PREMIUM), _pub("MLA3", activo=False)]}

    with patch(FETCH, return_value={"MLA1": 6790.0, "MLA2": 8290.0, "MLA3": 9000.0}):
        envios, rangos = resolver_costos_envio_con_rango(db, [1], pubs_by_item=pubs)

    assert envios == {1: 8290.0}  # the product's cost still counts every active MLA, as before
    assert rangos == {}


def test_the_product_cost_is_the_same_with_or_without_the_range(db) -> None:
    """Previous behavior pinned: asking for the range does not change the cost the batch resolver answers."""
    pubs = {1: [_pub("MLA1"), _pub("MLA2")], 2: [_pub("MLA3")]}
    costs = {"MLA1": 6790.0, "MLA2": 8290.0, "MLA3": 5000.0}

    with patch(FETCH, return_value=costs):
        batch = resolver_costos_envio_batch(db, [1, 2], pubs_by_item=pubs)
        envios, _ = resolver_costos_envio_con_rango(db, [1, 2], pubs_by_item=pubs)

    assert batch == envios == {1: 8290.0, 2: 5000.0}
