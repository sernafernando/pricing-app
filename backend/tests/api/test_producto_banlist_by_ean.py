"""Banning products by EAN (POST /producto-banlist, `eans`): it answered 500, because `productos_erp` has no EAN column.
GBP keeps the EAN in the product code, so the product is found by it and banned by item id, the ban every product list
reads. Invented data."""

from __future__ import annotations

import pytest

from app.models.producto import ProductoERP
from app.models.producto_banlist import ProductoBanlist
from app.services.producto_banlist_filtro import sin_banlist
from tests.api.test_producto_banlist_permissions import _bearer, _make_user, perm_banlist  # noqa: F401  (fixture)

EAN = "7790000000017"
OTRO = "7790000000024"


@pytest.fixture()
def admin(db, perm_banlist):  # noqa: F811
    db.add_all(
        [
            ProductoERP(item_id=4201, codigo=EAN, descripcion="Router demo", marca="DEMO", subcategoria_id=71),
            ProductoERP(item_id=4202, codigo=f"{OTRO}  ", descripcion="Switch demo", marca="OTRA", subcategoria_id=72),
        ]
    )
    return _make_user(db, "ADMIN", "ban_ean_admin", perms=[perm_banlist])


def _post(client, user, **datos) -> dict:
    respuesta = client.post("/api/producto-banlist", json={"motivo": "test", **datos}, headers=_bearer(user))
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


def _bans(db) -> list[tuple]:
    db.expire_all()
    return db.query(ProductoBanlist.item_id, ProductoBanlist.activo).order_by(ProductoBanlist.item_id).all()


def test_an_ean_bans_its_product_out_of_every_list(client, db, admin):
    datos = _post(client, admin, eans=f"{EAN}, 000")

    assert datos["agregados"] == [f"EAN {EAN} - Router demo"]
    assert datos["no_encontrados"] == ["EAN 000 no encontrado en ERP"]
    assert _bans(db) == [(4201, True)]
    assert [i for (i,) in db.query(ProductoERP.item_id).filter(sin_banlist())] == [4202]

    [fila] = client.get("/api/producto-banlist", headers=_bearer(admin)).json()
    assert (fila["item_id"], fila["codigo"], fila["descripcion"]) == (4201, EAN, "Router demo")


def test_a_code_stored_with_gbps_spaces_is_found(client, db, admin):
    assert _post(client, admin, eans=OTRO)["total_agregados"] == 1
    assert _bans(db) == [(4202, True)]


def test_every_product_with_the_ean_is_banned(client, db, admin):
    db.add(ProductoERP(item_id=4203, codigo=EAN, descripcion="Router demo outlet"))
    db.flush()

    assert _post(client, admin, eans=EAN)["total_agregados"] == 2
    assert _bans(db) == [(4201, True), (4203, True)]


def test_the_same_product_by_id_and_by_ean_is_banned_once(client, db, admin):
    datos = _post(client, admin, item_ids="4201", eans=f"{EAN} {EAN}")

    assert (datos["total_agregados"], datos["duplicados"]) == (1, [f"EAN {EAN}", f"EAN {EAN}"])
    assert _bans(db) == [(4201, True)]


def test_an_inactive_ban_is_activated_again_by_ean(client, db, admin):
    db.add(ProductoBanlist(item_id=4201, activo=False))
    db.flush()

    assert _post(client, admin, eans=EAN)["agregados"] == [f"EAN {EAN} - Router demo (reactivado)"]
    assert _bans(db) == [(4201, True)]


def test_by_item_id_answers_as_before(client, db, admin):
    datos = _post(client, admin, item_ids="4201 abc 999")
    assert datos["agregados"] == ["Item ID 4201 - Router demo"]
    assert datos["no_encontrados"] == ["ID inválido: abc", "Item ID 999 no encontrado en ERP"]
    assert _post(client, admin, item_ids="4201")["duplicados"] == ["Item ID 4201"]


def test_a_stored_ban_by_ean_breaks_no_list(client, db, admin):
    """Rows with only the EAN: the Banlist page names their product, the brand and subcategory filters answer."""
    db.add_all([ProductoBanlist(ean=OTRO, activo=True), ProductoBanlist(item_id=4201, activo=True)])
    db.flush()

    filas = client.get("/api/producto-banlist", headers=_bearer(admin)).json()
    assert {f["descripcion"] for f in filas} == {"Router demo", "Switch demo"}
    for path in ("/api/marcas", "/api/subcategorias"):
        respuesta = client.get(path, headers=_bearer(admin))
        assert respuesta.status_code == 200, respuesta.text
        assert "DEMO" not in respuesta.text and "71" not in respuesta.text
