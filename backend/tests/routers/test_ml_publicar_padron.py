"""GET /api/integraciones/ml-publicar/padron — auth, own permiso, allowlist, include_stock, keyset paging."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.api.endpoints.ml_publicar_abm import PERMISO_ABM_REFRESH, PERMISO_PADRON
from app.models.producto import ProductoERP
from app.models.tb_item import TBItem

URL = "/api/integraciones/ml-publicar/padron"
FORBIDDEN_KEYS = {"item_cost", "item_cost_usd", "prli_price_Final_Pesos", "price", "margin"}


@pytest.fixture
def padron_permiso(rol_admin, grant_permiso):
    grant_permiso(rol_admin, PERMISO_PADRON)


def _item(db, item_id: int, stamp: datetime | None, **raw) -> None:
    db.add(
        TBItem(
            comp_id=1,
            item_id=item_id,
            item_code=f"C-{item_id}",
            item_desc=f"item {item_id}",
            item_lastUpdate_byProcess=stamp,
            raw={"item_disabled": "0", "item_not4Sale": "0", **raw},
        )
    )
    db.commit()


def test_requires_auth(client):
    assert client.get(URL).status_code == 401


def test_requires_permiso(client, auth_headers):
    assert client.get(URL, headers=auth_headers).status_code == 403


def test_abm_refresh_permiso_alone_is_not_enough(client, admin_auth_headers, rol_admin, grant_permiso):
    assert PERMISO_PADRON != PERMISO_ABM_REFRESH
    grant_permiso(rol_admin, PERMISO_ABM_REFRESH)
    assert client.get(URL, headers=admin_auth_headers).status_code == 403


def test_never_returns_cost_or_price_keys(client, admin_auth_headers, padron_permiso, db):
    _item(db, 1, datetime(2026, 6, 1), item_cost=10.5, item_cost_usd=9, prli_price_Final_Pesos=99, price=1, margin=2)
    body = client.get(URL, headers=admin_auth_headers).json()
    item = body["items"][0]
    assert FORBIDDEN_KEYS.isdisjoint(item["raw"])
    assert FORBIDDEN_KEYS.isdisjoint(item)
    assert item["raw"]["item_disabled"] == "0"


def test_include_stock_is_opt_in(client, admin_auth_headers, padron_permiso, db):
    # stock comes from productos_erp.stock (depósito 1); a raw "stock" key is ignored
    _item(db, 1, datetime(2026, 6, 1), stock="99")
    _item(db, 2, datetime(2026, 6, 2))
    db.add(ProductoERP(item_id=1, codigo="C-1", stock=3))
    db.commit()
    default = client.get(URL, headers=admin_auth_headers).json()["items"]
    with_stock = client.get(URL, headers=admin_auth_headers, params={"include_stock": "true"}).json()["items"]
    assert [i["stock"] for i in default] == [None, None]
    assert [(i["item_id"], i["stock"]) for i in with_stock] == [(1, 3.0), (2, None)]
    assert all("stock" not in i["raw"] for i in default + with_stock)


def test_delta_by_byprocess_and_flags(client, admin_auth_headers, padron_permiso, db):
    _item(db, 1, datetime(2026, 1, 1))
    _item(db, 2, datetime(2026, 6, 1), item_disabled="1")
    r = client.get(URL, headers=admin_auth_headers, params={"updated_since": "2026-03-01T00:00:00-03:00"})
    assert r.status_code == 200, r.text[:300]
    items = r.json()["items"]
    assert [i["item_id"] for i in items] == [2]
    assert items[0]["item_disabled"] is True
    assert items[0]["active"] is False
    assert items[0]["item_lastUpdate_byProcess"] == "2026-06-01T00:00:00"


def test_active_is_the_sum_of_both_flags(client, admin_auth_headers, padron_permiso, db):
    _item(db, 1, datetime(2026, 1, 1))
    _item(db, 2, datetime(2026, 1, 2), item_disabled="1")
    _item(db, 3, datetime(2026, 1, 3), item_not4Sale="1")
    by_id = {i["item_id"]: i for i in client.get(URL, headers=admin_auth_headers).json()["items"]}
    assert {k: v["active"] for k, v in by_id.items()} == {1: True, 2: False, 3: False}
    assert by_id[2]["item_disabled"] is True and by_id[3]["item_not4sale"] is True  # flags stay


def test_cursor_second_page_has_more_and_order(client, admin_auth_headers, padron_permiso, db):
    for i in range(1, 6):
        _item(db, i, datetime(2026, 1, i))
    page1 = client.get(URL, headers=admin_auth_headers, params={"page_size": 2}).json()
    assert [i["item_id"] for i in page1["items"]] == [1, 2]
    assert page1["has_more"] is True and page1["next_cursor"]
    page2 = client.get(URL, headers=admin_auth_headers, params={"page_size": 2, "cursor": page1["next_cursor"]}).json()
    assert [i["item_id"] for i in page2["items"]] == [3, 4]
    last = client.get(URL, headers=admin_auth_headers, params={"page_size": 2, "cursor": page2["next_cursor"]}).json()
    assert [i["item_id"] for i in last["items"]] == [5]
    assert last["has_more"] is False and last["next_cursor"] is None


def test_bad_cursor_and_page_size_422(client, admin_auth_headers, padron_permiso):
    assert client.get(URL, headers=admin_auth_headers, params={"cursor": "%%%"}).status_code == 422
    assert client.get(URL, headers=admin_auth_headers, params={"page_size": 1001}).status_code == 422
