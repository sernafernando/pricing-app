"""Our products a WhatsApp chat mentions (WhatsApp <-> producto, W1): MercadoLibre listings (an MLA id or its link)
linked to one of our products, and our EANs (8 to 14 digits; leading zeros do not matter), in the chat's latest
messages. Each product with its price and stock, the listings named and when it was last mentioned. Same visibility as
the chat: whoever reads the chat sees them, without `productos.ver` (owner 2026-12-11), and no cost is ever answered.
All numbers and names here are made up.
"""

# ruff: noqa: F811 -- the fixtures are imported from the conftest modules and used by name

from __future__ import annotations

from datetime import timedelta

import pytest

from app.models.ml_publications import MlItemProductLink
from app.models.producto import ProductoERP, ProductoPricing
from app.models.producto_propio import ProductoPropio
from app.models.whatsapp import WhatsappMessage
from tests.routers.test_whatsapp_bandeja import AHORA, bandeja, solo_ver, ver  # noqa: F401

PRODUCTOS = "/api/whatsapp/chats/{}/productos"
H = timedelta(hours=1)


@pytest.fixture()
def productos(db):
    db.add_all(
        [
            ProductoERP(item_id=455, codigo="4897098683446", descripcion="ADAPTADOR BLUETOOTH UB500", stock=964),
            ProductoPricing(item_id=455, precio_lista_ml=18999.0),
            ProductoERP(item_id=456, codigo="ARCHER-AX55", descripcion="ROUTER ARCHER AX55", stock=3),
            ProductoPricing(item_id=456, precio_lista_ml=129900.0),
            # The EAN set in our ficha, over an ERP code that is not one.
            ProductoERP(item_id=457, codigo="TINTA-544", descripcion="TINTA EPSON 544", stock=0),
            ProductoPropio(item_id=457, ean="0010343960000"),
            MlItemProductLink(
                item_id="MLA1100000001",
                variation_id=0,
                source="sku",
                match_status="linked",
                linked_at=AHORA,
                producto_item_id=456,
            ),
            # A listing whose product is only suggested, not linked: never ours.
            MlItemProductLink(
                item_id="MLA1100000009",
                variation_id=0,
                source="sku",
                match_status="suggested",
                linked_at=AHORA,
                producto_item_id=455,
            ),
        ]
    )
    db.flush()


@pytest.fixture()
def charla(db, bandeja, productos):
    c = bandeja["gbp"]

    def msg(key, hace, body, **extra):
        extra.setdefault("has_media", False)
        extra.setdefault("from_me", False)
        db.add(WhatsappMessage(waha_id=key, phone_id=c.phone_id, chat_id=c.id, ts=AHORA - hace, body=body, **extra))

    msg("p1", 5 * H, "Hola, tienen este? https://articulo.mercadolibre.com.ar/MLA-1100000001-router-archer-ax55-_JM")
    msg("p2", 4 * H, "Y el MLA1100000001 lo tienen en blanco?")
    msg("p3", 3 * H, "Código de barras 4897098683446, mandame precio", from_me=True)
    msg("p4", 2 * H, "La tinta 10343960000 también")
    # Not ours: a suggested listing, a phone-like number, a deleted message naming a product.
    msg("p5", 1.5 * H, "Mirá MLA1100000009 y llamame al 1123456789")
    msg("p6", 1.4 * H, "4897098683446", revoked_at=AHORA)
    db.flush()
    return c


@pytest.fixture()
def ver_productos(ver, rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "productos.ver")


def test_lists_the_products_the_chat_mentions_by_listing_or_ean_newest_mention_first(
    client, auth_headers, charla, ver_productos
):
    r = client.get(PRODUCTOS.format(charla.id), headers=auth_headers)
    assert r.status_code == 200, r.text
    items = r.json()["items"]

    assert [p["item_id"] for p in items] == [457, 455, 456]
    tinta, ub500, archer = items
    assert archer == {
        "item_id": 456,
        "codigo": "ARCHER-AX55",
        "descripcion": "ROUTER ARCHER AX55",
        "precio_lista_ml": 129900.0,
        "stock": 3,
        "mlas": ["MLA1100000001"],
        "menciones": 2,
        "ultima_mencion": archer["ultima_mencion"],
    }
    assert archer["ultima_mencion"].startswith((AHORA - 4 * H).isoformat()[:16])
    # By EAN: our ERP code, and the EAN set in our ficha (leading zeros do not matter); a deleted message never counts.
    assert (ub500["menciones"], ub500["mlas"]) == (1, [])
    assert (tinta["codigo"], tinta["stock"], tinta["precio_lista_ml"]) == ("TINTA-544", 0, None)


def test_a_chat_that_names_no_product_answers_an_empty_list(client, auth_headers, bandeja, productos, ver_productos):
    r = client.get(PRODUCTOS.format(bandeja["suelto"].id), headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"items": []}


def test_a_seller_who_reads_the_chat_sees_them_without_productos_ver(client, auth_headers, charla, ver):
    """Owner 2026-12-11: same access as the chat; sellers need no product permission, and no cost field travels."""
    r = client.get(PRODUCTOS.format(charla.id), headers=auth_headers)
    assert r.status_code == 200
    for item in r.json()["items"]:
        assert not any("costo" in campo for campo in item)


def test_needs_whatsapp_ver(client, auth_headers, charla, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "productos.ver")
    assert client.get(PRODUCTOS.format(charla.id), headers=auth_headers).status_code == 403


def test_same_visibility_as_the_chat(client, auth_headers, bandeja, productos, solo_ver):
    # Beto's line, read without every line: 404 as its messages are.
    assert client.get(PRODUCTOS.format(bandeja["de_beto"].id), headers=auth_headers).status_code == 404
    assert client.get(PRODUCTOS.format(999999), headers=auth_headers).status_code == 404
