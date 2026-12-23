"""
Tienda's Precio Clásica shows the promotion that SET the Clásica price (owner 21/12, the rule: "el precio tiene que
ser el del que puso el precio de clásica, si el precio de clásica se pone al elegir una promo, esa promo es la que se
tiene que ver"), with the Publicaciones ML panel's detail, and nothing else.

`promos_clasica_activas_por_item` reads the origin of each Clásica price (`producto_precio_origen`, written by
`promo_price_propagation`), the mirror once for the page, and keeps the origin's promotion only when its price is the
Clásica price shown, enriched like the panel (`nuestro_markup`, `markup_sell_in_out`).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import tienda_promo_clasica as modulo
from app.services.tienda_promo_clasica import OrigenPromo, promos_clasica_activas_por_item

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


def test_one_context_read_for_the_page_and_only_the_payload_the_cell_shows():
    pubs = {1: [_pub("MLA1", 1, 4, 1)], 2: [_pub("MLA2", 2, 4, 2)]}
    payload = {"seller_percentage": 6, "meli_percentage": 4, "boosted_offer": False, "otro": "x" * 100}
    promos = {
        "MLA1": [_promo("MLA1", "A", "started", 1.0, payload=dict(payload))],
        "MLA2": [_promo("MLA2", "B", "started", 2.0, payload=dict(payload))],
    }
    origenes = {1: OrigenPromo("A", "MLA1"), 2: OrigenPromo("B", "MLA2")}
    with (
        patch.object(modulo, "fetch_display_promotions_for_mlas", return_value=promos) as fetch,
        patch.object(modulo, "origenes_promo_clasica", return_value=origenes),
        patch.object(modulo, "enriquecer_markup_por_promo", side_effect=_enriquecer),
        patch.object(modulo, "resolver_sell_in_out_para_mlas", return_value=None),
        patch.object(modulo, "resolver_contextos_promos", side_effect=_contextos) as contextos,
        patch.object(modulo, "stores_por_mla", return_value={}),
    ):
        result = promos_clasica_activas_por_item(MagicMock(), pubs, {1: 1.0, 2: 2.0})

    fetch.assert_called_once_with(["MLA1", "MLA2"])
    contextos.assert_called_once()
    assert sorted(contextos.call_args.args[1]) == ["MLA1", "MLA2"]
    assert result[1][0]["payload"] == {"seller_percentage": 6, "meli_percentage": 4}


def test_a_failed_markup_shows_nothing_and_never_fails_the_listing():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    promos = {MLA_CLASICA: [_promo(MLA_CLASICA, "P-ACT", "started", 90000.0)]}
    with (
        patch.object(modulo, "fetch_display_promotions_for_mlas", return_value=promos),
        patch.object(modulo, "origenes_promo_clasica", return_value={1: OrigenPromo("P-ACT", MLA_CLASICA)}),
        patch.object(modulo, "resolver_contextos_promos", side_effect=RuntimeError("store down")),
    ):
        assert promos_clasica_activas_por_item(MagicMock(), pubs, {1: 90000.0}) == {}


def test_the_mirror_down_shows_nothing_and_never_fails_the_listing():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    with (
        patch.object(modulo, "origenes_promo_clasica", return_value={1: OrigenPromo("P-ACT", MLA_CLASICA)}),
        patch.object(modulo, "fetch_display_promotions_for_mlas", side_effect=RuntimeError("no mlwebhook")),
    ):
        assert promos_clasica_activas_por_item(MagicMock(), pubs, {1: 90000.0}) == {}


def test_the_origins_unreadable_shows_nothing_and_never_fails_the_listing():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    with (
        patch.object(modulo, "origenes_promo_clasica", side_effect=RuntimeError("db")),
        patch.object(modulo, "fetch_display_promotions_for_mlas") as fetch,
    ):
        assert promos_clasica_activas_por_item(MagicMock(), pubs, {1: 90000.0}) == {}
    fetch.assert_not_called()


def test_without_a_clasica_publication_nothing_is_read():
    pubs = {1: [_pub(MLA_CUOTAS, 1, 17, 1)]}
    with (
        patch.object(modulo, "origenes_promo_clasica", return_value={}) as origenes,
        patch.object(modulo, "fetch_display_promotions_for_mlas") as fetch,
    ):
        assert promos_clasica_activas_por_item(MagicMock(), pubs, {1: 1.0}) == {}
    assert list(origenes.call_args.args[1]) == []
    fetch.assert_not_called()


def test_the_sell_out_figure_is_read_per_official_store_like_the_panel():
    """The panel scopes c/ SO to its MLA's store; a page mixing stores reads one batch per store, never a global one."""
    mlas = ["MLA1", "MLA2", "MLA3"]
    pubs = {i: [_pub(mla, i, 4, i)] for i, mla in enumerate(mlas, start=1)}
    promos = {mla: [_promo(mla, f"P-{mla}", "started", 1.0)] for mla in mlas}
    origenes = {i: OrigenPromo(f"P-{mla}", mla) for i, mla in enumerate(mlas, start=1)}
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
        patch.object(modulo, "origenes_promo_clasica", return_value=origenes),
        patch.object(modulo, "enriquecer_markup_por_promo", side_effect=_enriquecer_con_batch),
        patch.object(modulo, "resolver_sell_in_out_para_mlas", side_effect=_batch),
        patch.object(modulo, "resolver_contextos_promos", side_effect=_contextos),
        patch.object(modulo, "stores_por_mla", return_value={"MLA1": 10, "MLA2": 20, "MLA3": 10}),
    ):
        promos_clasica_activas_por_item(MagicMock(), pubs, {1: 1.0, 2: 1.0, 3: 1.0})

    assert sorted(batches) == [("MLA1", "MLA3"), ("MLA2",)]
    assert recibidos["MLA1"] is recibidos["MLA3"] is batches[("MLA1", "MLA3")]
    assert recibidos["MLA2"] is batches[("MLA2",)]


# ── Owner 21/12 (the rule): "el precio tiene que ser el del que puso el precio de clásica, si el precio de clásica se
# pone al elegir una promo, esa promo es la que se tiene que ver". Prod bug: RE200 showed Precio Clásica $45.105 with
# SELLER_CAMPAIGN "PREMIUM DICIEMBRE" $53.000 over $71.031.

MLA_PREMIUM = "MLA300"
PRECIO_CLASICA = 45105.0


def _premium_diciembre(mla):
    return _promo(mla, "C-PREMIUM-DIC", "started", 53000.0, original_price=71031.0, name="PREMIUM DICIEMBRE")


def _run_origen(pubs, promos_by_mla, origenes, precios):
    with (
        patch.object(modulo, "fetch_display_promotions_for_mlas", return_value=promos_by_mla) as fetch,
        patch.object(modulo, "origenes_promo_clasica", return_value=origenes),
        patch.object(modulo, "enriquecer_markup_por_promo", side_effect=_enriquecer),
        patch.object(modulo, "resolver_sell_in_out_para_mlas", return_value=None),
        patch.object(modulo, "resolver_contextos_promos", side_effect=_contextos),
        patch.object(modulo, "stores_por_mla", return_value={}),
    ):
        result = promos_clasica_activas_por_item(MagicMock(), pubs, precios)
    return result, fetch


def test_the_premium_listings_campaign_never_shows_on_the_clasica_price():
    """Clásica MLA + Premium MLA with SELLER_CAMPAIGN; the Clásica price was not set by a promo: nothing is shown."""
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1), _pub(MLA_PREMIUM, 1, 17, 2)]}
    promos = {
        MLA_CLASICA: [_premium_diciembre(MLA_CLASICA)],
        MLA_PREMIUM: [_premium_diciembre(MLA_PREMIUM)],
    }

    result, _ = _run_origen(pubs, promos, origenes={}, precios={1: PRECIO_CLASICA})

    assert result == {}


def test_the_promo_that_set_the_clasica_price_is_the_one_shown():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1), _pub(MLA_PREMIUM, 1, 17, 2)]}
    promos = {
        MLA_CLASICA: [_promo(MLA_CLASICA, "P-CLASICA", "started", PRECIO_CLASICA, original_price=47180.0)],
        MLA_PREMIUM: [_premium_diciembre(MLA_PREMIUM)],
    }
    origenes = {1: OrigenPromo(promo_id="P-CLASICA", mla=MLA_CLASICA)}

    result, fetch = _run_origen(pubs, promos, origenes, precios={1: PRECIO_CLASICA})

    fetch.assert_called_once_with([MLA_CLASICA])
    [promo] = result[1]
    assert promo["promotion_id"] == "P-CLASICA"
    assert promo["price"] == PRECIO_CLASICA
    assert promo["original_price"] == 47180.0
    assert promo["application_status"] == "active"
    assert promo["nuestro_markup"] == 12.5


def test_a_promo_whose_price_is_not_the_clasica_price_shown_is_never_shown():
    """The price was later changed by hand (or the promo moved): the promo no longer set the price shown."""
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    promos = {MLA_CLASICA: [_promo(MLA_CLASICA, "P-CLASICA", "started", 53000.0)]}
    origenes = {1: OrigenPromo(promo_id="P-CLASICA", mla=MLA_CLASICA)}

    result, _ = _run_origen(pubs, promos, origenes, precios={1: PRECIO_CLASICA})

    assert result == {}


def test_an_origin_on_a_listing_that_is_not_clasica_shows_nothing():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1), _pub(MLA_PREMIUM, 1, 17, 2)]}
    promos = {MLA_PREMIUM: [_promo(MLA_PREMIUM, "P-PREM", "started", PRECIO_CLASICA)]}
    origenes = {1: OrigenPromo(promo_id="P-PREM", mla=MLA_PREMIUM)}

    result, fetch = _run_origen(pubs, promos, origenes, precios={1: PRECIO_CLASICA})

    fetch.assert_not_called()
    assert result == {}


def test_the_origin_promo_must_still_be_in_the_mirror():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    promos = {MLA_CLASICA: [_promo(MLA_CLASICA, "OTRA", "started", PRECIO_CLASICA)]}
    origenes = {1: OrigenPromo(promo_id="P-CLASICA", mla=MLA_CLASICA)}

    result, _ = _run_origen(pubs, promos, origenes, precios={1: PRECIO_CLASICA})

    assert result == {}


def test_rounding_cents_still_match_the_clasica_price():
    pubs = {1: [_pub(MLA_CLASICA, 1, 4, 1)]}
    promos = {MLA_CLASICA: [_promo(MLA_CLASICA, "P-CLASICA", "started", 45105.0)]}
    origenes = {1: OrigenPromo(promo_id="P-CLASICA", mla=MLA_CLASICA)}

    result, _ = _run_origen(pubs, promos, origenes, precios={1: 45104.6})

    assert [p["promotion_id"] for p in result[1]] == ["P-CLASICA"]
