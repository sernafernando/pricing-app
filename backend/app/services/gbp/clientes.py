"""Create a customer in GBP: `Customers_setNEWCustomer` on wsBasicQuery (cargador-clientes S5, S7).

This is Pricing's first write to GBP, and GBP has no sandbox: every call creates a real customer. While GBP is the
ERP it gives the customer its number (S7), which Pricing then uses for the same customer in Odoo.

The call has three outcomes, and the caller must treat them differently so a customer is never created twice:
- a positive result is the new cust_id;
- `GbpAltaRechazada`: GBP answered 0 or less (-4 when it cannot create), or the token was refused twice. Nothing
  was created;
- `GbpAltaIncierta`: a timeout, a transport error, or an answer with no result. GBP may or may not have created the
  customer, so this is never retried here. The caller checks GBP (by document) before trying again.
An expired token is retried once, because GBP did not run the call.

GBP has no seller parameter: the new customer takes the seller of the "cliente base" of the web-service user that
creates it. So every create logs in as the chosen seller's own WS user (gbp-ws-vendedores), never as the general user
the reads use. A failed login is a refusal: no create call was sent.

Off unless `GBP_ALTA_CLIENTES_HABILITADA` is on (`GbpEscrituraDeshabilitada`).

The 14 parameters and their order come from the live WSDL (tried live on 2026-07-27), not from the GBP .doc. GBP
also needs a "cliente base" configured on its side for the web service user; it is not a parameter. Logs carry the
cust_id and the document kind only, never personal data.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from xml.sax.saxutils import escape as xml_escape

import httpx

from app.api.endpoints import gbp_parser
from app.services.gbp.credencial import CredencialGbp
from app.core.config import settings

logger = logging.getLogger(__name__)

SOAP_ACTION = "http://microsoft.com/webservices/Customers_setNEWCustomer"
PAIS_ARGENTINA = 54
# tb_tax_number_type.tnt_id
TIPO_DOCUMENTO_GBP = {"CUIT": 1, "CUIL": 2, "DNI": 5}
TIMEOUT_SEGUNDOS = 60.0

_RESULTADO = re.compile(r"<Customers_setNEWCustomerResult>\s*([^<]*?)\s*</Customers_setNEWCustomerResult>")


class GbpEscrituraDeshabilitada(RuntimeError):
    """Creating customers in GBP is off (`GBP_ALTA_CLIENTES_HABILITADA`)."""


class GbpAltaRechazada(RuntimeError):
    """GBP refused the customer: nothing was created. `codigo` is GBP's answer (e.g. -4), None if there was none."""

    def __init__(self, mensaje: str, codigo: int | None = None):
        super().__init__(mensaje)
        self.codigo = codigo


class GbpAltaIncierta(RuntimeError):
    """It is unknown whether GBP created the customer. Never retry blindly: check GBP by document first."""


@dataclass(frozen=True)
class AltaClienteGbp:
    """A new customer, in GBP's terms. `documento` is digits only (the caller normalizes it)."""

    nombre: str
    documento_tipo: str
    documento: str
    # tb_fiscal_class.fc_id: 1 IVA Responsable Inscripto, 2 Consumidor Final, 3 Monotributo...
    condicion_fiscal_id: int
    # tb_state.state_id (54001-54024 for Argentina).
    provincia_id: int | None = None
    direccion: str | None = None
    localidad: str | None = None
    codigo_postal: str | None = None
    email: str | None = None
    telefono: str | None = None

    def validar(self) -> None:
        if not (self.nombre or "").strip():
            raise ValueError("El nombre es obligatorio.")
        # ASCII digits only: str.isdigit() also takes other scripts' digits (verify #2715).
        if not self.documento or not re.fullmatch(r"[0-9]+", self.documento):
            raise ValueError("El documento es obligatorio y va solo con números.")
        if self.documento_tipo not in TIPO_DOCUMENTO_GBP:
            raise ValueError(f"Tipo de documento no soportado: {self.documento_tipo}.")
        if not isinstance(self.condicion_fiscal_id, int) or self.condicion_fiscal_id <= 0:
            raise ValueError("La condición fiscal es obligatoria.")


def _texto(valor: object) -> str:
    return "" if valor is None else xml_escape(str(valor).strip())


def _cuerpo(alta: AltaClienteGbp) -> str:
    # Order of the live WSDL. nickname and the two passwords are for GBP's web shop users: left empty.
    parametros = [
        ("pname", alta.nombre),
        ("pcountry", PAIS_ARGENTINA),
        ("pstate", alta.provincia_id),
        ("paddress", alta.direccion),
        ("pcity", alta.localidad),
        ("pzip", alta.codigo_postal),
        ("pfiscalclass", alta.condicion_fiscal_id),
        ("ptaxnumbertype", TIPO_DOCUMENTO_GBP[alta.documento_tipo]),
        ("ptaxnumber", alta.documento),
        ("pemail", alta.email),
        ("pphone", alta.telefono),
        ("pnickname", None),
        ("ppass1", None),
        ("ppass2", None),
    ]
    campos = "".join(f"<{nombre}>{_texto(valor)}</{nombre}>" for nombre, valor in parametros)
    return f'<Customers_setNEWCustomer xmlns="http://microsoft.com/webservices/">{campos}</Customers_setNEWCustomer>'


async def _login(credencial: CredencialGbp) -> str:
    """A fresh token of the seller's WS user. Nothing was sent to create yet, so any failure is a refusal."""
    try:
        return await gbp_parser.authenticate_user(credencial)
    except (gbp_parser.GbpLoginFallido, httpx.HTTPError) as error:
        raise GbpAltaRechazada(
            f"No se pudo entrar a GBP con el usuario de GBP del vendedor ({type(error).__name__}). "
            "El cliente no se creó."
        ) from error


async def _llamar(cuerpo: str, token: str, credencial: CredencialGbp) -> str:
    try:
        return await gbp_parser.call_soap_service(
            cuerpo, SOAP_ACTION, token, timeout=TIMEOUT_SEGUNDOS, credencial=credencial
        )
    except httpx.HTTPError as error:
        raise GbpAltaIncierta(f"GBP no respondió al alta del cliente ({type(error).__name__}).") from error


async def crear_cliente_gbp(alta: AltaClienteGbp, credencial: CredencialGbp) -> int:
    """Create the customer in GBP as the seller's WS user `credencial` and return its cust_id. See the module
    docstring for the outcomes."""
    if not settings.GBP_ALTA_CLIENTES_HABILITADA:
        raise GbpEscrituraDeshabilitada("El alta de clientes en GBP está apagada.")
    alta.validar()
    cuerpo = _cuerpo(alta)

    token = gbp_parser.token_de(credencial) or await _login(credencial)
    respuesta = await _llamar(cuerpo, token, credencial)
    if "TOKEN Expired" in respuesta:
        token = await _login(credencial)
        respuesta = await _llamar(cuerpo, token, credencial)
        if "TOKEN Expired" in respuesta:
            raise GbpAltaRechazada("GBP rechazó el token dos veces; el cliente no se creó.")

    encontrado = _RESULTADO.search(respuesta)
    if not encontrado or not re.fullmatch(r"-?\d+", encontrado.group(1)):
        logger.error("GBP alta cliente: respuesta sin resultado (tipo %s)", alta.documento_tipo)
        raise GbpAltaIncierta("GBP respondió sin resultado: no se sabe si creó el cliente.")

    codigo = int(encontrado.group(1))
    if codigo <= 0:
        logger.warning("GBP alta cliente: rechazada con código %s (tipo %s)", codigo, alta.documento_tipo)
        raise GbpAltaRechazada(f"GBP no creó el cliente (código {codigo}).", codigo=codigo)

    logger.info("GBP alta cliente: creado cust_id %s (tipo %s)", codigo, alta.documento_tipo)
    return codigo
