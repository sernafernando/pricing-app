"""
POST /api/promociones/catalogo-competencia/side-panel/diagnostico: when the side panel cannot read a `/p/{cpid}/s`
sellers list, the list is still never sent (a list with a hole could hide the cheapest rival), but the extension now
says why: a `parse_failed` diagnostic with the DOM's shape (counts and ML's class names), never what a seller shows
(no listing ids, prices or nicknames). The endpoint only logs it, so real use tells what breaks on ML's real page.
"""

from __future__ import annotations

from unittest.mock import patch

from tests.unit.test_ml_promotions_router_catalog_side_panel import _FakePermisosService, client  # noqa: F401

URL = "/api/promociones/catalogo-competencia/side-panel/diagnostico"

DIAGNOSTICO = {
    "catalog_product_id": "MLA61813247",
    "extension_version": "0.8.5",
    "reason": "unreadable_rows",
    "counts": {
        "markers": 3,
        "prices": 4,
        "money_amounts": 9,
        "unreadable": 1,
        "missing": 0,
        "item_inputs": 3,
        "data_item_ids": 0,
        "filter_links": 0,
        "listing_links": 2,
        "profile_links": 1,
    },
    "root": {"tag": "div", "classes": ["ui-pdp-table", "andes-card--flat"]},
}


def _post(client, body, allowed=True) -> tuple[int, list[str]]:  # noqa: F811
    """The answer's status and the parse_failed lines logged (the `app` loggers do not propagate to caplog)."""
    with (
        patch("app.routers.ml_promotions.PermisosService", return_value=_FakePermisosService(allowed)),
        patch("app.routers.ml_promotions.logger") as logger,
    ):
        status = client.post(URL, json=body).status_code
    lineas = [call.args[0] % call.args[1:] for call in logger.warning.call_args_list]
    return status, [linea for linea in lineas if "side-panel parse_failed" in linea]


def test_a_parse_failed_diagnostic_is_logged_with_the_page_shape(client):  # noqa: F811
    status, [linea] = _post(client, DIAGNOSTICO)

    assert status == 204
    assert "MLA61813247" in linea and "unreadable_rows" in linea and "0.8.5" in linea
    assert '"prices": 4' in linea and "ui-pdp-table" in linea


def test_a_list_read_in_full_that_never_settled_is_logged_without_counts(client):  # noqa: F811
    inestable = {"catalog_product_id": "MLA61813247", "extension_version": "0.8.5", "reason": "unsettled"}

    status, [linea] = _post(client, {**inestable, "counts": None, "root": None})

    assert status == 204
    assert "unsettled" in linea


def test_a_field_outside_the_shape_is_rejected_and_nothing_is_logged(client):  # noqa: F811
    con_vendedor = {**DIAGNOSTICO, "seller_nickname": "TECNO STORE"}
    con_texto = {**DIAGNOSTICO, "root": {"tag": "div", "classes": ["Vendido por TECNO STORE"]}}
    otra_cuenta = {**DIAGNOSTICO, "counts": {**DIAGNOSTICO["counts"], "precio_minimo": 2323853}}

    for body in (con_vendedor, con_texto, otra_cuenta):
        assert _post(client, body) == (422, [])


def test_without_promos_read_it_is_forbidden(client):  # noqa: F811
    assert _post(client, DIAGNOSTICO, allowed=False) == (403, [])
