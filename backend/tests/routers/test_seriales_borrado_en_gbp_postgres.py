"""Seriales readers skip sale orders flagged as gone from GBP (`soh_borrado_en_gbp_at`), exactly as if
`sync_archived_orders` had deleted the header: each lookup falls through to the fallback it reached for a deleted
order (the history snapshot, the ML header, the order id as pack id), and the present order answers as before.

Postgres (`tests/routers/_pg_app`). Network calls (ML claims, webhook previews, gbp-parser, ML messages) are stubbed.
Invented data only.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Iterator
from unittest.mock import MagicMock, patch

import pytest

from app.models.commercial_transaction import CommercialTransaction
from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.mercadolibre_order_shipping import MercadoLibreOrderShipping
from app.models.sale_order_header import SaleOrderHeader
from app.models.sale_order_header_history import SaleOrderHeaderHistory
from app.models.tb_customer import TBCustomer
from app.models.tb_item_serials import TbItemSerial
from app.models.tb_sale_order_serial import TbSaleOrderSerial
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name

pytestmark = pytest.mark.postgres

COMP, BRA = 1, 7
FLAG = datetime(2026, 11, 30, 3, 0)
CREADO = datetime(2026, 10, 5, 10, 0)


def _header(db, soh_id: int, flagged: bool, **extra) -> None:
    db.add(
        SaleOrderHeader(
            comp_id=COMP,
            bra_id=BRA,
            soh_id=soh_id,
            soh_cd=CREADO,
            soh_total=Decimal("100"),
            soh_borrado_en_gbp_at=FLAG if flagged else None,
            **extra,
        )
    )


def _history(db, soh_id: int, **extra) -> None:
    db.add(SaleOrderHeaderHistory(comp_id=COMP, bra_id=BRA, soh_id=soh_id, sohh_id=1, soh_cd=CREADO, **extra))


def _ml_header(db, mlo_id: int, **extra) -> None:
    db.add(MercadoLibreOrderHeader(comp_id=COMP, mlo_id=mlo_id, mlo_cd=CREADO, mlo_status="paid", **extra))


@pytest.fixture(autouse=True)
def _permisos(rol_admin, grant_permiso) -> None:
    """The backend now asks for the screens' permissions (security, same class as #2742): Traza and RMA."""
    grant_permiso(rol_admin, "traza.ver")
    grant_permiso(rol_admin, "rma.ver")


@pytest.fixture(autouse=True)
def _sin_red() -> Iterator[None]:
    with (
        patch("app.routers.seriales_traza._fetch_claims_by_order_ids", return_value=[]),
        patch("app.routers.seriales_traza_ml._fetch_claims_by_order_ids", return_value=[]),
        patch("app.routers.seriales_traza_ml._fetch_webhook_previews", return_value=[]),
    ):
        yield


def _get(client, headers, url: str):
    return client.get(url, headers=headers)


# ── /seriales/traza/{serial} ────────────────────────────────────────────────────────────────────────────────────


def _serial(db, is_id: int, serial: str, cust_id: int, soh_id: int) -> None:
    db.add(CommercialTransaction(ct_transaction=990000 + is_id, comp_id=COMP, bra_id=BRA, cust_id=cust_id))
    db.add(
        TbItemSerial(comp_id=COMP, is_id=is_id, bra_id=BRA, is_serial=serial, item_id=11, ct_transaction=990000 + is_id)
    )
    db.add(TbSaleOrderSerial(comp_id=COMP, bra_id=BRA, sose_id=is_id, is_id=is_id, soh_id=soh_id))


def test_traza_serial_skips_a_flagged_order_and_falls_back_to_its_history(client, admin_auth_headers, db) -> None:
    """QUERY_PEDIDOS (serial -> order) and the customer fallback (QUERY_PEDIDOS_VIA_CUSTID_SOH): a flagged order is
    found by neither, so the history snapshot answers, as for a deleted order."""
    db.add(TBCustomer(comp_id=COMP, cust_id=61001, cust_name="Cliente Presente"))
    db.add(TBCustomer(comp_id=COMP, cust_id=61002, cust_name="Cliente Borrado"))
    _header(db, 960001, flagged=False, cust_id=61001, mlshippingid=4400600001)
    _header(db, 960002, flagged=True, cust_id=61002, mlshippingid=4400600002)
    _history(db, 960002, cust_id=61002)
    _serial(db, 1, "SNPRESENTE", 61001, 960001)
    _serial(db, 2, "SNBORRADO", 61002, 960002)
    db.flush()

    presente = _get(client, admin_auth_headers, "/api/seriales/traza/SNPRESENTE")
    borrado = _get(client, admin_auth_headers, "/api/seriales/traza/SNBORRADO")

    assert presente.status_code == 200, presente.text
    assert [(p["soh_id"], p["shipping_id"]) for p in presente.json()["pedidos"]] == [(960001, 4400600001)]
    assert borrado.status_code == 200, borrado.text
    # The history query has no shipping id: the row came from tb_sale_order_header_history, not the flagged header.
    assert [(p["soh_id"], p["shipping_id"]) for p in borrado.json()["pedidos"]] == [(960002, None)]


# ── /seriales/traza/cliente/{cust_id} ───────────────────────────────────────────────────────────────────────────


def test_traza_cliente_lists_only_present_orders(client, admin_auth_headers, db) -> None:
    db.add(TBCustomer(comp_id=COMP, cust_id=62001, cust_name="Cliente Inventado"))
    _header(db, 961001, flagged=False, cust_id=62001)
    _header(db, 961002, flagged=True, cust_id=62001)
    db.flush()

    resp = _get(client, admin_auth_headers, "/api/seriales/traza/cliente/62001")

    assert resp.status_code == 200, resp.text
    assert [p["soh_id"] for p in resp.json()["pedidos"]] == [961001]


# ── /seriales/orders/{order_id}/messages ────────────────────────────────────────────────────────────────────────


def test_order_messages_ignores_the_pack_of_a_flagged_order(client, admin_auth_headers, db) -> None:
    """The pack comes from the order's header: a flagged one is absent, so the order id is the pack, as when deleted."""
    _ml_header(db, 963001, ml_pack_id="7000000001")
    _ml_header(db, 963002, ml_pack_id="7000000002")
    _header(db, 962001, flagged=False, soh_mlid="2000800001", mlo_id=963001)
    _header(db, 962002, flagged=True, soh_mlid="2000800002", mlo_id=963002)
    db.flush()
    http = MagicMock()
    http.return_value.__enter__.return_value.get.return_value.status_code = 200
    http.return_value.__enter__.return_value.get.return_value.json.return_value = {"messages": []}

    with (
        patch("app.routers.seriales_messages.settings.ML_USER_ID", 12345),
        patch("app.routers.seriales_messages.httpx.Client", http),
    ):
        for order_id in ("2000800001", "2000800002"):
            assert _get(client, admin_auth_headers, f"/api/seriales/orders/{order_id}/messages").status_code == 200

    resources = [c.kwargs["params"]["resource"] for c in http.return_value.__enter__.return_value.get.call_args_list]
    assert [r.split("/")[3] for r in resources] == ["7000000001", "2000800002"]


# ── /seriales/traza/ml/{ml_id} ──────────────────────────────────────────────────────────────────────────────────


def _traza_ml(client, headers, ml_id: str) -> dict:
    resp = _get(client, headers, f"/api/seriales/traza/ml/{ml_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _ml_order(db, soh_id: int, mlo_id: int, value: str, flagged: bool) -> None:
    """An ML sale whose order id, pack id, shipping id and ERP guide are all `value`, with its ERP order."""
    _ml_header(db, mlo_id, mlorder_id=value, ml_pack_id=value, mlshippingid=value, mlbra_id=BRA)
    db.add(MercadoLibreOrderShipping(mlm_id=mlo_id, comp_id=COMP, mlo_id=mlo_id, mlshippingid=value))
    _header(db, soh_id, flagged=flagged, soh_mlid=value, soh_mlguia=value, mlo_id=mlo_id)
    _history(db, soh_id, mlo_id=mlo_id, soh_mlid=value)


@pytest.mark.parametrize(
    ("presente", "borrado", "busqueda_presente", "busqueda_borrado"),
    [
        # order id: QUERY_PEDIDOS_BY_MLID, then QUERY_PEDIDOS_BY_PACKID
        ("2000700001", "2000700002", "soh_mlid", "ml_pack_id_fallback_mlo_direct_sohh"),
        # shipping id: BY_MLGUIA, BY_SHIPPINGID, BY_MLID, BY_PACKID
        ("4400700001", "4400700002", "soh_mlguia", "ml_pack_id_fallback_mlo_direct_sohh"),
    ],
    ids=["order_id", "shipping_id"],
)
def test_traza_ml_skips_a_flagged_order_and_resolves_it_from_history(
    client, admin_auth_headers, db, presente, borrado, busqueda_presente, busqueda_borrado
) -> None:
    """A flagged order is found by none of the header lookups: the ML header fallback runs and
    `_resolve_archived_orders` takes the order from its history snapshot, exactly as for a deleted order."""
    _ml_order(db, 964001, 965001, presente, flagged=False)
    _ml_order(db, 964002, 965002, borrado, flagged=True)
    db.flush()

    con_pedido = _traza_ml(client, admin_auth_headers, presente)
    archivado = _traza_ml(client, admin_auth_headers, borrado)

    assert con_pedido["busqueda_por"] == busqueda_presente
    assert [p["soh_id"] for p in con_pedido["pedidos"]] == [964001]
    assert archivado["busqueda_por"] == busqueda_borrado
    assert [p["soh_id"] for p in archivado["pedidos"]] == [964002]


def test_traza_ml_gbp_fallback_does_not_return_a_flagged_order(client, admin_auth_headers, db) -> None:
    """gbp-parser names the order (QUERY_PEDIDOS_BY_SOHID, QUERY_PEDIDOS_BY_MLOID): a flagged one is not found
    locally, so the lookup ends in 404 as for a deleted order; the present one is found."""
    _header(db, 966001, flagged=False, mlo_id=967001)
    _header(db, 966002, flagged=True, mlo_id=967002)
    db.flush()
    gbp = {
        "zz-presente": [{"soh_id": 966001, "bra_id": BRA, "mlo_id": 967001}],
        "zz-borrado": [{"soh_id": 966002, "bra_id": BRA, "mlo_id": 967002}],
    }
    http = MagicMock()
    get = http.return_value.__enter__.return_value.get
    get.side_effect = lambda url, params: MagicMock(json=MagicMock(return_value=gbp[params["mlID"]]))

    with (
        patch("app.routers.seriales_traza_ml.settings.GBP_PARSER_URL", "http://gbp.invalid/parser"),
        patch("app.routers.seriales_traza_ml.httpx.Client", http),
    ):
        presente = _get(client, admin_auth_headers, "/api/seriales/traza/ml/zz-presente")
        borrado = _get(client, admin_auth_headers, "/api/seriales/traza/ml/zz-borrado")

    assert presente.status_code == 200, presente.text
    assert presente.json()["busqueda_por"] == "soh_mlid_fallback_gbp"
    assert [p["soh_id"] for p in presente.json()["pedidos"]] == [966001]
    assert borrado.status_code == 404, borrado.text
