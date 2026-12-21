"""
Tienda's Precio Clásica shows the promotion ACTIVE on the product's Clásica publication (owner 21/12: "traer la promo
activa correspondiente al precio de clásica que figura con todo el detalle de la promo tal como se ve en
publicaciones ml"), never the best offer across listings and never a PVP price.

`promos_clasica_activas_por_item` reads the promotions mirror once for the page and returns, per product, the
promotions the Publicaciones ML panel marks "Activa ahora" (`application_status == 'active'`) on the Clásica
publication (`pricelist_id == 4`), enriched like the panel (`nuestro_markup`, `markup_sell_in_out`).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import tienda_promo_clasica as modulo
from app.services.tienda_promo_clasica import promos_clasica_activas_por_item

MLA_CLASICA = "MLA100"
MLA_CUOTAS = "MLA200"


def _pub(mla, item_id, pricelist_id, pub_id, activo=True):
    return SimpleNamespace(mla=mla, item_id=item_id, pricelist_id=pricelist_id, id=pub_id, activo=activo)


def _promo(mla, promotion_id, status, price, **extra):
    return {
        "mla": mla,
        "promotion_id": promotion_id,
        "promotion_type": "SELLER_CAMPAIGN",
        "status": status,
        "price": price,
        "original_price": 100000.0,
        "name": f"Campaña {promotion_id}",
        "payload": {},
        **extra,
    }


CONTEXTOS = {}


def _enriquecer(db, mla, promociones, *, sell_in_out=False, batch=None, context=None):
    assert sell_in_out is True, "the panel's markup includes the sell in / sell out figure"
    assert context is CONTEXTOS[mla], "the header unit comes from the one batch read, never per publication"
    for promo in promociones:
        promo["nuestro_markup"] = 12.5
        promo["markup_sell_in_out"] = 15.0
    return promociones


def _contextos(db, mlas):
    CONTEXTOS.clear()
    CONTEXTOS.update({mla: object() for mla in mlas})
    return dict(CONTEXTOS)


def _run(pubs_by_item, promos_by_mla):
    with (
        patch.object(modulo, "fetch_display_promotions_for_mlas", return_value=promos_by_mla) as fetch,
        patch.object(modulo, "enriquecer_markup_por_promo", side_effect=_enriquecer),
        patch.object(modulo, "resolver_sell_in_out_para_mlas", return_value=None),
        patch.object(modulo, "resolver_contextos_promos", side_effect=_contextos),
        patch.object(modulo, "stores_por_mla", return_value={}),
    ):
        result = promos_clasica_activas_por_item(MagicMock(), pubs_by_item)
    return result, fetch


def test_the_clasica_publications_active_promo_with_the_panels_detail():
    pubs = {1: [_pub(MLA_CUOTAS, 1, 17, 1), _pub(MLA_CLASICA, 1, 4, 2)]}
    promos = {MLA_CLASICA: [_promo(MLA_CLASICA, "P-ACT", "started", 90000.0)]}

    result, fetch = _run(pubs, promos)

    fetch.assert_called_once_with([MLA_CLASICA])
    [promo] = result[1]
    assert promo["promotion_id"] == "P-ACT"
    assert promo["application_status"] == "active"
    assert promo["name"] == "Campaña P-ACT"
    assert promo["price"] == 90000.0
    assert promo["original_price"] == 100000.0
    assert promo["nuestro_markup"] == 12.5
    assert promo["markup_sell_in_out"] == 15.0


def test_one_context_read_for_the_page_and_only_the_payload_the_cell_shows():
    pubs = {
        1: [_pub("MLA1", 1, 4, 1)],
        2: [_pub("MLA2", 2, 4, 2)],
    }
    payload = {"seller_percentage": 6, "meli_percentage": 4, "boosted_offer": False, "otro": "x" * 100}
    promos = {
        "MLA1": [_promo("MLA1", "A", "started", 1.0, payload=dict(payload))],
        "MLA2": [_promo("MLA2", "B", "started", 2.0, payload=dict(payload))],
    }
    with (
        patch.object(modulo, "fetch_display_promotions_for_mlas", return_value=promos),
        patch.object(modulo, "enriquecer_markup_por_promo", side_effect=_enriquecer),
        patch.object(modulo, "resolver_sell_in_out_para_mlas", return_value=None),
        patch.object(modulo, "resolver_contextos_promos", side_effect=_contextos) as contextos,
        patch.object(modulo, "stores_por_mla", return_value={}),
    ):
        result = promos_clasica_activas_por_item(MagicMock(), pubs)

    contextos.assert_called_once()
    assert sorted(contextos.call_args.args[1]) == ["MLA1", "MLA2"]
    assert result[1][0]["payload"] == {"seller_percentage": 6, "meli_percentage": 4}


def test_a_failed_markup_shows_nothing_and_never_fails_the_listing():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    promos = {MLA_CLASICA: [_promo(MLA_CLASICA, "P-ACT", "started", 90000.0)]}
    with (
        patch.object(modulo, "fetch_display_promotions_for_mlas", return_value=promos),
        patch.object(modulo, "resolver_contextos_promos", side_effect=RuntimeError("store down")),
    ):
        assert promos_clasica_activas_por_item(MagicMock(), pubs) == {}


def test_only_the_active_one_programmed_and_candidates_never():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    promos = {
        MLA_CLASICA: [
            _promo(MLA_CLASICA, "P-PROG", "started", 95000.0),
            _promo(MLA_CLASICA, "P-ACT", "started", 90000.0),
            _promo(MLA_CLASICA, "P-CAND", "candidate", 80000.0),
        ]
    }

    result, _ = _run(pubs, promos)

    assert [p["promotion_id"] for p in result[1]] == ["P-ACT"]


def test_a_promo_on_another_listing_is_never_shown():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1), _pub(MLA_CUOTAS, 1, 17, 2)]}
    promos = {MLA_CUOTAS: [_promo(MLA_CUOTAS, "P-CUOTAS", "started", 70000.0)]}

    result, fetch = _run(pubs, promos)

    fetch.assert_called_once_with([MLA_CLASICA])
    assert 1 not in result


def test_without_a_clasica_publication_nothing_is_read():
    pubs = {1: [_pub(MLA_CUOTAS, 1, 17, 1)]}

    result, fetch = _run(pubs, {MLA_CUOTAS: [_promo(MLA_CUOTAS, "P", "started", 1.0)]})

    fetch.assert_not_called()
    assert result == {}


def test_the_active_clasica_publication_wins_then_the_lowest_id():
    pubs = {
        1: [
            _pub("MLA-INACTIVA", 1, 4, 1, activo=False),
            _pub("MLA-B", 1, 4, 3),
            _pub("MLA-A", 1, 4, 2),
        ]
    }

    _, fetch = _run(pubs, {})

    fetch.assert_called_once_with(["MLA-A"])


def test_the_mirror_down_shows_nothing_and_never_fails_the_listing():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    with patch.object(modulo, "fetch_display_promotions_for_mlas", side_effect=RuntimeError("no mlwebhook")):
        assert promos_clasica_activas_por_item(MagicMock(), pubs) == {}


def test_the_sell_out_figure_is_read_per_official_store_like_the_panel():
    """The panel scopes c/ SO to its MLA's store; a page mixing stores reads one batch per store, never a global one."""
    pubs = {i: [_pub(mla, i, 4, i)] for i, mla in enumerate(["MLA1", "MLA2", "MLA3"], start=1)}
    promos = {mla: [_promo(mla, f"P-{mla}", "started", 1.0)] for mla in ["MLA1", "MLA2", "MLA3"]}
    batches = {}

    def _batch(db, mlas):
        batches[tuple(sorted(mlas))] = object()
        return batches[tuple(sorted(mlas))]

    recibidos = {}

    def _enriquecer_con_batch(db, mla, promociones, *, sell_in_out=False, batch=None, context=None):
        recibidos[mla] = batch
        return promociones

    with (
        patch.object(modulo, "fetch_display_promotions_for_mlas", return_value=promos),
        patch.object(modulo, "enriquecer_markup_por_promo", side_effect=_enriquecer_con_batch),
        patch.object(modulo, "resolver_sell_in_out_para_mlas", side_effect=_batch),
        patch.object(modulo, "resolver_contextos_promos", side_effect=_contextos),
        patch.object(modulo, "stores_por_mla", return_value={"MLA1": 10, "MLA2": 20, "MLA3": 10}),
    ):
        promos_clasica_activas_por_item(MagicMock(), pubs)

    assert sorted(batches) == [("MLA1", "MLA3"), ("MLA2",)]
    assert recibidos["MLA1"] is recibidos["MLA3"] is batches[("MLA1", "MLA3")]
    assert recibidos["MLA2"] is batches[("MLA2",)]
