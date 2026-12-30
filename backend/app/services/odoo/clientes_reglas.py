"""What Odoo gets of each customer, and why one cannot be invoiced (odoo-roadmap track C, all customers in Odoo).

Pure rules, no database and no Odoo. Nobody is left out for its data (owner, 23/12): a customer with a wrong or missing
document goes too, without the document Odoo would refuse, and with the reason that keeps it from being invoiced
(`pricing_block`, addon `pricing_bridge_links`). Two customers sharing a valid document are not blocked.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional

from app.services.afip_service import (
    CONDICION_EXENTO,
    CONDICION_MONOTRIBUTISTA,
    CONDICION_RESPONSABLE_INSCRIPTO,
    canonical_condicion_iva,
    validar_cuit,
)
from app.services.gbp.clientes import TIPO_DOCUMENTO_GBP
from app.services.odoo.facturas import CODIGO_CONDICION, CODIGO_DOCUMENTO

# The codes are the addon's (`customers.BLOCKS`), which has the text for each.
NO_NAME = "no_name"
NO_DOCUMENT = "no_document"
BAD_DOCUMENT = "bad_document"
NO_CONDITION = "no_condition"
NEEDS_CUIT = "needs_cuit"
BLOCKS = (NO_NAME, NO_DOCUMENT, BAD_DOCUMENT, NO_CONDITION, NEEDS_CUIT)

_ONLY_WITH_CUIT = {CONDICION_RESPONSABLE_INSCRIPTO, CONDICION_MONOTRIBUTISTA, CONDICION_EXENTO}
_EMAIL = re.compile(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;.]+")


@dataclass(frozen=True)
class Customer:
    """A customer as Pricing has it now: the corrections in force already applied."""

    pricing_cust_id: int
    name: Optional[str]
    document: Optional[str]
    gbp_document_type: Optional[int]
    condition: Optional[str]  # any label Pricing stores
    active: bool = True
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    zip_code: Optional[str] = None


@dataclass(frozen=True)
class Document:
    type: Optional[str] = None  # CUIT, CUIL or DNI
    number: Optional[str] = None
    problem: Optional[str] = None


def read_document(text: Optional[str], gbp_type: Optional[int]) -> Document:
    """The document its digits say, whatever type GBP gave it. GBP's type only tells a CUIL from a CUIT."""
    digits = "".join(c for c in text or "" if c in "0123456789")
    if len(set(digits)) <= 1:  # nothing, or filler such as 00000000
        return Document(problem=NO_DOCUMENT)
    if len(digits) == 11 and validar_cuit(digits):
        return Document("CUIL" if gbp_type == TIPO_DOCUMENTO_GBP["CUIL"] else "CUIT", digits)
    if len(digits) in (7, 8):
        return Document("DNI", digits)
    return Document(problem=BAD_DOCUMENT)


def _clean(text: Optional[str]) -> str:
    return " ".join((text or "").split())


def block(customer: Customer) -> Optional[str]:
    """Why it cannot be invoiced (the first reason of `BLOCKS`), or None."""
    if not _clean(customer.name):
        return NO_NAME
    document = read_document(customer.document, customer.gbp_document_type)
    if document.problem:
        return document.problem
    condition = canonical_condicion_iva(customer.condition)
    if condition not in CODIGO_CONDICION:
        return NO_CONDITION
    return NEEDS_CUIT if document.type == "DNI" and condition in _ONLY_WITH_CUIT else None


@dataclass(frozen=True)
class FiscalIds:
    """Odoo's ids by ARCA code."""

    documents: Mapping[str, int]
    conditions: Mapping[str, int]


def contact_values(customer: Customer) -> dict[str, Any]:
    """The ones a person changes in Pricing."""
    email = _clean(customer.email)
    return {
        "name": _clean(customer.name) or f"Cliente {customer.pricing_cust_id}",
        "email": email if _EMAIL.fullmatch(email) else False,
        "phone": _clean(customer.phone) or False,
        "street": _clean(customer.address) or False,
        "city": _clean(customer.city) or False,
        "zip": _clean(customer.zip_code) or False,
    }


def odoo_values(customer: Customer, ids: FiscalIds) -> dict[str, Any]:
    """The contact's fields. Every one is always there: what Pricing no longer has is emptied in Odoo too."""
    document = read_document(customer.document, customer.gbp_document_type)
    condition = CODIGO_CONDICION.get(canonical_condicion_iva(customer.condition) or "")
    return {
        **contact_values(customer),
        "pricing_cust_id": customer.pricing_cust_id,
        "ref": str(customer.pricing_cust_id),
        "active": customer.active,
        "vat": document.number or False,
        "l10n_latam_identification_type_id": ids.documents[CODIGO_DOCUMENTO[document.type]] if document.type else False,
        "l10n_ar_afip_responsibility_type_id": ids.conditions[condition] if condition else False,
        "pricing_block": block(customer) or False,
    }


def fingerprint(values: Mapping[str, Any]) -> str:
    """Tells whether anything changed since Odoo accepted it."""
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
