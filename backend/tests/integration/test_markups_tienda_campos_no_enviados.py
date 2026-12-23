"""POST /markups-tienda/brands/{comp_id}/{brand_id}/markup and /productos/{item_id}/markup: a field the request does
not carry keeps its stored value. Setup Markups saves the Gremio without the Sugerido, and that save used to erase it."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.models.markup_tienda import MarkupTiendaBrand, MarkupTiendaProducto

PERM_MARKUPS = "productos.gestionar_markups_tienda"
BRAND_URL = "/api/markups-tienda/brands/1/10/markup"
PRODUCT_URL = "/api/markups-tienda/productos/42/markup"

# What Setup Markups sends beside the edited value.
BRAND = {"comp_id": 1, "brand_id": 10, "brand_desc": "ASUS"}
PRODUCT = {"item_id": 42, "codigo": "TST-001", "descripcion": "Producto Test"}

both = pytest.mark.parametrize("url, base", [(BRAND_URL, BRAND), (PRODUCT_URL, PRODUCT)], ids=["brand", "product"])


@pytest.fixture(autouse=True)
def con_permiso_markups():
    with (
        patch("app.services.permisos_service.PermisosService.tiene_permiso", return_value=True),
        patch("app.services.permisos_service.PermisosService.obtener_permisos_usuario", return_value={PERM_MARKUPS}),
    ):
        yield


@pytest.fixture
def stored(db):
    """One brand and one product with a value in every field."""
    values = {"markup_porcentaje": 5.0, "markup_sugerido": 3.0, "activo": False, "notas": "nota"}
    db.add(MarkupTiendaBrand(**BRAND, **values))
    db.add(MarkupTiendaProducto(**PRODUCT, marca="ASUS", **values))
    db.flush()


def row(db, url):
    db.expire_all()
    return db.query(MarkupTiendaBrand if url == BRAND_URL else MarkupTiendaProducto).one()


def save(client, auth_headers, url, body):
    response = client.post(url, json=body, headers=auth_headers)
    assert response.status_code == 200, response.text
    return response.json()


@both
def test_saving_the_gremio_keeps_the_sugerido_and_the_notes(client, auth_headers, db, stored, url, base):
    """The request of the screen's Gremio save."""
    body = save(client, auth_headers, url, {**base, "markup_porcentaje": 9, "activo": True})

    r = row(db, url)
    assert (r.markup_porcentaje, r.markup_sugerido, r.notas, r.activo) == (9.0, 3.0, "nota", True)
    assert (body["markup_porcentaje"], body["markup_sugerido"], body["notas"]) == (9.0, 3.0, "nota")


@both
def test_activo_not_sent_stays_as_it_was(client, auth_headers, db, stored, url, base):
    save(client, auth_headers, url, {**base, "markup_porcentaje": 9})

    assert row(db, url).activo is False


@both
def test_saving_the_sugerido_keeps_the_gremio_and_the_notes(client, auth_headers, db, stored, url, base):
    """The request of the screen's Sugerido save, which carries the Gremio it shows."""
    save(client, auth_headers, url, {**base, "markup_porcentaje": 5, "markup_sugerido": 7, "activo": True})

    r = row(db, url)
    assert (r.markup_porcentaje, r.markup_sugerido, r.notas) == (5.0, 7.0, "nota")


@both
def test_a_null_sent_on_purpose_clears_the_field(client, auth_headers, db, stored, url, base):
    save(client, auth_headers, url, {**base, "markup_porcentaje": 5, "markup_sugerido": None, "notas": None})

    r = row(db, url)
    assert (r.markup_porcentaje, r.markup_sugerido, r.notas) == (5.0, None, None)


def test_names_not_sent_stay_as_they_were(client, auth_headers, db, stored):
    """The screen never sends a product's `marca`."""
    save(client, auth_headers, PRODUCT_URL, {"item_id": 42, "markup_porcentaje": 9})
    save(client, auth_headers, BRAND_URL, {"comp_id": 1, "brand_id": 10, "markup_porcentaje": 9})

    product = row(db, PRODUCT_URL)
    assert (product.codigo, product.descripcion, product.marca) == ("TST-001", "Producto Test", "ASUS")
    assert row(db, BRAND_URL).brand_desc == "ASUS"


@both
def test_a_new_row_starts_active_without_sugerido(client, auth_headers, db, url, base):
    save(client, auth_headers, url, {**base, "markup_porcentaje": 9})

    r = row(db, url)
    assert (r.markup_porcentaje, r.markup_sugerido, r.notas, r.activo) == (9.0, None, None, True)


@both
def test_saving_the_sugerido_from_an_old_page_keeps_the_gremio_someone_changed(
    client, auth_headers, db, stored, url, base
):
    """The screen's Sugerido save no longer carries the Gremio it shows, which may be an old one."""
    save(client, auth_headers, url, {**base, "markup_porcentaje": 20})
    body = save(client, auth_headers, url, {**base, "markup_sugerido": 7, "activo": True})

    r = row(db, url)
    assert (r.markup_porcentaje, r.markup_sugerido, r.notas) == (20.0, 7.0, "nota")
    assert (body["markup_porcentaje"], body["markup_sugerido"]) == (20.0, 7.0)


def test_the_sugerido_of_a_brand_without_markup_starts_it_with_gremio_0(client, auth_headers, db):
    save(client, auth_headers, BRAND_URL, {**BRAND, "markup_sugerido": 7, "activo": True})

    r = row(db, BRAND_URL)
    assert (r.markup_porcentaje, r.markup_sugerido) == (0.0, 7.0)


def test_the_sugerido_of_a_product_whose_markup_was_deleted_is_refused(client, auth_headers, db):
    """Creating it again would put its own Gremio at 0 over its brand's."""
    response = client.post(PRODUCT_URL, json={**PRODUCT, "markup_sugerido": 7}, headers=auth_headers)

    assert response.status_code == 409
    assert "ya no tiene markup propio" in response.json()["error"]["message"]
    assert db.query(MarkupTiendaProducto).count() == 0


@both
def test_a_null_gremio_is_refused(client, auth_headers, db, stored, url, base):
    response = client.post(url, json={**base, "markup_porcentaje": None}, headers=auth_headers)

    assert response.status_code == 422
    assert row(db, url).markup_porcentaje == 5.0
