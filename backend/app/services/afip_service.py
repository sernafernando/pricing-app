"""
AfipService — integración directa con AFIP/ARCA (WSAA + padrón, SOAP).

Flujo:
  1. WSAA: se arma el TRA, se firma en CMS con el certificado propio y se
     llama `loginCms` → TA (token + sign) para el web service pedido.
  2. Padrón: `getPersona` sobre personaServiceA13 (datos base) y, como A13 no
     trae impuestos, `getPersona_v2` sobre la Constancia de Inscripción
     (personaServiceA5) para la condición ante IVA. Se fusionan ambos.

El certificado y la clave privada NUNCA salen del proceso: solo viaja la
firma CMS. Esa era la razón de dejar atrás afipsdk.com, que exigía subir la
clave privada en cada pedido de TA.

Los TA se cachean en memoria por wsid hasta su expiración (con margen de 5
minutos) y se comparten cifrados entre procesos (`afip_tickets`): WSAA da uno
solo por certificado y servicio. Toda la I/O va por un único `httpx.AsyncClient` compartido.

En desarrollo NO hay modo sin certificado: sin cert de homologación las
llamadas reales no pueden funcionar y la corrección se valida con los tests
mockeados (ver tests/unit/test_afip_wsaa.py y test_afip_padron.py).

Web services utilizados:
  - ws_sr_padron_a13             → getPersona (datos básicos; sin impuestos)
  - ws_sr_constancia_inscripcion → getPersona_v2 (impuestos, monotributo,
    actividades; manual WS_SR_constancia_inscripcion v4.1)
  - ws_sr_padron_a4 ya no se consulta: el certificado no puede habilitarse
    para A4. Queda registrado solo para `_padron_url`.
"""

import asyncio
import base64
import binascii
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, Optional

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.serialization import pkcs7

from app.core.config import settings
from app.core.logging import get_logger
from app.services import afip_tickets

logger = get_logger(__name__)

# IDs de impuestos clave en AFIP
IMPUESTO_IVA = 30
IMPUESTO_GANANCIAS_PERSONAS_FISICAS = 11
IMPUESTO_GANANCIAS_SOCIEDADES = 10
IMPUESTO_MONOTRIBUTO = 20
IMPUESTO_IVA_EXENTO = 32
IMPUESTO_IVA_NO_ALCANZADO = 34

# IVA condition labels returned by `derivar_condicion_iva`.
CONDICION_RESPONSABLE_INSCRIPTO = "Responsable Inscripto"
CONDICION_EXENTO = "IVA Exento"
CONDICION_MONOTRIBUTISTA = "Monotributista"
CONDICION_NO_ALCANZADO = "IVA No Alcanzado"
CONDICION_CONSUMIDOR_FINAL = "Consumidor Final"
# What ARCA's answer derives for an active clave with no regimes: the source
# is spelled out because it is an inference from missing taxes.
CONDICION_CONSUMIDOR_FINAL_ARCA = "Consumidor Final (ARCA: sin impuestos activos)"
# Legacy stored value (category abolished): never equal to anything ARCA derives.
CONDICION_RESPONSABLE_NO_INSCRIPTO = "Responsable No Inscripto"

WSID_A13 = "ws_sr_padron_a13"
WSID_CONSTANCIA = "ws_sr_constancia_inscripcion"

# Cache de Ticket de Acceso (TA) por wsid
# Estructura: {wsid: {"token": str, "sign": str, "expires_at": float}}
_ta_cache: dict[str, dict[str, Any]] = {}

# Un lock por wsid, para que un burst de consultas concurrentes tras el
# vencimiento del TA no dispare N logins simultáneos a WSAA (que rechaza el
# segundo login con "El CEE ya posee un TA valido...").
_ta_locks: dict[str, asyncio.Lock] = {}

# Until when a refusal is not waited on again: WSAA refused the wsid and no shared ticket appeared (its owner died
# before storing it). WSAA is still asked every time, but queued callers do not add the waits one after another.
_ta_refused_until: dict[str, float] = {}


def _ta_lock(wsid: str) -> asyncio.Lock:
    """Lock del wsid, creado on-demand.

    `setdefault` sobre un dict alcanza: no hay await entre la lectura y la
    escritura, así que dentro de un mismo event loop la creación del lock es
    atómica y todos los corrutinas obtienen la MISMA instancia.
    """
    return _ta_locks.setdefault(wsid, asyncio.Lock())


_PEM_BLOCK = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----(.*?)-----END \1-----", re.DOTALL)
_NON_BASE64 = re.compile(r"[^A-Za-z0-9+/=]")
_PEM_LINE = 64
# Line widths accepted when undoing the systemd form (RFC 7468 writers use 64,
# MIME-style base64 uses 76).
_MIN_PEM_LINE = 16
_MAX_PEM_LINE = 128


def _is_der(body: str) -> bool:
    """True when `body` is strict base64 of ONE complete DER SEQUENCE.

    The DER length header must match the decoded size exactly, which is what
    tells a real body apart from one that still carries (or lost) a stray `n`.
    """
    try:
        der = base64.b64decode(body, validate=True)
    except binascii.Error:
        return False
    if len(der) < 2 or der[0] != 0x30:
        return False
    length = der[1]
    if length < 0x80:
        return 2 + length == len(der)
    size = length & 0x7F
    if size == 0 or len(der) < 2 + size:
        return False
    return 2 + size + int.from_bytes(der[2 : 2 + size], "big") == len(der)


def _systemd_stripped_candidates(body: str) -> Iterator[str]:
    """Undo systemd's `\\n` -> `n` for ANY PEM line width.

    Drops the `n` after the header and before the footer, then, for each line
    width whose every (width+1)-th char is an `n` separator, yields the body
    with those separators removed — and only those, since base64 itself can
    contain `n`. The width is detected from the body (prod certs come wrapped at
    76 columns, keys at 64); the caller keeps the first candidate that is a
    complete DER, so a wrong width can never be accepted.
    """
    if body.startswith("n"):
        body = body[1:]
    if body.endswith("n"):
        body = body[:-1]
    for width in range(_MIN_PEM_LINE, _MAX_PEM_LINE + 1):
        step = width + 1
        separators = body[width::step]
        if not separators or any(sep != "n" for sep in separators):
            continue
        yield "".join(body[i : i + width] for i in range(0, len(body), step))


def _restore_pem(value: str) -> str:
    """
    Rebuild a valid PEM (cert/key) from however AFIP_CERT/AFIP_KEY reached us.

    Accepted forms:
      - real multi-line PEM (LF or CRLF);
      - single line with literal `\\n` (or `\\r\\n`), escaped any number of times;
      - the systemd `EnvironmentFile=` form: an unquoted `\\n` loses its
        backslash, so the value arrives as `-----BEGIN X-----nMIIB...n-----END X-----n`;
      - header + base64 + footer glued with no separator at all.

    The block is rebuilt from its BEGIN/END markers: the base64 body is cleaned,
    validated as DER and re-wrapped at 64 chars. Values without PEM markers are
    returned unchanged so cryptography rejects them with its usual error.
    """
    if not value:
        return value
    text = value.replace("\\r", "").replace("\r", "")
    while "\\n" in text:
        text = text.replace("\\n", "\n")

    match = _PEM_BLOCK.search(text)
    if not match:
        return text
    label, raw_body = match.groups()

    cleaned = _NON_BASE64.sub("", raw_body)
    body = next(
        (candidate for candidate in (cleaned, *_systemd_stripped_candidates(cleaned)) if _is_der(candidate)),
        cleaned,
    )
    lines = "\n".join(body[i : i + _PEM_LINE] for i in range(0, len(body), _PEM_LINE))
    return f"-----BEGIN {label}-----\n{lines}\n-----END {label}-----\n"


# --------------------------------------------------------------------------
# Direct WSAA + padrón SOAP transport (afip-direct-arca)
#
# Endpoints and operation contracts reverified against the LIVE WSDLs on
# 2026-07-27: the AFIP->ARCA domain migration has not moved these services,
# all four still answer on afip.gov.ar. `getPersona` has the same signature
# (token, sign, cuitRepresentada, idPersona) in A4 and A13.
# --------------------------------------------------------------------------

WSAA_URL_PROD = "https://wsaa.afip.gov.ar/ws/services/LoginCms"
WSAA_URL_HOMO = "https://wsaahomo.afip.gov.ar/ws/services/LoginCms"

_PADRON_HOST_PROD = "https://aws.afip.gov.ar/sr-padron/webservices"
_PADRON_HOST_HOMO = "https://awshomo.afip.gov.ar/sr-padron/webservices"
# The Constancia manual v4.1 (27/02/2026) moved its WSDL links to arca.gob.ar,
# and the 21/12 prod probe answered there.
_ARCA_PADRON_HOST_PROD = "https://aws.arca.gob.ar/sr-padron/webservices"
_ARCA_PADRON_HOST_HOMO = "https://awshomo.arca.gob.ar/sr-padron/webservices"

# wsid -> (service path segment, SOAP namespace) straight from the WSDLs.
_PADRON_SERVICES: dict[str, tuple[str, str]] = {
    "ws_sr_padron_a4": ("personaServiceA4", "http://a4.soap.ws.server.puc.sr/"),
    WSID_A13: ("personaServiceA13", "http://a13.soap.ws.server.puc.sr/"),
    WSID_CONSTANCIA: ("personaServiceA5", "http://a5.soap.ws.server.puc.sr/"),
}

# wsid -> (prod host, homologación host) when it differs from the default.
_PADRON_HOSTS: dict[str, tuple[str, str]] = {
    WSID_CONSTANCIA: (_ARCA_PADRON_HOST_PROD, _ARCA_PADRON_HOST_HOMO),
}

# wsid -> SOAP operation, when it is not `getPersona`.
_PADRON_OPERATIONS: dict[str, str] = {WSID_CONSTANCIA: "getPersona_v2"}

# Fields the padrón declares as xs:int/xs:long and that the extractors compare
# numerically (`idImpuesto == 30`, `orden == 1`, `max(..., key=periodo)`).
# SOAP hands everything back as text, so without this cast those comparisons
# silently stop matching — the afipsdk JSON came pre-typed.
# Deliberately NOT included: `numeroDocumento`, `numeroInscripcion` and
# `codPostal`/`codigoPostal`, which are xs:string in the WSDL and would lose
# leading zeros if coerced.
_PERSONA_INT_FIELDS = frozenset(
    {
        "cantidadSociosEmpresaMono",
        "diaPeriodo",
        "idActividad",
        "idActividadPrincipal",
        "idCategoria",
        "idDependencia",
        "idImpuesto",
        "idPersona",
        "idPersonaAsociada",
        "idProvincia",
        "idRegimen",
        "leyJubilacion",
        "mesCierre",
        "nomenclador",
        "numero",
        "orden",
        "periodo",
        "periodoActividadPrincipal",
    }
)

# Elements the padrón declares with maxOccurs="unbounded". Forced to a list
# WHEN PRESENT so a single-element response still iterates.
#
# Critically, an ABSENT key stays ABSENT — never an empty list.
# `build_datos_fiscales_from_persona` branches on `"impuesto" in persona` to
# decide whether condición IVA is knowable at all, and A13 carries no
# impuestos: emitting `impuesto: []` would turn "unknown" (None) into an
# asserted "No Responsable" for every A13-resolved taxpayer.
_PERSONA_LIST_FIELDS = frozenset(
    {
        "actividad",
        "caracterizacion",
        "categoria",
        "claveInactivaAsociada",
        "componenteDeSociedad",
        "domicilio",
        "email",
        "error",
        "impuesto",
        "regimen",
        "relacion",
        "telefono",
    }
)

# Constancia `estadoImpuesto` codes -> the A4-style `estado` the extractors read.
_ESTADO_IMPUESTO = {"AC": "ACTIVO", "EX": "EXENTO"}

_CONSTANCIA_ERROR_BLOCKS = ("errorConstancia", "errorRegimenGeneral", "errorMonotributo")

_WSAA_NS = "http://wsaa.view.sua.dvadac.desein.afip.gov"
_SOAPENV_NS = "http://schemas.xmlsoap.org/soap/envelope/"

# TRA validity window around `now` (AFIP tolerates a few minutes of skew).
_TRA_WINDOW_SECONDS = 600

# Margin before the TA's real expiration at which we refetch (matches the
# pre-existing afipsdk cache semantics).
_TA_EXPIRY_MARGIN_SECONDS = 300

# WSAA's refusal of a login while another process holds a valid ticket: its fault code, or its text.
_TA_EN_USO = ("alreadyAuthenticated", "ya posee un TA")
# Waits before looking for the ticket of the process that won the login, which may still be storing it.
_TA_EN_USO_WAITS = (0.5, 1.5)
_TA_REFUSED_SECONDS = 60
# A ticket that could not be stored is offered to the other processes again after this.
_TA_SHARE_AGAIN_SECONDS = 300

_DEFAULT_TIMEOUT = 30.0

# Shared client (design: one connection pool for all WSAA/padrón calls,
# replacing the per-call `httpx.AsyncClient` the afipsdk transport used).
_http_client_instance: Optional[httpx.AsyncClient] = None


def _http_client() -> httpx.AsyncClient:
    """Lazily-built module-level `httpx.AsyncClient`, shared across calls."""
    global _http_client_instance
    if _http_client_instance is None or _http_client_instance.is_closed:
        _http_client_instance = httpx.AsyncClient(timeout=_DEFAULT_TIMEOUT)
    return _http_client_instance


def _reset_http_client() -> None:
    """Drop the shared client so the next call builds a fresh one (test hook;
    also safe to call from an app shutdown handler)."""
    global _http_client_instance
    _http_client_instance = None


def _enmascarar(documento: str) -> str:
    """A tax number for the logs: prefix and check digit only. A CUIL holds the person's DNI, which must not reach
    the journal."""
    if len(documento) < 4:
        return "*" * len(documento)
    return f"{documento[:2]}{'*' * (len(documento) - 3)}{documento[-1]}"


# A CUIT/CUIL inside free text, with or without separators; longer digit runs (ids, timestamps) are not one.
_CUIT_EN_TEXTO = re.compile(r"(?<!\d)(\d{2})[-. ]?(\d{8})[-. ]?(\d)(?!\d)")


def _sin_cuits(texto: str) -> str:
    """ARCA's text with every CUIT masked: it can repeat the one asked for, and it reaches logs and stored errors."""
    return _CUIT_EN_TEXTO.sub(lambda m: _enmascarar("".join(m.groups())), texto)


async def cerrar_http_client() -> None:
    """Close and drop the shared client. A caller that runs AFIP calls under its own `asyncio.run` (a worker)
    calls this before its loop ends: the client's connections belong to that loop and would fail in the next one.
    It drops the process-wide client, so it is safe only while nothing else in that process uses AFIP at the same
    time (true for the worker, whose jobs run one at a time)."""
    global _http_client_instance
    cliente, _http_client_instance = _http_client_instance, None
    if cliente is not None and not cliente.is_closed:
        await cliente.aclose()


def _wsaa_url() -> str:
    """Homologación only for AFIP_ENVIRONMENT='dev'; producción otherwise."""
    return WSAA_URL_HOMO if settings.AFIP_ENVIRONMENT == "dev" else WSAA_URL_PROD


def _padron_url(wsid: str) -> str:
    """Endpoint for a padrón wsid, per environment."""
    service = _PADRON_SERVICES.get(wsid)
    if service is None:
        raise AfipServiceError(
            f"Web service de padrón desconocido: {wsid}",
            detail=f"wsid soportados: {', '.join(sorted(_PADRON_SERVICES))}",
        )
    host_prod, host_homo = _PADRON_HOSTS.get(wsid, (_PADRON_HOST_PROD, _PADRON_HOST_HOMO))
    host = host_homo if settings.AFIP_ENVIRONMENT == "dev" else host_prod
    return f"{host}/{service[0]}"


def _localname(tag: str) -> str:
    """`{ns}foo` -> `foo`. Namespaces vary between AFIP services and are not
    load-bearing for our parsing, so everything is matched by localname."""
    return tag.rsplit("}", 1)[-1]


def _find_localname(root: ET.Element, name: str) -> Optional[ET.Element]:
    if _localname(root.tag) == name:
        return root
    for element in root.iter():
        if _localname(element.tag) == name:
            return element
    return None


def _build_tra(wsid: str, now: Optional[datetime] = None) -> str:
    """Build the Ticket de Requerimiento de Acceso (TRA) XML for `wsid`.

    `uniqueId` is the epoch second; the validity window is `now` ± 10 min so a
    modest clock skew against AFIP still authenticates. Timestamps are
    tz-aware (naive ones are rejected by WSAA).
    """
    moment = now or datetime.now(timezone.utc)
    window = timedelta(seconds=_TRA_WINDOW_SECONDS)

    root = ET.Element("loginTicketRequest", {"version": "1.0"})
    header = ET.SubElement(root, "header")
    ET.SubElement(header, "uniqueId").text = str(int(moment.timestamp()))
    ET.SubElement(header, "generationTime").text = (moment - window).isoformat()
    ET.SubElement(header, "expirationTime").text = (moment + window).isoformat()
    ET.SubElement(root, "service").text = wsid

    return ET.tostring(root, encoding="unicode")


def _sign_cms(tra: str, cert_pem: str, key_pem: str) -> str:
    """CMS/PKCS7-sign the TRA with the ARCA-registered cert, base64(DER).

    `PKCS7Options.Binary` keeps the payload byte-exact (no S/MIME canonical
    line-ending rewriting), which WSAA requires to validate the signature.
    """
    try:
        cert = x509.load_pem_x509_certificate(cert_pem.encode())
        key = serialization.load_pem_private_key(key_pem.encode(), password=None)
        cms = (
            pkcs7.PKCS7SignatureBuilder()
            .set_data(tra.encode())
            .add_signer(cert, key, hashes.SHA256())
            .sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.Binary])
        )
    except Exception as exc:
        # Never surface the raw cryptography error: it can echo key material.
        raise AfipServiceError(
            "No se pudo firmar el TRA para WSAA",
            detail=f"Certificado o clave privada inválidos ({type(exc).__name__})",
        ) from exc

    return base64.b64encode(cms).decode()


def _raise_if_soap_fault(root: ET.Element) -> None:
    fault = _find_localname(root, "Fault")
    if fault is None:
        return
    faultstring = fault.findtext("faultstring") or ""
    if not faultstring:
        element = _find_localname(fault, "faultstring")
        faultstring = (element.text or "") if element is not None else ""
    raise AfipServiceError("AFIP rechazó la consulta (SOAP Fault)", detail=faultstring or None)


def _parse_ta(body: str) -> tuple[str, str, datetime]:
    """Parse a WSAA `loginCms` response into `(token, sign, expiration)`.

    WSAA nests the `loginTicketResponse` document as *escaped text* inside
    `loginCmsReturn`, so this parses twice. Any malformed/HTML/truncated body
    becomes an `AfipServiceError` — never a raw `ElementTree` exception.
    """
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise AfipServiceError(
            "Respuesta de WSAA malformada",
            detail=f"No se pudo parsear el XML de WSAA ({exc})",
        ) from exc

    _raise_if_soap_fault(root)

    login_return = _find_localname(root, "loginCmsReturn")
    if login_return is None or not (login_return.text or "").strip():
        raise AfipServiceError(
            "Respuesta de WSAA sin loginCmsReturn",
            detail="La respuesta de WSAA no contiene el ticket de acceso",
        )

    try:
        ticket = ET.fromstring(login_return.text)
    except ET.ParseError as exc:
        raise AfipServiceError(
            "Ticket de acceso de WSAA malformado",
            detail=f"No se pudo parsear el loginTicketResponse ({exc})",
        ) from exc

    token = ticket.findtext("credentials/token")
    sign = ticket.findtext("credentials/sign")
    expiration_raw = ticket.findtext("header/expirationTime")

    if not token or not sign or not expiration_raw:
        raise AfipServiceError(
            "Ticket de acceso de WSAA incompleto",
            detail="Faltan token, sign o expirationTime en el loginTicketResponse",
        )

    try:
        expiration = datetime.fromisoformat(expiration_raw)
    except ValueError as exc:
        raise AfipServiceError(
            "Ticket de acceso de WSAA con expiración inválida",
            detail=f"expirationTime no es una fecha ISO válida: {expiration_raw!r}",
        ) from exc

    return token, sign, expiration


def _element_to_value(element: ET.Element) -> Any:
    """Recursively map a padrón element to the JSON-ish shape the extractors
    expect: leaves become text (int-cast for the declared numeric fields),
    branches become dicts, repeated children become lists."""
    children = list(element)
    if not children:
        text = (element.text or "").strip()
        if _localname(element.tag) in _PERSONA_INT_FIELDS:
            try:
                return int(text)
            except ValueError:
                # Keep the raw text rather than dropping the value: a
                # non-numeric arrival is a padrón anomaly, not a crash.
                logger.warning(
                    "Padrón: campo numérico %s con valor no entero %r",
                    _localname(element.tag),
                    text,
                )
                return text
        return text

    result: dict[str, Any] = {}
    for child in children:
        name = _localname(child.tag)
        value = _element_to_value(child)
        if name in _PERSONA_LIST_FIELDS:
            result.setdefault(name, []).append(value)
        elif name in result:
            # Repeated element not in the known list set — promote anyway so
            # data is never silently dropped by last-write-wins.
            if not isinstance(result[name], list):
                result[name] = [result[name]]
            result[name].append(value)
        else:
            result[name] = value
    return result


def _parse_persona(body: str) -> dict[str, Any]:
    """Parse a padrón `getPersona` SOAP response into the `personaReturn.persona`
    dict the extractors consume.

    Shape-preservation is the whole job here (see `_PERSONA_INT_FIELDS` /
    `_PERSONA_LIST_FIELDS`): the afipsdk JSON transport handed over typed
    values, SOAP hands over text.
    """
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise AfipServiceError(
            "Respuesta de padrón malformada",
            detail=f"No se pudo parsear el XML del padrón ({exc})",
        ) from exc

    _raise_if_soap_fault(root)

    persona_element = _find_localname(root, "persona")
    if persona_element is None or not list(persona_element):
        raise AfipServiceError(
            "No se encontró persona en AFIP",
            detail="La respuesta del padrón no contiene datos de persona",
        )

    return _element_to_value(persona_element)


def _parse_constancia(body: str) -> dict[str, Any]:
    """Parse a Constancia `getPersona_v2` response into its `personaReturn`
    dict (datosGenerales, datosRegimenGeneral, datosMonotributo, error*).

    `error*` blocks are data, not exceptions: ARCA answers HTTP 200 with them.
    Only SOAP faults and unparseable bodies raise.
    """
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise AfipServiceError(
            "Respuesta de la Constancia de Inscripción malformada",
            detail=f"No se pudo parsear el XML de la constancia ({exc})",
        ) from exc

    _raise_if_soap_fault(root)

    persona_return = _find_localname(root, "personaReturn")
    if persona_return is None or not list(persona_return):
        raise AfipServiceError(
            "Respuesta de la Constancia de Inscripción vacía",
            detail="La respuesta no contiene personaReturn",
        )
    return _element_to_value(persona_return)


def _as_list(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    return value if isinstance(value, list) else [value]


def _constancia_errors(constancia: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for block_name in _CONSTANCIA_ERROR_BLOCKS:
        block = constancia.get(block_name)
        if block is None:
            continue
        messages = _as_list(block.get("error")) if isinstance(block, dict) else []
        if isinstance(block, dict) and block.get("mensaje"):
            messages.append(block["mensaje"])
        errors.append(_sin_cuits(f"{block_name}: {'; '.join(str(m) for m in messages) or 'sin detalle'}"))
    return errors


def _normalize_impuesto(impuesto: dict[str, Any]) -> dict[str, Any]:
    code = str(impuesto.get("estadoImpuesto") or impuesto.get("estado") or "").upper()
    return {**impuesto, "estado": _ESTADO_IMPUESTO.get(code, code)}


def _constancia_to_persona(constancia: dict[str, Any]) -> dict[str, Any]:
    """Map a Constancia `personaReturn` to the persona dict the extractors read
    (A4 shape: flat identity fields, `impuesto[]` with `estado`, `actividad[]`,
    `regimen[]`, `categoria[]`, `domicilio[]`).

    `constancia` keeps which blocks ARCA sent and its errors, because the
    Consumidor Final rule depends on the ABSENCE of both regimes. `impuesto` is
    present only when ARCA reported no error block, or when it still sent
    taxes, so "no impuestos" never stands for "unknown".
    """
    generales = constancia.get("datosGenerales") or {}
    regimen_general = constancia.get("datosRegimenGeneral")
    monotributo = constancia.get("datosMonotributo")
    errors = _constancia_errors(constancia)

    persona: dict[str, Any] = {
        key: value for key, value in generales.items() if key not in ("domicilioFiscal", "caracterizacion")
    }
    if isinstance(generales.get("domicilioFiscal"), dict):
        persona["domicilio"] = [{"tipoDomicilio": "FISCAL", **generales["domicilioFiscal"]}]

    impuestos: list[dict[str, Any]] = []
    actividades: list[dict[str, Any]] = []
    regimenes: list[dict[str, Any]] = []
    categorias: list[dict[str, Any]] = []
    for block in (regimen_general, monotributo):
        if not isinstance(block, dict):
            continue
        impuestos.extend(_normalize_impuesto(i) for i in _as_list(block.get("impuesto")))
        actividades.extend(_as_list(block.get("actividad")))
        regimenes.extend(_as_list(block.get("regimen")))
    if isinstance(monotributo, dict):
        categorias.extend(_as_list(monotributo.get("categoriaMonotributo")))
        actividades.extend(_as_list(monotributo.get("actividadMonotributista")))

    if impuestos or not errors:
        persona["impuesto"] = impuestos
    if actividades:
        persona["actividad"] = actividades
    if regimenes:
        persona["regimen"] = regimenes
    if categorias:
        persona["categoria"] = categorias

    persona["constancia"] = {
        "regimenGeneral": regimen_general is not None,
        "monotributo": monotributo is not None,
        "errores": errors,
    }
    return persona


def _merge_personas(base: dict[str, Any], constancia: dict[str, Any]) -> dict[str, Any]:
    """A13 base data completed with the Constancia: tax data always comes from
    the Constancia, identity fields only fill what A13 left empty."""
    merged = dict(base)
    for key, value in constancia.items():
        if key in ("impuesto", "regimen", "categoria", "constancia") or key not in merged:
            merged[key] = value
    return merged


# Order matters: "no inscripto" must be matched before "inscripto".
_STORED_IVA_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("no inscripto", CONDICION_RESPONSABLE_NO_INSCRIPTO),
    ("monotribut", CONDICION_MONOTRIBUTISTA),
    ("no alcanzado", CONDICION_NO_ALCANZADO),
    ("exento", CONDICION_EXENTO),
    ("inscripto", CONDICION_RESPONSABLE_INSCRIPTO),
    ("consumidor final", CONDICION_CONSUMIDOR_FINAL),
)


def _canonical_condicion_iva(label: Optional[str]) -> Optional[str]:
    """Canonical IVA condition for any label we store: ours or the GBP
    `tb_fiscal_class.fc_desc` ("IVA Responsable Inscripto", "Responsable
    Monotributo", "IVA Sujeto Exento", ...). Unknown labels -> None."""
    text = (label or "").strip().lower()
    for keyword, canonical in _STORED_IVA_KEYWORDS:
        if keyword in text:
            return canonical
    return None


def canonical_condicion_iva(label: Optional[str]) -> Optional[str]:
    """Public name of `_canonical_condicion_iva`, for callers outside this module."""
    return _canonical_condicion_iva(label)


def _build_get_persona_envelope(
    wsid: str,
    token: str,
    sign: str,
    cuit_representada: int,
    id_persona: int,
) -> str:
    namespace = _PADRON_SERVICES[wsid][1]
    envelope = ET.Element(f"{{{_SOAPENV_NS}}}Envelope")
    ET.SubElement(envelope, f"{{{_SOAPENV_NS}}}Header")
    soap_body = ET.SubElement(envelope, f"{{{_SOAPENV_NS}}}Body")
    operation = _PADRON_OPERATIONS.get(wsid, "getPersona")
    call = ET.SubElement(soap_body, f"{{{namespace}}}{operation}")
    # Unqualified parts, per the WSDL's getPersona complexType.
    ET.SubElement(call, "token").text = token
    ET.SubElement(call, "sign").text = sign
    ET.SubElement(call, "cuitRepresentada").text = str(cuit_representada)
    ET.SubElement(call, "idPersona").text = str(id_persona)
    return ET.tostring(envelope, encoding="unicode")


def _build_login_cms_envelope(cms_b64: str) -> str:
    envelope = ET.Element(f"{{{_SOAPENV_NS}}}Envelope")
    ET.SubElement(envelope, f"{{{_SOAPENV_NS}}}Header")
    soap_body = ET.SubElement(envelope, f"{{{_SOAPENV_NS}}}Body")
    login = ET.SubElement(soap_body, f"{{{_WSAA_NS}}}loginCms")
    ET.SubElement(login, f"{{{_WSAA_NS}}}in0").text = cms_b64
    return ET.tostring(envelope, encoding="unicode")


_CUIT_PESOS = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]


def validar_cuit(cuit: str) -> bool:
    """
    Valida el dígito verificador de un CUIT (algoritmo mod-11 de AFIP).

    Pura, sin I/O. Normaliza defensivamente (quita guiones/espacios) por si
    se invoca antes de la normalización habitual del caller.
    """
    cuit_limpio = (cuit or "").replace("-", "").replace(" ", "")

    if not cuit_limpio.isdigit() or len(cuit_limpio) != 11:
        return False

    base = cuit_limpio[:10]
    digito_verificador = int(cuit_limpio[10])

    suma = sum(int(digito) * peso for digito, peso in zip(base, _CUIT_PESOS))
    resto = suma % 11
    verificador = 11 - resto

    if verificador == 11:
        verificador = 0
    elif verificador == 10:
        verificador = 9

    return verificador == digito_verificador


class AfipServiceError(Exception):
    """Error genérico de AfipService. Its texts never hold a full CUIT (`_sin_cuits`)."""

    def __init__(self, message: str, detail: Optional[str] = None):
        self.message = _sin_cuits(message)
        self.detail = _sin_cuits(detail) if detail else detail
        super().__init__(self.message)


class AfipTicketEnUso(AfipServiceError):
    """WSAA refused the login because another process holds a valid ticket this one cannot see. Not an answer about any
    CUIT: callers treat it as ARCA not answering, and ask again later."""

    def __init__(self) -> None:
        super().__init__(
            "ARCA ya dio un ticket de acceso vigente a otro proceso: se reintenta más tarde",
            detail="coe.alreadyAuthenticated",
        )


class AfipService:
    """Cliente directo de AFIP/ARCA (WSAA + padrón sobre SOAP)."""

    # Timeout generoso — AFIP puede tardar
    TIMEOUT = 30.0

    def __init__(self) -> None:
        # Leer settings en runtime (no como class attrs) para que
        # _restore_pem se aplique con el valor actual de .env
        self.CUIT = settings.AFIP_CUIT
        self.ENVIRONMENT = settings.AFIP_ENVIRONMENT
        self.CERT = _restore_pem(settings.AFIP_CERT or "")
        self.KEY = _restore_pem(settings.AFIP_KEY or "")

        if not self.CUIT:
            raise AfipServiceError(
                "AFIP_CUIT no configurado",
                detail="Configurar AFIP_CUIT en .env",
            )
        # Sin cert/key no hay WSAA posible: fallar acá evita firmar y salir a
        # la red para descubrirlo. Antes alcanzaba con AFIP_ACCESS_TOKEN
        # porque el tercero guardaba el certificado.
        if not self.CERT or not self.KEY:
            raise AfipServiceError(
                "AFIP_CERT/AFIP_KEY no configurados",
                detail="La autenticación directa contra WSAA requiere certificado y clave privada en .env",
            )

    async def _get_ta(self, wsid: str) -> dict[str, str]:
        """Obtain a Ticket de Acceso directly from WSAA (no third party).

        One cache entry per `wsid`, refetched once the cached TA falls inside
        the 5-minute expiry margin. A failed login is never cached.

        The miss branch runs under a per-wsid lock: WSAA rejects a second
        concurrent login while a TA is still valid ("El CEE ya posee un TA
        valido para el acceso al WSN solicitado"), so an unguarded burst
        after expiry would fail every caller but one. The cache is
        re-checked inside the lock so queued callers reuse the TA the winner
        just stored instead of stampeding. Other processes' TA is read from
        `afip_tickets` before a login, and again when WSAA refuses it.
        """
        cached = _ta_cache.get(wsid)
        if cached and cached["expires_at"] > time.time():
            if cached.get("share_again_at", float("inf")) <= time.time():
                await self._share_ta(wsid, cached)
            return {"token": cached["token"], "sign": cached["sign"]}

        async with _ta_lock(wsid):
            cached = _ta_cache.get(wsid)
            if cached and cached["expires_at"] > time.time():
                return {"token": cached["token"], "sign": cached["sign"]}
            shared = await afip_tickets.load(self.ENVIRONMENT, wsid, self.CERT, self.KEY)
            if shared and shared[2].timestamp() - _TA_EXPIRY_MARGIN_SECONDS > time.time():
                return self._keep_ta(wsid, shared)
            try:
                return await self._login_cms(wsid)
            except AfipTicketEnUso:
                return await self._ta_in_use(wsid, cached)

    @staticmethod
    def _keep_ta(wsid: str, ticket: afip_tickets.Ticket) -> dict[str, str]:
        token, sign, expiration = ticket
        _ta_cache[wsid] = {
            "token": token,
            "sign": sign,
            "expires_at": expiration.timestamp() - _TA_EXPIRY_MARGIN_SECONDS,
            "share_again_at": float("inf"),
        }
        return {"token": token, "sign": sign}

    async def _share_ta(self, wsid: str, entry: dict[str, Any]) -> None:
        """Store this process's ticket for the others, and try again later if the database fails now."""
        entry["share_again_at"] = time.time() + _TA_SHARE_AGAIN_SECONDS  # first, so concurrent callers do not repeat it
        expiration = datetime.fromtimestamp(entry["expires_at"] + _TA_EXPIRY_MARGIN_SECONDS, timezone.utc)
        ticket = (entry["token"], entry["sign"], expiration)
        if await afip_tickets.save(self.ENVIRONMENT, wsid, self.CERT, self.KEY, ticket):
            entry["share_again_at"] = float("inf")

    async def _ta_in_use(self, wsid: str, cached: Optional[dict[str, Any]]) -> dict[str, str]:
        """WSAA says a ticket is still valid: use it, wherever it is, even inside the expiry margin."""
        if cached and cached["expires_at"] + _TA_EXPIRY_MARGIN_SECONDS > time.time():
            return {"token": cached["token"], "sign": cached["sign"]}
        waits = () if _ta_refused_until.get(wsid, 0) > time.time() else _TA_EN_USO_WAITS
        for wait in (0, *waits):
            await asyncio.sleep(wait)
            shared = await afip_tickets.load(self.ENVIRONMENT, wsid, self.CERT, self.KEY)
            if shared:
                return self._keep_ta(wsid, shared)
        if waits:  # only a refusal that did wait: otherwise steady queries would renew the mark for ever
            _ta_refused_until[wsid] = time.time() + _TA_REFUSED_SECONDS
        logger.warning("WSAA: another process holds the ticket of wsid=%s, trying again later", wsid)
        raise AfipTicketEnUso()

    async def _login_cms(self, wsid: str) -> dict[str, str]:
        """The uncached WSAA round-trip. Callers hold the per-wsid lock."""
        logger.info("Solicitando TA a WSAA para wsid=%s, env=%s", wsid, self.ENVIRONMENT)

        cms_b64 = _sign_cms(_build_tra(wsid), self.CERT, self.KEY)
        envelope = _build_login_cms_envelope(cms_b64)

        try:
            resp = await _http_client().post(
                _wsaa_url(),
                content=envelope.encode("utf-8"),
                headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": ""},
            )
        except httpx.HTTPError as exc:
            raise AfipServiceError(
                "Error de red conectando a WSAA",
                detail=str(exc),
            ) from exc

        # The refusal is a SOAP Fault, which comes with HTTP 500.
        if any(mark in resp.text for mark in _TA_EN_USO):
            raise AfipTicketEnUso()

        if resp.status_code != 200:
            logger.error("Error obteniendo TA de WSAA: status=%d", resp.status_code)
            raise AfipServiceError(
                f"Error obteniendo TA de WSAA (HTTP {resp.status_code})",
                detail=_sin_cuits(resp.text)[:500],
            )

        ticket = _parse_ta(resp.text)
        ta = self._keep_ta(wsid, ticket)
        logger.info("TA de WSAA obtenido para wsid=%s, expira=%s", wsid, ticket[2].isoformat())
        await self._share_ta(wsid, _ta_cache[wsid])
        return ta

    async def _query_ws(self, wsid: str, cuit_persona: str) -> dict[str, Any]:
        """
        Consulta `getPersona` sobre un web service de padrón, vía SOAP.
        Retorna el dict de `personaReturn.persona`.
        """
        ta = await self._get_ta(wsid)

        cuit_clean = cuit_persona.replace("-", "").replace(" ", "")
        envelope = _build_get_persona_envelope(
            wsid,
            token=ta["token"],
            sign=ta["sign"],
            cuit_representada=int(self.CUIT),
            id_persona=int(cuit_clean),
        )

        try:
            resp = await _http_client().post(
                _padron_url(wsid),
                content=envelope.encode("utf-8"),
                headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": ""},
            )
        except httpx.HTTPError as exc:
            raise AfipServiceError(
                f"Error de red consultando AFIP {wsid}",
                detail=str(exc),
            ) from exc

        if resp.status_code != 200:
            logger.error("Error consultando %s: status=%d", wsid, resp.status_code)
            raise AfipServiceError(
                f"Error consultando AFIP {wsid} (HTTP {resp.status_code})",
                detail=_sin_cuits(resp.text)[:500],
            )

        if wsid == WSID_CONSTANCIA:
            return _parse_constancia(resp.text)
        return _parse_persona(resp.text)

    async def get_persona(self, cuit_persona: str) -> tuple[dict[str, Any], str]:
        """
        Consulta datos de una persona en AFIP.

        A13 da los datos base. Como A13 no trae impuestos, se completa con la
        Constancia de Inscripción (`getPersona_v2`) y se fusionan; el wsid
        devuelto es el de la constancia cuando aportó datos. Si la constancia
        falla, se devuelve A13 sola con el motivo en `constanciaError` (la
        condición IVA queda desconocida). Si A13 falla, la constancia sola
        alcanza. Si fallan las dos, se propaga el error de A13.

        Retorna (persona_dict, wsid_usado).
        """
        cuit_clean = cuit_persona.replace("-", "").replace(" ", "")

        if not validar_cuit(cuit_clean):
            raise AfipServiceError(
                "CUIT inválido: dígito verificador incorrecto",
                detail=f"El CUIT {_enmascarar(cuit_clean)} no supera la validación mod-11",
            )

        base: Optional[dict[str, Any]] = None
        base_error: Optional[AfipServiceError] = None
        try:
            logger.info("Consultando Padrón A13 para CUIT %s", _enmascarar(cuit_clean))
            base = await self._query_ws(WSID_A13, cuit_persona)
        except AfipServiceError as e:
            logger.warning("A13 falló para CUIT %s (%s), se usa solo la constancia", _enmascarar(cuit_clean), e.message)
            base_error = e

        if base is not None and self.derivar_condicion_iva(base)[0] is not None:
            return base, WSID_A13

        try:
            logger.info("Consultando Constancia de Inscripción para CUIT %s", _enmascarar(cuit_clean))
            constancia = _constancia_to_persona(await self._query_ws(WSID_CONSTANCIA, cuit_persona))
        except AfipServiceError as e:
            logger.warning("Constancia de Inscripción falló para CUIT %s (%s)", _enmascarar(cuit_clean), e.message)
            if base is None:
                raise base_error or e
            return {**base, "constanciaError": f"{e.message}: {e.detail}" if e.detail else e.message}, WSID_A13

        if base is None:
            if not constancia.get("estadoClave"):
                raise base_error or AfipServiceError(
                    "No se encontró persona en AFIP",
                    detail=" | ".join(constancia["constancia"]["errores"]) or None,
                )
            return constancia, WSID_CONSTANCIA
        return _merge_personas(base, constancia), WSID_CONSTANCIA

    @staticmethod
    def derivar_condicion_iva(persona: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
        """
        Condición ante IVA y, si no se puede saber, el motivo.

        Reglas (impuestos en estado ACTIVO/AC; BAJA*, NO APORTANTE y demás no
        cuentan):
        - IVA (30) activo → Responsable Inscripto
        - IVA (30) EXENTO/EX, o IVA Exento (32) activo → IVA Exento
        - Monotributo (20) activo o categoría de monotributo → Monotributista
        - IVA No Alcanzado (34) activo → IVA No Alcanzado
        - Constancia con clave ACTIVA, sin `datosRegimenGeneral`, sin
          `datosMonotributo` y sin bloques de error → "Consumidor Final (ARCA:
          sin impuestos activos)" (decisión del owner, 21/12, verificada contra
          constancias oficiales de ARCA).
        - Cualquier otro caso → (None, motivo): errores, fault, sin respuesta
          o clave no activa nunca dan Consumidor Final.
        """
        if persona.get("constanciaError"):
            return None, f"No se pudo consultar la Constancia de Inscripción ({persona['constanciaError']})"

        constancia = persona.get("constancia")
        if constancia and constancia.get("errores"):
            return None, "ARCA informó errores en la constancia: " + " | ".join(constancia["errores"])

        estado_clave = (persona.get("estadoClave") or "").upper()
        if estado_clave and estado_clave != "ACTIVO":
            return None, f"Clave fiscal {estado_clave} en ARCA"

        if "impuesto" not in persona:
            return None, "El padrón consultado no informa impuestos"

        impuestos = persona.get("impuesto") or []

        def _estado(id_impuesto: int) -> Optional[str]:
            found = next((i for i in impuestos if i.get("idImpuesto") == id_impuesto), None)
            return (found.get("estado") or "").upper() if found else None

        activos = {"ACTIVO", "AC"}
        exentos = {"EXENTO", "EX"}

        if _estado(IMPUESTO_IVA) in activos:
            return CONDICION_RESPONSABLE_INSCRIPTO, None
        if _estado(IMPUESTO_IVA) in exentos or _estado(IMPUESTO_IVA_EXENTO) in activos:
            return CONDICION_EXENTO, None
        # A monotributo category counts only when there is no impuesto 20 to
        # say otherwise: a 20 in BAJA*/NO APORTANTE overrides the category.
        estado_monotributo = _estado(IMPUESTO_MONOTRIBUTO)
        categoria_monotributo = estado_monotributo is None and any(
            c.get("idImpuesto") == IMPUESTO_MONOTRIBUTO for c in persona.get("categoria") or []
        )
        if estado_monotributo in activos or categoria_monotributo:
            return CONDICION_MONOTRIBUTISTA, None
        if _estado(IMPUESTO_IVA_NO_ALCANZADO) in activos:
            return CONDICION_NO_ALCANZADO, None

        if constancia and not constancia.get("regimenGeneral") and not constancia.get("monotributo"):
            if estado_clave == "ACTIVO":
                return CONDICION_CONSUMIDOR_FINAL_ARCA, None
            return None, "La constancia no informa el estado de la clave fiscal"

        return None, "ARCA no informa IVA ni monotributo activos"

    @staticmethod
    def extraer_condicion_iva(persona: dict[str, Any]) -> Optional[str]:
        """Condición ante IVA, o None si no se puede saber (ver `derivar_condicion_iva`)."""
        return AfipService.derivar_condicion_iva(persona)[0]

    @staticmethod
    def comparar_condicion_iva(stored: Optional[str], persona: Optional[dict[str, Any]]) -> dict[str, Any]:
        """
        Compara la condición IVA guardada con la que deriva ARCA, sin pisarla.

        Retorna la guardada, la de ARCA (o None con su motivo) y
        `condicion_iva_mismatch`, que solo es True cuando las dos se conocen y
        difieren. Las etiquetas del maestro GBP (`tb_fiscal_class.fc_desc`)
        se comparan por su equivalente canónico.
        """
        arca, motivo = AfipService.derivar_condicion_iva(persona) if persona else (None, None)
        stored_canonical = _canonical_condicion_iva(stored)
        arca_canonical = _canonical_condicion_iva(arca)
        return {
            "condicion_iva": stored,
            "condicion_iva_arca": arca,
            "condicion_iva_motivo": motivo,
            "condicion_iva_mismatch": bool(stored_canonical and arca_canonical and stored_canonical != arca_canonical),
        }

    @staticmethod
    def extraer_inscripto_ganancias(persona: dict[str, Any]) -> bool:
        """Verifica si está inscripto en Ganancias (id=10 sociedades o id=11 personas físicas)."""
        impuestos = persona.get("impuesto", [])
        ganancias_ids = {IMPUESTO_GANANCIAS_SOCIEDADES, IMPUESTO_GANANCIAS_PERSONAS_FISICAS}

        return any(
            i.get("idImpuesto") in ganancias_ids and (i.get("estado") or "").upper() == "ACTIVO" for i in impuestos
        )

    @staticmethod
    def extraer_actividad_principal(persona: dict[str, Any]) -> tuple[Optional[str], Optional[int]]:
        """
        Extrae la actividad principal.

        A4: array `actividad[]` con orden y periodo → tomar orden=1 más reciente.
        A13: campos planos `descripcionActividadPrincipal` e `idActividadPrincipal`.
        """
        # A13: campos planos
        if "descripcionActividadPrincipal" in persona:
            return persona.get("descripcionActividadPrincipal"), persona.get("idActividadPrincipal")

        # A4: array
        actividades = persona.get("actividad", [])
        if not actividades:
            return None, None

        principales = [a for a in actividades if a.get("orden") == 1]
        if not principales:
            principales = actividades

        principal = max(principales, key=lambda a: a.get("periodo", 0))
        return principal.get("descripcionActividad"), principal.get("idActividad")

    @staticmethod
    def extraer_domicilio_fiscal(persona: dict[str, Any]) -> dict[str, Optional[str]]:
        """Extrae el domicilio fiscal de la lista de domicilios."""
        domicilios = persona.get("domicilio", [])
        fiscal = next(
            (d for d in domicilios if (d.get("tipoDomicilio") or "").upper() == "FISCAL"),
            domicilios[0] if domicilios else None,
        )

        if not fiscal:
            return {
                "direccion": None,
                "cp": None,
                "provincia": None,
                "localidad": None,
            }

        return {
            "direccion": fiscal.get("direccion"),
            "cp": fiscal.get("codPostal") or fiscal.get("codigoPostal"),
            "provincia": fiscal.get("descripcionProvincia"),
            "localidad": fiscal.get("localidad"),
        }

    @staticmethod
    def build_datos_fiscales_from_persona(
        persona: dict[str, Any],
        cuit: str,
        wsid: str = "ws_sr_padron_a4",
    ) -> dict[str, Any]:
        """
        Construye el dict de campos para ProveedorDatosFiscales a partir
        de la persona de `get_persona` (A13 fusionada con la constancia).

        Sin impuestos (A13 sola) la condición IVA y Ganancias quedan en None;
        la condición IVA también queda en None cuando no se puede derivar.
        """
        has_impuestos = "impuesto" in persona
        condicion_iva = AfipService.extraer_condicion_iva(persona)
        inscripto_ganancias = AfipService.extraer_inscripto_ganancias(persona) if has_impuestos else None

        act_desc, act_id = AfipService.extraer_actividad_principal(persona)
        domicilio = AfipService.extraer_domicilio_fiscal(persona)

        return {
            "condicion_iva": condicion_iva,
            "inscripto_ganancias": inscripto_ganancias,
            "estado_clave": persona.get("estadoClave"),
            "tipo_persona": persona.get("tipoPersona"),
            "forma_juridica": persona.get("formaJuridica"),
            "razon_social_afip": persona.get("razonSocial") or persona.get("apellido"),
            "actividad_principal": act_desc,
            "actividad_principal_id": act_id,
            "domicilio_fiscal": domicilio["direccion"],
            "domicilio_fiscal_cp": domicilio["cp"],
            "domicilio_fiscal_provincia": domicilio["provincia"],
            "domicilio_fiscal_localidad": domicilio["localidad"],
            "padron_a4_raw": persona,
            "cuit_consultado": cuit,
            "ultima_consulta_afip": datetime.now(UTC),
            "ultimo_error_afip": None,
            "wsid_consultado": wsid,
        }
