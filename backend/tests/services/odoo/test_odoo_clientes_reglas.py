"""What Odoo gets of each customer and why one cannot be invoiced. Every document and name is invented."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.services.odoo import clientes_reglas as rules
from app.services.odoo.clientes_reglas import Customer, FiscalIds, block, fingerprint, odoo_values, read_document
from app.services.odoo.facturas import CODIGO_CONDICION, CODIGO_DOCUMENTO
from tests.services.odoo.test_odoo_clientes_addon import customers as addon

CUIT = "30000000007"
IDS = FiscalIds(
    documents={code: 10 + i for i, code in enumerate(CODIGO_DOCUMENTO.values())},
    conditions={code: 20 + i for i, code in enumerate(CODIGO_CONDICION.values())},
)
COMPANY = Customer(1, "Comercio Demo SA", "30-00000000-7", 1, "IVA Responsable Inscripto")
PERSON = Customer(2, "Persona Demo", "12.345.678", 5, "Consumidor Final")


@pytest.mark.parametrize(
    ("text", "gbp_type", "expected"),
    [
        ("30-00000000-7", 1, ("CUIT", CUIT, None)),
        (CUIT, 5, ("CUIT", CUIT, None)),  # GBP says DNI: the digits rule
        (CUIT, 2, ("CUIL", CUIT, None)),
        ("12.345.678", 1, ("DNI", "12345678", None)),
        ("1234567", 5, ("DNI", "1234567", None)),
        ("30000000008", 1, (None, None, rules.BAD_DOCUMENT)),
        ("123456", 5, (None, None, rules.BAD_DOCUMENT)),
        ("123456789", 5, (None, None, rules.BAD_DOCUMENT)),
        ("00000000", 5, (None, None, rules.NO_DOCUMENT)),
        ("99999999999", 1, (None, None, rules.NO_DOCUMENT)),
        ("sin datos", 5, (None, None, rules.NO_DOCUMENT)),
        ("", None, (None, None, rules.NO_DOCUMENT)),
        (None, None, (None, None, rules.NO_DOCUMENT)),
    ],
)
def test_the_document_is_what_its_digits_say(text, gbp_type, expected) -> None:
    document = read_document(text, gbp_type)
    assert (document.type, document.number, document.problem) == expected


@pytest.mark.parametrize(
    ("customer", "reason"),
    [
        (COMPANY, None),
        (PERSON, None),
        (replace(PERSON, document=CUIT), None),  # a Consumidor Final may have a CUIT
        (replace(COMPANY, name="  "), rules.NO_NAME),
        (replace(COMPANY, document="0"), rules.NO_DOCUMENT),
        (replace(COMPANY, document="30000000008"), rules.BAD_DOCUMENT),
        (replace(COMPANY, condition=None), rules.NO_CONDITION),
        (replace(COMPANY, condition="Indefinido/Unknown"), rules.NO_CONDITION),
        (replace(COMPANY, condition="Cliente del Exterior"), rules.NO_CONDITION),
        (replace(COMPANY, condition="Responsable No Inscripto"), rules.NO_CONDITION),
        (replace(PERSON, condition="IVA Responsable Inscripto"), rules.NEEDS_CUIT),
        (replace(PERSON, condition="Responsable Monotributo"), rules.NEEDS_CUIT),
        (replace(PERSON, condition="IVA Sujeto Exento"), rules.NEEDS_CUIT),
    ],
)
def test_who_cannot_be_invoiced_and_why(customer, reason) -> None:
    assert block(customer) == reason
    assert odoo_values(customer, IDS)["pricing_block"] == (reason or False)


def test_odoo_has_the_text_of_every_reason() -> None:
    assert set(rules.BLOCKS) == set(addon.BLOCKS)


def test_the_contact_of_a_company() -> None:
    customer = replace(
        COMPANY, email=" ventas@example.com ", phone="11 0000-0000", address="Calle  Demo 1", active=False
    )
    assert odoo_values(customer, IDS) == {
        "pricing_cust_id": 1,
        "name": "Comercio Demo SA",
        "ref": "1",
        "active": False,
        "email": "ventas@example.com",
        "phone": "11 0000-0000",
        "street": "Calle Demo 1",
        "city": False,
        "zip": False,
        "vat": CUIT,
        "l10n_latam_identification_type_id": IDS.documents["80"],
        "l10n_ar_afip_responsibility_type_id": IDS.conditions["1"],
        "pricing_block": False,
    }


def test_nobody_is_left_out_and_odoo_never_gets_what_it_would_refuse() -> None:
    values = odoo_values(Customer(7, None, "30000000008", 1, "Indefinido", email="demo@", phone=" "), IDS)
    assert values["name"] == "Cliente 7"
    refused = ("vat", "l10n_latam_identification_type_id", "l10n_ar_afip_responsibility_type_id", "email", "phone")
    assert [values[field] for field in refused] == [False] * 5


def test_the_addon_takes_every_field() -> None:
    addon.check([odoo_values(COMPANY, IDS), odoo_values(PERSON, IDS)], list(odoo_values(COMPANY, IDS)))
    source = (addon.__spec__.origin or "").replace("customers.py", "models/res_partner.py")
    with open(source, encoding="utf-8") as file:
        text = file.read()
    assert all(f'"{field}"' in text for field in odoo_values(COMPANY, IDS))


def test_the_fingerprint_changes_only_with_what_odoo_gets() -> None:
    values = odoo_values(COMPANY, IDS)
    assert fingerprint(values) == fingerprint(dict(reversed(values.items())))
    assert fingerprint(values) == fingerprint(odoo_values(replace(COMPANY, name="Comercio  Demo SA "), IDS))
    assert fingerprint(values) != fingerprint(odoo_values(replace(COMPANY, active=False), IDS))
