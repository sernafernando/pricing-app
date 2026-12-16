"""`GET /api/clientes?search=` (linker B of WAHA stage 1 PR3, owner L13: "buscás el cliente por dni, cuit, nombre,
dirección, cualquier dato"): besides name, business name, CUIT as stored, email and city, it now finds the address,
the CUIT or DNI typed with or without dots, dashes or spaces, and the exact customer code. Invented data."""

from __future__ import annotations

import pytest

from app.models.tb_customer import TBCustomer

URL = "/api/clientes"


@pytest.fixture(autouse=True)
def _ve_clientes(rol_ventas, grant_permiso):
    """The list asks the backend for the Clientes screen's permission (clientes.ver)."""
    grant_permiso(rol_ventas, "clientes.ver")


@pytest.fixture()
def clientes(db):
    db.add_all(
        [
            TBCustomer(
                comp_id=1,
                cust_id=101,
                cust_name="FERRETERIA UNO",
                cust_name1="Uno SRL",
                cust_taxnumber="30-71234567-1",
                cust_address="Av. Siempreviva 742",
                cust_city="Springfield",
                cust_email="uno@example.com",
            ),
            TBCustomer(
                comp_id=1,
                cust_id=202,
                cust_name="PEREZ JUAN",
                cust_taxnumber="23.456.789",
                cust_address="Calle Falsa 123",
                cust_city="Rosario",
            ),
            TBCustomer(comp_id=1, cust_id=742, cust_name="CLIENTE 742", cust_address="Otra 1"),
        ]
    )
    db.flush()


def _codigos(client, auth_headers, search):
    r = client.get(URL, params={"search": search}, headers=auth_headers)
    assert r.status_code == 200, r.text
    return sorted(c["cust_id"] for c in r.json()["clientes"])


@pytest.mark.parametrize(
    "search, esperado",
    [
        # Before: name, business name, CUIT as stored, email, city.
        ("ferreteria", [101]),
        ("uno srl", [101]),
        ("30-71234567", [101]),
        ("example.com", [101]),
        ("rosario", [202]),
        # Now: the address, the CUIT/DNI with any separators, the exact customer code.
        ("falsa 123", [202]),
        ("30712345671", [101]),
        ("30 71234567 1", [101]),
        ("23456789", [202]),
        ("23.456.789", [202]),
        ("71234567", [101]),  # a DNI inside a CUIT
        ("202", [202]),
        ("742", [101, 742]),  # the code, and the address number of another
    ],
)
def test_finds_by_any_customer_field(client, auth_headers, clientes, search, esperado):
    assert _codigos(client, auth_headers, search) == esperado


def test_unicode_digits_are_text_not_a_code(client, auth_headers, clientes):
    """'²' passes str.isdigit() but is not a customer code: no int() on it, no 500."""
    for q in ("²²", "١٢٣"):
        r = client.get(URL, params={"search": q}, headers=auth_headers)
        assert r.status_code == 200, r.text


def test_the_export_filters_like_the_list(client, auth_headers, clientes):
    from io import BytesIO

    from openpyxl import load_workbook

    r = client.post(f"{URL}/exportar", json={"campos": ["cust_id"], "search": "falsa 123"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    hoja = load_workbook(BytesIO(r.content)).active
    assert [fila[0] for fila in hoja.iter_rows(min_row=2, values_only=True) if fila[0] is not None] == [202]
