"""The "Pedidos" tab's API (tn-pedidos-sombra S6): the shadow rows with filters and counts, one row's comparison, and
the report of GBP's `st_id` per payment kind. Read-only, behind `tn.vinculaciones.ver`, and no personal data in a
list: no name, email, phone or document."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from app.models.tn_order_gbp import TnOrderGbp
from tests.services.tn_pedidos_sombra.conftest import NOW, seed_gbp_order, seed_order

URL = "/api/tn-vinculaciones/pedidos"
VER = "tn.vinculaciones.ver"
CORREGIR = "tn.vinculaciones.corregir"
LIST_KEYS = {
    "tn_order_id",
    "number",
    "tn_created_at",
    "status",
    "payment_status",
    "total",
    "state",
    "review_reasons",
    "payment_kind",
    "target_ssos_id",
    "comparison_status",
    "unexplained",
    "gbp_soh_id",
    "gbp_bra_id",
    "would_actions",
    "built_at",
    "compared_at",
}


def shadow_row(tn_order_id: int, **over) -> TnOrderGbp:
    base = {
        "tn_order_id": tn_order_id,
        "state": "built",
        "review_reasons": [],
        "target_ssos_id": 20,
        "payment_kind": "mp_credit_card",
        "payload": {"internal_annotation": f"Orden: {tn_order_id}  ({tn_order_id})", "lines": []},
        "built_at": NOW,
        "tn_updated_at_seen": NOW,
        "comparison_status": "pending",
        "comparison": None,
        "would_actions": [],
    }
    base.update(over)
    return TnOrderGbp(**base)


@pytest.fixture()
def puede_ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, VER)


@pytest.fixture()
def pedidos(db) -> None:
    """101 match (area 20), 102 diff on the seller (area 10), 103 review (area 10), 104 gbp_missing (area 10),
    105 skipped with a cancel. GBP's orders 7001 (st_id 26) and 7002 (st_id 19)."""
    for index, tn_id in enumerate((101, 102, 103, 104, 105)):
        seed_order(
            db,
            tn_id,
            lines=(),
            number=2000 + index,
            tn_created_at=NOW - timedelta(hours=5 - index),
            contact_name="Persona Inventada",
            contact_email="inventada@example.com",
            contact_phone="+54 11 5555 0000",
            contact_identification="20123456786",
        )
    seed_gbp_order(db, 101, soh_id=7001, st_id=26)
    seed_gbp_order(db, 102, soh_id=7002, st_id=19, sm_id=9)
    seed_gbp_order(db, 105, soh_id=7005, st_id=26, ssos_id=5)
    fields_match = {"seller": {"ours": 5, "gbp": 5, "equal": True, "expected": False}}
    fields_diff = {"seller": {"ours": 5, "gbp": 9, "equal": False, "expected": False}}
    db.add_all(
        [
            shadow_row(
                101, comparison_status="match", gbp_soh_id=7001, gbp_bra_id=45, comparison={"fields": fields_match}
            ),
            shadow_row(
                102,
                payment_kind="transfer",
                target_ssos_id=10,
                comparison_status="diff",
                gbp_soh_id=7002,
                gbp_bra_id=45,
                comparison={"fields": fields_diff, "context": {}},
            ),
            shadow_row(
                103, state="review", review_reasons=["item_link_duda"], target_ssos_id=10, payment_kind="transfer"
            ),
            shadow_row(104, payment_kind="transfer", target_ssos_id=10, comparison_status="gbp_missing"),
            shadow_row(
                105,
                state="skipped",
                review_reasons=["cancelled_in_tn"],
                target_ssos_id=None,
                payment_kind=None,
                payload=None,
                comparison_status="match",
                gbp_soh_id=7005,
                gbp_bra_id=45,
                would_actions=[{"action": "cancel", "gbp_ssos_id": 5}],
            ),
        ]
    )
    db.flush()


def ids(response) -> list[int]:
    return [row["tn_order_id"] for row in response.json()["rows"]]


class TestPermissions:
    @pytest.mark.parametrize("path", [URL, f"{URL}/resumen", f"{URL}/101"])
    def test_reading_needs_ver(self, client, auth_headers, pedidos, path) -> None:
        r = client.get(path, headers=auth_headers)

        assert r.status_code == 403, r.text
        assert VER in r.text

    @pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
    def test_there_is_no_way_to_write(self, client, auth_headers, pedidos, puede_ver, method) -> None:
        r = getattr(client, method)(f"{URL}/101", headers=auth_headers)

        assert r.status_code == 405, r.text


class TestList:
    def test_newest_first_with_the_columns_of_the_tab_and_no_personal_data(
        self, client, auth_headers, pedidos, puede_ver
    ) -> None:
        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["total"], body["page"], body["page_size"]) == (5, 1, 50)
        assert ids(r) == [105, 104, 103, 102, 101]
        assert {key for row in body["rows"] for key in row} == LIST_KEYS
        for personal in ("Persona Inventada", "inventada@example.com", "5555", "20123456786"):
            assert personal not in r.text
        first = body["rows"][4]
        assert (first["number"], first["status"], first["payment_status"], Decimal(first["total"])) == (
            2000,
            "open",
            "paid",
            Decimal("1210.00"),
        )
        assert (first["comparison_status"], first["gbp_soh_id"], first["unexplained"]) == ("match", 7001, [])

    def test_the_unexplained_fields_name_what_differs(self, client, auth_headers, pedidos, puede_ver) -> None:
        rows = {row["tn_order_id"]: row for row in client.get(URL, headers=auth_headers).json()["rows"]}

        assert rows[102]["unexplained"] == ["seller"]
        assert rows[103]["unexplained"] == []

    @pytest.mark.parametrize(
        ("status", "expected"),
        [("diff", [102]), ("match", [105, 101]), ("review", [103]), ("gbp_missing", [104]), ("pending", [103])],
    )
    def test_each_filter_lists_its_rows(self, client, auth_headers, pedidos, puede_ver, status, expected) -> None:
        r = client.get(URL, headers=auth_headers, params={"status": status})

        assert ids(r) == expected and r.json()["total"] == len(expected)

    @pytest.mark.parametrize(("area", "expected"), [(10, [104, 103, 102]), (20, [101])])
    def test_the_area_filter_is_the_target_ssos(self, client, auth_headers, pedidos, puede_ver, area, expected) -> None:
        assert ids(client.get(URL, headers=auth_headers, params={"area": area})) == expected

    def test_a_filter_and_an_area_combine(self, client, auth_headers, pedidos, puede_ver) -> None:
        r = client.get(URL, headers=auth_headers, params={"status": "gbp_missing", "area": 10})

        assert ids(r) == [104]

    def test_it_is_paginated(self, client, auth_headers, pedidos, puede_ver) -> None:
        r = client.get(URL, headers=auth_headers, params={"page": 2, "page_size": 2})

        assert ids(r) == [103, 102] and r.json()["total"] == 5

    @pytest.mark.parametrize(
        "params",
        [{"status": "sent"}, {"area": 5}, {"page": 0}, {"page_size": 201}],
        ids=["status", "area", "page", "size"],
    )
    def test_bad_filters_are_a_422(self, client, auth_headers, pedidos, puede_ver, params) -> None:
        assert client.get(URL, headers=auth_headers, params=params).status_code == 422


class TestSummary:
    def test_counts_per_filter_and_per_area(self, client, auth_headers, pedidos, puede_ver) -> None:
        r = client.get(f"{URL}/resumen", headers=auth_headers)

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["counts"] == {"diff": 1, "match": 2, "review": 1, "gbp_missing": 1, "pending": 1}
        assert body["by_area"] == {"10": 3, "20": 1}

    def test_gbps_st_id_per_payment_kind(self, client, auth_headers, pedidos, puede_ver) -> None:
        body = client.get(f"{URL}/resumen", headers=auth_headers).json()

        assert body["st_id_by_payment_kind"] == [
            {"payment_kind": "mp_credit_card", "gbp_st_id": 26, "orders": 1},
            {"payment_kind": "transfer", "gbp_st_id": 19, "orders": 1},
        ]

    def test_an_empty_shadow_has_zero_counts_and_no_report(self, client, auth_headers, puede_ver) -> None:
        body = client.get(f"{URL}/resumen", headers=auth_headers).json()

        assert body["counts"] == {"diff": 0, "match": 0, "review": 0, "gbp_missing": 0, "pending": 0}
        assert (body["by_area"], body["st_id_by_payment_kind"]) == ({"10": 0, "20": 0}, [])


class TestDetail:
    def test_one_order_with_its_payload_and_its_field_by_field_comparison(
        self, client, auth_headers, pedidos, puede_ver
    ) -> None:
        r = client.get(f"{URL}/102", headers=auth_headers)

        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) == LIST_KEYS | {"payload", "comparison", "error"}
        assert body["payload"]["internal_annotation"] == "Orden: 102  (102)"
        assert body["comparison"]["fields"]["seller"] == {"ours": 5, "gbp": 9, "equal": False, "expected": False}
        assert body["unexplained"] == ["seller"]

    def test_an_unknown_order_is_a_404(self, client, auth_headers, pedidos, puede_ver) -> None:
        assert client.get(f"{URL}/999", headers=auth_headers).status_code == 404
