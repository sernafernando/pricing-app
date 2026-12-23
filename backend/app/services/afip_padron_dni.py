"""Identity data for a DNI from ARCA's Padrón A13 only (cargador-dni-consumidor-final).

A DNI buyer is always loaded as Consumidor Final, so the tax condition is never asked: this module never calls the
Constancia de Inscripción (A5) nor A4. It only uses A13:

1. `getIdPersonaListByDocumento` (token, sign, cuitRepresentada, documento) -> the CUIT/CUIL list of that DNI
   (`idPersonaListReturn/idPersona[]`; the cert was checked live on 21/12).
2. `getPersona` on each CUIT -> name and address, to prefill the form.

Logs never carry the document or the CUIT.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from typing import Any

import httpx

from app.services import afip_service
from app.services.afip_service import (
    _PADRON_SERVICES,
    _SOAPENV_NS,
    AfipService,
    AfipServiceError,
    _localname,
    _padron_url,
    _raise_if_soap_fault,
)

logger = logging.getLogger(__name__)

WSID_A13 = "ws_sr_padron_a13"
OPERACION_LISTA = "getIdPersonaListByDocumento"
# A DNI usually maps to one CUIT/CUIL; a few have two. Never more getPersona calls than this per search.
MAX_CUITS = 5
# Faultstrings A13 uses when nobody has the document: an empty answer, not a failure.
_SIN_PERSONA = ("inexistente", "no existe", "no se encontr")


def _build_lista_envelope(token: str, sign: str, cuit_representada: int, documento: str) -> str:
    namespace = _PADRON_SERVICES[WSID_A13][1]
    envelope = ET.Element(f"{{{_SOAPENV_NS}}}Envelope")
    ET.SubElement(envelope, f"{{{_SOAPENV_NS}}}Header")
    soap_body = ET.SubElement(envelope, f"{{{_SOAPENV_NS}}}Body")
    call = ET.SubElement(soap_body, f"{{{namespace}}}{OPERACION_LISTA}")
    # Unqualified parts, like getPersona.
    ET.SubElement(call, "token").text = token
    ET.SubElement(call, "sign").text = sign
    ET.SubElement(call, "cuitRepresentada").text = str(cuit_representada)
    ET.SubElement(call, "documento").text = documento
    return ET.tostring(envelope, encoding="unicode")


def _parse_lista(body: str) -> list[str]:
    """`idPersonaListReturn/idPersona[]` -> CUITs in ARCA's order, without repeats. A "nobody has it" fault is []."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise AfipServiceError("Respuesta de padrón malformada", detail=f"No se pudo parsear el XML ({exc})") from exc
    try:
        _raise_if_soap_fault(root)
    except AfipServiceError as error:
        if any(texto in (error.detail or "").lower() for texto in _SIN_PERSONA):
            return []
        raise
    cuits: list[str] = []
    for element in root.iter():
        if _localname(element.tag) == "idPersona":
            valor = (element.text or "").strip()
            if valor.isdigit() and valor not in cuits:
                cuits.append(valor)
    return cuits


async def cuits_por_documento(service: AfipService, documento: str) -> list[str]:
    """The CUIT/CUIL list ARCA A13 has for a DNI (at most `MAX_CUITS`). Raises `AfipServiceError` on any failure."""
    ta = await service._get_ta(WSID_A13)
    envelope = _build_lista_envelope(ta["token"], ta["sign"], int(service.CUIT), documento)
    try:
        # Through the module, so the shared client (and a test's fake transport) is the one `_query_ws` uses.
        resp = await afip_service._http_client().post(
            _padron_url(WSID_A13),
            content=envelope.encode("utf-8"),
            headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": ""},
        )
    except httpx.HTTPError as exc:
        raise AfipServiceError(f"Error de red consultando AFIP {WSID_A13}", detail=type(exc).__name__) from exc
    if resp.status_code not in (200, 500):
        raise AfipServiceError(f"Error consultando AFIP {WSID_A13} (HTTP {resp.status_code})")
    # A13 answers a SOAP fault with HTTP 500: parsed above as data.
    return _parse_lista(resp.text)[:MAX_CUITS]


async def persona_a13(service: AfipService, cuit: str) -> dict[str, Any]:
    """A13 `getPersona` only: identity and address, never tax data."""
    return await service._query_ws(WSID_A13, cuit)
