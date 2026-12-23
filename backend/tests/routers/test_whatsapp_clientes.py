"""`GET /api/whatsapp/clientes` (WAHA stage 1 PR3, linker B; orchestrator 2026-12-03: "the linker must not widen
access"): the customer search of "Números para vincular", gated by `whatsapp.vincular` on the backend, with the same
search as the Clientes list (`app.services.clientes_busqueda`). `/api/clientes` is not changed. Invented customers."""

from __future__ import annotations

import pytest

from app.models.tb_customer import TBCustomer

URL = "/api/whatsapp/clientes"


@pytest.fixture()
def clientes(db):
    db.add_all(
        [
            TBCustomer(
                comp_id=1,
                cust_id=101,
                cust_name="FERRETERIA UNO",
                cust_taxnumber="30-71234567-1",
                cust_address="Av. Siempre Viva 742",
                cust_city="CABA",
            ),
            TBCustomer(
                comp_id=1,
                cust_id=202,
                cust_name="PEREZ JUAN",
                cust_taxnumber="23.456.789",
                cust_address="Calle Falsa 123",
                cust_city="Rosario",
            ),
            TBCustomer(comp_id=2, cust_id=303, cust_name="PEREZ OTRA EMPRESA", cust_taxnumber="23.456.789"),
        ]
    )
    db.flush()


@pytest.fixture()
def vincular(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "whatsapp.vincular")


def _codigos(client, headers, q):
    r = client.get(URL, params={"q": q}, headers=headers)
    assert r.status_code == 200, r.text
    return [c["cust_id"] for c in r.json()]


def test_needs_the_whatsapp_link_permission(client, auth_headers, clientes):
    assert client.get(URL, params={"q": "perez"}, headers=auth_headers).status_code == 403


def test_needs_a_login(client, clientes):
    assert client.get(URL, params={"q": "perez"}).status_code == 401


@pytest.mark.parametrize(
    "q, esperado",
    [
        ("perez", [202]),
        ("falsa 123", [202]),
        ("30712345671", [101]),
        ("23.456.789", [202]),
        ("71234567", [101]),
        ("202", [202]),
        ("rosario", [202]),
    ],
)
def test_finds_like_the_clientes_list_in_company_1_only(client, auth_headers, clientes, vincular, q, esperado):
    assert _codigos(client, auth_headers, q) == esperado


def test_answers_only_what_the_linker_shows(client, auth_headers, clientes, vincular):
    assert client.get(URL, params={"q": "ferreteria"}, headers=auth_headers).json() == [
        {
            "cust_id": 101,
            "cust_name": "FERRETERIA UNO",
            "cust_taxnumber": "30-71234567-1",
            "cust_address": "Av. Siempre Viva 742",
            "cust_city": "CABA",
        }
    ]


def test_unicode_digits_are_text_not_a_code(client, auth_headers, clientes, vincular):
    """'²' passes str.isdigit() but is not a customer code: no int() on it, no 500."""
    for q in ("²²", "١٢٣"):
        r = client.get(URL, params={"q": q}, headers=auth_headers)
        assert r.status_code == 200, r.text


def test_short_or_too_many(client, auth_headers, clientes, vincular):
    assert client.get(URL, params={"q": "p"}, headers=auth_headers).status_code == 422
    assert client.get(URL, params={"q": "perez", "limit": 51}, headers=auth_headers).status_code == 422
    assert _codigos(client, auth_headers, "  pe ") == [202]
