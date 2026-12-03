"""The customer search shared by the Clientes list and export (`/api/clientes?search=`) and the WhatsApp linker B
(`/api/whatsapp/clientes`), so both find the same customers for the same text."""

from __future__ import annotations

import re

from sqlalchemy import func, or_

from app.models.tb_customer import TBCustomer


def condicion_busqueda(search: str):
    """Any customer field (WAHA linker B, owner L13: "dni, cuit, nombre, dirección, cualquier dato"): name, business
    name, CUIT as stored, email, city and address; a CUIT or DNI typed with or without dots, dashes or spaces (7+
    digits, also a DNI inside a CUIT); the exact customer code when it is all digits."""
    texto = search.strip()
    condiciones = [
        column.ilike(f"%{texto}%")
        for column in (
            TBCustomer.cust_name,
            TBCustomer.cust_name1,
            TBCustomer.cust_taxnumber,
            TBCustomer.cust_email,
            TBCustomer.cust_city,
            TBCustomer.cust_address,
        )
    ]
    # ASCII digits only: "²" or other Unicode digits are text, never a code nor a CUIT.
    digitos = re.sub(r"[^0-9]", "", texto)
    if len(digitos) >= 7 and not re.search(r"[^0-9\s.\-/]", texto):
        solo_digitos = TBCustomer.cust_taxnumber
        for separador in ("-", ".", " ", "/"):
            solo_digitos = func.replace(solo_digitos, separador, "")
        condiciones.append(solo_digitos.like(f"%{digitos}%"))
    # A customer code fits the int4 column; longer digits (a CUIT) only match the text fields.
    if re.fullmatch(r"[0-9]+", texto) and int(texto) < 2**31:
        condiciones.append(TBCustomer.cust_id == int(texto))
    return or_(*condiciones)
